"""Experiment II Part 2: 25-Member Stochastic Fire Ensemble (Wind Speed, Wind Direction
Shift, Downwind Ember Spotting, Smoke-Visibility Slowdown Ring), Chance-Constrained
Ensemble Certification, 4-Policy Operational Bake-Off, and Breakdown Threshold Sweep.

Read-only meteorological anchor wind vectors:
- Uiseong-Andong (8 snapshots): ECMWF IFS 10m wind vectors from
  /Users/jp/Desktop/wildfire/data/environment/regions/KFS_01/weather/ (strictly read-only).
- Camp Fire Paradise (4 snapshots): NIST TN 2135 Jarbo Gap NE wind blowing toward SW (235 deg).
"""
from __future__ import annotations

import csv
import heapq
import math
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .abort_safety import build_conservative_escape_graph
from .corridors import build_corridors_g3_reach_aware
from .ctm_traffic import (
    CTMNetwork,
    CTMSimulationResult,
    EscapeOracleTD,
    TimeDependentTravelTimes,
    analyze_trip_abort_safety_td,
    build_ctm_network,
    build_snapshot_ctm,
    enforce_fifo_knots,
    eval_td_round_trip_all_villages,
    run_ctm_simulation,
    solve_fleet_schedule_td,
    verify_trips_on_td_world,
)
from .data_loader import DWELL_SHELTER_S, WILDFIRE_DATA, RealSnapshot
from .fleet import (
    CREW_REACH_BUFFER_S,
    CertifiedTrip,
    FleetConfig,
    FleetContext,
    compute_crew_reachability,
    select_synergy,
)
from .fleet_milp import solve_exact_fleet_milp
from .model import INF_TIME, DynamicGraph, RoundTripTask
from .robust_envelope import (
    attach_fixed_corridor_partition,
    compute_crew_node_arrivals,
    scale_snapshot_fire_speed,
)
from .solvers import eval_round_trip_all_villages, solve_p3_parametric
from .traffic_contraflow import (
    POLICE_REACH_BUFFER_S,
    PoliceCorridorInfo,
    apply_police_contraflow,
    build_police_corridors,
    build_snapshot_congestion,
    clone_snapshot_with_graph,
)

# ---------------------------------------------------------------------------
# Statistical Helpers (Wilson 95% Confidence Intervals)
# ---------------------------------------------------------------------------

def wilson_ci95(successes: int, total: int) -> tuple[float, float, float]:
    """Exact Wilson score 95% confidence interval for proportion `successes / total`.
    Returns `(rate, ci95_lo, ci95_hi)` in [0.0, 1.0]."""
    if total <= 0:
        return 0.0, 0.0, 1.0
    z = 1.959963984540054
    p = float(successes) / float(total)
    n = float(total)
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)) / denom
    return round(p, 5), round(max(0.0, center - half), 5), round(min(1.0, center + half), 5)


# ---------------------------------------------------------------------------
# 1. Real Anchor Wind Loader (ECMWF IFS Read-Only + Camp Fire NIST TN 2135)
# ---------------------------------------------------------------------------

# Verified fallback ECMWF 10m wind vectors (u_east, v_north, gust_ms) for the 8 Uiseong snapshots
# Exact match to ECMWF IFS 10m band readings recorded in Experiment II (read-only).
_UISEONG_WIND_FALLBACK: dict[str, tuple[float, float, float]] = {
    "20250324T1500Z": (4.36996, 0.01543, 9.79),
    "20250324T1600Z": (3.68996, -0.01967, 9.13),
    "20250325T0300Z": (3.66212, 1.75286, 10.69),
    "20250325T0500Z": (4.80555, 3.98050, 14.01),
    "20250325T0600Z": (6.70199, 4.74210, 17.51),
    "20250325T0700Z": (7.53366, 4.99659, 19.15),
    "20250325T0900Z": (7.79835, 1.49320, 19.52),
    "20250325T1200Z": (6.20634, 0.21319, 15.01),
}

_ECMWF_WIND_CACHE: dict[str, tuple[float, float, float]] = {}


def get_snapshot_anchor_wind(snap: RealSnapshot) -> dict:
    """Return real meteorological anchor wind unit vector `(wx, wy)` (direction wind BLOWS
    TOWARD in map (x_east, y_north) coordinates), speed, gust, and provenance."""
    if isinstance(snap.extra.get("anchor_wind"), dict):
        return dict(snap.extra["anchor_wind"])
    if snap.event == "camp_fire_2018":
        # Jarbo Gap NE wind blowing toward SW (~235 deg compass bearing: WSW)
        az_rad = math.radians(235.0)
        wx, wy = math.sin(az_rad), math.cos(az_rad)
        gust = float(snap.extra.get("wind_ms", 22.8))
        return {
            "wx": round(wx, 5),
            "wy": round(wy, 5),
            "azimuth_toward_deg": 235.0,
            "wind_speed_ms": round(gust * 0.65, 2),
            "wind_gust_ms": round(gust, 2),
            "source": "nist_tn2135_jarbo_gap_ne_to_sw",
        }

    # Uiseong-Andong: extract UTC stamp from snapshot_id e.g. uiseong_fire_discs_20250325T0300Z_1200KST
    utc_key = None
    for tok in snap.snapshot_id.split("_"):
        if len(tok) == 14 and tok.endswith("Z") and "T" in tok:
            utc_key = tok
            break

    u10, v10, g10 = _UISEONG_WIND_FALLBACK.get(utc_key or "", (5.0, 2.5, 14.0))
    source = "ecmwf_ifs_10m_cached_fallback"

    if utc_key and utc_key not in _ECMWF_WIND_CACHE:
        wdir = WILDFIRE_DATA / "environment/regions/KFS_01/weather"
        bcsv = wdir / "ecmwf_ifs_bands.csv"
        if bcsv.exists():
            try:
                import rasterio
                target_iso = f"{utc_key[:4]}-{utc_key[4:6]}-{utc_key[6:8]}T{utc_key[9:11]}:00:00Z"
                band_num = None
                with open(bcsv, encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        ts_col = row.get("timestamp_utc") or row.get("time_utc") or row.get("valid_time") or ""
                        if ts_col.startswith(target_iso[:16]):
                            band_num = int(row.get("band") or row.get("band_index") or 1)
                            break
                if band_num is not None:
                    with rasterio.open(wdir / "wind_eastward_10m_375m.tif") as ds:
                        arr_u = ds.read(band_num)
                        u10 = float(np.nanmean(arr_u))
                    with rasterio.open(wdir / "wind_northward_10m_375m.tif") as ds:
                        arr_v = ds.read(band_num)
                        v10 = float(np.nanmean(arr_v))
                    with rasterio.open(wdir / "wind_gusts_10m_375m.tif") as ds:
                        arr_g = ds.read(band_num)
                        g10 = float(np.nanmean(arr_g))
                    _ECMWF_WIND_CACHE[utc_key] = (u10, v10, g10)
                    source = f"ecmwf_ifs_10m_band_{band_num}_readonly"
            except Exception:
                pass
    elif utc_key in _ECMWF_WIND_CACHE:
        u10, v10, g10 = _ECMWF_WIND_CACHE[utc_key]
        source = "ecmwf_ifs_10m_readonly"

    mag = math.hypot(u10, v10)
    wx, wy = (u10 / mag, v10 / mag) if mag > 1e-6 else (1.0, 0.0)
    az_deg = (math.degrees(math.atan2(wx, wy)) + 360.0) % 360.0
    return {
        "wx": round(wx, 5),
        "wy": round(wy, 5),
        "azimuth_toward_deg": round(az_deg, 1),
        "wind_speed_ms": round(mag, 2),
        "wind_gust_ms": round(g10, 2),
        "source": source,
    }


# ---------------------------------------------------------------------------
# 2. 25-Member Stochastic Fire Ensemble (Wind Shift + Spotting + Smoke Ring)
# ---------------------------------------------------------------------------

@dataclass
class EnsembleMemberSpec:
    member_id: int
    seed: int
    wind_speed_mult: float
    wind_shift_deg: float
    wx: float
    wy: float
    n_spots: int
    spot_jumps_m: list[float]
    spot_ignitions_s: list[int]
    spot_xy: list[tuple[float, float]]
    smoke_lead_s: int
    smoke_dist_m: float
    smoke_speed_factor: float


@dataclass
class EnsembleWorld:
    spec: EnsembleMemberSpec
    graph: DynamicGraph
    smoke_start_by_edge: dict[int, int]
    n_edges_spotted_earlier: int
    n_edges_in_smoke_ring: int


def _rotate_unit(wx: float, wy: float, deg: float) -> tuple[float, float]:
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    # Clockwise rotation in (east, north)
    rx = wx * c + wy * s
    ry = -wx * s + wy * c
    mag = math.hypot(rx, ry)
    return (rx / mag, ry / mag) if mag > 1e-9 else (1.0, 0.0)


def compute_smoke_ring_start_by_edge(
    g: DynamicGraph,
    wx: float,
    wy: float,
    *,
    smoke_lead_s: int = 900,
    smoke_dist_m: float = 500.0,
) -> dict[int, int]:
    """Compute smoke-visibility degradation onset time `t_smoke(e)` for every road edge `e`:
      1. Temporal lead ahead of flame arrival: `max(0, B[e] - smoke_lead_s)` for any edge
         eventually reached by fire (`0 < B[e] <= H`), AND
      2. Spatial downwind plume projection (`smoke_dist_m = 500 m` downwind, `250 m` crosswind
         half-width) from active fire-front edges burning at `b_src <= H`.
    """
    H = g.H
    E = g.n_edges
    B_arr = np.array([g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)], dtype=np.int64)
    smoke_t = np.full(E, INF_TIME, dtype=np.int64)

    # 1. Temporal lead ring ahead of flame arrival on every burning edge
    burning_mask = (B_arr > 0) & (B_arr <= H)
    smoke_t[burning_mask] = np.maximum(0, B_arr[burning_mask] - int(smoke_lead_s))
    smoke_t[B_arr == 0] = 0

    # 2. Downwind spatial plume projection from active burning edges onto unburned/later edges
    if smoke_dist_m > 0.0 and g.node_xy is not None:
        xy = np.array(g.node_xy, dtype=float)
        tail_a = np.array(g.tail, dtype=np.int64)
        head_a = np.array(g.head, dtype=np.int64)
        emid = 0.5 * (xy[tail_a] + xy[head_a])  # (E, 2)
        src_idx = np.where((B_arr >= 0) & (B_arr <= H))[0]
        if len(src_idx) > 0:
            # Subsample dense source edge midpoints onto 150 m spatial buckets keeping earliest burn time
            cell_sz = 150.0
            gx = np.floor(emid[src_idx, 0] / cell_sz).astype(np.int64)
            gy = np.floor(emid[src_idx, 1] / cell_sz).astype(np.int64)
            buckets: dict[tuple[int, int], tuple[float, float, int]] = {}
            for k_i in range(len(src_idx)):
                e_i = int(src_idx[k_i])
                key = (int(gx[k_i]), int(gy[k_i]))
                bt = int(B_arr[e_i])
                cur = buckets.get(key)
                if cur is None or bt < cur[2]:
                    buckets[key] = (float(emid[e_i, 0]), float(emid[e_i, 1]), bt)
            pts = np.array([[v[0], v[1]] for v in buckets.values()], dtype=float)
            pt_b = np.array([v[2] for v in buckets.values()], dtype=np.int64)

            # Restrict candidate target edges to bounding box expanded by smoke_dist_m
            xmin, ymin = pts[:, 0].min() - smoke_dist_m, pts[:, 1].min() - smoke_dist_m
            xmax, ymax = pts[:, 0].max() + smoke_dist_m, pts[:, 1].max() + smoke_dist_m
            cand_idx = np.where(
                (emid[:, 0] >= xmin) & (emid[:, 0] <= xmax)
                & (emid[:, 1] >= ymin) & (emid[:, 1] <= ymax)
            )[0]
            cross_half = 0.5 * smoke_dist_m
            # Vectorized chunked projection along wind unit vector (wx, wy)
            for s0 in range(0, len(cand_idx), 1024):
                c_sl = cand_idx[s0:s0 + 1024]
                dx = emid[c_sl, 0:1] - pts[None, :, 0]  # (C, P)
                dy = emid[c_sl, 1:2] - pts[None, :, 1]
                along = dx * wx + dy * wy
                cross = np.abs(-dx * wy + dy * wx)
                hit = (along >= 0.0) & (along <= smoke_dist_m) & (cross <= cross_half)
                if np.any(hit):
                    t_mat = np.where(hit, pt_b[None, :], INF_TIME)
                    min_t = t_mat.min(axis=1)
                    smoke_t[c_sl] = np.minimum(smoke_t[c_sl], min_t)

    return {int(e): int(smoke_t[e]) for e in np.where(smoke_t <= H)[0]}


