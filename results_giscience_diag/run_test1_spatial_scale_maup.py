#!/usr/bin/env python3
"""GIScience 2027 Diagnostic Test 1: Spatial-Scale & MAUP Footprint Sensitivity.

Purely analytical, real-data-only, zero-retuning diagnostic on the already-verified
Exp 12, Exp 13, Exp 18, and Satellite-Ablation outputs (pinned to commit 84a796e).

Computes across all 7 unified wildfires (Camp, Palisades, Eaton, Lahaina, Uiseong,
Uljin, Gangneung):
  1. Basin spatial span (km): evacuation-origin convex-hull diameter (primary),
     burned-road footprint diameter, and full road-graph diameter.
  2. Road-network compactness: Polsby-Popper isoperimetric quotient, road density
     (km/km^2), origin density, mean edge length, and inter-corridor spacing.
  3. Sensor-to-basin scale ratios:
       GEO (2000 m / span), VIIRS (375 m / span), CopDEM (30 m / span),
       plus areal MAUP footprint share (4 km^2 / origin_hull_area_km^2).
  4. Exact 7-fire hazard-stream audit on identical (edge, tick) panels comparing
     verified Exp 13/17/18 `historical_oracle`, `pass4_viirs_polar`, and
     `pass4_geo_m03` adapters:
       - M03 false-block rate (edge-tick FPR, ever-blocked FPR, corridor FPR,
         and incremental M03 - VIIRS FPR delta)
       - M03 lead-time gain over polar VIIRS (median & mean minutes on
         oracle-blocked edges, both matched-detected and horizon-censored, plus
         recall gain and Exp 13 MILP/routing metrics)
       - Independent 4-fire historical road-report cross-check from
         `results_sat_ablation/`.
  5. Exp 12 +/-1.5 km geolocation drift sensitivity (n = 6 Exp 12 fires; Lahaina
     documented honestly as not in Exp 12 / 1-corridor topology).
  6. Spearman rho, Kendall tau, Pearson r / OLS R^2 (linear & log10 scale ratio),
     and exact two-sided p-values across primary and sensitivity definitions.

All routing, passability, queue, entrapment-exposure, and assisted-rescue figures
are strictly model outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import os

for _env in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[_env] = "1"

import json
import math
import pickle
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats
from scipy.spatial import ConvexHull, distance
from shapely.geometry import MultiPoint, Point

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp13_unified_benchmark import ALL_SEVEN_FIRES, load_exp13_fire_bundle
from src.dynamic_router import RouterConfig, enumerate_exit_corridors

OUT_DIR = ROOT / "results_giscience_diag"
OUT_JSON = OUT_DIR / "test1_spatial_scale_maup.json"
EXP17_STREAM_CACHE = Path(
    "/Users/jp/.gemini/antigravity/brain/b31b1abd-a6d3-48ff-80cc-3f61a645b320/scratch/wt-exp17/results_exp17/_stream_cache"
)
EXP18_STREAM_CACHE = Path(
    "/Users/jp/.gemini/antigravity/brain/cf57fc05-fcc7-48a1-9cfa-694b8daaec4a/scratch/wt-exp18/results_exp18/_stream_cache"
)

GEO_RES_M = 2000.0
VIIRS_RES_M = 375.0
COPDEM_RES_M = 30.0

FIRE_SHORT = {
    "camp_fire_2018": "Camp (2018)",
    "palisades_2025": "Palisades (2025)",
    "eaton_2025": "Eaton (2025)",
    "lahaina_2023": "Lahaina (2023)",
    "uiseong_yeongdeok_2025": "Uiseong (2025)",
    "uljin_samcheok_2022": "Uljin (2022)",
    "gangneung_2023": "Gangneung (2023)",
}

SAT_ABLATION_MAP = {
    "camp_fire_2018": "camp_2018",
    "uiseong_yeongdeok_2025": "uiseong_2025",
    "lahaina_2023": "lahaina_2023",
    "eaton_2025": "eaton_2025",
}


def _hull_geometry(xy_m: np.ndarray) -> dict[str, float]:
    """Compute exact 2D convex-hull diameter, bbox diagonal, area, perimeter, Polsby-Popper."""
    if len(xy_m) < 2:
        return {
            "diameter_km": 0.0,
            "bbox_diag_km": 0.0,
            "bbox_dx_km": 0.0,
            "bbox_dy_km": 0.0,
            "hull_area_km2": 0.0,
            "hull_perimeter_km": 0.0,
            "polsby_popper": 0.0,
            "eq_circle_diam_km": 0.0,
        }
    dx_km = float(np.ptp(xy_m[:, 0])) / 1000.0
    dy_km = float(np.ptp(xy_m[:, 1])) / 1000.0
    bbox_diag_km = float(math.hypot(dx_km, dy_km))

    if len(xy_m) >= 3:
        hull = ConvexHull(xy_m)
        verts = xy_m[hull.vertices]
        diam_km = float(np.max(distance.pdist(verts))) / 1000.0
        area_km2 = float(hull.volume) / 1e6  # 2D ConvexHull: volume == area, area == perimeter
        perim_km = float(hull.area) / 1000.0
    else:
        diam_km = float(np.linalg.norm(xy_m[1] - xy_m[0])) / 1000.0
        area_km2 = 0.0
        perim_km = 2.0 * diam_km

    pp = (4.0 * math.pi * area_km2 / (perim_km ** 2)) if perim_km > 0 else 0.0
    eq_diam_km = 2.0 * math.sqrt(area_km2 / math.pi) if area_km2 > 0 else 0.0
    return {
        "diameter_km": round(diam_km, 4),
        "bbox_diag_km": round(bbox_diag_km, 4),
        "bbox_dx_km": round(dx_km, 4),
        "bbox_dy_km": round(dy_km, 4),
        "hull_area_km2": round(area_km2, 4),
        "hull_perimeter_km": round(perim_km, 4),
        "polsby_popper": round(pp, 4),
        "eq_circle_diam_km": round(eq_diam_km, 4),
    }


def _find_cached_stream(fire_id: str, adapter_key: str) -> Path | None:
    for d in (EXP17_STREAM_CACHE, EXP18_STREAM_CACHE):
        if d.exists():
            matches = sorted(d.glob(f"{fire_id}__{adapter_key}__*.pkl"))
            if matches:
                return matches[-1]
    return None


def _analyze_one_fire(fire_id: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    b = load_exp13_fire_bundle(fire_id)
    snap = b["snap"]
    g = snap.graph
    vpop = b["vpop"]
    shelters = sorted(int(s) for s in snap.task.shelters)
    sh_set = set(shelters)
    origins = sorted(int(v) for v in vpop if float(vpop[v]) > 0.0 and int(v) not in sh_set)

    # 1. Basin Geometry & Road-Network Compactness
    xy_all = np.asarray(g.node_xy, dtype=float)
    xy_ori = np.asarray([g.node_xy[v] for v in origins], dtype=float)

    burned_edges = [e for e in range(g.n_edges) if g.B[e]]
    burned_nodes = sorted(set([g.tail[e] for e in burned_edges] + [g.head[e] for e in burned_edges]))
    xy_burn = np.asarray([g.node_xy[v] for v in burned_nodes], dtype=float) if burned_nodes else np.zeros((0, 2))

    geom_ori = _hull_geometry(xy_ori)
    geom_burn = _hull_geometry(xy_burn)
    geom_net = _hull_geometry(xy_all)

    # Undirected road length & density (both full network and inside origin convex hull)
    ori_poly = MultiPoint([tuple(p) for p in xy_ori]).convex_hull
    seen_undir: set[tuple[int, int]] = set()
    total_road_m = 0.0
    ori_hull_road_m = 0.0
    edge_lens_m: list[float] = []
    for e in range(g.n_edges):
        u, v = int(g.tail[e]), int(g.head[e])
        key = (u, v) if u < v else (v, u)
        if key in seen_undir:
            continue
        seen_undir.add(key)
        x0, y0 = xy_all[u]
        x1, y1 = xy_all[v]
        L = float(math.hypot(x1 - x0, y1 - y0))
        edge_lens_m.append(L)
        total_road_m += L
        mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        if ori_poly.contains(Point(mx, my)) or ori_poly.touches(Point(mx, my)):
            ori_hull_road_m += L

    total_road_km = total_road_m / 1000.0
    ori_hull_road_km = ori_hull_road_m / 1000.0
    road_density_net = total_road_km / geom_net["hull_area_km2"] if geom_net["hull_area_km2"] > 0 else 0.0
    road_density_ori = ori_hull_road_km / geom_ori["hull_area_km2"] if geom_ori["hull_area_km2"] > 0 else 0.0
    origin_density = len(origins) / geom_ori["hull_area_km2"] if geom_ori["hull_area_km2"] > 0 else 0.0

    # Enumerated exit corridors & inter-corridor spacing
    cfg = RouterConfig(
        mobilization_horizon_s=int(b["t_mob_s"]),
        occupancy=float(b["occupancy"]),
        lag_safety_buffer_s=1800.0,
        gate_hold_horizon_s=300.0,
    )
    corridors = enumerate_exit_corridors(g, origins, shelters, max_corridors=cfg.max_corridors)
    corridor_edge_set: set[int] = set()
    corr_centroids = []
    for c in corridors:
        c_edges = list(c.edges) + list(c.reverse_edges)
        corridor_edge_set.update(int(e) for e in c_edges)
        if c.edges:
            pts = np.asarray(
                [[0.5 * (xy_all[g.tail[e]][0] + xy_all[g.head[e]][0]),
                  0.5 * (xy_all[g.tail[e]][1] + xy_all[g.head[e]][1])]
                 for e in c.edges],
                dtype=float,
            )
            corr_centroids.append(np.mean(pts, axis=0))
    if len(corr_centroids) >= 2:
        cc = np.asarray(corr_centroids, dtype=float)
        dmat = distance.squareform(distance.pdist(cc))
        np.fill_diagonal(dmat, np.inf)
        nn_corr_km = float(np.median(np.min(dmat, axis=1))) / 1000.0
        mean_corr_pair_km = float(np.mean(distance.pdist(cc))) / 1000.0
    else:
        nn_corr_km = None
        mean_corr_pair_km = None

    # Primary basin span = evacuation-origin convex-hull diameter (km)
    span_primary_km = geom_ori["diameter_km"]
    span_burn_km = geom_burn["diameter_km"]
    span_net_km = geom_net["diameter_km"]

    def _ratios(span_km: float) -> dict[str, float]:
        sm = span_km * 1000.0
        return {
            "geo_2000m_over_span": round(GEO_RES_M / sm, 6) if sm > 0 else float("nan"),
            "viirs_375m_over_span": round(VIIRS_RES_M / sm, 6) if sm > 0 else float("nan"),
            "copdem_30m_over_span": round(COPDEM_RES_M / sm, 6) if sm > 0 else float("nan"),
        }

    geo_pixel_area_share = (
        round((2.0 * 2.0) / geom_ori["hull_area_km2"], 6)
        if geom_ori["hull_area_km2"] > 0
        else float("nan")
    )

    # 2. Exact 7-Fire Hazard-Stream Audit (Oracle vs Polar VIIRS vs GEO M03)
    ora_pkl = _find_cached_stream(fire_id, "historical_oracle")
    m03_pkl = _find_cached_stream(fire_id, "pass4_geo_m03")
    if ora_pkl is None or m03_pkl is None:
        raise FileNotFoundError(f"Missing cached oracle/m03 stream for {fire_id}")

    with open(ora_pkl, "rb") as fh:
        st_ora = pickle.load(fh)
    with open(m03_pkl, "rb") as fh:
        st_m03 = pickle.load(fh)

    ticks = sorted(float(t) for t in st_ora.keys())
    eval_edges = sorted(int(e) for e in st_ora[ticks[0]].keys())

    # Evaluate untouched Exp 13 polar VIIRS adapter on EXACT same edges & ticks
    viirs_ad = b["adapters"]["pass4_viirs_polar"]
    t_v0 = time.perf_counter()
    st_viirs = viirs_ad.evaluate_stream(g, ticks, edge_ids=eval_edges)
    viirs_wall_s = time.perf_counter() - t_v0

    # Identify edges inside origin convex hull & corridor edges within eval_edges
    ori_basin_edges: set[int] = set()
    for e in eval_edges:
        u, v = int(g.tail[e]), int(g.head[e])
        mx = 0.5 * (xy_all[u][0] + xy_all[v][0])
        my = 0.5 * (xy_all[u][1] + xy_all[v][1])
        if ori_poly.contains(Point(mx, my)) or ori_poly.touches(Point(mx, my)):
            ori_basin_edges.add(e)

    # Aggregate exact per-(edge, tick) and per-edge confusion & first-block lead times
    n_ora_open_ticks = 0
    n_m03_fp_obs = 0
    n_m03_fp_all = 0
    n_viirs_fp_obs = 0
    n_viirs_fp_all = 0

    n_ori_ora_open_ticks = 0
    n_ori_m03_fp_obs = 0
    n_ori_viirs_fp_obs = 0

    n_corr_ora_open_ticks = 0
    n_corr_m03_fp_obs = 0
    n_corr_viirs_fp_obs = 0

    # Per-edge first confirmed-blocked times (p_civ < 0.5)
    t_first_ora: dict[int, float] = {}
    t_first_m03_obs: dict[int, float] = {}
    t_first_m03_all: dict[int, float] = {}
    t_first_viirs_obs: dict[int, float] = {}
    t_first_viirs_all: dict[int, float] = {}

    for t in ticks:
        d_o = st_ora[t]
        d_m = st_m03[t]
        d_v = st_viirs[t]
        for e in eval_edges:
            so = d_o[e]
            sm = d_m[e]
            sv = d_v[e]
            ora_blk = so.p_passable_civ < 0.5
            m03_blk_all = sm.p_passable_civ < 0.5
            m03_blk_obs = m03_blk_all and bool(sm.telemetry_observed)
            viirs_blk_all = sv.p_passable_civ < 0.5
            viirs_blk_obs = viirs_blk_all and bool(sv.telemetry_observed)

            if ora_blk and e not in t_first_ora:
                t_first_ora[e] = t
            if m03_blk_obs and e not in t_first_m03_obs:
                t_first_m03_obs[e] = t
            if m03_blk_all and e not in t_first_m03_all:
                t_first_m03_all[e] = t
            if viirs_blk_obs and e not in t_first_viirs_obs:
                t_first_viirs_obs[e] = t
            if viirs_blk_all and e not in t_first_viirs_all:
                t_first_viirs_all[e] = t

            if not ora_blk:
                n_ora_open_ticks += 1
                if m03_blk_obs:
                    n_m03_fp_obs += 1
                if m03_blk_all:
                    n_m03_fp_all += 1
                if viirs_blk_obs:
                    n_viirs_fp_obs += 1
                if viirs_blk_all:
                    n_viirs_fp_all += 1

                if e in ori_basin_edges:
                    n_ori_ora_open_ticks += 1
                    if m03_blk_obs:
                        n_ori_m03_fp_obs += 1
                    if viirs_blk_obs:
                        n_ori_viirs_fp_obs += 1

                if e in corridor_edge_set:
                    n_corr_ora_open_ticks += 1
                    if m03_blk_obs:
                        n_corr_m03_fp_obs += 1
                    if viirs_blk_obs:
                        n_corr_viirs_fp_obs += 1

    # Edge-level ever-blocked FPR (among oracle-never-blocked edges)
    ora_never_blocked = [e for e in eval_edges if e not in t_first_ora]
    ora_ever_blocked = [e for e in eval_edges if e in t_first_ora]
    n_ever_m03_fp_obs = sum(1 for e in ora_never_blocked if e in t_first_m03_obs)
    n_ever_viirs_fp_obs = sum(1 for e in ora_never_blocked if e in t_first_viirs_obs)

    ori_never_blocked = [e for e in ori_basin_edges if e not in t_first_ora]
    n_ori_ever_m03_fp_obs = sum(1 for e in ori_never_blocked if e in t_first_m03_obs)
    n_ori_ever_viirs_fp_obs = sum(1 for e in ori_never_blocked if e in t_first_viirs_obs)

    # M03 lead-time gain over polar VIIRS on oracle-blocked edges (t_viirs - t_m03, positive = M03 earlier)
    H_s = float(g.H)
    matched_gains_min: list[float] = []
    censored_gains_min: list[float] = []
    m03_lead_vs_ora_min: list[float] = []
    viirs_lead_vs_ora_min: list[float] = []
    n_ora_blk_m03_hit = 0
    n_ora_blk_viirs_hit = 0
    for e in ora_ever_blocked:
        tm = t_first_m03_obs.get(e)
        tv = t_first_viirs_obs.get(e)
        to = t_first_ora[e]
        if tm is not None:
            n_ora_blk_m03_hit += 1
            m03_lead_vs_ora_min.append((to - tm) / 60.0)
        if tv is not None:
            n_ora_blk_viirs_hit += 1
            viirs_lead_vs_ora_min.append((to - tv) / 60.0)
        if tm is not None and tv is not None:
            matched_gains_min.append((tv - tm) / 60.0)
        # Censor undetected at H + 300s (one tick past horizon)
        tm_c = tm if tm is not None else (H_s + 300.0)
        tv_c = tv if tv is not None else (H_s + 300.0)
        censored_gains_min.append((tv_c - tm_c) / 60.0)

    # Raw first-detection timing gain (first polar VIIRS det >= -3600s minus first GEO L1 det >= -3600s)
    m03_ad = b["adapters"]["pass4_geo_m03"]
    v_ts = np.asarray(viirs_ad.fire_t_s, dtype=float)
    m_ts = np.asarray(m03_ad.fire_t_s, dtype=float)
    # Use post-sim-start detections (t >= 0) if available, else >= -3600s
    v_post = v_ts[v_ts >= 0.0]
    m_post = m_ts[m_ts >= 0.0]
    raw_first_det_gain_min = (
        round((float(np.min(v_post)) - float(np.min(m_post))) / 60.0, 2)
        if (len(v_post) > 0 and len(m_post) > 0)
        else None
    )

    # 3. Exp 13 Committed Routing Metrics
    s13 = json.loads((ROOT / "results_exp13" / fire_id / "summary.json").read_text(encoding="utf-8"))
    t_ora13 = s13["sensor_tiers"]["historical_oracle"]["strategies_locked"]["S3"]
    t_vii13 = s13["sensor_tiers"]["pass4_viirs_polar"]["strategies_locked"]["S3"]
    t_m0313 = s13["sensor_tiers"]["pass4_geo_m03"]["strategies_locked"]["S3"]
    m_ora13_s4 = s13["sensor_tiers"]["historical_oracle"]["strategies_locked"]["S4"]["assisted_rescue_milp_F4_C8_tau600"]["residents_transported"]
    m_vii13_s4 = s13["sensor_tiers"]["pass4_viirs_polar"]["strategies_locked"]["S4"]["assisted_rescue_milp_F4_C8_tau600"]["residents_transported"]
    m_m0313_s4 = s13["sensor_tiers"]["pass4_geo_m03"]["strategies_locked"]["S4"]["assisted_rescue_milp_F4_C8_tau600"]["residents_transported"]

    n_ticks_13 = len(ticks)
    m03_lep = int(t_m0313["dispersion_and_hysteresis"]["last_exit_protection_activations"])
    viirs_lep = int(t_vii13["dispersion_and_hysteresis"]["last_exit_protection_activations"])

    exp13_ops = {
        "m03_lep_total": m03_lep,
        "viirs_lep_total": viirs_lep,
        "m03_lep_per_origin_tick": round(m03_lep / max(1, len(origins) * n_ticks_13), 5),
        "m03_vs_oracle_s3_arr_drop_pp": round(
            (t_ora13["civilian_ctm"]["arrival_rate"] - t_m0313["civilian_ctm"]["arrival_rate"]) * 100.0, 3
        ),
        "m03_vs_oracle_milp_s4_drop_pct": round(
            (m_ora13_s4 - m_m0313_s4) / max(1, m_ora13_s4) * 100.0, 2
        ),
        "m03_vs_viirs_milp_s4_gain_pct": round(
            (m_m0313_s4 - m_vii13_s4) / max(1, m_vii13_s4) * 100.0, 2
        ),
        "m03_vs_viirs_s3_peak_q_change_pct": round(
            (t_m0313["civilian_ctm"]["peak_network_queue_vehicles"] - t_vii13["civilian_ctm"]["peak_network_queue_vehicles"])
            / max(1.0, t_vii13["civilian_ctm"]["peak_network_queue_vehicles"]) * 100.0,
            2,
        ),
        "m03_vs_viirs_s3_entrap_diff_veh": round(
            t_m0313["civilian_ctm"]["total_simulated_entrapped_vehicles"]
            - t_vii13["civilian_ctm"]["total_simulated_entrapped_vehicles"],
            2,
        ),
    }

    # 4. Independent Historical Road-Report Metrics (results_sat_ablation, 4 fires)
    sat_ab_metrics = None
    if fire_id in SAT_ABLATION_MAP:
        sk = SAT_ABLATION_MAP[fire_id]
        w00 = json.loads((ROOT / f"results_sat_ablation/worker_runs/{sk}_M00_0000.json").read_text(encoding="utf-8"))
        w03 = json.loads((ROOT / f"results_sat_ablation/worker_runs/{sk}_M03_0011.json").read_text(encoding="utf-8"))
        fpr00 = float(w00["primary_civ"]["observed_detection"]["fpr"])
        fpr03 = float(w03["primary_civ"]["observed_detection"]["fpr"])
        lt00 = float(w00["lead_time"]["median_min"])
        lt03 = float(w03["lead_time"]["median_min"])
        sat_ab_metrics = {
            "m00_fpr": round(fpr00, 4),
            "m03_fpr": round(fpr03, 4),
            "m03_minus_m00_fpr": round(fpr03 - fpr00, 4),
            "m00_lead_median_min": round(lt00, 2),
            "m03_lead_median_min": round(lt03, 2),
            "m03_minus_m00_lead_median_min": round(lt03 - lt00, 2),
        }

    # 5. Exp 12 +/-1.5 km Geolocation Drift Sensitivity (committed JSON, 6 fires)
    p12 = json.loads((ROOT / "results_exp12/perturbation_poi_subpixel_sweep.json").read_text(encoding="utf-8"))
    exp12_drift = None
    if fire_id in p12["fires"]:
        fd12 = p12["fires"][fire_id]["adapters"]
        sat_ad_key = [k for k in fd12.keys() if k != "historical_oracle"][0]
        shifts4 = ["spatial_cross_+1.5km", "spatial_cross_-1.5km", "spatial_along_+1.5km", "spatial_along_-1.5km"]
        cross2 = ["spatial_cross_+1.5km", "spatial_cross_-1.5km"]

        def _extract_ad(ad_dict: dict[str, Any]) -> dict[str, Any]:
            base_s3 = ad_dict["cases"]["baseline"]["S3"]["total_simulated_entrapped_vehicles"]
            base_dem = max(1.0, ad_dict["cases"]["baseline"]["S3"]["total_demand_vehicles"])
            taus = [ad_dict["cases"][c]["corridor_blockage_ordering"]["kendall_tau"] for c in shifts4]
            taus_v = [float(x) for x in taus if x is not None]
            invs = [float(ad_dict["cases"][c]["corridor_blockage_ordering"]["pairwise_inversion_rate"]) for c in shifts4]
            fb = [bool(ad_dict["cases"][c]["corridor_blockage_ordering"]["first_blocked_preserved"]) for c in shifts4]
            s3_shifts_pct = [
                abs(float(ad_dict["cases"][c]["S3"]["total_simulated_entrapped_vehicles"]) - base_s3) / base_dem * 100.0
                for c in cross2
                if ad_dict["cases"][c].get("ctm_evaluated")
            ]
            s4_regs = [
                max(0.0, float(ad_dict["cases"][c]["invariants"]["s4_vs_s3_entrapment_delta"]))
                for c in cross2
                if ad_dict["cases"][c].get("ctm_evaluated")
            ]
            return {
                "mean_inv_rate": round(float(np.mean(invs)), 5),
                "max_inv_rate": round(float(np.max(invs)), 5),
                "mean_tau": round(float(np.mean(taus_v)), 4) if taus_v else None,
                "min_tau": round(float(np.min(taus_v)), 4) if taus_v else None,
                "mean_tau_loss": round(1.0 - float(np.mean(taus_v)), 4) if taus_v else None,
                "first_blocked_flip_rate": round(1.0 - float(np.mean(fb)), 4),
                "mean_abs_s3_entrap_shift_pct": round(float(np.mean(s3_shifts_pct)), 4) if s3_shifts_pct else None,
                "max_s4_reg_veh": round(float(np.max(s4_regs)), 3) if s4_regs else 0.0,
                "max_s4_reg_pct_demand": round(float(np.max(s4_regs)) / base_dem * 100.0, 4) if s4_regs else 0.0,
            }

        ora12 = _extract_ad(fd12["historical_oracle"])
        sat12 = _extract_ad(fd12[sat_ad_key])
        exp12_drift = {
            "sat_adapter_key": sat_ad_key,
            "oracle": ora12,
            "satellite": sat12,
            "pooled_mean_inv_rate": round(0.5 * (ora12["mean_inv_rate"] + sat12["mean_inv_rate"]), 5),
            "pooled_first_blocked_flip_rate": round(
                0.5 * (ora12["first_blocked_flip_rate"] + sat12["first_blocked_flip_rate"]), 4
            ),
            "pooled_max_s4_reg_veh": round(max(ora12["max_s4_reg_veh"], sat12["max_s4_reg_veh"]), 3),
            "pooled_max_s4_reg_pct_demand": round(
                max(ora12["max_s4_reg_pct_demand"], sat12["max_s4_reg_pct_demand"]), 4
            ),
            "pooled_mean_abs_s3_shift_pct": round(
                0.5 * ((ora12["mean_abs_s3_entrap_shift_pct"] or 0.0) + (sat12["mean_abs_s3_entrap_shift_pct"] or 0.0)),
                4,
            ),
        }

    m03_fpr_obs = n_m03_fp_obs / max(1, n_ora_open_ticks)
    m03_fpr_all = n_m03_fp_all / max(1, n_ora_open_ticks)
    viirs_fpr_obs = n_viirs_fp_obs / max(1, n_ora_open_ticks)
    viirs_fpr_all = n_viirs_fp_all / max(1, n_ora_open_ticks)

    ori_m03_fpr_obs = n_ori_m03_fp_obs / max(1, n_ori_ora_open_ticks)
    ori_viirs_fpr_obs = n_ori_viirs_fp_obs / max(1, n_ori_ora_open_ticks)

    corr_m03_fpr_obs = n_corr_m03_fp_obs / max(1, n_corr_ora_open_ticks)
    corr_viirs_fpr_obs = n_corr_viirs_fp_obs / max(1, n_corr_ora_open_ticks)

    ever_m03_fpr_obs = n_ever_m03_fp_obs / max(1, len(ora_never_blocked))
    ever_viirs_fpr_obs = n_ever_viirs_fp_obs / max(1, len(ora_never_blocked))
    ori_ever_m03_fpr_obs = n_ori_ever_m03_fp_obs / max(1, len(ori_never_blocked))
    ori_ever_viirs_fpr_obs = n_ori_ever_viirs_fp_obs / max(1, len(ori_never_blocked))

    # Sensor tier honesty flags
    sp = b["sensor_provenance"]
    has_geo_l1 = bool(
        sp.get("m03", {}).get("l1_loaded", False)
        or sp.get("geo_l1_detections", 0) > 0
        or sp.get("goes18_l1_detections", 0) > 0
        or sp.get("gk2a_l1_detections", 0) > 0
    )
    polar_is_viirs = fire_id != "lahaina_2023"  # Lahaina polar baseline used 24 FSRI ground anchors

    return {
        "fire_id": fire_id,
        "short_name": FIRE_SHORT[fire_id],
        "display_name": b["display_name"],
        "biome": b["biome"],
        "region": b["region"],
        "sensor_flags": {
            "has_geo_l1": has_geo_l1,
            "polar_baseline_is_viirs": polar_is_viirs,
            "note": (
                "Uljin March 2022 predates noaa-gk2a-pds 202302/ archive (0 GK-2A L1 scans; M03 adds L2*+CopDEM only)"
                if fire_id == "uljin_samcheok_2022"
                else (
                    "Lahaina afternoon fire had 0 polar VIIRS overpasses; Exp 13 non-GEO baseline used 24 FSRI ground anchors; not in Exp 12 (1 exit corridor)"
                    if fire_id == "lahaina_2023"
                    else "Full GEO L1*+L2* vs polar VIIRS comparison"
                )
            ),
        },
        "network_and_geometry": {
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "n_origins": int(len(origins)),
            "n_shelters": int(len(shelters)),
            "n_enumerated_corridors": int(len(corridors)),
            "total_undirected_road_km": round(total_road_km, 3),
            "origin_hull_road_km": round(ori_hull_road_km, 3),
            "mean_edge_len_m": round(float(np.mean(edge_lens_m)), 2),
            "median_edge_len_m": round(float(np.median(edge_lens_m)), 2),
            "origin_basin": geom_ori,
            "burned_footprint": geom_burn,
            "full_network": geom_net,
            "road_density_net_km_per_km2": round(road_density_net, 4),
            "road_density_origin_hull_km_per_km2": round(road_density_ori, 4),
            "origin_density_per_km2": round(origin_density, 4),
            "corridor_nn_spacing_km": round(nn_corr_km, 4) if nn_corr_km is not None else None,
            "corridor_mean_pair_spacing_km": round(mean_corr_pair_km, 4) if mean_corr_pair_km is not None else None,
        },
        "scale_ratios": {
            "primary_origin_span": _ratios(span_primary_km),
            "burned_span": _ratios(span_burn_km),
            "full_network_span": _ratios(span_net_km),
            "geo_pixel_area_share_origin_hull": geo_pixel_area_share,
            "geo_2000m_over_corridor_spacing": (
                round(2.0 / nn_corr_km, 4) if (nn_corr_km is not None and nn_corr_km > 0) else None
            ),
        },
        "stream_false_block_and_lead": {
            "n_eval_edges": int(len(eval_edges)),
            "n_eval_ticks": int(len(ticks)),
            "n_ora_open_edge_ticks": int(n_ora_open_ticks),
            "n_ora_ever_blocked_edges": int(len(ora_ever_blocked)),
            "n_ora_never_blocked_edges": int(len(ora_never_blocked)),
            "m03_edge_tick_fpr_obs": round(m03_fpr_obs, 5),
            "m03_edge_tick_fpr_all": round(m03_fpr_all, 5),
            "viirs_edge_tick_fpr_obs": round(viirs_fpr_obs, 5),
            "viirs_edge_tick_fpr_all": round(viirs_fpr_all, 5),
            "m03_minus_viirs_edge_tick_fpr_obs": round(m03_fpr_obs - viirs_fpr_obs, 5),
            "ori_basin_m03_edge_tick_fpr_obs": round(ori_m03_fpr_obs, 5),
            "ori_basin_viirs_edge_tick_fpr_obs": round(ori_viirs_fpr_obs, 5),
            "ori_basin_m03_minus_viirs_fpr_obs": round(ori_m03_fpr_obs - ori_viirs_fpr_obs, 5),
            "corridor_m03_edge_tick_fpr_obs": round(corr_m03_fpr_obs, 5),
            "corridor_viirs_edge_tick_fpr_obs": round(corr_viirs_fpr_obs, 5),
            "corridor_m03_minus_viirs_fpr_obs": round(corr_m03_fpr_obs - corr_viirs_fpr_obs, 5),
            "m03_ever_blocked_edge_fpr_obs": round(ever_m03_fpr_obs, 5),
            "viirs_ever_blocked_edge_fpr_obs": round(ever_viirs_fpr_obs, 5),
            "m03_minus_viirs_ever_edge_fpr_obs": round(ever_m03_fpr_obs - ever_viirs_fpr_obs, 5),
            "ori_basin_m03_ever_edge_fpr_obs": round(ori_ever_m03_fpr_obs, 5),
            "ori_basin_viirs_ever_edge_fpr_obs": round(ori_ever_viirs_fpr_obs, 5),
            "m03_burned_edge_recall": round(n_ora_blk_m03_hit / max(1, len(ora_ever_blocked)), 5),
            "viirs_burned_edge_recall": round(n_ora_blk_viirs_hit / max(1, len(ora_ever_blocked)), 5),
            "m03_minus_viirs_recall_pp": round(
                (n_ora_blk_m03_hit - n_ora_blk_viirs_hit) / max(1, len(ora_ever_blocked)) * 100.0, 2
            ),
            "n_matched_both_detected_edges": int(len(matched_gains_min)),
            "m03_vs_viirs_lead_gain_matched_median_min": (
                round(float(np.median(matched_gains_min)), 2) if matched_gains_min else None
            ),
            "m03_vs_viirs_lead_gain_matched_mean_min": (
                round(float(np.mean(matched_gains_min)), 2) if matched_gains_min else None
            ),
            "m03_vs_viirs_lead_gain_censored_median_min": (
                round(float(np.median(censored_gains_min)), 2) if censored_gains_min else None
            ),
            "m03_vs_viirs_lead_gain_censored_mean_min": (
                round(float(np.mean(censored_gains_min)), 2) if censored_gains_min else None
            ),
            "m03_median_lead_vs_oracle_min": (
                round(float(np.median(m03_lead_vs_ora_min)), 2) if m03_lead_vs_ora_min else None
            ),
            "viirs_median_lead_vs_oracle_min": (
                round(float(np.median(viirs_lead_vs_ora_min)), 2) if viirs_lead_vs_ora_min else None
            ),
            "raw_first_det_lead_gain_min": raw_first_det_gain_min,
            "viirs_stream_eval_wall_s": round(viirs_wall_s, 2),
        },
        "exp13_routing_ops": exp13_ops,
        "sat_ablation_road_reports": sat_ab_metrics,
        "exp12_geolocation_drift_1500m": exp12_drift,
        "wall_s": round(time.perf_counter() - t0, 2),
    }


def _corr_bundle(xs: list[float], ys: list[float], fire_ids: list[str]) -> dict[str, Any]:
    pairs = [(x, y, f) for x, y, f in zip(xs, ys, fire_ids) if x is not None and y is not None and math.isfinite(x) and math.isfinite(y)]
    n = len(pairs)
    if n < 3:
        return {"n": n, "status": "insufficient_n"}
    xa = np.asarray([p[0] for p in pairs], dtype=float)
    ya = np.asarray([p[1] for p in pairs], dtype=float)
    fids = [p[2] for p in pairs]

    if np.std(xa) == 0.0 or np.std(ya) == 0.0:
        return {"n": n, "fires": fids, "status": "constant_variable"}

    sp = stats.spearmanr(xa, ya)
    kt = stats.kendalltau(xa, ya)
    lr = stats.linregress(xa, ya)

    # Also test log10(x) for power-law / scale-ratio scaling
    if np.all(xa > 0):
        lr_log = stats.linregress(np.log10(xa), ya)
        log_res = {
            "pearson_r_log10x": round(float(lr_log.rvalue), 4),
            "r2_log10x": round(float(lr_log.rvalue ** 2), 4),
            "p_log10x": round(float(lr_log.pvalue), 6),
            "slope_log10x": round(float(lr_log.slope), 4),
            "intercept_log10x": round(float(lr_log.intercept), 4),
        }
    else:
        log_res = None

    return {
        "n": n,
        "fires": fids,
        "spearman_rho": round(float(sp.statistic), 4),
        "spearman_p": round(float(sp.pvalue), 6),
        "kendall_tau": round(float(kt.statistic), 4),
        "kendall_p": round(float(kt.pvalue), 6),
        "pearson_r": round(float(lr.rvalue), 4),
        "ols_r2": round(float(lr.rvalue ** 2), 4),
        "pearson_p": round(float(lr.pvalue), 6),
        "ols_slope": round(float(lr.slope), 4),
        "ols_intercept": round(float(lr.intercept), 4),
        "log10_x_ols": log_res,
        "significant_p05_spearman": bool(sp.pvalue < 0.05),
        "significant_p05_pearson": bool(lr.pvalue < 0.05),
        "significant_p05_log10x": bool(log_res is not None and log_res["p_log10x"] < 0.05),
    }


def main() -> None:
    t_start = time.perf_counter()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print("=== Test 1: Spatial-Scale & MAUP Footprint Sensitivity (7 Unified Fires) ===")

    results_by_fire: dict[str, dict[str, Any]] = {}
    with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 2)) as ex:
        futs = {ex.submit(_analyze_one_fire, fid): fid for fid in ALL_SEVEN_FIRES}
        for fut in as_completed(futs):
            fid = futs[fut]
            res = fut.result()
            results_by_fire[fid] = res
            print(
                f"  [done] {fid:24s} | ori_span={res['network_and_geometry']['origin_basin']['diameter_km']:5.2f} km "
                f"| geo_ratio={res['scale_ratios']['primary_origin_span']['geo_2000m_over_span']:.4f} "
                f"| m03_fpr_obs={res['stream_false_block_and_lead']['m03_edge_tick_fpr_obs']:.4f} "
                f"(d_vs_viirs={res['stream_false_block_and_lead']['m03_minus_viirs_edge_tick_fpr_obs']:+.4f}) "
                f"| lead_gain_cens_med={res['stream_false_block_and_lead']['m03_vs_viirs_lead_gain_censored_median_min']} min "
                f"| wall={res['wall_s']:.1f}s",
                flush=True,
            )

    ordered = [results_by_fire[fid] for fid in ALL_SEVEN_FIRES]
    fids = [r["fire_id"] for r in ordered]

    # Predictor vectors
    x_map = {
        "geo_ratio_origin_span": [r["scale_ratios"]["primary_origin_span"]["geo_2000m_over_span"] for r in ordered],
        "geo_ratio_burned_span": [r["scale_ratios"]["burned_span"]["geo_2000m_over_span"] for r in ordered],
        "geo_ratio_full_net_span": [r["scale_ratios"]["full_network_span"]["geo_2000m_over_span"] for r in ordered],
        "geo_pixel_area_share": [r["scale_ratios"]["geo_pixel_area_share_origin_hull"] for r in ordered],
        "geo_over_corridor_spacing": [r["scale_ratios"]["geo_2000m_over_corridor_spacing"] for r in ordered],
        "polsby_popper_origin": [r["network_and_geometry"]["origin_basin"]["polsby_popper"] for r in ordered],
        "road_density_origin_hull": [r["network_and_geometry"]["road_density_origin_hull_km_per_km2"] for r in ordered],
    }

    # Response vectors
    y_map = {
        # Family A: M03 False-Block Rate
        "m03_edge_tick_fpr_obs": [r["stream_false_block_and_lead"]["m03_edge_tick_fpr_obs"] for r in ordered],
        "ori_basin_m03_edge_tick_fpr_obs": [r["stream_false_block_and_lead"]["ori_basin_m03_edge_tick_fpr_obs"] for r in ordered],
        "corridor_m03_edge_tick_fpr_obs": [r["stream_false_block_and_lead"]["corridor_m03_edge_tick_fpr_obs"] for r in ordered],
        "m03_ever_blocked_edge_fpr_obs": [r["stream_false_block_and_lead"]["m03_ever_blocked_edge_fpr_obs"] for r in ordered],
        "ori_basin_m03_ever_edge_fpr_obs": [r["stream_false_block_and_lead"]["ori_basin_m03_ever_edge_fpr_obs"] for r in ordered],
        "m03_minus_viirs_edge_tick_fpr_obs": [r["stream_false_block_and_lead"]["m03_minus_viirs_edge_tick_fpr_obs"] for r in ordered],
        "ori_basin_m03_minus_viirs_fpr_obs": [r["stream_false_block_and_lead"]["ori_basin_m03_minus_viirs_fpr_obs"] for r in ordered],
        "exp13_m03_lep_per_origin_tick": [r["exp13_routing_ops"]["m03_lep_per_origin_tick"] for r in ordered],
        "exp13_m03_vs_oracle_milp_drop_pct": [r["exp13_routing_ops"]["m03_vs_oracle_milp_s4_drop_pct"] for r in ordered],
        "sat_ablation_m03_fpr_4fire": [
            r["sat_ablation_road_reports"]["m03_fpr"] if r["sat_ablation_road_reports"] else None for r in ordered
        ],
        # Family B: Exp 12 +/-1.5 km Geolocation Drift Sensitivity (n = 6 fires)
        "exp12_sat_mean_inv_rate": [
            r["exp12_geolocation_drift_1500m"]["satellite"]["mean_inv_rate"] if r["exp12_geolocation_drift_1500m"] else None
            for r in ordered
        ],
        "exp12_sat_max_inv_rate": [
            r["exp12_geolocation_drift_1500m"]["satellite"]["max_inv_rate"] if r["exp12_geolocation_drift_1500m"] else None
            for r in ordered
        ],
        "exp12_sat_mean_tau_loss": [
            r["exp12_geolocation_drift_1500m"]["satellite"]["mean_tau_loss"] if r["exp12_geolocation_drift_1500m"] else None
            for r in ordered
        ],
        "exp12_sat_first_blocked_flip_rate": [
            r["exp12_geolocation_drift_1500m"]["satellite"]["first_blocked_flip_rate"] if r["exp12_geolocation_drift_1500m"] else None
            for r in ordered
        ],
        "exp12_pooled_mean_inv_rate": [
            r["exp12_geolocation_drift_1500m"]["pooled_mean_inv_rate"] if r["exp12_geolocation_drift_1500m"] else None
            for r in ordered
        ],
        "exp12_pooled_first_blocked_flip_rate": [
            r["exp12_geolocation_drift_1500m"]["pooled_first_blocked_flip_rate"] if r["exp12_geolocation_drift_1500m"] else None
            for r in ordered
        ],
        "exp12_pooled_max_s4_reg_pct_demand": [
            r["exp12_geolocation_drift_1500m"]["pooled_max_s4_reg_pct_demand"] if r["exp12_geolocation_drift_1500m"] else None
            for r in ordered
        ],
        "exp12_pooled_mean_abs_s3_shift_pct": [
            r["exp12_geolocation_drift_1500m"]["pooled_mean_abs_s3_shift_pct"] if r["exp12_geolocation_drift_1500m"] else None
            for r in ordered
        ],
        # Family C: M03 Lead-Time Gain over Polar VIIRS
        "m03_vs_viirs_lead_gain_matched_median_min": [
            r["stream_false_block_and_lead"]["m03_vs_viirs_lead_gain_matched_median_min"] for r in ordered
        ],
        "m03_vs_viirs_lead_gain_matched_mean_min": [
            r["stream_false_block_and_lead"]["m03_vs_viirs_lead_gain_matched_mean_min"] for r in ordered
        ],
        "m03_vs_viirs_lead_gain_censored_median_min": [
            r["stream_false_block_and_lead"]["m03_vs_viirs_lead_gain_censored_median_min"] for r in ordered
        ],
        "m03_vs_viirs_lead_gain_censored_mean_min": [
            r["stream_false_block_and_lead"]["m03_vs_viirs_lead_gain_censored_mean_min"] for r in ordered
        ],
        "m03_minus_viirs_recall_pp": [
            r["stream_false_block_and_lead"]["m03_minus_viirs_recall_pp"] for r in ordered
        ],
        "exp13_m03_vs_viirs_milp_s4_gain_pct": [
            r["exp13_routing_ops"]["m03_vs_viirs_milp_s4_gain_pct"] for r in ordered
        ],
        "sat_ablation_m03_lead_gain_4fire_min": [
            r["sat_ablation_road_reports"]["m03_minus_m00_lead_median_min"] if r["sat_ablation_road_reports"] else None
            for r in ordered
        ],
    }

    # Compute full correlation matrix for primary predictor + sensitivity predictors
    correlations: dict[str, dict[str, Any]] = {}
    for xk, xv in x_map.items():
        correlations[xk] = {}
        for yk, yv in y_map.items():
            correlations[xk][yk] = _corr_bundle(xv, yv, fids)

    # Subset sensitivity for GEO-vs-VIIRS strict 5-fire subset (excluding Uljin 0-GK2A and Lahaina FSRI-anchor)
    strict_5_idx = [i for i, r in enumerate(ordered) if r["sensor_flags"]["has_geo_l1"] and r["sensor_flags"]["polar_baseline_is_viirs"]]
    geo_6_idx = [i for i, r in enumerate(ordered) if r["sensor_flags"]["has_geo_l1"]]

    subset_correlations = {
        "geo_active_6fires_excl_uljin": {},
        "strict_geo_vs_viirs_5fires_excl_uljin_lahaina": {},
    }
    for yk in (
        "m03_edge_tick_fpr_obs",
        "ori_basin_m03_edge_tick_fpr_obs",
        "m03_ever_blocked_edge_fpr_obs",
        "m03_minus_viirs_edge_tick_fpr_obs",
        "ori_basin_m03_minus_viirs_fpr_obs",
        "m03_vs_viirs_lead_gain_matched_median_min",
        "m03_vs_viirs_lead_gain_matched_mean_min",
        "m03_vs_viirs_lead_gain_censored_median_min",
        "m03_vs_viirs_lead_gain_censored_mean_min",
        "exp13_m03_vs_viirs_milp_s4_gain_pct",
    ):
        for sname, idxs in [
            ("geo_active_6fires_excl_uljin", geo_6_idx),
            ("strict_geo_vs_viirs_5fires_excl_uljin_lahaina", strict_5_idx),
        ]:
            xs_sub = [x_map["geo_ratio_origin_span"][i] for i in idxs]
            ys_sub = [y_map[yk][i] for i in idxs]
            fs_sub = [fids[i] for i in idxs]
            subset_correlations[sname][yk] = _corr_bundle(xs_sub, ys_sub, fs_sub)

    # Evaluate primary 3 headline correlations against strict p < 0.05 threshold
    prim_x = "geo_ratio_origin_span"
    headline_checks = {
        "A_m03_false_block_rate_primary": correlations[prim_x]["ori_basin_m03_edge_tick_fpr_obs"],
        "A_m03_false_block_rate_full_eval": correlations[prim_x]["m03_edge_tick_fpr_obs"],
        "A_m03_minus_viirs_fpr_delta": correlations[prim_x]["ori_basin_m03_minus_viirs_fpr_obs"],
        "B_exp12_drift_sat_inv_rate": correlations[prim_x]["exp12_sat_mean_inv_rate"],
        "B_exp12_drift_sat_tau_loss": correlations[prim_x]["exp12_sat_mean_tau_loss"],
        "B_exp12_drift_pooled_s4_reg": correlations[prim_x]["exp12_pooled_max_s4_reg_pct_demand"],
        "C_m03_lead_gain_censored_median": correlations[prim_x]["m03_vs_viirs_lead_gain_censored_median_min"],
        "C_m03_lead_gain_censored_mean": correlations[prim_x]["m03_vs_viirs_lead_gain_censored_mean_min"],
        "C_m03_lead_gain_matched_median": correlations[prim_x]["m03_vs_viirs_lead_gain_matched_median_min"],
        "C_m03_lead_gain_strict5_censored_mean": subset_correlations["strict_geo_vs_viirs_5fires_excl_uljin_lahaina"][
            "m03_vs_viirs_lead_gain_censored_mean_min"
        ],
    }

    # Strict verdict logic:
    # KEEP requires clean monotonic threshold (Spearman p < 0.05) on scale ratio vs outcomes
    n_sig_families = 0
    family_pass = {
        "family_A_false_block_rate": bool(
            correlations[prim_x]["ori_basin_m03_edge_tick_fpr_obs"].get("significant_p05_spearman")
            or correlations[prim_x]["m03_edge_tick_fpr_obs"].get("significant_p05_spearman")
        ),
        "family_B_geolocation_drift_1500m": bool(
            correlations[prim_x]["exp12_sat_mean_inv_rate"].get("significant_p05_spearman")
            or correlations[prim_x]["exp12_sat_mean_tau_loss"].get("significant_p05_spearman")
        ),
        "family_C_lead_time_gain_vs_viirs": bool(
            correlations[prim_x]["m03_vs_viirs_lead_gain_censored_median_min"].get("significant_p05_spearman")
            or correlations[prim_x]["m03_vs_viirs_lead_gain_censored_mean_min"].get("significant_p05_spearman")
            or correlations[prim_x]["m03_vs_viirs_lead_gain_matched_median_min"].get("significant_p05_spearman")
        ),
    }
    n_sig_families = sum(1 for v in family_pass.values() if v)

    payload = {
        "schema_version": "giscience_diag.test1_spatial_scale_maup.v1",
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base_commit": "84a796e",
        "disclaimer": (
            "All routing, passability, false-block, geolocation-drift, and lead-time metrics are "
            "model outputs on reconstructed fire timing and archival telemetry in simulated scenarios."
        ),
        "sensor_resolutions_m": {
            "geo_l1": GEO_RES_M,
            "viirs_polar": VIIRS_RES_M,
            "copdem": COPDEM_RES_M,
        },
        "fires": {r["fire_id"]: r for r in ordered},
        "correlations": correlations,
        "subset_correlations": subset_correlations,
        "headline_checks": headline_checks,
        "family_p05_spearman_summary": family_pass,
        "n_significant_families_of_3": n_sig_families,
        "total_wall_s": round(time.perf_counter() - t_start, 2),
    }

    OUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nSaved {OUT_JSON} in {payload['total_wall_s']:.1f}s")
    print("\n=== HEADLINE CORRELATIONS vs geo_ratio_origin_span (2000 m / origin_basin_span) ===")
    for k, v in headline_checks.items():
        print(
            f"  {k:42s} | n={v.get('n')} | rho={v.get('spearman_rho')} (p={v.get('spearman_p')}) | "
            f"tau={v.get('kendall_tau')} (p={v.get('kendall_p')}) | "
            f"r={v.get('pearson_r')} R2={v.get('ols_r2')} (p={v.get('pearson_p')})"
        )

    print("\n=== SENSITIVITY: ALL SCALE PREDICTORS vs CORE OUTCOMES (Spearman rho / p) ===")
    core_ys = [
        "ori_basin_m03_edge_tick_fpr_obs",
        "m03_edge_tick_fpr_obs",
        "ori_basin_m03_minus_viirs_fpr_obs",
        "m03_ever_blocked_edge_fpr_obs",
        "exp13_m03_lep_per_origin_tick",
        "exp12_sat_mean_inv_rate",
        "exp12_sat_mean_tau_loss",
        "exp12_sat_first_blocked_flip_rate",
        "exp12_pooled_max_s4_reg_pct_demand",
        "m03_vs_viirs_lead_gain_censored_median_min",
        "m03_vs_viirs_lead_gain_censored_mean_min",
        "m03_vs_viirs_lead_gain_matched_median_min",
        "exp13_m03_vs_viirs_milp_s4_gain_pct",
    ]
    for xk in x_map:
        print(f"\n  Predictor: {xk}")
        for yk in core_ys:
            c = correlations[xk][yk]
            star = "*" if c.get("significant_p05_spearman") else " "
            print(
                f"   {star} {yk:42s} n={c.get('n')} rho={str(c.get('spearman_rho')):7s} p={str(c.get('spearman_p')):8s} "
                f"| r={str(c.get('pearson_r')):7s} p={str(c.get('pearson_p')):8s} | log_r={c.get('log10_x_ols',{}).get('pearson_r_log10x') if c.get('log10_x_ols') else None} "
                f"log_p={c.get('log10_x_ols',{}).get('p_log10x') if c.get('log10_x_ols') else None}"
            )


if __name__ == "__main__":
    main()
