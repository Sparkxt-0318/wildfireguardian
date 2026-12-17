#!/usr/bin/env python3
"""Experiment 6 Phase A Benchmark: Continuous Combustion/Radiation Physics & Korean Stand Coupling.

Implements the frozen Phase A evaluation in `results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md`:
  1. Analytical limit-recovery and strict-monotonicity checks for `src/korean_fuel_physics_v2.py`.
  2. Field-measurement validation against Exp V's exact 21 published burns:
       - 12 Frankman et al. (2013) Table 2 burns (7 Surface, 3 Brush, 2 Crown)
       - 4 Butler et al. (2016) RxCADRE 2012 surface plots
       - 3 Morandini et al. (2006) stand-off shrub distances (5, 10, 15 m)
       - 2 ICFME boreal jack pine crown fire benchmarks (average & peak irradiance)
  3. Korean stand-type (`임상`) steep-slope standoff table across:
       PINUS_DENSIFLORA, PINUS_DENSIFLORA_MANAGED, MIXED_STAND, QUERCUS_BROADLEAF
       x R_ref in {0.15, 0.50, 1.00} m/s x slope in {0, 20, 30} deg x U in {3, 7, 12} m/s.
  4. Exact analytical crown-initiation ratio I_0(managed) / I_0(unmanaged) = (6.9/3.8)^1.5
     and March 2025 Korea RD1-RD12 road-blocking time shift T_block(e) when switching
     between unmanaged pine, managed pine, and oak broadleaf.

All outputs are model outputs in retrospective replay or literature comparison scenarios.
Zero frozen files or caches are modified.
"""
from __future__ import annotations

import json
import math
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_pass4_v2 import KST, UTC, load_korea_dataset  # noqa: E402
from scripts.run_exp6_pass4_v3 import (  # noqa: E402
    EXACT_KMA_STATIONS_LL,
    KoreaKMAWindV3,
    _causal_slice_v3,
)
from src import korean_fuel_physics as kfp  # noqa: E402
from src import korean_fuel_physics_v2 as kfp2  # noqa: E402
from src.pass4_v3 import (  # noqa: E402
    MIN_HEAD_SPREAD_MPS,
    PASS4V3Config,
    WIND_SPREAD_RULE_FRAC,
    UpstreamFront,
    campbell_butler_delta_vec,
    propagate_fire_front_upstream,
    wind_from_deg_to_downwind_unit,
)

OUT_JSON = ROOT / "results_exp6/exp6_fuel_physics_v2_results.json"

# Exact 12 Frankman et al. (2013, IJWF 22(2):157-167, Table 2) inputs matching
# `scripts/run_exp5_fuel_physics_audit.py` lines 742-755, plus opened residence time tau_r (s).
FRANKMAN_12: tuple[tuple[str, str, str, float, float, float, float, float | None, float | None, float], ...] = (
    # name, regime, dir, q_rad, q_conv, ros, L_meas, D_f_meas, tau_r_meas_s, w_kg_m2
    ("Rombo 1", "Surface", "Frontal", 20.0, 22.0, 0.05, 0.83, 0.68, 42.0, 0.47),
    ("Eglin 1", "Surface", "Frontal", 75.0, 60.0, 0.67, 1.25, 1.95, 17.0, 0.38),
    ("Eglin 2", "Surface", "Lateral", 24.0, 13.0, 0.18, 0.39, 0.22, 4.0, 0.33),
    ("Ichauway 1", "Surface", "Frontal", 115.0, 107.0, 0.53, 1.59, 3.12, 12.0, 0.57),
    ("Ichauway 2", "Surface", "Frontal", 105.0, 100.0, 0.17, 0.82, 0.64, 9.0, 0.17),
    ("Ichauway 3", "Surface", "Frontal", 90.0, 140.0, 0.42, 0.84, 3.00, 22.0, 0.28),
    ("Ichauway 4", "Surface", "Frontal", 59.0, 82.0, 0.13, 1.25, 2.33, 11.0, 0.38),
    ("Rombo 2", "Brush", "Frontal", 130.0, 94.0, 0.16, 2.40, None, 40.0, 0.54),
    ("Leadore 1", "Brush", "Lateral", 120.0, 26.0, 0.63, 1.44, 5.20, 10.0, 1.67),
    ("Leadore 2", "Brush", "Lateral", 132.0, 19.0, 0.63, 1.44, 5.20, 10.0, 1.67),
    ("Rat Creek", "Crown", "Frontal", 300.0, 42.0, 0.80, 30.00, 40.00, None, 5.25),
    ("Mill Creek", "Crown", "Lateral", 189.0, 32.0, 0.77, 20.00, 30.00, 50.0, 3.15),
)

# Exact 4 Butler et al. (2016, IJWF 25(1):76-89, Tables 3 & 5) RxCADRE 2012 inputs
RXCADRE_4: tuple[tuple[str, float, float, float, float, float, float, float, float], ...] = (
    # plot, I_B, H_meas, D_f, E_F_mean, E_F_max, Q_R, Q_C, T_air_C
    ("S5", 890.0, 0.45, 0.75, 14.5, 23.9, 3.7, 5.5, 682.0),
    ("L2G HIP 1", 1000.0, 0.90, 1.30, 38.4, 95.1, 9.5, 10.5, 868.0),
    ("L2G HIP 2", 2100.0, 0.60, 2.30, 31.0, 50.5, 10.6, 11.7, 809.0),
    ("L2G HIP 3", 2100.0, 0.75, 1.50, 41.0, 80.9, 10.2, 9.6, 739.0),
)

# Exact 3 Morandini et al. (2006) stand-off shrub points (Butler 2014 p. 296)
MORANDINI_3: tuple[tuple[float, float], ...] = (
    (5.0, 7.8),
    (10.0, 2.2),
    (15.0, 1.0),
)

