#!/usr/bin/env python3
"""Experiment 15 Phase B: Leave-One-Fire-Out Wildfire Fundamental-Diagram Calibration,
Routine Background Flow & Staggered Zone-Order Empirical Hindcast + Tighter-Capacity
Counterfactual Stress Audit.

Executes the pre-registered protocol locked at commit `566ac7f`:
  `results_exp15/PROTOCOL_EXP15_LOFO_HINDCAST_AND_CAPACITY_STRESS.md`

Strictly separates:
  - Track 1 (Empirical PeMS Hindcast Ablation):
      Evaluates A0_baseline -> A1_lofo_wildfire_fd -> A2_lofo_fd_plus_routine_bg ->
      A3_full_physical_hindcast (plus pre-registered diagnostic A3b_routine_anchored_lofo)
      for BOTH S1 and S2 across ALL 64 matched Caltrans PeMS stations (zero cherry-picking),
      reporting BOTH fixed free-flow-referenced onset and Exp 14 p95 continuity onset.
  - Track 2 (Counterfactual Tighter-Capacity Stress Audit):
      Part 2A: Locked Layer 3 S1..S4 + G_lift(B=10) + Exact HiGHS TD MILP (F in {2, 4, 8})
               + Greedy(F=4) + {-30, 0, +30} min lag shifts under A1 and A3 vs Exp 14 A0
               across {kincade_2019, glass_2020, silverado_2020} x {historical_oracle, pass4_geo_m03}.
      Part 2B: Capacity-sensitivity sweep `capacity_scale in {0.65, 0.75, 0.85, 1.00}` on
               {camp_fire_2018, palisades_2025} x {historical_oracle, pass4_geo_m03} across
               S1..S4, {-30, 0, +30} min lags, Greedy(F=4), and Exact TD MILP(F=4) (+ F in {2,4,8} at 0.65).
      Dedicated contention-free 1-core Gate G2 latency audit.

All Track 2 metrics are strictly counterfactual model outputs in simulated scenarios.
"""
from __future__ import annotations

import os

# Strict 1-thread pinning per process BEFORE importing NumPy / SciPy / HiGHS
for _env in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[_env] = "1"

import argparse
import json
import math
import pickle
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.stats import pearsonr, spearmanr

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json  # noqa: E402
from scripts.prepare_exp15_inputs import (  # noqa: E402
    CA_FIRES,
    build_origin_departure_weights_from_kernel,
)
from scripts.run_exp10_stress_tests import perturb_p1_time_shift  # noqa: E402
from scripts.run_exp13_unified_benchmark import (  # noqa: E402
    FLEET_F_SWEEP,
    LAG_SHIFT_MINUTES,
    LOCKED_GATE_HOLD_HORIZON_S,
    LOCKED_LAG_SAFETY_BUFFER_S,
    _compute_eval_edges,
    _rescue_to_dict,
    _strategy_to_dict,
    _verify_milp_schedule,
    load_exp13_camp_bundle,
    load_exp13_la_bundle,
    make_exp13_locked_router_config,
)
from scripts.run_exp14_empirical_validation import (  # noqa: E402
    _first_sustained_onset_min,
    load_exp14_ca_fire_bundle,
    summarize_counterfactual_detector_impact,
)
from src.corridor_lift_router import (  # noqa: E402
    CorridorLiftConfig,
    bucket_layered_backward_leave_by,
    bucket_layered_reverse_routing_tree,
    build_corridor_lifted_graph,
    detect_corridor_cut_stranding,
)
from src.dynamic_router import (  # noqa: E402
    StrategySimulationResult,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
    solve_milp_deadline_rescue,
)
from src.exp9_common import utc_now_iso  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.hazard_interface import EdgeHazardState  # noqa: E402
from src.model import DynamicGraph  # noqa: E402

DATA_EXP15 = ROOT / "data_exp15"
RESULTS_EXP14 = ROOT / "results_exp14"
RESULTS_EXP15 = ROOT / "results_exp15"
STREAM_CACHE_EXP14 = RESULTS_EXP14 / "_stream_cache"
STREAM_CACHE_EXP15 = RESULTS_EXP15 / "_stream_cache"

COUNTERFACTUAL_DISCLAIMER = (
    "All Track 2 routing, corridor redistribution, queue reduction, entrapment-exposure, "
    "leave-by, and MILP assisted-rescue metrics are strictly counterfactual model outputs "
    "in simulated scenarios; they are not claims of real-world lives saved."
)

ABLATION_STAGES: tuple[str, ...] = (
    "A0_baseline",
    "A1_lofo_wildfire_fd",
    "A2_lofo_fd_plus_routine_bg",
    "A3_full_physical_hindcast",
    "A3b_routine_anchored_lofo",
)
PRIMARY_ABLATION_STAGES: tuple[str, ...] = (
    "A0_baseline",
    "A1_lofo_wildfire_fd",
    "A2_lofo_fd_plus_routine_bg",
    "A3_full_physical_hindcast",
)
CAPACITY_SENSITIVITY_SCALES: tuple[float, ...] = (0.65, 0.75, 0.85, 1.00)
CAPACITY_SENSITIVITY_FIRES: tuple[str, ...] = ("camp_fire_2018", "palisades_2025")


# ---------------------------------------------------------------------------
# 1. Stream Evaluation with Read-Only Exp 14 Cache Reuse
# ---------------------------------------------------------------------------

