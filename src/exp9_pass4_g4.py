"""Opt-in PASS-4 v3 G4 Physical Radiant-Heat & Asymmetric Avoidance Evaluator (Exp 9).

Provides exact parity with `exp7-radiant-heat-g4` (commit `97c2d8e`) without modifying
frozen `src/pass4.py`, `src/pass4_memory.py`, or `src/pass4_v3.py` (which prevents
merge conflicts with `exp7-radiant-heat-g4` while running from `0aecd34`).

If `PASS4V3Config.g4_asymmetric_physical` is already available on the branch, this
module delegates directly to `src/pass4_v3.py`. Otherwise it computes the identical
AS 3959 / Rossi et al. (2011) tilted-wide solid-flame flux, physical Q_CRIT thresholds
(CIV=2.5, VAN=7.0, ENG=12.5 kW/m^2), and [0.50, 0.70) asymmetric avoidance / human
review band using `src/pass4_v3.py` primitives.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .korean_fuel_physics import DEFAULT_FLAME_TEMP_K, FLAME_TEMP_HIGH_K
from .pass4 import (
    DEBRIS_P_PASSABLE_RANGE,
    ENG_DEBRIS_SPEED_FACTOR,
    HUMAN_REVIEW_PROB_BAND,
    LOGISTIC_SCALE_FLUX,
    LOGISTIC_SCALE_SSD,
    LOGISTIC_SCALE_VIS,
    P_PASSABLE_BLOCK_THRESHOLD,
    Q_CRIT_KW_M2,
    UPHILL_CONVECTIVE_SLOPE_PCT,
    VAN_DEBRIS_SPEED_FACTOR,
    VIS_CRIT_M,
    HazardMechanism,
    PASS4Evaluation,
    PassabilityStatus,
    VehicleClass,
    _sigmoid,
    _sigmoid_vec,
    campbell_butler_delta_vec,
    finite_flame_emissivity,
    flaming_burnout_multiplier,
    gaussian_puff_visibility_m,
    regime_flame_length_vec,
    smoke_speed_factor,
    solid_flame_radiant_flux_vec,
    wind_from_deg_to_downwind_unit,
)
from .pass4_v3 import (
    PASS4V3Config,
    UpstreamFront,
    _unobserved_eval_v3,
    compute_d_therm_v3,
    evaluate_pass4_v3_point,
)

Q_CRIT_G4_PHYSICAL_KW_M2: dict[VehicleClass, float] = {
    VehicleClass.CIV: 2.5,   # kW/m^2 | ISO 13571 / NFPA 502 human skin tenability limit
    VehicleClass.VAN: 7.0,   # kW/m^2 | Cohen & Butler (1998, Table 1 p. 84) firefighter PPE limit
    VehicleClass.ENG: 12.5,  # kW/m^2 | AS 3959:2018 BAL-12.5 glass-cracking / ignition limit
}
G4_ASYMMETRIC_AVOID_P_THRESHOLD = 0.70  # opt-in risk-averse avoidance band [0.50, 0.70)
G4_WIDE_FLAME_MIN_WIDTH_M = 100.0       # m | AS 3959:2018 100 m standard flame width basis
G4_WIDE_FLAME_LF_MULT = 5.0             # x L_f | wide-front scaling floor (UNSOURCED)
G4_MAX_TILT_DEG = 45.0                  # deg | AS 3959 / Rossi et al. (2011) tilt envelope basis


@dataclass(frozen=True)
class G4Params:
    q_crit_civ_kw_m2: float = Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.CIV]
    q_crit_van_kw_m2: float = Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.VAN]
    q_crit_eng_kw_m2: float = Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.ENG]
    use_tilted_wide_flame: bool = True
    p_passable_avoid_threshold: float = G4_ASYMMETRIC_AVOID_P_THRESHOLD

    def __post_init__(self) -> None:
        if not (0.0 < self.q_crit_civ_kw_m2 <= self.q_crit_van_kw_m2 <= self.q_crit_eng_kw_m2):
            raise ValueError(
                f"q_crit must satisfy 0 < CIV <= VAN <= ENG; "
                f"got ({self.q_crit_civ_kw_m2}, {self.q_crit_van_kw_m2}, {self.q_crit_eng_kw_m2})"
            )
        if self.p_passable_avoid_threshold < P_PASSABLE_BLOCK_THRESHOLD:
            raise ValueError("p_passable_avoid_threshold must be >= P_PASSABLE_BLOCK_THRESHOLD")

    def q_crit_for(self, vc: VehicleClass) -> float:
        if vc == VehicleClass.CIV:
            return float(self.q_crit_civ_kw_m2)
        if vc == VehicleClass.VAN:
            return float(self.q_crit_van_kw_m2)
        return float(self.q_crit_eng_kw_m2)


def tilted_wide_radiant_flux_vec(
    distance_m: np.ndarray,
    flame_length_m: np.ndarray,
    front_width_m: np.ndarray,
    tilt_deg: np.ndarray,
    flame_temp_k: float = DEFAULT_FLAME_TEMP_K,
    emissivity: float = 1.0,
    receiver_height_m: float = 1.5,
) -> np.ndarray:
    """AS 3959 / Rossi et al. (2011) wind-tilted solid-flame radiant heat flux (kW/m^2)."""
    d = np.asarray(distance_m, dtype=float)
    lf = np.asarray(flame_length_m, dtype=float)
    wf = np.asarray(front_width_m, dtype=float)
    tilt = np.asarray(tilt_deg, dtype=float)

    q_vert = solid_flame_radiant_flux_vec(
        distance_m=d,
        flame_length_m=lf,
        front_width_m=wf,
        flame_temp_k=flame_temp_k,
        emissivity=emissivity,
        receiver_height_m=receiver_height_m,
    )
    rad = np.radians(np.clip(tilt, 0.0, 60.0))
    d_eff = np.maximum(1.0, d - 0.5 * lf * np.sin(rad))
    lf_eff = np.maximum(0.5, lf * np.cos(rad))
    q_tilt = solid_flame_radiant_flux_vec(
        distance_m=d_eff,
        flame_length_m=lf_eff,
        front_width_m=wf,
        flame_temp_k=flame_temp_k,
        emissivity=emissivity,
        receiver_height_m=receiver_height_m,
    )
    rad_wc = np.minimum(np.radians(G4_MAX_TILT_DEG), np.arctan2(lf, 2.0 * np.maximum(1.0, d)))
    rad_wc = np.where(tilt > 0.0, np.maximum(rad, rad_wc), 0.0)
    d_wc = np.maximum(1.0, d - 0.5 * lf * np.sin(rad_wc))
    lf_wc = np.maximum(0.5, lf * np.cos(rad_wc))
    q_wc = solid_flame_radiant_flux_vec(
        distance_m=d_wc,
        flame_length_m=lf_wc,
        front_width_m=wf,
        flame_temp_k=flame_temp_k,
        emissivity=emissivity,
        receiver_height_m=receiver_height_m,
    )
    return np.maximum(q_vert, np.maximum(q_tilt, q_wc))


def evaluate_pass4_v3_mode(
    road_xy: tuple[float, float],
    t_eval_s: float,
    front: UpstreamFront,
    *,
    mode: str = "legacy",
    wind_mps: float,
    wind_from_deg: float,
    vehicle_class: VehicleClass = VehicleClass.CIV,
    road_elev_m: float | None = None,
    road_slope_pct: float = 0.0,
    telemetry_last_update_s: float | None = None,
    telemetry_alive: bool = True,
    base_cfg: PASS4V3Config | None = None,
    g4: G4Params | None = None,
) -> PASS4Evaluation:
    """Evaluate PASS-4 v3 in either `legacy` or `g4` mode."""
    cfg = base_cfg if base_cfg is not None else PASS4V3Config()
    if mode == "legacy":
        return evaluate_pass4_v3_point(
            road_xy=road_xy,
            t_eval_s=t_eval_s,
            front=front,
            wind_mps=wind_mps,
            wind_from_deg=wind_from_deg,
            vehicle_class=vehicle_class,
            road_elev_m=road_elev_m,
            road_slope_pct=road_slope_pct,
            telemetry_last_update_s=telemetry_last_update_s,
            telemetry_alive=telemetry_alive,
            cfg=cfg,
        )
    if mode != "g4":
        raise ValueError(f"Unsupported mode={mode!r}; expected 'legacy' or 'g4'")

    gp = g4 if g4 is not None else G4Params()
    if hasattr(PASS4V3Config, "g4_asymmetric_physical"):
        g4_cfg = PASS4V3Config.g4_asymmetric_physical(  # type: ignore[attr-defined]
            vh_default_m=cfg.vh_default_m,
            flame_depth_m=cfg.flame_depth_m,
            byram_intensity_kw_m=cfg.byram_intensity_kw_m,
            is_crown_fire=cfg.is_crown_fire,
            burn_condition=cfg.burn_condition,
            use_slope_wind=cfg.use_slope_wind,
            use_smoke=cfg.use_smoke,
            use_burnout=cfg.use_burnout,
            q_crit_civ_kw_m2=gp.q_crit_civ_kw_m2,
            q_crit_van_kw_m2=gp.q_crit_van_kw_m2,
            q_crit_eng_kw_m2=gp.q_crit_eng_kw_m2,
            use_tilted_wide_flame=gp.use_tilted_wide_flame,
            p_passable_avoid_threshold=gp.p_passable_avoid_threshold,
        )
        return evaluate_pass4_v3_point(
            road_xy=road_xy,
            t_eval_s=t_eval_s,
            front=front,
            wind_mps=wind_mps,
            wind_from_deg=wind_from_deg,
            vehicle_class=vehicle_class,
            road_elev_m=road_elev_m,
            road_slope_pct=road_slope_pct,
            telemetry_last_update_s=telemetry_last_update_s,
            telemetry_alive=telemetry_alive,
            cfg=g4_cfg,
        )

    eff_cls = vehicle_class if cfg.use_vehicle_classes else VehicleClass.CIV
    t_eval = float(t_eval_s)
    telemetry_age_s: float | None = None
    if telemetry_last_update_s is not None:
        telemetry_age_s = t_eval - float(telemetry_last_update_s)
        if telemetry_age_s < -1.0e-6:
            raise ValueError(
                f"Non-causal telemetry_last_update_s={telemetry_last_update_s} > t_eval_s={t_eval}"
            )
        telemetry_age_s = max(0.0, telemetry_age_s)

    if abs(float(front.t_eval_s) - t_eval) > 1.0e-6:
        raise ValueError(
            f"UpstreamFront timestamp mismatch: front.t_eval_s={front.t_eval_s} != t_eval_s={t_eval}"
        )
    if front.n_sources > 0 and np.any(front.raw_fire_t_s > t_eval + 1.0e-9):
        raise ValueError("Non-causal UpstreamFront contains raw_fire_t_s > t_eval_s")

    if not telemetry_alive:
        return _unobserved_eval_v3(vehicle_class, cfg, telemetry_age_s=telemetry_age_s)
    if telemetry_age_s is not None and telemetry_age_s > cfg.telemetry_timeout_s:
        return _unobserved_eval_v3(vehicle_class, cfg, telemetry_age_s=telemetry_age_s)
    if front.n_sources == 0:
        return _unobserved_eval_v3(vehicle_class, cfg, telemetry_age_s=telemetry_age_s)

    f_xy = front.raw_fire_xy
    f_t = front.raw_fire_t_s
    f_rad = front.raw_fire_radius_m
    f_elev = front.raw_fire_elev_m

    ages_s = np.maximum(0.0, t_eval - f_t)
    tau_res = float(cfg.flaming_residence_s)
    phi_all = flaming_burnout_multiplier(ages_s, cfg)  # type: ignore[arg-type]
    active_mask = (ages_s <= tau_res) if cfg.use_burnout else np.ones(len(f_t), dtype=bool)

    ux, uy = wind_from_deg_to_downwind_unit(wind_from_deg)
    rx_raw = float(road_xy[0]) - f_xy[:, 0]
    ry_raw = float(road_xy[1]) - f_xy[:, 1]
    dist_raw = np.hypot(rx_raw, ry_raw)

    n_active = int(np.sum(active_mask))
    p_thermal = 1.0
    p_smoke = 1.0
    hard_thermal_block = False
    thermal_mech = HazardMechanism.NONE
    max_delta = 1.0
    max_q_rad = 0.0
    min_active_front_dist = float("inf")
    vis_m = 10000.0
    latest_impact_t: float | None = None

    w_loc = max(0.0, float(wind_mps))
    is_crown_now = cfg.is_crown_fire and (w_loc >= 4.5)
    eps_f = finite_flame_emissivity(cfg.flame_depth_m)
    t_flame = FLAME_TEMP_HIGH_K if (cfg.is_crown_fire and w_loc >= 8.9) else DEFAULT_FLAME_TEMP_K

    if n_active > 0:
        d_raw_act = dist_raw[active_mask]
        fd_act, norm_x, norm_y = front.distance_and_normal(road_xy, mask=active_mask)
        cos_act = norm_x * ux + norm_y * uy

        phi_act = phi_all[active_mask]
        ft_act = f_t[active_mask]
        rad_act = f_rad[active_mask]

        ib_act = cfg.byram_intensity_kw_m * phi_act
        lf_act = regime_flame_length_vec(ib_act, is_crown_now)
        if gp.use_tilted_wide_flame:
            wf_act = np.maximum(G4_WIDE_FLAME_MIN_WIDTH_M, G4_WIDE_FLAME_LF_MULT * lf_act)
        else:
            wf_act = np.maximum(20.0, 3.5 * lf_act)

        eff_wind_act = w_loc * np.maximum(0.0, cos_act)
        if cfg.use_slope_wind:
            if road_elev_m is not None and f_elev is not None:
                dz = float(road_elev_m) - f_elev[active_mask]
                path_slope = np.where(dz > 0.0, 100.0 * dz / np.maximum(d_raw_act, 30.0), 0.0)
                eff_slope = np.where(dz >= 0.0, np.maximum(road_slope_pct, path_slope), 0.0)
            else:
                eff_slope = np.where(cos_act > 0.0, max(0.0, float(road_slope_pct)), 0.0)
            deltas = campbell_butler_delta_vec(eff_slope, eff_wind_act, cfg.burn_condition)
        else:
            eff_slope = np.zeros_like(d_raw_act)
            deltas = np.ones_like(d_raw_act)

        if gp.use_tilted_wide_flame:
            tilt_deg = np.where(cos_act > 0.0, np.minimum(G4_MAX_TILT_DEG, 2.0 * eff_wind_act), 0.0)
            q_rad_act = tilted_wide_radiant_flux_vec(
                distance_m=np.maximum(1.0, fd_act),
                flame_length_m=lf_act,
                front_width_m=wf_act,
                tilt_deg=tilt_deg,
                flame_temp_k=t_flame,
                emissivity=eps_f,
            )
        else:
            q_rad_act = solid_flame_radiant_flux_vec(
                distance_m=np.maximum(1.0, fd_act),
                flame_length_m=lf_act,
                front_width_m=wf_act,
                flame_temp_k=t_flame,
                emissivity=eps_f,
            )
        q_eff_act = q_rad_act * np.maximum(1.0, deltas / 1.5) if cfg.use_slope_wind else q_rad_act

        ssd_eff = 8.0 * cfg.vh_default_m * deltas * np.sqrt(phi_act)
        d_therm = compute_d_therm_v3(ssd_eff, lf_act, eff_cls)

        q_crit_eff = gp.q_crit_for(eff_cls)
        z_ssd = LOGISTIC_SCALE_SSD * (fd_act - d_therm) / np.maximum(25.0, d_therm)
        z_flux = LOGISTIC_SCALE_FLUX * np.log(q_crit_eff / np.maximum(1.0e-3, q_eff_act))
        z_therm = np.minimum(z_ssd, z_flux)
        p_therm_vec = _sigmoid_vec(z_therm)

        worst_i = int(np.argmin(z_therm))
        p_thermal = float(p_therm_vec[worst_i])
        min_active_front_dist = float(fd_act[worst_i])
        max_delta = float(deltas[worst_i])
        max_q_rad = float(q_rad_act[worst_i])

        if z_therm[worst_i] <= 0.0:
            hard_thermal_block = True
            if eff_slope[worst_i] > UPHILL_CONVECTIVE_SLOPE_PCT or max_delta >= 3.0:
                thermal_mech = HazardMechanism.HEAT_CONV
            else:
                thermal_mech = HazardMechanism.HEAT_RAD

        q_crit_civ = gp.q_crit_for(VehicleClass.CIV)
        d_therm_ref = compute_d_therm_v3(ssd_eff, lf_act, VehicleClass.CIV)
        z_ssd_ref = LOGISTIC_SCALE_SSD * (fd_act - d_therm_ref) / np.maximum(25.0, d_therm_ref)
        z_flux_ref = LOGISTIC_SCALE_FLUX * np.log(q_crit_civ / np.maximum(1.0e-3, q_eff_act))
        p_therm_ref = _sigmoid_vec(np.minimum(z_ssd_ref, z_flux_ref))
        therm_impact_mask = p_therm_ref < cfg.hazard_latch_p_threshold
        if np.any(therm_impact_mask):
            t_therm_max = float(np.max(ft_act[therm_impact_mask]))
            latest_impact_t = t_therm_max if latest_impact_t is None else max(latest_impact_t, t_therm_max)

        if cfg.use_smoke:
            rx_a = rx_raw[active_mask]
            ry_a = ry_raw[active_mask]
            along_act = rx_a * ux + ry_a * uy
            cross_act = np.abs(-rx_a * uy + ry_a * ux)
            vis_m = gaussian_puff_visibility_m(
                along_wind_m=along_act,
                cross_wind_m=cross_act,
                wind_mps=w_loc,
                emission_g_s=cfg.smoke_emission_g_s,
                source_radii_m=rad_act,
                source_intensity_scale=phi_act,
            )
            z_vis = LOGISTIC_SCALE_VIS * math.log(max(1.0, vis_m) / VIS_CRIT_M[eff_cls])
            p_smoke = _sigmoid(z_vis)
            z_vis_ref = LOGISTIC_SCALE_VIS * math.log(max(1.0, vis_m) / VIS_CRIT_M[VehicleClass.CIV])
            if _sigmoid(z_vis_ref) < cfg.hazard_latch_p_threshold:
                downwind_smoke = (along_act > -rad_act) & (along_act <= 15000.0) & (phi_act > 0.0)
                if np.any(downwind_smoke):
                    t_smk_max = float(np.max(ft_act[downwind_smoke]))
                    latest_impact_t = t_smk_max if latest_impact_t is None else max(latest_impact_t, t_smk_max)

    hard_smoke_block = cfg.use_smoke and (vis_m < VIS_CRIT_M[eff_cls])

    p_debris = 1.0
    in_post_front_debris = False
    if cfg.use_burnout:
        burned_here = (dist_raw - f_rad) <= cfg.debris_impact_margin_m
        if np.any(burned_here):
            most_recent_burn_age = float(np.min(ages_s[burned_here]))
            t_burn_max = float(np.max(f_t[burned_here]))
            if most_recent_burn_age <= tau_res + cfg.debris_clearance_s:
                u = min(1.0, max(0.0, (most_recent_burn_age - tau_res) / max(1.0, cfg.debris_clearance_s)))
                p0, p1 = DEBRIS_P_PASSABLE_RANGE[eff_cls]
                p_debris = float(p0 + (p1 - p0) * u)
                if most_recent_burn_age > tau_res:
                    in_post_front_debris = True
                latest_impact_t = t_burn_max if latest_impact_t is None else max(latest_impact_t, t_burn_max)

    p_passable = min(1.0, max(0.0, float(p_thermal * p_smoke * p_debris)))
    p_blocked = 1.0 - p_passable

    hard_debris_block = in_post_front_debris and (eff_cls == VehicleClass.CIV)
    blocked = bool(
        hard_thermal_block
        or hard_smoke_block
        or hard_debris_block
        or (p_passable < cfg.p_passable_block_threshold)
    )

    if hard_thermal_block:
        status = PassabilityStatus.BLOCKED
        dom_mech = thermal_mech
        spd = 0.0
    elif hard_smoke_block:
        status = PassabilityStatus.BLOCKED
        dom_mech = HazardMechanism.SMOKE_VIS
        spd = 0.0
    elif hard_debris_block:
        status = PassabilityStatus.POST_FRONT_DEBRIS
        dom_mech = HazardMechanism.DEBRIS_POST
        spd = 0.0
    elif blocked:
        status = PassabilityStatus.BLOCKED
        min_comp = min(p_thermal, p_smoke, p_debris)
        if p_thermal == min_comp:
            dom_mech = HazardMechanism.HEAT_CONV if max_delta >= 3.0 else HazardMechanism.HEAT_RAD
        elif p_smoke == min_comp:
            dom_mech = HazardMechanism.SMOKE_VIS
        else:
            dom_mech = HazardMechanism.DEBRIS_POST
        spd = 0.0
    elif in_post_front_debris:
        status = PassabilityStatus.POST_FRONT_DEBRIS
        dom_mech = HazardMechanism.DEBRIS_POST
        spd_deb = VAN_DEBRIS_SPEED_FACTOR if eff_cls == VehicleClass.VAN else ENG_DEBRIS_SPEED_FACTOR
        spd_vis = smoke_speed_factor(vis_m, VIS_CRIT_M[eff_cls]) if cfg.use_smoke else 1.0
        spd = round(min(spd_deb, spd_vis), 3)
    else:
        spd_raw = smoke_speed_factor(vis_m, VIS_CRIT_M[eff_cls]) if cfg.use_smoke else 1.0
        status = PassabilityStatus.DEGRADED_SPEED if spd_raw < 0.99 else PassabilityStatus.OPEN
        dom_mech = HazardMechanism.SMOKE_VIS if spd_raw < 0.99 else HazardMechanism.NONE
        spd = round(spd_raw, 3)

    hr_hi = max(cfg.human_review_prob_high, HUMAN_REVIEW_PROB_BAND[1], gp.p_passable_avoid_threshold)
    in_review_band = cfg.human_review_prob_low <= p_passable <= hr_hi
    in_avoid_band = (not blocked) and (p_passable < gp.p_passable_avoid_threshold)
    requires_human_review = bool(in_review_band or in_avoid_band)

    return PASS4Evaluation(
        vehicle_class=vehicle_class,
        blocked=blocked,
        status=status,
        dominant_mechanism=dom_mech,
        speed_factor=spd,
        p_passable=p_passable,
        p_blocked=p_blocked,
        telemetry_observed=True,
        requires_human_review=requires_human_review,
        delta_cb2022=round(max_delta, 3),
        radiant_flux_kw_m2=round(max_q_rad, 3),
        visibility_m=round(vis_m, 1),
        min_front_dist_m=round(min_active_front_dist, 1) if math.isfinite(min_active_front_dist) else float("inf"),
        active_sources_count=n_active,
        p_thermal=p_thermal,
        p_smoke=p_smoke,
        p_debris=p_debris,
        latest_impact_source_t_s=latest_impact_t,
        telemetry_age_s=telemetry_age_s,
    )


def summarize_pass4_pair(
    records: list[dict],
) -> dict:
    """Aggregate legacy vs G4 evaluations keyed by vehicle class and optional truth label."""
    out: dict = {"legacy": {}, "g4_physical": {}, "deltas": {}}
    for vc in ("CIV", "VAN", "ENG"):
        sub = [r for r in records if r["vehicle_class"] == vc]
        n = len(sub)
        if n == 0:
            continue
        leg_b = sum(1 for r in sub if r["legacy_blocked"])
        g4_b = sum(1 for r in sub if r["g4_blocked"])
        leg_hr = sum(1 for r in sub if r["legacy_human_review"])
        g4_hr = sum(1 for r in sub if r["g4_human_review"])
        g4_avoid = sum(1 for r in sub if (not r["g4_blocked"]) and (0.50 <= r["g4_p_passable"] < 0.70))
        flips_open_to_blocked = sum(1 for r in sub if (not r["legacy_blocked"]) and r["g4_blocked"])
        flips_blocked_to_open = sum(1 for r in sub if r["legacy_blocked"] and (not r["g4_blocked"]))
        pos = [r for r in sub if r.get("label_blocked") is True]
        neg = [r for r in sub if r.get("label_blocked") is False]

        def _cls_stats(key_b: str, key_p: str, key_hr: str, avoid_cnt: int) -> dict:
            d = {
                "n_eval": n,
                "blocked_count": sum(1 for r in sub if r[key_b]),
                "blocked_rate": round(sum(1 for r in sub if r[key_b]) / n, 4),
                "human_review_count": sum(1 for r in sub if r[key_hr]),
                "avoid_band_050_070_count": avoid_cnt,
                "mean_p_passable": round(float(np.mean([r[key_p] for r in sub])), 4),
            }
            if pos:
                tp = sum(1 for r in pos if r[key_b])
                d["n_pos"] = len(pos)
                d["tp"] = tp
                d["sensitivity"] = round(tp / len(pos), 4)
                d["fnr"] = round(1.0 - tp / len(pos), 4)
                d["pos_blocked_or_avoid_rate"] = round(
                    sum(1 for r in pos if r[key_b] or r[key_p] < 0.70) / len(pos), 4
                )
            if neg:
                tn = sum(1 for r in neg if not r[key_b])
                d["n_neg"] = len(neg)
                d["tn"] = tn
                d["specificity"] = round(tn / len(neg), 4)
                d["fpr"] = round(1.0 - tn / len(neg), 4)
            return d

        leg_avoid = sum(1 for r in sub if (not r["legacy_blocked"]) and (0.50 <= r["legacy_p_passable"] < 0.70))
        out["legacy"][vc] = _cls_stats("legacy_blocked", "legacy_p_passable", "legacy_human_review", leg_avoid)
        out["g4_physical"][vc] = _cls_stats("g4_blocked", "g4_p_passable", "g4_human_review", g4_avoid)
        out["deltas"][vc] = {
            "blocked_diff": g4_b - leg_b,
            "blocked_rate_diff": round((g4_b - leg_b) / n, 4),
            "human_review_diff": g4_hr - leg_hr,
            "flips_open_to_blocked": flips_open_to_blocked,
            "flips_blocked_to_open": flips_blocked_to_open,
        }
    return out


__all__ = [
    "G4Params",
    "G4_ASYMMETRIC_AVOID_P_THRESHOLD",
    "G4_MAX_TILT_DEG",
    "G4_WIDE_FLAME_LF_MULT",
    "G4_WIDE_FLAME_MIN_WIDTH_M",
    "Q_CRIT_G4_PHYSICAL_KW_M2",
    "evaluate_pass4_v3_mode",
    "summarize_pass4_pair",
    "tilted_wide_radiant_flux_vec",
]