# Exact 2 ICFME boreal jack pine crown fire benchmarks (Butler 2010/2014)
ICFME_2: tuple[tuple[str, float, float], ...] = (
    # label, q_meas_kw_m2, D_f_m (midpoint of 18-25 m flames)
    ("ICFME average irradiance", 200.0, 21.5),
    ("ICFME peak irradiance", 290.0, 21.5),
)


def _ratio_stats(vals: list[float]) -> dict[str, Any]:
    return {
        "n": len(vals),
        "median": round(float(statistics.median(vals)), 4),
        "mean": round(float(statistics.mean(vals)), 4),
        "min": round(float(min(vals)), 4),
        "max": round(float(max(vals)), 4),
        "values": [round(float(v), 4) for v in vals],
    }


def run_field_validation_21() -> dict[str, Any]:
    """Re-evaluate all 21 Exp V published field measurements side-by-side: v1 vs v2."""
    h_c = kfp.HEAT_CONTENT_CENTRAL_KJ_KG
    e_v1 = kfp.flame_emissive_power_kw_m2(kfp.DEFAULT_FLAME_TEMP_K, kfp.DEFAULT_EMISSIVITY)

    frankman_rows: list[dict[str, Any]] = []
    surf_lf_v1, surf_lf_v2 = [], []
    brush_lf_v1, brush_lf_v2 = [], []
    crown_lf_v1, crown_lf_v2 = [], []
    surf_e_v1, surf_e_v2_1200, surf_e_v2_1078 = [], [], []
    vig_names = {"Ichauway 1", "Ichauway 2", "Ichauway 3", "Rombo 2", "Leadore 1", "Leadore 2"}
    vig_e_v1, vig_e_v2_1200, vig_e_v2_1200_rombo_inf, vig_e_v2_1078 = [], [], [], []
    crown_e_v1, crown_e_v2 = [], []

    for name, regime, ddir, q_rad, q_conv, ros, l_meas, df_meas, tau_r_meas, w in FRANKMAN_12:
        cfb = 1.0 if regime == "Crown" else 0.0
        ib = h_c * w * ros
        lf_v1 = kfp.byram_flame_length_m(ib)
        lf_v2 = kfp2.blended_flame_length_m(cfb, ib)

        if df_meas is not None:
            df_used = df_meas
            df_note = "measured"
        elif tau_r_meas is not None:
            df_used = kfp2.flame_depth_from_ros_m(ros, tau_r_meas)
            df_note = f"ros_times_tau_r ({ros}*{tau_r_meas})"
        else:
            df_used = math.inf
            df_note = "optically_thick_fallback"

        e_v2_1200 = kfp2.finite_depth_emissive_power_kw_m2(cfb, df_used, t_surf_k=1200.0)
        e_v2_1078 = kfp2.finite_depth_emissive_power_kw_m2(cfb, df_used, t_surf_k=1078.0)
        e_v2_inf = kfp2.finite_depth_emissive_power_kw_m2(cfb, math.inf, t_surf_k=1200.0) if df_meas is None else e_v2_1200

        row = {
            "name": name,
            "regime": regime,
            "direction": ddir,
            "cfb": cfb,
            "I_B_kw_m": round(ib, 2),
            "L_meas_m": l_meas,
            "L_v1_m": round(lf_v1, 4),
            "L_v2_m": round(lf_v2, 4),
            "L_ratio_v1": round(lf_v1 / l_meas, 4),
            "L_ratio_v2": round(lf_v2 / l_meas, 4),
            "D_f_used_m": round(df_used, 4) if math.isfinite(df_used) else None,
            "D_f_source": df_note,
            "eps_v2": round(kfp2.optical_depth_emissivity(df_used), 5),
            "q_rad_meas_kw_m2": q_rad,
            "q_conv_meas_kw_m2": q_conv,
            "E_v1_kw_m2": round(e_v1, 3),
            "E_v2_1200_kw_m2": round(e_v2_1200, 3),
            "E_v2_1078_kw_m2": round(e_v2_1078, 3),
            "E_ratio_v1": round(e_v1 / q_rad, 4),
            "E_ratio_v2_1200": round(e_v2_1200 / q_rad, 4),
            "E_ratio_v2_1078": round(e_v2_1078 / q_rad, 4),
        }
        if df_meas is None:
            row["E_ratio_v2_1200_thick_fallback"] = round(e_v2_inf / q_rad, 4)
        frankman_rows.append(row)

        if regime == "Surface":
            surf_lf_v1.append(lf_v1 / l_meas)
            surf_lf_v2.append(lf_v2 / l_meas)
            surf_e_v1.append(e_v1 / q_rad)
            surf_e_v2_1200.append(e_v2_1200 / q_rad)
            surf_e_v2_1078.append(e_v2_1078 / q_rad)
        elif regime == "Brush":
            brush_lf_v1.append(lf_v1 / l_meas)
            brush_lf_v2.append(lf_v2 / l_meas)
        else:
            crown_lf_v1.append(lf_v1 / l_meas)
            crown_lf_v2.append(lf_v2 / l_meas)
            crown_e_v1.append(e_v1 / q_rad)
            crown_e_v2.append(e_v2_1200 / q_rad)

        if name in vig_names:
            vig_e_v1.append(e_v1 / q_rad)
            vig_e_v2_1200.append(e_v2_1200 / q_rad)
            vig_e_v2_1200_rombo_inf.append(e_v2_inf / q_rad)
            vig_e_v2_1078.append(e_v2_1078 / q_rad)

    # RxCADRE 2012 (4 surface plots)
    rxc_rows: list[dict[str, Any]] = []
    rxc_lh_v1, rxc_lh_v2 = [], []
    rxc_r_v1, rxc_r_v2_1200, rxc_r_v2_1078 = [], [], []
    rxc_rmax_v1, rxc_rmax_v2_1200 = [], []
    rxc_ae_v1, rxc_ae_v2_1200, rxc_ae_v2_1078 = [], [], []

    for plot, ib, h_meas, df_m, ef_mean, ef_max, qr_m, qc_m, tair_c in RXCADRE_4:
        lf_v1 = kfp.byram_flame_length_m(ib)
        lf_v2 = kfp2.blended_flame_length_m(0.0, ib)
        ev2_1200 = kfp2.finite_depth_emissive_power_kw_m2(0.0, df_m, t_surf_k=1200.0)
        ev2_1078 = kfp2.finite_depth_emissive_power_kw_m2(0.0, df_m, t_surf_k=1078.0)
        rxc_rows.append({
            "plot": plot,
            "I_B_kw_m": ib,
            "H_meas_m": h_meas,
            "D_f_m": df_m,
            "eps_v2": round(kfp2.optical_depth_emissivity(df_m), 5),
            "E_F_mean_kw_m2": ef_mean,
            "E_F_max_kw_m2": ef_max,
            "L_ratio_v1": round(lf_v1 / h_meas, 4),
            "L_ratio_v2": round(lf_v2 / h_meas, 4),
            "E_v1_kw_m2": round(e_v1, 3),
            "E_v2_1200_kw_m2": round(ev2_1200, 3),
            "E_v2_1078_kw_m2": round(ev2_1078, 3),
            "ratio_mean_v1": round(e_v1 / ef_mean, 4),
            "ratio_mean_v2_1200": round(ev2_1200 / ef_mean, 4),
            "ratio_mean_v2_1078": round(ev2_1078 / ef_mean, 4),
            "ratio_max_v1": round(e_v1 / ef_max, 4),
            "ratio_max_v2_1200": round(ev2_1200 / ef_max, 4),
        })
        rxc_lh_v1.append(lf_v1 / h_meas)
        rxc_lh_v2.append(lf_v2 / h_meas)
        rxc_r_v1.append(e_v1 / ef_mean)
        rxc_r_v2_1200.append(ev2_1200 / ef_mean)
        rxc_r_v2_1078.append(ev2_1078 / ef_mean)
        rxc_rmax_v1.append(e_v1 / ef_max)
        rxc_rmax_v2_1200.append(ev2_1200 / ef_max)
        rxc_ae_v1.append(abs(e_v1 - ef_mean))
        rxc_ae_v2_1200.append(abs(ev2_1200 - ef_mean))
        rxc_ae_v2_1078.append(abs(ev2_1078 - ef_mean))

    def _bias_reductions(r_base: list[float], r_new: list[float], ae_base: list[float], ae_new: list[float]) -> dict[str, float]:
        med_ex_b = statistics.median(abs(x - 1.0) for x in r_base)
        med_ex_n = statistics.median(abs(x - 1.0) for x in r_new)
        mean_ex_b = statistics.mean(abs(x - 1.0) for x in r_base)
        mean_ex_n = statistics.mean(abs(x - 1.0) for x in r_new)
        med_r_b, med_r_n = statistics.median(r_base), statistics.median(r_new)
        mean_r_b, mean_r_n = statistics.mean(r_base), statistics.mean(r_new)
        mae_b, mae_n = statistics.mean(ae_base), statistics.mean(ae_new)
        return {
            "median_abs_excess_ratio_base": round(med_ex_b, 4),
            "median_abs_excess_ratio_new": round(med_ex_n, 4),
            "median_abs_excess_ratio_drop_pct": round(100.0 * (med_ex_b - med_ex_n) / med_ex_b, 2),
            "mean_abs_excess_ratio_drop_pct": round(100.0 * (mean_ex_b - mean_ex_n) / mean_ex_b, 2),
            "mean_abs_flux_err_base_kw_m2": round(mae_b, 3),
            "mean_abs_flux_err_new_kw_m2": round(mae_n, 3),
            "mean_abs_flux_err_drop_pct": round(100.0 * (mae_b - mae_n) / mae_b, 2),
            "median_ratio_drop_pct": round(100.0 * (med_r_b - med_r_n) / med_r_b, 2),
            "mean_ratio_drop_pct": round(100.0 * (mean_r_b - mean_r_n) / mean_r_b, 2),
        }

    rxc_bias_1200 = _bias_reductions(rxc_r_v1, rxc_r_v2_1200, rxc_ae_v1, rxc_ae_v2_1200)
    rxc_bias_1078 = _bias_reductions(rxc_r_v1, rxc_r_v2_1078, rxc_ae_v1, rxc_ae_v2_1078)

    # Morandini et al. (2006) 3 stand-off shrub distances (L_f = 2.5 m, D_f = 2.5 m, z_r = 1.0 m)
    mor_rows: list[dict[str, Any]] = []
    mor_w20_v1, mor_w20_v2_1200, mor_w20_v2_1078 = [], [], []
    mor_wp_v1, mor_wp_v2_1200, mor_wp_v2_1078 = [], [], []
    for d_m, q_meas in MORANDINI_3:
        q20_v1 = kfp.radiant_heat_flux_kw_m2(d_m, 2.5, front_width_mode="fixed_20m", receiver_height_m=1.0)
        q20_v2_12 = kfp2.radiant_heat_flux_v2_kw_m2(
            d_m, 2.5, cfb=0.0, flame_depth_m=2.5, front_width_mode="fixed_20m", t_surf_k=1200.0, receiver_height_m=1.0
        )
        q20_v2_10 = kfp2.radiant_heat_flux_v2_kw_m2(
            d_m, 2.5, cfb=0.0, flame_depth_m=2.5, front_width_mode="fixed_20m", t_surf_k=1078.0, receiver_height_m=1.0
        )
        qp_v1 = kfp.radiant_heat_flux_kw_m2(d_m, 2.5, front_width_mode="butler_cohen_4x", receiver_height_m=1.0)
        qp_v2_12 = kfp2.radiant_heat_flux_v2_kw_m2(
            d_m, 2.5, cfb=0.0, flame_depth_m=2.5, front_width_mode="butler_cohen_4x", t_surf_k=1200.0, receiver_height_m=1.0
        )
        qp_v2_10 = kfp2.radiant_heat_flux_v2_kw_m2(
            d_m, 2.5, cfb=0.0, flame_depth_m=2.5, front_width_mode="butler_cohen_4x", t_surf_k=1078.0, receiver_height_m=1.0
        )
        mor_rows.append({
            "distance_m": d_m,
            "q_meas_kw_m2": q_meas,
            "eps_v2": round(kfp2.optical_depth_emissivity(2.5), 5),
            "W20_v1": round(q20_v1, 3),
            "W20_v2_1200": round(q20_v2_12, 3),
            "W20_v2_1078": round(q20_v2_10, 3),
            "W20_ratio_v1": round(q20_v1 / q_meas, 4),
            "W20_ratio_v2_1200": round(q20_v2_12 / q_meas, 4),
            "W20_ratio_v2_1078": round(q20_v2_10 / q_meas, 4),
            "Wprop_v1": round(qp_v1, 3),
            "Wprop_v2_1200": round(qp_v2_12, 3),
            "Wprop_v2_1078": round(qp_v2_10, 3),
            "Wprop_ratio_v1": round(qp_v1 / q_meas, 4),
            "Wprop_ratio_v2_1200": round(qp_v2_12 / q_meas, 4),
            "Wprop_ratio_v2_1078": round(qp_v2_10 / q_meas, 4),
        })
        mor_w20_v1.append(q20_v1 / q_meas)
        mor_w20_v2_1200.append(q20_v2_12 / q_meas)
        mor_w20_v2_1078.append(q20_v2_10 / q_meas)
        mor_wp_v1.append(qp_v1 / q_meas)
        mor_wp_v2_1200.append(qp_v2_12 / q_meas)
        mor_wp_v2_1078.append(qp_v2_10 / q_meas)

    # ICFME (2 benchmarks)
    icfme_rows: list[dict[str, Any]] = []
    for label, q_meas, df_m in ICFME_2:
        ev2 = kfp2.finite_depth_emissive_power_kw_m2(1.0, df_m)
        icfme_rows.append({
            "label": label,
            "q_meas_kw_m2": q_meas,
            "D_f_m": df_m,
            "eps_v2": round(kfp2.optical_depth_emissivity(df_m), 7),
            "E_v1_kw_m2": round(e_v1, 3),
            "E_v2_kw_m2": round(ev2, 3),
            "ratio_v1": round(e_v1 / q_meas, 4),
            "ratio_v2": round(ev2 / q_meas, 4),
        })
        if "peak" in label:
            crown_e_v1.append(e_v1 / q_meas)
            crown_e_v2.append(ev2 / q_meas)

    summary_buckets = {
        "a_surface_flame_length_frankman_n7": {
            "v1": _ratio_stats(surf_lf_v1),
            "v2": _ratio_stats(surf_lf_v2),
            "rxcadre_L_over_H_n4_v1": _ratio_stats(rxc_lh_v1),
            "rxcadre_L_over_H_n4_v2": _ratio_stats(rxc_lh_v2),
            "brush_frankman_n3_v1": _ratio_stats(brush_lf_v1),
            "brush_frankman_n3_v2": _ratio_stats(brush_lf_v2),
        },
        "b_crown_flame_length_frankman_n2": {
            "v1": _ratio_stats(crown_lf_v1),
            "v2": _ratio_stats(crown_lf_v2),
        },
        "c_thin_surface_emissive_power_rxcadre_n4": {
            "v1_1200K_eps1": _ratio_stats(rxc_r_v1),
            "v2_1200K_finite_df": _ratio_stats(rxc_r_v2_1200),
            "v2_1078K_finite_df": _ratio_stats(rxc_r_v2_1078),
            "v1_vs_EFmax": _ratio_stats(rxc_rmax_v1),
            "v2_1200K_vs_EFmax": _ratio_stats(rxc_rmax_v2_1200),
            "bias_reduction_1200K": rxc_bias_1200,
            "bias_reduction_1078K": rxc_bias_1078,
            "frankman_surface_n7_v1": _ratio_stats(surf_e_v1),
            "frankman_surface_n7_v2_1200K": _ratio_stats(surf_e_v2_1200),
            "frankman_surface_n7_v2_1078K": _ratio_stats(surf_e_v2_1078),
        },
        "d_vigorous_surface_brush_irradiance_n6": {
            "v1_1200K_eps1": _ratio_stats(vig_e_v1),
            "v2_1200K_finite_df": _ratio_stats(vig_e_v2_1200),
            "v2_1200K_rombo2_thick": _ratio_stats(vig_e_v2_1200_rombo_inf),
            "v2_1078K_finite_df": _ratio_stats(vig_e_v2_1078),
        },
        "e_crown_peak_irradiance_n3": {
            "v1_1200K_eps1": _ratio_stats(crown_e_v1),
            "v2_1400K_finite_df": _ratio_stats(crown_e_v2),
            "icfme_average_200_v1_ratio": round(e_v1 / 200.0, 4),
            "icfme_average_200_v2_ratio": round(icfme_rows[0]["ratio_v2"], 4),
        },
        "f_standoff_shrub_flux_morandini_n3": {
            "W20_v1_1200K_eps1": _ratio_stats(mor_w20_v1),
            "W20_v2_1200K_epsDf": _ratio_stats(mor_w20_v2_1200),
            "W20_v2_1078K_epsDf": _ratio_stats(mor_w20_v2_1078),
            "Wprop_v1_1200K_eps1": _ratio_stats(mor_wp_v1),
            "Wprop_v2_1200K_epsDf": _ratio_stats(mor_wp_v2_1200),
            "Wprop_v2_1078K_epsDf": _ratio_stats(mor_wp_v2_1078),
        },
    }

    return {
        "n_total_burns": len(frankman_rows) + len(rxc_rows) + len(mor_rows) + len(icfme_rows),
        "frankman_12": frankman_rows,
        "rxcadre_4": rxc_rows,
        "morandini_3": mor_rows,
        "icfme_2": icfme_rows,
        "summary_buckets": summary_buckets,
    }


