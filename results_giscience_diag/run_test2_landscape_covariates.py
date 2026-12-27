#!/usr/bin/env python3
"""GIScience 2027 Diagnostic Test 2: Cross-Biome Landscape-Covariate Attribution.

Purely analytical, real-data-only, zero-retuning diagnostic on all 1,712 feasible
Pillar 3 origins from Experiment 18 (commit 84a796e,
`results_exp18/vulnerability_regimes_1712_origins.csv`).

For every feasible origin across all 7 unified fires (3 biomes), extracts real
geographic & static road-network covariates (strictly zero future fire-timing leakage):
  1. Local DEM topography (500 m radius, plus 1000 m and ~80 m resolution-harmonized
     sensitivity checks):
       - slope_gt20_pct (% of local DEM pixels > 20 deg, Butler 2014 threshold)
       - mean_slope_deg, p90_slope_deg
       - elev_m (local elevation), elev_relief_m (local max - min elevation)
  2. Fuel / vegetation / biome class:
       - biome (3-biome class), fuel_class, fuel_vh_m (Exp 13 canopy scale)
       - modis_ndii (pre-fire MODIS MOD09A1 500 m Normalized Difference Infrared Index)
       - era5_rh_min_pct, era5_soil_moisture (pre-fire/event ERA5 dryness)
  3. ERA5 peak wind:
       - era5_peak_wind_mps, era5_mean_wind_mps (bilinearly interpolated from
         l2_era5_hourly.npz over each fire's simulation window)
  4. Distance to ignition / initial fire front (strictly t = 0):
       - dist_to_ignition_km (distance to fire_head_xy ignition / initial head)
       - dist_to_front_t0_km (distance to nearest t <= 0 blocked road edge; or
         earliest blocked road edge on Uljin where min_t = 2916 s)
       - dist_to_nearest_shelter_km & shortest_exit_time_min (static road graph)
  5. Topological exit redundancy (exact static road-network graph invariants on
     lossless degree-2 contracted graph G_deg2_pruned):
       - exit_edge_connectivity (exact edge-disjoint exit count / road min-cut degree
         from origin to super-shelter via unit-capacity Dinic max-flow)
       - exit_min_cut_cap_vps (exact static road min-cut capacity in veh/s)
       - local_out_degree (distinct outgoing junction branches)
       - basin_n_corridors (enumerated exit corridors)
  6. Secondary sensitivity (kept strictly separate from pure landscape+topology):
       - origin_vehicles (local demographic evacuation load)

Evaluates:
  A. Strict Leave-One-Fire-Out (LOFO) classification predicting Regime I
     (Fire-Front / Standoff Limited, y = 1, n = 112) vs. Regime II
     (Corridor-Throat Capacity Limited, y = 0, n = 1,599) across n = 1,711 origins
     (plus sensitivity including the single Regime III origin as y = 0):
       - L2-regularized Logistic Regression (balanced & unweighted)
       - Regularized Decision Tree (depth 3), Random Forest (depth 4),
         and Gradient Boosted Trees (depth 2)
       - Pooled LOFO ROC AUC (with 1,000-bootstrap 95% CI), macro per-fire LOFO AUC
         across the 6 multi-class fires, PR-AUC, Brier, Balanced Accuracy, F1
  B. Escape-margin shrinkage (`delta_total_min`, n = 1,712 origins):
       - Exact partial Pearson r and partial Spearman rho (with two-sided p-values)
         both across the full pool AND with fire fixed effects (within-fire partial r)
       - Strict 7-fold LOFO regression R^2, RMSE, MAE, Spearman rho (Ridge, RF, GBDT)
         vs. 5-fold within-fire CV R^2.

All routing, regime, and escape-margin figures are model outputs on reconstructed
fire timing in simulated scenarios.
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

import heapq
import json
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import networkx as nx
from networkx.algorithms.flow import dinitz
import numpy as np
import pandas as pd
from scipy import stats
from scipy.interpolate import RegularGridInterpolator
from sklearn.ensemble import GradientBoostingClassifier, GradientBoostingRegressor, RandomForestClassifier, RandomForestRegressor
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (
    average_precision_score,
    balanced_accuracy_score,
    brier_score_loss,
    f1_score,
    mean_absolute_error,
    r2_score,
    roc_auc_score,
    root_mean_squared_error,
)
from sklearn.model_selection import KFold, StratifiedKFold
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp10_pilot_camp import TO_LL10
from scripts.run_exp13_unified_benchmark import ALL_SEVEN_FIRES, TO_LL04, _find_sat_dir_any, load_exp13_fire_bundle
from scripts.run_exp9_stage2_ca import TO_LL11
from scripts.run_exp9_stage3bc_korea import TO_LL5179
import scripts.run_exp6_pass4_v2 as p4v2_mod
from src.dynamic_router import RouterConfig, enumerate_exit_corridors
from src.exp16_reachability_and_traffic_shift import contract_degree2_lossless

OUT_DIR = ROOT / "results_giscience_diag"
OUT_JSON = OUT_DIR / "test2_landscape_covariates.json"
OUT_CSV = OUT_DIR / "test2_origins_1712_covariates.csv"

TO_LL = {
    "camp_fire_2018": TO_LL10,
    "palisades_2025": TO_LL11,
    "eaton_2025": TO_LL11,
    "lahaina_2023": TO_LL04,
    "uiseong_yeongdeok_2025": TO_LL5179,
    "uljin_samcheok_2022": TO_LL5179,
    "gangneung_2023": TO_LL5179,
}

FIRE_FUEL_CLASS = {
    "camp_fire_2018": "chaparral_conifer",
    "palisades_2025": "coastal_chaparral",
    "eaton_2025": "foothill_chaparral",
    "lahaina_2023": "tropical_c4_grass",
    "uiseong_yeongdeok_2025": "korean_pinus_densiflora",
    "uljin_samcheok_2022": "korean_pinus_densiflora",
    "gangneung_2023": "korean_pinus_densiflora",
}


def _load_fire_dem_grid(fire_id: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]:
    """Load regular 2D elevation grid `z[ny, nx]` with ascending `lats[ny]`, `lons[nx]`."""
    if fire_id in ("camp_fire_2018", "palisades_2025", "eaton_2025"):
        fname = "camp_2018_dem.npz" if fire_id == "camp_fire_2018" else f"{fire_id}_dem.npz"
        p = ROOT / "data_exp13/cloud_stage/wfg-software-max/cache/F1-Da/dem" / fname
        with np.load(p) as d:
            z_raw = np.asarray(d["z"], dtype=np.float64)
            lon0 = float(d["lon0"])
            lat1 = float(d["lat1"])
            step = float(d["step"])
        ny, nx = z_raw.shape
        # Row 0 is lat1 (north), row ny-1 is lat1 - (ny-1)*step (south) -> flip to ascending lat
        z = np.flipud(z_raw)
        lats = lat1 - step * np.arange(ny - 1, -1, -1, dtype=np.float64)
        lons = lon0 + step * np.arange(nx, dtype=np.float64)
        mean_lat = float(np.mean(lats))
        dx_m = step * 111320.0 * math.cos(math.radians(mean_lat))
        dy_m = step * 111132.0
        meta = {
            "source_file": str(p.relative_to(ROOT)),
            "dem_product": "CopDEM / SRTM 3-arcsec cached grid (Exp 13)",
            "shape": [int(ny), int(nx)],
            "pixel_spacing_m": [round(dx_m, 2), round(dy_m, 2)],
        }
        return z, lats, lons, meta

    if fire_id in ("lahaina_2023", "uljin_samcheok_2022", "gangneung_2023"):
        sat_dir = _find_sat_dir_any([fire_id])
        assert sat_dir is not None
        p = sat_dir / "base_copdem30.npz"
        with np.load(p) as d:
            z_raw = np.asarray(d["z"], dtype=np.float64)
            w, s_b, e_b, n_b = [float(x) for x in d["bounds"]]
        ny, nx = z_raw.shape
        # Row 0 is north (n_b), flip to ascending lat
        z = np.flipud(z_raw)
        lats = np.linspace(s_b, n_b, ny)
        lons = np.linspace(w, e_b, nx)
        mean_lat = 0.5 * (s_b + n_b)
        dx_m = (e_b - w) / max(1, nx - 1) * 111320.0 * math.cos(math.radians(mean_lat))
        dy_m = (n_b - s_b) / max(1, ny - 1) * 111132.0
        meta = {
            "source_file": f"sat_cache/{fire_id}/base_copdem30.npz",
            "dem_product": "Copernicus DEM GLO-30 (Exp 13)",
            "shape": [int(ny), int(nx)],
            "pixel_spacing_m": [round(dx_m, 2), round(dy_m, 2)],
        }
        return z, lats, lons, meta

    if fire_id == "uiseong_yeongdeok_2025":
        kt = p4v2_mod.KoreaTerrainDEM()
        # Stitch all z=12 Mercator tiles into a single contiguous grid, then sample on matching lat/lon grid
        txs = sorted(set(k[0] for k in kt.tiles.keys()))
        tys = sorted(set(k[1] for k in kt.tiles.keys()))
        tx0, ty0 = txs[0], tys[0]
        ntx, nty = txs[-1] - tx0 + 1, tys[-1] - ty0 + 1
        mosaic = np.full((nty * 256, ntx * 256), np.nan, dtype=np.float64)
        for (tx, ty), arr in kt.tiles.items():
            ix = (tx - tx0) * 256
            iy = (ty - ty0) * 256
            mosaic[iy : iy + 256, ix : ix + 256] = arr
        n_tiles = 2 ** kt.z
        # Exact pixel center lon/lat along x and y of Web Mercator mosaic
        px_x = tx0 * 256.0 + np.arange(ntx * 256, dtype=np.float64) + 0.5
        px_y = ty0 * 256.0 + np.arange(nty * 256, dtype=np.float64) + 0.5
        lons = (px_x / (n_tiles * 256.0)) * 360.0 - 180.0
        lat_rad = np.arctan(np.sinh(np.pi * (1.0 - 2.0 * px_y / (n_tiles * 256.0))))
        lats_desc = np.degrees(lat_rad)
        # Flip vertically so lats are strictly ascending
        z = np.flipud(mosaic)
        lats = lats_desc[::-1]
        mean_lat = float(np.mean(lats))
        dx_m = float(np.median(np.diff(lons))) * 111320.0 * math.cos(math.radians(mean_lat))
        dy_m = float(np.median(np.diff(lats))) * 111132.0
        meta = {
            "source_file": "wildfireguardian-forecast/planner/public/kcf-scene/data/terrain.js",
            "dem_product": "KoreaTerrainDEM Web-Mercator z=12 (~30.7 m, Exp 13)",
            "shape": [int(z.shape[0]), int(z.shape[1])],
            "pixel_spacing_m": [round(dx_m, 2), round(dy_m, 2)],
        }
        return z, lats, lons, meta

    raise ValueError(f"Unsupported fire_id={fire_id}")


def _compute_slope_deg_grid(z: np.ndarray, lats: np.ndarray, lons: np.ndarray) -> tuple[np.ndarray, float, float]:
    mean_lat = float(np.mean(lats))
    dx_m = float(np.median(np.diff(lons))) * 111320.0 * math.cos(math.radians(mean_lat))
    dy_m = float(np.median(np.diff(lats))) * 111132.0
    dz_dy, dz_dx = np.gradient(z, dy_m, dx_m)
    slope_deg = np.degrees(np.arctan(np.hypot(dz_dx, dz_dy)))
    return slope_deg, dx_m, dy_m


def _downsample_grid_to_target(z: np.ndarray, lats: np.ndarray, lons: np.ndarray, target_m: float = 80.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Resolution-harmonized sensitivity grid (~80 m) to rule out 30 m vs 80 m DEM slope bias."""
    mean_lat = float(np.mean(lats))
    dx_m = float(np.median(np.diff(lons))) * 111320.0 * math.cos(math.radians(mean_lat))
    dy_m = float(np.median(np.diff(lats))) * 111132.0
    fx = max(1, int(round(target_m / dx_m)))
    fy = max(1, int(round(target_m / dy_m)))
    if fx == 1 and fy == 1:
        return z, lats, lons
    ny_c = (z.shape[0] // fy) * fy
    nx_c = (z.shape[1] // fx) * fx
    z_sub = z[:ny_c, :nx_c].reshape(ny_c // fy, fy, nx_c // fx, fx)
    z_ds = np.nanmean(z_sub, axis=(1, 3))
    lats_ds = lats[:ny_c].reshape(ny_c // fy, fy).mean(axis=1)
    lons_ds = lons[:nx_c].reshape(nx_c // fx, fx).mean(axis=1)
    return z_ds, lats_ds, lons_ds


def _sample_local_dem_stats(
    z: np.ndarray,
    slope_deg: np.ndarray,
    lats: np.ndarray,
    lons: np.ndarray,
    dx_m: float,
    dy_m: float,
    q_lon: float,
    q_lat: float,
    radius_m: float,
) -> dict[str, float]:
    iy = int(np.argmin(np.abs(lats - q_lat)))
    ix = int(np.argmin(np.abs(lons - q_lon)))
    ry = max(1, int(math.ceil(radius_m / dy_m)))
    rx = max(1, int(math.ceil(radius_m / dx_m)))
    y0, y1 = max(0, iy - ry), min(z.shape[0], iy + ry + 1)
    x0, x1 = max(0, ix - rx), min(z.shape[1], ix + rx + 1)
    lat_sub = (lats[y0:y1, None] - q_lat) * 111132.0
    lon_sub = (lons[None, x0:x1] - q_lon) * 111320.0 * math.cos(math.radians(q_lat))
    dist_m = np.hypot(lon_sub, lat_sub)
    mask = dist_m <= radius_m
    if not np.any(mask):
        mask[iy - y0, ix - x0] = True
    z_win = z[y0:y1, x0:x1][mask]
    s_win = slope_deg[y0:y1, x0:x1][mask]
    z_win = z_win[np.isfinite(z_win)]
    s_win = s_win[np.isfinite(s_win)]
    elev_pt = float(z[iy, ix]) if np.isfinite(z[iy, ix]) else (float(np.median(z_win)) if len(z_win) else float("nan"))
    return {
        "elev_m": elev_pt,
        "elev_relief_m": float(np.max(z_win) - np.min(z_win)) if len(z_win) else float("nan"),
        "elev_relief_p95_p05_m": float(np.percentile(z_win, 95) - np.percentile(z_win, 5)) if len(z_win) else float("nan"),
        "slope_gt20_pct": float(np.mean(s_win > 20.0) * 100.0) if len(s_win) else float("nan"),
        "mean_slope_deg": float(np.mean(s_win)) if len(s_win) else float("nan"),
        "p90_slope_deg": float(np.percentile(s_win, 90)) if len(s_win) else float("nan"),
        "n_dem_px": int(len(s_win)),
    }


def _reverse_shortest_exit_to_shelters(g: Any, shelters: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """Single-pass multi-source reverse Dijkstra from all shelters for static distance (km) & time (min)."""
    n = g.n_nodes
    xy = g.node_xy
    # Build reverse adjacency list
    radj: list[list[tuple[int, float, float]]] = [[] for _ in range(n)]
    for e in range(g.n_edges):
        u, v = int(g.tail[e]), int(g.head[e])
        x0, y0 = xy[u]
        x1, y1 = xy[v]
        dist_m = float(math.hypot(x1 - x0, y1 - y0))
        tt_s = float(g.D[e])
        radj[v].append((u, tt_s, dist_m))

    best_t = np.full(n, np.inf, dtype=float)
    best_d = np.full(n, np.inf, dtype=float)
    pq: list[tuple[float, float, int]] = []
    for s in shelters:
        if 0 <= s < n:
            best_t[s] = 0.0
            best_d[s] = 0.0
            heapq.heappush(pq, (0.0, 0.0, s))
    while pq:
        ct, cd, u = heapq.heappop(pq)
        if ct > best_t[u]:
            continue
        for p, tt_s, dm in radj[u]:
            nt = ct + tt_s
            nd = cd + dm
            if nt < best_t[p]:
                best_t[p] = nt
                best_d[p] = nd
                heapq.heappush(pq, (nt, nd, p))
    return best_d / 1000.0, best_t / 60.0


def _extract_fire_covariates(fire_id: str, df_fire_records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    t0 = time.perf_counter()
    b = load_exp13_fire_bundle(fire_id)
    snap = b["snap"]
    g = snap.graph
    vpop = b["vpop"]
    shelters = sorted(int(s) for s in snap.task.shelters)
    sh_set = set(shelters)
    depots = sorted(int(d) for d in snap.staging_depots)
    all_origins = sorted(int(v) for v in vpop if float(vpop[v]) > 0.0 and int(v) not in sh_set)

    # 1. Load native DEM + compute slope grid & harmonized 80 m sensitivity grid
    z, lats, lons, dem_meta = _load_fire_dem_grid(fire_id)
    slope_deg, dx_m, dy_m = _compute_slope_deg_grid(z, lats, lons)
    z_80, lats_80, lons_80 = _downsample_grid_to_target(z, lats, lons, target_m=80.0)
    slope_80, dx_80, dy_80 = _compute_slope_deg_grid(z_80, lats_80, lons_80)

    # 2. Load ERA5 hourly grid over simulation window
    ad_m03 = b["adapters"]["pass4_geo_m03"]
    ep = float(ad_m03.epoch_utc_s)
    H = float(g.H)
    sat_key = {"camp_fire_2018": "camp_2018", "uiseong_yeongdeok_2025": "uiseong_2025"}.get(fire_id, fire_id)
    sat_dir = _find_sat_dir_any([sat_key, fire_id])
    assert sat_dir is not None

    with np.load(sat_dir / "l2_era5_hourly.npz") as e5:
        e5_t = np.asarray(e5["t_utc_s"], dtype=np.float64)
        e5_lons = np.asarray(e5["lons"], dtype=np.float64)
        e5_lats = np.asarray(e5["lats"], dtype=np.float64)
        in_win = (e5_t >= ep - 3600.0) & (e5_t <= ep + H + 3600.0)
        if not np.any(in_win):
            in_win = np.ones_like(e5_t, dtype=bool)
        ws_peak_grid = np.nanmax(e5["wind_speed_10m"][:, :, in_win], axis=2).astype(np.float64)
        ws_mean_grid = np.nanmean(e5["wind_speed_10m"][:, :, in_win], axis=2).astype(np.float64)
        rh_min_grid = np.nanmin(e5["relative_humidity_2m"][:, :, in_win], axis=2).astype(np.float64)
        sm_mean_grid = np.nanmean(e5["soil_moisture_0_to_7cm"][:, :, in_win], axis=2).astype(np.float64)

    # Ensure ascending axes for RegularGridInterpolator
    if e5_lats[0] > e5_lats[-1]:
        e5_lats = e5_lats[::-1]
        ws_peak_grid = ws_peak_grid[::-1, :]
        ws_mean_grid = ws_mean_grid[::-1, :]
        rh_min_grid = rh_min_grid[::-1, :]
        sm_mean_grid = sm_mean_grid[::-1, :]
    if e5_lons[0] > e5_lons[-1]:
        e5_lons = e5_lons[::-1]
        ws_peak_grid = ws_peak_grid[:, ::-1]
        ws_mean_grid = ws_mean_grid[:, ::-1]
        rh_min_grid = rh_min_grid[:, ::-1]
        sm_mean_grid = sm_mean_grid[:, ::-1]

    interp_ws_peak = RegularGridInterpolator((e5_lats, e5_lons), ws_peak_grid, bounds_error=False, fill_value=None)
    interp_ws_mean = RegularGridInterpolator((e5_lats, e5_lons), ws_mean_grid, bounds_error=False, fill_value=None)
    interp_rh_min = RegularGridInterpolator((e5_lats, e5_lons), rh_min_grid, bounds_error=False, fill_value=None)
    interp_sm_mean = RegularGridInterpolator((e5_lats, e5_lons), sm_mean_grid, bounds_error=False, fill_value=None)

    # 3. Load MODIS NDII (cached for all 7 fires)
    with np.load(sat_dir / "l2_modis_ndii.npz") as nd:
        ndii_raw = np.asarray(nd["ndii"], dtype=np.float64)
        nw, ns, ne, nn = [float(x) for x in nd["bounds"]]
    ndii_grid = np.flipud(ndii_raw)
    ndii_lats = np.linspace(ns, nn, ndii_grid.shape[0])
    ndii_lons = np.linspace(nw, ne, ndii_grid.shape[1])

    def _sample_ndii(qlon: float, qlat: float) -> float:
        iy = int(np.argmin(np.abs(ndii_lats - qlat)))
        ix = int(np.argmin(np.abs(ndii_lons - qlon)))
        y0, y1 = max(0, iy - 1), min(ndii_grid.shape[0], iy + 2)
        x0, x1 = max(0, ix - 1), min(ndii_grid.shape[1], ix + 2)
        patch = ndii_grid[y0:y1, x0:x1]
        finite = patch[np.isfinite(patch)]
        return float(np.median(finite)) if len(finite) else float(np.nanmedian(ndii_grid))

    # 4. Ignition & initial fire-front (strictly t = 0, or earliest blocked edges on Uljin)
    ign_x, ign_y = float(snap.fire_head_xy[0]), float(snap.fire_head_xy[1])
    xy_all = np.asarray(g.node_xy, dtype=float)

    t0_midpts: list[tuple[float, float]] = []
    earliest_t = math.inf
    earliest_edges: list[int] = []
    for e in range(g.n_edges):
        if g.B[e]:
            ts = float(g.B[e][0][0])
            if ts <= 0.0:
                u, v = int(g.tail[e]), int(g.head[e])
                t0_midpts.append((0.5 * (xy_all[u][0] + xy_all[v][0]), 0.5 * (xy_all[u][1] + xy_all[v][1])))
            if ts < earliest_t:
                earliest_t = ts
                earliest_edges = [e]
            elif ts == earliest_t:
                earliest_edges.append(e)
    if t0_midpts:
        front_xy = np.asarray(t0_midpts, dtype=float)
        front_mode = "t_le_0_blocked_edges"
    elif earliest_edges:
        front_xy = np.asarray(
            [[0.5 * (xy_all[g.tail[e]][0] + xy_all[g.head[e]][0]),
              0.5 * (xy_all[g.tail[e]][1] + xy_all[g.head[e]][1])]
             for e in earliest_edges],
            dtype=float,
        )
        front_mode = f"earliest_blocked_edges_t_{int(earliest_t)}s"
    else:
        front_xy = np.asarray([[ign_x, ign_y]], dtype=float)
        front_mode = "fire_head_fallback"

    # 5. Static Road-Network Topological Exit Redundancy (zero fire-timing leakage!)
    c2 = contract_degree2_lossless(g, all_origins, shelters, depots=depots, prune_dead_ends=True)
    cg = c2.graph
    super_sink = -1

    G_unit = nx.DiGraph()
    G_cap = nx.DiGraph()
    for e in range(cg.n_edges):
        u, v = int(cg.tail[e]), int(cg.head[e])
        if u == v:
            continue
        cap = float(c2.edge_cap_vps[e])
        if G_unit.has_edge(u, v):
            G_unit[u][v]["capacity"] += 1
            G_cap[u][v]["capacity"] += cap
        else:
            G_unit.add_edge(u, v, capacity=1)
            G_cap.add_edge(u, v, capacity=cap)

    mapped_shelters = sorted(set(int(s) for s in c2.shelters_mapped))
    for s in mapped_shelters:
        G_unit.add_edge(s, super_sink, capacity=10000)
        G_cap.add_edge(s, super_sink, capacity=1e9)

    # Reverse shortest road distance & free-flow travel time to nearest shelter
    sh_dist_km, sh_time_min = _reverse_shortest_exit_to_shelters(g, shelters)
    sh_xy = np.asarray([xy_all[s] for s in shelters], dtype=float)

    # Basin corridor count
    cfg = RouterConfig(
        mobilization_horizon_s=int(b["t_mob_s"]),
        occupancy=float(b["occupancy"]),
        lag_safety_buffer_s=1800.0,
        gate_hold_horizon_s=300.0,
    )
    corridors = enumerate_exit_corridors(g, all_origins, shelters, max_corridors=cfg.max_corridors)
    n_basin_corridors = len(corridors)

    # Static junction out-degree on contracted graph
    out_nbrs = [set() for _ in range(cg.n_nodes)]
    for e in range(cg.n_edges):
        out_nbrs[int(cg.tail[e])].add(int(cg.head[e]))

    # Extract covariates for every feasible origin in CSV
    to_ll = TO_LL[fire_id]
    vh_m = float(b["vh_default_m"])
    fuel_cls = FIRE_FUEL_CLASS[fire_id]
    enriched_rows: list[dict[str, Any]] = []

    for rec in df_fire_records:
        o = int(rec["origin_node"])
        ox, oy = float(rec["x_m"]), float(rec["y_m"])
        qlon, qlat = to_ll.transform(ox, oy)

        dem500 = _sample_local_dem_stats(z, slope_deg, lats, lons, dx_m, dy_m, qlon, qlat, radius_m=500.0)
        dem1000 = _sample_local_dem_stats(z, slope_deg, lats, lons, dx_m, dy_m, qlon, qlat, radius_m=1000.0)
        dem80_500 = _sample_local_dem_stats(z_80, slope_80, lats_80, lons_80, dx_80, dy_80, qlon, qlat, radius_m=500.0)

        # Clamp lat/lon to ERA5 grid bbox for clean bilinear interpolation
        clat = min(max(qlat, float(e5_lats[0])), float(e5_lats[-1]))
        clon = min(max(qlon, float(e5_lons[0])), float(e5_lons[-1]))
        era5_ws_peak = float(interp_ws_peak([[clat, clon]])[0])
        era5_ws_mean = float(interp_ws_mean([[clat, clon]])[0])
        era5_rh_min = float(interp_rh_min([[clat, clon]])[0])
        era5_sm = float(interp_sm_mean([[clat, clon]])[0])
        ndii_val = _sample_ndii(qlon, qlat)

        dist_ign_km = float(math.hypot(ox - ign_x, oy - ign_y)) / 1000.0
        dist_front_km = float(np.min(np.hypot(front_xy[:, 0] - ox, front_xy[:, 1] - oy))) / 1000.0
        euclid_sh_km = float(np.min(np.hypot(sh_xy[:, 0] - ox, sh_xy[:, 1] - oy))) / 1000.0

        # Exact topological exit redundancy on contracted graph
        o2 = c2.old_to_new_node.get(o)
        if o2 is not None and o2 in G_unit:
            edge_conn = int(nx.maximum_flow_value(G_unit, o2, super_sink, flow_func=dinitz))
            min_cut_cap = float(nx.maximum_flow_value(G_cap, o2, super_sink, flow_func=dinitz))
            loc_deg = int(len(out_nbrs[o2]))
        else:
            edge_conn = 0
            min_cut_cap = 0.0
            loc_deg = 0

        row = dict(rec)
        row.update({
            "lon": round(float(qlon), 6),
            "lat": round(float(qlat), 6),
            "fuel_class": fuel_cls,
            "fuel_vh_m": vh_m,
            "elev_m": round(dem500["elev_m"], 2),
            "elev_relief_500m": round(dem500["elev_relief_m"], 2),
            "elev_relief_1000m": round(dem1000["elev_relief_m"], 2),
            "slope_gt20_pct_500m": round(dem500["slope_gt20_pct"], 3),
            "slope_gt20_pct_1000m": round(dem1000["slope_gt20_pct"], 3),
            "slope_gt20_pct_80m_harm": round(dem80_500["slope_gt20_pct"], 3),
            "mean_slope_deg_500m": round(dem500["mean_slope_deg"], 3),
            "p90_slope_deg_500m": round(dem500["p90_slope_deg"], 3),
            "modis_ndii": round(ndii_val, 5),
            "era5_peak_wind_mps": round(era5_ws_peak, 3),
            "era5_mean_wind_mps": round(era5_ws_mean, 3),
            "era5_rh_min_pct": round(era5_rh_min, 2),
            "era5_soil_moisture": round(era5_sm, 4),
            "dist_to_ignition_km": round(dist_ign_km, 4),
            "dist_to_front_t0_km": round(dist_front_km, 4),
            "dist_to_nearest_shelter_euclid_km": round(euclid_sh_km, 4),
            "shortest_exit_dist_km": round(float(sh_dist_km[o]), 4) if np.isfinite(sh_dist_km[o]) else float("nan"),
            "shortest_exit_time_min": round(float(sh_time_min[o]), 3) if np.isfinite(sh_time_min[o]) else float("nan"),
            "exit_edge_connectivity": edge_conn,
            "exit_min_cut_cap_vps": round(min_cut_cap, 4),
            "local_out_degree": loc_deg,
            "basin_n_corridors": n_basin_corridors,
        })
        enriched_rows.append(row)

    meta_out = {
        "fire_id": fire_id,
        "n_origins": len(enriched_rows),
        "dem_meta": dem_meta,
        "front_t0_mode": front_mode,
        "n_front_t0_pts": int(len(front_xy)),
        "ignition_xy": [round(ign_x, 1), round(ign_y, 1)],
        "n_basin_corridors": n_basin_corridors,
        "wall_s": round(time.perf_counter() - t0, 2),
    }
    return enriched_rows, meta_out


def _partial_correlation(x: np.ndarray, y: np.ndarray, Z: np.ndarray) -> dict[str, Any]:
    """Exact OLS residualization partial Pearson r and partial Spearman rho with df-adjusted p-values."""
    n = len(x)
    k = Z.shape[1] if Z.ndim == 2 else 1
    Z_aug = np.column_stack([np.ones(n, dtype=float), Z]) if k > 0 else np.ones((n, 1), dtype=float)
    bx, _, _, _ = np.linalg.lstsq(Z_aug, x, rcond=None)
    by, _, _, _ = np.linalg.lstsq(Z_aug, y, rcond=None)
    rx = x - Z_aug @ bx
    ry = y - Z_aug @ by
    if np.std(rx) < 1e-12 or np.std(ry) < 1e-12:
        return {"partial_r": None, "p_pearson": None, "partial_spearman_rho": None, "p_spearman": None, "df": int(n - k - 2)}
    r = float(np.corrcoef(rx, ry)[0, 1])
    df = max(1, n - k - 2)
    t_stat = r * math.sqrt(df / max(1e-15, 1.0 - r * r))
    p_r = float(2.0 * stats.t.sf(abs(t_stat), df))

    # Spearman on residuals (exact rank partial correlation proxy)
    sp = stats.spearmanr(rx, ry)
    rho = float(sp.statistic)
    t_sp = rho * math.sqrt(df / max(1e-15, 1.0 - rho * rho))
    p_sp = float(2.0 * stats.t.sf(abs(t_sp), df))
    return {
        "partial_r": round(r, 4),
        "p_pearson": float(f"{p_r:.4e}"),
        "partial_spearman_rho": round(rho, 4),
        "p_spearman": float(f"{p_sp:.4e}"),
        "df": int(df),
    }


def _bootstrap_auc_ci(y_true: np.ndarray, y_prob: np.ndarray, n_boot: int = 1000, seed: int = 42) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    n = len(y_true)
    aucs = []
    for _ in range(n_boot):
        idx = rng.integers(0, n, size=n)
        yt = y_true[idx]
        if len(np.unique(yt)) < 2:
            continue
        aucs.append(float(roc_auc_score(yt, y_prob[idx])))
    return round(float(np.percentile(aucs, 2.5)), 4), round(float(np.percentile(aucs, 97.5)), 4)


def _run_lofo_classification(
    df_cls: pd.DataFrame,
    feature_cols: list[str],
    model_name: str,
    model_factory: Any,
) -> dict[str, Any]:
    """Strict 7-fold Leave-One-Fire-Out classification predicting Regime_I (1) vs Regime_II (0)."""
    y = (df_cls["regime_code"].values == "Regime_I").astype(int)
    fires = df_cls["fire_id"].values
    X_all = df_cls[feature_cols].astype(float).values

    oof_prob = np.zeros(len(df_cls), dtype=float)
    per_fire: dict[str, Any] = {}
    fold_coefs: list[np.ndarray] = []
    fold_imps: list[np.ndarray] = []

    for fid in ALL_SEVEN_FIRES:
        te_mask = fires == fid
        tr_mask = ~te_mask
        scaler = StandardScaler()
        X_tr = scaler.fit_transform(X_all[tr_mask])
        X_te = scaler.transform(X_all[te_mask])
        y_tr = y[tr_mask]
        y_te = y[te_mask]

        clf = model_factory()
        clf.fit(X_tr, y_tr)
        prob_te = clf.predict_proba(X_te)[:, 1]
        oof_prob[te_mask] = prob_te

        if hasattr(clf, "coef_"):
            fold_coefs.append(np.asarray(clf.coef_[0], dtype=float))
        if hasattr(clf, "feature_importances_"):
            fold_imps.append(np.asarray(clf.feature_importances_, dtype=float))

        n_pos = int(np.sum(y_te == 1))
        n_neg = int(np.sum(y_te == 0))
        auc_f = float(roc_auc_score(y_te, prob_te)) if (n_pos > 0 and n_neg > 0) else None
        ap_f = float(average_precision_score(y_te, prob_te)) if n_pos > 0 else None
        per_fire[fid] = {
            "n_total": int(len(y_te)),
            "n_regime_I": n_pos,
            "n_regime_II": n_neg,
            "roc_auc": round(auc_f, 4) if auc_f is not None else None,
            "pr_auc": round(ap_f, 4) if ap_f is not None else None,
            "mean_pred_prob_regime_I": round(float(np.mean(prob_te)), 4),
            "brier": round(float(brier_score_loss(y_te, prob_te)), 4),
            "pred_pos_at_05": int(np.sum(prob_te >= 0.5)),
        }

    pooled_auc = float(roc_auc_score(y, oof_prob))
    ci_lo, ci_hi = _bootstrap_auc_ci(y, oof_prob, n_boot=1000, seed=42)
    pooled_ap = float(average_precision_score(y, oof_prob))
    pooled_brier = float(brier_score_loss(y, oof_prob))
    y_hat = (oof_prob >= 0.5).astype(int)
    pooled_bal_acc = float(balanced_accuracy_score(y, y_hat))
    pooled_f1 = float(f1_score(y, y_hat, zero_division=0))

    valid_fire_aucs = [v["roc_auc"] for v in per_fire.values() if v["roc_auc"] is not None]
    macro_fire_auc = float(np.mean(valid_fire_aucs)) if valid_fire_aucs else None

    # Weighted fire AUC (exclude 1-positive Uljin sensitivity)
    valid_ge5_aucs = [v["roc_auc"] for v in per_fire.values() if v["roc_auc"] is not None and v["n_regime_I"] >= 5]
    macro_fire_auc_ge5 = float(np.mean(valid_ge5_aucs)) if valid_ge5_aucs else None

    attr: dict[str, Any] = {}
    if fold_coefs:
        arr_c = np.vstack(fold_coefs)
        attr["lofo_std_logistic_coef"] = {
            col: {
                "mean": round(float(np.mean(arr_c[:, i])), 4),
                "sd": round(float(np.std(arr_c[:, i])), 4),
                "sign_consistent_7of7": bool(np.all(arr_c[:, i] > 0) or np.all(arr_c[:, i] < 0)),
            }
            for i, col in enumerate(feature_cols)
        }
    if fold_imps:
        arr_i = np.vstack(fold_imps)
        attr["lofo_tree_importance"] = {
            col: {
                "mean": round(float(np.mean(arr_i[:, i])), 4),
                "sd": round(float(np.std(arr_i[:, i])), 4),
            }
            for i, col in enumerate(feature_cols)
        }

    return {
        "model": model_name,
        "features": feature_cols,
        "n_samples": int(len(df_cls)),
        "n_regime_I": int(np.sum(y == 1)),
        "n_regime_II": int(np.sum(y == 0)),
        "pooled_lofo_roc_auc": round(pooled_auc, 4),
        "pooled_lofo_roc_auc_95ci": [ci_lo, ci_hi],
        "macro_per_fire_lofo_auc_6fires": round(macro_fire_auc, 4) if macro_fire_auc is not None else None,
        "macro_per_fire_lofo_auc_5fires_ge5pos": round(macro_fire_auc_ge5, 4) if macro_fire_auc_ge5 is not None else None,
        "pooled_lofo_pr_auc": round(pooled_ap, 4),
        "pooled_lofo_brier": round(pooled_brier, 4),
        "pooled_lofo_balanced_acc": round(pooled_bal_acc, 4),
        "pooled_lofo_f1": round(pooled_f1, 4),
        "per_fire": per_fire,
        "attribution": attr,
        "oof_prob": [round(float(p), 5) for p in oof_prob],
    }


def _run_lofo_regression(
    df_reg: pd.DataFrame,
    feature_cols: list[str],
    target_col: str,
    model_name: str,
    model_factory: Any,
) -> dict[str, Any]:
    """Strict 7-fold LOFO regression predicting continuous escape-margin shrinkage (min)."""
    y = df_reg[target_col].astype(float).values
    fires = df_reg["fire_id"].values
    X_all = df_reg[feature_cols].astype(float).values

    oof_pred = np.zeros(len(df_reg), dtype=float)
    per_fire: dict[str, Any] = {}

    for fid in ALL_SEVEN_FIRES:
        te_mask = fires == fid
        tr_mask = ~te_mask
        scaler = StandardScaler()
        X_tr = scaler.fit_transform(X_all[tr_mask])
        X_te = scaler.transform(X_all[te_mask])
        reg = model_factory()
        reg.fit(X_tr, y[tr_mask])
        pred_te = reg.predict(X_te)
        oof_pred[te_mask] = pred_te

        sp_f = stats.spearmanr(y[te_mask], pred_te)
        per_fire[fid] = {
            "n": int(np.sum(te_mask)),
            "true_mean_min": round(float(np.mean(y[te_mask])), 2),
            "pred_mean_min": round(float(np.mean(pred_te)), 2),
            "r2": round(float(r2_score(y[te_mask], pred_te)), 4),
            "rmse_min": round(float(root_mean_squared_error(y[te_mask], pred_te)), 2),
            "mae_min": round(float(mean_absolute_error(y[te_mask], pred_te)), 2),
            "spearman_rho": round(float(sp_f.statistic), 4) if math.isfinite(sp_f.statistic) else None,
        }

    # Also compute 5-fold pooled (within-distribution) CV R^2 for honest comparison
    kf = KFold(n_splits=5, shuffle=True, random_state=42)
    cv5_pred = np.zeros(len(df_reg), dtype=float)
    for tr_idx, te_idx in kf.split(X_all):
        sc = StandardScaler()
        X_tr = sc.fit_transform(X_all[tr_idx])
        X_te = sc.transform(X_all[te_idx])
        reg = model_factory()
        reg.fit(X_tr, y[tr_idx])
        cv5_pred[te_idx] = reg.predict(X_te)

    sp_oof = stats.spearmanr(y, oof_pred)
    pr_oof = stats.pearsonr(y, oof_pred)

    return {
        "model": model_name,
        "target": target_col,
        "features": feature_cols,
        "n_samples": int(len(df_reg)),
        "pooled_lofo_r2": round(float(r2_score(y, oof_pred)), 4),
        "pooled_lofo_rmse_min": round(float(root_mean_squared_error(y, oof_pred)), 2),
        "pooled_lofo_mae_min": round(float(mean_absolute_error(y, oof_pred)), 2),
        "pooled_lofo_pearson_r": round(float(pr_oof.statistic), 4),
        "pooled_lofo_pearson_p": float(f"{pr_oof.pvalue:.4e}"),
        "pooled_lofo_spearman_rho": round(float(sp_oof.statistic), 4),
        "pooled_lofo_spearman_p": float(f"{sp_oof.pvalue:.4e}"),
        "within_dist_5fold_cv_r2": round(float(r2_score(y, cv5_pred)), 4),
        "within_dist_5fold_cv_rmse_min": round(float(root_mean_squared_error(y, cv5_pred)), 2),
        "per_fire": per_fire,
    }


def main() -> None:
    t_start = time.perf_counter()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print("=== Test 2: Cross-Biome Landscape-Covariate Attribution (1,712 Origins) ===")

    df_raw = pd.read_csv(ROOT / "results_exp18/vulnerability_regimes_1712_origins.csv")
    assert len(df_raw) == 1712, f"Expected 1,712 origins, got {len(df_raw)}"

    use_cached_csv = ("--from-csv" in sys.argv) and OUT_CSV.exists() and OUT_JSON.exists()
    if use_cached_csv:
        df = pd.read_csv(OUT_CSV)
        prev = json.loads(OUT_JSON.read_text(encoding="utf-8"))
        fire_meta = {fid: prev["per_fire_summary"][fid]["meta"] for fid in ALL_SEVEN_FIRES}
        print(f"Loaded cached covariate CSV: {OUT_CSV} ({df.shape})")
    else:
        # Extract covariates per fire in parallel
        all_rows: list[dict[str, Any]] = []
        fire_meta = {}
        with ProcessPoolExecutor(max_workers=2) as ex:
            futs = {}
            for fid in ALL_SEVEN_FIRES:
                sub_recs = df_raw[df_raw["fire_id"] == fid].to_dict(orient="records")
                futs[ex.submit(_extract_fire_covariates, fid, sub_recs)] = fid
            for fut in as_completed(futs):
                fid = futs[fut]
                rows_f, meta_f = fut.result()
                all_rows.extend(rows_f)
                fire_meta[fid] = meta_f
                print(
                    f"  [extracted] {fid:24s} | n={meta_f['n_origins']:4d} "
                    f"| dem_px={meta_f['dem_meta']['pixel_spacing_m']}m | wall={meta_f['wall_s']:.1f}s"
                )

        # Restore exact original row order
        df = pd.DataFrame(all_rows)
        df = df.set_index(["fire_id", "origin_node"]).loc[
            list(zip(df_raw["fire_id"], df_raw["origin_node"]))
        ].reset_index()
        assert len(df) == 1712

        # Derived biome one-hot & log transforms
        df["biome_ca_chaparral"] = (df["biome"] == "Chaparral/Timber Foothill Canyons (CA)").astype(float)
        df["biome_kr_pine"] = (df["biome"] == "Temperate Mountain Pine (KR)").astype(float)
        df["biome_maui_grass"] = (df["biome"] == "Tropical Coastal Dry Grassland (Maui)").astype(float)
        df["log1p_origin_vehicles"] = np.log1p(df["vehicles"].astype(float))
        df["log1p_dist_front_t0_km"] = np.log1p(df["dist_to_front_t0_km"].astype(float))

        # Save enriched CSV
        df.to_csv(OUT_CSV, index=False)
        print(f"Saved enriched covariate dataset: {OUT_CSV} ({df.shape})")

    # Per-fire & per-regime descriptive statistics
    cov_summary_cols = [
        "slope_gt20_pct_500m",
        "slope_gt20_pct_80m_harm",
        "mean_slope_deg_500m",
        "elev_m",
        "elev_relief_500m",
        "modis_ndii",
        "fuel_vh_m",
        "era5_peak_wind_mps",
        "era5_rh_min_pct",
        "dist_to_ignition_km",
        "dist_to_front_t0_km",
        "shortest_exit_dist_km",
        "exit_edge_connectivity",
        "exit_min_cut_cap_vps",
        "local_out_degree",
        "delta_total_min",
        "vehicles",
    ]

    per_fire_summary: dict[str, Any] = {}
    for fid in ALL_SEVEN_FIRES:
        sub = df[df["fire_id"] == fid]
        per_fire_summary[fid] = {
            "meta": fire_meta[fid],
            "n_feasible": int(len(sub)),
            "n_regime_I": int((sub["regime_code"] == "Regime_I").sum()),
            "n_regime_II": int((sub["regime_code"] == "Regime_II").sum()),
            "n_regime_III": int((sub["regime_code"] == "Regime_III").sum()),
            "covariate_medians": {c: round(float(np.nanmedian(sub[c])), 3) for c in cov_summary_cols},
            "covariate_means": {c: round(float(np.nanmean(sub[c])), 3) for c in cov_summary_cols},
        }

    # Regime I vs Regime II univariate Mann-Whitney U comparison (n = 1,711)
    df_cls = df[df["regime_code"].isin(["Regime_I", "Regime_II"])].copy().reset_index(drop=True)
    r1 = df_cls[df_cls["regime_code"] == "Regime_I"]
    r2 = df_cls[df_cls["regime_code"] == "Regime_II"]
    univariate_r1_vs_r2: dict[str, Any] = {}
    for c in cov_summary_cols:
        x1 = r1[c].dropna().values
        x2 = r2[c].dropna().values
        u_stat, p_val = stats.mannwhitneyu(x1, x2, alternative="two-sided")
        # Rank-biserial effect size (positive => Regime I > Regime II)
        rb = (2.0 * u_stat) / (len(x1) * len(x2)) - 1.0
        univariate_r1_vs_r2[c] = {
            "regime_I_median": round(float(np.median(x1)), 3),
            "regime_II_median": round(float(np.median(x2)), 3),
            "regime_I_mean": round(float(np.mean(x1)), 3),
            "regime_II_mean": round(float(np.mean(x2)), 3),
            "rank_biserial_r": round(float(rb), 4),
            "mannwhitney_p": float(f"{p_val:.4e}"),
        }

    # Feature sets (strictly transparent separation)
    F_PRIMARY = [
        "slope_gt20_pct_500m",
        "elev_relief_500m",
        "elev_m",
        "modis_ndii",
        "fuel_vh_m",
        "era5_peak_wind_mps",
        "era5_rh_min_pct",
        "dist_to_ignition_km",
        "dist_to_front_t0_km",
        "shortest_exit_dist_km",
        "exit_edge_connectivity",
        "exit_min_cut_cap_vps",
    ]
    F_HARMONIZED_DEM = [
        "slope_gt20_pct_80m_harm" if c == "slope_gt20_pct_500m" else c for c in F_PRIMARY
    ]
    F_PLUS_BIOME = F_PRIMARY + ["biome_ca_chaparral", "biome_kr_pine", "biome_maui_grass"]
    F_LANDSCAPE_ONLY = [
        "slope_gt20_pct_500m",
        "elev_relief_500m",
        "elev_m",
        "modis_ndii",
        "fuel_vh_m",
        "era5_peak_wind_mps",
        "era5_rh_min_pct",
    ]
    F_DIST_TOPOLOGY_ONLY = [
        "dist_to_ignition_km",
        "dist_to_front_t0_km",
        "shortest_exit_dist_km",
        "exit_edge_connectivity",
        "exit_min_cut_cap_vps",
    ]
    F_PLUS_DEMAND = F_PRIMARY + ["log1p_origin_vehicles"]

    # Part A: LOFO Classification (Regime I vs Regime II)
    cls_models = {
        "logistic_l2_balanced": lambda: LogisticRegression(C=1.0, class_weight="balanced", max_iter=1000, random_state=42),
        "logistic_l2_strong_reg_C01": lambda: LogisticRegression(C=0.1, class_weight="balanced", max_iter=1000, random_state=42),
        "logistic_l2_unweighted": lambda: LogisticRegression(C=1.0, max_iter=1000, random_state=42),
        "decision_tree_d3": lambda: DecisionTreeClassifier(max_depth=3, min_samples_leaf=20, class_weight="balanced", random_state=42),
        "random_forest_d4": lambda: RandomForestClassifier(
            n_estimators=300, max_depth=4, min_samples_leaf=15, class_weight="balanced", random_state=42, n_jobs=1
        ),
        "gbdt_d2": lambda: GradientBoostingClassifier(
            n_estimators=100, max_depth=2, learning_rate=0.05, min_samples_leaf=15, random_state=42
        ),
    }

    feature_sets = {
        "F1_primary_landscape_and_topology": F_PRIMARY,
        "F1b_harmonized_80m_dem": F_HARMONIZED_DEM,
        "F2_plus_biome_onehot": F_PLUS_BIOME,
        "F3_landscape_env_only": F_LANDSCAPE_ONLY,
        "F4_distance_and_topology_only": F_DIST_TOPOLOGY_ONLY,
        "F5_plus_demographic_vehicles": F_PLUS_DEMAND,
    }

    lofo_classification: dict[str, dict[str, Any]] = {}
    for fs_name, cols in feature_sets.items():
        lofo_classification[fs_name] = {}
        for m_name, m_fn in cls_models.items():
            # Keep full suite for primary; compact key models for ablations
            if fs_name != "F1_primary_landscape_and_topology" and m_name not in (
                "logistic_l2_balanced",
                "random_forest_d4",
                "gbdt_d2",
            ):
                continue
            res = _run_lofo_classification(df_cls, cols, m_name, m_fn)
            # Strip bulky oof_prob except for primary logistic & RF (used in Fig 2 ROC!)
            if not (fs_name == "F1_primary_landscape_and_topology" and m_name in ("logistic_l2_balanced", "random_forest_d4", "gbdt_d2")):
                res.pop("oof_prob", None)
            lofo_classification[fs_name][m_name] = res

    # Sensitivity: include single Regime_III origin as non-Regime-I (n = 1,712)
    df_cls_1712 = df.copy()
    lofo_incl_r3_logistic = _run_lofo_classification(
        df_cls_1712, F_PRIMARY, "logistic_l2_balanced_incl_R3", cls_models["logistic_l2_balanced"]
    )
    lofo_incl_r3_logistic.pop("oof_prob", None)

    # Parsimonious 4-feature & single-feature LOFO checks (rule out 12-feature overfitting)
    F_PARS_4 = ["slope_gt20_pct_500m", "era5_peak_wind_mps", "dist_to_ignition_km", "exit_edge_connectivity"]
    parsimonious_lofo: dict[str, Any] = {
        "4feat_core_logistic_C01": _run_lofo_classification(
            df_cls, F_PARS_4, "logistic_C01_4feat", cls_models["logistic_l2_strong_reg_C01"]
        ),
        "single_feature_lofo_logistic_C01": {},
    }
    parsimonious_lofo["4feat_core_logistic_C01"].pop("oof_prob", None)
    for col_s in F_PRIMARY + ["mean_slope_deg_500m", "log1p_origin_vehicles"]:
        r_s = _run_lofo_classification(df_cls, [col_s], f"single_{col_s}", cls_models["logistic_l2_strong_reg_C01"])
        parsimonious_lofo["single_feature_lofo_logistic_C01"][col_s] = {
            "pooled_lofo_roc_auc": r_s["pooled_lofo_roc_auc"],
            "macro_per_fire_lofo_auc_6fires": r_s["macro_per_fire_lofo_auc_6fires"],
        }

    # Spatial-CV trap check: leaky random 5-fold stratified CV on F1 classification
    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    y_cls_arr = (df_cls["regime_code"].values == "Regime_I").astype(int)
    X_cls_f1 = df_cls[F_PRIMARY].astype(float).values
    leaky_5fold_cls: dict[str, Any] = {}
    for m_k in ("logistic_l2_balanced", "random_forest_d4", "gbdt_d2"):
        oof5 = np.zeros(len(df_cls), dtype=float)
        for tr_i, te_i in skf.split(X_cls_f1, y_cls_arr):
            sc5 = StandardScaler()
            Xtr5 = sc5.fit_transform(X_cls_f1[tr_i])
            Xte5 = sc5.transform(X_cls_f1[te_i])
            oof5[te_i] = cls_models[m_k]().fit(Xtr5, y_cls_arr[tr_i]).predict_proba(Xte5)[:, 1]
        leaky_5fold_cls[m_k] = {
            "random_5fold_roc_auc": round(float(roc_auc_score(y_cls_arr, oof5)), 4),
            "random_5fold_pr_auc": round(float(average_precision_score(y_cls_arr, oof5)), 4),
        }

    # Part B: Partial Correlations with Escape-Margin Shrinkage (`delta_total_min`, n = 1,712)
    y_shrink = df["delta_total_min"].astype(float).values
    X_prim = df[F_PRIMARY].astype(float).values
    # Fire fixed effects dummy matrix (6 dummies for 7 fires)
    fire_dummies = pd.get_dummies(df["fire_id"], drop_first=True, dtype=float).values

    partial_corrs_pooled: dict[str, Any] = {}
    partial_corrs_within_fire: dict[str, Any] = {}
    bivariate_shrink: dict[str, Any] = {}

    for i, col in enumerate(F_PRIMARY + ["log1p_origin_vehicles"]):
        xi = df[col].astype(float).values
        sp_biv = stats.spearmanr(xi, y_shrink)
        pr_biv = stats.pearsonr(xi, y_shrink)
        bivariate_shrink[col] = {
            "pearson_r": round(float(pr_biv.statistic), 4),
            "p_pearson": float(f"{pr_biv.pvalue:.4e}"),
            "spearman_rho": round(float(sp_biv.statistic), 4),
            "p_spearman": float(f"{sp_biv.pvalue:.4e}"),
        }
        if col in F_PRIMARY:
            other_cols = [c for c in F_PRIMARY if c != col]
        else:
            other_cols = list(F_PRIMARY)
        Z_other = df[other_cols].astype(float).values
        partial_corrs_pooled[col] = _partial_correlation(xi, y_shrink, Z_other)
        Z_within = np.column_stack([Z_other, fire_dummies])
        partial_corrs_within_fire[col] = _partial_correlation(xi, y_shrink, Z_within)

    # Part C: Strict LOFO Regression for Escape-Margin Shrinkage (`delta_total_min`, n = 1,712)
    reg_models = {
        "ridge_alpha10": lambda: Ridge(alpha=10.0),
        "random_forest_d4": lambda: RandomForestRegressor(
            n_estimators=300, max_depth=4, min_samples_leaf=15, random_state=42, n_jobs=1
        ),
        "gbdt_d2": lambda: GradientBoostingRegressor(
            n_estimators=100, max_depth=2, learning_rate=0.05, min_samples_leaf=15, random_state=42
        ),
    }

    lofo_regression: dict[str, dict[str, Any]] = {}
    for fs_name in ("F1_primary_landscape_and_topology", "F2_plus_biome_onehot", "F3_landscape_env_only", "F4_distance_and_topology_only", "F5_plus_demographic_vehicles"):
        cols = feature_sets[fs_name]
        lofo_regression[fs_name] = {}
        for m_name, m_fn in reg_models.items():
            lofo_regression[fs_name][m_name] = _run_lofo_regression(df, cols, "delta_total_min", m_name, m_fn)

    # Strict verdict evaluation against pre-specified threshold:
    # KEEP if LOFO AUC >= 0.80 OR LOFO R^2 >= 0.50 with physically interpretable drivers, else KILL.
    prim_cls = lofo_classification["F1_primary_landscape_and_topology"]
    best_cls_key = max(prim_cls.keys(), key=lambda k: prim_cls[k]["pooled_lofo_roc_auc"])
    best_lofo_auc = prim_cls[best_cls_key]["pooled_lofo_roc_auc"]
    best_macro_auc = prim_cls[best_cls_key]["macro_per_fire_lofo_auc_6fires"]

    prim_reg = lofo_regression["F1_primary_landscape_and_topology"]
    best_reg_key = max(prim_reg.keys(), key=lambda k: prim_reg[k]["pooled_lofo_r2"])
    best_lofo_r2 = prim_reg[best_reg_key]["pooled_lofo_r2"]

    payload = {
        "schema_version": "giscience_diag.test2_landscape_covariates.v1",
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base_commit": "84a796e",
        "disclaimer": (
            "All vulnerability regimes, escape-margin shrinkage values, and attribution metrics are "
            "model outputs on reconstructed fire timing in simulated scenarios."
        ),
        "dataset": {
            "n_feasible_origins": int(len(df)),
            "n_regime_I": int((df["regime_code"] == "Regime_I").sum()),
            "n_regime_II": int((df["regime_code"] == "Regime_II").sum()),
            "n_regime_III": int((df["regime_code"] == "Regime_III").sum()),
            "enriched_csv_path": str(OUT_CSV.relative_to(ROOT)),
        },
        "per_fire_summary": per_fire_summary,
        "univariate_regime_I_vs_II": univariate_r1_vs_r2,
        "lofo_classification_regime_I_vs_II": lofo_classification,
        "lofo_classification_sensitivity_incl_R3": lofo_incl_r3_logistic,
        "lofo_classification_parsimonious_checks": parsimonious_lofo,
        "spatial_cv_trap_random_5fold_classification": leaky_5fold_cls,
        "escape_margin_shrinkage_bivariate": bivariate_shrink,
        "escape_margin_shrinkage_partial_corr_pooled": partial_corrs_pooled,
        "escape_margin_shrinkage_partial_corr_within_fire_fe": partial_corrs_within_fire,
        "lofo_regression_escape_margin_shrinkage": lofo_regression,
        "headline_threshold_check": {
            "threshold_lofo_auc": 0.80,
            "threshold_lofo_r2": 0.50,
            "primary_best_cls_model": best_cls_key,
            "primary_best_pooled_lofo_auc": best_lofo_auc,
            "primary_best_macro_per_fire_auc_6fires": best_macro_auc,
            "primary_logistic_pooled_lofo_auc": prim_cls["logistic_l2_balanced"]["pooled_lofo_roc_auc"],
            "primary_logistic_macro_per_fire_auc": prim_cls["logistic_l2_balanced"]["macro_per_fire_lofo_auc_6fires"],
            "primary_best_reg_model": best_reg_key,
            "primary_best_pooled_lofo_r2": best_lofo_r2,
            "meets_auc_080": bool(best_lofo_auc >= 0.80),
            "meets_r2_050": bool(best_lofo_r2 >= 0.50),
        },
        "total_wall_s": round(time.perf_counter() - t_start, 2),
    }

    OUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nSaved {OUT_JSON} in {payload['total_wall_s']:.1f}s")

    print("\n=== PART A: LOFO CLASSIFICATION (Regime I vs Regime II, n = 1,711) ===")
    for fs_name, md in lofo_classification.items():
        print(f"\n  Feature set: {fs_name}")
        for m_name, res in md.items():
            pf_str = ", ".join(
                f"{fid.split('_')[0]}:{v['roc_auc']}" for fid, v in res["per_fire"].items() if v["roc_auc"] is not None
            )
            print(
                f"    {m_name:28s} | pooled_AUC={res['pooled_lofo_roc_auc']:.4f} {res['pooled_lofo_roc_auc_95ci']} "
                f"| macro6={res['macro_per_fire_lofo_auc_6fires']} | PR_AUC={res['pooled_lofo_pr_auc']:.4f} "
                f"| balAcc={res['pooled_lofo_balanced_acc']:.4f} | [{pf_str}]"
            )

    print("\n=== PART B: PARTIAL CORRELATIONS WITH ESCAPE-MARGIN SHRINKAGE (delta_total_min, n = 1,712) ===")
    for col in F_PRIMARY + ["log1p_origin_vehicles"]:
        biv = bivariate_shrink[col]
        pp = partial_corrs_pooled[col]
        pw = partial_corrs_within_fire[col]
        def _fmt_r(d):
            if d["partial_r"] is None:
                return "   N/A  (collinear w/ FE)"
            return f"{d['partial_r']:+.4f} (p={d['p_pearson']:.2e})"
        print(
            f"  {col:26s} | biv_rho={biv['spearman_rho']:+.4f} (p={biv['p_spearman']:.2e}) "
            f"| part_pool_r={_fmt_r(pp)} | part_withinFE_r={_fmt_r(pw)}"
        )

    print("\n=== PART C: LOFO REGRESSION ON ESCAPE-MARGIN SHRINKAGE (delta_total_min, n = 1,712) ===")
    for fs_name, md in lofo_regression.items():
        print(f"\n  Feature set: {fs_name}")
        for m_name, res in md.items():
            print(
                f"    {m_name:20s} | LOFO_R2={res['pooled_lofo_r2']:+.4f} RMSE={res['pooled_lofo_rmse_min']:6.2f}m "
                f"rho={res['pooled_lofo_spearman_rho']:+.4f} | 5fold_CV_R2={res['within_dist_5fold_cv_r2']:+.4f}"
            )


if __name__ == "__main__":
    main()