def generate_fire_ensemble(
    snap: RealSnapshot,
    *,
    n_members: int = 25,
    base_seed: int = 2026000,
    wind_speed_range: tuple[float, float] = (0.85, 2.00),
    wind_shift_range_deg: tuple[float, float] = (-25.0, 25.0),
    spot_dist_range_m: tuple[float, float] = (500.0, 2000.0),
    n_spots_override: int | None = None,
    smoke_lead_s: int = 900,
    smoke_dist_m: float = 500.0,
    smoke_speed_factor: float = 0.50,
) -> tuple[dict, list[EnsembleWorld]]:
    """Generate a reproducible `n_members`-member stochastic fire-arrival ensemble for `snap`
    combining:
      1. Stratified wind speed multiplier in `wind_speed_range`,
      2. Stratified wind direction rotation in `wind_shift_range_deg`,
      3. Stochastic downwind ember spotting in `spot_dist_range_m`,
      4. Downwind smoke-visibility slowdown ring (`smoke_lead_s`, `smoke_dist_m`, `smoke_speed_factor`).
    """
    anchor = get_snapshot_anchor_wind(snap)
    wx0, wy0 = float(anchor["wx"]), float(anchor["wy"])
    g0 = snap.graph
    H = g0.H
    N = g0.n_nodes
    E = g0.n_edges

    # Deterministic per-snapshot RNG seed derived from snapshot_id hash (stable across Python runs!)
    snap_hash = sum((i + 1) * ord(ch) for i, ch in enumerate(snap.snapshot_id)) % 100000
    master_rng = random.Random(base_seed + snap_hash)

    # Stratified Latin-Hypercube draws across [0, 1] for speed and direction
    u_spd = [(m + master_rng.uniform(0.15, 0.85)) / float(n_members) for m in range(n_members)]
    u_dir = [(m + master_rng.uniform(0.15, 0.85)) / float(n_members) for m in range(n_members)]
    master_rng.shuffle(u_spd)
    master_rng.shuffle(u_dir)

    # Precompute geometry arrays once for fast vectorized generation across all 25 worlds
    xy = np.array(g0.node_xy, dtype=float)
    tail_a = np.array(g0.tail, dtype=np.int64)
    head_a = np.array(g0.head, dtype=np.int64)
    emid = 0.5 * (xy[tail_a] + xy[head_a])

    B0 = np.array([g0.B[e][0][0] if g0.B[e] else INF_TIME for e in range(E)], dtype=np.int64)
    V0 = np.array([g0.VBlock[u][0][0] if g0.VBlock[u] else INF_TIME for u in range(N)], dtype=np.int64)
    W0 = np.array([g0.W[u][0][0] if g0.W[u] else INF_TIME for u in range(N)], dtype=np.int64)
    node_fa_map = snap.extra.get("node_fire_arrival_s") or {}
    NFA0 = np.array([node_fa_map.get(u, V0[u]) for u in range(N)], dtype=np.int64)

    # Fire centroid anchor for directional wind-shift anisotropy
    if snap.fire_head_xy is not None:
        fx0, fy0 = float(snap.fire_head_xy[0]), float(snap.fire_head_xy[1])
    else:
        act_e = np.where((B0 >= 0) & (B0 <= 3600))[0]
        if len(act_e) > 0:
            fx0, fy0 = float(emid[act_e, 0].mean()), float(emid[act_e, 1].mean())
        else:
            fx0, fy0 = float(xy[:, 0].mean()), float(xy[:, 1].mean())

    # Precompute unit radial vectors from fire centroid to every edge midpoint & node
    erx, ery = emid[:, 0] - fx0, emid[:, 1] - fy0
    enorm = np.maximum(np.hypot(erx, ery), 1.0)
    ehat_x, ehat_y = erx / enorm, ery / enorm
    e_dot0 = np.maximum(0.0, ehat_x * wx0 + ehat_y * wy0)

    nrx, nry = xy[:, 0] - fx0, xy[:, 1] - fy0
    nnorm = np.maximum(np.hypot(nrx, nry), 1.0)
    nhat_x, nhat_y = nrx / nnorm, nry / nnorm
    n_dot0 = np.maximum(0.0, nhat_x * wx0 + nhat_y * wy0)

    # Active perimeter launch candidates for downwind ember spotting (edges burning in [60, 2400 s])
    launch_pool = np.where((B0 >= 60) & (B0 <= 2400))[0]
    if len(launch_pool) == 0:
        launch_pool = np.where((B0 >= 0) & (B0 <= 3600))[0]
    if len(launch_pool) == 0:
        launch_pool = np.where(B0 <= H)[0]

    sh_set = set(snap.task.shelters)
    kappa = 0.55  # Elliptical directional wind-spread anisotropy
    worlds: list[EnsembleWorld] = []

    for m in range(n_members):
        m_seed = base_seed + snap_hash * 37 + m * 1009
        rng = random.Random(m_seed)

        lo_s, hi_s = wind_speed_range
        # Gentle power curve puts median around ~1.25x while spanning full [0.85, 2.00]
        alpha_m = lo_s + (hi_s - lo_s) * (u_spd[m] ** 1.25)
        lo_d, hi_d = wind_shift_range_deg
        dtheta = lo_d + (hi_d - lo_d) * u_dir[m]
        wx_m, wy_m = _rotate_unit(wx0, wy0, dtheta)

        # 1. Wind-speed + wind-direction-shift perturbed continuous front arrival
        e_dot_m = np.maximum(0.0, ehat_x * wx_m + ehat_y * wy_m)
        e_gamma = (1.0 + kappa * e_dot_m) / (1.0 + kappa * e_dot0)
        e_scale = np.maximum(0.55, alpha_m * e_gamma)

        B_m = np.full(E, INF_TIME, dtype=np.int64)
        B_m[B0 == 0] = 0
        pos_e = (B0 > 0) & (B0 <= H)
        B_m[pos_e] = np.maximum(1, np.floor(B0[pos_e] / e_scale[pos_e]).astype(np.int64))
        # Edges whose slowed arrival exceeds H become unblocked within H
        B_m[B_m > H] = INF_TIME

        n_dot_m = np.maximum(0.0, nhat_x * wx_m + nhat_y * wy_m)
        n_gamma = (1.0 + kappa * n_dot_m) / (1.0 + kappa * n_dot0)
        n_scale = np.maximum(0.55, alpha_m * n_gamma)

        V_m = np.full(N, INF_TIME, dtype=np.int64)
        V_m[V0 == 0] = 0
        pos_v = (V0 > 0) & (V0 <= H)
        V_m[pos_v] = np.maximum(1, np.floor(V0[pos_v] / n_scale[pos_v]).astype(np.int64))
        V_m[V_m > H] = INF_TIME

        W_m = np.full(N, INF_TIME, dtype=np.int64)
        W_m[W0 == 0] = 0
        pos_w = (W0 > 0) & (W0 <= H)
        W_m[pos_w] = np.maximum(1, np.floor(W0[pos_w] / n_scale[pos_w]).astype(np.int64))
        W_m[W_m > H] = INF_TIME

        # 2. Stochastic downwind ember spotting (jump 500 m - 2,000 m ahead of active front)
        if n_spots_override is not None:
            n_spots = n_spots_override
        else:
            n_spots = 2 if alpha_m < 1.1 else (3 if alpha_m < 1.5 else 4)

        spot_jumps: list[float] = []
        spot_igns: list[int] = []
        spot_xys: list[tuple[float, float]] = []
        B_pre_spot = B_m.copy()

        if n_spots > 0 and spot_dist_range_m[1] > 0.0 and len(launch_pool) > 0:
            # Prefer launch edges on downwind flank of the active fire perimeter
            lp_dots = ehat_x[launch_pool] * wx_m + ehat_y[launch_pool] * wy_m
            downwind_lp = launch_pool[lp_dots >= -0.15]
            if len(downwind_lp) < n_spots:
                downwind_lp = launch_pool
            chosen_lp = [int(downwind_lp[rng.randrange(len(downwind_lp))]) for _ in range(n_spots)]
            v_spot_ms = 0.55 * alpha_m  # radial growth speed of ignited spot fire
            r_spot_max = 1100.0

            for le in chosen_lp:
                lx, ly = float(emid[le, 0]), float(emid[le, 1])
                jump_m = rng.uniform(spot_dist_range_m[0], spot_dist_range_m[1])
                lat_deg = rng.uniform(-15.0, 15.0)
                swx, swy = _rotate_unit(wx_m, wy_m, lat_deg)
                sx = lx + jump_m * swx
                sy = ly + jump_m * swy
                t_launch = int(B_m[le]) if B_m[le] < INF_TIME else 600
                t_ign = max(60, min(H - 300, t_launch + rng.randint(120, 420)))
                spot_jumps.append(round(jump_m, 1))
                spot_igns.append(int(t_ign))
                spot_xys.append((round(sx, 1), round(sy, 1)))

                # Elliptical growth around (sx, sy) elongated along (wx_m, wy_m)
                dx_e = emid[:, 0] - sx
                dy_e = emid[:, 1] - sy
                al_e = dx_e * wx_m + dy_e * wy_m
                cr_e = -dx_e * wy_m + dy_e * wx_m
                # Downwind grows 1.35x faster than crosswind/backing
                eff_d_e = np.hypot(np.where(al_e >= 0.0, al_e / 1.35, al_e / 0.70), cr_e)
                hit_e = eff_d_e <= r_spot_max
                if np.any(hit_e):
                    t_sp_e = t_ign + np.ceil(eff_d_e[hit_e] / max(0.2, v_spot_ms)).astype(np.int64)
                    t_sp_e = np.where(t_sp_e <= H, t_sp_e, INF_TIME)
                    B_m[hit_e] = np.minimum(B_m[hit_e], t_sp_e)

                # Update waitable village/shelter VBlock & W consistently for nodes hit by spot fire
                dx_n = xy[:, 0] - sx
                dy_n = xy[:, 1] - sy
                al_n = dx_n * wx_m + dy_n * wy_m
                cr_n = -dx_n * wy_m + dy_n * wx_m
                eff_d_n = np.hypot(np.where(al_n >= 0.0, al_n / 1.35, al_n / 0.70), cr_n)
                hit_n = eff_d_n <= r_spot_max
                if np.any(hit_n):
                    t_sp_n = t_ign + np.ceil(eff_d_n[hit_n] / max(0.2, v_spot_ms)).astype(np.int64)
                    t_sp_n = np.where(t_sp_n <= H, t_sp_n, INF_TIME)
                    # Only apply VBlock/W to waitable nodes (villages/shelters/depots)
                    wait_arr = np.array(g0.waitable, dtype=bool)
                    upd_n = np.where(hit_n & wait_arr)[0]
                    if len(upd_n) > 0:
                        t_sp_u = t_ign + np.ceil(eff_d_n[upd_n] / max(0.2, v_spot_ms)).astype(np.int64)
                        t_sp_u = np.where(t_sp_u <= H, t_sp_u, INF_TIME)
                        V_m[upd_n] = np.minimum(V_m[upd_n], t_sp_u)
                        W_m[upd_n] = np.minimum(W_m[upd_n], np.maximum(0, t_sp_u - 1))

        n_spot_earlier = int(np.sum(B_m < B_pre_spot))

        # Build DynamicGraph for ensemble member m (preserving fixed corridor partition!)
        new_B = [[(int(B_m[e]), H)] if B_m[e] <= H else [] for e in range(E)]
        new_V = [[(int(V_m[u]), H)] if V_m[u] <= H else [] for u in range(N)]
        new_W = [[(int(W_m[u]), H)] if W_m[u] <= H else [] for u in range(N)]
        new_A: list[list[tuple[int, int]]] = [[] for _ in range(E)]
        for e in range(E):
            if not g0.A[e]:
                continue
            hd = g0.head[e]
            hi = H - DWELL_SHELTER_S
            if V_m[hd] <= H:
                hi = min(hi, max(int(V_m[hd]) - DWELL_SHELTER_S, 0) - 1)
            if hi >= 0:
                new_A[e] = [(0, hi)]
        new_AN: dict[int, list[tuple[int, int]]] = {}
        for u, ivs in g0.AN.items():
            if not ivs:
                continue
            hi = H - DWELL_SHELTER_S
            if V_m[u] <= H:
                hi = min(hi, max(int(V_m[u]) - DWELL_SHELTER_S, 0) - 1)
            if hi >= 0:
                new_AN[u] = [(0, hi)]

        g_m = DynamicGraph.__new__(DynamicGraph)
        g_m.H = H
        g_m.n_nodes = N
        g_m.tail = g0.tail
        g_m.head = g0.head
        g_m.D = list(g0.D)
        g_m.waitable = g0.waitable
        g_m.forbidden = g0.forbidden
        g_m.B = new_B
        g_m.W = new_W
        g_m.VBlock = new_V
        g_m.A = new_A
        g_m.AN = new_AN
        g_m.length_m = g0.length_m
        g_m.reverse_edge = g0.reverse_edge
        g_m.corridor_of_edge = g0.corridor_of_edge
        g_m.corridors = g0.corridors
        g_m.node_xy = g0.node_xy
        g_m.edge_names = g0.edge_names
        g_m.edge_classes = g0.edge_classes
        g_m.source_ways = g0.source_ways
        g_m.out = g0.out
        g_m.inc = g0.inc
        g_m.pred_edges = g0.pred_edges
        g_m.succ_edges = g0.succ_edges

        # 3. Downwind smoke-visibility slowdown ring
        smoke_map = compute_smoke_ring_start_by_edge(
            g_m, wx_m, wy_m, smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
        )

        spec = EnsembleMemberSpec(
            member_id=m,
            seed=m_seed,
            wind_speed_mult=round(alpha_m, 4),
            wind_shift_deg=round(dtheta, 2),
            wx=round(wx_m, 5),
            wy=round(wy_m, 5),
            n_spots=len(spot_jumps),
            spot_jumps_m=spot_jumps,
            spot_ignitions_s=spot_igns,
            spot_xy=spot_xys,
            smoke_lead_s=smoke_lead_s,
            smoke_dist_m=smoke_dist_m,
            smoke_speed_factor=smoke_speed_factor,
        )
        worlds.append(
            EnsembleWorld(
                spec=spec,
                graph=g_m,
                smoke_start_by_edge=smoke_map,
                n_edges_spotted_earlier=n_spot_earlier,
                n_edges_in_smoke_ring=len(smoke_map),
            )
        )

    return anchor, worlds