def run_korean_stand_sweep() -> dict[str, Any]:
    """Compute exact D_safe(7 kW/m^2) and Delta_sw(theta, U) * D_safe across Korean stands."""
    rows: list[dict[str, Any]] = []
    for sid in kfp2.PHASE_A_STAND_IDS:
        for r_ref in (0.15, 0.50, 1.00):
            base = kfp2.evaluate_stand_fire_and_radiation_v2(
                sid, 0.06, r_ref, bound="central", front_width_mode="fixed_20m"
            )
            base_375 = kfp2.evaluate_stand_fire_and_radiation_v2(
                sid, 0.06, r_ref, bound="central", front_width_mode="long_line_375m"
            )
            base_lo = kfp2.evaluate_stand_fire_and_radiation_v2(
                sid, 0.06, r_ref, bound="low", front_width_mode="fixed_20m"
            )
            base_hi = kfp2.evaluate_stand_fire_and_radiation_v2(
                sid, 0.06, r_ref, bound="high", front_width_mode="fixed_20m"
            )
            sw_table: dict[str, Any] = {}
            for slope_deg in (0.0, 20.0, 30.0):
                s_key = f"slope_{int(slope_deg)}deg"
                sw_table[s_key] = {}
                for u_mps in (3.0, 7.0, 12.0):
                    delta = kfp2.slope_wind_standoff_factor(slope_deg, u_mps, "extreme")
                    sw_table[s_key][f"U_{int(u_mps)}ms"] = {
                        "delta_sw": delta,
                        "d_safe_sw_W20_m": round(delta * base.d_safe_7kw_m, 2),
                        "d_safe_sw_W375_m": round(delta * base_375.d_safe_7kw_m, 2),
                    }
            rows.append({
                "stand_id": sid,
                "r_ref_ms": r_ref,
                "r_eff_ms": round(base.r_eff_ms, 4),
                "i_surface_kw_m": round(base.i_surface_kw_m, 1),
                "i_0_crown_kw_m": round(base.i_0_crown_kw_m, 1),
                "crown_initiated": base.crown_initiated,
                "cfb": round(base.crown_fraction_burned, 4),
                "i_byram_kw_m": round(base.i_byram_kw_m, 1),
                "L_f_byram_m": round(base.flame_length_byram_m, 3),
                "L_f_thomas_m": round(base.flame_length_thomas_m, 3),
                "L_f_blended_m": round(base.flame_length_blended_m, 3),
                "tau_r_s": round(base.tau_r_s, 2),
                "D_f_m": round(base.flame_depth_m, 3),
                "T_eff_K": round(base.flame_temp_eff_k, 1),
                "eps_eff": round(base.emissivity_eff, 5),
                "E_kw_m2": round(base.emissive_power_kw_m2, 2),
                "d_safe_7kw_W20_central_m": round(base.d_safe_7kw_m, 2),
                "d_safe_7kw_W20_low_m": round(base_lo.d_safe_7kw_m, 2),
                "d_safe_7kw_W20_high_m": round(base_hi.d_safe_7kw_m, 2),
                "d_safe_7kw_W375_central_m": round(base_375.d_safe_7kw_m, 2),
                "steep_slope_sw": sw_table,
            })

    # Residence-time sensitivity tau_r in {10, 30, 50, inf} s at R_ref in {0.15, 0.50} m/s
    tau_sens: list[dict[str, Any]] = []
    for sid in ("PINUS_DENSIFLORA", "PINUS_DENSIFLORA_MANAGED", "QUERCUS_BROADLEAF"):
        for r_ref in (0.15, 0.50):
            entry: dict[str, Any] = {"stand_id": sid, "r_ref_ms": r_ref, "d_safe_7kw_W20_by_tau": {}}
            for tr_lbl, tr_val in (("10s", 10.0), ("30s", 30.0), ("50s", 50.0), ("inf", math.inf)):
                res = kfp2.evaluate_stand_fire_and_radiation_v2(
                    sid, 0.06, r_ref, bound="central", tau_r_s=tr_val, front_width_mode="fixed_20m"
                )
                entry["d_safe_7kw_W20_by_tau"][tr_lbl] = round(res.d_safe_7kw_m, 2)
            tau_sens.append(entry)

    # Analytical continuous shift Delta_T_block = (D_block(A) - D_block(B)) / R_eff (minutes)
    lookup = {(r["stand_id"], r["r_ref_ms"]): r for r in rows}
    cont_shifts: list[dict[str, Any]] = []
    for r_ref in (0.15, 0.50, 1.00):
        for slope_deg, u_mps in ((0.0, 3.0), (20.0, 7.0), (30.0, 7.0), (30.0, 12.0)):
            sk, uk = f"slope_{int(slope_deg)}deg", f"U_{int(u_mps)}ms"
            r_unm = lookup[("PINUS_DENSIFLORA", r_ref)]
            r_mng = lookup[("PINUS_DENSIFLORA_MANAGED", r_ref)]
            r_oak = lookup[("QUERCUS_BROADLEAF", r_ref)]
            for wm_key, wm_lbl in (("d_safe_sw_W20_m", "W20"), ("d_safe_sw_W375_m", "W375")):
                du = r_unm["steep_slope_sw"][sk][uk][wm_key]
                dm = r_mng["steep_slope_sw"][sk][uk][wm_key]
                do = r_oak["steep_slope_sw"][sk][uk][wm_key]
                cont_shifts.append({
                    "r_ref_ms": r_ref,
                    "slope_deg": slope_deg,
                    "U_mps": u_mps,
                    "front_width": wm_lbl,
                    "D_unmanaged_m": du,
                    "D_managed_m": dm,
                    "D_oak_m": do,
                    "dt_managed_minus_unmanaged_min": round((du - dm) / max(r_ref, 1e-6) / 60.0, 2),
                    "dt_oak_minus_unmanaged_min": round((du - do) / max(r_ref, 1e-6) / 60.0, 2),
                })

    return {
        "fmc": 0.06,
        "burn_condition": "extreme",
        "grid_rows": rows,
        "tau_r_sensitivity": tau_sens,
        "continuous_analytical_shifts": cont_shifts,
    }


