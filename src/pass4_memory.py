"""Spatial-Temporal Hazard Persistence Under Telemetry Outages (`HazardMemory`).

Implements Upgrade #4 of PASS-4 v2 (frozen in `results_exp6/PROTOCOL_EXP6_PASS4_V2.md`):
  - Tracks per-(segment_id, vehicle_class) hazard history across chronological time steps.
  - Persists heat, smoke, debris, or externally reported hazards even when live satellite,
    weather, or cellular telemetry drops out or suffers random packet loss.
  - Enforces a physically bounded time-decay envelope anchored to physical flaming burnout
    (`tau_res`) and post-front debris clearance (`tau_debris`), prohibiting any dropout from
    increasing `p_passable` faster than physical burnout permits.
  - Prohibits silent transitions to `OPEN` on missing or stale telemetry: unconfirmed prior
    hazards transition to `PERSISTENT_HAZARD` (`blocked=True`, `requires_human_review=True`),
    and previously unimpacted segments transition to `UNKNOWN_UNOBSERVED` (`TELEMETRY_GAP`).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .pass4 import (
    DEBRIS_P_PASSABLE_RANGE,
    ENG_DEBRIS_SPEED_FACTOR,
    UNCONFIRMED_CLEARANCE_P_CAP,
    VAN_DEBRIS_SPEED_FACTOR,
    HazardMechanism,
    PASS4Config,
    PASS4Evaluation,
    PassabilityStatus,
    VehicleClass,
    evaluate_pass4_point,
)


@dataclass
class SegmentHazardRecord:
    """Mutable chronological state for one `(segment_id, vehicle_class)` key."""
    segment_id: str
    vehicle_class: VehicleClass
    last_eval_t_s: float
    last_live_t_s: float | None = None
    last_live_eval: PASS4Evaluation | None = None
    has_active_hazard: bool = False
    hazard_origin_t_s: float | None = None
    hazard_p_0: float = 1.0
    hazard_mechanism: HazardMechanism = HazardMechanism.NONE
    hazard_was_blocked: bool = False
    hazard_had_direct_burnover: bool = False
    hazard_last_live_t_s: float | None = None
    last_hazard_eval: PASS4Evaluation | None = None
    clearance_confirmed: bool = False


class HazardMemory:
    """Conservative spatial-temporal hazard state tracker for PASS-4 v2 road segments."""

    def __init__(self, cfg: PASS4Config = PASS4Config()) -> None:
        self.cfg = cfg
        self._records: dict[tuple[str, VehicleClass], SegmentHazardRecord] = {}

    def get_record(self, segment_id: str, vehicle_class: VehicleClass) -> SegmentHazardRecord | None:
        return self._records.get((segment_id, vehicle_class))

    def reset(self) -> None:
        self._records.clear()

    def record_reported_hazard(
        self,
        segment_id: str,
        t_obs_s: float,
        *,
        mechanism: HazardMechanism = HazardMechanism.HEAT_RAD,
        p_passable: float = 0.05,
        vehicle_classes: tuple[VehicleClass, ...] = (
            VehicleClass.CIV,
            VehicleClass.VAN,
            VehicleClass.ENG,
        ),
    ) -> None:
        """Record an externally reported hazard (e.g. dispatch / responder / roadside sensor)."""
        t_obs = float(t_obs_s)
        p_clamped = min(1.0, max(0.0, float(p_passable)))
        for vc in vehicle_classes:
            key = (segment_id, vc)
            rec = self._records.get(key)
            if rec is not None and t_obs < rec.last_eval_t_s - 1.0e-6:
                raise ValueError(
                    f"Non-chronological hazard report t_obs_s={t_obs} < last_eval_t_s={rec.last_eval_t_s}"
                )
            synth = PASS4Evaluation(
                vehicle_class=vc,
                blocked=p_clamped < self.cfg.p_passable_block_threshold,
                status=PassabilityStatus.BLOCKED if p_clamped < self.cfg.p_passable_block_threshold else PassabilityStatus.DEGRADED_SPEED,
                dominant_mechanism=mechanism,
                speed_factor=0.0 if p_clamped < self.cfg.p_passable_block_threshold else 0.5,
                p_passable=p_clamped,
                p_blocked=1.0 - p_clamped,
                telemetry_observed=True,
                requires_human_review=True,
                delta_cb2022=1.0,
                radiant_flux_kw_m2=0.0,
                visibility_m=10000.0,
                min_front_dist_m=0.0,
                active_sources_count=1,
                p_thermal=p_clamped if mechanism in (HazardMechanism.HEAT_RAD, HazardMechanism.HEAT_CONV, HazardMechanism.TCP_SPAN) else 1.0,
                p_smoke=p_clamped if mechanism == HazardMechanism.SMOKE_VIS else 1.0,
                p_debris=p_clamped if mechanism == HazardMechanism.DEBRIS_POST else 1.0,
                latest_impact_source_t_s=t_obs,
                telemetry_age_s=0.0,
            )
            if rec is None:
                self._records[key] = SegmentHazardRecord(
                    segment_id=segment_id,
                    vehicle_class=vc,
                    last_eval_t_s=t_obs,
                    last_live_t_s=t_obs,
                    last_live_eval=synth,
                    has_active_hazard=True,
                    hazard_origin_t_s=t_obs,
                    hazard_p_0=p_clamped,
                    hazard_mechanism=mechanism,
                    hazard_was_blocked=synth.blocked,
                    hazard_had_direct_burnover=(mechanism != HazardMechanism.SMOKE_VIS),
                    hazard_last_live_t_s=t_obs,
                    last_hazard_eval=synth,
                    clearance_confirmed=False,
                )
            else:
                rec.last_eval_t_s = max(rec.last_eval_t_s, t_obs)
                rec.last_live_t_s = t_obs
                rec.last_live_eval = synth
                rec.has_active_hazard = True
                rec.hazard_origin_t_s = t_obs if rec.hazard_origin_t_s is None else max(rec.hazard_origin_t_s, t_obs)
                rec.hazard_p_0 = min(rec.hazard_p_0, p_clamped)
                rec.hazard_mechanism = mechanism
                rec.hazard_was_blocked = rec.hazard_was_blocked or synth.blocked
                rec.hazard_had_direct_burnover = rec.hazard_had_direct_burnover or (mechanism != HazardMechanism.SMOKE_VIS)
                rec.hazard_last_live_t_s = t_obs
                rec.last_hazard_eval = synth
                rec.clearance_confirmed = False

    def confirm_human_clearance(
        self,
        segment_id: str,
        t_clear_s: float,
        *,
        vehicle_classes: tuple[VehicleClass, ...] = (
            VehicleClass.CIV,
            VehicleClass.VAN,
            VehicleClass.ENG,
        ),
    ) -> None:
        """Explicitly clear persisted hazard state following verified human review."""
        t_clear = float(t_clear_s)
        for vc in vehicle_classes:
            key = (segment_id, vc)
            rec = self._records.get(key)
            if rec is None:
                continue
            if t_clear < rec.last_eval_t_s - 1.0e-6:
                raise ValueError(
                    f"Non-chronological clearance t_clear_s={t_clear} < last_eval_t_s={rec.last_eval_t_s}"
                )
            rec.last_eval_t_s = max(rec.last_eval_t_s, t_clear)
            rec.last_live_t_s = t_clear
            rec.has_active_hazard = False
            rec.hazard_origin_t_s = None
            rec.hazard_p_0 = 1.0
            rec.hazard_mechanism = HazardMechanism.NONE
            rec.hazard_was_blocked = False
            rec.hazard_had_direct_burnover = False
            rec.hazard_last_live_t_s = None
            rec.last_hazard_eval = None
            rec.clearance_confirmed = True

    def burnout_cap(
        self,
        record: SegmentHazardRecord,
        t_eval_s: float,
        eff_cls: VehicleClass,
    ) -> float:
        """Physically bounded maximum passability p_cap(dt, eff_cls) permitted by burnout + debris clearance.

        Guaranteed monotonically non-decreasing in `t_eval_s` and monotonically non-decreasing across
        `CIV <= VAN <= ENG`.
        """
        if not record.has_active_hazard or record.hazard_origin_t_s is None:
            return 1.0
        dt = max(0.0, float(t_eval_s) - float(record.hazard_origin_t_s))
        p0 = min(1.0, max(0.0, float(record.hazard_p_0)))

        if not self.cfg.use_burnout:
            return p0

        tau_res = max(1.0, float(self.cfg.flaming_residence_s))
        tau_peak = min(tau_res, max(0.0, float(self.cfg.flaming_peak_frac) * tau_res))
        tau_deb = max(1.0, float(self.cfg.debris_clearance_s))
        p_deb_0, p_deb_1 = DEBRIS_P_PASSABLE_RANGE[eff_cls]

        # Strictly class-monotone active-flaming burnout ceiling (< 0.50 during active flaming
        # to prevent premature unblocking under partial packet drops before tau_res elapses).
        flaming_end_cap = {
            VehicleClass.CIV: 0.15,
            VehicleClass.VAN: 0.40,
            VehicleClass.ENG: 0.45,
        }[eff_cls]

        # Active flaming phase (dt <= tau_res): uniform class-monotone curve across all mechanisms
        if dt <= tau_peak:
            return p0
        if dt <= tau_res:
            s = (dt - tau_peak) / max(1.0, tau_res - tau_peak)
            p_end_flame = max(p0, flaming_end_cap)
            return float(min(1.0, p0 + (p_end_flame - p0) * s))

        # Post-flaming phase (dt > tau_res):
        # Direct burnover persists through post-front debris clearance (never overridden by SMOKE_VIS)
        if record.hazard_had_direct_burnover or record.hazard_mechanism == HazardMechanism.DEBRIS_POST:
            if dt <= tau_res + tau_deb:
                u = (dt - tau_res) / tau_deb
                p_start_deb = max(p0, p_deb_0)
                p_end_deb = max(p_start_deb, p_deb_1)
                return float(min(1.0, p_start_deb + (p_end_deb - p_start_deb) * u))
            return 1.0

        # Standoff thermal/smoke hazard (no direct roadway burnover): clears past tau_res under live feed
        return 1.0

    def update(
        self,
        segment_id: str,
        t_eval_s: float,
        raw_eval: PASS4Evaluation,
        *,
        telemetry_last_update_s: float | None = None,
    ) -> PASS4Evaluation:
        """Apply conservative hazard persistence and telemetry-outage gating to `raw_eval`."""
        t_eval = float(t_eval_s)
        vc = raw_eval.vehicle_class
        eff_cls = vc if self.cfg.use_vehicle_classes else VehicleClass.CIV
        key = (segment_id, vc)
        rec = self._records.get(key)

        if rec is not None and t_eval < rec.last_eval_t_s - 1.0e-6:
            raise ValueError(
                f"Non-chronological HazardMemory.update: t_eval_s={t_eval} < last_eval_t_s={rec.last_eval_t_s}"
            )

        is_live = bool(raw_eval.telemetry_observed)
        tel_age_s = raw_eval.telemetry_age_s
        if telemetry_last_update_s is not None:
            dt_tel = t_eval - float(telemetry_last_update_s)
            if dt_tel < -1.0e-6:
                raise ValueError(
                    f"Non-causal telemetry_last_update_s={telemetry_last_update_s} > t_eval_s={t_eval}"
                )
            tel_age_s = max(0.0, dt_tel)
            if tel_age_s > self.cfg.telemetry_timeout_s:
                is_live = False
            elif (
                rec is not None
                and rec.has_active_hazard
                and rec.last_live_t_s is not None
                and float(telemetry_last_update_s) <= rec.last_live_t_s + 1.0e-6
                and t_eval > rec.last_live_t_s + 1.0e-6
            ):
                # Feed is stalled/frozen (no new heartbeat since the previous live evaluation):
                # never permit wall-clock aging of a frozen buffer to silently clear an active hazard.
                is_live = False

        if not is_live and tel_age_s is None and rec is not None and rec.last_live_t_s is not None:
            tel_age_s = max(0.0, t_eval - rec.last_live_t_s)

        # ------------------------------------------------------------------
        # Branch 1: Live telemetry observed (`is_live == True`)
        # ------------------------------------------------------------------
        if is_live:
            raw_is_hazard = bool(
                raw_eval.blocked
                or raw_eval.status in (
                    PassabilityStatus.BLOCKED,
                    PassabilityStatus.POST_FRONT_DEBRIS,
                    PassabilityStatus.DEGRADED_SPEED,
                    PassabilityStatus.PERSISTENT_HAZARD,
                )
                or raw_eval.p_passable < self.cfg.hazard_latch_p_threshold
            )

            raw_direct_burnover = bool(
                raw_eval.p_debris < 0.999999
                or raw_eval.dominant_mechanism == HazardMechanism.DEBRIS_POST
            )

            live_stamp = float(telemetry_last_update_s) if telemetry_last_update_s is not None else t_eval

            if rec is None:
                rec = SegmentHazardRecord(
                    segment_id=segment_id,
                    vehicle_class=vc,
                    last_eval_t_s=t_eval,
                    last_live_t_s=live_stamp,
                    last_live_eval=raw_eval,
                )
                if raw_is_hazard:
                    origin_t = (
                        raw_eval.latest_impact_source_t_s
                        if raw_eval.latest_impact_source_t_s is not None
                        else t_eval
                    )
                    rec.has_active_hazard = True
                    rec.hazard_origin_t_s = origin_t
                    rec.hazard_p_0 = raw_eval.p_passable
                    rec.hazard_mechanism = raw_eval.dominant_mechanism
                    rec.hazard_was_blocked = raw_eval.blocked
                    rec.hazard_had_direct_burnover = raw_direct_burnover
                    rec.hazard_last_live_t_s = live_stamp
                    rec.last_hazard_eval = raw_eval
                    rec.clearance_confirmed = False
                self._records[key] = rec
                return raw_eval

            rec.last_eval_t_s = t_eval
            rec.last_live_t_s = live_stamp
            rec.last_live_eval = raw_eval

            if not rec.has_active_hazard:
                if raw_is_hazard:
                    origin_t = (
                        raw_eval.latest_impact_source_t_s
                        if raw_eval.latest_impact_source_t_s is not None
                        else t_eval
                    )
                    rec.has_active_hazard = True
                    rec.hazard_origin_t_s = origin_t
                    rec.hazard_p_0 = raw_eval.p_passable
                    rec.hazard_mechanism = raw_eval.dominant_mechanism
                    rec.hazard_was_blocked = raw_eval.blocked
                    rec.hazard_had_direct_burnover = raw_direct_burnover
                    rec.hazard_last_live_t_s = live_stamp
                    rec.last_hazard_eval = raw_eval
                    rec.clearance_confirmed = False
                return raw_eval

            # Existing active hazard under live feed: check physical burnout envelope
            p_cap = self.burnout_cap(rec, t_eval, eff_cls)

            if raw_eval.p_passable <= p_cap + 1.0e-9:
                # Raw live evaluation is consistent with (or more severe than) physical burnout
                if raw_is_hazard:
                    src_t = raw_eval.latest_impact_source_t_s
                    if src_t is not None and (rec.hazard_origin_t_s is None or src_t > rec.hazard_origin_t_s + 1.0e-6):
                        # Newer physical fire source arrived -> synchronize physical origin clock
                        # without ever raising p_0 above p_cap (preserves class monotonicity)
                        rec.hazard_origin_t_s = src_t
                        rec.hazard_p_0 = min(p_cap, raw_eval.p_passable)
                    else:
                        if raw_eval.p_passable < rec.hazard_p_0:
                            rec.hazard_p_0 = raw_eval.p_passable
                    if raw_eval.blocked:
                        rec.hazard_was_blocked = True
                    if raw_direct_burnover:
                        rec.hazard_had_direct_burnover = True
                    if raw_eval.dominant_mechanism != HazardMechanism.NONE:
                        rec.hazard_mechanism = raw_eval.dominant_mechanism
                    rec.hazard_last_live_t_s = live_stamp
                    rec.last_hazard_eval = raw_eval
                    return raw_eval

                # Live feed confirms physically clear AND burnout/clearance time fully elapsed
                if p_cap >= 1.0 - 1.0e-9:
                    rec.has_active_hazard = False
                    rec.hazard_origin_t_s = None
                    rec.hazard_p_0 = 1.0
                    rec.hazard_mechanism = HazardMechanism.NONE
                    rec.hazard_was_blocked = False
                    rec.hazard_had_direct_burnover = False
                    rec.hazard_last_live_t_s = None
                    rec.last_hazard_eval = None
                    rec.clearance_confirmed = True
                return raw_eval

            # Synchronize origin clock if a newer physical source arrived even while clamping
            src_t = raw_eval.latest_impact_source_t_s
            if src_t is not None and (rec.hazard_origin_t_s is None or src_t > rec.hazard_origin_t_s + 1.0e-6):
                rec.hazard_origin_t_s = src_t
                rec.hazard_p_0 = p_cap
            if raw_direct_burnover:
                rec.hazard_had_direct_burnover = True

            # Partial packet drop detected: raw_eval.p_passable jumped above physical burnout cap!
            p_eff = min(raw_eval.p_passable, p_cap)
            blocked_eff = bool(p_eff < self.cfg.p_passable_block_threshold)
            ref = rec.last_hazard_eval or raw_eval
            if blocked_eff:
                status_eff = PassabilityStatus.PERSISTENT_HAZARD
                spd_eff = 0.0
                mech_eff = rec.hazard_mechanism if rec.hazard_mechanism != HazardMechanism.NONE else ref.dominant_mechanism
            else:
                if rec.hazard_mechanism in (
                    HazardMechanism.HEAT_RAD,
                    HazardMechanism.HEAT_CONV,
                    HazardMechanism.TCP_SPAN,
                    HazardMechanism.DEBRIS_POST,
                ):
                    status_eff = PassabilityStatus.POST_FRONT_DEBRIS
                    spd_deb = VAN_DEBRIS_SPEED_FACTOR if eff_cls == VehicleClass.VAN else ENG_DEBRIS_SPEED_FACTOR
                    spd_eff = round(min(raw_eval.speed_factor, spd_deb), 3)
                else:
                    status_eff = PassabilityStatus.DEGRADED_SPEED
                    spd_eff = round(min(raw_eval.speed_factor, 0.75), 3)
                mech_eff = rec.hazard_mechanism

            return PASS4Evaluation(
                vehicle_class=vc,
                blocked=blocked_eff,
                status=status_eff,
                dominant_mechanism=mech_eff,
                speed_factor=spd_eff,
                p_passable=p_eff,
                p_blocked=1.0 - p_eff,
                telemetry_observed=True,
                requires_human_review=True,
                delta_cb2022=max(raw_eval.delta_cb2022, ref.delta_cb2022),
                radiant_flux_kw_m2=max(raw_eval.radiant_flux_kw_m2, ref.radiant_flux_kw_m2),
                visibility_m=min(raw_eval.visibility_m, ref.visibility_m),
                min_front_dist_m=min(raw_eval.min_front_dist_m, ref.min_front_dist_m),
                active_sources_count=max(raw_eval.active_sources_count, ref.active_sources_count),
                p_thermal=min(raw_eval.p_thermal, p_eff) if mech_eff in (HazardMechanism.HEAT_RAD, HazardMechanism.HEAT_CONV, HazardMechanism.TCP_SPAN) else raw_eval.p_thermal,
                p_smoke=min(raw_eval.p_smoke, p_eff) if mech_eff == HazardMechanism.SMOKE_VIS else raw_eval.p_smoke,
                p_debris=min(raw_eval.p_debris, p_eff) if mech_eff == HazardMechanism.DEBRIS_POST else raw_eval.p_debris,
                latest_impact_source_t_s=rec.hazard_origin_t_s,
                telemetry_age_s=tel_age_s,
            )

        # ------------------------------------------------------------------
        # Branch 2: Telemetry outage / timeout / unobserved (`is_live == False`)
        # ------------------------------------------------------------------
        if rec is None:
            rec = SegmentHazardRecord(
                segment_id=segment_id,
                vehicle_class=vc,
                last_eval_t_s=t_eval,
            )
            self._records[key] = rec
        else:
            rec.last_eval_t_s = t_eval

        if rec.has_active_hazard:
            # Unconfirmed prior hazard during telemetry blackout -> PERSISTENT_HAZARD (NEVER silent OPEN)
            p_cap = self.burnout_cap(rec, t_eval, eff_cls)
            blackout_cap = UNCONFIRMED_CLEARANCE_P_CAP[eff_cls]
            p_eff = float(min(p_cap, blackout_cap))
            ref = rec.last_hazard_eval or raw_eval
            mech = rec.hazard_mechanism if rec.hazard_mechanism != HazardMechanism.NONE else HazardMechanism.TELEMETRY_GAP
            return PASS4Evaluation(
                vehicle_class=vc,
                blocked=True,
                status=PassabilityStatus.PERSISTENT_HAZARD,
                dominant_mechanism=mech,
                speed_factor=0.0,
                p_passable=p_eff,
                p_blocked=1.0 - p_eff,
                telemetry_observed=False,
                requires_human_review=True,
                delta_cb2022=ref.delta_cb2022,
                radiant_flux_kw_m2=ref.radiant_flux_kw_m2,
                visibility_m=ref.visibility_m,
                min_front_dist_m=ref.min_front_dist_m,
                active_sources_count=ref.active_sources_count,
                p_thermal=min(ref.p_thermal, p_eff) if mech in (HazardMechanism.HEAT_RAD, HazardMechanism.HEAT_CONV, HazardMechanism.TCP_SPAN) else p_eff,
                p_smoke=min(ref.p_smoke, p_eff) if mech == HazardMechanism.SMOKE_VIS else p_eff,
                p_debris=min(ref.p_debris, p_eff) if mech == HazardMechanism.DEBRIS_POST else p_eff,
                latest_impact_source_t_s=rec.hazard_origin_t_s,
                telemetry_age_s=tel_age_s,
            )

        # No prior hazard recorded, telemetry absent/stale -> UNKNOWN_UNOBSERVED (NEVER silent OPEN)
        p_prev = rec.last_live_eval.p_passable if rec.last_live_eval is not None else self.cfg.unobserved_p_passable
        p_eff = float(min(p_prev, self.cfg.unobserved_p_passable))
        return PASS4Evaluation(
            vehicle_class=vc,
            blocked=True,
            status=PassabilityStatus.UNKNOWN_UNOBSERVED,
            dominant_mechanism=HazardMechanism.TELEMETRY_GAP,
            speed_factor=0.0,
            p_passable=p_eff,
            p_blocked=1.0 - p_eff,
            telemetry_observed=False,
            requires_human_review=True,
            delta_cb2022=1.0,
            radiant_flux_kw_m2=0.0,
            visibility_m=10000.0,
            min_front_dist_m=float("inf"),
            active_sources_count=0,
            p_thermal=p_eff,
            p_smoke=p_eff,
            p_debris=p_eff,
            latest_impact_source_t_s=None,
            telemetry_age_s=tel_age_s,
        )

    def evaluate_and_update(
        self,
        segment_id: str,
        road_xy: tuple[float, float],
        t_eval_s: float,
        fire_xy: np.ndarray,
        fire_t_s: np.ndarray,
        *,
        wind_mps: float,
        wind_from_deg: float,
        vehicle_class: VehicleClass = VehicleClass.CIV,
        road_elev_m: float | None = None,
        road_slope_pct: float = 0.0,
        fire_elev_m: np.ndarray | None = None,
        fire_radius_m: np.ndarray | None = None,
        telemetry_last_update_s: float | None = None,
        telemetry_alive: bool = True,
    ) -> PASS4Evaluation:
        """Convenience wrapper combining `evaluate_pass4_point` with `HazardMemory.update`."""
        raw = evaluate_pass4_point(
            road_xy=road_xy,
            t_eval_s=t_eval_s,
            fire_xy=fire_xy,
            fire_t_s=fire_t_s,
            wind_mps=wind_mps,
            wind_from_deg=wind_from_deg,
            vehicle_class=vehicle_class,
            road_elev_m=road_elev_m,
            road_slope_pct=road_slope_pct,
            fire_elev_m=fire_elev_m,
            fire_radius_m=fire_radius_m,
            telemetry_last_update_s=telemetry_last_update_s,
            telemetry_alive=telemetry_alive,
            cfg=self.cfg,
        )
        return self.update(
            segment_id=segment_id,
            t_eval_s=t_eval_s,
            raw_eval=raw,
            telemetry_last_update_s=telemetry_last_update_s,
        )