# ---------------------------------------------------------------------------
# 3. Chance-Constrained Ensemble Escape Envelope (Exact Quantile FIFO Envelope)
# ---------------------------------------------------------------------------

def build_ensemble_quantile_escape_envelope(
    worlds: list[EnsembleWorld],
    world_d_tds: list[TimeDependentTravelTimes],
    *,
    quantile_rank_from_worst: int = 0,
    base_graph_template: DynamicGraph,
) -> tuple[DynamicGraph, TimeDependentTravelTimes]:
    """Construct the exact pointwise empirical quantile escape envelope `(g_env, d_td_env)`
    across `len(worlds)` stochastic CTM+smoke worlds:

      - `quantile_rank_from_worst = 0`: exact 100% (`25/25`) worst-case envelope
        (earliest block onset and largest travel time at every knot across all 25 worlds).
      - `quantile_rank_from_worst = 1`: exact 96% (`24/25 >= 95%`) chance-constrained
        envelope (2nd-earliest block onset and 2nd-largest travel time at every knot).

    By exact monotonicity of FIFO travel times and permanent blocking, any trip verified
    with `entrapment_exposure_s == 0` on `(g_env, d_td_env)` with `rank = 0` is
    mathematically guaranteed zero entrapments on `100%` of the calibration worlds.
    """
    M = len(worlds)
    q = max(0, min(M - 1, int(quantile_rank_from_worst)))
    g0 = base_graph_template
    H = g0.H
    E = g0.n_edges
    N = g0.n_nodes

    B_mat = np.full((M, E), INF_TIME, dtype=np.int64)
    V_mat = np.full((M, N), INF_TIME, dtype=np.int64)
    W_mat = np.full((M, N), INF_TIME, dtype=np.int64)
    for m, w in enumerate(worlds):
        gm = w.graph
        for e in range(E):
            if gm.B[e]:
                B_mat[m, e] = gm.B[e][0][0]
        for u in range(N):
            if gm.VBlock[u]:
                V_mat[m, u] = gm.VBlock[u][0][0]
            if gm.W[u]:
                W_mat[m, u] = gm.W[u][0][0]

    # q-th smallest (earliest) blocking onset across M worlds
    B_q = np.partition(B_mat, q, axis=0)[q]
    V_q = np.partition(V_mat, q, axis=0)[q]
    W_q = np.partition(W_mat, q, axis=0)[q]

    new_B = [[(int(B_q[e]), H)] if B_q[e] <= H else [] for e in range(E)]
    new_V = [[(int(V_q[u]), H)] if V_q[u] <= H else [] for u in range(N)]
    new_W = [[(int(W_q[u]), H)] if W_q[u] <= H else [] for u in range(N)]
    new_A: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    for e in range(E):
        if not g0.A[e]:
            continue
        hd = g0.head[e]
        hi = H - DWELL_SHELTER_S
        if V_q[hd] <= H:
            hi = min(hi, max(int(V_q[hd]) - DWELL_SHELTER_S, 0) - 1)
        if hi >= 0:
            new_A[e] = [(0, hi)]
    new_AN: dict[int, list[tuple[int, int]]] = {}
    for u, ivs in g0.AN.items():
        if not ivs:
            continue
        hi = H - DWELL_SHELTER_S
        if V_q[u] <= H:
            hi = min(hi, max(int(V_q[u]) - DWELL_SHELTER_S, 0) - 1)
        if hi >= 0:
            new_AN[u] = [(0, hi)]

    g_env = DynamicGraph.__new__(DynamicGraph)
    g_env.H = H
    g_env.n_nodes = N
    g_env.tail = g0.tail
    g_env.head = g0.head
    g_env.D = list(g0.D)
    g_env.waitable = g0.waitable
    g_env.forbidden = g0.forbidden
    g_env.B = new_B
    g_env.W = new_W
    g_env.VBlock = new_V
    g_env.A = new_A
    g_env.AN = new_AN
    g_env.length_m = g0.length_m
    g_env.reverse_edge = g0.reverse_edge
    g_env.corridor_of_edge = g0.corridor_of_edge
    g_env.corridors = g0.corridors
    g_env.node_xy = g0.node_xy
    g_env.edge_names = g0.edge_names
    g_env.edge_classes = g0.edge_classes
    g_env.source_ways = g0.source_ways
    g_env.out = g0.out
    g_env.inc = g0.inc
    g_env.pred_edges = g0.pred_edges
    g_env.succ_edges = g0.succ_edges

    # Quantile travel-time profile (q-th largest across M worlds at every knot -> strictly FIFO!)
    step_s = world_d_tds[0].step_s
    n_knots = world_d_tds[0].n_knots
    D_base = list(g0.D)
    all_prof_edges: set[int] = set()
    for dtd in world_d_tds:
        all_prof_edges.update(dtd.profiles.keys())

    env_profiles: dict[int, list[int]] = {}
    idx_hi = M - 1 - q
    for e in sorted(all_prof_edges):
        d0 = D_base[e]
        mat = np.empty((M, n_knots), dtype=np.int64)
        for m, dtd in enumerate(world_d_tds):
            p = dtd.profiles.get(e)
            if p is not None:
                mat[m, :] = p
            else:
                mat[m, :] = d0
        q_vals = np.partition(mat, idx_hi, axis=0)[idx_hi]
        fifo_vals = enforce_fifo_knots([int(x) for x in q_vals], step_s, min_val=d0)
        if any(v != d0 for v in fifo_vals):
            env_profiles[e] = fifo_vals

    d_td_env = TimeDependentTravelTimes(D_base=D_base, H=H, step_s=step_s, profiles=env_profiles)
    return g_env, d_td_env