def run_korea_rd1_rd12_stand_shifts() -> dict[str, Any]:
    """Quantify discrete road-blocking time shifts T_block(e) on March 2025 Korea RD1-RD12
    (386 unique cells, exact KMA ASOS coords, fire_discs.json, 10-min ticks) when switching
    between PINUS_DENSIFLORA, PINUS_DENSIFLORA_MANAGED, and QUERCUS_BROADLEAF."""
    kor = load_korea_dataset()
    corridors = kor["corridors"]
    disc_xy = kor["disc_xy"]
    disc_t_s = kor["disc_t_s"]
    disc_rad = kor["disc_rad"]
    disc_elev = kor["disc_elev"]
    kma = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)

    t_start = datetime(2025, 3, 25, 6, 0, tzinfo=KST).astimezone(UTC).timestamp()
    t_end = datetime(2025, 3, 26, 8, 0, tzinfo=KST).astimezone(UTC).timestamp()
    step_s = 600.0
    times = np.arange(t_start, t_end + 1.0, step_s)
    n_t = len(times)

    unique_pts: dict[str, dict[str, Any]] = {}
    for corr in corridors:
        for p in corr["points"]:
            unique_pts[p["cell_id"]] = p
    cids_sorted = sorted(unique_pts.keys())
    cfg = PASS4V3Config()
    stands = ("PINUS_DENSIFLORA", "PINUS_DENSIFLORA_MANAGED", "QUERCUS_BROADLEAF")

    # Memoize D_safe(7 kW/m^2) by (stand_id, r_input_round, front_width_mode)
    dsafe_cache: dict[tuple[str, float, str], float] = {}

    def _dsafe(sid: str, r_in: float, wm: str) -> float:
        key = (sid, round(r_in, 4), wm)
        v = dsafe_cache.get(key)
        if v is None:
            v = kfp2.evaluate_stand_fire_and_radiation_v2(
                sid, 0.06, key[1], bound="central", front_width_mode=wm
            ).d_safe_7kw_m
            dsafe_cache[key] = v
        return v

    # For each (disc_set, upstream_mode), precompute min_i(fd_i / delta_i) per (cell, tick)
    # because fd_i <= delta_i * D_safe(stand)  <=>  min_i(fd_i / delta_i) <= D_safe(stand)!
    results: dict[str, Any] = {}
    viirs_mask = disc_rad <= 500.0
    datasets = (
        ("full_discs", disc_xy, disc_t_s, disc_rad, disc_elev),
        ("viirs_only", disc_xy[viirs_mask], disc_t_s[viirs_mask], disc_rad[viirs_mask], disc_elev[viirs_mask]),
    )
    regimes = (
        ("cruz_wind_W20", None, "fixed_20m"),
        ("cruz_wind_W375", None, "long_line_375m"),
        ("moderate_0p15_W20", 0.15, "fixed_20m"),
        ("moderate_0p15_W375", 0.15, "long_line_375m"),
    )

    for ds_name, dxy, dt, dr, delv in datasets:
        tick_slices = [_causal_slice_v3(dxy, dt, dr, delv, float(t), cfg) for t in times]
        for up_mode in ("none", "wind_ellipse"):
            front_cache: dict[tuple[int, float, float], UpstreamFront] = {}

            def _get_front(ti: int, ws: float, wd: float) -> UpstreamFront:
                fk = (ti, 0.0 if up_mode == "none" else ws, 0.0 if up_mode == "none" else wd)
                fr = front_cache.get(fk)
                if fr is None:
                    fxy, ft, frad, fel = tick_slices[ti]
                    fr = propagate_fire_front_upstream(
                        fxy, ft, float(times[ti]), mode=up_mode,
                        fire_radius_m=frad, fire_elev_m=fel,
                        wind_mps=ws, wind_from_deg=wd,
                        flaming_residence_s=cfg.flaming_residence_s, use_burnout=True,
                    )
                    front_cache[fk] = fr
                return fr

            # Store min_ratio (fd / delta) and local wind ws for each (cell, tick)
            n_c = len(cids_sorted)
            min_ratio = np.full((n_c, n_t), np.inf, dtype=float)
            ws_grid = np.zeros((n_c, n_t), dtype=float)
            for ci, cid in enumerate(cids_sorted):
                p = unique_pts[cid]
                px, py = p["xy"]
                el = p["elev_m"]
                slp = p["slope_pct"]
                for ti in range(n_t):
                    tf = float(times[ti])
                    ws, wd, _ = kma.at(tf, (px, py), mode="sustained")
                    ws_grid[ci, ti] = ws
                    fr = _get_front(ti, ws, wd)
                    if fr.n_sources == 0:
                        continue
                    ages = tf - fr.raw_fire_t_s
                    act = (ages >= 0.0) & (ages <= cfg.flaming_residence_s)
                    if not np.any(act):
                        continue
                    fd_act, nx, ny = fr.distance_and_normal((px, py), mask=act)
                    # Quick skip if closest raw front is > 5000 m (max Delta * D_safe <= 10 * 400 = 4000 m)
                    if float(np.min(fd_act)) > 5000.0:
                        continue
                    ux, uy = wind_from_deg_to_downwind_unit(wd)
                    cos_act = nx * ux + ny * uy
                    eff_wind = ws * np.maximum(0.0, cos_act)
                    f_xy_act = fr.raw_fire_xy[act]
                    d_raw_act = np.hypot(px - f_xy_act[:, 0], py - f_xy_act[:, 1])
                    if el is not None and fr.raw_fire_elev_m is not None:
                        dz = float(el) - fr.raw_fire_elev_m[act]
                        path_slope = np.where(dz > 0.0, 100.0 * dz / np.maximum(d_raw_act, 30.0), 0.0)
                        eff_slope = np.where(dz >= 0.0, np.maximum(slp, path_slope), 0.0)
                    else:
                        eff_slope = np.where(cos_act > 0.0, max(0.0, float(slp)), 0.0)
                    deltas = campbell_butler_delta_vec(eff_slope, eff_wind, "extreme")
                    min_ratio[ci, ti] = float(np.min(fd_act / np.maximum(deltas, 1e-6)))

            cid_to_i = {c: i for i, c in enumerate(cids_sorted)}
            for reg_name, r_fixed, wm in regimes:
                # Build D_safe threshold grid per stand
                t_block_cell: dict[str, dict[str, float]] = {}
                for sid in stands:
                    if r_fixed is not None:
                        thr = np.full((n_c, n_t), _dsafe(sid, r_fixed, wm), dtype=float)
                    else:
                        r_grid = np.maximum(MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC * ws_grid)
                        uniq_r = np.unique(np.round(r_grid, 4))
                        rmap = {float(rv): _dsafe(sid, float(rv), wm) for rv in uniq_r}
                        thr = np.vectorize(rmap.get)(np.round(r_grid, 4))
                    blk_mask = min_ratio <= thr
                    tb_map: dict[str, float] = {}
                    for ci, cid in enumerate(cids_sorted):
                        hits = np.flatnonzero(blk_mask[ci])
                        tb_map[cid] = float(times[int(hits[0])]) if hits.size > 0 else math.inf
                    t_block_cell[sid] = tb_map

                def _shift_summary(sid_ref: str, sid_alt: str) -> dict[str, Any]:
                    # Positive shift = alt blocks LATER than ref (more evacuation lead time)
                    both_finite: list[float] = []
                    alt_unblocked_cnt = 0
                    ref_unblocked_cnt = 0
                    for cid in cids_sorted:
                        tr = t_block_cell[sid_ref][cid]
                        ta = t_block_cell[sid_alt][cid]
                        if math.isfinite(tr) and math.isfinite(ta):
                            both_finite.append((ta - tr) / 60.0)
                        elif math.isfinite(tr) and not math.isfinite(ta):
                            alt_unblocked_cnt += 1
                        elif not math.isfinite(tr) and math.isfinite(ta):
                            ref_unblocked_cnt += 1
                    nz = [x for x in both_finite if abs(x) > 1e-9]
                    return {
                        "n_both_blocked": len(both_finite),
                        "n_shifted_cells": len(nz),
                        "n_later_than_ref": sum(1 for x in both_finite if x > 1e-9),
                        "n_earlier_than_ref": sum(1 for x in both_finite if x < -1e-9),
                        "n_ref_blocked_alt_never_blocked": alt_unblocked_cnt,
                        "n_ref_never_blocked_alt_blocked": ref_unblocked_cnt,
                        "mean_shift_min": round(float(np.mean(both_finite)), 3) if both_finite else None,
                        "median_shift_min": round(float(np.median(both_finite)), 3) if both_finite else None,
                        "max_shift_min": round(float(max(both_finite)), 2) if both_finite else None,
                        "min_shift_min": round(float(min(both_finite)), 2) if both_finite else None,
                        "mean_nonzero_shift_min": round(float(np.mean(nz)), 2) if nz else None,
                    }

                per_rd: dict[str, Any] = {}
                for corr in corridors:
                    rid = corr["id"]
                    rec_t = corr["recorded_t_s"]
                    pts_ids = [p["cell_id"] for p in corr["points"]]
                    tb_rd = {
                        sid: min((t_block_cell[sid][cid] for cid in pts_ids), default=math.inf)
                        for sid in stands
                    }
                    per_rd[rid] = {
                        "recorded_kst": corr["recorded_kst"],
                        "is_expressway": corr["is_expressway"],
                        "t_block_rel_rec_min": {
                            sid: round((tb_rd[sid] - rec_t) / 60.0, 1) if math.isfinite(tb_rd[sid]) else None
                            for sid in stands
                        },
                        "shift_managed_minus_unmanaged_min": (
                            round((tb_rd["PINUS_DENSIFLORA_MANAGED"] - tb_rd["PINUS_DENSIFLORA"]) / 60.0, 1)
                            if (math.isfinite(tb_rd["PINUS_DENSIFLORA_MANAGED"]) and math.isfinite(tb_rd["PINUS_DENSIFLORA"]))
                            else None
                        ),
                        "shift_oak_minus_unmanaged_min": (
                            round((tb_rd["QUERCUS_BROADLEAF"] - tb_rd["PINUS_DENSIFLORA"]) / 60.0, 1)
                            if (math.isfinite(tb_rd["QUERCUS_BROADLEAF"]) and math.isfinite(tb_rd["PINUS_DENSIFLORA"]))
                            else None
                        ),
                    }

                results[f"{ds_name}__{up_mode}__{reg_name}"] = {
                    "disc_set": ds_name,
                    "upstream_mode": up_mode,
                    "regime": reg_name,
                    "cells_blocked_count": {
                        sid: sum(1 for v in t_block_cell[sid].values() if math.isfinite(v)) for sid in stands
                    },
                    "cell_shift_managed_vs_unmanaged": _shift_summary("PINUS_DENSIFLORA", "PINUS_DENSIFLORA_MANAGED"),
                    "cell_shift_oak_vs_unmanaged": _shift_summary("PINUS_DENSIFLORA", "QUERCUS_BROADLEAF"),
                    "cell_shift_oak_vs_managed": _shift_summary("PINUS_DENSIFLORA_MANAGED", "QUERCUS_BROADLEAF"),
                    "corridors_RD1_RD12": per_rd,
                }

    return {
        "n_unique_cells": len(cids_sorted),
        "n_ticks": n_t,
        "tick_step_s": step_s,
        "configs": results,
    }


