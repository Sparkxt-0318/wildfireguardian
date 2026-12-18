#!/usr/bin/env python3
"""Experiment 10 — Phase 2, Step 1: Multi-Fire Expansion Across 5 Remaining Wildfires.

Runs the frozen 3-layer decoupled architecture (`src/hazard_interface.py` and
`src/dynamic_router.py`, zero parameter tuning on hold-out fires) across all 4
routing strategies (S1, S2, S3, S4) sequentially on:
  1. Palisades 2025 (CA, `data_exp9/palisades_2025/`, `vh = 4 m`, ACS 2020-2024)
  2. Eaton 2025 (CA, `data_exp9/eaton_2025/`, `vh = 4 m`, ACS 2020-2024 + M03)
  3. Uiseong-Andong & Yeongdeok 2025 (KR, 23,158 nodes / 43,826 edges, real HRSL+MOIS
     + exact KMA ASOS + GK-2A 2-min M03 — primary Gate G2 1-core scaling test)
  4. Uljin-Samcheok 2022 (KR, `data_exp9/uljin_samcheok_2022/`, `is_real_data = false`)
  5. Gangneung 2023 (KR, `data_exp9/gangneung_2023/`, `is_real_data = false`)

Also optionally exports supplementary Camp Fire 2018 Phase 2 metrics (civilian mean/p95
evacuation travel time, max single-artery share, and ENG rescue count) to
`results_exp10/camp_fire_2018_phase2_extra.json` without mutating Phase 1's committed
`results_exp10/camp_fire_2018/summary.json`.

All traffic, routing, passability, queue, travel-time, entrapment-exposure, and
assisted-rescue figures are strictly model outputs on reconstructed timing in
simulated scenarios.
"""
from __future__ import annotations

import os

# Enforce strict single-core execution for Gate (G2) runtime honesty
for _env in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[_env] = "1"

import argparse
import csv
import heapq
import importlib.util
import json
import math
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from pyproj import Transformer
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_pass4_v2 import (  # noqa: E402
    KOREA_ROADNAMES_PATH,
    KOREA_ROOT,
    KST,
    TO_LL5179,
    KoreaTerrainDEM,
    load_korea_dataset,
)
from scripts.run_exp6_pass4_v3 import (  # noqa: E402
    EXACT_KMA_STATIONS_LL,
    KoreaKMAWindV3,
)
from scripts.run_exp9_stage2_ca import (  # noqa: E402
    DEM_ROOT,
    FIRE_SPECS as CA_FIRE_SPECS,
    TO_LL11,
    TO_UTM11,
    WFGRL_ROOT,
    ERA5WindLookup,
    parse_utc,
)
from scripts.run_exp9_stage3a_uiseong import build_ref_corridor  # noqa: E402
from scripts.run_exp9_stage3bc_korea import (  # noqa: E402
    SPECS as KR_EXP9_SPECS,
    TO_5179,
    ERA5WindKST,
    build_graph_from_overpass_elements,
    load_firms_viirs_csv,
    parse_kst,
)
from src.ctm_traffic import (  # noqa: E402
    CTM_DT_S,
    TD_KNOT_STEP_S,
    TimeDependentTravelTimes,
    _scurve_departure_weights,
    enforce_fifo_knots,
    is_strictly_fifo_knots,
)
from src.data_loader import (  # noqa: E402
    DWELL_SHELTER_S,
    RealSnapshot,
    ShelterMeta,
    VillageMeta,
    load_camp_fire_snapshot,
    load_uiseong_andong_snapshot,
)
from src.dynamic_router import (  # noqa: E402
    AssistedRescueResult,
    DynamicEvacuationRouter,
    ExitCorridor,
    RouterConfig,
    StrategySimulationResult,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
)
from src.exp9_common import (  # noqa: E402
    DATA_EXP9,
    build_dynamic_graph_from_json,
    dem_elev_slope_ll,
    evaluate_corridor_td_travel,
    load_dem_npz,
    load_graph_json_any,
    nearest_node_xy,
    save_json,
    shortest_free_path,
    utc_now_iso,
)
from src.fleet import FleetConfig  # noqa: E402
from src.hazard_interface import (  # noqa: E402
    EXP8_CALIBRATED_SPOTTING_CFG,
    EdgeHazardState,
    HistoricalOracleAdapter,
    PASS4G4SpottingAdapter,
    count_monotonicity_violations,
)
from src.model import INF_TIME, DynamicGraph, RoundTripTask  # noqa: E402
from src.real_demographics_us import apply_census_overlay_to_snapshot  # noqa: E402
from src.satellite_uncertainty import GEO_R_PIX_M  # noqa: E402
from src.traffic_contraflow import POLICE_EMERGENCY_LANE_FACTOR  # noqa: E402

UTC = timezone.utc
PST = timezone(timedelta(hours=-8))
RESULTS_EXP10 = ROOT / "results_exp10"

# Read-only cache roots from earlier completed experiments
SAT_CACHE_ROOTS = (
    ROOT / "results_sat_ablation" / "sat_cache",
    Path("/Users/jp/.gemini/antigravity/brain/25191d7c-353b-4786-bf30-5d5cf958a008/scratch/wt-sat-ablation/results_sat_ablation/sat_cache"),
)
EXP9_RAW_ROOTS = (
    DATA_EXP9 / "raw",
    Path("/Users/jp/.gemini/antigravity/brain/f751f125-171e-48b0-a119-61fcc28d90bf/scratch/wt-exp9-real-data/data_exp9/raw"),
)

UISEONG_FIRE_BBOX = [128.50, 36.26, 129.48, 36.66]
EATON_FIRE_BBOX = [-118.20, 34.13, -118.00, 34.26]

MODEL_OUTPUT_DISCLAIMER = (
    "All traffic, routing, passability, queue, travel-time, entrapment-exposure, and "
    "assisted-rescue metrics reported here are strictly model outputs on reconstructed "
    "fire timing in simulated scenarios. They are not claims about real-world outcomes "
    "for real people."
)

# Frozen Exp 9 calibrated CTM scenario settings (NOT router tuning)
EXP9_SCENARIO_PARAMS: dict[str, dict[str, Any]] = {
    "palisades_2025": {"t_mob_s": 5400, "occupancy": 2.6, "vh_default_m": 4.0, "fuel_class": "chaparral_shrub"},
    "eaton_2025": {"t_mob_s": 5400, "occupancy": 2.6, "vh_default_m": 4.0, "fuel_class": "chaparral_shrub"},
    "uiseong_yeongdeok_2025": {"t_mob_s": 5400, "occupancy": 2.6, "vh_default_m": 15.0, "fuel_class": "korean_pinus_densiflora"},
    "uljin_samcheok_2022": {"t_mob_s": 3600, "occupancy": 1.8, "vh_default_m": 15.0, "fuel_class": "korean_pinus_densiflora"},
    "gangneung_2023": {"t_mob_s": 5400, "occupancy": 2.2, "vh_default_m": 15.0, "fuel_class": "korean_pinus_densiflora"},
}

ALL_FIVE_FIRES = (
    "palisades_2025",
    "eaton_2025",
    "uiseong_yeongdeok_2025",
    "uljin_samcheok_2022",
    "gangneung_2023",
)