def select_green_ensemble_hubs(
    snap: RealSnapshot,
    g_env: DynamicGraph,
    d_td_env: TimeDependentTravelTimes,
    *,
    n_vans: int = 2,
) -> list[int]:
    """Select Green Pre-Staging hubs that remain unburned and shelter-escapable across the
    ensemble escape envelope `(g_env, d_td_env)`, minimizing median travel distance to
    threatened villages."""
    sh_set = set(snap.task.shelters)
    oracle_env = EscapeOracleTD(g_env, sh_set, d_td_env)
    safe_cands = [
        s for s in snap.task.shelters
        if not g_env.VBlock[s] and oracle_env.can_escape_at(s, 0)
    ]
    if not safe_cands:
        safe_cands = list(snap.staging_depots) or [snap.task.depot]

    # Rank safe shelters by proximity to active threatened (unburned) villages
    act_vs = [v for v in snap.task.villages if not snap.graph.VBlock[v] or snap.graph.VBlock[v][0][0] > 600]
    if not act_vs:
        act_vs = list(snap.task.villages)
    vx = float(np.mean([snap.graph.node_xy[v][0] for v in act_vs]))
    vy = float(np.mean([snap.graph.node_xy[v][1] for v in act_vs]))

    ranked = sorted(
        safe_cands,
        key=lambda s: (math.hypot(snap.graph.node_xy[s][0] - vx, snap.graph.node_xy[s][1] - vy), s),
    )
    hubs = [ranked[0]]
    if n_vans >= 2 and len(ranked) >= 2:
        # Pick second distinct hub giving spatial diversity if available within 1.5x distance
        d0 = math.hypot(snap.graph.node_xy[ranked[0]][0] - vx, snap.graph.node_xy[ranked[0]][1] - vy)
        best2 = ranked[1]
        for cand in ranked[1:15]:
            dc = math.hypot(snap.graph.node_xy[cand][0] - vx, snap.graph.node_xy[cand][1] - vy)
            sep = math.hypot(
                snap.graph.node_xy[cand][0] - snap.graph.node_xy[ranked[0]][0],
                snap.graph.node_xy[cand][1] - snap.graph.node_xy[ranked[0]][1],
            )
            if dc <= max(d0 * 1.45, d0 + 3000.0) and sep >= 1500.0:
                best2 = cand
                break
        hubs.append(best2)
    while len(hubs) < n_vans:
        hubs.append(hubs[0])
    return hubs[:n_vans]