def main() -> int:
    t0 = time.perf_counter()
    print("[Phase A 1/4] Verifying analytical invariants...", flush=True)
    inv = kfp2.verify_v2_analytical_invariants()
    print(f"  invariants pass={inv['pass']}, I_cross={inv['i_crossover_kw_m']} kW/m, I_0 ratio={inv['i0_managed_vs_unmanaged']['ratio_i0_managed_over_unmanaged']:.6f}", flush=True)

    print("[Phase A 2/4] Validating against Exp V's 21 published burns...", flush=True)
    fv = run_field_validation_21()
    sb = fv["summary_buckets"]
    print(f"  crown L_f ratio: v1={sb['b_crown_flame_length_frankman_n2']['v1']['median']:.3f}x -> v2={sb['b_crown_flame_length_frankman_n2']['v2']['median']:.3f}x", flush=True)
    print(f"  RxCADRE median |ratio-1| drop (1200K): {sb['c_thin_surface_emissive_power_rxcadre_n4']['bias_reduction_1200K']['median_abs_excess_ratio_drop_pct']:.2f}%", flush=True)
    print(f"  crown peak E ratio: v1={sb['e_crown_peak_irradiance_n3']['v1_1200K_eps1']['median']:.3f}x -> v2={sb['e_crown_peak_irradiance_n3']['v2_1400K_finite_df']['median']:.3f}x", flush=True)

    print("[Phase A 3/4] Computing Korean stand-type steep-slope standoff grid...", flush=True)
    sweep = run_korean_stand_sweep()

    print("[Phase A 4/4] Computing March 2025 Korea RD1-RD12 stand-type T_block shifts...", flush=True)
    kr = run_korea_rd1_rd12_stand_shifts()
    print(f"  Korea shifts done ({len(kr['configs'])} configs)", flush=True)

    # Evaluate frozen A-1 gate checks
    surf_med_v1 = sb["a_surface_flame_length_frankman_n7"]["v1"]["median"]
    surf_med_v2 = sb["a_surface_flame_length_frankman_n7"]["v2"]["median"]
    crown_lf_med = sb["b_crown_flame_length_frankman_n2"]["v2"]["median"]
    rxc_bias_med_ex = sb["c_thin_surface_emissive_power_rxcadre_n4"]["bias_reduction_1200K"]["median_abs_excess_ratio_drop_pct"]
    rxc_mae_drop = sb["c_thin_surface_emissive_power_rxcadre_n4"]["bias_reduction_1200K"]["mean_abs_flux_err_drop_pct"]
    crown_e_med = sb["e_crown_peak_irradiance_n3"]["v2_1400K_finite_df"]["median"]
    i0_diff = inv["i0_managed_vs_unmanaged"]["abs_diff"]

    a1_checks = {
        "analytical_invariants_pass": inv["pass"],
        "crown_lf_median_in_0p80_1p80": 0.80 <= crown_lf_med <= 1.80,
        "surface_lf_not_degraded": abs(surf_med_v2 - surf_med_v1) <= 1e-12,
        "rxcadre_median_excess_bias_drop_ge_30pct": rxc_bias_med_ex >= 30.0,
        "rxcadre_mean_abs_flux_err_drop_ge_30pct": rxc_mae_drop >= 30.0,
        "crown_peak_irradiance_in_0p70_1p25": 0.70 <= crown_e_med <= 1.25,
        "i0_ratio_exact": i0_diff <= 1e-9,
    }
    a1_pass = all(a1_checks.values())

    payload = {
        "protocol": "results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md",
        "note": "Model output in retrospective replay and published field-measurement comparison scenarios.",
        "constant_provenance": kfp2.V2_CONSTANT_PROVENANCE,
        "analytical_invariants": inv,
        "field_validation_21": fv,
        "korean_stand_sweep": sweep,
        "korea_rd1_rd12_stand_shifts": kr,
        "verdict_A_1": "PASS" if a1_pass else "FAIL",
        "verdict_A_1_checks": a1_checks,
        "wall_s": round(time.perf_counter() - t0, 2),
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {OUT_JSON} in {payload['wall_s']}s | A-1 = {payload['verdict_A_1']}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
