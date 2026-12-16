#!/usr/bin/env python3
"""Read-only root-cause diagnostic for the PASS-4 v2 `use_slope_wind=False` ablation.

Tests five quantitative hypotheses on Camp Fire 2018 (218 placed rows + 943 site-hours
+ 23 burnover sites) and March 2025 Korea (RD1-RD12, 386 unique cells x 157 steps):

  H1. Advection swamping (`adv_reach` saturation & 2x2 factorial with `use_slope_wind`)
  H2. Mechanism masking (smoke visibility & post-front / active debris)
  H3. Missing / flat terrain & slope-wind distributions (incl. Butler 2014 >30% check)
  H4. Expressway corridor bottleneck (`min_k` TCP span) masking on RD1-RD8 vs RD9-RD12
  H5. Wind / spatial resolution coarseness (`fire_radius_m`, DEM dz ambiguity, hourly wind)

All inputs are strictly read-only. Nothing in `src/`, `data_cache/`, `results/`, or
`results_exp6/PROTOCOL_EXP6_PASS4_V2.md` is modified. All numbers are strictly model
output in retrospective replay diagnostics.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.korean_fuel_physics import DEFAULT_FLAME_TEMP_K, FLAME_TEMP_HIGH_K  # noqa: E402
from src.pass4 import (  # noqa: E402
    BACK_SPREAD_RATIO,
    CAMPBELL_BUTLER_2022_DELTA,
    CONV_REACH_MULT,
    CONVECTIVE_ATTACH_LF_MULT,
    DEBRIS_P_PASSABLE_RANGE,
    DIRECT_IMPINGEMENT_LF_MULT,
    FLANK_SPREAD_RATIO,
    LOGISTIC_SCALE_FLUX,
    LOGISTIC_SCALE_SSD,
    LOGISTIC_SCALE_VIS,
    MIN_HEAD_SPREAD_MPS,
    Q_CRIT_KW_M2,
    THERMAL_SSD_MULT,
    UPHILL_CONVECTIVE_SLOPE_PCT,
    VIS_CRIT_M,
    WIND_SPREAD_RULE_FRAC,
    HazardMechanism,
    PASS4Config,
    PASS4Evaluation,
    VehicleClass,
    _sigmoid,
    _sigmoid_vec,
    campbell_butler_delta_vec,
    evaluate_corridor_tcp,
    evaluate_pass4_point,
    finite_flame_emissivity,
    flaming_burnout_multiplier,
    gaussian_puff_visibility_m,
    regime_flame_length_vec,
    solid_flame_radiant_flux_vec,
    wind_from_deg_to_downwind_unit,
)
from scripts.run_exp6_pass4_v2 import (  # noqa: E402
    CAMP_WIND_PATH,
    KOREA_DISCS_PATH,
    KOREA_KMA_PATH,
    KoreaTerrainDEM,
    KoreaKMAWind,
    TO_LL5179,
    TO_UTM10,
    _causal_slice_for_tick,
    calibration_metrics,
    load_camp_dataset,
    load_korea_dataset,
    wilson_ci,
)

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
PST = timezone(timedelta(hours=-8))
CLASSES = (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG)
CLS_NAMES = ("CIV", "VAN", "ENG")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def pct_stats(vals: np.ndarray | list[float], digits: int = 3) -> dict[str, Any]:
    arr = np.asarray(vals, dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return {"n": 0, "min": None, "p25": None, "median": None, "p75": None, "p95": None, "max": None, "mean": None}
    q = np.percentile(arr, [0, 25, 50, 75, 95, 100])
    return {
        "n": int(arr.size),
        "min": round(float(q[0]), digits),
        "p25": round(float(q[1]), digits),
        "median": round(float(q[2]), digits),
        "p75": round(float(q[3]), digits),
        "p95": round(float(q[4]), digits),
        "max": round(float(q[5]), digits),
        "mean": round(float(np.mean(arr)), digits),
    }


def circ_diff_deg(a: float, b: float) -> float:
    return abs((float(a) - float(b) + 180.0) % 360.0 - 180.0)


def share(num: int, den: int) -> float:
    return round(100.0 * num / den, 2) if den > 0 else 0.0


def fmt_cnt(num: int, den: int) -> str:
    return f"{num}/{den} ({share(num, den):.2f}%)" if den > 0 else "0/0 (N/A)"


def analytical_conv_reach_check() -> dict[str, Any]:
    """Check whether conv_reach * CONV_REACH_MULT can EVER exceed ssd_eff * THERMAL_SSD_MULT
    when eff_slope > 30% across the entire Campbell-Butler (2022) table and phi in [phi_min, 1.0]."""
    cfg = PASS4Config()
    phis = np.linspace(cfg.flaming_burnout_min_rel, 1.0, 200)
    worst_ratios: dict[str, Any] = {}
    for bc in ("low", "moderate", "extreme"):
        b_idx = {"low": 0, "moderate": 1, "extreme": 2}[bc]
        for is_crown in (False, True):
            lf = regime_flame_length_vec(cfg.byram_intensity_kw_m * phis, is_crown)
            conv = CONVECTIVE_ATTACH_LF_MULT * lf
            # Minimum Delta when eff_slope > 30% (slope_bin 2 or 3) across wind bins
            min_delta = min(
                CAMPBELL_BUTLER_2022_DELTA[w][b_idx][s]
                for w in range(3)
                for s in (2, 3)
            )
            ssd = 8.0 * cfg.vh_default_m * min_delta * np.sqrt(phis)
            for vc in CLASSES:
                ratio = (conv * CONV_REACH_MULT[vc]) / (ssd * THERMAL_SSD_MULT[vc])
                key = f"{bc}|{'crown' if is_crown else 'surf'}|{vc.name}"
                idx = int(np.argmax(ratio))
                worst_ratios[key] = {
                    "min_delta_gt30": min_delta,
                    "max_ratio_conv_over_ssd": round(float(ratio[idx]), 4),
                    "at_phi": round(float(phis[idx]), 4),
                    "conv_eff_m": round(float(conv[idx] * CONV_REACH_MULT[vc]), 2),
                    "ssd_eff_m": round(float(ssd[idx] * THERMAL_SSD_MULT[vc]), 2),
                    "d_impinge_m": round(float(DIRECT_IMPINGEMENT_LF_MULT * lf[idx]), 2),
                }
    return worst_ratios


def eval_point_full_diag(
    road_xy: tuple[float, float],
    t_eval_s: float,
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    *,
    wind_mps: float,
    wind_from_deg: float,
    road_elev_m: float | None = None,
    road_slope_pct: float = 0.0,
    fire_elev_m: np.ndarray | None = None,
    fire_radius_m: np.ndarray | None = None,
    fire_src: np.ndarray | None = None,
    cfg_base: PASS4Config = PASS4Config(),
    adv_on: bool = True,
) -> dict[str, Any]:
    """Compute exact PASS-4 v2 outputs for BOTH use_slope_wind in {True, False} across all 3
    vehicle classes for a single (road_xy, t_eval_s) and `adv_on`, plus rich internal arrays."""
    t_eval = float(t_eval_s)
    causal = fire_t_s <= t_eval
    if not np.any(causal):
        return {"observed": False, "n_active": 0}

    f_xy = fire_xy[causal]
    f_t = fire_t_s[causal]
    f_rad = np.full(len(f_t), 187.5, dtype=float) if fire_radius_m is None else fire_radius_m[causal]
    f_elev = None if fire_elev_m is None else fire_elev_m[causal]
    f_src = None if fire_src is None else fire_src[causal]

    ages_s = t_eval - f_t
    tau_res = float(cfg_base.flaming_residence_s)
    phi_all = flaming_burnout_multiplier(ages_s, cfg_base)
    active_mask = ages_s <= tau_res

    ux, uy = wind_from_deg_to_downwind_unit(wind_from_deg)
    rx = float(road_xy[0]) - f_xy[:, 0]
    ry = float(road_xy[1]) - f_xy[:, 1]
    dist = np.hypot(rx, ry)
    safe_dist = np.maximum(dist, 1.0)
    along = rx * ux + ry * uy
    cross = np.abs(-rx * uy + ry * ux)
    cos_w = along / safe_dist
    raw_dist_all = np.maximum(0.0, dist - f_rad)

    v_head = max(MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC * max(0.0, float(wind_mps)))
    if adv_on:
        dir_speed = np.where(
            cos_w >= 0.0,
            v_head * (FLANK_SPREAD_RATIO + (1.0 - FLANK_SPREAD_RATIO) * cos_w),
            v_head * (FLANK_SPREAD_RATIO + (BACK_SPREAD_RATIO - FLANK_SPREAD_RATIO) * (-cos_w)),
        )
        eff_age_adv = np.minimum(ages_s, cfg_base.advect_horizon_s)
        adv_reach = dir_speed * eff_age_adv
        eff_age_impact = np.minimum(ages_s, min(tau_res, cfg_base.advect_horizon_s))
        adv_reach_impact = dir_speed * eff_age_impact
    else:
        adv_reach = np.zeros_like(dist)
        adv_reach_impact = np.zeros_like(dist)

    front_dist_all = np.maximum(0.0, dist - f_rad - adv_reach)

    # Debris (identical across sw=T and sw=F)
    burned_here = (dist - f_rad - adv_reach_impact) <= cfg_base.debris_impact_margin_m
    burned_raw = (dist - f_rad) <= cfg_base.debris_impact_margin_m
    in_post_front_debris = False
    debris_u = None
    most_recent_burn_age = None
    debris_caused_only_by_adv = False
    p_debris_cls = {c: 1.0 for c in CLS_NAMES}
    if np.any(burned_here):
        most_recent_burn_age = float(np.min(ages_s[burned_here]))
        if most_recent_burn_age <= tau_res + cfg_base.debris_clearance_s:
            debris_u = min(1.0, max(0.0, (most_recent_burn_age - tau_res) / max(1.0, cfg_base.debris_clearance_s)))
            for vc in CLASSES:
                p0, p1 = DEBRIS_P_PASSABLE_RANGE[vc]
                p_debris_cls[vc.name] = float(p0 + (p1 - p0) * debris_u)
            if most_recent_burn_age > tau_res:
                in_post_front_debris = True
            # Check if any raw-impacting source would also trigger debris
            raw_recent = burned_raw & (ages_s <= tau_res + cfg_base.debris_clearance_s)
            debris_caused_only_by_adv = not bool(np.any(raw_recent))

    n_active = int(np.sum(active_mask))
    is_crown_now = cfg_base.is_crown_fire and (float(wind_mps) >= 4.5)
    eps_f = finite_flame_emissivity(cfg_base.flame_depth_m)
    t_flame = FLAME_TEMP_HIGH_K if (cfg_base.is_crown_fire and float(wind_mps) >= 8.9) else DEFAULT_FLAME_TEMP_K

    vis_m = 10000.0
    p_smoke_cls = {c: 1.0 for c in CLS_NAMES}
    hard_smoke_cls = {c: False for c in CLS_NAMES}

    out: dict[str, Any] = {
        "observed": True,
        "n_active": n_active,
        "wind_mps": float(wind_mps),
        "wind_from_deg": float(wind_from_deg),
        "in_post_front_debris": in_post_front_debris,
        "most_recent_burn_age": most_recent_burn_age,
        "debris_caused_only_by_adv": debris_caused_only_by_adv,
        "p_debris": p_debris_cls,
        "vis_m": vis_m,
        "p_smoke": p_smoke_cls,
        "hard_smoke": hard_smoke_cls,
        "by_sw": {True: {}, False: {}},
    }

    if n_active == 0:
        out["n_act_5km"] = 0
        out["any_fd_zero"] = False
        out["any_rd_zero"] = False
        out["any_fd_zero_adv_only"] = False
        out["any_fd_lt_imp"] = False
        out["any_rd_lt_imp"] = False
        out["any_fd_lt_imp_adv_only"] = False
        out["min_fd_any"] = float("inf")
        out["min_rd_any"] = float("inf")
        for sw in (True, False):
            for vc in CLASSES:
                cn = vc.name
                pd = p_debris_cls[cn]
                pp = pd
                h_deb = in_post_front_debris and (vc == VehicleClass.CIV)
                blk = bool(h_deb or pp < cfg_base.p_passable_block_threshold)
                dom = HazardMechanism.DEBRIS_POST.value if (h_deb or (blk and pd < 1.0) or in_post_front_debris) else HazardMechanism.NONE.value
                out["by_sw"][sw][cn] = {
                    "p_thermal": 1.0,
                    "p_passable": pp,
                    "hard_thermal": False,
                    "blocked": blk,
                    "dom_mech": dom,
                    "delta": 1.0,
                    "min_fd": float("inf"),
                    "q_rad": 0.0,
                    "band": "no_active",
                }
        return out

    d_act = dist[active_mask]
    fd_act = front_dist_all[active_mask]
    rd_act = raw_dist_all[active_mask]
    adv_act = adv_reach[active_mask]
    age_act = ages_s[active_mask]
    cos_act = cos_w[active_mask]
    along_act = along[active_mask]
    cross_act = cross[active_mask]
    rad_act = f_rad[active_mask]
    phi_act = phi_all[active_mask]
    xy_act = f_xy[active_mask]
    src_act = None if f_src is None else f_src[active_mask]

    ib_act = cfg_base.byram_intensity_kw_m * phi_act
    lf_act = regime_flame_length_vec(ib_act, is_crown_now)
    wf_act = np.maximum(20.0, 3.5 * lf_act)
    d_impinge = DIRECT_IMPINGEMENT_LF_MULT * lf_act

    if road_elev_m is not None and f_elev is not None:
        dz = float(road_elev_m) - f_elev[active_mask]
        path_slope = np.where(dz > 0.0, 100.0 * dz / np.maximum(d_act, 30.0), 0.0)
        eff_slope = np.where(dz >= 0.0, np.maximum(road_slope_pct, path_slope), 0.0)
    else:
        dz = None
        path_slope = np.zeros_like(d_act)
        eff_slope = np.where(cos_act > 0.0, max(0.0, float(road_slope_pct)), 0.0)

    eff_wind = float(wind_mps) * np.maximum(0.0, cos_act)
    deltas_t = campbell_butler_delta_vec(eff_slope, eff_wind, cfg_base.burn_condition)
    conv_reach_t = np.where(
        eff_slope > UPHILL_CONVECTIVE_SLOPE_PCT,
        CONVECTIVE_ATTACH_LF_MULT * lf_act,
        0.0,
    )
    deltas_f = np.ones_like(d_act)
    conv_reach_f = np.zeros_like(d_act)

    q_rad_act = solid_flame_radiant_flux_vec(
        distance_m=np.maximum(1.0, fd_act),
        flame_length_m=lf_act,
        front_width_m=wf_act,
        flame_temp_k=t_flame,
        emissivity=eps_f,
    )
    q_eff_t = q_rad_act * np.maximum(1.0, deltas_t / 1.5)
    q_eff_f = q_rad_act

    # Smoke
    if cfg_base.use_smoke:
        vis_m = gaussian_puff_visibility_m(
            along_wind_m=along_act,
            cross_wind_m=cross_act,
            wind_mps=wind_mps,
            emission_g_s=cfg_base.smoke_emission_g_s,
            source_radii_m=rad_act,
            source_intensity_scale=phi_act,
        )
        out["vis_m"] = vis_m
        for vc in CLASSES:
            z_vis = LOGISTIC_SCALE_VIS * math.log(max(1.0, vis_m) / VIS_CRIT_M[vc])
            p_smoke_cls[vc.name] = _sigmoid(z_vis)
            hard_smoke_cls[vc.name] = bool(vis_m < VIS_CRIT_M[vc])

    sqrt_phi = np.sqrt(phi_act)
    # Closest active disc stats (independent of vehicle class)
    near_fd_i = int(np.argmin(fd_act))
    near_rd_i = int(np.argmin(rd_act))
    out["min_fd_any"] = float(fd_act[near_fd_i])
    out["min_rd_any"] = float(rd_act[near_rd_i])
    out["any_fd_zero"] = bool(np.any(fd_act == 0.0))
    out["any_rd_zero"] = bool(np.any(rd_act == 0.0))
    out["any_fd_zero_adv_only"] = bool(np.any(fd_act == 0.0) and not np.any(rd_act == 0.0))
    out["any_fd_lt_imp"] = bool(np.any(fd_act < d_impinge))
    out["any_rd_lt_imp"] = bool(np.any(rd_act < d_impinge))
    out["any_fd_lt_imp_adv_only"] = bool(np.any(fd_act < d_impinge) and not np.any(rd_act < d_impinge))
    out["any_fd_le_imp"] = bool(np.any(fd_act <= d_impinge))
    out["any_rd_le_imp"] = bool(np.any(rd_act <= d_impinge))
    out["any_age_gt_3600"] = bool(np.any(age_act > 3600.0))
    out["any_age_gt_5400"] = bool(np.any(age_act > 5400.0))
    out["max_adv_reach_act"] = float(np.max(adv_act))
    out["all_deltas_eq1"] = bool(np.all(deltas_t == 1.0))

    # Active-set stats within 5 km for H3
    m5 = d_act <= 5000.0
    out["n_act_5km"] = int(np.sum(m5))
    if np.any(m5):
        out["max_delta_5km"] = float(np.max(deltas_t[m5]))
        out["max_slope_5km"] = float(np.max(eff_slope[m5]))
        out["max_ewind_5km"] = float(np.max(eff_wind[m5]))
        out["any_conv_5km"] = bool(np.any(conv_reach_t[m5] > 0.0))
    else:
        out["max_delta_5km"] = None
        out["max_slope_5km"] = None
        out["max_ewind_5km"] = None
        out["any_conv_5km"] = False

    def _source_snap(idx: int) -> dict[str, Any]:
        d_val = float(d_act[idx])
        r_val = float(rad_act[idx])
        c_val = float(np.clip(cos_act[idx], -1.0, 1.0))
        ang = math.degrees(math.acos(c_val))
        theta_blur = 180.0 if d_val <= r_val else math.degrees(math.asin(min(1.0, r_val / d_val)))
        return {
            "dist_m": d_val,
            "rad_m": r_val,
            "raw_dist_m": float(rd_act[idx]),
            "front_dist_m": float(fd_act[idx]),
            "adv_reach_m": float(adv_act[idx]),
            "age_s": float(age_act[idx]),
            "phi": float(phi_act[idx]),
            "lf_m": float(lf_act[idx]),
            "d_impinge_m": float(d_impinge[idx]),
            "cos_act": c_val,
            "angle_deg": ang,
            "theta_blur_deg": theta_blur,
            "dz_m": None if dz is None else float(dz[idx]),
            "path_slope_pct": float(path_slope[idx]),
            "road_slope_pct": float(road_slope_pct),
            "eff_slope_pct": float(eff_slope[idx]),
            "eff_wind_mps": float(eff_wind[idx]),
            "delta": float(deltas_t[idx]),
            "conv_reach_m": float(conv_reach_t[idx]),
            "src": None if src_act is None else str(src_act[idx]),
            "fx": float(xy_act[idx, 0]),
            "fy": float(xy_act[idx, 1]),
        }

    out["nearest_rd_src"] = _source_snap(near_rd_i)
    out["nearest_fd_src"] = _source_snap(near_fd_i)

    for vc in CLASSES:
        cn = vc.name
        m_ssd = THERMAL_SSD_MULT[vc]
        m_conv = CONV_REACH_MULT[vc]
        q_crit = Q_CRIT_KW_M2[vc]
        ssd_unit = 8.0 * cfg_base.vh_default_m * sqrt_phi * m_ssd

        # Reference d_therm at Delta = 1, 2, 3, 10 (with conv_reach included at Delta=10 upper bound)
        dt1 = np.maximum(d_impinge, ssd_unit * 1.0)
        dt2 = np.maximum(d_impinge, ssd_unit * 2.0)
        dt3 = np.maximum(d_impinge, ssd_unit * 3.0)
        dt10 = np.maximum(d_impinge, np.maximum(ssd_unit * 10.0, CONVECTIVE_ATTACH_LF_MULT * lf_act * m_conv))
        # Also include flux criterion at Delta=1 and Delta=10 for completeness
        blk_d1 = (fd_act <= dt1) | (q_rad_act >= q_crit)
        blk_d2 = (fd_act <= dt2) | (q_rad_act * (2.0 / 1.5) >= q_crit)
        blk_d3 = (fd_act <= dt3) | (q_rad_act * (3.0 / 1.5) >= q_crit)
        blk_d10 = (fd_act <= dt10) | (q_rad_act * (10.0 / 1.5) >= q_crit)
        flux_only_d1 = bool(np.any((q_rad_act >= q_crit) & (fd_act > dt1)))
        flux_only_d10 = bool(np.any((q_rad_act * (10.0 / 1.5) >= q_crit) & (fd_act > dt10)))

        # Mutual-exclusive thermal geometry regime (hierarchical across active sources)
        if np.any(rd_act == 0.0):
            band = "raw_fd_zero"
        elif np.any(fd_act == 0.0):
            band = "adv_fd_zero"
        elif np.any(fd_act < d_impinge):
            band = "raw_lt_impinge" if np.any(rd_act < d_impinge) else "adv_lt_impinge"
        elif np.any(blk_d1):
            band = "le_dtherm_1"
        elif np.any(blk_d2):
            band = "band_1_to_2"
        elif np.any(blk_d3):
            band = "band_2_to_3"
        elif np.any(blk_d10):
            band = "band_3_to_10"
        else:
            band = "gt_dtherm_10"

        for sw, deltas, conv_r, q_eff in (
            (True, deltas_t, conv_reach_t, q_eff_t),
            (False, deltas_f, conv_reach_f, q_eff_f),
        ):
            ssd_cls = 8.0 * cfg_base.vh_default_m * deltas * sqrt_phi * m_ssd
            conv_cls = conv_r * m_conv
            d_therm = np.maximum(d_impinge, np.maximum(ssd_cls, conv_cls))
            z_ssd = LOGISTIC_SCALE_SSD * (fd_act - d_therm) / np.maximum(25.0, d_therm)
            z_flux = LOGISTIC_SCALE_FLUX * np.log(q_crit / np.maximum(1.0e-3, q_eff))
            z_therm = np.minimum(z_ssd, z_flux)
            worst_i = int(np.argmin(z_therm))
            pt = float(_sigmoid(float(z_therm[worst_i])))
            ht = bool(z_therm[worst_i] <= 0.0)
            ps = p_smoke_cls[cn]
            pd = p_debris_cls[cn]
            pp = min(1.0, max(0.0, pt * ps * pd))
            hs = hard_smoke_cls[cn]
            hd = in_post_front_debris and (vc == VehicleClass.CIV)
            blk = bool(ht or hs or hd or pp < cfg_base.p_passable_block_threshold)
            max_delta = float(deltas[worst_i])
            if ht:
                dom = HazardMechanism.HEAT_CONV.value if (sw and (eff_slope[worst_i] > UPHILL_CONVECTIVE_SLOPE_PCT or max_delta >= 3.0)) else HazardMechanism.HEAT_RAD.value
            elif hs:
                dom = HazardMechanism.SMOKE_VIS.value
            elif hd:
                dom = HazardMechanism.DEBRIS_POST.value
            elif blk:
                mc = min(pt, ps, pd)
                if pt == mc:
                    dom = HazardMechanism.HEAT_CONV.value if (sw and max_delta >= 3.0) else HazardMechanism.HEAT_RAD.value
                elif ps == mc:
                    dom = HazardMechanism.SMOKE_VIS.value
                else:
                    dom = HazardMechanism.DEBRIS_POST.value
            elif in_post_front_debris:
                dom = HazardMechanism.DEBRIS_POST.value
            else:
                dom = HazardMechanism.SMOKE_VIS.value if vis_m < 300.0 else HazardMechanism.NONE.value

            entry: dict[str, Any] = {
                "p_thermal": pt,
                "p_passable": pp,
                "hard_thermal": ht,
                "blocked": blk,
                "dom_mech": dom,
                "delta": max_delta,
                "min_fd": float(fd_act[worst_i]),
                "q_rad": float(q_rad_act[worst_i]),
                "z_ssd": float(z_ssd[worst_i]),
                "z_flux": float(z_flux[worst_i]),
                "flux_binds_worst": bool(z_flux[worst_i] < z_ssd[worst_i] - 1e-12),
                "flux_binds_any": bool(np.any(z_flux < z_ssd - 1e-12)),
                "conv_binds_any": bool(np.any(conv_cls > np.maximum(d_impinge, ssd_cls) + 1e-12)),
                "impinge_binds_worst": bool(d_impinge[worst_i] > np.maximum(ssd_cls[worst_i], conv_cls[worst_i]) + 1e-12),
                "d_therm_worst": float(d_therm[worst_i]),
                "band": band,
                "flux_only_d1": flux_only_d1,
                "flux_only_d10": flux_only_d10,
                "worst_i": worst_i,
            }
            if sw and cn == "CIV":
                entry["worst_src"] = _source_snap(worst_i)
            out["by_sw"][sw][cn] = entry

    return out


def verify_against_pass4_point(
    camp: dict[str, Any],
    kor: dict[str, Any],
) -> dict[str, Any]:
    """Verify eval_point_full_diag matches src.pass4.evaluate_pass4_point exactly."""
    max_p_err = 0.0
    max_pt_err = 0.0
    mismatches = 0
    checked = 0
    fxy = camp["fire_strict_xy"]
    ft = camp["fire_strict_t_s"]
    cw = camp["wind"]
    for adv_on in (True, False):
        cfg_t = PASS4Config(use_directional_advection=adv_on, use_slope_wind=True)
        cfg_f = PASS4Config(use_directional_advection=adv_on, use_slope_wind=False)
        for r in camp["placed_rows"]:
            ws, wd = cw.at(r["t_s"])
            diag = eval_point_full_diag((r["x"], r["y"]), r["t_s"], fxy, ft, wind_mps=ws, wind_from_deg=wd, adv_on=adv_on)
            for sw, cfg in ((True, cfg_t), (False, cfg_f)):
                for vc in CLASSES:
                    ev = evaluate_pass4_point((r["x"], r["y"]), r["t_s"], fxy, ft, wind_mps=ws, wind_from_deg=wd, vehicle_class=vc, cfg=cfg)
                    d = diag["by_sw"][sw][vc.name]
                    checked += 1
                    pe = abs(ev.p_passable - d["p_passable"])
                    pte = abs(ev.p_thermal - d["p_thermal"])
                    max_p_err = max(max_p_err, pe)
                    max_pt_err = max(max_pt_err, pte)
                    if ev.blocked != d["blocked"] or ev.dominant_mechanism.value != d["dom_mech"] or pe > 1e-12 or pte > 1e-12:
                        mismatches += 1

    # Also check a strided sample of Korea cells across peak timestamps (incl. steep local & expressway)
    uniq = list({p["cell_id"]: p for c in kor["corridors"] for p in c["points"]}.values())
    t_start = datetime(2025, 3, 25, 6, 0, tzinfo=KST).astimezone(UTC).timestamp()
    sample_ti = [20, 40, 54, 60, 66, 72, 75, 78, 84, 96, 120]
    cfg_base = PASS4Config()
    for adv_on in (True, False):
        cfg_t = PASS4Config(use_directional_advection=adv_on, use_slope_wind=True)
        cfg_f = PASS4Config(use_directional_advection=adv_on, use_slope_wind=False)
        for ti in sample_ti:
            t_s = t_start + 600.0 * ti
            sxy, st, srad, sel = _causal_slice_for_tick(kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kor["disc_elev"], t_s, cfg_base)
            for p in uniq[::10]:
                ws, wd = kor["wind"].at(t_s, p["xy"])
                diag = eval_point_full_diag(
                    p["xy"], t_s, sxy, st, wind_mps=ws, wind_from_deg=wd,
                    road_elev_m=p["elev_m"], road_slope_pct=p["slope_pct"],
                    fire_elev_m=sel, fire_radius_m=srad, adv_on=adv_on,
                )
                for sw, cfg in ((True, cfg_t), (False, cfg_f)):
                    for vc in CLASSES:
                        ev = evaluate_pass4_point(
                            p["xy"], t_s, sxy, st, wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                            road_elev_m=p["elev_m"], road_slope_pct=p["slope_pct"],
                            fire_elev_m=sel, fire_radius_m=srad, cfg=cfg,
                        )
                        d = diag["by_sw"][sw][vc.name]
                        checked += 1
                        pe = abs(ev.p_passable - d["p_passable"])
                        pte = abs(ev.p_thermal - d["p_thermal"])
                        max_p_err = max(max_p_err, pe)
                        max_pt_err = max(max_pt_err, pte)
                        if ev.blocked != d["blocked"] or ev.dominant_mechanism.value != d["dom_mech"] or pe > 1e-12 or pte > 1e-12:
                            mismatches += 1

    return {"checked": checked, "mismatches": mismatches, "max_p_err": max_p_err, "max_pt_err": max_pt_err}


def summarize_h2_masking(diags: list[dict[str, Any]], cls_getter) -> dict[str, Any]:
    """Summarize H2 (mechanism masking) on a list of eval_point_full_diag dicts."""
    n_tot = len(diags)
    n_act = 0
    dp_gt_001 = dp_gt_010 = dp_gt_020 = 0
    ht_flip = 0
    either_flip_or_010 = 0

    def _bucket() -> Counter:
        return Counter()

    m_ht = _bucket()
    m_dp010 = _bucket()
    m_either = _bucket()
    all_blk_sw_t = 0
    all_blk_sw_f = 0
    dom_mech_flip = 0
    blk_flip_f_to_t = 0
    blk_flip_t_to_f = 0
    max_dp = 0.0
    max_dpt = 0.0

    for d in diags:
        if not d["observed"] or d["n_active"] == 0:
            continue
        n_act += 1
        cn = cls_getter(d)
        et = d["by_sw"][True][cn]
        ef = d["by_sw"][False][cn]
        dpt = abs(ef["p_thermal"] - et["p_thermal"])
        dp = abs(ef["p_passable"] - et["p_passable"])
        max_dpt = max(max_dpt, dpt)
        max_dp = max(max_dp, dp)
        if et["blocked"]:
            all_blk_sw_t += 1
        if ef["blocked"]:
            all_blk_sw_f += 1
        if et["blocked"] and not ef["blocked"]:
            blk_flip_f_to_t += 1
        if ef["blocked"] and not et["blocked"]:
            blk_flip_t_to_f += 1
        if et["dom_mech"] != ef["dom_mech"]:
            dom_mech_flip += 1

        is_dp001 = dpt > 0.01
        is_dp010 = dpt > 0.10
        is_dp020 = dpt > 0.20
        is_ht_flip = et["hard_thermal"] and not ef["hard_thermal"]
        if is_dp001:
            dp_gt_001 += 1
        if is_dp010:
            dp_gt_010 += 1
        if is_dp020:
            dp_gt_020 += 1
        if is_ht_flip:
            ht_flip += 1
        is_either = is_dp010 or is_ht_flip
        if is_either:
            either_flip_or_010 += 1

        hs = d["hard_smoke"][cn]
        hd = d["in_post_front_debris"] and (cn == "CIV")
        p_deb_lt50 = d["p_debris"][cn] < 0.50
        p_deb_active_lt50 = p_deb_lt50 and (not d["in_post_front_debris"])
        joint_sd_lt50 = (d["p_smoke"][cn] * d["p_debris"][cn]) < 0.50
        already_blk_f = ef["blocked"]
        already_ht_f = ef["hard_thermal"]
        still_open_t = not et["blocked"]
        joint_f_soft = (not already_ht_f) and (not hs) and (not hd) and already_blk_f
        blk_flipped = et["blocked"] and (not ef["blocked"])

        def _rec(b: Counter) -> None:
            b["n"] += 1
            if already_blk_f:
                b["already_blocked_swF"] += 1
            if already_ht_f:
                b["already_hard_thermal_swF"] += 1
            if hs:
                b["hard_smoke"] += 1
            if hd:
                b["hard_debris_post"] += 1
            if p_deb_lt50:
                b["p_debris_lt_0.5"] += 1
            if p_deb_active_lt50:
                b["p_debris_lt_0.5_active_age"] += 1
            if hs or hd:
                b["hard_smoke_or_hard_debris"] += 1
            if hs and not hd:
                b["hard_smoke_only"] += 1
            if hd and not hs:
                b["hard_debris_only"] += 1
            if hs and hd:
                b["both_hard_smoke_and_debris"] += 1
            if hs or p_deb_lt50:
                b["hard_smoke_or_p_debris_lt_0.5"] += 1
            if joint_sd_lt50:
                b["smoke_times_debris_lt_0.5"] += 1
            if joint_f_soft:
                b["soft_joint_blocked_swF"] += 1
            if still_open_t:
                b["stays_open_even_swT"] += 1
            if blk_flipped:
                b["blocked_flips_F_to_T"] += 1

        if is_ht_flip:
            _rec(m_ht)
        if is_dp010:
            _rec(m_dp010)
        if is_either:
            _rec(m_either)

    return {
        "n_total": n_tot,
        "n_active_gt0": n_act,
        "blocked_swT_active": all_blk_sw_t,
        "blocked_swF_active": all_blk_sw_f,
        "blocked_flip_F_to_T": blk_flip_f_to_t,
        "blocked_flip_T_to_F": blk_flip_t_to_f,
        "dom_mech_flip": dom_mech_flip,
        "dpt_gt_0.01": dp_gt_001,
        "dpt_gt_0.10": dp_gt_010,
        "dpt_gt_0.20": dp_gt_020,
        "ht_flip_F_to_T": ht_flip,
        "either_dpt010_or_ht_flip": either_flip_or_010,
        "max_dpt": round(max_dpt, 5),
        "max_dp": round(max_dp, 5),
        "on_ht_flip": dict(m_ht),
        "on_dpt_gt_0.10": dict(m_dp010),
        "on_either": dict(m_either),
    }


def summarize_h1_bands(diags: list[dict[str, Any]], cls_name: str, subset_mask=None) -> dict[str, Any]:
    bands: Counter[str] = Counter()
    blk_bands: Counter[str] = Counter()
    blk_bands_swF: Counter[str] = Counter()
    ht_bands: Counter[str] = Counter()
    dom_blk: Counter[str] = Counter()
    n_tot = 0
    n_act = 0
    n_blk = 0
    n_blk_act = 0
    n_blk_fd0 = 0
    n_blk_rd0 = 0
    n_blk_fd0_adv_only = 0
    n_blk_lt_imp = 0
    n_blk_rd_lt_imp = 0
    n_blk_lt_imp_adv_only = 0
    n_blk_debris_adv_only = 0
    n_blk_debris_no_act = 0
    n_blk_debris_no_act_adv_only = 0
    flux_binds_worst = 0
    ht_flux_binds = 0
    ht_flux_only = 0
    flux_binds_any = 0
    conv_binds_any = 0
    impinge_binds_worst = 0
    flux_only_d1 = 0
    flux_only_d10 = 0
    all_deltas_eq1_n = 0

    for d in diags:
        if subset_mask is not None and not subset_mask(d):
            continue
        if not d["observed"]:
            continue
        n_tot += 1
        et = d["by_sw"][True][cls_name]
        ef = d["by_sw"][False][cls_name]
        b = et["band"]
        bands[b] += 1
        if ef["blocked"]:
            blk_bands_swF[b] += 1
        if d["n_active"] > 0:
            n_act += 1
            if et["flux_binds_worst"]:
                flux_binds_worst += 1
            if et["hard_thermal"] and et["flux_binds_worst"]:
                ht_flux_binds += 1
            if et["z_flux"] <= 0.0 and et["z_ssd"] > 0.0:
                ht_flux_only += 1
            if et["flux_binds_any"]:
                flux_binds_any += 1
            if et["conv_binds_any"]:
                conv_binds_any += 1
            if et["impinge_binds_worst"]:
                impinge_binds_worst += 1
            if et["flux_only_d1"]:
                flux_only_d1 += 1
            if et["flux_only_d10"]:
                flux_only_d10 += 1
            if d.get("all_deltas_eq1", False):
                all_deltas_eq1_n += 1
        if et["blocked"]:
            n_blk += 1
            blk_bands[b] += 1
            dom_blk[et["dom_mech"]] += 1
            if et["hard_thermal"]:
                ht_bands[b] += 1
            if d["debris_caused_only_by_adv"] and d["p_debris"][cls_name] < 0.50:
                n_blk_debris_adv_only += 1
            if d["n_active"] > 0:
                n_blk_act += 1
                if d["any_fd_zero"]:
                    n_blk_fd0 += 1
                if d["any_rd_zero"]:
                    n_blk_rd0 += 1
                if d["any_fd_zero_adv_only"]:
                    n_blk_fd0_adv_only += 1
                if d["any_fd_lt_imp"]:
                    n_blk_lt_imp += 1
                if d["any_rd_lt_imp"]:
                    n_blk_rd_lt_imp += 1
                if d["any_fd_lt_imp_adv_only"]:
                    n_blk_lt_imp_adv_only += 1
            else:
                n_blk_debris_no_act += 1
                if d["debris_caused_only_by_adv"]:
                    n_blk_debris_no_act_adv_only += 1

    return {
        "n_obs": n_tot,
        "n_active_gt0": n_act,
        "n_blocked_swT": n_blk,
        "n_blocked_active_gt0": n_blk_act,
        "n_blocked_no_active_debris": n_blk_debris_no_act,
        "n_blocked_no_active_debris_adv_only": n_blk_debris_no_act_adv_only,
        "n_blocked_debris_adv_only_any": n_blk_debris_adv_only,
        "blocked_any_fd_zero": n_blk_fd0,
        "blocked_any_rd_zero": n_blk_rd0,
        "blocked_any_fd_zero_adv_only": n_blk_fd0_adv_only,
        "blocked_any_fd_lt_impinge": n_blk_lt_imp,
        "blocked_any_rd_lt_impinge": n_blk_rd_lt_imp,
        "blocked_any_fd_lt_impinge_adv_only": n_blk_lt_imp_adv_only,
        "bands_all": dict(bands),
        "bands_blocked": dict(blk_bands),
        "bands_blocked_swF": dict(blk_bands_swF),
        "bands_hard_thermal": dict(ht_bands),
        "dom_mech_blocked": dict(dom_blk),
        "flux_binds_worst_n": flux_binds_worst,
        "ht_flux_binds_n": ht_flux_binds,
        "ht_flux_only_n": ht_flux_only,
        "flux_binds_any_n": flux_binds_any,
        "conv_binds_any_n": conv_binds_any,
        "impinge_binds_worst_n": impinge_binds_worst,
        "flux_only_d1_n": flux_only_d1,
        "flux_only_d10_n": flux_only_d10,
        "all_deltas_eq1_n": all_deltas_eq1_n,
    }


def summarize_h3_dist(diags: list[dict[str, Any]], label: str) -> dict[str, Any]:
    eff_slopes, path_slopes, road_slopes, eff_winds, amb_winds, deltas = [], [], [], [], [], []
    conv_gt0 = 0
    conv_gt0_from_road_only = 0
    conv_gt0_from_path = 0
    dz_pos = dz_zero = dz_neg = 0
    delta_hist: Counter[float] = Counter()
    max_delta_5km = []
    any_conv_5km = 0
    n_5km = 0
    adv_reach_worst = []
    cos_gt0 = 0
    cos_gt0_dz_pos = 0
    n_act = 0
    for d in diags:
        if not d["observed"] or d["n_active"] == 0:
            continue
        n_act += 1
        ws = d["by_sw"][True]["CIV"]["worst_src"]
        eff_slopes.append(ws["eff_slope_pct"])
        path_slopes.append(ws["path_slope_pct"])
        road_slopes.append(ws["road_slope_pct"])
        eff_winds.append(ws["eff_wind_mps"])
        amb_winds.append(d["wind_mps"])
        deltas.append(ws["delta"])
        delta_hist[ws["delta"]] += 1
        adv_reach_worst.append(ws["adv_reach_m"])
        if ws["conv_reach_m"] > 0.0:
            conv_gt0 += 1
            if ws["path_slope_pct"] > UPHILL_CONVECTIVE_SLOPE_PCT:
                conv_gt0_from_path += 1
            else:
                conv_gt0_from_road_only += 1
        if ws["dz_m"] is not None:
            if ws["dz_m"] > 0.0:
                dz_pos += 1
            elif ws["dz_m"] < 0.0:
                dz_neg += 1
            else:
                dz_zero += 1
        if ws["cos_act"] > 0.0:
            cos_gt0 += 1
            if ws["dz_m"] is not None and ws["dz_m"] > 0.0:
                cos_gt0_dz_pos += 1
        if d["n_act_5km"] > 0:
            n_5km += 1
            max_delta_5km.append(d["max_delta_5km"])
            if d["any_conv_5km"]:
                any_conv_5km += 1
    return {
        "label": label,
        "n_active_gt0": n_act,
        "eff_slope_pct": pct_stats(eff_slopes, 2),
        "path_slope_pct": pct_stats(path_slopes, 2),
        "road_slope_pct": pct_stats(road_slopes, 2),
        "eff_wind_mps": pct_stats(eff_winds, 3),
        "ambient_wind_mps": pct_stats(amb_winds, 3),
        "deltas": pct_stats(deltas, 2),
        "delta_counts": {str(k): int(v) for k, v in sorted(delta_hist.items())},
        "delta_eq_1_n": int(delta_hist.get(1.0, 0)),
        "delta_gt_1_n": int(n_act - delta_hist.get(1.0, 0)),
        "conv_reach_gt0_n": conv_gt0,
        "conv_reach_gt0_pct": share(conv_gt0, n_act),
        "conv_gt0_from_path_gt30": conv_gt0_from_path,
        "conv_gt0_from_road_slope_only": conv_gt0_from_road_only,
        "dz_pos": dz_pos,
        "dz_zero": dz_zero,
        "dz_neg": dz_neg,
        "cos_gt0": cos_gt0,
        "cos_gt0_and_dz_pos": cos_gt0_dz_pos,
        "n_with_act_5km": n_5km,
        "max_delta_5km": pct_stats(max_delta_5km, 2),
        "any_conv_5km_n": any_conv_5km,
        "adv_reach_worst_m": pct_stats(adv_reach_worst, 1),
        "amb_wind_bins": {
            "le_4.5": int(sum(w <= 4.5 for w in amb_winds)),
            "4.5_to_8.9": int(sum(4.5 < w <= 8.9 for w in amb_winds)),
            "gt_8.9": int(sum(w > 8.9 for w in amb_winds)),
        },
    }


def dem_disc_elev_range(dem: KoreaTerrainDEM, fx: float, fy: float, r_m: float) -> tuple[float, float, float]:
    """Sample elevation (min, center, max) inside a circular fire disc of radius r_m in EPSG:5179."""
    # Sample center + 2 concentric rings (8 + 16 angles) = 25 points (deterministic, fast)
    pts = [(fx, fy)]
    for frac, n_ang in ((0.5, 8), (1.0, 16)):
        rr = frac * r_m
        for k in range(n_ang):
            ang = 2.0 * math.pi * k / n_ang
            pts.append((fx + rr * math.cos(ang), fy + rr * math.sin(ang)))
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    lons, lats = TO_LL5179.transform(xs, ys)
    es = [dem.elev_m(float(lo), float(la)) for lo, la in zip(lons, lats)]
    return min(es), es[0], max(es)


# ---------------------------------------------------------------------------
# Main Camp Fire Diagnostics
# ---------------------------------------------------------------------------

def diagnose_camp(camp: dict[str, Any]) -> dict[str, Any]:
    rows = camp["placed_rows"]
    blocked_rows = [r for r in rows if not r["is_passable"]]
    passable_rows = [r for r in rows if r["is_passable"]]
    fxy = camp["fire_strict_xy"]
    ft = camp["fire_strict_t_s"]
    wind = camp["wind"]
    hourly_min = [420.0 + 60.0 * h for h in range(41)]

    # 1. Compute diags for adv=True and adv=False on 218 rows and 943 site-hours
    diags_218: dict[bool, list[dict[str, Any]]] = {}
    diags_943: dict[bool, list[dict[str, Any]]] = {}
    for adv_on in (True, False):
        d218 = []
        for r in rows:
            ws, wd = wind.at(r["t_s"])
            d = eval_point_full_diag((r["x"], r["y"]), r["t_s"], fxy, ft, wind_mps=ws, wind_from_deg=wd, adv_on=adv_on)
            d["meta"] = r
            d218.append(d)
        diags_218[adv_on] = d218

        d943 = []
        for r in passable_rows:
            for hm in hourly_min:
                ts = hm * 60.0
                ws, wd = wind.at(ts)
                d = eval_point_full_diag((r["x"], r["y"]), ts, fxy, ft, wind_mps=ws, wind_from_deg=wd, adv_on=adv_on)
                d["meta"] = {"obs_id": r["obs_id"], "hm": hm, "matched_vc": r["matched_vc"], "x": r["x"], "y": r["y"], "t_s": ts}
                d943.append(d)
        diags_943[adv_on] = d943

    # 2. 2x2 factorial
    factorial: dict[str, Any] = {}
    for adv_on in (True, False):
        for sw_on in (True, False):
            key = f"adv={int(adv_on)}_sw={int(sw_on)}"
            hits = {c: 0 for c in CLS_NAMES}
            spec_ok = {c: 0 for c in CLS_NAMES}
            probs_cls = {c: [] for c in CLS_NAMES}
            labels = []
            cm_ok = 0
            cm_probs = []
            dom_blk = {c: Counter() for c in CLS_NAMES}
            for d in diags_218[adv_on]:
                r = d["meta"]
                labels.append(1 if r["is_passable"] else 0)
                for c in CLS_NAMES:
                    ev = d["by_sw"][sw_on][c]
                    probs_cls[c].append(ev["p_passable"])
                    if not r["is_passable"]:
                        if ev["blocked"]:
                            hits[c] += 1
                            dom_blk[c][ev["dom_mech"]] += 1
                    else:
                        if not ev["blocked"]:
                            spec_ok[c] += 1
                vc_m = r["matched_vc"].name if r["is_passable"] else "CIV"
                evm = d["by_sw"][sw_on][vc_m]
                cm_probs.append(evm["p_passable"])
                if r["is_passable"] and not evm["blocked"]:
                    cm_ok += 1

            fb = {c: 0 for c in CLS_NAMES}
            fb["class_matched"] = 0
            for d in diags_943[adv_on]:
                mvc = d["meta"]["matched_vc"].name
                for c in CLS_NAMES:
                    if d["by_sw"][sw_on][c]["blocked"]:
                        fb[c] += 1
                        if c == mvc:
                            fb["class_matched"] += 1

            # Burnovers (23 sites)
            cfg = PASS4Config(use_directional_advection=adv_on, use_slope_wind=sw_on)
            bo_t = bo_t30 = 0
            for bo in camp["burnovers"]:
                ws_t, wd_t = wind.at(bo["t0_s"])
                if evaluate_pass4_point(bo["xy"], bo["t0_s"], bo["fire_xy"], bo["fire_t_s"], wind_mps=ws_t, wind_from_deg=wd_t, vehicle_class=VehicleClass.CIV, cfg=cfg).blocked:
                    bo_t += 1
                ws_30, wd_30 = wind.at(bo["t0_s"] - 1800.0)
                if evaluate_pass4_point(bo["xy"], bo["t0_s"] - 1800.0, bo["fire_xy"], bo["fire_t_s"], wind_mps=ws_30, wind_from_deg=wd_30, vehicle_class=VehicleClass.CIV, cfg=cfg).blocked:
                    bo_t30 += 1

            cal_cm = calibration_metrics(cm_probs, labels)
            cal_civ = calibration_metrics(probs_cls["CIV"], labels)
            factorial[key] = {
                "hits_195": hits,
                "sens_civ": round(hits["CIV"] / 195.0, 4),
                "spec_23": spec_ok,
                "cm_spec_23": cm_ok,
                "cm_spec_rate": round(cm_ok / 23.0, 4),
                "fb_hours_943": fb,
                "cm_brier": cal_cm["brier"],
                "cm_bal_brier": cal_cm["balanced_brier"],
                "cm_ece": cal_cm["ece"],
                "civ_brier": cal_civ["brier"],
                "bo_at_t": bo_t,
                "bo_at_t30": bo_t30,
                "dom_mech_blocked_civ": dict(dom_blk["CIV"]),
            }

    # 3. H1 bands (218 all, 195 blocked, 23 passable, 943 site-hours) for adv=T and adv=F
    h1 = {}
    for adv_on in (True, False):
        tag = f"adv={int(adv_on)}"
        h1[tag] = {
            "218_all": {c: summarize_h1_bands(diags_218[adv_on], c) for c in CLS_NAMES},
            "195_blocked": {c: summarize_h1_bands(diags_218[adv_on], c, lambda d: not d["meta"]["is_passable"]) for c in CLS_NAMES},
            "943_site_hours": {c: summarize_h1_bands(diags_943[adv_on], c) for c in CLS_NAMES},
        }

    # 4. H2 masking
    h2 = {}
    for adv_on in (True, False):
        tag = f"adv={int(adv_on)}"
        h2[tag] = {
            "218_CIV": summarize_h2_masking(diags_218[adv_on], lambda _d: "CIV"),
            "218_VAN": summarize_h2_masking(diags_218[adv_on], lambda _d: "VAN"),
            "218_ENG": summarize_h2_masking(diags_218[adv_on], lambda _d: "ENG"),
            "218_CM": summarize_h2_masking(diags_218[adv_on], lambda d: d["meta"]["matched_vc"].name if d["meta"]["is_passable"] else "CIV"),
            "943_CIV": summarize_h2_masking(diags_943[adv_on], lambda _d: "CIV"),
            "943_VAN": summarize_h2_masking(diags_943[adv_on], lambda _d: "VAN"),
            "943_ENG": summarize_h2_masking(diags_943[adv_on], lambda _d: "ENG"),
            "943_CM": summarize_h2_masking(diags_943[adv_on], lambda d: d["meta"]["matched_vc"].name),
        }

    # Exact flipped / affected rows on Camp 218 (CIV, adv=True) and 943 (CIV/CM, adv=True)
    flipped_218 = []
    for d in diags_218[True]:
        if not d["observed"] or d["n_active"] == 0:
            continue
        et = d["by_sw"][True]["CIV"]
        ef = d["by_sw"][False]["CIV"]
        dpt = ef["p_thermal"] - et["p_thermal"]
        if dpt > 0.10 or (et["hard_thermal"] != ef["hard_thermal"]) or (et["blocked"] != ef["blocked"]):
            ws = et["worst_src"]
            flipped_218.append({
                "obs_id": d["meta"]["obs_id"],
                "time": f"{d['meta']['day']} {d['meta']['time']}",
                "is_passable": d["meta"]["is_passable"],
                "matched_vc": d["meta"]["matched_vc"].name,
                "wind_mps": round(d["wind_mps"], 2),
                "eff_wind_mps": round(ws["eff_wind_mps"], 2),
                "delta": ws["delta"],
                "dist_m": round(ws["dist_m"], 1),
                "raw_dist_m": round(ws["raw_dist_m"], 1),
                "adv_reach_m": round(ws["adv_reach_m"], 1),
                "fd_m": round(ws["front_dist_m"], 1),
                "dt_T": round(et["d_therm_worst"], 1),
                "dt_F": round(ef["d_therm_worst"], 1),
                "pt_T": round(et["p_thermal"], 3),
                "pt_F": round(ef["p_thermal"], 3),
                "ht_T": et["hard_thermal"],
                "ht_F": ef["hard_thermal"],
                "ps": round(d["p_smoke"]["CIV"], 3),
                "pd": round(d["p_debris"]["CIV"], 3),
                "hs": d["hard_smoke"]["CIV"],
                "hd": d["in_post_front_debris"],
                "blk_T": et["blocked"],
                "blk_F": ef["blocked"],
                "pp_T": round(et["p_passable"], 3),
                "pp_F": round(ef["p_passable"], 3),
                "band": et["band"],
            })

    flipped_943_cm = []
    for d in diags_943[True]:
        if not d["observed"] or d["n_active"] == 0:
            continue
        mvc = d["meta"]["matched_vc"].name
        et = d["by_sw"][True][mvc]
        ef = d["by_sw"][False][mvc]
        if et["blocked"] != ef["blocked"]:
            flipped_943_cm.append({
                "obs_id": d["meta"]["obs_id"],
                "hm": d["meta"]["hm"],
                "vc": mvc,
                "wind_mps": round(d["wind_mps"], 2),
                "delta": et["delta"],
                "fd_m": round(et["min_fd"], 1),
                "pt_T": round(et["p_thermal"], 3),
                "pt_F": round(ef["p_thermal"], 3),
                "ps": round(d["p_smoke"][mvc], 3),
                "pd": round(d["p_debris"][mvc], 3),
                "pp_T": round(et["p_passable"], 3),
                "pp_F": round(ef["p_passable"], 3),
                "blk_T": et["blocked"],
                "blk_F": ef["blocked"],
                "band": et["band"],
            })

    # Also check strict 500 m holdout minimum raw distance for active sources on Camp 218
    min_raw_218_act = [d["min_rd_any"] for d in diags_218[False] if d["observed"] and d["n_active"] > 0]
    min_dist_218_act = [d["nearest_rd_src"]["dist_m"] for d in diags_218[False] if d["observed"] and d["n_active"] > 0]

    # 5. H3 distributions
    h3 = {
        "218_all": summarize_h3_dist(diags_218[True], "Camp 218"),
        "195_blocked": summarize_h3_dist([d for d in diags_218[True] if not d["meta"]["is_passable"]], "Camp 195 blocked"),
        "943_site_hours": summarize_h3_dist(diags_943[True], "Camp 943 site-hours"),
        "218_adv0": summarize_h3_dist(diags_218[False], "Camp 218 (adv=0)"),
    }

    # 6. H5 resolution coarseness at exact 195 blocked timestamps
    cw_raw = json.loads(CAMP_WIND_PATH.read_text(encoding="utf-8"))
    wx, wy = TO_UTM10.transform(float(cw_raw["longitude"]), float(cw_raw["latitude"]))
    stn_dists = [math.hypot(r["x"] - wx, r["y"] - wy) / 1000.0 for r in blocked_rows]
    h5_cos_gt0 = h5_cos_gt_0707 = 0
    h5_inside_rad = h5_within_2rad = h5_blur_flips_cos = 0
    h5_wd_flip_15 = h5_wd_flip_30 = h5_wd_flip_1h = 0
    h5_bin_flip_15 = h5_bin_flip_30 = h5_bin_flip_1h = 0
    h5_n = 0
    hr_dwd, hr_dws = [], []
    thetas = []
    for d in diags_218[True]:
        r = d["meta"]
        if r["is_passable"] or not d["observed"] or d["n_active"] == 0:
            continue
        h5_n += 1
        ws_snap = d["by_sw"][True]["CIV"]["worst_src"]
        ang = ws_snap["angle_deg"]
        tb = ws_snap["theta_blur_deg"]
        thetas.append(tb)
        if ws_snap["cos_act"] > 0.0:
            h5_cos_gt0 += 1
        if ws_snap["cos_act"] > 0.7071:
            h5_cos_gt_0707 += 1
        if ws_snap["dist_m"] <= ws_snap["rad_m"]:
            h5_inside_rad += 1
        if ws_snap["dist_m"] <= 2.0 * ws_snap["rad_m"]:
            h5_within_2rad += 1
        # Can ±theta_blur flip sign of cos (i.e. cross 90 deg)?
        if (ang <= 90.0 and ang + tb > 90.0) or (ang > 90.0 and ang - tb < 90.0):
            h5_blur_flips_cos += 1

        # Perturb wind direction by ±15°, ±30°, and ±1 h
        w_spd = d["wind_mps"]
        w_dir = d["wind_from_deg"]
        base_pos = ws_snap["cos_act"] > 0.0
        base_bin = 0 if ws_snap["eff_wind_mps"] <= 4.5 else (1 if ws_snap["eff_wind_mps"] <= 8.9 else 2)
        for pert, flag_c, flag_b in ((15.0, "15c", "15b"), (30.0, "30c", "30b")):
            fc = fb_ = False
            for sgn in (-1.0, 1.0):
                a2 = abs(ang + sgn * pert)
                c2 = math.cos(math.radians(a2))
                if (c2 > 0.0) != base_pos:
                    fc = True
                ew2 = w_spd * max(0.0, c2)
                b2 = 0 if ew2 <= 4.5 else (1 if ew2 <= 8.9 else 2)
                if b2 != base_bin:
                    fb_ = True
            if pert == 15.0:
                h5_wd_flip_15 += int(fc)
                h5_bin_flip_15 += int(fb_)
            else:
                h5_wd_flip_30 += int(fc)
                h5_bin_flip_30 += int(fb_)

        # Next/prev hour jump
        ws_n, wd_n = wind.at(r["t_s"] + 3600.0)
        ws_p, wd_p = wind.at(r["t_s"] - 3600.0)
        hr_dwd.append(circ_diff_deg(w_dir, wd_n))
        hr_dws.append(abs(w_spd - ws_n))
        rx = r["x"] - ws_snap["fx"]
        ry = r["y"] - ws_snap["fy"]
        sd = max(1.0, math.hypot(rx, ry))
        fc1 = fb1 = False
        for ws2, wd2 in ((ws_p, wd_p), (ws_n, wd_n)):
            ux2, uy2 = wind_from_deg_to_downwind_unit(wd2)
            c2 = (rx * ux2 + ry * uy2) / sd
            if (c2 > 0.0) != base_pos:
                fc1 = True
            ew2 = ws2 * max(0.0, c2)
            b2 = 0 if ew2 <= 4.5 else (1 if ew2 <= 8.9 else 2)
            if b2 != base_bin:
                fb1 = True
        h5_wd_flip_1h += int(fc1)
        h5_bin_flip_1h += int(fb1)

    # Also check how many 195 blocked rows have raw_dist_m <= 360 m (Delta=3) or <= 240 m (Delta=2)
    h5 = {
        "n_195_active": h5_n,
        "fire_radius_m_default": 187.5,
        "wind_point_ll": [float(cw_raw["latitude"]), float(cw_raw["longitude"]), float(cw_raw["elevation"])],
        "dist_to_wind_point_km": pct_stats(stn_dists, 2),
        "theta_blur_deg": pct_stats(thetas, 2),
        "inside_radius_n": h5_inside_rad,
        "within_2radius_n": h5_within_2rad,
        "blur_flips_cos_sign_n": h5_blur_flips_cos,
        "cos_gt0_n": h5_cos_gt0,
        "cos_gt_0707_n": h5_cos_gt_0707,
        "wd_flip_cos_pm15_n": h5_wd_flip_15,
        "wd_flip_cos_pm30_n": h5_wd_flip_30,
        "wd_flip_cos_pm1h_n": h5_wd_flip_1h,
        "wd_flip_ewbin_pm15_n": h5_bin_flip_15,
        "wd_flip_ewbin_pm30_n": h5_bin_flip_30,
        "wd_flip_ewbin_pm1h_n": h5_bin_flip_1h,
        "hourly_dwd_deg": pct_stats(hr_dwd, 1),
        "hourly_dws_mps": pct_stats(hr_dws, 2),
        "holdout_min_dist_act_m": pct_stats(min_dist_218_act, 1),
        "holdout_min_raw_dist_act_m": pct_stats(min_raw_218_act, 1),
    }

    # Check 943 site-hour wind speeds (to see if >8.9 m/s occurs there)
    ws_943 = [d["wind_mps"] for d in diags_943[True] if d["observed"] and d["n_active"] > 0]
    h5["ws_943_active_bins"] = {
        "le_4.5": int(sum(w <= 4.5 for w in ws_943)),
        "4.5_to_8.9": int(sum(4.5 < w <= 8.9 for w in ws_943)),
        "gt_8.9": int(sum(w > 8.9 for w in ws_943)),
    }

    return {
        "factorial": factorial,
        "h1": h1,
        "h2": h2,
        "h3": h3,
        "h5": h5,
        "flipped_218_civ_detail": flipped_218,
        "flipped_943_cm_detail": flipped_943_cm,
    }


# ---------------------------------------------------------------------------
# Main Korea RD1-RD12 Diagnostics
# ---------------------------------------------------------------------------

def diagnose_korea(kor: dict[str, Any]) -> dict[str, Any]:
    corridors = kor["corridors"]
    disc_xy = kor["disc_xy"]
    disc_t_s = kor["disc_t_s"]
    disc_rad = kor["disc_rad"]
    disc_elev = kor["disc_elev"]
    discs_raw = json.loads(KOREA_DISCS_PATH.read_text(encoding="utf-8"))["discs"]
    disc_src = np.array([str(d.get("src", "")) for d in discs_raw])
    wind: KoreaKMAWind = kor["wind"]
    dem = KoreaTerrainDEM()

    t_start = datetime(2025, 3, 25, 6, 0, tzinfo=KST).astimezone(UTC).timestamp()
    t_end = datetime(2025, 3, 26, 8, 0, tzinfo=KST).astimezone(UTC).timestamp()
    step_s = 600.0
    times = np.arange(t_start, t_end + 1.0, step_s)
    n_t = len(times)

    unique_pts: dict[str, dict[str, Any]] = {}
    for corr in corridors:
        for p in corr["points"]:
            unique_pts[p["cell_id"]] = p
    cids_all = sorted(unique_pts.keys())
    exp_cids = {p["cell_id"] for c in corridors if c["is_expressway"] for p in c["points"]}
    loc_cids = {p["cell_id"] for c in corridors if not c["is_expressway"] for p in c["points"]}
    overlap_cids = exp_cids & loc_cids

    cfg_base = PASS4Config()
    # Pre-slice per tick (also slice disc_src consistently)
    tick_slices = []
    max_age = float(cfg_base.flaming_residence_s) + float(cfg_base.debris_clearance_s)
    for t in times:
        tf = float(t)
        causal = disc_t_s <= tf
        recent = causal & ((tf - disc_t_s) <= max_age)
        mask = recent
        if not np.any(recent):
            idx = int(np.argmax(np.where(causal, disc_t_s, -np.inf)))
            mask = np.zeros(len(disc_t_s), dtype=bool)
            mask[idx] = True
        tick_slices.append((disc_xy[mask], disc_t_s[mask], disc_rad[mask], disc_elev[mask], disc_src[mask]))

    # Precompute wind & station id per (cid, ti)
    def wind_with_stn(t_utc_s: float, xy: tuple[float, float]) -> tuple[float, float, int, float, int]:
        dt_kst = datetime.fromtimestamp(t_utc_s, tz=UTC).astimezone(KST)
        dt_hr = dt_kst.replace(minute=0, second=0, microsecond=0)
        for back_h in range(6):
            key = (dt_hr - timedelta(hours=back_h)).strftime("%Y%m%d%H00")
            cands = wind.by_hour.get(key)
            if cands:
                best = min(cands, key=lambda it: math.hypot(wind.stn_xy[it[0]][0] - xy[0], wind.stn_xy[it[0]][1] - xy[1]))
                dkm = math.hypot(wind.stn_xy[best[0]][0] - xy[0], wind.stn_xy[best[0]][1] - xy[1]) / 1000.0
                return best[1], best[2], best[0], dkm, back_h
        return 3.0, 270.0, -1, 0.0, 6

    wind_cache: dict[str, list[tuple[float, float, int, float, int]]] = {}
    for cid in cids_all:
        xy = unique_pts[cid]["xy"]
        wind_cache[cid] = [wind_with_stn(float(t), xy) for t in times]

    # Evaluate all 386 x 157 = 60,602 cell-steps for adv=True and adv=False
    cell_diags: dict[bool, dict[str, list[dict[str, Any]]]] = {True: {}, False: {}}
    for adv_on in (True, False):
        for cid in cids_all:
            p = unique_pts[cid]
            seq = []
            wseq = wind_cache[cid]
            for ti, t in enumerate(times):
                ws, wd, stn, dkm, bh = wseq[ti]
                sxy, st, srad, sel, ssrc = tick_slices[ti]
                d = eval_point_full_diag(
                    p["xy"], float(t), sxy, st, wind_mps=ws, wind_from_deg=wd,
                    road_elev_m=p["elev_m"], road_slope_pct=p["slope_pct"],
                    fire_elev_m=sel, fire_radius_m=srad, fire_src=ssrc,
                    adv_on=adv_on,
                )
                seq.append(d)
            cell_diags[adv_on][cid] = seq

    # Build corridor-level results & 2x2 factorial (using exact min_k p_passable / blocked semantics)
    factorial: dict[str, Any] = {}
    corr_blocked_map: dict[tuple[bool, bool, str, str], list[bool]] = {}
    corr_pp_map: dict[tuple[bool, bool, str, str], list[float]] = {}
    corr_dom_map: dict[tuple[bool, bool, str, str], list[str]] = {}

    for adv_on in (True, False):
        for sw_on in (True, False):
            fkey = f"adv={int(adv_on)}_sw={int(sw_on)}"
            by_cls: dict[str, Any] = {}
            for vc in CLASSES:
                cn = vc.name
                det_tot = det_exp = det_loc = det_loc_tight = 0
                exp_fb_all = 0.0
                exp_fb_dedup = 0.0
                cal_pb, cal_yb = [], []
                cal_pa, cal_ya = [], []
                per_road = {}
                cell_blk_all = sum(
                    1 for cid in cids_all for ti in range(n_t)
                    if cell_diags[adv_on][cid][ti]["by_sw"][sw_on][cn]["blocked"]
                )
                cell_blk_exp = sum(
                    1 for cid in exp_cids for ti in range(n_t)
                    if cell_diags[adv_on][cid][ti]["by_sw"][sw_on][cn]["blocked"]
                )
                cell_blk_loc = sum(
                    1 for cid in loc_cids for ti in range(n_t)
                    if cell_diags[adv_on][cid][ti]["by_sw"][sw_on][cn]["blocked"]
                )
                for corr in corridors:
                    rid = corr["id"]
                    cids = [p["cell_id"] for p in corr["points"]]
                    rec_t = corr["recorded_t_s"]
                    bseq = []
                    pseq = []
                    dseq = []
                    for ti in range(n_t):
                        pairs = [(c, cell_diags[adv_on][c][ti]["by_sw"][sw_on][cn]) for c in cids]
                        min_p = min(e["p_passable"] for _, e in pairs)
                        blk_pairs = [(c, e) for c, e in pairs if e["blocked"]]
                        if blk_pairs:
                            bseq.append(True)
                            _, worst = min(
                                blk_pairs,
                                key=lambda ce: (
                                    ce[1]["p_passable"],
                                    -round(ce[1]["q_rad"], 3),
                                    round(cell_diags[adv_on][ce[0]][ti]["vis_m"], 1),
                                    -round(ce[1]["delta"], 3),
                                ),
                            )
                            dseq.append(worst["dom_mech"])
                        else:
                            bseq.append(False)
                            _, worst = min(pairs, key=lambda ce: ce[1]["p_passable"])
                            dseq.append(worst["dom_mech"])
                        pseq.append(min_p)
                    corr_blocked_map[(adv_on, sw_on, cn, rid)] = bseq
                    corr_pp_map[(adv_on, sw_on, cn, rid)] = pseq
                    corr_dom_map[(adv_on, sw_on, cn, rid)] = dseq

                    pre_steps = sum(1 for ti, t in enumerate(times) if t < rec_t and bseq[ti])
                    pre_h = pre_steps * (step_s / 3600.0)
                    if corr["is_expressway"]:
                        exp_fb_all += pre_h
                        if rid in ("RD1", "RD2", "RD3"):
                            exp_fb_dedup += pre_h
                    rec_idx = int(np.argmin(np.abs(times - rec_t)))
                    win_blk = [ti for ti, t in enumerate(times) if (rec_t - 7200.0) <= t <= (rec_t + 1800.0) and bseq[ti]]
                    onsets = [ti for ti in range(n_t) if bseq[ti] and (ti == 0 or not bseq[ti - 1])]
                    if onsets:
                        best_on = min(onsets, key=lambda ti: abs(times[ti] - rec_t))
                        err_min = round((times[best_on] - rec_t) / 60.0, 1)
                    else:
                        best_on = None
                        err_min = None
                    detected = bool(bseq[rec_idx] or len(win_blk) > 0)
                    tight = bool(best_on is not None and -120.0 <= (times[best_on] - rec_t) / 60.0 <= 30.0)
                    if detected:
                        det_tot += 1
                        if corr["is_expressway"]:
                            det_exp += 1
                        else:
                            det_loc += 1
                    if (not corr["is_expressway"]) and tight:
                        det_loc_tight += 1

                    for ti, t in enumerate(times):
                        if t > rec_t + 1.0:
                            break
                        if int(round((t - t_start) / 60.0)) % 60 == 0 and t < rec_t:
                            cal_pa.append(pseq[ti])
                            cal_ya.append(1)
                            if t < rec_t - 1800.0:
                                cal_pb.append(pseq[ti])
                                cal_yb.append(1)
                    cal_pa.append(pseq[rec_idx])
                    cal_ya.append(0)
                    cal_pb.append(pseq[rec_idx])
                    cal_yb.append(0)

                    per_road[rid] = {
                        "detected": detected,
                        "tight": tight,
                        "blocked_at_rec": bseq[rec_idx],
                        "p_at_rec": round(pseq[rec_idx], 4),
                        "err_min": err_min,
                        "pre_fb_h": round(pre_h, 2),
                        "best_onset_ti": best_on,
                    }

                by_cls[cn] = {
                    "det_12": det_tot,
                    "det_exp_8": det_exp,
                    "det_loc_4": det_loc,
                    "det_loc_tight_4": det_loc_tight,
                    "exp_fb_all8_h": round(exp_fb_all, 2),
                    "exp_fb_dedup3_h": round(exp_fb_dedup, 2),
                    "brier_buf": calibration_metrics(cal_pb, cal_yb)["brier"],
                    "bal_brier_buf": calibration_metrics(cal_pb, cal_yb)["balanced_brier"],
                    "brier_unbuf": calibration_metrics(cal_pa, cal_ya)["brier"],
                    "cell_blk_all": cell_blk_all,
                    "cell_blk_exp": cell_blk_exp,
                    "cell_blk_loc": cell_blk_loc,
                    "per_road": per_road,
                }
            factorial[fkey] = by_cls

    # H1 bands (split: all 386, exp 279, loc 116)
    h1: dict[str, Any] = {}
    for adv_on in (True, False):
        tag = f"adv={int(adv_on)}"
        all_d = [d for cid in cids_all for d in cell_diags[adv_on][cid]]
        exp_d = [d for cid in exp_cids for d in cell_diags[adv_on][cid]]
        loc_d = [d for cid in loc_cids for d in cell_diags[adv_on][cid]]
        h1[tag] = {
            "all_386x157": {c: summarize_h1_bands(all_d, c) for c in CLS_NAMES},
            "exp_279x157": {c: summarize_h1_bands(exp_d, c) for c in CLS_NAMES},
            "loc_116x157": {c: summarize_h1_bands(loc_d, c) for c in CLS_NAMES},
        }

    # H2 masking
    h2: dict[str, Any] = {}
    for adv_on in (True, False):
        tag = f"adv={int(adv_on)}"
        all_d = [d for cid in cids_all for d in cell_diags[adv_on][cid]]
        exp_d = [d for cid in exp_cids for d in cell_diags[adv_on][cid]]
        loc_d = [d for cid in loc_cids for d in cell_diags[adv_on][cid]]
        h2[tag] = {
            "all_CIV": summarize_h2_masking(all_d, lambda _d: "CIV"),
            "all_VAN": summarize_h2_masking(all_d, lambda _d: "VAN"),
            "all_ENG": summarize_h2_masking(all_d, lambda _d: "ENG"),
            "exp_CIV": summarize_h2_masking(exp_d, lambda _d: "CIV"),
            "exp_VAN": summarize_h2_masking(exp_d, lambda _d: "VAN"),
            "exp_ENG": summarize_h2_masking(exp_d, lambda _d: "ENG"),
            "loc_CIV": summarize_h2_masking(loc_d, lambda _d: "CIV"),
            "loc_VAN": summarize_h2_masking(loc_d, lambda _d: "VAN"),
            "loc_ENG": summarize_h2_masking(loc_d, lambda _d: "ENG"),
        }

    # H3 distributions (split exp vs loc, plus restricted to cells with active source <= 5 km)
    all_d_t = [d for cid in cids_all for d in cell_diags[True][cid]]
    exp_d_t = [d for cid in exp_cids for d in cell_diags[True][cid]]
    loc_d_t = [d for cid in loc_cids for d in cell_diags[True][cid]]
    h3 = {
        "all_386x157": summarize_h3_dist(all_d_t, "Korea all 386x157"),
        "exp_279x157": summarize_h3_dist(exp_d_t, "Korea exp 279x157"),
        "loc_116x157": summarize_h3_dist(loc_d_t, "Korea loc 116x157"),
        "exp_within_5km": summarize_h3_dist([d for d in exp_d_t if d.get("n_act_5km", 0) > 0], "Korea exp <=5km"),
        "loc_within_5km": summarize_h3_dist([d for d in loc_d_t if d.get("n_act_5km", 0) > 0], "Korea loc <=5km"),
        "loc_adv0_within_5km": summarize_h3_dist(
            [d for cid in loc_cids for d in cell_diags[False][cid] if d.get("n_act_5km", 0) > 0],
            "Korea loc <=5km (adv=0)",
        ),
    }

    # Trace RD9-RD12 onset trajectory (60 min before through 30 min after onset, adv=T and adv=F)
    loc_onset_trace: dict[str, Any] = {}
    for corr in corridors:
        if corr["is_expressway"]:
            continue
        rid = corr["id"]
        cids = [p["cell_id"] for p in corr["points"]]
        rec_t = corr["recorded_t_s"]
        rec_idx = int(np.argmin(np.abs(times - rec_t)))
        trace_rows = []
        for ti in range(max(0, rec_idx - 10), min(n_t, rec_idx + 4)):
            tkst = datetime.fromtimestamp(times[ti], tz=UTC).astimezone(KST).strftime("%H:%M")
            best_t = min(cids, key=lambda c: cell_diags[True][c][ti]["by_sw"][True]["CIV"]["p_passable"])
            dt = cell_diags[True][best_t][ti]
            df = cell_diags[False][best_t][ti]
            et = dt["by_sw"][True]["CIV"]
            ef = dt["by_sw"][False]["CIV"]
            ws_s = et.get("worst_src")
            n_fd0 = sum(1 for c in cids if cell_diags[True][c][ti].get("any_fd_zero", False))
            n_rd0 = sum(1 for c in cids if cell_diags[True][c][ti].get("any_rd_zero", False))
            n_conv_gt30 = sum(
                1 for c in cids
                if cell_diags[True][c][ti]["n_active"] > 0
                and cell_diags[True][c][ti]["by_sw"][True]["CIV"]["worst_src"]["conv_reach_m"] > 0
            )
            min_rd_corr = min(
                (cell_diags[True][c][ti]["min_rd_any"] for c in cids if cell_diags[True][c][ti]["n_active"] > 0),
                default=float("inf"),
            )
            min_fd_corr = min(
                (cell_diags[True][c][ti]["min_fd_any"] for c in cids if cell_diags[True][c][ti]["n_active"] > 0),
                default=float("inf"),
            )
            trace_rows.append({
                "kst": tkst,
                "min_rd_m": round(min_rd_corr, 1) if math.isfinite(min_rd_corr) else None,
                "min_fd_m": round(min_fd_corr, 1) if math.isfinite(min_fd_corr) else None,
                "n_rd0": n_rd0,
                "n_fd0": n_fd0,
                "n_conv_gt30": n_conv_gt30,
                "corr_blk_adv1_sw1": corr_blocked_map[(True, True, "CIV", rid)][ti],
                "corr_blk_adv1_sw0": corr_blocked_map[(True, False, "CIV", rid)][ti],
                "corr_blk_adv0_sw1": corr_blocked_map[(False, True, "CIV", rid)][ti],
                "corr_blk_adv0_sw0": corr_blocked_map[(False, False, "CIV", rid)][ti],
                "corr_pp_adv1_sw1": round(corr_pp_map[(True, True, "CIV", rid)][ti], 4),
                "corr_pp_adv1_sw0": round(corr_pp_map[(True, False, "CIV", rid)][ti], 4),
                "worst_ws_mps": round(dt["wind_mps"], 1),
                "worst_slope": round(ws_s["eff_slope_pct"], 1) if ws_s else None,
                "worst_delta": ws_s["delta"] if ws_s else None,
                "worst_rad_m": ws_s["rad_m"] if ws_s else None,
                "worst_src": ws_s["src"] if ws_s else None,
            })
        loc_onset_trace[rid] = trace_rows

    # H4: Corridor bottleneck (min_k TCP span) masking
    h4: dict[str, Any] = {}
    for adv_on in (True, False):
        tag = f"adv={int(adv_on)}"
        h4[tag] = {}
        for cn in CLS_NAMES:
            # Unique-cell-step disagreement
            def _cell_dis(cid_set: set[str]) -> dict[str, Any]:
                n_cs = len(cid_set) * n_t
                n_blk_t = n_blk_f = n_blk_flip = n_dp01 = n_dp10 = n_dpt10 = n_ht_flip = n_dom_flip = 0
                for cid in cid_set:
                    for ti in range(n_t):
                        et = cell_diags[adv_on][cid][ti]["by_sw"][True][cn]
                        ef = cell_diags[adv_on][cid][ti]["by_sw"][False][cn]
                        if et["blocked"]:
                            n_blk_t += 1
                        if ef["blocked"]:
                            n_blk_f += 1
                        if et["blocked"] != ef["blocked"]:
                            n_blk_flip += 1
                        if abs(et["p_passable"] - ef["p_passable"]) > 0.01:
                            n_dp01 += 1
                        if abs(et["p_passable"] - ef["p_passable"]) > 0.10:
                            n_dp10 += 1
                        if abs(et["p_thermal"] - ef["p_thermal"]) > 0.10:
                            n_dpt10 += 1
                        if et["hard_thermal"] != ef["hard_thermal"]:
                            n_ht_flip += 1
                        if et["dom_mech"] != ef["dom_mech"]:
                            n_dom_flip += 1
                return {
                    "n_cell_steps": n_cs,
                    "blocked_swT": n_blk_t,
                    "blocked_swF": n_blk_f,
                    "blocked_flip": n_blk_flip,
                    "ht_flip": n_ht_flip,
                    "dp_gt_0.01": n_dp01,
                    "dp_gt_0.10": n_dp10,
                    "dpt_gt_0.10": n_dpt10,
                    "dom_flip": n_dom_flip,
                }

            # Corridor-level masking across exp (all 8 and dedup 3) and loc (4)
            def _corr_group(pred, rids_filter=None) -> dict[str, Any]:
                tot_steps = 0
                blk_t = blk_f = blk_flip = dp01 = dp10 = dom_flip = 0
                steps_with_any_cell_flip = 0
                steps_any_cell_flip_corr_already_blk_f = 0
                steps_any_cell_flip_corr_has_fd0 = 0
                steps_any_cell_flip_corr_has_rd0 = 0
                cell_flips_in_corridors = 0
                cell_flips_masked_by_corr = 0
                cell_flips_masked_with_fd0 = 0
                cell_flips_masked_with_rd0 = 0
                cell_flips_unmasked = 0
                fd0_counts_when_blk = []
                rd0_counts_when_blk = []
                blk_steps_with_fd0 = 0
                blk_steps_with_rd0 = 0
                max_dp_corr = 0.0
                pre_blk_flip = 0
                for corr in corridors:
                    rid = corr["id"]
                    if not pred(corr):
                        continue
                    if rids_filter is not None and rid not in rids_filter:
                        continue
                    cids = [p["cell_id"] for p in corr["points"]]
                    rec_t = corr["recorded_t_s"]
                    bt = corr_blocked_map[(adv_on, True, cn, rid)]
                    bf = corr_blocked_map[(adv_on, False, cn, rid)]
                    pt = corr_pp_map[(adv_on, True, cn, rid)]
                    pf = corr_pp_map[(adv_on, False, cn, rid)]
                    dt_ = corr_dom_map[(adv_on, True, cn, rid)]
                    df_ = corr_dom_map[(adv_on, False, cn, rid)]
                    for ti in range(n_t):
                        tot_steps += 1
                        if bt[ti]:
                            blk_t += 1
                            n_fd0 = sum(1 for c in cids if cell_diags[adv_on][c][ti]["n_active"] > 0 and cell_diags[adv_on][c][ti]["any_fd_zero"])
                            n_rd0 = sum(1 for c in cids if cell_diags[adv_on][c][ti]["n_active"] > 0 and cell_diags[adv_on][c][ti]["any_rd_zero"])
                            fd0_counts_when_blk.append(n_fd0)
                            rd0_counts_when_blk.append(n_rd0)
                            if n_fd0 > 0:
                                blk_steps_with_fd0 += 1
                            if n_rd0 > 0:
                                blk_steps_with_rd0 += 1
                        if bf[ti]:
                            blk_f += 1
                        if bt[ti] != bf[ti]:
                            blk_flip += 1
                            if times[ti] < rec_t:
                                pre_blk_flip += 1
                        dp = abs(pt[ti] - pf[ti])
                        max_dp_corr = max(max_dp_corr, dp)
                        if dp > 0.01:
                            dp01 += 1
                        if dp > 0.10:
                            dp10 += 1
                        if dt_[ti] != df_[ti]:
                            dom_flip += 1

                        n_cflip = sum(
                            1 for c in cids
                            if cell_diags[adv_on][c][ti]["by_sw"][True][cn]["blocked"]
                            != cell_diags[adv_on][c][ti]["by_sw"][False][cn]["blocked"]
                        )
                        if n_cflip > 0:
                            steps_with_any_cell_flip += 1
                            cell_flips_in_corridors += n_cflip
                            has_fd0 = any(
                                cell_diags[adv_on][c][ti]["n_active"] > 0 and cell_diags[adv_on][c][ti]["any_fd_zero"]
                                for c in cids
                            )
                            has_rd0 = any(
                                cell_diags[adv_on][c][ti]["n_active"] > 0 and cell_diags[adv_on][c][ti]["any_rd_zero"]
                                for c in cids
                            )
                            if bf[ti]:
                                steps_any_cell_flip_corr_already_blk_f += 1
                                cell_flips_masked_by_corr += n_cflip
                                if has_fd0:
                                    steps_any_cell_flip_corr_has_fd0 += 1
                                    cell_flips_masked_with_fd0 += n_cflip
                                if has_rd0:
                                    steps_any_cell_flip_corr_has_rd0 += 1
                                    cell_flips_masked_with_rd0 += n_cflip
                            else:
                                cell_flips_unmasked += n_cflip
                return {
                    "corridor_steps": tot_steps,
                    "blocked_swT": blk_t,
                    "blocked_swF": blk_f,
                    "blocked_flip": blk_flip,
                    "pre_blocked_flip": pre_blk_flip,
                    "dp_gt_0.01": dp01,
                    "dp_gt_0.10": dp10,
                    "max_dp": round(max_dp_corr, 5),
                    "dom_flip": dom_flip,
                    "steps_with_any_cell_flip": steps_with_any_cell_flip,
                    "steps_cell_flip_masked_by_corr_swF": steps_any_cell_flip_corr_already_blk_f,
                    "steps_cell_flip_masked_with_fd0": steps_any_cell_flip_corr_has_fd0,
                    "steps_cell_flip_masked_with_rd0": steps_any_cell_flip_corr_has_rd0,
                    "cell_flips_in_corridors": cell_flips_in_corridors,
                    "cell_flips_masked_by_corr": cell_flips_masked_by_corr,
                    "cell_flips_masked_with_fd0": cell_flips_masked_with_fd0,
                    "cell_flips_masked_with_rd0": cell_flips_masked_with_rd0,
                    "cell_flips_unmasked": cell_flips_unmasked,
                    "blk_steps_with_fd0": blk_steps_with_fd0,
                    "blk_steps_with_rd0": blk_steps_with_rd0,
                    "fd0_cells_per_blk_step": pct_stats(fd0_counts_when_blk, 1),
                    "rd0_cells_per_blk_step": pct_stats(rd0_counts_when_blk, 1),
                }

            h4[tag][cn] = {
                "cell_all_386": _cell_dis(set(cids_all)),
                "cell_exp_279": _cell_dis(exp_cids),
                "cell_loc_116": _cell_dis(loc_cids),
                "corr_exp_all8": _corr_group(lambda c: c["is_expressway"]),
                "corr_exp_dedup3": _corr_group(lambda c: c["is_expressway"], {"RD1", "RD2", "RD3"}),
                "corr_loc_4": _corr_group(lambda c: not c["is_expressway"]),
            }

    # H4 bottleneck cell concentration (RD1, RD2, RD3, RD9-RD12 for CIV, adv=T)
    bottleneck_conc: dict[str, Any] = {}
    for corr in corridors:
        rid = corr["id"]
        if rid in ("RD4", "RD5", "RD6", "RD7", "RD8"):
            continue
        cids = [p["cell_id"] for p in corr["points"]]
        worst_cnt: Counter[str] = Counter()
        fd0_at_blk = []
        n_blk_steps = 0
        for ti in range(n_t):
            if not corr_blocked_map[(True, True, "CIV", rid)][ti]:
                continue
            n_blk_steps += 1
            wc = min(
                cids,
                key=lambda c: (
                    cell_diags[True][c][ti]["by_sw"][True]["CIV"]["p_passable"],
                    -cell_diags[True][c][ti]["by_sw"][True]["CIV"]["q_rad"],
                ),
            )
            worst_cnt[wc] += 1
            fd0_at_blk.append(sum(1 for c in cids if cell_diags[True][c][ti]["n_active"] > 0 and cell_diags[True][c][ti]["any_fd_zero"]))
        top5 = sum(v for _, v in worst_cnt.most_common(5))
        top1 = worst_cnt.most_common(1)[0][1] if worst_cnt else 0
        bottleneck_conc[rid] = {
            "n_cells": len(cids),
            "n_blk_steps": n_blk_steps,
            "unique_worst_cells": len(worst_cnt),
            "top1_share_pct": share(top1, n_blk_steps),
            "top5_share_pct": share(top5, n_blk_steps),
            "fd0_cells_per_blk_step": pct_stats(fd0_at_blk, 1),
        }

    # H5: Spatial & wind coarseness at exact road-blocking timestamps (recorded_t_s & onset_t_s)
    # Also check fire_discs source/radius distribution on 2025-03-25..26 08:00 KST
    in_span = (disc_t_s >= t_start - 3600.0) & (disc_t_s <= t_end)
    disc_rad_span = Counter(float(r) for r in disc_rad[in_span])
    disc_src_span = Counter(str(s) for s in disc_src[in_span])

    # Check KMA gust vs sustained wind on 2025-03-25..26 08:00 KST
    kma_raw = json.loads(KOREA_KMA_PATH.read_text(encoding="utf-8"))
    kma_ws_list, kma_gst_list, kma_gst_pairs = [], [], []
    cheongsong_hours = set()
    for r in kma_raw:
        tm = r["tm"]
        dt_k = datetime.strptime(tm, "%Y%m%d%H%M").replace(tzinfo=KST)
        ts_u = dt_k.astimezone(UTC).timestamp()
        if t_start <= ts_u <= t_end:
            ws_v = float(r["ws"])
            gst_v = float(r.get("gst_ws", -9.0))
            if ws_v >= 0:
                kma_ws_list.append(ws_v)
                if int(r["stn"]) == 276:
                    cheongsong_hours.add(tm)
            if gst_v >= 0:
                kma_gst_list.append(gst_v)
                if ws_v >= 0:
                    kma_gst_pairs.append((tm, r["point"], ws_v, gst_v))

    def _h5_at_timestamps(corr_list: list[dict[str, Any]], use_onset: bool = False) -> dict[str, Any]:
        n = 0
        rad_cnt: Counter[float] = Counter()
        src_cnt: Counter[str] = Counter()
        inside_rad = within_2rad = blur_flips_cos = 0
        cos_gt0 = dz_pos = dz_neg = both_pos = 0
        dz_ambig = dz_flips_to_pos = 0
        wd_flip_15 = wd_flip_30 = wd_flip_1h = 0
        bin_flip_15 = bin_flip_30 = bin_flip_1h = 0
        thetas, stn_dists, hr_dwd, hr_dws = [], [], [], []
        stn_cnt: Counter[int] = Counter()
        dem_cache: dict[tuple[float, float, float], tuple[float, float, float]] = {}
        elev_spans = []

        for corr in corr_list:
            rid = corr["id"]
            if use_onset:
                ti = factorial["adv=1_sw=1"]["CIV"]["per_road"][rid]["best_onset_ti"]
                if ti is None:
                    continue
            else:
                ti = int(np.argmin(np.abs(times - corr["recorded_t_s"])))
            t_s = float(times[ti])
            for p in corr["points"]:
                cid = p["cell_id"]
                d = cell_diags[True][cid][ti]
                if not d["observed"] or d["n_active"] == 0:
                    continue
                n += 1
                ws_s = d["by_sw"][True]["CIV"]["worst_src"]
                rad_cnt[ws_s["rad_m"]] += 1
                src_cnt[ws_s["src"]] += 1
                ang = ws_s["angle_deg"]
                tb = ws_s["theta_blur_deg"]
                thetas.append(tb)
                if ws_s["dist_m"] <= ws_s["rad_m"]:
                    inside_rad += 1
                if ws_s["dist_m"] <= 2.0 * ws_s["rad_m"]:
                    within_2rad += 1
                if (ang <= 90.0 and ang + tb > 90.0) or (ang > 90.0 and ang - tb < 90.0):
                    blur_flips_cos += 1
                if ws_s["cos_act"] > 0.0:
                    cos_gt0 += 1
                if ws_s["dz_m"] is not None:
                    if ws_s["dz_m"] > 0.0:
                        dz_pos += 1
                    elif ws_s["dz_m"] < 0.0:
                        dz_neg += 1
                    if ws_s["cos_act"] > 0.0 and ws_s["dz_m"] > 0.0:
                        both_pos += 1
                # DEM elevation span inside fire_radius_m
                dk = (round(ws_s["fx"], 1), round(ws_s["fy"], 1), round(ws_s["rad_m"], 1))
                if dk not in dem_cache:
                    dem_cache[dk] = dem_disc_elev_range(dem, ws_s["fx"], ws_s["fy"], ws_s["rad_m"])
                emin, ecen, emax = dem_cache[dk]
                elev_spans.append(emax - emin)
                rel = p["elev_m"]
                if emin < rel < emax:
                    dz_ambig += 1
                    if ws_s["dz_m"] is not None and ws_s["dz_m"] <= 0.0:
                        dz_flips_to_pos += 1

                w_spd, w_dir, stn, dkm, _ = wind_cache[cid][ti]
                stn_cnt[stn] += 1
                stn_dists.append(dkm)
                base_pos = ws_s["cos_act"] > 0.0
                base_bin = 0 if ws_s["eff_wind_mps"] <= 4.5 else (1 if ws_s["eff_wind_mps"] <= 8.9 else 2)
                for pert in (15.0, 30.0):
                    fc = fb_ = False
                    for sgn in (-1.0, 1.0):
                        c2 = math.cos(math.radians(abs(ang + sgn * pert)))
                        if (c2 > 0.0) != base_pos:
                            fc = True
                        ew2 = w_spd * max(0.0, c2)
                        b2 = 0 if ew2 <= 4.5 else (1 if ew2 <= 8.9 else 2)
                        if b2 != base_bin:
                            fb_ = True
                    if pert == 15.0:
                        wd_flip_15 += int(fc)
                        bin_flip_15 += int(fb_)
                    else:
                        wd_flip_30 += int(fc)
                        bin_flip_30 += int(fb_)

                ws_n, wd_n = wind.at(t_s + 3600.0, p["xy"])
                ws_p, wd_p = wind.at(t_s - 3600.0, p["xy"])
                hr_dwd.append(circ_diff_deg(w_dir, wd_n))
                hr_dws.append(abs(w_spd - ws_n))
                rx = p["xy"][0] - ws_s["fx"]
                ry = p["xy"][1] - ws_s["fy"]
                sd = max(1.0, math.hypot(rx, ry))
                fc1 = fb1 = False
                for ws2, wd2 in ((ws_p, wd_p), (ws_n, wd_n)):
                    ux2, uy2 = wind_from_deg_to_downwind_unit(wd2)
                    c2 = (rx * ux2 + ry * uy2) / sd
                    if (c2 > 0.0) != base_pos:
                        fc1 = True
                    ew2 = ws2 * max(0.0, c2)
                    b2 = 0 if ew2 <= 4.5 else (1 if ew2 <= 8.9 else 2)
                    if b2 != base_bin:
                        fb1 = True
                wd_flip_1h += int(fc1)
                bin_flip_1h += int(fb1)

        return {
            "n_cell_evals": n,
            "rad_counts": {str(k): int(v) for k, v in sorted(rad_cnt.items())},
            "src_counts": dict(src_cnt),
            "inside_rad_n": inside_rad,
            "within_2rad_n": within_2rad,
            "theta_blur_deg": pct_stats(thetas, 2),
            "blur_flips_cos_n": blur_flips_cos,
            "cos_gt0_n": cos_gt0,
            "dz_pos_n": dz_pos,
            "dz_neg_n": dz_neg,
            "both_cos_and_dz_pos_n": both_pos,
            "disc_elev_span_m": pct_stats(elev_spans, 1),
            "dz_sign_ambig_inside_disc_n": dz_ambig,
            "dz_neg_but_disc_has_lower_pixel_n": dz_flips_to_pos,
            "stn_counts": {str(k): int(v) for k, v in sorted(stn_cnt.items())},
            "dist_to_stn_km": pct_stats(stn_dists, 2),
            "hourly_dwd_deg": pct_stats(hr_dwd, 1),
            "hourly_dws_mps": pct_stats(hr_dws, 2),
            "wd_flip_cos_pm15_n": wd_flip_15,
            "wd_flip_cos_pm30_n": wd_flip_30,
            "wd_flip_cos_pm1h_n": wd_flip_1h,
            "wd_flip_ewbin_pm15_n": bin_flip_15,
            "wd_flip_ewbin_pm30_n": bin_flip_30,
            "wd_flip_ewbin_pm1h_n": bin_flip_1h,
        }

    exp_corrs = [c for c in corridors if c["is_expressway"]]
    loc_corrs = [c for c in corridors if not c["is_expressway"]]
    h5 = {
        "disc_rad_in_span": {str(k): int(v) for k, v in sorted(disc_rad_span.items())},
        "disc_src_in_span": dict(disc_src_span),
        "kma_ws_span": pct_stats(kma_ws_list, 2),
        "kma_gst_span": pct_stats(kma_gst_list, 2),
        "kma_gst_pairs_sample": kma_gst_pairs[:10],
        "cheongsong_276_present_hours_of_27": len(cheongsong_hours),
        "exp_at_recorded": _h5_at_timestamps(exp_corrs, use_onset=False),
        "loc_at_recorded": _h5_at_timestamps(loc_corrs, use_onset=False),
        "exp_at_onset": _h5_at_timestamps(exp_corrs, use_onset=True),
        "loc_at_onset": _h5_at_timestamps(loc_corrs, use_onset=True),
    }

    # Also check how many RD1-RD12 blocked cells at recorded_t_s are dominated by AHI 2000m vs VIIRS 375m
    # Specifically filter to `d["by_sw"][True]["CIV"]["blocked"]` at recorded_t_s
    blk_rec_rad = {}
    for gname, clist in (("exp", exp_corrs), ("loc", loc_corrs)):
        rc: Counter[float] = Counter()
        inside = 0
        nb = 0
        cos_pos = dz_p = both_p = 0
        dz_amb = 0
        blur_cos = 0
        for corr in clist:
            ti = int(np.argmin(np.abs(times - corr["recorded_t_s"])))
            for p in corr["points"]:
                d = cell_diags[True][p["cell_id"]][ti]
                et = d["by_sw"][True]["CIV"]
                if not et["blocked"] or d["n_active"] == 0:
                    continue
                nb += 1
                ws_s = et["worst_src"]
                rc[ws_s["rad_m"]] += 1
                if ws_s["dist_m"] <= ws_s["rad_m"]:
                    inside += 1
                if ws_s["cos_act"] > 0.0:
                    cos_pos += 1
                if ws_s["dz_m"] is not None and ws_s["dz_m"] > 0.0:
                    dz_p += 1
                if ws_s["cos_act"] > 0.0 and ws_s["dz_m"] is not None and ws_s["dz_m"] > 0.0:
                    both_p += 1
                ang, tb = ws_s["angle_deg"], ws_s["theta_blur_deg"]
                if (ang <= 90.0 and ang + tb > 90.0) or (ang > 90.0 and ang - tb < 90.0):
                    blur_cos += 1
                emin, _, emax = dem_disc_elev_range(dem, ws_s["fx"], ws_s["fy"], ws_s["rad_m"])
                if emin < p["elev_m"] < emax:
                    dz_amb += 1
        blk_rec_rad[gname] = {
            "n_blocked_active_cells": nb,
            "rad_counts": {str(k): int(v) for k, v in sorted(rc.items())},
            "inside_rad": inside,
            "blur_flips_cos": blur_cos,
            "cos_gt0": cos_pos,
            "dz_pos": dz_p,
            "both_pos": both_p,
            "dz_ambig": dz_amb,
        }
    h5["blocked_cells_at_recorded"] = blk_rec_rad

    # Satellite overpass hours (KST) in 2025-03-25 05:00 .. 2025-03-26 08:00
    by_src_hr: dict[str, Counter[str]] = defaultdict(Counter)
    for x in discs_raw:
        dt_k = datetime.fromisoformat(x["t_utc"]).astimezone(KST)
        if t_start - 3600.0 <= dt_k.astimezone(UTC).timestamp() <= t_end:
            by_src_hr[str(x.get("src", ""))][dt_k.strftime("%d %H")] += 1
    h5["disc_hours_kst_by_src"] = {s: dict(sorted(c.items())) for s, c in sorted(by_src_hr.items())}

    # Pre-blocking corridor-step breakdown (CIV, adv=1) for RD1-RD8 and RD9-RD12
    def _pre_blk_breakdown(clist: list[dict[str, Any]]) -> dict[str, int]:
        cnt: Counter[str] = Counter()
        for corr in clist:
            cids = [p["cell_id"] for p in corr["points"]]
            rec_t = corr["recorded_t_s"]
            for ti, t in enumerate(times):
                if float(t) >= rec_t:
                    break
                any_blk = any_rd0 = any_fd0 = any_ht = any_smk = any_deb = False
                for c in cids:
                    dd = cell_diags[True][c][ti]
                    et = dd["by_sw"][True]["CIV"]
                    if et["blocked"]:
                        any_blk = True
                        if et["hard_thermal"]:
                            any_ht = True
                        if dd["hard_smoke"]["CIV"]:
                            any_smk = True
                        if dd["in_post_front_debris"]:
                            any_deb = True
                    if dd["any_rd_zero"]:
                        any_rd0 = True
                    if dd["any_fd_zero"]:
                        any_fd0 = True
                if any_blk:
                    cnt["tot_blk_steps"] += 1
                    if any_rd0:
                        cnt["has_rd0"] += 1
                    elif any_fd0:
                        cnt["has_fd0_adv_only"] += 1
                    elif any_ht:
                        cnt["has_ht_no_fd0"] += 1
                    elif any_smk:
                        cnt["has_smk_only"] += 1
                    elif any_deb:
                        cnt["has_deb_only"] += 1
                    else:
                        cnt["other"] += 1
        return dict(cnt)

    h4_pre_blk = {
        "exp_all8_civ": _pre_blk_breakdown(exp_corrs),
        "exp_dedup3_civ": _pre_blk_breakdown([c for c in exp_corrs if c["id"] in ("RD1", "RD2", "RD3")]),
        "loc_4_civ": _pre_blk_breakdown(loc_corrs),
    }

    # Explain Brier diff (sw=T vs sw=F) on Korea buffered calibration grid (CIV & ENG, adv=1)
    brier_diffs: dict[str, Any] = {}
    for cn in ("CIV", "ENG"):
        items = []
        for corr in corridors:
            rid = corr["id"]
            rec_t = corr["recorded_t_s"]
            rec_idx = int(np.argmin(np.abs(times - rec_t)))
            for ti, t in enumerate(times):
                if float(t) > rec_t + 1.0:
                    break
                if int(round((float(t) - t_start) / 60.0)) % 60 == 0 and float(t) < rec_t - 1800.0:
                    pt = corr_pp_map[(True, True, cn, rid)][ti]
                    pf = corr_pp_map[(True, False, cn, rid)][ti]
                    items.append((rid, datetime.fromtimestamp(float(t), tz=UTC).astimezone(KST).strftime("%m-%d %H:%M"), 1, pt, pf, (pt - 1.0) ** 2 - (pf - 1.0) ** 2))
            pt = corr_pp_map[(True, True, cn, rid)][rec_idx]
            pf = corr_pp_map[(True, False, cn, rid)][rec_idx]
            items.append((rid, corr["recorded_kst"][5:] + "(rec)", 0, pt, pf, pt ** 2 - pf ** 2))
        tot_sq = sum(x[5] for x in items)
        n_pos_worse = sum(1 for x in items if x[2] == 1 and x[5] > 1e-9)
        n_neg_better = sum(1 for x in items if x[2] == 0 and x[5] < -1e-9)
        brier_diffs[cn] = {
            "n": len(items),
            "mean_diff": round(tot_sq / len(items), 6),
            "sum_sq_diff_y1": round(sum(x[5] for x in items if x[2] == 1), 6),
            "sum_sq_diff_y0": round(sum(x[5] for x in items if x[2] == 0), 6),
            "n_y1_worse": n_pos_worse,
            "n_y0_better": n_neg_better,
            "top5_abs": [
                {"rid": x[0], "kst": x[1], "y": x[2], "pT": round(x[3], 5), "pF": round(x[4], 5), "dsq": round(x[5], 6)}
                for x in sorted(items, key=lambda z: -abs(z[5]))[:5]
            ],
        }

    # 2 local corridor-steps with |dp| > 0.01 (CIV, adv=1)
    loc_dp_gt01 = []
    for corr in loc_corrs:
        rid = corr["id"]
        for ti in range(n_t):
            pt = corr_pp_map[(True, True, "CIV", rid)][ti]
            pf = corr_pp_map[(True, False, "CIV", rid)][ti]
            if abs(pt - pf) > 0.01:
                loc_dp_gt01.append({
                    "rid": rid,
                    "kst": datetime.fromtimestamp(float(times[ti]), tz=UTC).astimezone(KST).strftime("%H:%M"),
                    "pT": round(pt, 5),
                    "pF": round(pf, 5),
                    "blkT": corr_blocked_map[(True, True, "CIV", rid)][ti],
                })

    return {
        "cell_counts": {
            "unique_all": len(cids_all),
            "unique_exp": len(exp_cids),
            "unique_loc": len(loc_cids),
            "overlap_exp_loc": len(overlap_cids),
            "n_steps": n_t,
        },
        "factorial": factorial,
        "h1": h1,
        "h2": h2,
        "h3": h3,
        "h4": h4,
        "h4_pre_blk": h4_pre_blk,
        "h4_bottleneck_conc": bottleneck_conc,
        "h3_loc_onset_trace": loc_onset_trace,
        "h4_brier_diffs": brier_diffs,
        "h4_loc_dp_gt01": loc_dp_gt01,
        "h5": h5,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-json", type=Path, default=None, help="Optional path to save full JSON diagnostics")
    args = ap.parse_args()

    t0 = time.perf_counter()
    print("[1/5] Loading datasets...")
    camp = load_camp_dataset()
    kor = load_korea_dataset()

    print("[2/5] Verifying diagnostic mirror against src.pass4.evaluate_pass4_point...")
    ver = verify_against_pass4_point(camp, kor)
    print(f"      Verified {ver['checked']} evaluations: mismatches={ver['mismatches']}, max_p_err={ver['max_p_err']:.2e}, max_pt_err={ver['max_pt_err']:.2e}")
    assert ver["mismatches"] == 0, f"Mirror mismatch: {ver}"

    print("[3/5] Running analytical conv_reach check & Camp Fire diagnostics...")
    conv_check = analytical_conv_reach_check()
    camp_diag = diagnose_camp(camp)

    print("[4/5] Running March 2025 Korea (386 x 157) diagnostics...")
    kor_diag = diagnose_korea(kor)

    print("[5/5] Cross-checking against frozen results_exp6/exp6_pass4_v2_results.json...")
    ref_path = ROOT / "results_exp6/exp6_pass4_v2_results.json"
    ref_ok = {}
    if ref_path.exists():
        ref = json.loads(ref_path.read_text(encoding="utf-8"))
        for sw, rkey in ((True, "full_v2"), (False, "no_slope_wind")):
            fc = camp_diag["factorial"][f"adv=1_sw={int(sw)}"]
            rc = ref["camp_fire"]["ablations"][rkey]
            assert fc["hits_195"]["CIV"] == rc["sensitivity_195"]["CIV"]["hits"]
            assert fc["hits_195"]["VAN"] == rc["sensitivity_195"]["VAN"]["hits"]
            assert fc["hits_195"]["ENG"] == rc["sensitivity_195"]["ENG"]["hits"]
            assert fc["fb_hours_943"] == rc["false_block_hours_943"]
            assert fc["cm_brier"] == rc["calibration"]["class_matched"]["brier"]
            fk = kor_diag["factorial"][f"adv=1_sw={int(sw)}"]
            rk = ref["korea_2025"]["ablations"][rkey]["by_class"]
            for cn in CLS_NAMES:
                assert fk[cn]["det_12"] == rk[cn]["detected_total_12"]
                assert fk[cn]["exp_fb_all8_h"] == rk[cn]["expressway_pre_blocking_false_block_hours_all8"]
                assert fk[cn]["brier_buf"] == rk[cn]["calibration_buffered_30m"]["brier"]
        ref_ok["matched_frozen_json"] = True
        print("      EXACT match on all Camp Fire & Korea ablation metrics!")

    elapsed = round(time.perf_counter() - t0, 2)
    payload = {
        "elapsed_s": elapsed,
        "verification": ver,
        "ref_check": ref_ok,
        "analytical_conv_reach": conv_check,
        "camp": camp_diag,
        "korea": kor_diag,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Saved JSON to {args.out_json}")

    # Compact stdout summary
    print(f"\n=== DONE in {elapsed:.2f} s ===")
    print("\n--- CAMP 2x2 FACTORIAL ---")
    for k, v in camp_diag["factorial"].items():
        print(f"  {k}: hits={v['hits_195']} spec={v['spec_23']} cm_spec={v['cm_spec_23']} fb={v['fb_hours_943']} cm_brier={v['cm_brier']} bo={v['bo_at_t']}/{v['bo_at_t30']}")
    print("\n--- KOREA 2x2 FACTORIAL (CIV) ---")
    for k, v in kor_diag["factorial"].items():
        vc = v["CIV"]
        print(f"  {k}: det={vc['det_12']} ({vc['det_exp_8']}E/{vc['det_loc_4']}L/{vc['det_loc_tight_4']}T) exp_fb={vc['exp_fb_all8_h']}h (dedup {vc['exp_fb_dedup3_h']}h) brier={vc['brier_buf']} cell_blk={vc['cell_blk_all']} ({vc['cell_blk_exp']}E/{vc['cell_blk_loc']}L)")
    print("\n--- KOREA 2x2 FACTORIAL (VAN / ENG) ---")
    for k, v in kor_diag["factorial"].items():
        for cn in ("VAN", "ENG"):
            vc = v[cn]
            print(f"  {k} {cn}: det={vc['det_12']} exp_fb={vc['exp_fb_all8_h']}h brier={vc['brier_buf']} cell_blk={vc['cell_blk_all']}")


if __name__ == "__main__":
    main()
