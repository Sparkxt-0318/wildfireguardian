"""Lattice-Projected HazardMemory v2 & Monotone PASS-4 Threshold Coupling (Phase C.1 / C.3).

Additive module wrapping frozen `src/pass4_v3.py` (`evaluate_pass4_v3_point`) and
frozen `src/pass4_memory.py` (`HazardMemory`) without modifying either file.

Closes the frozen Mode-2 stalled-heartbeat monotonicity inversion documented in
`results_exp6/EXP6_PASS4_V3_SUMMARY.md` (`yeongdeok_2025:2510 @ 19:10 KST`, where
pre-latched `CIV`/`VAN` entered Branch 2 returning `0.20`/`0.22` while unlatched `ENG`
entered Branch 1 returning `0.03643`) via the exact post-update monotone lattice projection:

    p_tilde_ENG = p_ENG
    p_tilde_VAN = min(p_VAN, p_tilde_ENG)
    p_tilde_CIV = min(p_CIV, p_tilde_VAN)

with consistent monotone `blocked` flags (`ENG => VAN => CIV`), `speed_factor` ordering
(`CIV <= VAN <= ENG`), `p_blocked = 1 - p_tilde`, never creating a silent `OPEN`, and
never clearing `requires_human_review`.
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Mapping, Sequence

from .model import INF_TIME
from .pass4 import (
    HazardMechanism,
    PASS4Evaluation,
    PassabilityStatus,
    VehicleClass,
)
from .pass4_memory import HazardMemory, SegmentHazardRecord
from .pass4_v3 import PASS4V3Config, UpstreamFront, evaluate_pass4_v3_point

ORDERED_VEHICLE_CLASSES: tuple[VehicleClass, ...] = (
    VehicleClass.CIV,
    VehicleClass.VAN,
    VehicleClass.ENG,
)


def project_monotone_lattice(
    evals: Mapping[VehicleClass, PASS4Evaluation],
    *,
    block_threshold: float = 0.50,
    review_low: float = 0.35,
    review_high: float = 0.65,
) -> tuple[dict[VehicleClass, PASS4Evaluation], dict[VehicleClass, bool]]:
    """Apply the conservative post-update monotone lattice projection across CIV/VAN/ENG.

    Guarantees:
      1. `p_tilde_CIV <= p_tilde_VAN <= p_tilde_ENG` (exact).
      2. Conservativeness: `p_tilde_c <= p_c` for every class `c`.
      3. Idempotence: projecting an already-monotone triple leaves probabilities unchanged.
      4. Monotone blocking: `blocked_ENG => blocked_VAN => blocked_CIV`, and no class is
         ever transitioned to `OPEN` or has `requires_human_review` cleared.
      5. Monotone speed factor: `speed_CIV <= speed_VAN <= speed_ENG`, with `0.0` if blocked.
    """
    ev_c = evals[VehicleClass.CIV]
    ev_v = evals[VehicleClass.VAN]
    ev_e = evals[VehicleClass.ENG]

    p_e = float(ev_e.p_passable)
    p_v = min(float(ev_v.p_passable), p_e)
    p_c = min(float(ev_c.p_passable), p_v)

    b_e = bool(ev_e.blocked or (p_e < block_threshold))
    b_v = bool(ev_v.blocked or b_e or (p_v < block_threshold))
    b_c = bool(ev_c.blocked or b_v or (p_c < block_threshold))

    s_e = 0.0 if b_e else float(ev_e.speed_factor)
    s_v = 0.0 if b_v else min(float(ev_v.speed_factor), s_e)
    s_c = 0.0 if b_c else min(float(ev_c.speed_factor), s_v)

    def _rebuild(ev: PASS4Evaluation, p_new: float, b_new: bool, s_new: float) -> tuple[PASS4Evaluation, bool]:
        changed = (p_new < ev.p_passable - 1e-15) or (b_new != ev.blocked) or (s_new < ev.speed_factor - 1e-15)
        if not changed:
            return ev, False
        if b_new and not ev.blocked:
            status_new = (
                PassabilityStatus.PERSISTENT_HAZARD
                if not ev.telemetry_observed
                else PassabilityStatus.BLOCKED
            )
            hr_new = True
        else:
            status_new = ev.status
            hr_new = bool(ev.requires_human_review or (review_low <= p_new <= review_high))
        return (
            replace(
                ev,
                blocked=b_new,
                status=status_new,
                speed_factor=round(s_new, 3),
                p_passable=p_new,
                p_blocked=1.0 - p_new,
                requires_human_review=hr_new,
            ),
            True,
        )

    out_e, ch_e = _rebuild(ev_e, p_e, b_e, s_e)
    out_v, ch_v = _rebuild(ev_v, p_v, b_v, s_v)
    out_c, ch_c = _rebuild(ev_c, p_c, b_c, s_c)

    return (
        {VehicleClass.CIV: out_c, VehicleClass.VAN: out_v, VehicleClass.ENG: out_e},
        {VehicleClass.CIV: ch_c, VehicleClass.VAN: ch_v, VehicleClass.ENG: ch_e},
    )


class HazardMemoryV2:
    """Lattice-projected spatial-temporal hazard state tracker wrapping `HazardMemory` & PASS-4 v3."""

    def __init__(self, cfg: PASS4V3Config = PASS4V3Config()) -> None:
        self.cfg = cfg
        self.cfg_v2 = cfg.to_v2_compat_config()
        self._base = HazardMemory(self.cfg_v2)
        self._tick_cache: dict[tuple[str, float], dict[VehicleClass, PASS4Evaluation]] = {}
        self.projection_events: int = 0
        self.projection_clamps_by_class: dict[VehicleClass, int] = {
            vc: 0 for vc in ORDERED_VEHICLE_CLASSES
        }

    def get_record(self, segment_id: str, vehicle_class: VehicleClass) -> SegmentHazardRecord | None:
        return self._base.get_record(segment_id, vehicle_class)

    def burnout_cap(
        self,
        record: SegmentHazardRecord,
        t_eval_s: float,
        eff_cls: VehicleClass,
    ) -> float:
        return self._base.burnout_cap(record, t_eval_s, eff_cls)

    def reset(self) -> None:
        self._base.reset()
        self._tick_cache.clear()
        self.projection_events = 0
        self.projection_clamps_by_class = {vc: 0 for vc in ORDERED_VEHICLE_CLASSES}

    def record_reported_hazard(
        self,
        segment_id: str,
        t_obs_s: float,
        *,
        mechanism: HazardMechanism = HazardMechanism.HEAT_RAD,
        p_passable: float = 0.05,
        vehicle_classes: tuple[VehicleClass, ...] = ORDERED_VEHICLE_CLASSES,
    ) -> None:
        self._base.record_reported_hazard(
            segment_id,
            t_obs_s,
            mechanism=mechanism,
            p_passable=p_passable,
            vehicle_classes=vehicle_classes,
        )

    def confirm_human_clearance(
        self,
        segment_id: str,
        t_clear_s: float,
        *,
        vehicle_classes: tuple[VehicleClass, ...] = ORDERED_VEHICLE_CLASSES,
    ) -> None:
        self._base.confirm_human_clearance(
            segment_id,
            t_clear_s,
            vehicle_classes=vehicle_classes,
        )

    def update_all_classes(
        self,
        segment_id: str,
        t_eval_s: float,
        raw_by_class: Mapping[VehicleClass, PASS4Evaluation],
        *,
        telemetry_last_update_s: float | None = None,
    ) -> dict[VehicleClass, PASS4Evaluation]:
        """Update underlying `HazardMemory` for CIV/VAN/ENG and apply monotone lattice projection."""
        t_eval = float(t_eval_s)
        pre = {
            vc: self._base.update(
                segment_id,
                t_eval,
                raw_by_class[vc],
                telemetry_last_update_s=telemetry_last_update_s,
            )
            for vc in ORDERED_VEHICLE_CLASSES
        }
        proj, clamped = project_monotone_lattice(
            pre,
            block_threshold=self.cfg.p_passable_block_threshold,
            review_low=self.cfg.human_review_prob_low,
            review_high=self.cfg.human_review_prob_high,
        )
        if any(clamped.values()):
            self.projection_events += 1
            for vc, flag in clamped.items():
                if flag:
                    self.projection_clamps_by_class[vc] += 1
        return proj

    def evaluate_and_update_all_classes(
        self,
        segment_id: str,
        road_xy: tuple[float, float],
        t_eval_s: float,
        front: UpstreamFront,
        *,
        wind_mps: float,
        wind_from_deg: float,
        road_elev_m: float | None = None,
        road_slope_pct: float = 0.0,
        telemetry_last_update_s: float | None = None,
        telemetry_alive: bool = True,
    ) -> dict[VehicleClass, PASS4Evaluation]:
        """Evaluate PASS-4 v3 across CIV/VAN/ENG and return lattice-projected memory states."""
        raw_by_class = {
            vc: evaluate_pass4_v3_point(
                road_xy=road_xy,
                t_eval_s=t_eval_s,
                front=front,
                wind_mps=wind_mps,
                wind_from_deg=wind_from_deg,
                vehicle_class=vc,
                road_elev_m=road_elev_m,
                road_slope_pct=road_slope_pct,
                telemetry_last_update_s=telemetry_last_update_s,
                telemetry_alive=telemetry_alive,
                cfg=self.cfg,
            )
            for vc in ORDERED_VEHICLE_CLASSES
        }
        return self.update_all_classes(
            segment_id,
            t_eval_s,
            raw_by_class,
            telemetry_last_update_s=telemetry_last_update_s,
        )

    def update(
        self,
        segment_id: str,
        t_eval_s: float,
        raw_eval: PASS4Evaluation,
        *,
        telemetry_last_update_s: float | None = None,
    ) -> PASS4Evaluation:
        """Single-class update with projection against any higher class already stored at `t_eval_s`.

        Prefer `update_all_classes` (or `ENG -> VAN -> CIV` ordering) so that lower classes
        are guaranteed to observe the current tick's `ENG`/`VAN` probabilities.
        """
        t_eval = float(t_eval_s)
        ev = self._base.update(
            segment_id, t_eval, raw_eval, telemetry_last_update_s=telemetry_last_update_s
        )
        key = (segment_id, t_eval)
        bucket = self._tick_cache.setdefault(key, {})
        bucket[ev.vehicle_class] = ev

        # Bound below by any more-capable class already updated at this exact (segment, tick)
        higher = ()
        if ev.vehicle_class == VehicleClass.VAN:
            higher = (VehicleClass.ENG,)
        elif ev.vehicle_class == VehicleClass.CIV:
            higher = (VehicleClass.VAN, VehicleClass.ENG)

        p_new = float(ev.p_passable)
        b_new = bool(ev.blocked or p_new < self.cfg.p_passable_block_threshold)
        s_new = 0.0 if b_new else float(ev.speed_factor)
        for hcls in higher:
            hev = bucket.get(hcls)
            if hev is not None:
                p_new = min(p_new, float(hev.p_passable))
                b_new = b_new or bool(hev.blocked or p_new < self.cfg.p_passable_block_threshold)
                s_new = 0.0 if b_new else min(s_new, float(hev.speed_factor))

        if p_new < ev.p_passable - 1e-15 or b_new != ev.blocked or s_new < ev.speed_factor - 1e-15:
            status_new = (
                (PassabilityStatus.PERSISTENT_HAZARD if not ev.telemetry_observed else PassabilityStatus.BLOCKED)
                if (b_new and not ev.blocked)
                else ev.status
            )
            hr_new = True if (b_new and not ev.blocked) else bool(
                ev.requires_human_review or (self.cfg.human_review_prob_low <= p_new <= self.cfg.human_review_prob_high)
            )
            ev = replace(
                ev,
                blocked=b_new,
                status=status_new,
                speed_factor=round(s_new, 3),
                p_passable=p_new,
                p_blocked=1.0 - p_new,
                requires_human_review=hr_new,
            )
            bucket[ev.vehicle_class] = ev
            self.projection_events += 1
            self.projection_clamps_by_class[ev.vehicle_class] += 1

        if len(bucket) == 3:
            self._tick_cache.pop(key, None)
        return ev


def threshold_blocking_time(
    p_series: Sequence[float],
    times_s: Sequence[float],
    *,
    tau: float = 0.50,
    unblocked_sentinel: int = INF_TIME,
) -> int:
    """Compute T_block_c(e) = inf { t in times_s : p_tilde_c(e, t) < tau }."""
    if len(p_series) != len(times_s):
        raise ValueError("p_series and times_s must have equal length")
    for p_val, t_val in zip(p_series, times_s):
        if math.isfinite(p_val) and float(p_val) < tau:
            return int(round(float(t_val)))
    return int(unblocked_sentinel)


__all__ = [
    "ORDERED_VEHICLE_CLASSES",
    "HazardMemoryV2",
    "project_monotone_lattice",
    "threshold_blocking_time",
]