# ---------------------------------------------------------------------------
# 4. 4-Policy Operational Bake-Off Across 25 Stochastic Real-Event Worlds
# ---------------------------------------------------------------------------

def _staging_node_arrivals_td(
    g_w: DynamicGraph,
    d_td_w: TimeDependentTravelTimes,
    staging_depots: list[int],
) -> list[int]:
    """Single multi-source FIFO Dijkstra from `staging_depots` at t=0 returning earliest
    arrival time at every node `u` in `g_w` under `(g_w, d_td_w)`."""
    H = g_w.H
    B_arr = [g_w.B[e][0][0] if g_w.B[e] else INF_TIME for e in range(g_w.n_edges)]
    V_arr = [g_w.VBlock[u][0][0] if g_w.VBlock[u] else INF_TIME for u in range(g_w.n_nodes)]
    dist = [INF_TIME] * g_w.n_nodes
    pq: list[tuple[int, int]] = []
    for sd in staging_depots:
        if 0 <= sd < g_w.n_nodes and V_arr[sd] > 0:
            dist[sd] = 0
            heapq.heappush(pq, (0, sd))
    out = g_w.out
    head = g_w.head
    while pq:
        t, u = heapq.heappop(pq)
        if t > dist[u]:
            continue
        for e in out[u]:
            if t < B_arr[e]:
                nt = d_td_w.arrival_time(e, t)
                hv = head[e]
                if nt <= H and nt < dist[hv] and nt < V_arr[hv]:
                    dist[hv] = nt
                    heapq.heappush(pq, (nt, hv))
    return dist


def _crew_corridor_reach_from_dist(
    g_w: DynamicGraph,
    dist_n: list[int],
    cid: int,
) -> tuple[bool, int | None, int | None]:
    cinfo = g_w.corridors.get(cid)
    if cinfo is None:
        return False, None, None
    eb_list = [g_w.B[e][0][0] for e in cinfo.edges if g_w.B[e]]
    if not eb_list:
        return True, 0, None
    eb = min(eb_list)
    if eb <= CREW_REACH_BUFFER_S:
        return False, None, eb
    best_t = INF_TIME
    for e in cinfo.edges:
        tu = dist_n[g_w.tail[e]]
        tv = dist_n[g_w.head[e]]
        if tu < best_t:
            best_t = tu
        if tv < best_t:
            best_t = tv
    if best_t >= INF_TIME:
        return False, None, eb
    return (best_t + CREW_REACH_BUFFER_S <= eb), best_t, eb


def _police_corridor_reach_from_dist(
    g_w: DynamicGraph,
    dist_n: list[int],
    pinfo: PoliceCorridorInfo,
) -> tuple[bool, int | None]:
    eb_list = [g_w.B[e][0][0] for e in pinfo.edges if g_w.B[e]]
    eb = min(eb_list) if eb_list else INF_TIME
    deadline = min(g_w.H, eb - POLICE_REACH_BUFFER_S)
    if deadline < 0:
        return False, None
    best_t = INF_TIME
    for e in pinfo.edges:
        tu = dist_n[g_w.tail[e]]
        tv = dist_n[g_w.head[e]]
        if tu < best_t:
            best_t = tu
        if tv < best_t:
            best_t = tv
    if best_t >= INF_TIME:
        return False, None
    return (best_t <= deadline), best_t


def _crew_corridor_reach_td(
    g_w: DynamicGraph,
    d_td_w: TimeDependentTravelTimes,
    staging_depots: list[int],
    cid: int,
) -> tuple[bool, int | None, int | None]:
    dist_n = _staging_node_arrivals_td(g_w, d_td_w, staging_depots)
    return _crew_corridor_reach_from_dist(g_w, dist_n, cid)


def _police_corridor_reach_td(
    g_w: DynamicGraph,
    d_td_w: TimeDependentTravelTimes,
    staging_depots: list[int],
    pinfo: PoliceCorridorInfo,
    *,
    setup_delay_s: int = 600,
) -> tuple[bool, int | None]:
    dist_n = _staging_node_arrivals_td(g_w, d_td_w, staging_depots)
    return _police_corridor_reach_from_dist(g_w, dist_n, pinfo)