def _load_sat_layers():
    path = ROOT / "results_sat_ablation" / "scripts" / "sat_layers.py"
    spec = importlib.util.spec_from_file_location("exp10_mf_sat_layers", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _find_sat_cache_dir(fire_key: str) -> Path | None:
    for root in SAT_CACHE_ROOTS:
        d = root / fire_key
        if d.exists():
            return d
    return None


def _find_exp9_raw_file(filename: str) -> Path:
    for root in EXP9_RAW_ROOTS:
        p = root / filename
        if p.exists() and p.stat().st_size > 1000:
            return p
    raise FileNotFoundError(f"Could not find cached Exp 9 raw file {filename!r} in {EXP9_RAW_ROOTS}")


# ---------------------------------------------------------------------------
# Frozen-Compatible Phase 2 Metric Helpers (Zero Changes to src/)
# ---------------------------------------------------------------------------

def make_frozen_router_config(*, t_mob_s: int, occupancy: float) -> RouterConfig:
    """Instantiate frozen Phase 1 RouterConfig (zero router parameter tuning)."""
    return RouterConfig(
        update_interval_s=300,
        dt_s=CTM_DT_S,
        knot_step_s=TD_KNOT_STEP_S,
        mobilization_horizon_s=int(t_mob_s),
        occupancy=float(occupancy),
        # All routing, dispersion, risk, avoid, ETA, hysteresis, and gate constants FROZEN at defaults:
        eps_prob=1.0e-6,
        alpha_disp=2.5,
        gamma_disp=2.0,
        lambda_risk_s=450.0,
        lambda_avoid_s=180.0,
        lambda_eta_s=300.0,
        eta_lookahead_s=1800.0,
        beta_corr=2.0,
        n_dispersion_batches=6,
        min_dwell_s=600,
        switch_threshold_frac=0.15,
        block_threshold=0.50,
        avoid_threshold=0.70,
        gate_prob_threshold=0.90,
        max_corridors=12,
        evac_clearance_horizon_s=7200,
    )


def compute_civilian_evac_travel_times(
    g: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    d_td_civ: TimeDependentTravelTimes,
    *,
    mobilization_horizon_s: int,
    dt_s: int = CTM_DT_S,
    knot_step_s: int = TD_KNOT_STEP_S,
) -> dict[str, Any]:
    """Compute demand-weighted civilian mean, p50, and p95 evacuation travel times (min).

    For every active departure knot (weighted by the exact logistic S-curve departure wave),
    finds the congested shortest path from every active origin to the nearest shelter under
    `d_td_civ` on unburned edges and integrates exact FIFO edge travel times forward in time.
    """
    H = g.H
    N = g.n_nodes
    E = g.n_edges
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}
    origins = sorted(o for o, d in origin_veh.items() if float(d) > 0.0 and o not in sh_set)
    if not origins or not sh_set:
        return {
            "mean_min": 0.0,
            "p50_min": 0.0,
            "p95_min": 0.0,
            "max_min": 0.0,
            "completed_demand_frac": 0.0,
            "unreached_demand_frac": 1.0,
            "n_samples": 0,
        }

    n_steps = max(1, H // dt_s)
    dep_w = _scurve_departure_weights(n_steps, dt_s, t_mob_s=int(mobilization_horizon_s))
    knot_weights: dict[int, float] = defaultdict(float)
    for step_idx, w in enumerate(dep_w):
        if w > 0.0:
            k_t = (step_idx * dt_s // knot_step_s) * knot_step_s
            knot_weights[min(k_t, H)] += float(w)

    active_knots = [(kt, kw) for kt, kw in sorted(knot_weights.items()) if kw > 1.0e-5]
    edge_b = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    node_vb = [g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME for u in range(N)]
    inc = g.inc
    tail = g.tail
    head = g.head

    durs_min: list[float] = []
    weights: list[float] = []
    tot_w = 0.0
    reached_w = 0.0

    for t_dep, w_k in active_knots:
        # 1 reverse multi-source Dijkstra using congested edge travel times at t_dep
        dist = [math.inf] * N
        nxt_e = [-1] * N
        pq: list[tuple[float, int]] = []
        for s in sh_set:
            if t_dep < node_vb[s]:
                dist[s] = 0.0
                heapq.heappush(pq, (0.0, s))
        while pq:
            d, u = heapq.heappop(pq)
            if d > dist[u] + 1.0e-12:
                continue
            for e in inc[u]:
                if t_dep >= edge_b[e]:
                    continue
                v = tail[e]
                if t_dep >= node_vb[v]:
                    continue
                nd = d + float(d_td_civ.travel_time(e, t_dep))
                if nd < dist[v]:
                    dist[v] = nd
                    nxt_e[v] = e
                    heapq.heappush(pq, (nd, v))

        for o in origins:
            w_ok = float(origin_veh[o]) * w_k
            tot_w += w_ok
            if nxt_e[o] < 0 or t_dep >= node_vb[o]:
                continue
            # Forward exact FIFO traversal along path
            cur = o
            cur_t = t_dep
            seen: set[int] = set()
            ok = True
            while cur not in sh_set:
                if cur in seen or nxt_e[cur] < 0:
                    ok = False
                    break
                seen.add(cur)
                e = nxt_e[cur]
                if cur_t >= edge_b[e] or cur_t > H:
                    ok = False
                    break
                cur_t = d_td_civ.arrival_time(e, min(cur_t, H))
                cur = head[e]
                if cur_t >= node_vb[cur] or cur_t > H:
                    ok = False
                    break
            if ok:
                durs_min.append((cur_t - t_dep) / 60.0)
                weights.append(w_ok)
                reached_w += w_ok

    if not durs_min:
        return {
            "mean_min": None,
            "p50_min": None,
            "p95_min": None,
            "max_min": None,
            "completed_demand_frac": 0.0,
            "unreached_demand_frac": 1.0,
            "n_samples": 0,
        }

    arr = np.asarray(durs_min, dtype=float)
    w_arr = np.asarray(weights, dtype=float)
    order = np.argsort(arr)
    arr_s = arr[order]
    w_s = w_arr[order]
    cdf = np.cumsum(w_s) / max(1.0e-12, float(np.sum(w_s)))
    p50 = float(arr_s[int(np.searchsorted(cdf, 0.50, side="left"))])
    p95 = float(arr_s[min(len(arr_s) - 1, int(np.searchsorted(cdf, 0.95, side="left")))])
    mean_v = float(np.sum(arr * w_arr) / max(1.0e-12, float(np.sum(w_arr))))

    return {
        "mean_min": round(mean_v, 2),
        "p50_min": round(p50, 2),
        "p95_min": round(p95, 2),
        "max_min": round(float(arr_s[-1]), 2),
        "completed_demand_frac": round(reached_w / max(1.0e-12, tot_w), 4),
        "unreached_demand_frac": round(max(0.0, tot_w - reached_w) / max(1.0e-12, tot_w), 4),
        "n_samples": int(len(durs_min)),
    }


def compute_dispersion_metrics(res: StrategySimulationResult) -> dict[str, Any]:
    """Compute max single-artery share (corridor dispersion index) and HHI from corridor shares."""
    shares = res.corridor_flow_shares or {}
    if not shares:
        return {
            "corridor_dispersion_index_max_share": None,
            "dominant_artery_name": None,
            "corridor_hhi": None,
            "effective_corridors_2_pow_H": round(2.0 ** float(res.corridor_entropy_bits), 3),
            "n_active_corridors": 0,
        }
    dom_name, max_sh = max(shares.items(), key=lambda kv: kv[1])
    hhi = sum(float(v) ** 2 for v in shares.values())
    return {
        "corridor_dispersion_index_max_share": round(float(max_sh), 4),
        "dominant_artery_name": str(dom_name),
        "corridor_hhi": round(float(hhi), 4),
        "effective_corridors_2_pow_H": round(2.0 ** float(res.corridor_entropy_bits), 3),
        "n_active_corridors": int(sum(1 for v in shares.values() if float(v) > 0.0)),
    }


def summarize_gate_behavior(
    res: StrategySimulationResult,
    *,
    t_mob_s: int,
) -> dict[str, Any]:
    """Summarize whether the 2-stage emergency-corridor gate activated, stayed off, or auto-released (and why)."""
    trace = res.gate_trace or []
    total_ticks = res.gate_pass_ticks + res.gate_fail_ticks
    if res.strategy != "S4" or total_ticks == 0:
        return {
            "status": "not_applicable",
            "peak_surge_activated_ticks": 0,
            "late_tail_activated_ticks": 0,
            "gate_pass_ticks": int(res.gate_pass_ticks),
            "gate_fail_ticks": int(res.gate_fail_ticks),
            "reservation_releases": int(res.reservation_releases),
            "min_clearance_prob_when_reserved": res.min_clearance_prob_when_reserved,
            "fallback_contraflow_active_ticks": int(res.fallback_contraflow_active_ticks),
            "fallback_thermal_emg_active_ticks": int(res.fallback_thermal_emg_active_ticks),
            "explanation": f"Strategy {res.strategy} does not use emergency corridor reservation.",
        }

    tot_dem = max(1.0, float(res.total_demand_vehicles))
    peak_ticks = [
        r for r in trace
        if float(r["t_s"]) <= 2.0 * float(t_mob_s) or float(r["remaining_demand_veh"]) >= 0.10 * tot_dem
    ]
    tail_ticks = [r for r in trace if r not in peak_ticks]
    peak_pass = [r for r in peak_ticks if r["gate_passed"]]
    tail_pass = [r for r in tail_ticks if r["gate_passed"]]
    all_pass = [r for r in trace if r["gate_passed"]]
    release_reasons = sorted({str(r["release_reason"]) for r in trace if r.get("released_previous") and r.get("release_reason")})
    reserved_names = sorted({str(r["reserved_corridor"]) for r in all_pass if r.get("reserved_corridor")})

    peak_p_vals = [float(r["clearance_prob"]) for r in peak_ticks]
    peak_v_vals = [int(r["viable_civ_corridors"]) for r in peak_ticks]

    if res.gate_pass_ticks == 0:
        status = "stayed_off"
        explanation = (
            f"Gate stayed OFF on all {total_ticks} ticks: remaining civilian clearance probability "
            f"stayed in [{min(peak_p_vals) if peak_p_vals else 0.0:.3f}, {max(peak_p_vals) if peak_p_vals else 0.0:.3f}] "
            f"(< 0.90) with {min(peak_v_vals) if peak_v_vals else 0}-{max(peak_v_vals) if peak_v_vals else 0} "
            f"viable civilian corridors; fell back to contraflow inbound ({res.fallback_contraflow_active_ticks} ticks) "
            f"and thermally CIV-blocked/VAN-passable corridors ({res.fallback_thermal_emg_active_ticks} ticks)."
        )
    elif res.reservation_releases > 0:
        status = "activated_and_auto_released"
        phase_str = (
            f"{len(peak_pass)}/{len(peak_ticks)} sampled peak-surge ticks and {len(tail_pass)}/{len(tail_ticks)} sampled late-tail ticks"
        )
        explanation = (
            f"Gate ACTIVATED on {res.gate_pass_ticks}/{total_ticks} ticks ({phase_str}; "
            f"corridors: {', '.join(reserved_names) or 'none'}; min P_clear={res.min_clearance_prob_when_reserved:.3f}) "
            f"and AUTO-RELEASED {res.reservation_releases} time(s) mid-fire ({'; '.join(release_reasons) or 'gate_threshold_drop'}); "
            f"fallback contraflow active {res.fallback_contraflow_active_ticks} ticks, thermal-only {res.fallback_thermal_emg_active_ticks} ticks."
        )
    else:
        status = "activated_sustained" if len(peak_pass) > 0 else "activated_late_tail_only"
        explanation = (
            f"Gate ACTIVATED on {res.gate_pass_ticks}/{total_ticks} ticks "
            f"({len(peak_pass)}/{len(peak_ticks)} sampled peak-surge, {len(tail_pass)}/{len(tail_ticks)} sampled late-tail; "
            f"corridors: {', '.join(reserved_names) or 'none'}; min P_clear={res.min_clearance_prob_when_reserved:.3f}) "
            f"with 0 mid-fire releases; peak-surge P_clear range "
            f"[{min(peak_p_vals) if peak_p_vals else 0.0:.3f}, {max(peak_p_vals) if peak_p_vals else 0.0:.3f}]; "
            f"fallback contraflow active {res.fallback_contraflow_active_ticks} ticks, thermal-only {res.fallback_thermal_emg_active_ticks} ticks."
        )

    return {
        "status": status,
        "peak_surge_activated_ticks": int(len(peak_pass)),
        "peak_surge_sampled_ticks": int(len(peak_ticks)),
        "late_tail_activated_ticks": int(len(tail_pass)),
        "late_tail_sampled_ticks": int(len(tail_ticks)),
        "gate_pass_ticks": int(res.gate_pass_ticks),
        "gate_fail_ticks": int(res.gate_fail_ticks),
        "reservation_releases": int(res.reservation_releases),
        "release_reasons": release_reasons,
        "reserved_corridors_used": reserved_names,
        "first_pass_t_s": float(all_pass[0]["t_s"]) if all_pass else None,
        "last_pass_t_s": float(all_pass[-1]["t_s"]) if all_pass else None,
        "min_clearance_prob_when_reserved": res.min_clearance_prob_when_reserved,
        "peak_surge_p_clear_min": round(min(peak_p_vals), 4) if peak_p_vals else None,
        "peak_surge_p_clear_max": round(max(peak_p_vals), 4) if peak_p_vals else None,
        "fallback_contraflow_active_ticks": int(res.fallback_contraflow_active_ticks),
        "fallback_thermal_emg_active_ticks": int(res.fallback_thermal_emg_active_ticks),
        "explanation": explanation,
        "gate_trace_sample": trace[:20],
    }


def build_eng_passable_graph_and_td(
    graph: DynamicGraph,
    hazard_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    d_td_civ: TimeDependentTravelTimes,
    d_td_van: TimeDependentTravelTimes,
    *,
    strategy: str,
    allow_thermal_eng_corridors: bool,
    block_threshold: float = 0.50,
) -> tuple[DynamicGraph, TimeDependentTravelTimes, int]:
    """Build ENG-passable DynamicGraph (`p_passable_eng >= 0.50`, `<= 12.5 kW/m^2`) and strictly FIFO `d_td_eng`.

    Preserves physical burnover caps (`graph.B`) and verifies 0 FIFO violations.
    """
    ts_sorted = sorted(float(t) for t in hazard_stream.keys())
    H = graph.H
    E = graph.n_edges
    new_B: list[list[tuple[int, int]]] = [[] for _ in range(E)]

    for e in range(E):
        base_b = graph.B[e][0][0] if graph.B[e] else INF_TIME
        hz_blk_t: int | None = None
        for t in ts_sorted:
            st = hazard_stream[t].get(e)
            if st is None:
                continue
            if allow_thermal_eng_corridors:
                is_blk = (st.p_passable_eng < block_threshold) and (not st.coarse_uncertainty_only) and st.telemetry_observed
            else:
                is_blk = (st.p_passable_civ < block_threshold) and (not st.coarse_uncertainty_only) and st.telemetry_observed
            if is_blk:
                hz_blk_t = int(round(t))
                break
        eff_b = base_b if hz_blk_t is None else min(base_b, hz_blk_t)
        if eff_b <= H:
            new_B[e] = [(eff_b, H)]

    g_eng = DynamicGraph.__new__(DynamicGraph)
    g_eng.H = graph.H
    g_eng.n_nodes = graph.n_nodes
    g_eng.tail = graph.tail
    g_eng.head = graph.head
    g_eng.D = graph.D
    g_eng.waitable = graph.waitable
    g_eng.forbidden = graph.forbidden
    g_eng.B = new_B
    g_eng.W = graph.W
    g_eng.VBlock = graph.VBlock
    g_eng.A = graph.A
    g_eng.AN = graph.AN
    g_eng.length_m = graph.length_m
    g_eng.reverse_edge = graph.reverse_edge
    g_eng.corridor_of_edge = graph.corridor_of_edge
    g_eng.corridors = graph.corridors
    g_eng.node_xy = graph.node_xy
    g_eng.edge_names = graph.edge_names
    g_eng.edge_classes = graph.edge_classes
    g_eng.source_ways = graph.source_ways
    g_eng.out = graph.out
    g_eng.inc = graph.inc
    g_eng.pred_edges = graph.pred_edges
    g_eng.succ_edges = graph.succ_edges

    if strategy != "S4":
        return g_eng, d_td_civ, 0

    # Under S4, ENG inherits VAN's emergency-priority profile AND unlocks thermally CIV-blocked / ENG-passable links
    knot_step = d_td_van.step_s
    n_knots = (H + knot_step - 1) // knot_step + 1
    profiles_eng: dict[int, list[int]] = {e: list(p) for e, p in d_td_van.profiles.items()}
    # Identify edges with thermal CIV-blocked / ENG-passable ticks
    therm_eng_edges: set[int] = set()
    for t in ts_sorted:
        for e, st in hazard_stream[t].items():
            if st.p_passable_civ < block_threshold and st.p_passable_eng >= block_threshold:
                therm_eng_edges.add(e)

    def _hz_at(t_s: float) -> Mapping[int, EdgeHazardState]:
        best_t = ts_sorted[0]
        for ts in ts_sorted:
            if ts <= t_s + 1.0e-6:
                best_t = ts
            else:
                break
        return hazard_stream[best_t]

    for e in sorted(therm_eng_edges):
        d0 = max(1, int(graph.D[e]))
        base_prof = profiles_eng.get(e, [d0] * n_knots)
        vals = list(base_prof)
        changed = False
        for k in range(n_knots):
            tk = float(min(H, k * knot_step))
            st = _hz_at(tk).get(e)
            if st is not None and st.p_passable_civ < block_threshold and st.p_passable_eng >= block_threshold:
                spd_e = max(0.25, st.effective_speed_factor("ENG"))
                ve = max(d0, int(round(d0 / spd_e)))
                if ve < vals[k]:
                    vals[k] = ve
                    changed = True
        if changed:
            profiles_eng[e] = enforce_fifo_knots(vals, knot_step, min_val=d0)

    d_td_eng = TimeDependentTravelTimes(D_base=list(graph.D), H=H, step_s=knot_step, profiles=profiles_eng)
    fifo_viol = sum(1 for prof in d_td_eng.profiles.values() if not is_strictly_fifo_knots(prof, knot_step))
    return g_eng, d_td_eng, fifo_viol


def _rescue_to_dict(r: AssistedRescueResult) -> dict[str, Any]:
    return {
        "residents_transported": int(r.residents_transported),
        "total_demand_residents": int(r.total_demand_residents),
        "trips_completed": int(r.trips_completed),
        "vulnerable_origins_served": int(r.vulnerable_origins_served),
        "total_origins_with_demand": int(r.total_origins_with_demand),
        "elderly_65_plus_covered": float(r.elderly_65_plus_covered),
        "disability_pop_covered": float(r.disability_pop_covered),
        "zero_veh_hh_covered": float(r.zero_veh_hh_covered),
        "mean_rescue_margin_s": float(r.mean_rescue_margin_s),
        "min_rescue_margin_s": r.min_rescue_margin_s,
        "entrapments": int(r.van_entrapments),
        "fleet_wall_s": float(r.fleet_wall_s),
    }


# ---------------------------------------------------------------------------
# Fire Dataset Loaders (Reusing Exp 9 Ground-Truth & Cached Inputs Read-Only)
# ---------------------------------------------------------------------------

def load_la_fire_bundle(fire_id: str) -> dict[str, Any]:
    """Load Palisades 2025 or Eaton 2025 graph, ACS 2020-2024 demographics, DEM, wind & fire inputs."""
    spec = CA_FIRE_SPECS[fire_id]
    sc = EXP9_SCENARIO_PARAMS[fire_id]
    fire_dir = WFGRL_ROOT / "fires" / fire_id
    graph_gz = WFGRL_ROOT / "scratch" / fire_id / "graph.json.gz"
    data_dir = DATA_EXP9 / fire_id

    raw_g = load_graph_json_any(graph_gz)
    demo = json.loads((data_dir / f"{fire_id}_demographics_mapped.json").read_text(encoding="utf-8"))
    mapping = demo["mapping_acs"]
    totals = mapping["totals"]
    po = mapping["per_origin"]

    comm_coords: dict[str, tuple[float, float, str]] = {}
    with open(fire_dir / "inputs/communities.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            comm_coords[r["comm_id"]] = (float(r["lon"]), float(r["lat"]), r.get("place", ""))

    raw_entries: list[dict[str, Any]] = []
    with open(fire_dir / "out/communities_entry.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cid = r["comm_id"]
            if cid not in comm_coords:
                continue
            lon, lat, place = comm_coords[cid]
            node_idx = int(r["node"])
            if 0 <= node_idx < len(raw_g["nodes"]):
                raw_entries.append({
                    "id": cid, "lon": lon, "lat": lat, "place": place,
                    "status": r["status"], "block_pop_2020": float(r["pop"]), "node_idx": node_idx,
                })

    t0_dt = parse_utc(spec["t0_utc"])
    sim_dt = parse_utc(spec["sim_start_utc"])
    offset_s = (sim_dt - t0_dt).total_seconds()
    H = int(spec["horizon_s"])
    cell_close_s: dict[int, int] = {}
    cb_rows: list[dict[str, Any]] = []
    with open(fire_dir / "out/cell_bounds.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cb_rows.append(r)
            cid = int(r["cell"])
            if r["E_s"]:
                sec = math.ceil(float(r["E_s"]) - offset_s)
                if sec <= H:
                    cell_close_s[cid] = max(0, sec)

    node_acs_pop: dict[int, float] = defaultdict(float)
    node_acs_r65: dict[int, float] = defaultdict(float)
    node_acs_dis: dict[int, float] = defaultdict(float)
    node_acs_zv: dict[int, float] = defaultdict(float)
    node_acs_dem: dict[int, int] = defaultdict(int)
    node_rep: dict[int, dict[str, Any]] = {}
    for e in raw_entries:
        nid = e["node_idx"]
        row = po.get(e["id"])
        if row is not None:
            node_acs_pop[nid] += float(row["pop_total"])
            node_acs_r65[nid] += float(row["elderly_65_plus"])
            node_acs_dis[nid] += float(row["disability_pop"])
            node_acs_zv[nid] += float(row["zero_vehicle_households"])
            node_acs_dem[nid] += int(row["demand_residents"])
        if nid not in node_rep:
            node_rep[nid] = e

    origin_nodes = sorted(node_rep.keys())
    _, _, node_xy, node_cell = build_dynamic_graph_from_json(raw_g, H=H, cell_close_s=cell_close_s)
    shelter_nodes: list[int] = []
    shelter_meta: dict[int, ShelterMeta] = {}
    for sname, slon, slat in spec["shelter_anchors_ll"]:
        sx, sy = TO_UTM11.transform(slon, slat)
        sn = nearest_node_xy(node_xy, (sx, sy))
        if sn in shelter_meta:
            continue
        bs = cell_close_s.get(node_cell[sn])
        shelter_nodes.append(sn)
        shelter_meta[sn] = ShelterMeta(
            node=sn, shelter_id=f"sh_{len(shelter_meta)}", name=sname, capacity=500,
            lonlat=TO_LL11.transform(*node_xy[sn]), xy=node_xy[sn], fire_arrival_s=bs,
        )
    safe_shelters = [
        sn for sn in shelter_nodes
        if shelter_meta[sn].fire_arrival_s is None or shelter_meta[sn].fire_arrival_s > DWELL_SHELTER_S
    ]
    g, _, node_xy, node_cell = build_dynamic_graph_from_json(
        raw_g, H=H, cell_close_s=cell_close_s, origin_nodes=origin_nodes, shelter_nodes=safe_shelters
    )

    village_meta: dict[int, VillageMeta] = {}
    vuln_by_node: dict[int, dict[str, float]] = {}
    vpop: dict[int, float] = {}
    for nid in origin_nodes:
        rep = node_rep[nid]
        bv = cell_close_s.get(node_cell[nid])
        xy = node_xy[nid]
        ll = TO_LL11.transform(*xy)
        r_pop = float(node_acs_pop[nid])
        r_r65 = float(node_acs_r65[nid])
        r_dem = max(2, min(60, int(node_acs_dem[nid]))) if r_pop > 0 else 0
        village_meta[nid] = VillageMeta(
            node=nid, place_id=f"n_{nid}", name=f"{rep['place']} [{nid}]", area=rep["place"],
            demand_residents=r_dem, pop_total=round(r_pop, 4), residents65=round(r_r65, 4),
            vulnerable=False, lonlat=(float(ll[0]), float(ll[1])), xy=xy, fire_arrival_s=bv,
        )
        vpop[nid] = r_pop
        vuln_by_node[nid] = {
            "elderly_65_plus": r_r65,
            "disability_pop": float(node_acs_dis[nid]),
            "zero_vehicle_households": float(node_acs_zv[nid]),
        }

    staging = safe_shelters[:2] if len(safe_shelters) >= 2 else safe_shelters
    task = RoundTripTask(depot=staging[0], villages=origin_nodes, tau_load=600, depot_ready_t=0, shelters=safe_shelters)
    snap = RealSnapshot(
        event=fire_id, snapshot_id=f"{fire_id}_t0", issue_label=spec["sim_start_utc"],
        data_source="osm_wfgrl_cell_bounds", graph=g, task=task,
        staging_depots=staging, staging_names={s: shelter_meta[s].name for s in staging},
        village_meta=village_meta, shelter_meta=shelter_meta,
        fire_head_xy=TO_UTM11.transform(*spec["center_ll"]),
        human_review_required=True,
        human_review_reason="Extreme Santa Ana wind-driven WUI run; reconstructed timing.",
    )

    # Named benchmark corridors
    corridor_paths: dict[str, list[int]] = {}
    for cname, (lon1, lat1), (lon2, lat2), prefs, _ in spec["corridor_anchors_ll"]:
        s_n = nearest_node_xy(node_xy, TO_UTM11.transform(lon1, lat1))
        d_n = nearest_node_xy(node_xy, TO_UTM11.transform(lon2, lat2))
        edges, _, _ = shortest_free_path(g, s_n, d_n, preferred_name_substrs=prefs, off_name_penalty=2.5)
        corridor_paths[cname] = edges

    # Real ERA5 wind + Copernicus DEM + VIIRS/cell_bounds/M03 fire detections
    era5_json = json.loads((data_dir / "era5_hourly.json").read_text(encoding="utf-8"))
    wind = ERA5WindLookup(era5_json)
    dem_tuple = load_dem_npz(DEM_ROOT / spec["dem_file"])

    def _dem_xy(x: float, y: float) -> tuple[float | None, float]:
        lo, la = TO_LL11.transform(x, y)
        return dem_elev_slope_ll(dem_tuple, lo, la)

    sim_epoch = sim_dt.timestamp()
    t0_epoch = t0_dt.timestamp()
    f_xy: list[tuple[float, float]] = []
    f_t_rel: list[float] = []
    f_rad: list[float] = []
    f_el: list[float] = []
    n_viirs = 0
    n_cb = 0
    n_pts = 0
    n_fdcc = 0
    n_l1_fdcm2 = 0

    with open(fire_dir / "inputs/detections.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            dt_u = parse_utc(r["acq_utc"]).timestamp()
            if sim_epoch - 6 * 3600 <= dt_u <= sim_epoch + H + 3600:
                lo, la = float(r["lon"]), float(r["lat"])
                x, y = TO_UTM11.transform(lo, la)
                el, _ = dem_elev_slope_ll(dem_tuple, lo, la)
                f_xy.append((x, y))
                f_t_rel.append(dt_u - sim_epoch)
                f_rad.append(187.5)
                f_el.append(el if el is not None else float("nan"))
                n_viirs += 1

    for r in cb_rows:
        if r["U_s"]:
            us = float(r["U_s"])
            t_u = t0_epoch + us
            if sim_epoch - 6 * 3600 <= t_u <= sim_epoch + H + 3600:
                cx, cy = float(r["cx"]), float(r["cy"])
                lo, la = TO_LL11.transform(cx, cy)
                el, _ = dem_elev_slope_ll(dem_tuple, lo, la)
                f_xy.append((cx, cy))
                f_t_rel.append(t_u - sim_epoch)
                f_rad.append(187.5)
                f_el.append(el if el is not None else float("nan"))
                n_cb += 1

    pts_csv = fire_dir / "inputs/points.csv"
    if pts_csv.exists():
        with open(pts_csv, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                tcol = r.get("t_utc") or r.get("time_utc") or ""
                if tcol and r.get("lon") and r.get("lat"):
                    try:
                        dt_u = parse_utc(tcol).timestamp()
                    except Exception:
                        continue
                    if sim_epoch - 3600 <= dt_u <= sim_epoch + H + 3600:
                        lo, la = float(r["lon"]), float(r["lat"])
                        x, y = TO_UTM11.transform(lo, la)
                        el, _ = dem_elev_slope_ll(dem_tuple, lo, la)
                        f_xy.append((x, y))
                        f_t_rel.append(dt_u - sim_epoch)
                        f_rad.append(100.0)
                        f_el.append(el if el is not None else float("nan"))
                        n_pts += 1

    # Add cached M03 [L1*+L2*] GOES-18 1-min FDCM2 + L2 moisture when present (Eaton 2025)
    sat = _load_sat_layers()
    l2_layer = None
    sat_dir = _find_sat_cache_dir(fire_id)
    if sat_dir is not None:
        p_fdcc = sat_dir / "base_goes18_fdcc.npz"
        if p_fdcc.exists():
            with np.load(p_fdcc) as d:
                glo, gla, gt, gmk = d["lon"], d["lat"], d["t_end_utc_s"], d["mask"]
            keep = np.isin(gmk, list(sat.KEEP_STD | sat.KEEP_LOW)) & (gt >= sim_epoch - 6 * 3600) & (gt <= sim_epoch + H + 3600)
            if np.any(keep):
                gx, gy = TO_UTM11.transform(glo[keep].astype(float), gla[keep].astype(float))
                for xi, yi, loi, lai, ti in zip(gx, gy, glo[keep], gla[keep], gt[keep]):
                    el, _ = dem_elev_slope_ll(dem_tuple, float(loi), float(lai))
                    f_xy.append((float(xi), float(yi)))
                    f_t_rel.append(float(ti) - sim_epoch)
                    f_rad.append(float(GEO_R_PIX_M))
                    f_el.append(el if el is not None else float("nan"))
                    n_fdcc += 1
        p_m2 = sat_dir / "l1_goes18_fdcm2_1min.npz"
        if p_m2.exists():
            with np.load(p_m2) as d:
                mlo, mla, mt, mmk = d["lon"], d["lat"], d["t_end_utc_s"], d["mask"]
            keep = np.isin(mmk, list(sat.KEEP_STD | sat.KEEP_LOW)) & (mt >= sim_epoch - 6 * 3600) & (mt <= sim_epoch + H + 3600)
            if np.any(keep):
                mx, my = TO_UTM11.transform(mlo[keep].astype(float), mla[keep].astype(float))
                for xi, yi, loi, lai, ti in zip(mx, my, mlo[keep], mla[keep], mt[keep]):
                    el, _ = dem_elev_slope_ll(dem_tuple, float(loi), float(lai))
                    f_xy.append((float(xi), float(yi)))
                    f_t_rel.append(float(ti) - sim_epoch)
                    f_rad.append(float(GEO_R_PIX_M))
                    f_el.append(el if el is not None else float("nan"))
                    n_l1_fdcm2 += 1
        if (sat_dir / "l2_era5_hourly.npz").exists():
            l2_layer = sat.L2MoistureLayer(sat_dir)

    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g, source_label=f"wfgrl_{fire_id}_cell_bounds_E_s", use_burnout=True
    )
    pass4_adapter = PASS4G4SpottingAdapter(
        fire_xy=np.asarray(f_xy, dtype=float) if f_xy else np.zeros((0, 2)),
        fire_t_s=np.asarray(f_t_rel, dtype=float),
        fire_radius_m=np.asarray(f_rad, dtype=float),
        fire_elev_m=np.asarray(f_el, dtype=float),
        wind_fn=lambda t_s: wind.at(sim_epoch + t_s, use_gust=True),
        dem=_dem_xy,
        l2_layer=l2_layer,
        xy_to_lonlat=lambda x, y: TO_LL11.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": float(sc["vh_default_m"])},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class=str(sc["fuel_class"]),
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(H),
    )

    return {
        "fire_id": fire_id,
        "display_name": spec["display_name"],
        "region": "CA",
        "snapshot_label": f"{spec['sim_start_utc']} (H = {H // 3600} h, vh = {sc['vh_default_m']} m)",
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "corridor_paths": corridor_paths,
        "oracle_adapter": oracle_adapter,
        "pass4_adapter": pass4_adapter,
        "t_mob_s": int(sc["t_mob_s"]),
        "occupancy": float(sc["occupancy"]),
        "vh_default_m": float(sc["vh_default_m"]),
        "demographics_overlay": {
            "is_real_data": True,
            "source": "US Census Bureau ACS 5-Year 2020-2024 + 2020 Decennial (Exp 9 cached overlay)",
            "file": f"data_exp9/{fire_id}/{fire_id}_demographics_mapped.json",
            "n_origins": len(origin_nodes),
            "n_shelters": len(safe_shelters),
            "pop_total": round(float(totals["pop_total"]), 2),
            "elderly_65_plus": round(float(totals["elderly_65_plus"]), 2),
            "disability_pop": round(float(totals["disability_pop"]), 2),
            "zero_vehicle_households": round(float(totals["zero_vehicle_households"]), 2),
            "occupied_households": round(float(totals["occupied_households"]), 2),
            "assisted_pickup_demand_residents": int(sum(vm.demand_residents for vm in village_meta.values())),
        },
        "fire_inputs_provenance": {
            "n_viirs_375m": n_viirs,
            "n_cell_bounds_U_s": n_cb,
            "n_agency_points": n_pts,
            "n_goes18_fdcc": n_fdcc,
            "n_l1_goes18_fdcm2_1min": n_l1_fdcm2,
            "l2_moisture_loaded": l2_layer is not None,
            "vh_default_m": float(sc["vh_default_m"]),
            "wind_source": f"data_exp9/{fire_id}/era5_hourly.json (ERA5 gusts)",
            "dem_source": str(DEM_ROOT / spec["dem_file"]),
        },
        "limitations": [
            "All traffic, routing, passability, queue, travel-time, entrapment-exposure, and rescue figures are model outputs on reconstructed timing in simulated scenarios.",
            f"Single-wave logistic departure (t_mob = {sc['t_mob_s']} s, occ = {sc['occupancy']}) does not represent delayed zone-by-zone WEA alert waves (e.g., Eaton west-of-Lake +719 min).",
            "ERA5 hourly reanalysis gusts are used where local RAWS station archives are absent; PeMS D7 historical 5-min CSVs remain logged in NEEDS.md.",
            "One-way traffic-fire coupling only (traffic congestion does not feed back onto fire spread).",
        ],
    }


def load_uiseong_fire_bundle() -> dict[str, Any]:
    """Load Uiseong-Andong & Yeongdeok 2025 (23,158 nodes / 43,826 edges, real HRSL+MOIS + KMA ASOS + GK-2A M03)."""
    sc = EXP9_SCENARIO_PARAMS["uiseong_yeongdeok_2025"]
    H = 8 * 3600
    snap = load_uiseong_andong_snapshot("2025-03-25T05:00:00Z", source="choi_raster", H=H, tau_load=600)
    g = snap.graph
    vpop = {nid: float(vm.pop_total) for nid, vm in snap.village_meta.items()}
    vuln_by_node = {
        nid: {
            "elderly_65_plus": float(vm.residents65),
            "disability_pop": 0.0,
            "zero_vehicle_households": 0.0,
        }
        for nid, vm in snap.village_meta.items()
    }

    rn = json.loads(KOREA_ROADNAMES_PATH.read_text(encoding="utf-8"))
    corr_specs = [
        ("SeosanYeongdeok_Exp30_EB", "30", "x", False),
        ("SeosanYeongdeok_Exp30_WB", "30", "x", True),
        ("Jungang_Exp55_NB", "55", "y", False),
        ("Jungang_Exp55_SB", "55", "y", True),
        ("National_Route5_NB", "5", "y", False),
        ("National_Route34_EB", "34", "x", False),
        ("National_Route28_WB", "28", "x", True),
    ]
    corridor_paths: dict[str, list[int]] = {}
    for cname, ref, axis, rev in corr_specs:
        edges, _, _ = build_ref_corridor(snap, rn, ref, axis, rev)
        corridor_paths[cname] = edges

    # Real fire_discs.json (VIIRS/AHI/MODIS) + M03 GK-2A 2-min L1* + L2* moisture + exact KMA ASOS + KoreaTerrainDEM
    sim_epoch = datetime(2025, 3, 25, 5, 0, tzinfo=UTC).timestamp()  # 14:00 KST
    kor = load_korea_dataset()
    kma = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)
    korea_dem = KoreaTerrainDEM()

    def _dem_xy(x: float, y: float) -> tuple[float | None, float]:
        lo, la = TO_LL5179.transform(x, y)
        return korea_dem.elev_and_slope_pct(lo, la)

    base_xy = kor["disc_xy"]
    base_t = kor["disc_t_s"]
    base_r = kor["disc_rad"]
    base_el = kor["disc_elev"]
    keep_w = (base_t >= sim_epoch - 6 * 3600) & (base_t <= sim_epoch + H + 3600)
    f_xy = base_xy[keep_w]
    f_t_rel = base_t[keep_w] - sim_epoch
    f_r = base_r[keep_w]
    f_el = base_el[keep_w]
    n_base_discs = int(len(f_t_rel))

    sat = _load_sat_layers()
    sat_dir = _find_sat_cache_dir("uiseong_2025")
    l2_layer = None
    n_gk2a_l1 = 0
    if sat_dir is not None:
        p_gk = sat_dir / "l1_gk2a_la_2min.npz"
        if p_gk.exists():
            alo, ala, atu, _ = sat.detect_l1_mir_tir_anomalies(
                p_gk, tz_offset_hours=9.0, inner_bbox=UISEONG_FIRE_BBOX
            )
            if len(atu) > 0:
                ax, ay = TO_5179.transform(alo, ala)
                l1_xy = np.column_stack([ax, ay]).astype(float)
                l1_t_rel = atu - sim_epoch
                keep_l1 = (l1_t_rel >= -6 * 3600) & (l1_t_rel <= H + 3600)
                if np.any(keep_l1):
                    l1_xy_k = l1_xy[keep_l1]
                    tree_el = cKDTree(base_xy)
                    _, idx_el = tree_el.query(l1_xy_k)
                    l1_el = base_el[idx_el]
                    f_xy = np.vstack([f_xy, l1_xy_k]) if len(f_xy) else l1_xy_k
                    f_t_rel = np.concatenate([f_t_rel, l1_t_rel[keep_l1]])
                    f_r = np.concatenate([f_r, np.full(int(np.sum(keep_l1)), 2000.0, dtype=float)])
                    f_el = np.concatenate([f_el, l1_el])
                    n_gk2a_l1 = int(np.sum(keep_l1))
        if (sat_dir / "l2_era5_hourly.npz").exists():
            l2_layer = sat.L2MoistureLayer(sat_dir)

    head_xy = snap.fire_head_xy or (float(np.mean([xy[0] for xy in g.node_xy])), float(np.mean([xy[1] for xy in g.node_xy])))

    def _kma_wind(t_s: float) -> tuple[float, float]:
        ws, wd, _ = kma.at(sim_epoch + t_s, head_xy, mode="gust")
        return ws, wd

    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g, source_label="choi_375m_toa_uiseong_1400kst", use_burnout=True
    )
    pass4_adapter = PASS4G4SpottingAdapter(
        fire_xy=f_xy,
        fire_t_s=f_t_rel,
        fire_radius_m=f_r,
        fire_elev_m=f_el,
        wind_fn=_kma_wind,
        dem=_dem_xy,
        l2_layer=l2_layer,
        xy_to_lonlat=lambda x, y: TO_LL5179.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": float(sc["vh_default_m"])},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class=str(sc["fuel_class"]),
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(H),
    )

    real_tot_pop = sum(vpop.values())
    real_tot_r65 = sum(float(vm.residents65) for vm in snap.village_meta.values())

    return {
        "fire_id": "uiseong_yeongdeok_2025",
        "display_name": "Uiseong-Andong & Yeongdeok 2025 (North Gyeongsang, KR)",
        "region": "KR",
        "snapshot_label": "2025-03-25 14:00 KST (Choi 375 m TOA, H = 8 h, vh = 15.0 m)",
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "corridor_paths": corridor_paths,
        "oracle_adapter": oracle_adapter,
        "pass4_adapter": pass4_adapter,
        "t_mob_s": int(sc["t_mob_s"]),
        "occupancy": float(sc["occupancy"]),
        "vh_default_m": float(sc["vh_default_m"]),
        "demographics_overlay": {
            "is_real_data": True,
            "source": "HRSL Voronoi 2 km + MOIS 65+ elderly counts (wildfireguardian-forecast, read-only)",
            "file": "data_exp9/uiseong_yeongdeok_2025/api_probes_and_vds_summary.json",
            "n_origins": len(snap.village_meta),
            "n_shelters": len(snap.task.shelters),
            "pop_total": round(float(real_tot_pop), 2),
            "elderly_65_plus": round(float(real_tot_r65), 2),
            "disability_pop": None,
            "zero_vehicle_households": None,
            "occupied_households": None,
            "assisted_pickup_demand_residents": int(sum(vm.demand_residents for vm in snap.village_meta.values())),
        },
        "fire_inputs_provenance": {
            "n_fire_discs_viirs_ahi_modis": n_base_discs,
            "n_l1_gk2a_2min_dedup_ready": n_gk2a_l1,
            "l2_moisture_loaded": l2_layer is not None,
            "vh_default_m": float(sc["vh_default_m"]),
            "wind_source": "Exact KMA ASOS stations 136/276/277/278 (gust)",
            "dem_source": "KoreaTerrainDEM (wildfireguardian-forecast)",
        },
        "limitations": [
            "All traffic, routing, passability, queue, travel-time, entrapment-exposure, and rescue figures are model outputs on reconstructed timing in simulated scenarios.",
            "Evaluated on Uiseong-Andong 23,158-node / 43,826-edge county road graph from 14:00 KST (H = 8 h); MOIS disability and zero-vehicle household columns remain null (not fabricated).",
            "Coarse 1-2 km AHI/MODIS and 2 km GK-2A footprints trigger last-exit protection and human review when afternoon polar VIIRS passes are absent.",
            "One-way traffic-fire coupling only; raw KEC Dataset 148 CSVs and historical ITS link speeds remain logged in NEEDS.md.",
        ],
    }


def load_korea_2022_2023_bundle(fire_id: str) -> dict[str, Any]:
    """Load Uljin-Samcheok 2022 or Gangneung 2023 (cached Overpass OSM, VIIRS+KFS, ERA5, published-summary pop)."""
    spec = KR_EXP9_SPECS[fire_id]
    sc = EXP9_SCENARIO_PARAMS[fire_id]
    data_dir = DATA_EXP9 / fire_id

    osm_path = _find_exp9_raw_file(spec["osm_raw"])
    osm_payload = json.loads(osm_path.read_text(encoding="utf-8"))
    elems = osm_payload.get("elements", [])
    H = int(spec["horizon_s"])
    raw_g, _ = build_graph_from_overpass_elements(elems, H=H)

    era5_json = json.loads((data_dir / "era5_hourly.json").read_text(encoding="utf-8"))
    wind = ERA5WindKST(era5_json)

    firms_path = ROOT / spec["firms_csv"]
    f_xy, f_t, f_r = load_firms_viirs_csv(firms_path)
    n_viirs = int(len(f_t))
    ign_xy, ign_t, ign_r = [], [], []
    for lo, la, tkst, _ in spec["ignitions"]:
        x, y = TO_5179.transform(lo, la)
        ign_xy.append((x, y))
        ign_t.append(parse_kst(tkst).timestamp())
        ign_r.append(150.0)
    f_xy_all = np.vstack([f_xy, np.asarray(ign_xy, dtype=float)]) if n_viirs > 0 else np.asarray(ign_xy, dtype=float)
    f_t_all = np.concatenate([f_t, np.asarray(ign_t, dtype=float)]) if n_viirs > 0 else np.asarray(ign_t, dtype=float)
    f_r_all = np.concatenate([f_r, np.asarray(ign_r, dtype=float)]) if n_viirs > 0 else np.asarray(ign_r, dtype=float)

    sim_dt = parse_kst(spec["sim_start_kst"])
    sim_epoch = sim_dt.timestamp()
    grid = raw_g["grid"]
    x0, y0, res_m, gw, gh = grid["x0"], grid["y0"], grid["resolution"], grid["width"], grid["height"]
    cell_close_s: dict[int, int] = {}
    for (fx, fy), ft in zip(f_xy_all, f_t_all):
        dt_s = math.ceil(float(ft) - sim_epoch)
        if dt_s > H:
            continue
        cc = int((fx - x0) // res_m)
        rr = int((fy - y0) // res_m)
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if abs(dr) + abs(dc) > 1:
                    continue
                nr, nc = rr + dr, cc + dc
                if 0 <= nr < gh and 0 <= nc < gw:
                    cid = nr * gw + nc
                    val = max(0, dt_s)
                    if cid not in cell_close_s or val < cell_close_s[cid]:
                        cell_close_s[cid] = val

    _, _, node_xy, node_cell = build_dynamic_graph_from_json(raw_g, H=H, cell_close_s=cell_close_s)
    xy_arr = np.asarray(node_xy, dtype=float)
    tree = cKDTree(xy_arr)

    origin_pops: dict[int, float] = defaultdict(float)
    origin_names: dict[int, str] = {}
    origin_areas: dict[int, str] = {}
    total_pub_pop = 0.0
    for oname, olo, ola, opop, _ in spec["published_summary_origins"]:
        ox, oy = TO_5179.transform(olo, ola)
        _, idxs = tree.query([ox, oy], k=min(8, len(node_xy)))
        chosen = [int(i) for i in (idxs if hasattr(idxs, "__iter__") else [idxs])][:8]
        share = float(opop) / len(chosen)
        total_pub_pop += float(opop)
        for k_i, nid in enumerate(chosen):
            origin_pops[nid] += share
            origin_names.setdefault(nid, f"{oname} #{k_i + 1}")
            origin_areas.setdefault(nid, oname)

    shelter_nodes: list[int] = []
    shelter_meta: dict[int, ShelterMeta] = {}
    for sname, slo, sla in spec["shelter_anchors_ll"]:
        sx, sy = TO_5179.transform(slo, sla)
        sn = nearest_node_xy(node_xy, (sx, sy))
        if sn in shelter_meta:
            continue
        bs = cell_close_s.get(node_cell[sn])
        shelter_nodes.append(sn)
        shelter_meta[sn] = ShelterMeta(
            node=sn, shelter_id=f"sh_{len(shelter_meta)}", name=sname, capacity=400,
            lonlat=TO_LL5179.transform(*node_xy[sn]), xy=node_xy[sn], fire_arrival_s=bs,
        )
    safe_shelters = [
        sn for sn in shelter_nodes
        if shelter_meta[sn].fire_arrival_s is None or shelter_meta[sn].fire_arrival_s > DWELL_SHELTER_S
    ]
    if not safe_shelters:
        safe_shelters = list(shelter_nodes)

    origin_nodes = sorted(origin_pops.keys())
    g, _, node_xy, node_cell = build_dynamic_graph_from_json(
        raw_g, H=H, cell_close_s=cell_close_s, origin_nodes=origin_nodes, shelter_nodes=safe_shelters
    )

    village_meta: dict[int, VillageMeta] = {}
    vuln_by_node: dict[int, dict[str, float]] = {}
    vpop: dict[int, float] = {}
    for nid in origin_nodes:
        xy = node_xy[nid]
        ll = TO_LL5179.transform(*xy)
        bv = cell_close_s.get(node_cell[nid])
        p = float(origin_pops[nid])
        r65_est = 0.25 * p  # Proxy share explicitly flagged is_real_data = False
        dem = max(2, min(40, int(round(0.10 * r65_est))))
        village_meta[nid] = VillageMeta(
            node=nid, place_id=f"n_{nid}", name=origin_names[nid], area=origin_areas[nid],
            demand_residents=dem, pop_total=round(p, 4), residents65=round(r65_est, 2),
            vulnerable=False, lonlat=(float(ll[0]), float(ll[1])), xy=xy, fire_arrival_s=bv,
        )
        vpop[nid] = p
        vuln_by_node[nid] = {
            "elderly_65_plus": round(r65_est, 2),
            "disability_pop": 0.0,
            "zero_vehicle_households": 0.0,
        }

    staging = safe_shelters[:2] if len(safe_shelters) >= 2 else safe_shelters
    task = RoundTripTask(depot=staging[0], villages=origin_nodes, tau_load=600, depot_ready_t=0, shelters=safe_shelters)
    snap = RealSnapshot(
        event=fire_id, snapshot_id=f"{fire_id}_t0", issue_label=f"{spec['sim_start_kst']} KST",
        data_source="osm_overpass_firms_viirs", graph=g, task=task,
        staging_depots=staging, staging_names={s: shelter_meta[s].name for s in staging},
        village_meta=village_meta, shelter_meta=shelter_meta,
        fire_head_xy=TO_5179.transform(*spec["center_ll"]),
        human_review_required=True,
        human_review_reason="Wind-driven Korean east-coast wildfire; ERA5 reanalysis wind + published-summary pop (is_real_data=false).",
    )

    # Resolve named corridors via k=8x8 nearest-node snapping (matching Exp 9 Stage 3b/3c)
    corridor_paths: dict[str, list[int]] = {}
    for cname, (lo1, la1), (lo2, la2), prefs, _ in spec["corridor_anchors_ll"]:
        _, s_cands = tree.query(TO_5179.transform(lo1, la1), k=min(8, len(node_xy)))
        _, d_cands = tree.query(TO_5179.transform(lo2, la2), k=min(8, len(node_xy)))
        s_list = [int(i) for i in (s_cands if hasattr(s_cands, "__iter__") else [s_cands])]
        d_list = [int(i) for i in (d_cands if hasattr(d_cands, "__iter__") else [d_cands])]
        best_edges: list[int] = []
        best_tf = INF_TIME
        for sn_c in s_list:
            for dn_c in d_list:
                if sn_c == dn_c:
                    continue
                es, tf, _ = shortest_free_path(g, sn_c, dn_c, preferred_name_substrs=prefs, off_name_penalty=2.5)
                if es and tf < best_tf:
                    best_edges = es
                    best_tf = tf
        corridor_paths[cname] = best_edges

    f_t_rel = f_t_all - sim_epoch
    keep_f = (f_t_rel >= -6 * 3600) & (f_t_rel <= H + 3600)
    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g, source_label=f"firms_viirs_kfs_{fire_id}", use_burnout=True
    )
    pass4_adapter = PASS4G4SpottingAdapter(
        fire_xy=f_xy_all[keep_f],
        fire_t_s=f_t_rel[keep_f],
        fire_radius_m=f_r_all[keep_f],
        fire_elev_m=None,
        wind_fn=lambda t_s: wind.at(sim_epoch + t_s, use_gust=True),
        dem=None,
        l2_layer=None,
        xy_to_lonlat=lambda x, y: TO_LL5179.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": float(sc["vh_default_m"])},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class=str(sc["fuel_class"]),
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(H),
    )

    return {
        "fire_id": fire_id,
        "display_name": spec["display_name"],
        "region": "KR",
        "snapshot_label": f"{spec['sim_start_kst']} KST (H = {H // 3600} h, vh = {sc['vh_default_m']} m)",
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "corridor_paths": corridor_paths,
        "oracle_adapter": oracle_adapter,
        "pass4_adapter": pass4_adapter,
        "t_mob_s": int(sc["t_mob_s"]),
        "occupancy": float(sc["occupancy"]),
        "vh_default_m": float(sc["vh_default_m"]),
        "demographics_overlay": {
            "is_real_data": False,
            "status": "published_summary_pending_kosis_csv",
            "source": "Published eup/myeon/dong population summaries split across 8 nodes per anchor (NOT machine-readable KOSIS; pending KOSIS_API_KEY)",
            "file": f"data_exp9/{fire_id}/osm_provenance.json",
            "n_origins": len(origin_nodes),
            "n_shelters": len(safe_shelters),
            "pop_total": round(float(total_pub_pop), 2),
            "elderly_65_plus": round(float(0.25 * total_pub_pop), 2),
            "elderly_65_plus_note": "Assumed 25% proxy share until KOSIS_API_KEY is added",
            "disability_pop": None,
            "zero_vehicle_households": None,
            "occupied_households": None,
            "assisted_pickup_demand_residents": int(sum(vm.demand_residents for vm in village_meta.values())),
        },
        "fire_inputs_provenance": {
            "n_viirs_375m": n_viirs,
            "n_kfs_ignitions": len(spec["ignitions"]),
            "l2_moisture_loaded": False,
            "vh_default_m": float(sc["vh_default_m"]),
            "wind_source": f"data_exp9/{fire_id}/era5_hourly.json (ERA5 reanalysis gusts; KMA_APIHUB_AUTH_KEY missing)",
            "dem_source": None,
        },
        "limitations": [
            "All traffic, routing, passability, queue, travel-time, entrapment-exposure, and rescue figures are model outputs on reconstructed timing in simulated scenarios.",
            "Demographics are explicitly marked is_real_data = false (published eup/myeon/dong summaries with 25% assumed 65+ share) until KOSIS_API_KEY is added (NEEDS.md).",
            "ERA5 hourly reanalysis gusts are used because KMA API Hub returned HTTP 401 without KMA_APIHUB_AUTH_KEY; polar VIIRS revisit gaps (> 240 min) trigger fail-safe UNKNOWN_UNOBSERVED and Last-Exit Protection.",
            "Flat-terrain DEM fallback (no local DEM tile cached for east-coast 2022/2023 corridor) and one-way traffic-fire coupling only.",
        ],
    }


# ---------------------------------------------------------------------------
# Generic 4-Strategy Execution Engine (Frozen Phase 1 Router & Adapters)
# ---------------------------------------------------------------------------

def evaluate_fire_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Run full-graph 1-core benchmark + (S1)-(S4) across both adapters for one fire."""
    t_start = time.perf_counter()
    fire_id = bundle["fire_id"]
    snap: RealSnapshot = bundle["snap"]
    g = snap.graph
    vpop: dict[int, float] = bundle["vpop"]
    vuln_by_node: dict[int, dict[str, float]] = bundle["vuln_by_node"]
    corridor_paths: dict[str, list[int]] = bundle["corridor_paths"]

    cfg = make_frozen_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    fleet_cfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): max(1.0, float(pop) / float(cfg.occupancy))
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    origin_fire_s = {
        nid: vm.fire_arrival_s
        for nid, vm in snap.village_meta.items()
        if vm.fire_arrival_s is not None
    }

    print(f"\n==================== [{fire_id}] ====================")
    print(
        f"  Graph: {g.n_nodes:,} nodes / {g.n_edges:,} edges | "
        f"Origins: {len(origin_veh)} | Shelters: {len(snap.task.shelters)} | "
        f"Pop: {sum(vpop.values()):,.0f} (is_real_data={bundle['demographics_overlay']['is_real_data']}) | "
        f"t_mob={cfg.mobilization_horizon_s}s occ={cfg.occupancy} H={g.H//3600}h"
    )

    t_c0 = time.perf_counter()
    corridors: list[ExitCorridor] = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg.max_corridors
    )
    corr_wall = time.perf_counter() - t_c0
    print(f"  Enumerated {len(corridors)} exit corridors in {corr_wall:.3f} s")

    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )
    print(f"  Shared Dynamic CTM: {len(sctm.cells)} cells covering {sctm.n_candidate_edges} candidate edges")

    # Edge union needed across CTM routing, corridors, reverse lanes, and VAN/ENG rescue
    eval_edge_set: set[int] = set(sctm.allowed_edges)
    for c in corridors:
        eval_edge_set.update(c.edges)
        eval_edge_set.update(c.reverse_edges)
    for e in range(g.n_edges):
        if g.B[e]:
            eval_edge_set.add(e)
    for e in list(eval_edge_set):
        rv = g.reverse_edge[e]
        if rv is not None and 0 <= rv < g.n_edges:
            eval_edge_set.add(rv)
    eval_edges = sorted(eval_edge_set)

    # 1. Explicit 1-Core Full-Graph Benchmark (Gate G2)
    bench_ticks = tuple(float(t) for t in (0.0, 1800.0, 3600.0, 7200.0) if t <= g.H)
    full_bench: dict[str, Any] = {
        "n_nodes": int(g.n_nodes),
        "n_edges": int(g.n_edges),
        "single_core_env": {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")},
        "adapters": {},
        "router_s4_full_graph": {},
    }
    adapters_pair = (
        ("historical_oracle", bundle["oracle_adapter"]),
        ("pass4_g4_spotting_m03", bundle["pass4_adapter"]),
    )
    for ad_name, ad in adapters_pair:
        ad_walls = []
        rt_walls = []
        ad_mono = 0
        r_full = DynamicEvacuationRouter(
            g, origin_veh, snap.task.shelters, strategy="S4", corridors=corridors, cfg=cfg
        )
        for tb in bench_ticks:
            ta0 = time.perf_counter()
            hz_full = ad.evaluate_tick(g, tb)
            ad_walls.append(time.perf_counter() - ta0)
            ad_mono += count_monotonicity_violations(hz_full)
            upd_full = r_full.compute_routing_update(tb, hz_full)
            rt_walls.append(upd_full.wall_s)
        full_bench["adapters"][ad_name] = {
            "median_s": round(float(np.median(ad_walls)), 4),
            "max_s": round(float(np.max(ad_walls)), 4),
            "monotonicity_violations": int(ad_mono),
            "per_tick_s": [round(x, 4) for x in ad_walls],
        }
        full_bench["router_s4_full_graph"][ad_name] = {
            "median_s": round(float(np.median(rt_walls)), 4),
            "max_s": round(float(np.max(rt_walls)), 4),
            "per_tick_s": [round(x, 4) for x in rt_walls],
        }
        print(
            f"  [1-Core Full-Graph E={g.n_edges:,}] {ad_name}: "
            f"adapter med={full_bench['adapters'][ad_name]['median_s']:.3f}s max={full_bench['adapters'][ad_name]['max_s']:.3f}s | "
            f"S4 router med={full_bench['router_s4_full_graph'][ad_name]['median_s']:.3f}s max={full_bench['router_s4_full_graph'][ad_name]['max_s']:.3f}s"
        )

    # 2. Run (S1)-(S4) on Identical Pre-Evaluated Hazard Streams
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]
    adapter_runs: dict[str, Any] = {}

    for ad_key, adapter in adapters_pair:
        print(f"  [Adapter: {ad_key}] Pre-evaluating {len(ticks)} ticks on {len(eval_edges)} edges...")
        ts0 = time.perf_counter()
        stream = adapter.evaluate_stream(g, ticks, edge_ids=eval_edges)
        stream_wall = time.perf_counter() - ts0
        stream_mono = sum(count_monotonicity_violations(st_map) for st_map in stream.values())
        n_unobs_ticks = sum(
            1 for st_map in stream.values()
            if st_map and all(not st.telemetry_observed for st in st_map.values())
        )
        print(f"    Stream ready in {stream_wall:.2f} s (mono_viol={stream_mono}, full_unobs_ticks={n_unobs_ticks})")

        g_van_civ = build_van_passable_graph(g, stream, allow_thermal_van_corridors=False)
        g_van_s4 = build_van_passable_graph(g, stream, allow_thermal_van_corridors=True)

        strat_results: dict[str, StrategySimulationResult] = {}
        strat_dicts: dict[str, Any] = {}
        eng_fifo_viol_total = 0

        for s in ("S1", "S2", "S3", "S4"):
            res = run_strategy_simulation(
                g,
                vpop,
                snap.task.shelters,
                stream,
                strategy=s,
                adapter_name=ad_key,
                corridors=corridors,
                shared_ctm=sctm,
                origin_fire_s=origin_fire_s,
                cfg=cfg,
            )
            # Multi-trip assisted rescue: VAN (<= 7.0 kW/m^2) and ENG (<= 12.5 kW/m^2)
            g_van_use = g_van_s4 if s == "S4" else g_van_civ
            res.rescue = solve_deadline_aware_rescue(
                snap, g_van_use, res.d_td_van, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
            )
            g_eng_use, d_td_eng, eng_fifo_v = build_eng_passable_graph_and_td(
                g, stream, res.d_td_civ, res.d_td_van, strategy=s, allow_thermal_eng_corridors=(s == "S4")
            )
            eng_fifo_viol_total += eng_fifo_v
            eng_rescue = solve_deadline_aware_rescue(
                snap, g_eng_use, d_td_eng, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
            )

            # Civilian mean / p50 / p95 evacuation travel times
            civ_tt = compute_civilian_evac_travel_times(
                g, origin_veh, snap.task.shelters, res.d_td_civ,
                mobilization_horizon_s=cfg.mobilization_horizon_s,
                dt_s=cfg.dt_s, knot_step_s=cfg.knot_step_s,
            )
            disp_m = compute_dispersion_metrics(res)
            gate_m = summarize_gate_behavior(res, t_mob_s=cfg.mobilization_horizon_s)

            # Named corridor travel times
            corr_civ = {}
            corr_van = {}
            for cn, edges in corridor_paths.items():
                if not edges:
                    continue
                ev_c = evaluate_corridor_td_travel(g, res.d_td_civ, edges)
                ev_v = evaluate_corridor_td_travel(g, res.d_td_van, edges)
                corr_civ[cn] = {k: v for k, v in ev_c.items() if k != "series_15m"}
                corr_van[cn] = {k: v for k, v in ev_v.items() if k != "series_15m"}

            strat_results[s] = res
            strat_dicts[s] = {
                "strategy": res.strategy,
                "adapter_name": res.adapter_name,
                "civilian_ctm": {
                    "total_demand_vehicles": res.total_demand_vehicles,
                    "total_injected_vehicles": res.total_injected_vehicles,
                    "total_arrived_vehicles": res.total_arrived_vehicles,
                    "arrival_rate": res.arrival_rate,
                    "total_remaining_vehicles": res.total_remaining_vehicles,
                    "fire_stranded_in_cells_vehicles": res.fire_stranded_in_cells_vehicles,
                    "origin_buf_stranded_vehicles": res.origin_buf_stranded_vehicles,
                    "total_simulated_entrapped_vehicles": res.total_simulated_entrapped_vehicles,
                    "uninjected_burned_demand_vehicles": res.uninjected_burned_demand_vehicles,
                    "hazard_exposure_veh_s": res.hazard_exposure_veh_s,
                    "high_risk_exposure_veh_s": res.high_risk_exposure_veh_s,
                    "peak_network_queue_vehicles": res.peak_network_queue_vehicles,
                    "peak_queue_time_s": res.peak_queue_time_s,
                    "mean_peak_multiplier_loaded": res.mean_peak_multiplier_loaded,
                    "max_travel_time_multiplier": res.max_travel_time_multiplier,
                    "spillback_junction_steps": res.spillback_junction_steps,
                    "spillback_cells_count": res.spillback_cells_count,
                },
                "civilian_evac_travel_time": civ_tt,
                "dispersion_and_hysteresis": {
                    **disp_m,
                    "corridor_entropy_bits": res.corridor_entropy_bits,
                    "corridor_flow_shares": res.corridor_flow_shares,
                    "route_switches_total": res.route_switches_total,
                    "mean_switches_per_cohort": res.mean_switches_per_cohort,
                    "last_exit_protection_activations": res.last_exit_protection_activations,
                    "false_last_exit_lockouts": res.false_last_exit_lockouts,
                    "human_review_ticks": res.human_review_ticks,
                },
                "emergency_corridor_gate": gate_m,
                "invariants_and_runtime": {
                    "max_mass_conservation_rel_err": res.max_mass_conservation_rel_err,
                    "fifo_violations_civ": res.fifo_violations_civ,
                    "fifo_violations_van": res.fifo_violations_van,
                    "fifo_violations_eng": int(eng_fifo_v),
                    "monotonicity_violations": res.monotonicity_violations,
                    "false_last_exit_lockouts": res.false_last_exit_lockouts,
                    "routing_update_median_s": res.routing_update_median_s,
                    "routing_update_p95_s": res.routing_update_p95_s,
                    "routing_update_max_s": res.routing_update_max_s,
                    "sim_wall_s": res.sim_wall_s,
                },
                "corridor_travel_times_civ": corr_civ,
                "corridor_travel_times_van": corr_van,
                "assisted_rescue_VAN_F4_C8_tau600": _rescue_to_dict(res.rescue),
                "assisted_rescue_ENG_F4_C8_tau600": _rescue_to_dict(eng_rescue),
            }
            print(
                f"    {s}: arr={res.total_arrived_vehicles:7.1f}/{res.total_demand_vehicles:.0f} ({res.arrival_rate:.3f}) | "
                f"peak_q={res.peak_network_queue_vehicles:7.1f} | TT={civ_tt['mean_min']}/{civ_tt['p95_min']}m | "
                f"maxSh={disp_m['corridor_dispersion_index_max_share']} | ent={res.total_simulated_entrapped_vehicles:6.1f} | "
                f"haz={res.hazard_exposure_veh_s/1e6:6.2f}M | gate={gate_m['status']}({res.gate_pass_ticks}/{res.gate_pass_ticks+res.gate_fail_ticks}, rel={res.reservation_releases}) | "
                f"VAN={res.rescue.residents_transported} ENG={eng_rescue.residents_transported} | "
                f"lockout={res.false_last_exit_lockouts} mass={res.max_mass_conservation_rel_err:.1e}"
            )

        r1, r2, r3, r4 = strat_results["S1"], strat_results["S2"], strat_results["S3"], strat_results["S4"]
        d1, d2, d3, d4 = strat_dicts["S1"], strat_dicts["S2"], strat_dicts["S3"], strat_dicts["S4"]

        def _rel_pct(new: float, old: float) -> float:
            if abs(old) < 1.0e-9:
                return 0.0 if abs(new) < 1.0e-9 else 100.0
            return round(100.0 * (new - old) / old, 2)

        def _opt_diff(a: float | None, b: float | None) -> float | None:
            if a is None or b is None:
                return None
            return round(float(a) - float(b), 2)

        cmp = {
            "S3_vs_S1": {
                "peak_queue_delta_pct": _rel_pct(r3.peak_network_queue_vehicles, r1.peak_network_queue_vehicles),
                "mean_evac_tt_delta_min": _opt_diff(d3["civilian_evac_travel_time"]["mean_min"], d1["civilian_evac_travel_time"]["mean_min"]),
                "p95_evac_tt_delta_min": _opt_diff(d3["civilian_evac_travel_time"]["p95_min"], d1["civilian_evac_travel_time"]["p95_min"]),
                "mean_congestion_mult_delta_pct": _rel_pct(r3.mean_peak_multiplier_loaded, r1.mean_peak_multiplier_loaded),
                "entrapped_vehicles_delta_pct": _rel_pct(r3.total_simulated_entrapped_vehicles, r1.total_simulated_entrapped_vehicles),
                "hazard_exposure_delta_pct": _rel_pct(r3.hazard_exposure_veh_s, r1.hazard_exposure_veh_s),
                "arrived_vehicles_delta": round(r3.total_arrived_vehicles - r1.total_arrived_vehicles, 1),
                "max_artery_share_delta": _opt_diff(
                    d3["dispersion_and_hysteresis"]["corridor_dispersion_index_max_share"],
                    d1["dispersion_and_hysteresis"]["corridor_dispersion_index_max_share"],
                ),
                "corridor_entropy_delta_bits": round(r3.corridor_entropy_bits - r1.corridor_entropy_bits, 4),
            },
            "S3_vs_S2": {
                "peak_queue_delta_pct": _rel_pct(r3.peak_network_queue_vehicles, r2.peak_network_queue_vehicles),
                "mean_evac_tt_delta_min": _opt_diff(d3["civilian_evac_travel_time"]["mean_min"], d2["civilian_evac_travel_time"]["mean_min"]),
                "p95_evac_tt_delta_min": _opt_diff(d3["civilian_evac_travel_time"]["p95_min"], d2["civilian_evac_travel_time"]["p95_min"]),
                "mean_congestion_mult_delta_pct": _rel_pct(r3.mean_peak_multiplier_loaded, r2.mean_peak_multiplier_loaded),
                "entrapped_vehicles_delta_pct": _rel_pct(r3.total_simulated_entrapped_vehicles, r2.total_simulated_entrapped_vehicles),
                "hazard_exposure_delta_pct": _rel_pct(r3.hazard_exposure_veh_s, r2.hazard_exposure_veh_s),
                "arrived_vehicles_delta": round(r3.total_arrived_vehicles - r2.total_arrived_vehicles, 1),
                "max_artery_share_delta": _opt_diff(
                    d3["dispersion_and_hysteresis"]["corridor_dispersion_index_max_share"],
                    d2["dispersion_and_hysteresis"]["corridor_dispersion_index_max_share"],
                ),
                "corridor_entropy_delta_bits": round(r3.corridor_entropy_bits - r2.corridor_entropy_bits, 4),
            },
            "S4_vs_S3": {
                "entrapped_vehicles_delta": round(r4.total_simulated_entrapped_vehicles - r3.total_simulated_entrapped_vehicles, 2),
                "peak_queue_delta": round(r4.peak_network_queue_vehicles - r3.peak_network_queue_vehicles, 2),
                "rescue_van_residents_delta": int(
                    d4["assisted_rescue_VAN_F4_C8_tau600"]["residents_transported"]
                    - d3["assisted_rescue_VAN_F4_C8_tau600"]["residents_transported"]
                ),
                "rescue_eng_residents_delta": int(
                    d4["assisted_rescue_ENG_F4_C8_tau600"]["residents_transported"]
                    - d3["assisted_rescue_ENG_F4_C8_tau600"]["residents_transported"]
                ),
                "gate_status": d4["emergency_corridor_gate"]["status"],
                "gate_triggered_ticks": int(r4.gate_pass_ticks),
                "reservation_releases": int(r4.reservation_releases),
                "gate_no_civ_entrapment_increase": bool(
                    r4.total_simulated_entrapped_vehicles <= r3.total_simulated_entrapped_vehicles + 1.0e-6
                ),
            },
        }

        adapter_runs[ad_key] = {
            "stream_eval_wall_s": round(stream_wall, 3),
            "stream_ticks": len(ticks),
            "stream_edges_evaluated": len(eval_edges),
            "stream_monotonicity_violations": int(stream_mono),
            "stream_full_unobserved_ticks": int(n_unobs_ticks),
            "eng_fifo_violations": int(eng_fifo_viol_total),
            "strategies": strat_dicts,
            "comparisons": cmp,
        }

    # 3. Hard Verification Gates (G1, G2, G3)
    all_strats = [
        adapter_runs[ad]["strategies"][s]
        for ad in adapter_runs
        for s in ("S1", "S2", "S3", "S4")
    ]
    max_mass_err = max(x["invariants_and_runtime"]["max_mass_conservation_rel_err"] for x in all_strats)
    tot_fifo_viol = sum(
        x["invariants_and_runtime"]["fifo_violations_civ"]
        + x["invariants_and_runtime"]["fifo_violations_van"]
        + x["invariants_and_runtime"]["fifo_violations_eng"]
        for x in all_strats
    )
    tot_mono_viol = (
        sum(x["invariants_and_runtime"]["monotonicity_violations"] for x in all_strats)
        + sum(adapter_runs[ad]["stream_monotonicity_violations"] for ad in adapter_runs)
        + sum(full_bench["adapters"][ad]["monotonicity_violations"] for ad in full_bench["adapters"])
    )
    tot_false_lockouts = sum(x["invariants_and_runtime"]["false_last_exit_lockouts"] for x in all_strats)
    tot_van_entrap = sum(x["assisted_rescue_VAN_F4_C8_tau600"]["entrapments"] for x in all_strats)
    tot_eng_entrap = sum(x["assisted_rescue_ENG_F4_C8_tau600"]["entrapments"] for x in all_strats)
    max_inj_diff = max(
        max(adapter_runs[ad]["strategies"][s]["civilian_ctm"]["total_injected_vehicles"] for s in ("S1", "S2", "S3", "S4"))
        - min(adapter_runs[ad]["strategies"][s]["civilian_ctm"]["total_injected_vehicles"] for s in ("S1", "S2", "S3", "S4"))
        for ad in adapter_runs
    )

    g1_pass = (
        tot_fifo_viol == 0
        and max_mass_err < 1.0e-12
        and tot_mono_viol == 0
        and tot_false_lockouts == 0
        and tot_van_entrap == 0
        and tot_eng_entrap == 0
        and max_inj_diff <= 1.0e-6
    )

    max_routing_upd_s = max(
        [full_bench["router_s4_full_graph"][ad]["max_s"] for ad in full_bench["router_s4_full_graph"]]
        + [x["invariants_and_runtime"]["routing_update_max_s"] for x in all_strats]
    )
    max_adapter_upd_s = max(full_bench["adapters"][ad]["max_s"] for ad in full_bench["adapters"])
    g2_pass = (max_routing_upd_s <= 10.0) and (max_adapter_upd_s <= 10.0)

    def _adapter_g3(ad_key: str) -> dict[str, Any]:
        c = adapter_runs[ad_key]["comparisons"]
        s3_vs_s1 = (
            c["S3_vs_S1"]["peak_queue_delta_pct"] < 0.0
            or c["S3_vs_S1"]["mean_congestion_mult_delta_pct"] < 0.0
            or c["S3_vs_S1"]["entrapped_vehicles_delta_pct"] < 0.0
            or c["S3_vs_S1"]["hazard_exposure_delta_pct"] < 0.0
        )
        s3_vs_s2 = (
            c["S3_vs_S2"]["peak_queue_delta_pct"] < 0.0
            or c["S3_vs_S2"]["mean_congestion_mult_delta_pct"] < 0.0
            or c["S3_vs_S2"]["entrapped_vehicles_delta_pct"] < 0.0
            or c["S3_vs_S2"]["hazard_exposure_delta_pct"] < 0.0
        )
        s4_safe = c["S4_vs_S3"]["gate_no_civ_entrapment_increase"]
        return {
            "s3_improves_vs_s1": s3_vs_s1,
            "s3_improves_vs_s2": s3_vs_s2,
            "s4_no_civ_entrapment_increase_on_gate": s4_safe,
            "pass": bool(s3_vs_s1 and s3_vs_s2 and s4_safe),
        }

    g3_by_adapter = {ad: _adapter_g3(ad) for ad in adapter_runs}
    g3_pass = all(v["pass"] for v in g3_by_adapter.values())

    gates = {
        "G1_invariants": {
            "pass": g1_pass,
            "fifo_violations_total": int(tot_fifo_viol),
            "max_mass_conservation_rel_err": float(max_mass_err),
            "monotonicity_violations_total": int(tot_mono_viol),
            "false_last_exit_lockouts_total": int(tot_false_lockouts),
            "van_entrapments_total": int(tot_van_entrap),
            "eng_entrapments_total": int(tot_eng_entrap),
            "max_injected_demand_diff_across_strategies": round(float(max_inj_diff), 6),
        },
        "G2_runtime_1core": {
            "pass": g2_pass,
            "threshold_s": 10.0,
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "max_full_graph_routing_update_s": round(float(max_routing_upd_s), 4),
            "max_full_graph_adapter_eval_s": round(float(max_adapter_upd_s), 4),
        },
        "G3_routing_gain": {
            "pass": g3_pass,
            "by_adapter": g3_by_adapter,
        },
    }

    summary = {
        "schema_version": "exp10.phase2.v1",
        "protocol_path": "results_exp10/PROTOCOL_EXP10_DECOUPLED_ROUTER.md",
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "region": bundle["region"],
        "snapshot_label": bundle["snapshot_label"],
        "generated_utc": utc_now_iso(),
        "total_wall_s": round(time.perf_counter() - t_start, 2),
        "zero_holdout_tuning": True,
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "network_stats": {
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "n_origins": int(len(origin_veh)),
            "n_shelters": int(len(snap.task.shelters)),
            "horizon_s": int(g.H),
        },
        "demographics_overlay": bundle["demographics_overlay"],
        "fire_inputs_provenance": bundle["fire_inputs_provenance"],
        "router_config": {
            "update_interval_s": cfg.update_interval_s,
            "dt_s": cfg.dt_s,
            "knot_step_s": cfg.knot_step_s,
            "mobilization_horizon_s": cfg.mobilization_horizon_s,
            "occupancy": cfg.occupancy,
            "n_dispersion_batches": cfg.n_dispersion_batches,
            "min_dwell_s": cfg.min_dwell_s,
            "switch_threshold_frac": cfg.switch_threshold_frac,
            "gate_prob_threshold": cfg.gate_prob_threshold,
            "vh_default_m": bundle["vh_default_m"],
            "fleet_config": {"F": fleet_cfg.F, "C_van": fleet_cfg.C_van, "tau_load": fleet_cfg.tau_load},
        },
        "enumerated_exit_corridors": [
            {
                "corridor_id": c.corridor_id,
                "name": c.name,
                "n_edges": len(c.edges),
                "n_reverse_edges": len(c.reverse_edges),
                "length_km": round(c.length_m / 1000.0, 3),
                "free_flow_min": round(c.free_flow_s / 60.0, 2),
                "bottleneck_cap_vps": c.bottleneck_cap_vps,
            }
            for c in corridors
        ],
        "shared_ctm_network": {
            "n_cells": len(sctm.cells),
            "n_candidate_edges": sctm.n_candidate_edges,
            "dt_s": sctm.dt_s,
            "H": sctm.H,
        },
        "full_graph_1core_benchmark": full_bench,
        "adapter_evaluations": adapter_runs,
        "verification_gates": gates,
        "limitations": bundle["limitations"],
    }

    out_path = RESULTS_EXP10 / fire_id / "summary.json"
    save_json(out_path, summary)
    print(
        f"  [{fire_id}] Saved {out_path} in {summary['total_wall_s']} s | "
        f"GATES: G1={g1_pass} G2={g2_pass} G3={g3_pass}"
    )
    return summary


def compute_camp_phase2_supplement() -> dict[str, Any]:
    """Compute supplementary Phase 2 metrics (civilian mean/p95 evac TT, max artery share, ENG rescue,
    full gate trace classification) for Camp Fire 2018 without modifying Phase 1's committed summary.json.
    """
    from scripts.run_exp10_pilot_camp import (
        CAMP_DEMO_PATH,
        ISSUE_PST_OFFSET_S,
        ISSUE_UTC_S,
        TO_LL10,
        load_camp_m03_satellite_inputs,
    )

    print("\n==================== [camp_fire_2018 — Phase 2 Supplement] ====================")
    snap_base = load_camp_fire_snapshot("08:00", H=8 * 3600, tau_load=600)
    demo = json.loads(CAMP_DEMO_PATH.read_text(encoding="utf-8"))
    mapping = demo["mapping_2018_acs"]
    snap_real, vpop = apply_census_overlay_to_snapshot(snap_base, mapping)
    g = snap_real.graph
    po = mapping["per_origin"]
    vuln_by_node = {
        nid: {
            "elderly_65_plus": float(po.get(vm.place_id, {}).get("elderly_65_plus", vm.residents65)),
            "disability_pop": float(po.get(vm.place_id, {}).get("disability_pop", 0.0)),
            "zero_vehicle_households": float(po.get(vm.place_id, {}).get("zero_vehicle_households", 0.0)),
        }
        for nid, vm in snap_real.village_meta.items()
    }
    cfg = make_frozen_router_config(t_mob_s=3600, occupancy=1.8)
    fleet_cfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    origin_veh = {v: pop / cfg.occupancy for v, pop in vpop.items() if pop > 0.0}
    origin_fire_s = {nid: vm.fire_arrival_s for nid, vm in snap_real.village_meta.items() if vm.fire_arrival_s is not None}

    corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), snap_real.task.shelters, max_corridors=cfg.max_corridors)
    sctm = build_shared_dynamic_ctm_network(g, origin_veh, snap_real.task.shelters, corridors, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m)

    eval_edge_set: set[int] = set(sctm.allowed_edges)
    for c in corridors:
        eval_edge_set.update(c.edges)
        eval_edge_set.update(c.reverse_edges)
    for e in range(g.n_edges):
        if g.B[e]:
            eval_edge_set.add(e)
    for e in list(eval_edge_set):
        rv = g.reverse_edge[e]
        if rv is not None and 0 <= rv < g.n_edges:
            eval_edge_set.add(rv)
    eval_edges = sorted(eval_edge_set)

    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(g, source_label="nist_tn2135_2252_rbf_camp_0800pst", use_burnout=True)
    m03 = load_camp_m03_satellite_inputs()
    pass4_adapter = PASS4G4SpottingAdapter(
        fire_xy=m03["fire_xy"],
        fire_t_s=m03["fire_t_s"],
        fire_radius_m=m03["fire_radius_m"],
        fire_elev_m=m03["fire_elev_m"],
        wind_fn=lambda t_s: m03["wind"].at(ISSUE_PST_OFFSET_S + t_s),
        dem=m03["dem"],
        l2_layer=m03["l2_layer"],
        xy_to_lonlat=lambda x, y: TO_LL10.transform(x, y),
        epoch_utc_s=ISSUE_UTC_S,
        upstream_mode="wind_ellipse",
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class="chaparral_shrub",
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(g.H),
    )

    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]
    out: dict[str, Any] = {
        "schema_version": "exp10.phase2.camp_supplement.v1",
        "fire_id": "camp_fire_2018",
        "generated_utc": utc_now_iso(),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "adapters": {},
    }
    for ad_key, ad in (("historical_oracle", oracle_adapter), ("pass4_g4_spotting_m03", pass4_adapter)):
        stream = ad.evaluate_stream(g, ticks, edge_ids=eval_edges)
        out["adapters"][ad_key] = {}
        for s in ("S1", "S2", "S3", "S4"):
            res = run_strategy_simulation(
                g, vpop, snap_real.task.shelters, stream,
                strategy=s, adapter_name=ad_key, corridors=corridors,
                shared_ctm=sctm, origin_fire_s=origin_fire_s, cfg=cfg,
            )
            g_eng_use, d_td_eng, eng_fifo_v = build_eng_passable_graph_and_td(
                g, stream, res.d_td_civ, res.d_td_van, strategy=s, allow_thermal_eng_corridors=(s == "S4")
            )
            eng_res = solve_deadline_aware_rescue(
                snap_real, g_eng_use, d_td_eng, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
            )
            civ_tt = compute_civilian_evac_travel_times(
                g, origin_veh, snap_real.task.shelters, res.d_td_civ,
                mobilization_horizon_s=cfg.mobilization_horizon_s,
                dt_s=cfg.dt_s, knot_step_s=cfg.knot_step_s,
            )
            disp_m = compute_dispersion_metrics(res)
            gate_m = summarize_gate_behavior(res, t_mob_s=cfg.mobilization_horizon_s)
            out["adapters"][ad_key][s] = {
                "civilian_evac_travel_time": civ_tt,
                "dispersion": disp_m,
                "emergency_corridor_gate_summary": {k: v for k, v in gate_m.items() if k != "gate_trace_sample"},
                "assisted_rescue_ENG_F4_C8_tau600": _rescue_to_dict(eng_res),
                "eng_fifo_violations": int(eng_fifo_v),
            }
            print(
                f"  [{ad_key} {s}] TT={civ_tt['mean_min']}/{civ_tt['p95_min']}m | "
                f"maxSh={disp_m['corridor_dispersion_index_max_share']} | "
                f"gate={gate_m['status']} | ENG={eng_res.residents_transported} (ent={eng_res.van_entrapments})"
            )

    save_json(RESULTS_EXP10 / "camp_fire_2018_phase2_extra.json", out)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Experiment 10 Phase 2 multi-fire evaluation.")
    parser.add_argument(
        "--fires",
        nargs="+",
        choices=list(ALL_FIVE_FIRES),
        default=list(ALL_FIVE_FIRES),
        help="Subset of the 5 hold-out fires to run sequentially.",
    )
    parser.add_argument(
        "--skip-camp-supplement",
        action="store_true",
        help="Skip supplementary Camp Fire mean/p95 evac travel time & ENG rescue readout.",
    )
    args = parser.parse_args()

    loaders = {
        "palisades_2025": lambda: load_la_fire_bundle("palisades_2025"),
        "eaton_2025": lambda: load_la_fire_bundle("eaton_2025"),
        "uiseong_yeongdeok_2025": load_uiseong_fire_bundle,
        "uljin_samcheok_2022": lambda: load_korea_2022_2023_bundle("uljin_samcheok_2022"),
        "gangneung_2023": lambda: load_korea_2022_2023_bundle("gangneung_2023"),
    }

    t_all = time.perf_counter()
    for fid in args.fires:
        bundle = loaders[fid]()
        evaluate_fire_bundle(bundle)

    if not args.skip_camp_supplement:
        compute_camp_phase2_supplement()

    print(f"\n[Exp 10 Phase 2 Multi-Fire] Completed {len(args.fires)} fires in {time.perf_counter() - t_all:.1f} s.")


if __name__ == "__main__":
    main()