def _load_or_eval_stream_exp15(
    fire_id: str,
    tier_key: str,
    adapter: Any,
    g: DynamicGraph,
    ticks: Sequence[float],
    eval_edges: Sequence[int],
) -> tuple[dict[float, dict[int, EdgeHazardState]], float, bool]:
    STREAM_CACHE_EXP15.mkdir(parents=True, exist_ok=True)
    eval_set = sorted(set(int(e) for e in eval_edges))
    ck15 = STREAM_CACHE_EXP15 / f"{fire_id}__{tier_key}__t{len(ticks)}_e{len(eval_set)}.pkl"
    if ck15.exists() and ck15.stat().st_size > 100:
        t0 = time.perf_counter()
        with ck15.open("rb") as f:
            st = pickle.load(f)
        return st, time.perf_counter() - t0, True

    # Read-only reuse of Exp 14 cached stream when edge set is identical or a superset
    if STREAM_CACHE_EXP14.exists():
        cands = sorted(STREAM_CACHE_EXP14.glob(f"{fire_id}__{tier_key}__t{len(ticks)}_e*.pkl"))
        for ck14 in cands:
            try:
                t0 = time.perf_counter()
                with ck14.open("rb") as f:
                    st14 = pickle.load(f)
                t_sample = next(iter(st14.keys()))
                cached_edges = set(int(e) for e in st14[t_sample].keys())
                missing = sorted(set(eval_set) - cached_edges)
                if not missing:
                    return st14, time.perf_counter() - t0, True
                # Evaluate strictly the small missing delta edges and merge without modifying ck14
                st_extra = adapter.evaluate_stream(g, ticks, edge_ids=missing)
                merged: dict[float, dict[int, EdgeHazardState]] = {}
                for tk in ticks:
                    d_m = dict(st14[float(tk)])
                    d_m.update(st_extra[float(tk)])
                    merged[float(tk)] = d_m
                wall = time.perf_counter() - t0
                tmp = ck15.with_suffix(".pkl.tmp")
                with tmp.open("wb") as f:
                    pickle.dump(merged, f, protocol=pickle.HIGHEST_PROTOCOL)
                tmp.replace(ck15)
                return merged, wall, False
            except Exception:
                pass

    t0 = time.perf_counter()
    st = adapter.evaluate_stream(g, ticks, edge_ids=eval_set)
    wall = time.perf_counter() - t0
    tmp = ck15.with_suffix(".pkl.tmp")
    with tmp.open("wb") as f:
        pickle.dump(st, f, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(ck15)
    return st, wall, False


# ---------------------------------------------------------------------------
# 2. Track 1 Empirical PeMS Hindcast Evaluation (Dual Onset Metrics, Zero Cherry-Picking)
# ---------------------------------------------------------------------------

def evaluate_track1_pems_hindcast_exp15(
    bundle: dict[str, Any],
    sim_res: StrategySimulationResult,
    routine_bg_json: dict[str, Any],
    *,
    stage: str,
    label: str,
) -> dict[str, Any]:
    """Evaluate ALL matched PeMS stations with BOTH fixed free-flow-referenced onset and Exp 14 p95 onset."""
    matched = bundle["detectors_snapped"]["matched"]
    pems_stations = bundle["pems_parsed"]["stations"]
    station_ff_map = routine_bg_json.get("station_routine_free_flow_kmh", {})

    sim_start_utc = datetime.fromisoformat(bundle["sim_start_utc"].replace("Z", "+00:00"))
    tz_off = timedelta(hours=float(bundle["tz_offset_h"]))
    sim_start_local = (sim_start_utc + tz_off).replace(tzinfo=None)
    n_bins = int(bundle["horizon_s"] // 300)
    target_tods = [(sim_start_local + timedelta(minutes=5 * k)).strftime("%Y-%m-%d %H:%M") for k in range(n_bins)]

    per_station: list[dict[str, Any]] = []
    obs_dir_flow_lane: dict[str, float] = defaultdict(float)
    sim_dir_flow_lane: dict[str, float] = defaultdict(float)
    obs_dir_flow_tot: dict[str, float] = defaultdict(float)
    sim_dir_flow_tot: dict[str, float] = defaultdict(float)

    for m in matched:
        det = m["detector"]
        e_idx = int(m["edge_idx"])
        direction = m["direction"]
        sim_pts = sim_res.edge_timeseries.get(e_idx, [])
        pems_ser = pems_stations.get(det, {}).get("series", [])
        obs_by_t = {pt["t_local"]: pt for pt in pems_ser}

        obs_spd, sim_spd = [], []
        obs_flw, sim_flw = [], []
        obs_flw_ln, sim_flw_ln = [], []
        rout_spd = []
        for k, t_loc in enumerate(target_tods):
            if k >= len(sim_pts) or t_loc not in obs_by_t:
                continue
            op = obs_by_t[t_loc]
            sp = sim_pts[k]
            obs_spd.append(float(op["speed_kmh"]))
            sim_spd.append(float(sp["speed_kmh"]))
            obs_flw.append(float(op["flow_vph_total"]))
            sim_flw.append(float(sp["flow_vph_total"]))
            obs_flw_ln.append(float(op["flow_vph_lane"]))
            sim_flw_ln.append(float(sp["flow_vph_lane"]))
            if op.get("routine_speed_kmh") is not None:
                rout_spd.append(float(op["routine_speed_kmh"]))

        if len(obs_spd) < 10:
            continue

        o_v = np.asarray(obs_spd, dtype=float)
        s_v = np.asarray(sim_spd, dtype=float)
        o_q = np.asarray(obs_flw, dtype=float)
        s_q = np.asarray(sim_flw, dtype=float)
        o_ql = np.asarray(obs_flw_ln, dtype=float)
        s_ql = np.asarray(sim_flw_ln, dtype=float)

        o_qn = o_q / max(1.0, float(np.max(o_q)))
        s_qn = s_q / max(1.0, float(np.max(s_q)))

        rmse_v = float(np.sqrt(np.mean((s_v - o_v) ** 2)))
        mae_v = float(np.mean(np.abs(s_v - o_v)))
        min_v_obs = float(np.min(o_v))
        min_v_sim = float(np.min(s_v))
        min_v_err = min_v_sim - min_v_obs

        # Fixed free-flow-referenced threshold (pre-registered Exp 15 metric; identical km/h for obs & sim)
        v_ff_rout = float(
            station_ff_map.get(
                det,
                float(np.median(rout_spd)) if rout_spd else float(np.percentile(o_v, 90)),
            )
        )
        thr_fixed_ff = min(80.0, 0.75 * v_ff_rout)
        onset_obs = _first_sustained_onset_min(o_v, thr_fixed_ff, min_consec=2)
        onset_sim_ff = _first_sustained_onset_min(s_v, thr_fixed_ff, min_consec=2)
        onset_err_ff = (onset_sim_ff - onset_obs) if (onset_obs is not None and onset_sim_ff is not None) else None

        # Exp 14 continuity self-referenced p95 threshold
        ff_sim_p95 = float(np.percentile(s_v, 95)) if float(np.max(s_v)) > 0.0 else 105.0
        thr_sim_p95 = min(80.0, 0.75 * ff_sim_p95)
        onset_sim_p95 = _first_sustained_onset_min(s_v, thr_sim_p95, min_consec=2)
        onset_err_p95 = (onset_sim_p95 - onset_obs) if (onset_obs is not None and onset_sim_p95 is not None) else None

        def _safe_corr(a: np.ndarray, b: np.ndarray) -> tuple[float | None, float | None]:
            if float(np.std(a)) < 1.0e-6 or float(np.std(b)) < 1.0e-6:
                return None, None
            sp_r = float(spearmanr(a, b).statistic)
            pe_r = float(pearsonr(a, b).statistic)
            return (round(sp_r, 4) if math.isfinite(sp_r) else None), (round(pe_r, 4) if math.isfinite(pe_r) else None)

        spd_spear, spd_pears = _safe_corr(o_v, s_v)
        flw_spear, flw_pears = _safe_corr(o_qn, s_qn)

        obs_dir_flow_tot[direction] += float(np.mean(o_q))
        sim_dir_flow_tot[direction] += float(np.mean(s_q))
        obs_dir_flow_lane[direction] += float(np.mean(o_ql))
        sim_dir_flow_lane[direction] += float(np.mean(s_ql))

        per_station.append({
            "detector": det,
            "pems_vds_id": m["pems_vds_id"],
            "direction": direction,
            "edge_id": m["edge_id"],
            "edge_idx": e_idx,
            "snap_distance_m": m["snap_distance_m"],
            "n_aligned_5min_bins": len(o_v),
            "v_free_routine_kmh": round(v_ff_rout, 2),
            "thr_fixed_ff_kmh": round(thr_fixed_ff, 2),
            "speed_rmse_kmh": round(rmse_v, 2),
            "speed_mae_kmh": round(mae_v, 2),
            "min_speed_obs_kmh": round(min_v_obs, 2),
            "min_speed_sim_kmh": round(min_v_sim, 2),
            "min_speed_err_kmh": round(min_v_err, 2),
            "mean_flow_obs_vph": round(float(np.mean(o_q)), 1),
            "mean_flow_sim_vph": round(float(np.mean(s_q)), 1),
            "mean_flow_obs_vph_lane": round(float(np.mean(o_ql)), 1),
            "mean_flow_sim_vph_lane": round(float(np.mean(s_ql)), 1),
            "onset_obs_min": onset_obs,
            "onset_sim_fixed_ff_min": onset_sim_ff,
            "onset_err_fixed_ff_min": round(onset_err_ff, 1) if onset_err_ff is not None else None,
            "onset_sim_p95_min": onset_sim_p95,
            "onset_err_p95_min": round(onset_err_p95, 1) if onset_err_p95 is not None else None,
            "obs_congested": onset_obs is not None,
            "sim_congested_fixed_ff": onset_sim_ff is not None,
            "sim_congested_p95": onset_sim_p95 is not None,
            "speed_spearman": spd_spear,
            "speed_pearson": spd_pears,
            "norm_flow_spearman": flw_spear,
            "norm_flow_pearson": flw_pears,
        })

    rmses = [x["speed_rmse_kmh"] for x in per_station]
    min_errs = [abs(x["min_speed_err_kmh"]) for x in per_station]
    flw_sp = [x["norm_flow_spearman"] for x in per_station if x["norm_flow_spearman"] is not None]
    flw_pe = [x["norm_flow_pearson"] for x in per_station if x["norm_flow_pearson"] is not None]
    spd_sp = [x["speed_spearman"] for x in per_station if x["speed_spearman"] is not None]
    oerr_ff = [x["onset_err_fixed_ff_min"] for x in per_station if x["onset_err_fixed_ff_min"] is not None]
    aoerr_ff = [abs(e) for e in oerr_ff]
    oerr_p95 = [x["onset_err_p95_min"] for x in per_station if x["onset_err_p95_min"] is not None]
    aoerr_p95 = [abs(e) for e in oerr_p95]

    tot_obs = sum(obs_dir_flow_tot.values())
    tot_sim = sum(sim_dir_flow_tot.values())
    obs_shares = {d: round(obs_dir_flow_tot[d] / max(1.0e-9, tot_obs), 4) for d in ("N", "S")}
    sim_shares = {d: round(sim_dir_flow_tot[d] / max(1.0e-9, tot_sim), 4) for d in ("N", "S")} if tot_sim > 0 else {"N": 0.0, "S": 0.0}
    dir_share_mae = round(float(np.mean([abs(sim_shares[d] - obs_shares[d]) for d in ("N", "S")])), 4)

    return {
        "stage": stage,
        "hindcast_label": label,
        "strategy": sim_res.strategy,
        "capacity_scale": float(sim_res.capacity_scale),
        "free_flow_speed_scale": float(sim_res.free_flow_speed_scale),
        "background_injected_vehicles": float(sim_res.background_injected_vehicles),
        "background_arrived_vehicles": float(sim_res.background_arrived_vehicles),
        "max_mass_conservation_rel_err": float(sim_res.max_mass_conservation_rel_err),
        "background_mass_conservation_rel_err": float(sim_res.background_mass_conservation_rel_err),
        "fifo_violations_civ": int(sim_res.fifo_violations_civ),
        "fifo_violations_van": int(sim_res.fifo_violations_van),
        "n_matched_stations_evaluated": len(per_station),
        "n_obs_congested_stations": sum(1 for x in per_station if x["obs_congested"]),
        "n_sim_congested_fixed_ff": sum(1 for x in per_station if x["sim_congested_fixed_ff"]),
        "n_both_congested_fixed_ff": len(oerr_ff),
        "n_sim_congested_p95": sum(1 for x in per_station if x["sim_congested_p95"]),
        "n_both_congested_p95": len(oerr_p95),
        "speed_rmse_kmh_median": round(float(np.median(rmses)), 2) if rmses else None,
        "speed_rmse_kmh_iqr": [round(float(np.percentile(rmses, 25)), 2), round(float(np.percentile(rmses, 75)), 2)] if rmses else None,
        "speed_rmse_kmh_mean": round(float(np.mean(rmses)), 2) if rmses else None,
        "peak_congestion_min_speed_mae_kmh": round(float(np.mean(min_errs)), 2) if min_errs else None,
        "onset_err_fixed_ff_min_median": round(float(np.median(oerr_ff)), 1) if oerr_ff else None,
        "onset_abs_err_fixed_ff_min_median": round(float(np.median(aoerr_ff)), 1) if aoerr_ff else None,
        "onset_err_p95_min_median": round(float(np.median(oerr_p95)), 1) if oerr_p95 else None,
        "onset_abs_err_p95_min_median": round(float(np.median(aoerr_p95)), 1) if aoerr_p95 else None,
        "norm_flow_spearman_median": round(float(np.median(flw_sp)), 4) if flw_sp else None,
        "norm_flow_spearman_iqr": [round(float(np.percentile(flw_sp, 25)), 4), round(float(np.percentile(flw_sp, 75)), 4)] if flw_sp else None,
        "norm_flow_pearson_median": round(float(np.median(flw_pe)), 4) if flw_pe else None,
        "speed_spearman_median": round(float(np.median(spd_sp)), 4) if spd_sp else None,
        "n_stations_with_valid_flow_corr": len(flw_sp),
        "n_stations_with_valid_speed_corr": len(spd_sp),
        "corridor_direction_flow_shares": {
            "observed_mean_flow_share": obs_shares,
            "simulated_mean_flow_share": sim_shares,
            "direction_flow_share_mae": dir_share_mae,
        },
        "per_station_all": per_station,
    }


def _stage_sim_kwargs(
    stage: str,
    lofo_rec: dict[str, Any],
    bg_inflow_map: dict[int, list[float]],
    bg_paths_map: dict[int, list[int]],
    per_origin_w_map: dict[int, np.ndarray],
) -> dict[str, Any]:
    if stage == "A0_baseline":
        return {
            "capacity_scale": 1.0,
            "free_flow_speed_scale": 1.0,
            "per_origin_departure_weights": None,
            "background_edge_inflow_vph": None,
            "background_corridor_paths": None,
            "use_bg_ctm": False,
        }
    if stage == "A1_lofo_wildfire_fd":
        return {
            "capacity_scale": float(lofo_rec["cap_scale_lofo"]),
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "per_origin_departure_weights": None,
            "background_edge_inflow_vph": None,
            "background_corridor_paths": None,
            "use_bg_ctm": False,
        }
    if stage == "A2_lofo_fd_plus_routine_bg":
        return {
            "capacity_scale": float(lofo_rec["cap_scale_lofo"]),
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "per_origin_departure_weights": None,
            "background_edge_inflow_vph": bg_inflow_map,
            "background_corridor_paths": bg_paths_map,
            "use_bg_ctm": True,
        }
    if stage == "A3_full_physical_hindcast":
        return {
            "capacity_scale": float(lofo_rec["cap_scale_lofo"]),
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "per_origin_departure_weights": per_origin_w_map,
            "background_edge_inflow_vph": bg_inflow_map,
            "background_corridor_paths": bg_paths_map,
            "use_bg_ctm": True,
        }
    if stage == "A3b_routine_anchored_lofo":
        return {
            "capacity_scale": float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"]),
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "per_origin_departure_weights": per_origin_w_map,
            "background_edge_inflow_vph": bg_inflow_map,
            "background_corridor_paths": bg_paths_map,
            "use_bg_ctm": True,
        }
    raise ValueError(f"Unknown stage={stage}")


# ---------------------------------------------------------------------------
# 3. Single CA Fire Runner (Track 1 A0..A3+A3b + Track 2 Part 2A A1 & A3)
# ---------------------------------------------------------------------------

def run_single_ca_fire_exp15(fire_id: str, *, resume: bool = True) -> dict[str, Any]:
    out_path = RESULTS_EXP15 / fire_id / "summary.json"
    if resume and out_path.exists() and out_path.stat().st_size > 1000:
        print(f"[Exp 15] Resuming cached {out_path.relative_to(ROOT)}", flush=True)
        return json.loads(out_path.read_text(encoding="utf-8"))

    t_start = time.perf_counter()
    print(f"\n================ [Exp 15 CA Fire: {fire_id}] ================", flush=True)
    lofo_all = json.loads((DATA_EXP15 / "lofo_fundamental_diagram.json").read_text(encoding="utf-8"))
    lofo_rec = lofo_all["lofo_by_target_fire"][fire_id]
    carr_kernel = json.loads((DATA_EXP15 / "carr_2018_departure_kernel.json").read_text(encoding="utf-8"))
    routine_bg = json.loads((DATA_EXP15 / fire_id / "routine_background_flow.json").read_text(encoding="utf-8"))
    zone_mob = json.loads((DATA_EXP15 / fire_id / "zone_mobilization.json").read_text(encoding="utf-8"))
    exp14_sum = json.loads((RESULTS_EXP14 / fire_id / "summary.json").read_text(encoding="utf-8"))

    bundle = load_exp14_ca_fire_bundle(fire_id)
    snap = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]
    matched_edges = [int(m["edge_idx"]) for m in bundle["detectors_snapped"]["matched"]]

    cfg_locked = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): max(1.0, float(pop) / float(cfg_locked.occupancy))
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    origin_fire_s = {
        nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None
    }
    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors
    )

    # Background inflow map & mainline freeway paths (N and S upstream entry boundaries)
    bg_inflow_map: dict[int, list[float]] = {}
    bg_paths_map: dict[int, list[int]] = {}
    for dr in ("N", "S"):
        d_rec = routine_bg["directions"][dr]
        e_up = int(d_rec["upstream_boundary_edge_idx"])
        bg_inflow_map[e_up] = [float(x) for x in d_rec["ctm_background_inflow_vph_5min"]]
        bg_paths_map[e_up] = [int(e) for e in d_rec["mainline_corridor_edge_indices"]]

    # Per-origin staggered departure weights (historical zone waves + Carr 2018 empirical kernel)
    n_steps = max(1, g.H // cfg_locked.dt_s)
    per_origin_w_map: dict[int, np.ndarray] = {}
    for o_str, o_rec in zone_mob["per_origin_node"].items():
        o_int = int(o_str)
        if o_int in origin_veh:
            per_origin_w_map[o_int] = build_origin_departure_weights_from_kernel(
                n_steps, cfg_locked.dt_s, float(o_rec["t_order_s"]), carr_kernel
            )

    # Build BOTH base CTM (identical to Exp 14 for A0/A1) and background-enabled CTM (for A2/A3/A3b)
    sctm_base = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors,
        dt_s=cfg_locked.dt_s, target_cell_len_m=cfg_locked.target_cell_len_m,
        extra_monitor_edges=matched_edges,
    )
    sctm_bg = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors,
        dt_s=cfg_locked.dt_s, target_cell_len_m=cfg_locked.target_cell_len_m,
        extra_monitor_edges=matched_edges,
        background_corridor_paths=bg_paths_map,
    )

    eval_edges_base = sorted(set(_compute_eval_edges(g, sctm_base, corridors)) | set(matched_edges))
    eval_edges_bg = sorted(set(_compute_eval_edges(g, sctm_bg, corridors)) | set(matched_edges))
    ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]

    streams: dict[str, dict[float, dict[int, EdgeHazardState]]] = {}
    stream_walls: dict[str, float] = {}
    for tier_key in ("historical_oracle", "pass4_geo_m03"):
        st, sw, from_ck = _load_or_eval_stream_exp15(
            fire_id, tier_key, bundle["adapters"][tier_key], g, ticks, eval_edges_bg
        )
        streams[tier_key] = st
        stream_walls[tier_key] = sw
        print(f"  [{fire_id}/{tier_key}] stream ready ({len(eval_edges_bg)} edges, {sw:.2f}s, cached={from_ck})", flush=True)

    # ---- TRACK 1: Progressive 4-Step Ablation Ladder (+ A3b diagnostic) for S1 and S2 ----
    track1_ablation: dict[str, dict[str, Any]] = {}
    track1_s1_by_stage: dict[str, StrategySimulationResult] = {}
    track1_s2_by_stage: dict[str, StrategySimulationResult] = {}
    track1_eval_s1_by_stage: dict[str, dict[str, Any]] = {}

    for stage in ABLATION_STAGES:
        skw = _stage_sim_kwargs(stage, lofo_rec, bg_inflow_map, bg_paths_map, per_origin_w_map)
        sctm_use = sctm_bg if skw["use_bg_ctm"] else sctm_base
        stage_out: dict[str, Any] = {}
        for strat in ("S1", "S2"):
            res = run_strategy_simulation(
                g, vpop, snap.task.shelters, streams["historical_oracle"],
                strategy=strat,
                adapter_name=f"historical_oracle_{stage}",
                corridors=corridors,
                shared_ctm=sctm_use,
                origin_fire_s=origin_fire_s,
                cfg=cfg_locked,
                monitor_edges=matched_edges,
                capacity_scale=skw["capacity_scale"],
                free_flow_speed_scale=skw["free_flow_speed_scale"],
                per_origin_departure_weights=skw["per_origin_departure_weights"],
                background_edge_inflow_vph=skw["background_edge_inflow_vph"],
                background_corridor_paths=skw["background_corridor_paths"],
            )
            ev_t1 = evaluate_track1_pems_hindcast_exp15(
                bundle, res, routine_bg, stage=stage, label=f"{stage}_{strat}"
            )
            stage_out[strat] = ev_t1
            if strat == "S1":
                track1_s1_by_stage[stage] = res
                track1_eval_s1_by_stage[stage] = ev_t1
            else:
                track1_s2_by_stage[stage] = res
        track1_ablation[stage] = stage_out
        s1m, s2m = stage_out["S1"], stage_out["S2"]
        print(
            f"  [TRACK 1 {fire_id} | {stage:26s}] "
            f"S1: RMSE={s1m['speed_rmse_kmh_median']} (mean {s1m['speed_rmse_kmh_mean']}), "
            f"dirMAE={s1m['corridor_direction_flow_shares']['direction_flow_share_mae']}, "
            f"flwSp={s1m['norm_flow_spearman_median']}, onsetFF={s1m['onset_err_fixed_ff_min_median']} ({s1m['n_both_congested_fixed_ff']}/{s1m['n_obs_congested_stations']}) | "
            f"S2: RMSE={s2m['speed_rmse_kmh_median']} (mean {s2m['speed_rmse_kmh_mean']}), "
            f"dirMAE={s2m['corridor_direction_flow_shares']['direction_flow_share_mae']}, "
            f"flwSp={s2m['norm_flow_spearman_median']}, onsetFF={s2m['onset_err_fixed_ff_min_median']} ({s2m['n_both_congested_fixed_ff']}/{s2m['n_obs_congested_stations']})",
            flush=True,
        )

    # ---- TRACK 2 Part 2A: Counterfactual Locked-Protocol Evaluation under A1 & A3 vs Exp 14 A0 ----
    fleet_f4 = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    lift_cfg = CorridorLiftConfig(n_risk_buckets=10, lag_bound_s=int(LOCKED_LAG_SAFETY_BUFFER_S))
    lifted_base = build_corridor_lifted_graph(
        g, list(origin_veh.keys()), snap.task.shelters, corridors=corridors, allowed_edges=sctm_base.allowed_edges
    )
    lifted_bg = build_corridor_lifted_graph(
        g, list(origin_veh.keys()), snap.task.shelters, corridors=corridors, allowed_edges=sctm_bg.allowed_edges
    )

    track2_regimes: dict[str, Any] = {
        "A0_baseline_exp14_reference": {
            tier_key: {
                "strategies": {
                    s: exp14_sum["track2_counterfactual_evaluation"][tier_key]["strategies"][s]
                    for s in ("S1", "S2", "S3", "S4")
                },
                "greedy_comparator_F4": exp14_sum["track2_counterfactual_evaluation"][tier_key]["greedy_comparator_F4"],
                "milp_fleet_sweep_S3_S4": exp14_sum["track2_counterfactual_evaluation"][tier_key]["milp_fleet_sweep_S3_S4"],
                "detector_station_counterfactual_impact": exp14_sum["track2_counterfactual_evaluation"][tier_key].get(
                    "detector_station_counterfactual_impact"
                ),
            }
            for tier_key in ("historical_oracle", "pass4_geo_m03")
        }
    }

    for regime in ("A1_lofo_wildfire_fd", "A3_full_physical_hindcast"):
        skw = _stage_sim_kwargs(regime, lofo_rec, bg_inflow_map, bg_paths_map, per_origin_w_map)
        sctm_use = sctm_bg if skw["use_bg_ctm"] else sctm_base
        lifted_use = lifted_bg if skw["use_bg_ctm"] else lifted_base
        reg_tiers: dict[str, Any] = {}

        for tier_key in ("historical_oracle", "pass4_geo_m03"):
            stream = streams[tier_key]
            strat_res: dict[str, StrategySimulationResult] = {}
            for strat in ("S1", "S2", "S3", "S4"):
                if tier_key == "historical_oracle" and strat == "S1":
                    strat_res[strat] = track1_s1_by_stage[regime]
                elif tier_key == "historical_oracle" and strat == "S2":
                    strat_res[strat] = track1_s2_by_stage[regime]
                else:
                    strat_res[strat] = run_strategy_simulation(
                        g, vpop, snap.task.shelters, stream,
                        strategy=strat,
                        adapter_name=f"{tier_key}_{regime}",
                        corridors=corridors,
                        shared_ctm=sctm_use,
                        origin_fire_s=origin_fire_s,
                        cfg=cfg_locked,
                        monitor_edges=matched_edges,
                        capacity_scale=skw["capacity_scale"],
                        free_flow_speed_scale=skw["free_flow_speed_scale"],
                        per_origin_departure_weights=skw["per_origin_departure_weights"],
                        background_edge_inflow_vph=skw["background_edge_inflow_vph"],
                        background_corridor_paths=skw["background_corridor_paths"],
                    )

            # G_lift (B = 10)
            t_mid = 1800.0 if 1800.0 in stream else sorted(stream.keys())[len(stream) // 2]
            hz_mid = stream[t_mid]
            blk_mid = np.array(
                [hz_mid[e].p_passable_civ < cfg_locked.block_threshold if e in hz_mid else False for e in range(g.n_edges)],
                dtype=bool,
            )
            rev_res = bucket_layered_reverse_routing_tree(
                lifted_use, snap.task.shelters, g.D, hz_mid, cfg=lift_cfg, blocked_mask=blk_mid, origins=list(origin_veh.keys())
            )
            bw_res = bucket_layered_backward_leave_by(
                lifted_use, snap.task.shelters, strat_res["S4"].d_td_civ, hz_mid, cfg=lift_cfg, t_eval_s=t_mid
            )
            cut_alerts = detect_corridor_cut_stranding(
                lifted_use, list(origin_veh.keys()), snap.task.shelters, hz_mid, strat_res["S4"].d_td_civ,
                epoch_t_s=int(t_mid), cfg=lift_cfg,
            )

            # Exact HiGHS TD MILP Rescue (F in {2, 4, 8}) + Greedy (F = 4) + 100% edge certification
            g_van_civ = build_van_passable_graph(
                g, stream, allow_thermal_van_corridors=False, block_threshold=cfg_locked.block_threshold
            )
            g_van_s4 = build_van_passable_graph(
                g, stream, allow_thermal_van_corridors=True, block_threshold=cfg_locked.block_threshold
            )
            greedy_f4_by_strat = {
                s: solve_deadline_aware_rescue(
                    snap, (g_van_s4 if s == "S4" else g_van_civ), strat_res[s].d_td_van,
                    fleet_cfg=fleet_f4, vulnerability_by_node=vuln_by_node,
                )
                for s in ("S1", "S2", "S3", "S4")
            }
            milp_f4_by_strat: dict[str, Any] = {}
            milp_cert_by_strat: dict[str, bool] = {}
            fleet_sweep_s3_s4: dict[str, dict[str, Any]] = {"S3": {}, "S4": {}}

            for s in ("S1", "S2"):
                ml_r = solve_milp_deadline_rescue(
                    snap, g_van_civ, strat_res[s].d_td_van,
                    fleet_cfg=fleet_f4, vulnerability_by_node=vuln_by_node,
                    additional_incumbents=[greedy_f4_by_strat[s].certified_trips],
                )
                milp_f4_by_strat[s] = ml_r
                milp_cert_by_strat[s] = _verify_milp_schedule(snap, g_van_civ, strat_res[s].d_td_van, fleet_f4, ml_r)

            for f_sz in FLEET_F_SWEEP:
                f_cfg = FleetConfig(F=f_sz, C_van=8, tau_load=600, shelter_constrained=False, K=0)
                inc_s3 = [greedy_f4_by_strat["S3"].certified_trips] if f_sz == 4 else None
                inc_s4 = [greedy_f4_by_strat["S4"].certified_trips] if f_sz == 4 else None
                m_s3 = solve_milp_deadline_rescue(
                    snap, g_van_civ, strat_res["S3"].d_td_van,
                    fleet_cfg=f_cfg, vulnerability_by_node=vuln_by_node,
                    additional_incumbents=inc_s3,
                )
                m_s4 = solve_milp_deadline_rescue(
                    snap, g_van_s4, strat_res["S4"].d_td_van,
                    fleet_cfg=f_cfg, vulnerability_by_node=vuln_by_node,
                    baseline_incumbent=m_s3.certified_trips,
                    additional_incumbents=inc_s4,
                )
                ok3 = _verify_milp_schedule(snap, g_van_civ, strat_res["S3"].d_td_van, f_cfg, m_s3)
                ok4 = _verify_milp_schedule(snap, g_van_s4, strat_res["S4"].d_td_van, f_cfg, m_s4)
                fleet_sweep_s3_s4["S3"][f"F={f_sz}"] = _rescue_to_dict(m_s3, ok3)
                fleet_sweep_s3_s4["S4"][f"F={f_sz}"] = _rescue_to_dict(m_s4, ok4)
                if f_sz == 4:
                    milp_f4_by_strat["S3"] = m_s3
                    milp_cert_by_strat["S3"] = ok3
                    milp_f4_by_strat["S4"] = m_s4
                    milp_cert_by_strat["S4"] = ok4

            # Forecast timing-lag shift robustness {-30, 0, +30} min on S3 vs S4
            lag_sweep: dict[str, Any] = {}
            for lm in LAG_SHIFT_MINUTES:
                if lm == 0:
                    s3_l, s4_l = strat_res["S3"], strat_res["S4"]
                else:
                    st_l, _ = perturb_p1_time_shift(stream, float(lm * 60))
                    s3_l = run_strategy_simulation(
                        g, vpop, snap.task.shelters, st_l, strategy="S3",
                        adapter_name=f"{tier_key}_{regime}_lag{lm:+d}m", corridors=corridors, shared_ctm=sctm_use,
                        origin_fire_s=origin_fire_s, cfg=cfg_locked,
                        capacity_scale=skw["capacity_scale"],
                        free_flow_speed_scale=skw["free_flow_speed_scale"],
                        per_origin_departure_weights=skw["per_origin_departure_weights"],
                        background_edge_inflow_vph=skw["background_edge_inflow_vph"],
                        background_corridor_paths=skw["background_corridor_paths"],
                    )
                    s4_l = run_strategy_simulation(
                        g, vpop, snap.task.shelters, st_l, strategy="S4",
                        adapter_name=f"{tier_key}_{regime}_lag{lm:+d}m", corridors=corridors, shared_ctm=sctm_use,
                        origin_fire_s=origin_fire_s, cfg=cfg_locked,
                        capacity_scale=skw["capacity_scale"],
                        free_flow_speed_scale=skw["free_flow_speed_scale"],
                        per_origin_departure_weights=skw["per_origin_departure_weights"],
                        background_edge_inflow_vph=skw["background_edge_inflow_vph"],
                        background_corridor_paths=skw["background_corridor_paths"],
                    )
                lag_sweep[f"lag_{lm:+d}m"] = {
                    "lag_min": lm,
                    "S3_entrapped_veh": s3_l.total_simulated_entrapped_vehicles,
                    "S4_entrapped_veh": s4_l.total_simulated_entrapped_vehicles,
                    "S4_le_S3_pass": bool(s4_l.total_simulated_entrapped_vehicles <= s3_l.total_simulated_entrapped_vehicles + 1.0e-6),
                    "S3_arrived_veh": s3_l.total_arrived_vehicles,
                    "S4_arrived_veh": s4_l.total_arrived_vehicles,
                    "S4_gate_pass_ticks": int(s4_l.gate_pass_ticks),
                    "S4_false_lockouts": int(s4_l.false_last_exit_lockouts),
                    "S3_mass_err": float(s3_l.max_mass_conservation_rel_err),
                    "S4_mass_err": float(s4_l.max_mass_conservation_rel_err),
                    "S3_bg_mass_err": float(s3_l.background_mass_conservation_rel_err),
                    "S4_bg_mass_err": float(s4_l.background_mass_conservation_rel_err),
                }

            det_cf = summarize_counterfactual_detector_impact(
                bundle, strat_res["S1"], strat_res["S3"], strat_res["S4"], track1_eval_s1_by_stage[regime]
            )
            strats_dict = {}
            for s in ("S1", "S2", "S3", "S4"):
                d_s = _strategy_to_dict(strat_res[s], g, {}, milp_f4_by_strat[s], milp_cert_by_strat[s])
                d_s["capacity_scale"] = float(strat_res[s].capacity_scale)
                d_s["free_flow_speed_scale"] = float(strat_res[s].free_flow_speed_scale)
                d_s["background_injected_vehicles"] = float(strat_res[s].background_injected_vehicles)
                d_s["background_arrived_vehicles"] = float(strat_res[s].background_arrived_vehicles)
                d_s["background_stranded_vehicles"] = float(strat_res[s].background_stranded_vehicles)
                d_s["background_mass_conservation_rel_err"] = float(strat_res[s].background_mass_conservation_rel_err)
                strats_dict[s] = d_s

            reg_tiers[tier_key] = {
                "disclaimer": COUNTERFACTUAL_DISCLAIMER,
                "regime": regime,
                "capacity_scale": skw["capacity_scale"],
                "free_flow_speed_scale": skw["free_flow_speed_scale"],
                "strategies": strats_dict,
                "greedy_comparator_F4": {s: _rescue_to_dict(greedy_f4_by_strat[s]) for s in ("S1", "S2", "S3", "S4")},
                "milp_fleet_sweep_S3_S4": fleet_sweep_s3_s4,
                "lag_shift_robustness": lag_sweep,
                "corridor_lift_G_lift_B10": {
                    "eval_tick_s": float(t_mid),
                    "n_risk_buckets": 10,
                    "lifted_nodes": int(lifted_use.n_lift_nodes),
                    "lifted_edges": int(lifted_use.n_lift_edges),
                    "reverse_routing_tree_wall_s": round(float(rev_res.wall_s), 4),
                    "backward_leave_by_wall_s": round(float(bw_res.wall_s), 4),
                    "origins_with_pareto_route": int(len(rev_res.node_best_route_cost)),
                    "cut_stranding_alerts_triggered": int(sum(1 for a in cut_alerts if a.trigger_rescue_dispatch)),
                },
                "detector_station_counterfactual_impact": det_cf,
            }
            print(
                f"  [TRACK 2 {fire_id} | {regime} | {tier_key}] "
                f"S1/S2/S3/S4 ent={strat_res['S1'].total_simulated_entrapped_vehicles:.1f}/"
                f"{strat_res['S2'].total_simulated_entrapped_vehicles:.1f}/"
                f"{strat_res['S3'].total_simulated_entrapped_vehicles:.1f}/"
                f"{strat_res['S4'].total_simulated_entrapped_vehicles:.1f} | "
                f"arr={strat_res['S1'].arrival_rate*100:.1f}%->{strat_res['S4'].arrival_rate*100:.1f}% | "
                f"MILP F4 S3={milp_f4_by_strat['S3'].residents_transported} S4={milp_f4_by_strat['S4'].residents_transported} "
                f"(Gr S4={greedy_f4_by_strat['S4'].residents_transported})",
                flush=True,
            )
        track2_regimes[regime] = reg_tiers

    out = {
        "schema_version": "exp15.ca_fire_lofo_and_stress.v1",
        "generated_utc": utc_now_iso(),
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "biome": bundle["biome"],
        "eval_date_local": bundle["eval_date_local"],
        "sim_start_utc": bundle["sim_start_utc"],
        "horizon_s": bundle["horizon_s"],
        "lofo_calibration": lofo_rec,
        "routine_background_summary": {
            "eval_day_of_week": routine_bg["eval_day_of_week"],
            "routine_days_used": routine_bg["routine_days_used"],
            "N_entry": routine_bg["directions"]["N"]["upstream_boundary_detector"],
            "N_mean_ctm_vph": routine_bg["directions"]["N"]["mean_ctm_inflow_vph"],
            "S_entry": routine_bg["directions"]["S"]["upstream_boundary_detector"],
            "S_mean_ctm_vph": routine_bg["directions"]["S"]["mean_ctm_inflow_vph"],
        },
        "zone_mobilization_waves": zone_mob["waves"],
        "locked_layer3_protocol": {
            "lag_safety_buffer_s": LOCKED_LAG_SAFETY_BUFFER_S,
            "gate_hold_horizon_s": LOCKED_GATE_HOLD_HORIZON_S,
            "n_dispersion_batches": cfg_locked.n_dispersion_batches,
            "gate_prob_threshold": cfg_locked.gate_prob_threshold,
            "zero_per_fire_retuning": True,
        },
        "track1_ablation_ladder": track1_ablation,
        "track2_counterfactual_stress": track2_regimes,
        "wall_s": round(time.perf_counter() - t_start, 2),
    }
    atomic_write_json(out_path, out)
    print(f"[Exp 15] Saved {out_path.relative_to(ROOT)} ({out['wall_s']:.1f}s)", flush=True)
    return out


# ---------------------------------------------------------------------------
# 4. Track 2 Part 2B: Capacity-Sensitivity Sweep on Camp Fire 2018 & Palisades 2025
# ---------------------------------------------------------------------------

def run_capacity_sensitivity_single_fire(fire_id: str, *, resume: bool = True) -> dict[str, Any]:
    ckpt = RESULTS_EXP15 / f"_ckpt_cap_sens_{fire_id}.json"
    if resume and ckpt.exists() and ckpt.stat().st_size > 1000:
        print(f"[Exp 15] Resuming cached {ckpt.relative_to(ROOT)}", flush=True)
        return json.loads(ckpt.read_text(encoding="utf-8"))

    t0 = time.perf_counter()
    print(f"\n================ [Exp 15 Capacity Sweep: {fire_id}] ================", flush=True)
    bundle = load_exp13_camp_bundle() if fire_id == "camp_fire_2018" else load_exp13_la_bundle("palisades_2025")
    snap = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]
    core_origins = bundle.get("core_origins")

    cfg_locked = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): max(1.0, float(pop) / float(cfg_locked.occupancy))
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    origin_fire_s = {
        nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None
    }
    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters,
        max_corridors=cfg_locked.max_corridors, core_origins=core_origins,
    )
    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors,
        dt_s=cfg_locked.dt_s, target_cell_len_m=cfg_locked.target_cell_len_m,
    )
    eval_edges = _compute_eval_edges(g, sctm, corridors)
    ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]
    fleet_f4 = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    lift_cfg = CorridorLiftConfig(n_risk_buckets=10, lag_bound_s=int(LOCKED_LAG_SAFETY_BUFFER_S))
    lifted = build_corridor_lifted_graph(
        g, list(origin_veh.keys()), snap.task.shelters, corridors=corridors, allowed_edges=sctm.allowed_edges
    )

    tiers_out: dict[str, Any] = {}
    for tier_key in ("historical_oracle", "pass4_geo_m03"):
        stream, st_wall, from_ck = _load_or_eval_stream_exp15(
            fire_id, tier_key, bundle["adapters"][tier_key], g, ticks, eval_edges
        )
        print(f"  [{fire_id}/{tier_key}] stream ready ({len(eval_edges)} edges, {st_wall:.2f}s, cached={from_ck})", flush=True)
        g_van_civ = build_van_passable_graph(
            g, stream, allow_thermal_van_corridors=False, block_threshold=cfg_locked.block_threshold
        )
        g_van_s4 = build_van_passable_graph(
            g, stream, allow_thermal_van_corridors=True, block_threshold=cfg_locked.block_threshold
        )

        scales_out: dict[str, Any] = {}
        for cs in CAPACITY_SENSITIVITY_SCALES:
            cs_key = f"cap_{cs:.2f}"
            strat_res: dict[str, StrategySimulationResult] = {}
            for strat in ("S1", "S2", "S3", "S4"):
                strat_res[strat] = run_strategy_simulation(
                    g, vpop, snap.task.shelters, stream,
                    strategy=strat,
                    adapter_name=f"{tier_key}_{cs_key}",
                    corridors=corridors,
                    shared_ctm=sctm,
                    origin_fire_s=origin_fire_s,
                    cfg=cfg_locked,
                    core_origins=core_origins,
                    capacity_scale=cs,
                    free_flow_speed_scale=1.0,
                )

            # Greedy (F=4) + Exact HiGHS TD MILP (F=4, plus F in {2, 4, 8} at tightest 0.65)
            greedy_f4 = {
                s: solve_deadline_aware_rescue(
                    snap, (g_van_s4 if s == "S4" else g_van_civ), strat_res[s].d_td_van,
                    fleet_cfg=fleet_f4, vulnerability_by_node=vuln_by_node,
                )
                for s in ("S1", "S2", "S3", "S4")
            }
            milp_f4: dict[str, Any] = {}
            milp_cert: dict[str, bool] = {}
            fleet_sweep: dict[str, dict[str, Any]] = {"S3": {}, "S4": {}}

            for s in ("S1", "S2"):
                ml_r = solve_milp_deadline_rescue(
                    snap, g_van_civ, strat_res[s].d_td_van,
                    fleet_cfg=fleet_f4, vulnerability_by_node=vuln_by_node,
                    additional_incumbents=[greedy_f4[s].certified_trips],
                )
                milp_f4[s] = ml_r
                milp_cert[s] = _verify_milp_schedule(snap, g_van_civ, strat_res[s].d_td_van, fleet_f4, ml_r)

            f_list = FLEET_F_SWEEP if math.isclose(cs, 0.65) else (4,)
            for f_sz in f_list:
                f_cfg = FleetConfig(F=f_sz, C_van=8, tau_load=600, shelter_constrained=False, K=0)
                inc_s3 = [greedy_f4["S3"].certified_trips] if f_sz == 4 else None
                inc_s4 = [greedy_f4["S4"].certified_trips] if f_sz == 4 else None
                m_s3 = solve_milp_deadline_rescue(
                    snap, g_van_civ, strat_res["S3"].d_td_van,
                    fleet_cfg=f_cfg, vulnerability_by_node=vuln_by_node,
                    additional_incumbents=inc_s3,
                )
                m_s4 = solve_milp_deadline_rescue(
                    snap, g_van_s4, strat_res["S4"].d_td_van,
                    fleet_cfg=f_cfg, vulnerability_by_node=vuln_by_node,
                    baseline_incumbent=m_s3.certified_trips,
                    additional_incumbents=inc_s4,
                )
                ok3 = _verify_milp_schedule(snap, g_van_civ, strat_res["S3"].d_td_van, f_cfg, m_s3)
                ok4 = _verify_milp_schedule(snap, g_van_s4, strat_res["S4"].d_td_van, f_cfg, m_s4)
                fleet_sweep["S3"][f"F={f_sz}"] = _rescue_to_dict(m_s3, ok3)
                fleet_sweep["S4"][f"F={f_sz}"] = _rescue_to_dict(m_s4, ok4)
                if f_sz == 4:
                    milp_f4["S3"] = m_s3
                    milp_cert["S3"] = ok3
                    milp_f4["S4"] = m_s4
                    milp_cert["S4"] = ok4

            # Lag-shift sweep {-30, 0, +30} min on S3 vs S4 at every capacity_scale
            lag_sweep: dict[str, Any] = {}
            for lm in LAG_SHIFT_MINUTES:
                if lm == 0:
                    s3_l, s4_l = strat_res["S3"], strat_res["S4"]
                else:
                    st_l, _ = perturb_p1_time_shift(stream, float(lm * 60))
                    s3_l = run_strategy_simulation(
                        g, vpop, snap.task.shelters, st_l, strategy="S3",
                        adapter_name=f"{tier_key}_{cs_key}_lag{lm:+d}m", corridors=corridors, shared_ctm=sctm,
                        origin_fire_s=origin_fire_s, cfg=cfg_locked, core_origins=core_origins,
                        capacity_scale=cs, free_flow_speed_scale=1.0,
                    )
                    s4_l = run_strategy_simulation(
                        g, vpop, snap.task.shelters, st_l, strategy="S4",
                        adapter_name=f"{tier_key}_{cs_key}_lag{lm:+d}m", corridors=corridors, shared_ctm=sctm,
                        origin_fire_s=origin_fire_s, cfg=cfg_locked, core_origins=core_origins,
                        capacity_scale=cs, free_flow_speed_scale=1.0,
                    )
                lag_sweep[f"lag_{lm:+d}m"] = {
                    "lag_min": lm,
                    "S3_entrapped_veh": s3_l.total_simulated_entrapped_vehicles,
                    "S4_entrapped_veh": s4_l.total_simulated_entrapped_vehicles,
                    "S4_le_S3_pass": bool(s4_l.total_simulated_entrapped_vehicles <= s3_l.total_simulated_entrapped_vehicles + 1.0e-6),
                    "S3_mass_err": float(s3_l.max_mass_conservation_rel_err),
                    "S4_mass_err": float(s4_l.max_mass_conservation_rel_err),
                }

            glift_info = None
            if math.isclose(cs, 0.65):
                t_mid = 1800.0 if 1800.0 in stream else sorted(stream.keys())[len(stream) // 2]
                hz_mid = stream[t_mid]
                blk_mid = np.array(
                    [hz_mid[e].p_passable_civ < cfg_locked.block_threshold if e in hz_mid else False for e in range(g.n_edges)],
                    dtype=bool,
                )
                rev_res = bucket_layered_reverse_routing_tree(
                    lifted, snap.task.shelters, g.D, hz_mid, cfg=lift_cfg, blocked_mask=blk_mid, origins=list(origin_veh.keys())
                )
                bw_res = bucket_layered_backward_leave_by(
                    lifted, snap.task.shelters, strat_res["S4"].d_td_civ, hz_mid, cfg=lift_cfg, t_eval_s=t_mid
                )
                glift_info = {
                    "eval_tick_s": float(t_mid),
                    "reverse_routing_tree_wall_s": round(float(rev_res.wall_s), 4),
                    "backward_leave_by_wall_s": round(float(bw_res.wall_s), 4),
                }

            scales_out[cs_key] = {
                "capacity_scale": cs,
                "strategies": {
                    s: _strategy_to_dict(strat_res[s], g, {}, milp_f4[s], milp_cert[s])
                    for s in ("S1", "S2", "S3", "S4")
                },
                "greedy_comparator_F4": {s: _rescue_to_dict(greedy_f4[s]) for s in ("S1", "S2", "S3", "S4")},
                "milp_fleet_sweep_S3_S4": fleet_sweep,
                "lag_shift_robustness": lag_sweep,
                "corridor_lift_G_lift_B10": glift_info,
            }
            print(
                f"  [CAP-SWEEP {fire_id} | {tier_key} | {cs_key}] "
                f"S1/S2/S3/S4 ent={strat_res['S1'].total_simulated_entrapped_vehicles:.1f}/"
                f"{strat_res['S2'].total_simulated_entrapped_vehicles:.1f}/"
                f"{strat_res['S3'].total_simulated_entrapped_vehicles:.1f}/"
                f"{strat_res['S4'].total_simulated_entrapped_vehicles:.1f} | "
                f"PQ={strat_res['S1'].peak_network_queue_vehicles:.0f}->{strat_res['S4'].peak_network_queue_vehicles:.0f} | "
                f"MILP F4 S3={milp_f4['S3'].residents_transported} S4={milp_f4['S4'].residents_transported} "
                f"(Gr S4={greedy_f4['S4'].residents_transported})",
                flush=True,
            )
        tiers_out[tier_key] = scales_out

    out = {
        "fire_id": fire_id,
        "display_name": bundle.get("display_name", fire_id),
        "n_nodes": g.n_nodes,
        "n_edges": g.n_edges,
        "n_origins": len(origin_veh),
        "disclaimer": COUNTERFACTUAL_DISCLAIMER,
        "tiers": tiers_out,
        "wall_s": round(time.perf_counter() - t0, 2),
    }
    atomic_write_json(ckpt, out)
    return out


# ---------------------------------------------------------------------------
# 5. Contention-Free 1-Core Gate G2 Latency Audit
# ---------------------------------------------------------------------------

def run_g2_1core_latency_audit(*, resume: bool = True) -> dict[str, Any]:
    out_p = RESULTS_EXP15 / "g2_1core_latency_audit.json"
    if resume and out_p.exists() and out_p.stat().st_size > 200:
        print(f"[Exp 15] Resuming cached {out_p.relative_to(ROOT)}", flush=True)
        return json.loads(out_p.read_text(encoding="utf-8"))

    print("\n================ [Exp 15 Gate G2 Contention-Free 1-Core Audit] ================", flush=True)
    lofo_all = json.loads((DATA_EXP15 / "lofo_fundamental_diagram.json").read_text(encoding="utf-8"))
    carr_kernel = json.loads((DATA_EXP15 / "carr_2018_departure_kernel.json").read_text(encoding="utf-8"))
    lift_cfg = CorridorLiftConfig(n_risk_buckets=10, lag_bound_s=int(LOCKED_LAG_SAFETY_BUFFER_S))
    audits: dict[str, Any] = {}

    # 1. CA PeMS fires under A1 and A3 (historical_oracle)
    for fid in CA_FIRES:
        lofo_rec = lofo_all["lofo_by_target_fire"][fid]
        routine_bg = json.loads((DATA_EXP15 / fid / "routine_background_flow.json").read_text(encoding="utf-8"))
        zone_mob = json.loads((DATA_EXP15 / fid / "zone_mobilization.json").read_text(encoding="utf-8"))
        bundle = load_exp14_ca_fire_bundle(fid)
        snap = bundle["snap"]
        g = snap.graph
        vpop = bundle["vpop"]
        matched_edges = [int(m["edge_idx"]) for m in bundle["detectors_snapped"]["matched"]]
        cfg_locked = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
        sh_set = set(snap.task.shelters)
        origin_veh = {int(v): max(1.0, float(p) / float(cfg_locked.occupancy)) for v, p in vpop.items() if float(p) > 0 and int(v) not in sh_set}
        origin_fire_s = {nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None}
        corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors)
        bg_inflow_map = {int(routine_bg["directions"][dr]["upstream_boundary_edge_idx"]): [float(x) for x in routine_bg["directions"][dr]["ctm_background_inflow_vph_5min"]] for dr in ("N", "S")}
        bg_paths_map = {int(routine_bg["directions"][dr]["upstream_boundary_edge_idx"]): [int(e) for e in routine_bg["directions"][dr]["mainline_corridor_edge_indices"]] for dr in ("N", "S")}
        n_steps = max(1, g.H // cfg_locked.dt_s)
        per_origin_w = {
            int(o_str): build_origin_departure_weights_from_kernel(n_steps, cfg_locked.dt_s, float(o_rec["t_order_s"]), carr_kernel)
            for o_str, o_rec in zone_mob["per_origin_node"].items()
            if int(o_str) in origin_veh
        }
        sctm_bg = build_shared_dynamic_ctm_network(
            g, origin_veh, snap.task.shelters, corridors,
            dt_s=cfg_locked.dt_s, target_cell_len_m=cfg_locked.target_cell_len_m,
            extra_monitor_edges=matched_edges, background_corridor_paths=bg_paths_map,
        )
        eval_edges_bg = sorted(set(_compute_eval_edges(g, sctm_bg, corridors)) | set(matched_edges))
        ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]
        stream, _, _ = _load_or_eval_stream_exp15(fid, "historical_oracle", bundle["adapters"]["historical_oracle"], g, ticks, eval_edges_bg)

        lifted = build_corridor_lifted_graph(g, list(origin_veh.keys()), snap.task.shelters, corridors=corridors, allowed_edges=sctm_bg.allowed_edges)
        t_mid = 1800.0 if 1800.0 in stream else sorted(stream.keys())[len(stream) // 2]
        hz_mid = stream[t_mid]
        blk_mid = np.array([hz_mid[e].p_passable_civ < cfg_locked.block_threshold if e in hz_mid else False for e in range(g.n_edges)], dtype=bool)

        for reg in ("A1_lofo_wildfire_fd", "A3_full_physical_hindcast"):
            skw = _stage_sim_kwargs(reg, lofo_rec, bg_inflow_map, bg_paths_map, per_origin_w)
            res4 = run_strategy_simulation(
                g, vpop, snap.task.shelters, stream, strategy="S4",
                adapter_name=f"g2_1core_{reg}", corridors=corridors, shared_ctm=sctm_bg,
                origin_fire_s=origin_fire_s, cfg=cfg_locked,
                capacity_scale=skw["capacity_scale"], free_flow_speed_scale=skw["free_flow_speed_scale"],
                per_origin_departure_weights=skw["per_origin_departure_weights"],
                background_edge_inflow_vph=skw["background_edge_inflow_vph"],
                background_corridor_paths=skw["background_corridor_paths"],
            )
            gl_walls = [
                float(bucket_layered_reverse_routing_tree(lifted, snap.task.shelters, g.D, hz_mid, cfg=lift_cfg, blocked_mask=blk_mid, origins=list(origin_veh.keys())).wall_s)
                for _ in range(3)
            ]
            key = f"{fid}__{reg}"
            audits[key] = {
                "fire_id": fid,
                "regime": reg,
                "n_edges": g.n_edges,
                "s4_update_median_s": round(float(res4.routing_update_median_s), 5),
                "s4_update_p95_s": round(float(res4.routing_update_p95_s), 5),
                "s4_update_max_s": round(float(res4.routing_update_max_s), 5),
                "glift_reverse_median_s": round(float(np.median(gl_walls)), 5),
                "glift_reverse_max_s": round(float(np.max(gl_walls)), 5),
                "g2_s4_pass": bool(res4.routing_update_max_s <= 10.0),
                "g2_glift_pass": bool(float(np.max(gl_walls)) <= 1.0),
            }
            print(f"  [G2 1-CORE {key}] S4 max={audits[key]['s4_update_max_s']:.4f}s, G_lift max={audits[key]['glift_reverse_max_s']:.4f}s", flush=True)

    # 2. Camp Fire 2018 & Palisades 2025 at tightest capacity_scale = 0.65
    for fid in CAPACITY_SENSITIVITY_FIRES:
        bundle = load_exp13_camp_bundle() if fid == "camp_fire_2018" else load_exp13_la_bundle("palisades_2025")
        snap = bundle["snap"]
        g = snap.graph
        vpop = bundle["vpop"]
        core_origins = bundle.get("core_origins")
        cfg_locked = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
        sh_set = set(snap.task.shelters)
        origin_veh = {int(v): max(1.0, float(p) / float(cfg_locked.occupancy)) for v, p in vpop.items() if float(p) > 0 and int(v) not in sh_set}
        origin_fire_s = {nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None}
        corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors, core_origins=core_origins)
        sctm = build_shared_dynamic_ctm_network(g, origin_veh, snap.task.shelters, corridors, dt_s=cfg_locked.dt_s, target_cell_len_m=cfg_locked.target_cell_len_m)
        eval_edges = _compute_eval_edges(g, sctm, corridors)
        ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]
        stream, _, _ = _load_or_eval_stream_exp15(fid, "historical_oracle", bundle["adapters"]["historical_oracle"], g, ticks, eval_edges)
        res4 = run_strategy_simulation(
            g, vpop, snap.task.shelters, stream, strategy="S4",
            adapter_name="g2_1core_cap065", corridors=corridors, shared_ctm=sctm,
            origin_fire_s=origin_fire_s, cfg=cfg_locked, core_origins=core_origins,
            capacity_scale=0.65, free_flow_speed_scale=1.0,
        )
        lifted = build_corridor_lifted_graph(g, list(origin_veh.keys()), snap.task.shelters, corridors=corridors, allowed_edges=sctm.allowed_edges)
        t_mid = 1800.0 if 1800.0 in stream else sorted(stream.keys())[len(stream) // 2]
        hz_mid = stream[t_mid]
        blk_mid = np.array([hz_mid[e].p_passable_civ < cfg_locked.block_threshold if e in hz_mid else False for e in range(g.n_edges)], dtype=bool)
        gl_walls = [
            float(bucket_layered_reverse_routing_tree(lifted, snap.task.shelters, g.D, hz_mid, cfg=lift_cfg, blocked_mask=blk_mid, origins=list(origin_veh.keys())).wall_s)
            for _ in range(3)
        ]
        key = f"{fid}__cap_0.65"
        audits[key] = {
            "fire_id": fid,
            "regime": "cap_0.65",
            "n_edges": g.n_edges,
            "s4_update_median_s": round(float(res4.routing_update_median_s), 5),
            "s4_update_p95_s": round(float(res4.routing_update_p95_s), 5),
            "s4_update_max_s": round(float(res4.routing_update_max_s), 5),
            "glift_reverse_median_s": round(float(np.median(gl_walls)), 5),
            "glift_reverse_max_s": round(float(np.max(gl_walls)), 5),
            "g2_s4_pass": bool(res4.routing_update_max_s <= 10.0),
            "g2_glift_pass": bool(float(np.max(gl_walls)) <= 1.0),
        }
        print(f"  [G2 1-CORE {key}] S4 max={audits[key]['s4_update_max_s']:.4f}s, G_lift max={audits[key]['glift_reverse_max_s']:.4f}s", flush=True)

    out = {
        "schema_version": "exp15.g2_1core_latency_audit.v1",
        "generated_utc": utc_now_iso(),
        "thread_pinning": "OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1",
        "budget_s4_max_s": 10.0,
        "budget_glift_max_s": 1.0,
        "all_g2_pass": all(v["g2_s4_pass"] and v["g2_glift_pass"] for v in audits.values()),
        "max_s4_update_s": round(max(v["s4_update_max_s"] for v in audits.values()), 5),
        "max_glift_reverse_s": round(max(v["glift_reverse_max_s"] for v in audits.values()), 5),
        "audits": audits,
    }
    atomic_write_json(out_p, out)
    return out


# ---------------------------------------------------------------------------
# 6. Master Aggregator & Gate G1-G4 Verification
# ---------------------------------------------------------------------------

def aggregate_all_exp15(
    ca_results: dict[str, dict[str, Any]],
    cap_sens: dict[str, Any],
    g2_audit: dict[str, Any],
) -> dict[str, Any]:
    # Pooled 64-station Track 1 ablation summary for S1 and S2 across A0..A3 (+ A3b)
    pooled_t1: dict[str, dict[str, Any]] = {}
    for stage in ABLATION_STAGES:
        pooled_t1[stage] = {}
        for strat in ("S1", "S2"):
            all_st = []
            dir_maes = []
            for fid in CA_FIRES:
                ev = ca_results[fid]["track1_ablation_ladder"][stage][strat]
                all_st.extend(ev["per_station_all"])
                dir_maes.append(ev["corridor_direction_flow_shares"]["direction_flow_share_mae"])
            rmses = [x["speed_rmse_kmh"] for x in all_st]
            min_errs = [abs(x["min_speed_err_kmh"]) for x in all_st]
            flw_sp = [x["norm_flow_spearman"] for x in all_st if x["norm_flow_spearman"] is not None]
            spd_sp = [x["speed_spearman"] for x in all_st if x["speed_spearman"] is not None]
            oerr_ff = [x["onset_err_fixed_ff_min"] for x in all_st if x["onset_err_fixed_ff_min"] is not None]
            aoerr_ff = [abs(e) for e in oerr_ff]
            oerr_p95 = [x["onset_err_p95_min"] for x in all_st if x["onset_err_p95_min"] is not None]
            aoerr_p95 = [abs(e) for e in oerr_p95]
            pooled_t1[stage][strat] = {
                "n_stations": len(all_st),
                "n_obs_congested": sum(1 for x in all_st if x["obs_congested"]),
                "n_sim_congested_fixed_ff": sum(1 for x in all_st if x["sim_congested_fixed_ff"]),
                "n_both_congested_fixed_ff": len(oerr_ff),
                "n_sim_congested_p95": sum(1 for x in all_st if x["sim_congested_p95"]),
                "n_both_congested_p95": len(oerr_p95),
                "speed_rmse_kmh_median": round(float(np.median(rmses)), 2),
                "speed_rmse_kmh_iqr": [round(float(np.percentile(rmses, 25)), 2), round(float(np.percentile(rmses, 75)), 2)],
                "speed_rmse_kmh_mean": round(float(np.mean(rmses)), 2),
                "min_speed_mae_kmh": round(float(np.mean(min_errs)), 2),
                "dir_flow_share_mae_mean": round(float(np.mean(dir_maes)), 4),
                "norm_flow_spearman_median": round(float(np.median(flw_sp)), 4) if flw_sp else None,
                "n_valid_flow_corr": len(flw_sp),
                "speed_spearman_median": round(float(np.median(spd_sp)), 4) if spd_sp else None,
                "onset_err_fixed_ff_min_median": round(float(np.median(oerr_ff)), 1) if oerr_ff else None,
                "onset_abs_err_fixed_ff_min_median": round(float(np.median(aoerr_ff)), 1) if aoerr_ff else None,
                "onset_err_p95_min_median": round(float(np.median(oerr_p95)), 1) if oerr_p95 else None,
                "onset_abs_err_p95_min_median": round(float(np.median(aoerr_p95)), 1) if aoerr_p95 else None,
            }

    # Verify Gates G1, G2, G3, G4 exhaustively across ALL runs
    max_mass_err = 0.0
    max_bg_mass_err = 0.0
    fifo_total = 0
    mono_total = 0
    lockout_total = 0
    van_entrap_total = 0
    milp_cert_ok = 0
    milp_cert_tot = 0
    lag_pass = 0
    lag_tot = 0
    milp_s4_ge_s3_pass = 0
    milp_s4_ge_s3_tot = 0
    milp_ge_greedy_pass = 0
    milp_ge_greedy_tot = 0

    def _audit_block(blk: dict[str, Any]) -> None:
        nonlocal max_mass_err, max_bg_mass_err, fifo_total, mono_total, lockout_total
        nonlocal van_entrap_total, milp_cert_ok, milp_cert_tot, lag_pass, lag_tot
        nonlocal milp_s4_ge_s3_pass, milp_s4_ge_s3_tot, milp_ge_greedy_pass, milp_ge_greedy_tot

        for s in ("S1", "S2", "S3", "S4"):
            st = blk["strategies"][s]
            inv = st["invariants_and_runtime"]
            max_mass_err = max(max_mass_err, float(inv["max_mass_conservation_rel_err"]))
            max_bg_mass_err = max(max_bg_mass_err, float(st.get("background_mass_conservation_rel_err", 0.0)))
            fifo_total += int(inv["fifo_violations_civ"]) + int(inv["fifo_violations_van"])
            mono_total += int(inv["monotonicity_violations"])
            lockout_total += int(inv["false_last_exit_lockouts"])
            r_m = st["assisted_rescue_milp_F4_C8_tau600"]
            van_entrap_total += int(r_m["van_entrapments"])
            milp_cert_tot += 1
            if r_m.get("independent_edge_cert_ok") is True:
                milp_cert_ok += 1
            r_g = blk["greedy_comparator_F4"][s]
            van_entrap_total += int(r_g["van_entrapments"])
            milp_ge_greedy_tot += 1
            if int(r_m["residents_transported"]) >= int(r_g["residents_transported"]):
                milp_ge_greedy_pass += 1

        for fk in blk["milp_fleet_sweep_S3_S4"]["S3"].keys():
            r3 = blk["milp_fleet_sweep_S3_S4"]["S3"][fk]
            r4 = blk["milp_fleet_sweep_S3_S4"]["S4"][fk]
            milp_s4_ge_s3_tot += 1
            if int(r4["residents_transported"]) >= int(r3["residents_transported"]):
                milp_s4_ge_s3_pass += 1
            milp_cert_tot += 2
            milp_cert_ok += int(r3.get("independent_edge_cert_ok") is True) + int(r4.get("independent_edge_cert_ok") is True)
            van_entrap_total += int(r3["van_entrapments"]) + int(r4["van_entrapments"])

        for lrec in blk["lag_shift_robustness"].values():
            lag_tot += 1
            if lrec["S4_le_S3_pass"]:
                lag_pass += 1
            max_mass_err = max(max_mass_err, float(lrec["S3_mass_err"]), float(lrec["S4_mass_err"]))
            max_bg_mass_err = max(max_bg_mass_err, float(lrec.get("S3_bg_mass_err", 0.0)), float(lrec.get("S4_bg_mass_err", 0.0)))

    # Audit Track 1 runs
    for fid in CA_FIRES:
        for stage in ABLATION_STAGES:
            for strat in ("S1", "S2"):
                ev = ca_results[fid]["track1_ablation_ladder"][stage][strat]
                max_mass_err = max(max_mass_err, float(ev["max_mass_conservation_rel_err"]))
                max_bg_mass_err = max(max_bg_mass_err, float(ev["background_mass_conservation_rel_err"]))
                fifo_total += int(ev["fifo_violations_civ"]) + int(ev["fifo_violations_van"])
        # Audit Track 2 Part 2A (A1 and A3)
        for reg in ("A1_lofo_wildfire_fd", "A3_full_physical_hindcast"):
            for tk in ("historical_oracle", "pass4_geo_m03"):
                _audit_block(ca_results[fid]["track2_counterfactual_stress"][reg][tk])

    # Audit Track 2 Part 2B (Camp & Palisades capacity sweep)
    for fid in CAPACITY_SENSITIVITY_FIRES:
        for tk in ("historical_oracle", "pass4_geo_m03"):
            for cs_key, blk in cap_sens["fires"][fid]["tiers"][tk].items():
                _audit_block(blk)

    g1_pass = (
        max_mass_err < 1.0e-12
        and max_bg_mass_err < 1.0e-12
        and fifo_total == 0
        and mono_total == 0
        and lockout_total == 0
        and van_entrap_total == 0
        and milp_cert_ok == milp_cert_tot
    )
    g2_pass = bool(g2_audit["all_g2_pass"])
    g3_pass = (
        lag_pass == lag_tot
        and milp_s4_ge_s3_pass == milp_s4_ge_s3_tot
        and milp_ge_greedy_pass == milp_ge_greedy_tot
    )
    g4_pass = all(
        pooled_t1[st][s]["n_stations"] == 64
        for st in PRIMARY_ABLATION_STAGES
        for s in ("S1", "S2")
    )

    out = {
        "schema_version": "exp15.all_summary.v1",
        "generated_utc": utc_now_iso(),
        "protocol_path": "results_exp15/PROTOCOL_EXP15_LOFO_HINDCAST_AND_CAPACITY_STRESS.md",
        "disclaimer": COUNTERFACTUAL_DISCLAIMER,
        "gates": {
            "G1_invariants": {
                "pass": g1_pass,
                "max_mass_conservation_rel_err": max_mass_err,
                "max_background_mass_conservation_rel_err": max_bg_mass_err,
                "fifo_violations_total": fifo_total,
                "monotonicity_violations_total": mono_total,
                "false_last_exit_lockouts_total": lockout_total,
                "van_entrapments_total": van_entrap_total,
                "milp_edge_certified_passed": milp_cert_ok,
                "milp_edge_certified_total": milp_cert_tot,
            },
            "G2_1core_latency": {
                "pass": g2_pass,
                "max_s4_update_s": g2_audit["max_s4_update_s"],
                "max_glift_reverse_s": g2_audit["max_glift_reverse_s"],
            },
            "G3_safety_and_milp_dominance": {
                "pass": g3_pass,
                "lag_shift_S4_le_S3_passed": lag_pass,
                "lag_shift_S4_le_S3_total": lag_tot,
                "milp_S4_ge_S3_passed": milp_s4_ge_s3_pass,
                "milp_S4_ge_S3_total": milp_s4_ge_s3_tot,
                "milp_ge_greedy_F4_passed": milp_ge_greedy_pass,
                "milp_ge_greedy_F4_total": milp_ge_greedy_tot,
            },
            "G4_unfiltered_64_station_reporting": {
                "pass": g4_pass,
                "total_matched_stations": 64,
            },
            "all_gates_pass": bool(g1_pass and g2_pass and g3_pass and g4_pass),
        },
        "track1_pooled_64_station_ablation": pooled_t1,
    }
    atomic_write_json(RESULTS_EXP15 / "all_exp15_summary.json", out)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Experiment 15 Phase B Runner")
    ap.add_argument("--fires", nargs="*", default=list(CA_FIRES))
    ap.add_argument("--cap-fires", nargs="*", default=list(CAPACITY_SENSITIVITY_FIRES))
    ap.add_argument("--only-ca", action="store_true", help="Run only specified CA fires (useful for timing 1 fire)")
    ap.add_argument("--only-cap-sweep", action="store_true")
    ap.add_argument("--only-g2", action="store_true")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--no-resume", action="store_true")
    args = ap.parse_args()
    resume = not args.no_resume

    RESULTS_EXP15.mkdir(parents=True, exist_ok=True)
    t_all = time.perf_counter()

    if args.only_g2:
        run_g2_1core_latency_audit(resume=resume)
        return

    ca_results: dict[str, dict[str, Any]] = {}
    if not args.only_cap_sweep:
        if args.workers > 1 and len(args.fires) > 1:
            with ProcessPoolExecutor(max_workers=min(args.workers, len(args.fires))) as ex:
                futs = {ex.submit(run_single_ca_fire_exp15, fid, resume=resume): fid for fid in args.fires}
                for fut in as_completed(futs):
                    fid = futs[fut]
                    ca_results[fid] = fut.result()
        else:
            for fid in args.fires:
                ca_results[fid] = run_single_ca_fire_exp15(fid, resume=resume)

    if args.only_ca:
        print(f"\n[Exp 15 --only-ca] Finished in {time.perf_counter() - t_all:.1f}s", flush=True)
        return

    cap_fires_out: dict[str, Any] = {}
    if args.workers > 1 and len(args.cap_fires) > 1:
        with ProcessPoolExecutor(max_workers=min(args.workers, len(args.cap_fires))) as ex:
            futs = {ex.submit(run_capacity_sensitivity_single_fire, fid, resume=resume): fid for fid in args.cap_fires}
            for fut in as_completed(futs):
                fid = futs[fut]
                cap_fires_out[fid] = fut.result()
    else:
        for fid in args.cap_fires:
            cap_fires_out[fid] = run_capacity_sensitivity_single_fire(fid, resume=resume)

    cap_sens = {
        "schema_version": "exp15.capacity_sensitivity_camp_palisades.v1",
        "generated_utc": utc_now_iso(),
        "disclaimer": COUNTERFACTUAL_DISCLAIMER,
        "capacity_scales": list(CAPACITY_SENSITIVITY_SCALES),
        "fires": {fid: cap_fires_out[fid] for fid in CAPACITY_SENSITIVITY_FIRES if fid in cap_fires_out},
    }
    atomic_write_json(RESULTS_EXP15 / "capacity_sensitivity_camp_palisades.json", cap_sens)

    if args.only_cap_sweep:
        print(f"\n[Exp 15 --only-cap-sweep] Finished in {time.perf_counter() - t_all:.1f}s", flush=True)
        return

    # Load all CA fire results if partial subset was requested
    for fid in CA_FIRES:
        if fid not in ca_results:
            ca_results[fid] = json.loads((RESULTS_EXP15 / fid / "summary.json").read_text(encoding="utf-8"))

    g2_audit = run_g2_1core_latency_audit(resume=resume)
    summary = aggregate_all_exp15(ca_results, cap_sens, g2_audit)
    print(
        f"\n[Exp 15 COMPLETE] Total wall={time.perf_counter() - t_all:.1f}s | "
        f"Gates: G1={summary['gates']['G1_invariants']['pass']} "
        f"G2={summary['gates']['G2_1core_latency']['pass']} "
        f"G3={summary['gates']['G3_safety_and_milp_dominance']['pass']} "
        f"G4={summary['gates']['G4_unfiltered_64_station_reporting']['pass']}",
        flush=True,
    )


if __name__ == "__main__":
    main()