def evaluate_four_policies_on_snapshot(
    snap: RealSnapshot,
    *,
    n_members: int = 25,
    setup_delay_s: int = 600,
    smoke_lead_s: int = 900,
    smoke_dist_m: float = 500.0,
    smoke_speed_factor: float = 0.50,
    spot_dist_range_m: tuple[float, float] = (500.0, 2000.0),
    base_seed: int = 2026000,
    eval_oos_members: int = 0,
) -> dict:
    """Run the full 25-member stochastic fire + CTM + smoke ensemble on a real snapshot and
    evaluate 5 policies (`E1_det_nominal`, `E2_sprint6_3speed`, `E3_cc95_ctm_smoke`,
    `E3_cc100_ctm_smoke`, `E4_siloed_human`) across all `n_members` physical worlds
    (plus optional held-out out-of-sample worlds if `eval_oos_members > 0`)."""
    t0_snap = time.perf_counter()
    sh_set = set(snap.task.shelters)
    cfg = FleetConfig(
        F=2, C_van=8, K=2, shelter_constrained=True,
        priority_mode="trapped_equity_first", dispatcher="milp",
        ilp_time_cap_s=3.0, crew_reachability_filter=True,
    )

    # 1. Fixed nominal corridor partition (G3r_1000m) + static 4x BPR + Police corridors
    snap_sev, cres_sev = build_snapshot_congestion(snap, stress_level="severe")
    g_free_raw = snap.graph
    prot = set(snap.task.villages) | sh_set | set(snap.staging_depots)
    crew_tn_nom = compute_crew_node_arrivals(g_free_raw, snap.staging_depots)
    g_free_c, _ = build_corridors_g3_reach_aware(g_free_raw, 1000.0, crew_tn_nom, CREW_REACH_BUFFER_S, prot)
    snap_c = clone_snapshot_with_graph(snap, g_free_c)

    g_sev_c = attach_fixed_corridor_partition(snap_sev.graph, g_free_c)
    snap_sev_c = clone_snapshot_with_graph(snap_sev, g_sev_c)
    pcorrs = build_police_corridors(
        g_sev_c, cres_sev.D_free, cres_sev.edge_loads, snap.staging_depots, g_approach=g_free_c,
    )
    adm_pids_ranked = [
        pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
        if p.admissible
    ]

    # 2. Build base hydrodynamic CTM network & nominal CTM + smoke profile
    ctm_net_nom, ctm_nom_res = build_snapshot_ctm(
        snap_c, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s,
    )
    anchor_wind, worlds = generate_fire_ensemble(
        snap_c, n_members=n_members, base_seed=base_seed,
        spot_dist_range_m=spot_dist_range_m,
        smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
        smoke_speed_factor=smoke_speed_factor,
    )

    # Precompute baseline (unmitigated) CTM + smoke travel times & escape oracles for all 25 worlds
    world_ctm_base: list[CTMSimulationResult] = []
    world_dtd_base: list[TimeDependentTravelTimes] = []
    world_oracles_base: list[EscapeOracleTD] = []
    vpop = {v: vm.pop_total for v, vm in snap.village_meta.items()}

    for w in worlds:
        # Update cell fire blocks from realized world w (reusing contracted topology!)
        w_cells = []
        gm = w.graph
        for c in ctm_net_nom.cells:
            fb_w = min((gm.B[e][0][0] if gm.B[e] else INF_TIME) for e in c.edges)
            w_cells.append(
                type(c)(
                    cell_id=c.cell_id, edges=c.edges, start_node=c.start_node, end_node=c.end_node,
                    length_m=c.length_m, eff_length_m=c.eff_length_m, v_free_ms=c.v_free_ms,
                    w_back_ms=c.w_back_ms, q_cap_vps=c.q_cap_vps, n_jam=c.n_jam,
                    road_class=c.road_class, fire_block_s=fb_w, is_sink=c.is_sink,
                )
            )
        w_net = CTMNetwork(
            cells=w_cells, edge_to_cell=ctm_net_nom.edge_to_cell,
            origin_cell_demand=ctm_net_nom.origin_cell_demand,
            origin_cell_fire_s={
                cid: min((gm.VBlock[u][0][0] if gm.VBlock[u] else INF_TIME) for u in (c.start_node,))
                for cid, c in enumerate(w_cells) if cid in ctm_net_nom.origin_cell_demand
            },
            adj_out=ctm_net_nom.adj_out, adj_in=ctm_net_nom.adj_in,
            dt_s=ctm_net_nom.dt_s, H=ctm_net_nom.H,
            total_demand_vehicles=ctm_net_nom.total_demand_vehicles,
        )
        c_res = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s)
        d_sm = c_res.d_td.apply_smoke_slowdown(w.smoke_start_by_edge, speed_factor=smoke_speed_factor)
        world_ctm_base.append(c_res)
        world_dtd_base.append(d_sm)
        world_oracles_base.append(EscapeOracleTD(gm, sh_set, d_sm))

    # ------------------------------------------------------------------
    # Plan Policy E1: Deterministic Nominal (1.0x, static BPR 4x, Exact MILP, no PNR)
    # Also defines the EXACT shared threatened village target pool across ALL 5 policies!
    # ------------------------------------------------------------------
    e1_pids = adm_pids_ranked[:2]
    g_e1_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e1_pids) if e1_pids else g_sev_c
    snap_e1_pol = clone_snapshot_with_graph(snap_sev_c, g_e1_pol)
    hg_e1 = solve_p3_parametric(g_e1_pol, snap.task, k=2, max_delta=3600)
    ctx_e1 = FleetContext(snap_e1_pol, g_e1_pol, hg_e1, cfg)
    threatened_pool = list(ctx_e1.threatened_villages)
    default_starts = [snap.staging_depots[f % len(snap.staging_depots)] for f in range(cfg.F)]
    sched_e1 = select_synergy(ctx_e1)
    e1_holds = dict(sched_e1.budget_holds_s)

    # Build nominal unmitigated CTM+smoke baseline schedule on exact same threatened_pool for gain check
    nom_smoke_map = compute_smoke_ring_start_by_edge(
        g_free_c, anchor_wind["wx"], anchor_wind["wy"],
        smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
    )
    d_td_nom_smoke = ctm_nom_res.d_td.apply_smoke_slowdown(nom_smoke_map, speed_factor=smoke_speed_factor)
    base_unmit_sched = solve_fleet_schedule_td(
        snap_c, g_free_c, d_td_nom_smoke, cfg,
        start_nodes=default_starts, target_villages=threatened_pool,
    )
    unmit_res_per_world = [
        verify_trips_on_td_world(
            worlds[m].graph, world_dtd_base[m], base_unmit_sched.trips, sh_set, snap.task.tau_load,
            escape_oracle_true=world_oracles_base[m],
        )["completed_residents"]
        for m in range(n_members)
    ]

    # ------------------------------------------------------------------
    # Plan Policy E2: Sprint 6 3-Speed Robust (1.0x/1.5x/2.0x, static BPR 4x, static PNR, no spotting/smoke)
    # ------------------------------------------------------------------
    snap_2x = scale_snapshot_fire_speed(snap_sev_c, 2.0)
    g_2x_c = attach_fixed_corridor_partition(snap_2x.graph, g_free_c)
    cr_2x = compute_crew_reachability(g_2x_c, snap.staging_depots)
    adm_c_2x = {cid for cid, info in cr_2x.items() if info.get("reachable_with_buffer")}
    e2_pids = [
        pid for pid in adm_pids_ranked
        if all((not g_2x_c.B[e] or g_2x_c.B[e][0][0] >= (pcorrs[pid].police_travel_s or 0) + POLICE_REACH_BUFFER_S) for e in pcorrs[pid].edges)
    ][:2]
    g_e2_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e2_pids) if e2_pids else g_sev_c
    hg_e2 = solve_p3_parametric(g_e2_pol, snap.task, k=2, max_delta=3600)
    e2_imp: dict[int, float] = {}
    for v in threatened_pool:
        dem_v = float(snap.village_meta[v].demand_residents)
        for h in hg_e2.hyperedges_by_village.get(v, ()):
            for c in h.corridors:
                if c in adm_c_2x:
                    e2_imp[c] = e2_imp.get(c, 0.0) + dem_v
    e2_holds = {c: 3600 for c in sorted(e2_imp, key=lambda c: (-e2_imp[c], c))[:2]}
    g_e2_def = g_e2_pol.apply_defense(e2_holds) if e2_holds else g_e2_pol
    # Exact Sprint 6 3-Speed Robust (1.0x/1.5x/2.0x) envelope: accel_alpha=2.0, NO early_shift spotting buffer, NO smoke, NO CTM!
    g_env_s6 = build_conservative_escape_graph(g_e2_pol, accel_alpha=2.0, early_shift_s=0, t_now=0)
    d_td_s6_static = TimeDependentTravelTimes(D_base=list(g_e2_pol.D), H=g_e2_pol.H)
    oracle_s6 = EscapeOracleTD(g_env_s6, sh_set, d_td_s6_static)
    e2_hubs = select_green_ensemble_hubs(snap_sev_c, g_env_s6, d_td_s6_static, n_vans=cfg.F)
    sched_e2 = solve_fleet_schedule_td(
        snap_sev_c, g_e2_def, TimeDependentTravelTimes(D_base=list(g_e2_def.D), H=g_e2_def.H), cfg,
        trapped_villages={v for v in threatened_pool if not hg_e2.baseline_vdep.get(v)},
        escape_oracle=oracle_s6, max_entrapment_exposure_s=0,
        start_nodes=e2_hubs, target_villages=threatened_pool,
    )

    # ------------------------------------------------------------------
    # Plan Policies E3_cc95 & E3_cc100: Ensemble Chance-Constrained + Dynamic CTM + Smoke-Aware PNR
    # ------------------------------------------------------------------
    g_env_95, d_td_env_95 = build_ensemble_quantile_escape_envelope(
        worlds, world_dtd_base, quantile_rank_from_worst=1, base_graph_template=g_free_c,
    )
    g_env_100, d_td_env_100 = build_ensemble_quantile_escape_envelope(
        worlds, world_dtd_base, quantile_rank_from_worst=0, base_graph_template=g_free_c,
    )
    oracle_e3_95 = EscapeOracleTD(g_env_95, sh_set, d_td_env_95)
    oracle_e3_100 = EscapeOracleTD(g_env_100, sh_set, d_td_env_100)

    # Green Pre-Staging hubs safe in 100% of ensemble worlds under smoke + CTM + spotting
    e3_hubs = select_green_ensemble_hubs(snap_c, g_env_100, d_td_env_100, n_vans=cfg.F)

    # Precompute single-pass staging arrivals per world (reused across all Police & Forest screens!)
    world_dist_base = [
        _staging_node_arrivals_td(worlds[m].graph, world_dtd_base[m], snap.staging_depots)
        for m in range(n_members)
    ]

    # Chance-constrained Police corridor screening (>= 96% = 24/25 worlds reachable with buffer)
    e3_pids: list[int] = []
    for pid in adm_pids_ranked[:8]:
        pinfo = pcorrs[pid]
        ok_cnt = sum(
            1 for m in range(n_members)
            if _police_corridor_reach_from_dist(worlds[m].graph, world_dist_base[m], pinfo)[0]
        )
        if ok_cnt >= n_members - 1:
            e3_pids.append(pid)
            if len(e3_pids) >= 2:
                break

    # Run nominal CTM + smoke with E3's selected Police corridors at setup_delay_s
    _, ctm_e3_nom = build_snapshot_ctm(
        snap_c, police_corridors=pcorrs, active_police_pids=e3_pids,
        setup_delay_s=setup_delay_s, ctm_net=ctm_net_nom,
    )
    d_td_e3_nom = ctm_e3_nom.d_td.apply_smoke_slowdown(nom_smoke_map, speed_factor=smoke_speed_factor)

    # Chance-constrained Forest corridor selection: screen top candidate corridors from P3 on nominal
    # for >= 96% (cc95) / 100% (cc100) ensemble crew reachability across all 25 CTM+smoke worlds!
    hg_nom_free = solve_p3_parametric(g_free_c, snap.task, k=2, max_delta=3600)
    cand_cids: list[int] = []
    seen_c: set[int] = set()
    for v in threatened_pool:
        for h in hg_nom_free.hyperedges_by_village.get(v, ()):
            for c in h.corridors:
                if c not in seen_c:
                    seen_c.add(c)
                    cand_cids.append(c)
    cid_impact: dict[int, float] = {}
    for v in threatened_pool:
        dem_v = float(snap.village_meta[v].demand_residents)
        for h in hg_nom_free.hyperedges_by_village.get(v, ()):
            for c in h.corridors:
                cid_impact[c] = cid_impact.get(c, 0.0) + dem_v
    top_cids = sorted(cand_cids, key=lambda c: (-cid_impact.get(c, 0.0), c))[:24]

    e3_holds_95: dict[int, int] = {}
    e3_holds_100: dict[int, int] = {}
    for c in top_cids:
        ok_cnt = sum(
            1 for m in range(n_members)
            if _crew_corridor_reach_from_dist(worlds[m].graph, world_dist_base[m], c)[0]
        )
        if ok_cnt >= n_members - 1 and len(e3_holds_95) < 2:
            e3_holds_95[c] = 3600
        if ok_cnt == n_members and len(e3_holds_100) < 2:
            e3_holds_100[c] = 3600
        if len(e3_holds_95) >= 2 and len(e3_holds_100) >= 2:
            break

    # Route & PNR-certify E3 directly on the pointwise quantile FIFO envelopes:
    # - E3_cc95 plans on (g_env_95 + holds_95, d_env_95) with unheld PNR oracle_e3_95
    # - E3_cc100 plans on (g_env_100 + holds_100, d_env_100) with unheld PNR oracle_e3_100
    # By FIFO envelope dominance, any schedule feasible on (g_env_100_def, d_env_100) achieves
    # exact 100% calibration zero-entrapment while preserving unheld PNR abort safety.
    g_env_95_def = g_env_95.apply_defense(e3_holds_95) if e3_holds_95 else g_env_95
    g_env_100_def = g_env_100.apply_defense(e3_holds_100) if e3_holds_100 else g_env_100
    rt_e3_base = eval_td_round_trip_all_villages(g_env_100, snap.task, d_td_env_100)
    tr_e3 = {v for v in threatened_pool if not rt_e3_base.get(v)}
    e3_hubs_95 = select_green_ensemble_hubs(snap_c, g_env_95, d_td_env_95, n_vans=cfg.F)

    sched_e3_95 = solve_fleet_schedule_td(
        snap_c, g_env_95_def, d_td_env_95, cfg,
        trapped_villages=tr_e3, escape_oracle=oracle_e3_95,
        max_entrapment_exposure_s=0, start_nodes=e3_hubs_95, target_villages=threatened_pool,
    )
    sched_e3_100 = solve_fleet_schedule_td(
        snap_c, g_env_100_def, d_td_env_100, cfg,
        trapped_villages=tr_e3, escape_oracle=oracle_e3_100,
        max_entrapment_exposure_s=0, start_nodes=e3_hubs, target_villages=threatened_pool,
    )

    # ------------------------------------------------------------------
    # Plan Policy E4: Siloed Human Baselines (H1 fire-head corridors + H_POL highest-volume + greedy vans)
    # ------------------------------------------------------------------
    e4_pids = adm_pids_ranked[:2]
    fx, fy = snap.fire_head_xy if snap.fire_head_xy else (0.0, 0.0)
    c_h1 = sorted(
        g_free_c.defendable_corridor_ids(),
        key=lambda c: (
            math.hypot(
                float(np.mean([g_free_c.node_xy[g_free_c.tail[e]][0] for e in g_free_c.corridors[c].edges])) - fx,
                float(np.mean([g_free_c.node_xy[g_free_c.tail[e]][1] for e in g_free_c.corridors[c].edges])) - fy,
            ),
            c,
        ),
    )[:2]
    e4_holds = {c: 3600 for c in c_h1}
    g_e4_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e4_pids) if e4_pids else g_sev_c
    g_e4_def = g_e4_pol.apply_defense(e4_holds) if e4_holds else g_e4_pol
    cfg_e4 = FleetConfig(F=2, C_van=8, K=2, shelter_constrained=True, priority_mode="throughput_first")
    sched_e4 = solve_fleet_schedule_td(
        snap_sev_c, g_e4_def, TimeDependentTravelTimes(D_base=list(g_e4_def.D), H=g_e4_def.H), cfg_e4,
        start_nodes=default_starts, target_villages=threatened_pool,
    )

    # ------------------------------------------------------------------
    # Physical Evaluation of All 5 Policies Across All 25 Realized Worlds
    # ------------------------------------------------------------------
    policies = {
        "E1_det_nominal": {"holds": e1_holds, "pids": e1_pids, "trips": sched_e1.trips, "planned_res": sched_e1.residents_transported},
        "E2_sprint6_3speed": {"holds": e2_holds, "pids": e2_pids, "trips": sched_e2.trips, "planned_res": sched_e2.residents_transported},
        "E3_cc95_ctm_smoke": {"holds": e3_holds_95, "pids": e3_pids, "trips": sched_e3_95.trips, "planned_res": sched_e3_95.residents_transported},
        "E3_cc100_ctm_smoke": {"holds": e3_holds_100, "pids": e3_pids, "trips": sched_e3_100.trips, "planned_res": sched_e3_100.residents_transported},
        "E4_siloed_human": {"holds": e4_holds, "pids": e4_pids, "trips": sched_e4.trips, "planned_res": sched_e4.residents_transported},
    }

    def _eval_policies_on_world_set(
        w_list: list[EnsembleWorld],
        w_dtds: list[TimeDependentTravelTimes],
        w_unmit_res: list[int],
        w_dists: list[list[int]] | None = None,
        w_oracles: list[EscapeOracleTD] | None = None,
    ) -> dict[str, dict]:
        # Cache Police-modified (dtd, dist_n, escape_oracle) per (world_idx, active_pids_tuple)
        n_w = len(w_list)
        base_dists = w_dists if w_dists is not None else [
            _staging_node_arrivals_td(w_list[m].graph, w_dtds[m], snap.staging_depots) for m in range(n_w)
        ]
        base_oracles = w_oracles if w_oracles is not None else [
            EscapeOracleTD(w_list[m].graph, sh_set, w_dtds[m]) for m in range(n_w)
        ]
        pol_cache: dict[tuple[int, tuple[int, ...]], tuple[TimeDependentTravelTimes, list[int], EscapeOracleTD]] = {}
        out_p: dict[str, dict] = {}

        for pname, pspec in policies.items():
            holds = pspec["holds"]
            pids = pspec["pids"]
            trips = pspec["trips"]
            world_rows = []

            for m in range(n_w):
                wm = w_list[m]
                gm = wm.graph
                dtd_m_base = w_dtds[m]

                # 1. Check realized Police reachability & setup via precomputed dist table
                surv_pids = tuple(
                    pid for pid in pids
                    if _police_corridor_reach_from_dist(gm, base_dists[m], pcorrs[pid])[0]
                )
                if not surv_pids:
                    dtd_real = dtd_m_base
                    dist_real = base_dists[m]
                    esc_or = base_oracles[m]
                else:
                    ckey = (m, surv_pids)
                    if ckey not in pol_cache:
                        w_cells = [
                            type(c)(
                                cell_id=c.cell_id, edges=c.edges, start_node=c.start_node, end_node=c.end_node,
                                length_m=c.length_m, eff_length_m=c.eff_length_m, v_free_ms=c.v_free_ms,
                                w_back_ms=c.w_back_ms, q_cap_vps=c.q_cap_vps, n_jam=c.n_jam,
                                road_class=c.road_class,
                                fire_block_s=min((gm.B[e][0][0] if gm.B[e] else INF_TIME) for e in c.edges),
                                is_sink=c.is_sink,
                            )
                            for c in ctm_net_nom.cells
                        ]
                        w_net = CTMNetwork(
                            cells=w_cells, edge_to_cell=ctm_net_nom.edge_to_cell,
                            origin_cell_demand=ctm_net_nom.origin_cell_demand,
                            origin_cell_fire_s={}, adj_out=ctm_net_nom.adj_out, adj_in=ctm_net_nom.adj_in,
                            dt_s=ctm_net_nom.dt_s, H=ctm_net_nom.H,
                            total_demand_vehicles=ctm_net_nom.total_demand_vehicles,
                        )
                        cres_p = run_ctm_simulation(
                            gm, w_net, police_corridors=pcorrs,
                            active_police_pids=list(surv_pids), setup_delay_s=setup_delay_s,
                        )
                        dtd_p = cres_p.d_td.apply_smoke_slowdown(
                            wm.smoke_start_by_edge, speed_factor=smoke_speed_factor,
                        )
                        dist_p = _staging_node_arrivals_td(gm, dtd_p, snap.staging_depots)
                        or_p = EscapeOracleTD(gm, sh_set, dtd_p)
                        pol_cache[ckey] = (dtd_p, dist_p, or_p)
                    dtd_real, dist_real, esc_or = pol_cache[ckey]

                # 2. Check realized Forest Service crew reachability on CTM+smoke world
                surv_holds: dict[int, int] = {}
                for cid, dh in holds.items():
                    ok_c, _, _ = _crew_corridor_reach_from_dist(gm, dist_real, cid)
                    if ok_c:
                        surv_holds[cid] = dh
                all_crews_ok = (len(surv_holds) == len(holds)) and (len(surv_pids) == len(pids))
                g_real = gm.apply_defense(surv_holds) if surv_holds else gm

                # 3. Physically simulate planned van trips on (g_real, dtd_real)
                sim = verify_trips_on_td_world(
                    g_real, dtd_real, trips, sh_set, snap.task.tau_load, escape_oracle_true=esc_or,
                )
                world_rows.append({
                    "member_id": m,
                    "all_crews_reachable": all_crews_ok,
                    "surv_holds": len(surv_holds),
                    "surv_police": len(surv_pids),
                    "completed_residents": sim["completed_residents"],
                    "completed_trips": sim["completed_trips"],
                    "planned_trips": sim["planned_trips"],
                    "safe_aborts": sim["safe_aborts"],
                    "entrapments": sim["entrapments"],
                    "zero_entrapment": sim["zero_entrapment"],
                    "gain_vs_unmitigated": sim["completed_residents"] - w_unmit_res[m],
                })

            n_ze = sum(1 for r in world_rows if r["zero_entrapment"])
            n_crew_ok = sum(1 for r in world_rows if r["all_crews_reachable"])
            n_nonneg_gain = sum(1 for r in world_rows if r["all_crews_reachable"] and r["gain_vs_unmitigated"] >= 0)
            n_pos_gain = sum(1 for r in world_rows if r["all_crews_reachable"] and r["gain_vs_unmitigated"] > 0)
            tot_ent = sum(r["entrapments"] for r in world_rows)
            tot_trips_sim = sum(r["planned_trips"] for r in world_rows)
            tot_aborts = sum(r["safe_aborts"] for r in world_rows)
            res_vals = [r["completed_residents"] for r in world_rows]
            ze_p, ze_lo, ze_hi = wilson_ci95(n_ze, n_w)
            cr_p, cr_lo, cr_hi = wilson_ci95(n_crew_ok, n_w)

            out_p[pname] = {
                "planned_residents": pspec["planned_res"],
                "planned_trips": len(trips),
                "assigned_forest_holds": {str(k): v for k, v in holds.items()},
                "assigned_police_pids": list(pids),
                "worlds_evaluated": n_w,
                "zero_entrapment_worlds": n_ze,
                "zero_entrapment_rate": ze_p,
                "zero_entrapment_ci95": [ze_lo, ze_hi],
                "total_entrapments": tot_ent,
                "total_trips_simulated": tot_trips_sim,
                "total_safe_aborts": tot_aborts,
                "crew_reachable_worlds": n_crew_ok,
                "crew_reachable_rate": cr_p,
                "crew_reachable_ci95": [cr_lo, cr_hi],
                "plan_nonneg_gain_worlds": n_nonneg_gain,
                "plan_positive_gain_worlds": n_pos_gain,
                "realized_residents_mean": round(float(np.mean(res_vals)), 2) if res_vals else 0.0,
                "realized_residents_median": round(float(np.median(res_vals)), 2) if res_vals else 0.0,
                "realized_residents_p10": round(float(np.percentile(res_vals, 10)), 2) if res_vals else 0.0,
                "realized_residents_min": int(min(res_vals)) if res_vals else 0,
                "realized_residents_max": int(max(res_vals)) if res_vals else 0,
            }
        return out_p

    in_sample_results = _eval_policies_on_world_set(
        worlds, world_dtd_base, unmit_res_per_world,
        w_dists=world_dist_base, w_oracles=world_oracles_base,
    )

    # Optional out-of-sample generalization evaluation on fresh independent RNG seeds!
    oos_results = None
    if eval_oos_members > 0:
        _, oos_worlds = generate_fire_ensemble(
            snap_c, n_members=eval_oos_members, base_seed=base_seed + 999983,
            spot_dist_range_m=spot_dist_range_m,
            smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
            smoke_speed_factor=smoke_speed_factor,
        )
        oos_dtds = []
        oos_unmit = []
        for ow in oos_worlds:
            gm = ow.graph
            w_cells = [
                type(c)(
                    cell_id=c.cell_id, edges=c.edges, start_node=c.start_node, end_node=c.end_node,
                    length_m=c.length_m, eff_length_m=c.eff_length_m, v_free_ms=c.v_free_ms,
                    w_back_ms=c.w_back_ms, q_cap_vps=c.q_cap_vps, n_jam=c.n_jam,
                    road_class=c.road_class,
                    fire_block_s=min((gm.B[e][0][0] if gm.B[e] else INF_TIME) for e in c.edges),
                    is_sink=c.is_sink,
                )
                for c in ctm_net_nom.cells
            ]
            w_net = CTMNetwork(
                cells=w_cells, edge_to_cell=ctm_net_nom.edge_to_cell,
                origin_cell_demand=ctm_net_nom.origin_cell_demand,
                origin_cell_fire_s={}, adj_out=ctm_net_nom.adj_out, adj_in=ctm_net_nom.adj_in,
                dt_s=ctm_net_nom.dt_s, H=ctm_net_nom.H,
                total_demand_vehicles=ctm_net_nom.total_demand_vehicles,
            )
            cr = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s)
            dsm = cr.d_td.apply_smoke_slowdown(ow.smoke_start_by_edge, speed_factor=smoke_speed_factor)
            oos_dtds.append(dsm)
            oos_unmit.append(
                verify_trips_on_td_world(gm, dsm, base_unmit_sched.trips, sh_set, snap.task.tau_load)["completed_residents"]
            )
        oos_results = _eval_policies_on_world_set(oos_worlds, oos_dtds, oos_unmit)

    return {
        "snapshot_id": snap.snapshot_id,
        "event": snap.event,
        "issue_label": snap.issue_label,
        "anchor_wind": anchor_wind,
        "n_members": n_members,
        "setup_delay_s": setup_delay_s,
        "smoke_lead_s": smoke_lead_s,
        "smoke_dist_m": smoke_dist_m,
        "smoke_speed_factor": smoke_speed_factor,
        "spot_dist_range_m": list(spot_dist_range_m),
        "ensemble_stats": {
            "wind_mult_min": min(w.spec.wind_speed_mult for w in worlds),
            "wind_mult_median": round(float(np.median([w.spec.wind_speed_mult for w in worlds])), 3),
            "wind_mult_max": max(w.spec.wind_speed_mult for w in worlds),
            "wind_shift_min_deg": min(w.spec.wind_shift_deg for w in worlds),
            "wind_shift_max_deg": max(w.spec.wind_shift_deg for w in worlds),
            "mean_edges_spotted_earlier": round(float(np.mean([w.n_edges_spotted_earlier for w in worlds])), 1),
            "mean_edges_in_smoke_ring": round(float(np.mean([w.n_edges_in_smoke_ring for w in worlds])), 1),
            "ctm_cells": ctm_nom_res.n_cells,
            "ctm_mass_err_max": max(r.max_mass_conservation_rel_err for r in world_ctm_base),
        },
        "e3_green_hubs": e3_hubs,
        "policies": in_sample_results,
        "oos_policies": oos_results,
        "wall_s": round(time.perf_counter() - t0_snap, 3),
    }
