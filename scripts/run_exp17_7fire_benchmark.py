#!/usr/bin/env python3
"""Experiment 17 Runner 1: Unified 7-Fire Dual-Map Benchmark (Axes 1, 2, 3B, and 4).

Executes the pre-registered Experiment 17 protocol (`results_exp17/PROTOCOL_EXP17_DUAL_MAP.md`)
across all 7 unified Exp 13 wildfires (`camp_fire_2018`, `palisades_2025`, `eaton_2025`,
`lahaina_2023`, `uiseong_yeongdeok_2025`, `uljin_samcheok_2022`, `gangneung_2023`) under BOTH
`historical_oracle` and `pass4_geo_m03`:
  - Phase A (strictly sequential 1-core contention-free):
      * Compression ratios (`|V_traffic|/|V_detail|`, `|E_traffic|/|E_detail|`, `|C_traffic|/|C_full|`)
      * Single-core coupled `G_traffic <-> G_detail` routing + leave-by latency (Gate G2, 5 repeats)
      * Joint multi-shelter time-expanded Dinic max-flow speedup (`G_traffic` vs `G_detail`)
      * Axis 2 free-flow leave-by fidelity & 0.0% unsafe overestimate check
  - Phase B (multi-fire parallel workers, 1-thread pinned per worker):
      * Zero-self-scoring identical-physics `Ref_Full` CTM replay (`S1`, `S2`, `S3`, `S4`) across
        `Ref_Full`, `Arm_0_OSM_Tag`, `Arm_A_Pure_Trunk`, `Arm_B_Macro_Shortcuts`, `Arm_C_Conditional_Hybrid`
      * Axis 2 congested fixed-FIFO leave-by fidelity & 0.0% unsafe overestimate check
      * Axis 3B residential side-street rat-running volume, hazard exposure & stranding
      * Axis 4 `S3`/`S4` Exact HiGHS TD-MILP door-to-door assisted rescue (`F = 4`) on full `G_detail`
        + dual-projected van-routing certification check

All outputs are strictly model outputs on reconstructed fire timing in simulated scenarios.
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

import argparse
import json
import math
import pickle
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json  # noqa: E402
from scripts.run_exp13_unified_benchmark import (  # noqa: E402
    ALL_SEVEN_FIRES,
    _compute_eval_edges,
    _rescue_to_dict,
    _verify_milp_schedule,
    load_exp13_fire_bundle,
    make_exp13_locked_router_config,
)
from src.dynamic_router import (  # noqa: E402
    DynamicEvacuationRouter,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    solve_milp_deadline_rescue,
)
from src.exp9_common import utc_now_iso  # noqa: E402
from src.exp17_dual_map_coupling import (  # noqa: E402
    ALL_COMPARATORS,
    ARMS,
    DualMapReplayResult,
    benchmark_single_core_coupled_latency,
    build_all_four_arms,
    build_dual_projected_van_td,
    build_master_ref_full_ctm_network,
    run_dual_map_ref_full_replay,
    solve_dual_map_joint_flow,
    solve_dual_map_leave_by,
    solve_exact_full_leave_by,
    solve_joint_te_max_flow,
)
from src.fleet import FleetConfig  # noqa: E402
from src.hazard_interface import EdgeHazardState  # noqa: E402

RESULTS_EXP17 = ROOT / "results_exp17"
STREAM_CACHE_EXP17 = RESULTS_EXP17 / "_stream_cache"
PER_FIRE_CACHE = RESULTS_EXP17 / "_per_fire_cache"
READONLY_STREAM_CACHES = (
    ROOT / "results_exp15" / "_stream_cache",
    ROOT / "results_exp14" / "_stream_cache",
)

TOPOLOGY_CLASS: dict[str, str] = {
    "camp_fire_2018": "WUI_Canyon",
    "palisades_2025": "WUI_Canyon",
    "eaton_2025": "Urban_Grid",
    "lahaina_2023": "Urban_Grid",
    "gangneung_2023": "Urban_Grid",
    "uiseong_yeongdeok_2025": "Rural_Mountain_Valley",
    "uljin_samcheok_2022": "Rural_Mountain_Valley",
}

TIERS_EXP17: tuple[str, ...] = ("historical_oracle", "pass4_geo_m03")
STRATEGIES: tuple[str, ...] = ("S1", "S2", "S3", "S4")
FLEET_CFG_F4 = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)


def _load_or_eval_stream_exp17(
    fire_id: str,
    tier_key: str,
    adapter: Any,
    g: Any,
    ticks: Sequence[float],
    eval_edges: Sequence[int],
) -> tuple[dict[float, dict[int, EdgeHazardState]], float, bool]:
    STREAM_CACHE_EXP17.mkdir(parents=True, exist_ok=True)
    eval_set = sorted(set(int(e) for e in eval_edges))
    ck17 = STREAM_CACHE_EXP17 / f"{fire_id}__{tier_key}__t{len(ticks)}_e{len(eval_set)}.pkl"
    if ck17.exists() and ck17.stat().st_size > 100:
        t0 = time.perf_counter()
        with ck17.open("rb") as f:
            st = pickle.load(f)
        return st, time.perf_counter() - t0, True

    # Read-only reuse of Exp 14/15 cached streams when available (evaluating only missing delta edges)
    for ro_dir in READONLY_STREAM_CACHES:
        if not ro_dir.exists():
            continue
        for ck_ro in sorted(ro_dir.glob(f"{fire_id}__{tier_key}__t{len(ticks)}_e*.pkl")):
            try:
                t0 = time.perf_counter()
                with ck_ro.open("rb") as f:
                    st_ro = pickle.load(f)
                t_sample = next(iter(st_ro.keys()))
                cached_edges = set(int(e) for e in st_ro[t_sample].keys())
                missing = sorted(set(eval_set) - cached_edges)
                if not missing:
                    return st_ro, time.perf_counter() - t0, True
                st_extra = adapter.evaluate_stream(g, ticks, edge_ids=missing)
                merged: dict[float, dict[int, EdgeHazardState]] = {}
                for tk in ticks:
                    dm = dict(st_ro[float(tk)])
                    dm.update(st_extra[float(tk)])
                    merged[float(tk)] = dm
                wall = time.perf_counter() - t0
                tmp = ck17.with_suffix(".pkl.tmp")
                with tmp.open("wb") as f:
                    pickle.dump(merged, f, protocol=pickle.HIGHEST_PROTOCOL)
                tmp.replace(ck17)
                return merged, wall, False
            except Exception:
                pass

    t0 = time.perf_counter()
    st = adapter.evaluate_stream(g, ticks, edge_ids=eval_set)
    wall = time.perf_counter() - t0
    tmp = ck17.with_suffix(".pkl.tmp")
    with tmp.open("wb") as f:
        pickle.dump(st, f, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(ck17)
    return st, wall, False


def _compare_leave_by(
    lb_dual_nodes: Sequence[int],
    lb_full_nodes: Sequence[int],
    origins: Sequence[int],
) -> dict[str, Any]:
    """Axis 2 leave-by fidelity and strict conservatism audit across all nodes & all origins."""
    n_nodes = len(lb_full_nodes)
    unsafe_all_nodes = sum(1 for v in range(n_nodes) if lb_dual_nodes[v] > lb_full_nodes[v])
    unsafe_origins = sum(1 for o in origins if lb_dual_nodes[o] > lb_full_nodes[o])
    full_feas_origs = [o for o in origins if lb_full_nodes[o] >= 0]
    dual_feas_origs = [o for o in full_feas_origs if lb_dual_nodes[o] >= 0]
    false_disc = len(full_feas_origs) - len(dual_feas_origs)
    abs_devs_min = [abs(lb_full_nodes[o] - lb_dual_nodes[o]) / 60.0 for o in dual_feas_origs]
    exact_0s = sum(1 for o in dual_feas_origs if lb_dual_nodes[o] == lb_full_nodes[o])
    return {
        "n_origins_total": len(origins),
        "n_origins_full_feasible": len(full_feas_origs),
        "n_origins_dual_feasible": len(dual_feas_origs),
        "false_disconnected_origins": int(false_disc),
        "exact_0s_match_count": int(exact_0s),
        "exact_0s_match_pct": round(100.0 * exact_0s / max(1, len(full_feas_origs)), 2),
        "median_abs_dev_min": round(float(np.median(abs_devs_min)), 3) if abs_devs_min else None,
        "p95_abs_dev_min": round(float(np.percentile(abs_devs_min, 95)), 3) if abs_devs_min else None,
        "max_abs_dev_min": round(float(np.max(abs_devs_min)), 3) if abs_devs_min else None,
        "unsafe_overestimates_all_nodes": int(unsafe_all_nodes),
        "unsafe_overestimates_origins": int(unsafe_origins),
        "unsafe_overestimate_pct": round(100.0 * unsafe_origins / max(1, len(origins)), 4),
    }


def _replay_to_dict(rep: DualMapReplayResult) -> dict[str, Any]:
    s = rep.sim
    return {
        "arm": rep.arm,
        "strategy": rep.strategy,
        "adapter_name": rep.adapter_name,
        "total_demand_vehicles": s.total_demand_vehicles,
        "total_injected_vehicles": s.total_injected_vehicles,
        "total_arrived_vehicles": s.total_arrived_vehicles,
        "arrival_rate": s.arrival_rate,
        "total_remaining_vehicles": s.total_remaining_vehicles,
        "total_simulated_entrapped_vehicles": s.total_simulated_entrapped_vehicles,
        "fire_stranded_in_cells_vehicles": s.fire_stranded_in_cells_vehicles,
        "origin_buf_stranded_vehicles": s.origin_buf_stranded_vehicles,
        "uninjected_burned_demand_vehicles": s.uninjected_burned_demand_vehicles,
        "hazard_exposure_veh_h": round(s.hazard_exposure_veh_s / 3600.0, 2),
        "high_risk_exposure_veh_h": round(s.high_risk_exposure_veh_s / 3600.0, 2),
        "peak_network_queue_vehicles": s.peak_network_queue_vehicles,
        "peak_queue_time_s": s.peak_queue_time_s,
        "mean_peak_multiplier_loaded": s.mean_peak_multiplier_loaded,
        "max_travel_time_multiplier": s.max_travel_time_multiplier,
        "spillback_junction_steps": s.spillback_junction_steps,
        "corridor_entropy_bits": s.corridor_entropy_bits,
        "route_switches_total": s.route_switches_total,
        "last_exit_protection_activations": s.last_exit_protection_activations,
        "false_last_exit_lockouts": s.false_last_exit_lockouts,
        "human_review_ticks": s.human_review_ticks,
        "gate_pass_ticks": s.gate_pass_ticks,
        "reservation_releases": s.reservation_releases,
        "max_mass_conservation_rel_err": s.max_mass_conservation_rel_err,
        "fifo_violations_civ": s.fifo_violations_civ,
        "fifo_violations_van": s.fifo_violations_van,
        "monotonicity_violations": s.monotonicity_violations,
        "residential_shortcut_cell_veh_h": rep.residential_shortcut_cell_veh_h,
        "residential_shortcut_cell_hazard_veh_h": rep.residential_shortcut_cell_hazard_veh_h,
        "residential_shortcut_cell_high_risk_veh_h": rep.residential_shortcut_cell_high_risk_veh_h,
        "residential_shortcut_cell_stranded_veh": rep.residential_shortcut_cell_stranded_veh,
        "shortcut_assigned_veh_h": rep.shortcut_assigned_veh_h,
        "cohorts_using_shortcut_ticks": rep.cohorts_using_shortcut_ticks,
        "shortcut_unlock_ticks_total": rep.shortcut_unlock_ticks_total,
        "unrouted_severed_origins_t0": rep.unrouted_severed_origins_t0,
        "unrouted_severed_origins_peak": rep.unrouted_severed_origins_peak,
        "unrouted_severed_veh": rep.unrouted_severed_veh,
        "coupled_tick_median_ms": rep.coupled_tick_median_ms,
        "coupled_tick_p95_ms": rep.coupled_tick_p95_ms,
        "coupled_tick_max_ms": rep.coupled_tick_max_ms,
        "sim_wall_s": s.sim_wall_s,
    }


# ---------------------------------------------------------------------------
# Phase A: Strictly Sequential 1-Core Contention-Free Axis 1 & Axis 2 (Free-Flow)
# ---------------------------------------------------------------------------

def run_phase_a_1core_single_fire(fire_id: str, *, n_repeats: int = 5) -> dict[str, Any]:
    """Contention-free 1-core Axis 1 (compression, live latency, joint TE flow) + Axis 2 free-flow."""
    print(f"[Phase A 1-core] {fire_id} ...", flush=True)
    b = load_exp13_fire_bundle(fire_id)
    snap = b["snap"]
    g = snap.graph
    sh_list = sorted(set(snap.task.shelters))
    sh_set = set(sh_list)
    occ = float(b["occupancy"])
    origin_veh = {int(o): max(1.0, float(p) / occ) for o, p in b["vpop"].items() if p > 0 and o not in sh_set}
    origins = sorted(origin_veh.keys())
    cfg = make_exp13_locked_router_config(t_mob_s=int(b["t_mob_s"]), occupancy=occ)
    corridors = enumerate_exit_corridors(g, origins, sh_list, max_corridors=cfg.max_corridors)

    arms = build_all_four_arms(g, origin_veh, sh_list, depots=[snap.task.depot], corridors=corridors)
    ref_ctm, _ = build_master_ref_full_ctm_network(
        g, origin_veh, sh_list, corridors, arms, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )
    n_cells_ref = len(ref_ctm.cells)

    # Cell compression on G_traffic for each arm
    cell_comp: dict[str, dict[str, Any]] = {}
    for arm, skel in arms.items():
        gt = skel.g_traffic
        if gt.n_edges > 0 and skel.shelters_traffic:
            p_dem: dict[int, float] = defaultdict(float)
            for o, d in origin_veh.items():
                ol = skel.origin_portal_links.get(o, [])
                if ol and ol[0][0] in skel.detail_to_traffic_node:
                    p_dem[skel.detail_to_traffic_node[ol[0][0]]] += d
            if p_dem:
                t_corrs = enumerate_exit_corridors(gt, sorted(p_dem.keys()), skel.shelters_traffic, max_corridors=12)
                ctm_t = build_shared_dynamic_ctm_network(
                    gt, p_dem, skel.shelters_traffic, t_corrs, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
                )
                n_ct = len(ctm_t.cells)
            else:
                n_ct = 0
        else:
            n_ct = 0
        cell_comp[arm] = {
            **skel.compression_stats,
            "ref_full_ctm_cells": n_cells_ref,
            "traffic_ctm_cells": n_ct,
            "cell_ratio": round(n_ct / max(1, n_cells_ref), 5),
            "cell_reduction_pct": round(100.0 * (1.0 - n_ct / max(1, n_cells_ref)), 2),
            "build_wall_s": skel.build_wall_s,
        }

    # Reference full-graph 1-core S4 routing + full leave-by latency (apples-to-apples comparator)
    hz0 = b["adapters"]["historical_oracle"].evaluate_stream(g, [0.0])[0.0]
    full_router = DynamicEvacuationRouter(
        g, origin_veh, sh_list, strategy="S4", corridors=corridors, cfg=cfg, allowed_edges=ref_ctm.allowed_edges
    )
    full_router.compute_routing_update(0.0, hz0)
    solve_exact_full_leave_by(g, sh_list)
    ref_tot_ms: list[float] = []
    ref_rt_ms: list[float] = []
    ref_lb_ms: list[float] = []
    for r in range(n_repeats):
        t0 = time.perf_counter()
        rep_r = full_router.compute_routing_update(1800.0 + r * 300.0, hz0)
        _, _, lb_w = solve_exact_full_leave_by(g, sh_list)
        ref_tot_ms.append((time.perf_counter() - t0) * 1000.0)
        ref_rt_ms.append(rep_r.wall_s * 1000.0)
        ref_lb_ms.append(lb_w * 1000.0)

    latency_1core: dict[str, Any] = {
        "Ref_Full": {
            "n_repeats": n_repeats,
            "routing_tick_median_ms": round(float(np.median(ref_rt_ms)), 3),
            "leave_by_only_median_ms": round(float(np.median(ref_lb_ms)), 3),
            "coupled_total_median_ms": round(float(np.median(ref_tot_ms)), 3),
            "coupled_total_p95_ms": round(float(np.percentile(ref_tot_ms, 95)), 3),
            "coupled_total_max_ms": round(float(np.max(ref_tot_ms)), 3),
        }
    }
    for arm, skel in arms.items():
        lat = benchmark_single_core_coupled_latency(
            skel, origin_veh, hz0, corridors=corridors, cfg=cfg, n_repeats=n_repeats
        )
        lat["speedup_vs_ref_full"] = round(
            float(np.median(ref_tot_ms)) / max(1.0e-3, lat["coupled_total_median_ms"]), 2
        )
        latency_1core[arm] = lat

    # Axis 2: Exact Free-Flow Leave-By Fidelity & Strict Conservatism Invariant
    lb_full_free, _, _ = solve_exact_full_leave_by(g, sh_list)
    leave_by_free: dict[str, Any] = {}
    for arm, skel in arms.items():
        lb_res = solve_dual_map_leave_by(skel, origins)
        leave_by_free[arm] = {
            **_compare_leave_by(lb_res.node_leave_by, lb_full_free, origins),
            "upward_ms": round(lb_res.upward_wall_s * 1000.0, 3),
            "traffic_ms": round(lb_res.traffic_solve_wall_s * 1000.0, 3),
            "downward_ms": round(lb_res.downward_wall_s * 1000.0, 3),
            "total_ms": round(lb_res.total_wall_s * 1000.0, 3),
        }

    # Axis 1: Joint All-Shelters Time-Expanded Dinic Max-Flow Speedup (`dt=60 s`, `H_flow=7200 s`)
    jf_full = solve_joint_te_max_flow(g, origin_veh, sh_list, label="Ref_Full", dt_s=60, H_flow_s=7200)
    joint_flow: dict[str, Any] = {
        "Ref_Full": {
            "n_graph_nodes": jf_full.n_graph_nodes,
            "n_graph_edges": jf_full.n_graph_edges,
            "n_te_nodes": jf_full.n_te_nodes,
            "n_te_arcs": jf_full.n_te_arcs,
            "total_demand_veh": jf_full.total_demand_veh,
            "max_clearable_veh": jf_full.max_clearable_veh,
            "clearance_frac": jf_full.clearance_frac,
            "build_wall_s": jf_full.build_wall_s,
            "solve_wall_s": jf_full.solve_wall_s,
            "total_wall_s": jf_full.total_wall_s,
            "speedup_vs_detail": 1.0,
        }
    }
    for arm, skel in arms.items():
        jf_arm = solve_dual_map_joint_flow(skel, origin_veh, dt_s=60, H_flow_s=7200)
        joint_flow[arm] = {
            "n_graph_nodes": jf_arm.n_graph_nodes,
            "n_graph_edges": jf_arm.n_graph_edges,
            "n_te_nodes": jf_arm.n_te_nodes,
            "n_te_arcs": jf_arm.n_te_arcs,
            "total_demand_veh": jf_arm.total_demand_veh,
            "max_clearable_veh": jf_arm.max_clearable_veh,
            "clearance_frac": jf_arm.clearance_frac,
            "build_wall_s": jf_arm.build_wall_s,
            "solve_wall_s": jf_arm.solve_wall_s,
            "total_wall_s": jf_arm.total_wall_s,
            "speedup_vs_detail": round(jf_full.total_wall_s / max(1.0e-5, jf_arm.total_wall_s), 2),
        }

    print(
        f"  [{fire_id}] Ref_Full={latency_1core['Ref_Full']['coupled_total_median_ms']:.1f}ms | "
        f"Arm_A={latency_1core['Arm_A_Pure_Trunk']['coupled_total_median_ms']:.1f}ms | "
        f"Arm_C={latency_1core['Arm_C_Conditional_Hybrid']['coupled_total_median_ms']:.1f}ms | "
        f"Flow speedup A={joint_flow['Arm_A_Pure_Trunk']['speedup_vs_detail']}x "
        f"C={joint_flow['Arm_C_Conditional_Hybrid']['speedup_vs_detail']}x",
        flush=True,
    )
    return {
        "fire_id": fire_id,
        "display_name": b["display_name"],
        "region": b["region"],
        "biome": b["biome"],
        "topology_class": TOPOLOGY_CLASS[fire_id],
        "graph_meta": {
            "n_nodes": g.n_nodes,
            "n_edges": g.n_edges,
            "n_origins": len(origins),
            "n_shelters": len(sh_list),
            "horizon_s": g.H,
            "ref_full_ctm_cells": n_cells_ref,
        },
        "compression_by_arm": cell_comp,
        "latency_1core": latency_1core,
        "leave_by_free_flow": leave_by_free,
        "joint_te_max_flow": joint_flow,
    }


# ---------------------------------------------------------------------------
# Phase B: Full Identical-Physics Ref_Full Replay + Congested Leave-By + S4 MILP
# ---------------------------------------------------------------------------

def run_phase_b_single_fire(fire_id: str, *, resume: bool = True) -> dict[str, Any]:
    PER_FIRE_CACHE.mkdir(parents=True, exist_ok=True)
    out_p = PER_FIRE_CACHE / f"{fire_id}_phase_b.json"
    if resume and out_p.exists() and out_p.stat().st_size > 500:
        print(f"[Phase B] Resuming cached {fire_id}", flush=True)
        return json.loads(out_p.read_text(encoding="utf-8"))

    t0 = time.perf_counter()
    print(f"[Phase B] Starting {fire_id} ...", flush=True)
    b = load_exp13_fire_bundle(fire_id)
    snap = b["snap"]
    g = snap.graph
    vpop = b["vpop"]
    vuln_by_node = b["vuln_by_node"]
    sh_list = sorted(set(snap.task.shelters))
    sh_set = set(sh_list)
    occ = float(b["occupancy"])
    origin_veh = {int(o): max(1.0, float(p) / occ) for o, p in vpop.items() if p > 0 and o not in sh_set}
    origins = sorted(origin_veh.keys())
    origin_fire_s = {
        nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None
    }
    cfg = make_exp13_locked_router_config(t_mob_s=int(b["t_mob_s"]), occupancy=occ)
    corridors = enumerate_exit_corridors(g, origins, sh_list, max_corridors=cfg.max_corridors)
    arms = build_all_four_arms(g, origin_veh, sh_list, depots=[snap.task.depot], corridors=corridors)
    ref_ctm, sc_edges = build_master_ref_full_ctm_network(
        g, origin_veh, sh_list, corridors, arms, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )

    eval_edges = _compute_eval_edges(g, ref_ctm, corridors)
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]

    by_tier: dict[str, Any] = {}
    for tier_key in TIERS_EXP17:
        if tier_key not in b["adapters"]:
            continue
        hz_stream, sw, from_ck = _load_or_eval_stream_exp17(
            fire_id, tier_key, b["adapters"][tier_key], g, ticks, eval_edges
        )
        print(f"  [{fire_id}/{tier_key}] stream ready ({len(eval_edges)} E, {sw:.2f}s, cached={from_ck})", flush=True)

        # Build full G_detail VAN passability graphs (S3 CIV-threshold vs S4 thermal-VAN threshold)
        g_van_s3 = build_van_passable_graph(g, hz_stream, allow_thermal_van_corridors=False, block_threshold=cfg.block_threshold)
        g_van_s4 = build_van_passable_graph(g, hz_stream, allow_thermal_van_corridors=True, block_threshold=cfg.block_threshold)

        replays_out: dict[str, dict[str, Any]] = {}
        rescue_out: dict[str, dict[str, Any]] = {}
        ref_s3_d_td_civ = None

        for comp in ALL_COMPARATORS:
            skel = None if comp == "Ref_Full" else arms[comp]
            replays_out[comp] = {}
            s3_res: DualMapReplayResult | None = None
            s4_res: DualMapReplayResult | None = None

            for strat in STRATEGIES:
                rep = run_dual_map_ref_full_replay(
                    skel,
                    comp,
                    g,
                    vpop,
                    sh_list,
                    hz_stream,
                    ref_ctm,
                    sc_edges,
                    strategy=strat,
                    adapter_name=tier_key,
                    corridors=corridors,
                    origin_fire_s=origin_fire_s,
                    cfg=cfg,
                )
                replays_out[comp][strat] = _replay_to_dict(rep)
                if strat == "S3":
                    s3_res = rep
                    if comp == "Ref_Full":
                        ref_s3_d_td_civ = rep.sim.d_td_civ
                elif strat == "S4":
                    s4_res = rep

            # Axis 4: S3 & S4 Exact HiGHS TD-MILP Door-to-Door Assisted Rescue on full G_detail (F=4)
            assert s3_res is not None and s4_res is not None
            r_s3 = solve_milp_deadline_rescue(
                snap, g_van_s3, s3_res.sim.d_td_van, fleet_cfg=FLEET_CFG_F4, vulnerability_by_node=vuln_by_node
            )
            ok_s3 = _verify_milp_schedule(snap, g_van_s3, s3_res.sim.d_td_van, FLEET_CFG_F4, r_s3)
            r_s4 = solve_milp_deadline_rescue(
                snap,
                g_van_s4,
                s4_res.sim.d_td_van,
                fleet_cfg=FLEET_CFG_F4,
                vulnerability_by_node=vuln_by_node,
                baseline_incumbent=r_s3.certified_trips,
            )
            ok_s4 = _verify_milp_schedule(snap, g_van_s4, s4_res.sim.d_td_van, FLEET_CFG_F4, r_s4)

            rec_r: dict[str, Any] = {
                "S3_milp_ref_td": _rescue_to_dict(r_s3, cert_ok=ok_s3),
                "S4_milp_ref_td": _rescue_to_dict(r_s4, cert_ok=ok_s4),
                "s4_ge_s3": bool(r_s4.residents_transported >= r_s3.residents_transported),
            }
            # Dual-projected van routing test: route vans door-to-door on G_detail using congested G_traffic trunk times
            if skel is not None and comp in ("Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid"):
                d_td_dual_van = build_dual_projected_van_td(skel, s4_res.sim.d_td_van)
                r_s4_proj = solve_milp_deadline_rescue(
                    snap,
                    g_van_s4,
                    d_td_dual_van,
                    fleet_cfg=FLEET_CFG_F4,
                    vulnerability_by_node=vuln_by_node,
                )
                ok_proj_dual = _verify_milp_schedule(snap, g_van_s4, d_td_dual_van, FLEET_CFG_F4, r_s4_proj)
                rec_r["S4_milp_dual_projected_td"] = _rescue_to_dict(r_s4_proj, cert_ok=ok_proj_dual)
            rescue_out[comp] = rec_r

        # Axis 2 (Congested Fixed FIFO Profile): verify 0.0% unsafe overestimates on Ref_Full S3 d_td_civ
        assert ref_s3_d_td_civ is not None
        lb_full_td, _, _ = solve_exact_full_leave_by(g, sh_list, d_td=ref_s3_d_td_civ)
        leave_by_td: dict[str, Any] = {}
        for arm, skel in arms.items():
            lb_res_td = solve_dual_map_leave_by(skel, origins, d_td_detail=ref_s3_d_td_civ)
            leave_by_td[arm] = _compare_leave_by(lb_res_td.node_leave_by, lb_full_td, origins)

        by_tier[tier_key] = {
            "stream_eval_wall_s": round(sw, 3),
            "replays": replays_out,
            "rescue_f4": rescue_out,
            "leave_by_congested_fifo_td": leave_by_td,
        }
        print(
            f"  [{fire_id}/{tier_key}] S3 Arr: Ref={replays_out['Ref_Full']['S3']['arrival_rate']:.3f} "
            f"A0={replays_out['Arm_0_OSM_Tag']['S3']['arrival_rate']:.3f} "
            f"AA={replays_out['Arm_A_Pure_Trunk']['S3']['arrival_rate']:.3f} "
            f"AB={replays_out['Arm_B_Macro_Shortcuts']['S3']['arrival_rate']:.3f} "
            f"AC={replays_out['Arm_C_Conditional_Hybrid']['S3']['arrival_rate']:.3f} | "
            f"S2 RatRun(veh-h): AA={replays_out['Arm_A_Pure_Trunk']['S2']['shortcut_assigned_veh_h']:.1f} "
            f"AB={replays_out['Arm_B_Macro_Shortcuts']['S2']['shortcut_assigned_veh_h']:.1f} "
            f"AC={replays_out['Arm_C_Conditional_Hybrid']['S2']['shortcut_assigned_veh_h']:.1f}",
            flush=True,
        )

    out_obj = {
        "fire_id": fire_id,
        "topology_class": TOPOLOGY_CLASS[fire_id],
        "phase_b_wall_s": round(time.perf_counter() - t0, 2),
        "tiers": by_tier,
    }
    atomic_write_json(out_p, out_obj)
    return out_obj


def main() -> None:
    parser = argparse.ArgumentParser(description="Experiment 17: 7-Fire Dual-Map Benchmark")
    parser.add_argument("--fires", nargs="*", default=list(ALL_SEVEN_FIRES))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args()

    t_all = time.perf_counter()
    fires = [f for f in args.fires if f in ALL_SEVEN_FIRES]
    print(f"=== Experiment 17 7-Fire Benchmark ({len(fires)} fires, Phase A 1-core seq -> Phase B {args.workers}w) ===", flush=True)

    # Phase A: STRICTLY SEQUENTIAL contention-free 1-core benchmark
    phase_a_by_fire: dict[str, Any] = {}
    for fid in fires:
        phase_a_by_fire[fid] = run_phase_a_1core_single_fire(fid, n_repeats=args.repeats)

    # Phase B: Parallel per-fire CTM replays + MILP rescue (each worker pinned OMP_NUM_THREADS=1)
    phase_b_by_fire: dict[str, Any] = {}
    if args.workers <= 1 or len(fires) <= 1:
        for fid in fires:
            phase_b_by_fire[fid] = run_phase_b_single_fire(fid, resume=not args.no_resume)
    else:
        with ProcessPoolExecutor(max_workers=min(args.workers, len(fires))) as ex:
            futs = {ex.submit(run_phase_b_single_fire, fid, resume=not args.no_resume): fid for fid in fires}
            for fut in as_completed(futs):
                fid = futs[fut]
                phase_b_by_fire[fid] = fut.result()

    # Merge per-fire summaries & verify Hard Gates G1 and G2
    merged_fires: dict[str, Any] = {}
    max_mass_err = 0.0
    total_fifo_viol = 0
    total_mono_viol = 0
    total_van_ent = 0
    total_milp_cert_fails = 0
    total_s4_lt_s3_rescue = 0
    total_unsafe_lb_free = 0
    total_unsafe_lb_td = 0
    max_coupled_1core_ms = 0.0
    all_coupled_medians_ms: list[float] = []

    for fid in fires:
        pa = phase_a_by_fire[fid]
        pb = phase_b_by_fire[fid]
        merged_fires[fid] = {**pa, "tiers": pb["tiers"], "phase_b_wall_s": pb["phase_b_wall_s"]}
        for arm in ARMS:
            total_unsafe_lb_free += pa["leave_by_free_flow"][arm]["unsafe_overestimates_all_nodes"]
            c_ms = pa["latency_1core"][arm]["coupled_total_median_ms"]
            all_coupled_medians_ms.append(c_ms)
            if c_ms > max_coupled_1core_ms:
                max_coupled_1core_ms = c_ms
        for tier_key, t_data in pb["tiers"].items():
            for arm in ARMS:
                total_unsafe_lb_td += t_data["leave_by_congested_fifo_td"][arm]["unsafe_overestimates_all_nodes"]
            for comp in ALL_COMPARATORS:
                for strat in STRATEGIES:
                    rd = t_data["replays"][comp][strat]
                    if rd["max_mass_conservation_rel_err"] > max_mass_err:
                        max_mass_err = rd["max_mass_conservation_rel_err"]
                    total_fifo_viol += rd["fifo_violations_civ"] + rd["fifo_violations_van"]
                    total_mono_viol += rd["monotonicity_violations"]
                rf = t_data["rescue_f4"][comp]
                for rk in ("S3_milp_ref_td", "S4_milp_ref_td", "S4_milp_dual_projected_td"):
                    if rk in rf:
                        total_van_ent += rf[rk]["van_entrapments"]
                        if not rf[rk].get("independent_edge_cert_ok", False):
                            total_milp_cert_fails += 1
                if not rf["s4_ge_s3"]:
                    total_s4_lt_s3_rescue += 1

    # Pooled & Topology-Stratified Aggregates
    pooled_arms: dict[str, Any] = {}
    for comp in ALL_COMPARATORS:
        s3_arrs_o, s3_ents_o, s2_rr_o, s3_rr_o, s4_res_o = [], [], [], [], []
        s3_arrs_m, s3_ents_m, s2_rr_m, s3_rr_m, s4_res_m = [], [], [], [], []
        for fid in fires:
            td_o = merged_fires[fid]["tiers"]["historical_oracle"]
            s3_arrs_o.append(td_o["replays"][comp]["S3"]["arrival_rate"])
            s3_ents_o.append(td_o["replays"][comp]["S3"]["total_simulated_entrapped_vehicles"])
            s2_rr_o.append(td_o["replays"][comp]["S2"]["shortcut_assigned_veh_h"])
            s3_rr_o.append(td_o["replays"][comp]["S3"]["shortcut_assigned_veh_h"])
            s4_res_o.append(td_o["rescue_f4"][comp]["S4_milp_ref_td"]["residents_transported"])
            if "pass4_geo_m03" in merged_fires[fid]["tiers"]:
                td_m = merged_fires[fid]["tiers"]["pass4_geo_m03"]
                s3_arrs_m.append(td_m["replays"][comp]["S3"]["arrival_rate"])
                s3_ents_m.append(td_m["replays"][comp]["S3"]["total_simulated_entrapped_vehicles"])
                s2_rr_m.append(td_m["replays"][comp]["S2"]["shortcut_assigned_veh_h"])
                s3_rr_m.append(td_m["replays"][comp]["S3"]["shortcut_assigned_veh_h"])
                s4_res_m.append(td_m["rescue_f4"][comp]["S4_milp_ref_td"]["residents_transported"])
        pooled_arms[comp] = {
            "oracle_mean_s3_arrival_rate": round(float(np.mean(s3_arrs_o)), 4),
            "oracle_sum_s3_entrapped_veh": round(float(sum(s3_ents_o)), 2),
            "oracle_sum_s2_shortcut_ratrun_veh_h": round(float(sum(s2_rr_o)), 2),
            "oracle_sum_s3_shortcut_ratrun_veh_h": round(float(sum(s3_rr_o)), 2),
            "oracle_sum_s4_milp_rescued": int(sum(s4_res_o)),
            "m03_mean_s3_arrival_rate": round(float(np.mean(s3_arrs_m)), 4) if s3_arrs_m else None,
            "m03_sum_s3_entrapped_veh": round(float(sum(s3_ents_m)), 2) if s3_ents_m else None,
            "m03_sum_s2_shortcut_ratrun_veh_h": round(float(sum(s2_rr_m)), 2) if s2_rr_m else None,
            "m03_sum_s3_shortcut_ratrun_veh_h": round(float(sum(s3_rr_m)), 2) if s3_rr_m else None,
            "m03_sum_s4_milp_rescued": int(sum(s4_res_m)) if s4_res_m else None,
        }

    gate_g1 = (
        max_mass_err < 1.0e-12
        and total_fifo_viol == 0
        and total_mono_viol == 0
        and total_van_ent == 0
        and total_milp_cert_fails == 0
        and total_unsafe_lb_free == 0
        and total_unsafe_lb_td == 0
    )
    gate_g2 = max_coupled_1core_ms < 100.0

    summary = {
        "experiment": "Experiment 17: Dual-Map Multi-Resolution Evacuation Architecture (7-Fire Benchmark)",
        "generated_utc": utc_now_iso(),
        "disclaimer": (
            "All leave-by times, CTM queues, shelter arrival rates, residential side-street exposures, "
            "and MILP assisted-rescue pickups are strictly model outputs on reconstructed fire timing "
            "in simulated scenarios; they are not claims of real-world lives saved."
        ),
        "total_wall_s": round(time.perf_counter() - t_all, 2),
        "n_fires": len(fires),
        "gates": {
            "G1_exactness_and_conservatism_PASS": bool(gate_g1),
            "G2_single_core_latency_under_100ms_PASS": bool(gate_g2),
            "max_mass_conservation_rel_err": float(max_mass_err),
            "total_fifo_violations": int(total_fifo_viol),
            "total_monotonicity_violations": int(total_mono_viol),
            "total_van_entrapments": int(total_van_ent),
            "total_milp_cert_failures": int(total_milp_cert_fails),
            "total_s4_lt_s3_rescue_dips": int(total_s4_lt_s3_rescue),
            "total_unsafe_overestimates_free_flow": int(total_unsafe_lb_free),
            "total_unsafe_overestimates_congested_fifo_td": int(total_unsafe_lb_td),
            "coupled_1core_median_across_all_arms_ms": round(float(np.median(all_coupled_medians_ms)), 3),
            "coupled_1core_max_median_ms": round(float(max_coupled_1core_ms), 3),
        },
        "pooled_by_comparator": pooled_arms,
        "fires": merged_fires,
    }
    out_summary = RESULTS_EXP17 / "dual_map_7fire_summary.json"
    atomic_write_json(out_summary, summary)
    print(f"\n=== DONE 7-Fire Benchmark ({summary['total_wall_s']}s) -> {out_summary} ===", flush=True)
    print(f"Gates: G1={gate_g1} | G2={gate_g2} (med={summary['gates']['coupled_1core_median_across_all_arms_ms']}ms, max={max_coupled_1core_ms:.2f}ms)", flush=True)


if __name__ == "__main__":
    main()
