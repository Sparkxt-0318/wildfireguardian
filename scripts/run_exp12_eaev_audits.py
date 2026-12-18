#!/usr/bin/env python3
"""Experiment 12 — Corridor-Lift Benchmark & EAEV Technical Audit Sweeps (6 CA+KR Fires).

Executes strictly on 1 CPU core (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`)
inside the isolated `exp12` worktree without modifying any frozen file or `data_cache/`.

Produces three atomic JSON artifacts under `results_exp12/`:
  1. `corridor_lift_benchmark.json`:
     Single-core runtime & quality benchmark of `src/corridor_lift_router.py`
     (operator-level edge-deadline buffering, Hub-and-Layer Corridor Lift `G_lift`,
     Bucket-Layered FIFO TD-Dijkstra `B in {8, 10}`, and common-cause cut-stranding
     detection) on full unpruned Uiseong-Andong 2025 (43,826 edges) and Camp Fire
     2018 (32,722 edges).
  2. `partial_compliance_sweep.json` (EAEV Attack #4):
     Fraction `p in {0.00, 0.25, 0.50, 0.75, 1.00}` of civilian demand follows
     dynamic `S4` guidance while `(1 - p)` follows unguided static shortest-path
     routing (`S1`) across all 6 CA+KR fires, quantifying how much clearance,
     peak-queue relief, and entrapment reduction survive imperfect compliance.
  3. `perturbation_poi_subpixel_sweep.json` (EAEV Attacks #1 & #6):
     Perturbs initial trigger timing (`+15, +30, +60 min`) and spatial corridor-
     arrival offsets (`+/- 1.5 km` along-spread and cross-ridge sub-pixel proxy)
     across all 6 CA+KR fires to measure variance in corridor blockage ordering
     (Kendall's tau, Spearman's rho, pairwise inversions, first-blocked stability)
     and `S4` vs `S3` safety invariants (0 FIFO violations, mass error < 1e-12,
     plus operator-buffered `S4_buf` comparison on delayed triggers).

All traffic, routing, passability, queue, entrapment-exposure, and assisted-rescue
metrics are strictly model outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import os

# Pin strict single-core execution BEFORE importing NumPy/SciPy
for _env in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[_env] = "1"

import argparse
import dataclasses
import json
import math
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.spatial import cKDTree
from scipy.stats import kendalltau, spearmanr

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Read-only fallback for gitignored `data_cache/` in isolated git worktrees
import src.data_loader as _dl_mod  # noqa: E402

_MAIN_DATA_CACHE = Path("/Users/jp/Desktop/wfg-exp-coupled-defense/data_cache")
if not _dl_mod.CACHE.exists() and _MAIN_DATA_CACHE.exists():
    _dl_mod.CACHE = _MAIN_DATA_CACHE

from scripts.run_exp10_multifire import (  # noqa: E402
    ALL_SIX_FIRES,
    MODEL_OUTPUT_DISCLAIMER,
    load_fire_bundle,
    make_frozen_router_config,
)
from scripts.run_exp10_stress_tests import (  # noqa: E402
    load_camp_stress_bundle,
    perturb_p1_time_shift,
)
from src.corridor_lift_router import (  # noqa: E402
    CorridorLiftConfig,
    apply_operator_lag_buffer_to_stream,
    backward_leave_by_buffered,
    bucket_layered_backward_leave_by,
    bucket_layered_forward_td_dijkstra,
    bucket_layered_reverse_routing_tree,
    build_corridor_lifted_graph,
    compute_buffered_edge_deadlines,
    compute_lifted_risk_buckets,
    detect_corridor_cut_stranding,
    run_partial_compliance_simulation,
    trace_lifted_reverse_route,
)
from src.ctm_traffic import TimeDependentTravelTimes  # noqa: E402
from src.dynamic_router import (  # noqa: E402
    ExitCorridor,
    RouterConfig,
    StrategySimulationResult,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
)
from src.exp9_common import utc_now_iso  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.hazard_interface import (  # noqa: E402
    EdgeHazardState,
    HistoricalOracleAdapter,
    PASS4G4SpottingAdapter,
    count_monotonicity_violations,
)
from src.model import INF_TIME, DynamicGraph  # noqa: E402
from src.pass4 import P_PASSABLE_BLOCK_THRESHOLD  # noqa: E402

RESULTS_EXP12 = ROOT / "results_exp12"

COMPLIANCE_FRACS: tuple[float, ...] = (0.00, 0.25, 0.50, 0.75, 1.00)
TRIGGER_DELAYS_S: tuple[int, ...] = (900, 1800, 3600)  # +15, +30, +60 min
SPATIAL_SHIFT_M: float = 1500.0  # +/- 1.5 km sub-pixel ridge shift proxy


# ---------------------------------------------------------------------------
# Atomic JSON Persistence (Spot / Crash Safe)
# ---------------------------------------------------------------------------

def atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    """Atomically write formatted JSON via temp file + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def load_any_six_fire_bundle(fire_id: str) -> dict[str, Any]:
    """Load any of the 6 CA+KR fires in strict read-only mode."""
    if fire_id == "camp_fire_2018":
        b = load_camp_stress_bundle()
        b["region"] = "CA"
        b["biome"] = "Foothill chaparral / timber"
        b["is_real_demographics"] = True
        b["pass4_adapter_key"] = "pass4_g4_spotting_m03"
        b["sat_stack_tier"] = "M03_0011 [L1*+L2*]"
        return b
    b = load_fire_bundle(fire_id)
    b["is_real_demographics"] = bool(b["demographics_overlay"]["is_real_data"])
    return b


def _prepare_fire_routing_context(bundle: dict[str, Any]) -> dict[str, Any]:
    """Build shared corridors, CTM mesh, evaluation edge set, and frozen RouterConfig."""
    snap = bundle["snap"]
    g: DynamicGraph = snap.graph
    vpop = bundle["vpop"]
    cfg = make_frozen_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    fleet_cfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): float(pop) / float(cfg.occupancy)
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    origin_fire_s = {
        nid: vm.fire_arrival_s
        for nid, vm in snap.village_meta.items()
        if vm.fire_arrival_s is not None
    }
    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg.max_corridors
    )
    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )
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
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]

    return {
        "snap": snap,
        "graph": g,
        "vpop": vpop,
        "vuln_by_node": bundle["vuln_by_node"],
        "origin_veh": origin_veh,
        "origin_fire_s": origin_fire_s,
        "corridors": corridors,
        "sctm": sctm,
        "eval_edges": eval_edges,
        "ticks": ticks,
        "cfg": cfg,
        "fleet_cfg": fleet_cfg,
    }


def _sim_metrics_compact(res: StrategySimulationResult, van_res: Any | None = None) -> dict[str, Any]:
    out = {
        "strategy": res.strategy,
        "total_demand_vehicles": res.total_demand_vehicles,
        "total_injected_vehicles": res.total_injected_vehicles,
        "total_arrived_vehicles": res.total_arrived_vehicles,
        "arrival_rate": res.arrival_rate,
        "peak_network_queue_vehicles": res.peak_network_queue_vehicles,
        "mean_peak_multiplier_loaded": res.mean_peak_multiplier_loaded,
        "total_simulated_entrapped_vehicles": res.total_simulated_entrapped_vehicles,
        "hazard_exposure_veh_s": res.hazard_exposure_veh_s,
        "corridor_entropy_bits": res.corridor_entropy_bits,
        "route_switches_total": res.route_switches_total,
        "last_exit_protection_activations": res.last_exit_protection_activations,
        "false_last_exit_lockouts": res.false_last_exit_lockouts,
        "human_review_ticks": res.human_review_ticks,
        "gate_pass_ticks": res.gate_pass_ticks,
        "gate_fail_ticks": res.gate_fail_ticks,
        "reservation_releases": res.reservation_releases,
        "max_mass_conservation_rel_err": res.max_mass_conservation_rel_err,
        "fifo_violations_civ": res.fifo_violations_civ,
        "fifo_violations_van": res.fifo_violations_van,
        "monotonicity_violations": res.monotonicity_violations,
        "sim_wall_s": res.sim_wall_s,
    }
    if van_res is not None:
        out["van_residents_transported"] = int(van_res.residents_transported)
        out["van_total_demand_residents"] = int(van_res.total_demand_residents)
        out["van_trips_completed"] = int(van_res.trips_completed)
        out["van_entrapments"] = int(van_res.van_entrapments)
    return out


# ---------------------------------------------------------------------------
# Part 1: Single-Core Benchmark of `CorridorLiftRouter` (Uiseong & Camp Fire)
# ---------------------------------------------------------------------------

def run_corridor_lift_benchmark() -> dict[str, Any]:
    """Benchmark `G_lift` + Bucket-Layered FIFO TD-Dijkstra (`B in {8, 10}`) +
    operator-level edge buffering + cut-stranding detection on 1 CPU core on full
    unpruned Uiseong-Andong 2025 (43,826 edges) and Camp Fire 2018 (32,722 edges).
    """
    print("\n==================== [Exp 12 Step 2: 1-Core Corridor-Lift Benchmark] ====================")
    bench_fires = ("uiseong_yeongdeok_2025", "camp_fire_2018")
    bench_ticks = (0.0, 1800.0, 3600.0, 7200.0)
    buckets_tested = (8, 10)
    lag_bound_s = 900  # 15-min operator safety buffer example

    payload: dict[str, Any] = {
        "schema_version": "exp12.corridor_lift_benchmark.v1",
        "generated_utc": utc_now_iso(),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "single_core_env": {
            k: os.environ.get(k)
            for k in (
                "OMP_NUM_THREADS",
                "OPENBLAS_NUM_THREADS",
                "MKL_NUM_THREADS",
                "VECLIB_MAXIMUM_THREADS",
                "NUMEXPR_NUM_THREADS",
            )
        },
        "lag_bound_s": lag_bound_s,
        "buckets_tested": list(buckets_tested),
        "fires": {},
    }

    for fire_id in bench_fires:
        print(f"\n  [Benchmark: {fire_id}] Loading full unpruned graph...")
        bundle = load_any_six_fire_bundle(fire_id)
        ctx = _prepare_fire_routing_context(bundle)
        g: DynamicGraph = ctx["graph"]
        snap = ctx["snap"]
        corridors = ctx["corridors"]
        origins = sorted(ctx["origin_veh"].keys())
        shelters = list(snap.task.shelters)

        t_lift0 = time.perf_counter()
        lifted = build_corridor_lifted_graph(g, corridors=corridors)
        lift_build_s = time.perf_counter() - t_lift0
        td_free = TimeDependentTravelTimes(D_base=list(g.D), H=g.H)

        print(
            f"    Base graph: N={g.n_nodes}, E={g.n_edges}, corridors={len(corridors)} | "
            f"G_lift: N_lift={lifted.n_lift_nodes} (+{lifted.n_lift_nodes - g.n_nodes}), "
            f"E_lift={lifted.n_lift_edges} (+{lifted.n_lift_edges - g.n_edges}) built in {lift_build_s:.4f} s"
        )

        ad_entries: dict[str, Any] = {}
        for ad_name, adapter in (
            ("historical_oracle", bundle["oracle_adapter"]),
            (bundle["pass4_adapter_key"], bundle["pass4_adapter"]),
        ):
            # Evaluate full-graph hazard states at 4 benchmark ticks
            hz_by_tick: dict[float, dict[int, EdgeHazardState]] = {}
            for tb in bench_ticks:
                hz_by_tick[tb] = adapter.evaluate_tick(g, tb)

            # Measure real-graph cell-subdivision distortion ratio on exposed corridors
            distortion_samples = []
            for tb in bench_ticks:
                hz = hz_by_tick[tb]
                _, corr_risk, corr_ps, _, _ = compute_lifted_risk_buckets(lifted, hz, CorridorLiftConfig(n_risk_buckets=10))
                for cidx, edges in enumerate(lifted.corridor_edges_grouped):
                    if not edges:
                        continue
                    naive_sum_r = sum(
                        -math.log(max(1.0e-6, hz[e].p_passable_civ))
                        for e in edges
                        if e in hz and hz[e].p_passable_civ < 0.999
                    )
                    lifted_r = corr_risk[cidx]
                    if lifted_r > 1.0e-4:
                        distortion_samples.append({
                            "t_s": int(tb),
                            "corridor": corridors[cidx].name,
                            "n_edges_in_corridor": len(edges),
                            "min_p_civ": round(corr_ps[cidx], 4),
                            "lifted_single_entry_risk": round(lifted_r, 4),
                            "naive_edge_sum_risk": round(naive_sum_r, 4),
                            "distortion_ratio": round(naive_sum_r / max(1.0e-9, lifted_r), 2),
                        })

            by_B: dict[str, Any] = {}
            for B in buckets_tested:
                cl_cfg = CorridorLiftConfig(n_risk_buckets=B, lag_bound_s=lag_bound_s, replan_interval_s=300)
                rev_walls: list[float] = []
                bkw_walls: list[float] = []
                fwd_walls: list[float] = []
                settled_rev: list[int] = []
                pruned_rev: list[int] = []
                routes_found_rev: list[int] = []

                for tb in bench_ticks:
                    hz = hz_by_tick[tb]
                    B_tilde, V_tilde = compute_buffered_edge_deadlines(
                        g, hz, lag_bound_s=lag_bound_s, t_eval_s=tb
                    )
                    # Build epoch-end blocked mask & live edge times
                    t_check = int(tb) + cl_cfg.replan_interval_s
                    blk_mask = np.zeros(g.n_edges, dtype=bool)
                    edge_t = np.maximum(1.0, np.asarray(g.D, dtype=float))
                    for e, st in hz.items():
                        if B_tilde[e] <= t_check or (
                            st.p_passable_civ < cl_cfg.block_threshold
                            and st.telemetry_observed
                            and (not st.coarse_uncertainty_only)
                        ):
                            blk_mask[e] = True
                        spd = max(0.15, float(st.speed_factor))
                        edge_t[e] = edge_t[e] / spd

                    rev_res = bucket_layered_reverse_routing_tree(
                        lifted, shelters, edge_t, hz, cfg=cl_cfg, blocked_mask=blk_mask, origins=origins
                    )
                    rev_walls.append(rev_res.wall_s)
                    settled_rev.append(rev_res.states_settled)
                    pruned_rev.append(rev_res.states_pruned_dominance)
                    routes_found_rev.append(len(rev_res.node_best_route_cost))

                    # Verify route reconstruction on sample origin
                    if rev_res.node_best_route_cost:
                        sample_o = next(iter(rev_res.node_best_route_cost.keys()))
                        _, sb, _ = rev_res.node_best_route_cost[sample_o]
                        traced_e, _ = trace_lifted_reverse_route(lifted, rev_res, sample_o, sb, shelters)
                        assert len(traced_e) > 0

                    bk_res = bucket_layered_backward_leave_by(
                        lifted, shelters, td_free, hz, cfg=cl_cfg,
                        B_tilde=B_tilde, V_tilde=V_tilde, t_eval_s=tb, min_dep_cutoff_s=t_check,
                    )
                    bkw_walls.append(bk_res.wall_s)

                    # Single-origin forward Bucket-Layered FIFO TD-Dijkstra at epoch end
                    probe_o = origins[len(origins) // 2]
                    fwd_res = bucket_layered_forward_td_dijkstra(
                        lifted, td_free, start_node=probe_o, depart_t_s=t_check,
                        shelters=shelters, hazard_states=hz, cfg=cl_cfg,
                        B_tilde=B_tilde, V_tilde=V_tilde,
                    )
                    fwd_walls.append(fwd_res.wall_s)

                by_B[f"B={B}"] = {
                    "n_risk_buckets": B,
                    "reverse_all_origins_median_s": round(float(np.median(rev_walls)), 4),
                    "reverse_all_origins_max_s": round(float(np.max(rev_walls)), 4),
                    "reverse_per_tick_s": [round(x, 4) for x in rev_walls],
                    "reverse_states_settled_median": int(np.median(settled_rev)),
                    "reverse_states_pruned_dominance_median": int(np.median(pruned_rev)),
                    "reverse_origins_routed_median": int(np.median(routes_found_rev)),
                    "backward_leave_by_median_s": round(float(np.median(bkw_walls)), 4),
                    "backward_leave_by_max_s": round(float(np.max(bkw_walls)), 4),
                    "backward_per_tick_s": [round(x, 4) for x in bkw_walls],
                    "forward_single_origin_median_s": round(float(np.median(fwd_walls)), 4),
                    "forward_single_origin_max_s": round(float(np.max(fwd_walls)), 4),
                    "sub_second_reverse": bool(float(np.max(rev_walls)) < 1.0),
                    "sub_second_backward": bool(float(np.max(bkw_walls)) < 1.0),
                }
                print(
                    f"    [{ad_name} | B={B:2d}] rev_all_origins med={by_B[f'B={B}']['reverse_all_origins_median_s']:.4f}s "
                    f"max={by_B[f'B={B}']['reverse_all_origins_max_s']:.4f}s | "
                    f"bkw_leave_by med={by_B[f'B={B}']['backward_leave_by_median_s']:.4f}s "
                    f"max={by_B[f'B={B}']['backward_leave_by_max_s']:.4f}s | "
                    f"fwd_1orig med={by_B[f'B={B}']['forward_single_origin_median_s']:.4f}s"
                )

            # Common-cause corridor cut-stranding diagnostic at t = 1800 s
            hz_1800 = hz_by_tick[1800.0]
            t_cut0 = time.perf_counter()
            alerts = detect_corridor_cut_stranding(
                lifted, origins, shelters, hz_1800, td_free,
                epoch_t_s=1800,
                cfg=CorridorLiftConfig(n_risk_buckets=10, lag_bound_s=lag_bound_s, replan_interval_s=300),
            )
            cut_wall = time.perf_counter() - t_cut0
            n_trig = sum(1 for a in alerts if a.trigger_rescue_dispatch)
            n_single_cut = sum(1 for a in alerts if a.reason == "single_corridor_cut_stranding")
            n_expired = sum(1 for a in alerts if a.reason == "all_corridors_expired_before_epoch_end")
            print(
                f"    [{ad_name}] Cut-stranding @ t=1800s ({cut_wall:.3f}s): "
                f"triggered={n_trig}/{len(alerts)} (single_cut={n_single_cut}, expired={n_expired})"
            )

            ratios = [d["distortion_ratio"] for d in distortion_samples]
            ad_entries[ad_name] = {
                "by_bucket_count": by_B,
                "cut_stranding_t1800s": {
                    "wall_s": round(cut_wall, 4),
                    "n_origins_checked": len(alerts),
                    "n_rescue_dispatch_triggered": n_trig,
                    "n_single_corridor_cut": n_single_cut,
                    "n_all_corridors_expired": n_expired,
                },
                "cell_subdivision_distortion_audit": {
                    "n_exposed_corridor_ticks": len(distortion_samples),
                    "median_naive_to_lifted_ratio": round(float(np.median(ratios)), 2) if ratios else 1.0,
                    "max_naive_to_lifted_ratio": round(float(np.max(ratios)), 2) if ratios else 1.0,
                    "top_examples": sorted(distortion_samples, key=lambda x: -x["distortion_ratio"])[:5],
                },
            }

        payload["fires"][fire_id] = {
            "display_name": bundle["display_name"],
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "n_origins": len(origins),
            "n_shelters": len(shelters),
            "n_corridors": len(corridors),
            "n_lift_nodes": int(lifted.n_lift_nodes),
            "n_lift_edges": int(lifted.n_lift_edges),
            "lift_node_overhead_pct": round(100.0 * (lifted.n_lift_nodes - g.n_nodes) / max(1, g.n_nodes), 2),
            "lift_edge_overhead_pct": round(100.0 * (lifted.n_lift_edges - g.n_edges) / max(1, g.n_edges), 2),
            "lift_build_wall_s": round(lift_build_s, 4),
            "adapters": ad_entries,
        }

    out_path = RESULTS_EXP12 / "corridor_lift_benchmark.json"
    atomic_write_json(out_path, payload)
    print(f"\n  Saved atomic benchmark JSON -> {out_path}")
    return payload


# ---------------------------------------------------------------------------
# Part 2: EAEV Attack #4 — Partial-Compliance Sweep Across All 6 CA+KR Fires
# ---------------------------------------------------------------------------

def run_partial_compliance_sweep(fires: Sequence[str] = ALL_SIX_FIRES) -> dict[str, Any]:
    """Evaluate `p in {0.00, 0.25, 0.50, 0.75, 1.00}` S4 compliance vs (1-p) S1 across 6 fires."""
    print("\n==================== [Exp 12 Sweep 1: EAEV Attack #4 Partial-Compliance Sweep] ====================")
    out_path = RESULTS_EXP12 / "partial_compliance_sweep.json"

    payload: dict[str, Any] = {
        "schema_version": "exp12.partial_compliance_sweep.v1",
        "generated_utc": utc_now_iso(),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "compliance_fractions": list(COMPLIANCE_FRACS),
        "n_fires": len(fires),
        "fire_order": list(fires),
        "fires": {},
        "overall_invariants": {},
    }

    max_mass_all = 0.0
    tot_fifo_all = 0
    tot_mono_all = 0
    tot_lockouts_all = 0
    tot_van_ent_all = 0
    max_inj_diff_all = 0.0

    for fire_id in fires:
        t_f0 = time.perf_counter()
        print(f"\n  [Compliance Sweep: {fire_id}]")
        bundle = load_any_six_fire_bundle(fire_id)
        ctx = _prepare_fire_routing_context(bundle)
        g = ctx["graph"]
        snap = ctx["snap"]
        cfg = ctx["cfg"]
        fleet_cfg = ctx["fleet_cfg"]

        ad_results: dict[str, Any] = {}
        for ad_key, adapter in (
            ("historical_oracle", bundle["oracle_adapter"]),
            (bundle["pass4_adapter_key"], bundle["pass4_adapter"]),
        ):
            stream = adapter.evaluate_stream(g, ctx["ticks"], edge_ids=ctx["eval_edges"])
            stream_mono = sum(count_monotonicity_violations(m) for m in stream.values())
            tot_mono_all += stream_mono
            g_van_s4 = build_van_passable_graph(g, stream, allow_thermal_van_corridors=True)
            g_van_civ = build_van_passable_graph(g, stream, allow_thermal_van_corridors=False)

            by_p: dict[str, Any] = {}
            injected_vals: list[float] = []
            for p in COMPLIANCE_FRACS:
                p_key = f"{p:.2f}"
                res = run_partial_compliance_simulation(
                    g,
                    ctx["vpop"],
                    snap.task.shelters,
                    stream,
                    compliance_frac=p,
                    adapter_name=ad_key,
                    corridors=ctx["corridors"],
                    shared_ctm=ctx["sctm"],
                    origin_fire_s=ctx["origin_fire_s"],
                    cfg=cfg,
                )
                g_van_use = g_van_s4 if p > 0.0 else g_van_civ
                van_res = solve_deadline_aware_rescue(
                    snap, g_van_use, res.d_td_van, fleet_cfg=fleet_cfg,
                    vulnerability_by_node=ctx["vuln_by_node"],
                )
                row = _sim_metrics_compact(res, van_res)
                row["compliance_frac"] = p
                by_p[p_key] = row

                injected_vals.append(res.total_injected_vehicles)
                max_mass_all = max(max_mass_all, res.max_mass_conservation_rel_err)
                tot_fifo_all += res.fifo_violations_civ + res.fifo_violations_van
                tot_mono_all += res.monotonicity_violations
                tot_lockouts_all += res.false_last_exit_lockouts
                tot_van_ent_all += van_res.van_entrapments

            inj_diff = max(injected_vals) - min(injected_vals)
            max_inj_diff_all = max(max_inj_diff_all, inj_diff)

            # Compute fraction of full-compliance (p=1.00 vs p=0.00) gain retained at p=0.25, 0.50, 0.75
            r0 = by_p["0.00"]
            r1 = by_p["1.00"]
            arr_gain_full = r1["total_arrived_vehicles"] - r0["total_arrived_vehicles"]
            ent_red_full = r0["total_simulated_entrapped_vehicles"] - r1["total_simulated_entrapped_vehicles"]
            pq_red_full = r0["peak_network_queue_vehicles"] - r1["peak_network_queue_vehicles"]

            retention: dict[str, Any] = {}
            for p in (0.25, 0.50, 0.75, 1.00):
                pk = f"{p:.2f}"
                rp = by_p[pk]
                retention[pk] = {
                    "arrived_delta_vs_p0": round(rp["total_arrived_vehicles"] - r0["total_arrived_vehicles"], 2),
                    "entrapped_delta_vs_p0": round(rp["total_simulated_entrapped_vehicles"] - r0["total_simulated_entrapped_vehicles"], 2),
                    "peak_queue_delta_vs_p0": round(rp["peak_network_queue_vehicles"] - r0["peak_network_queue_vehicles"], 2),
                    "clearance_gain_retained_frac": (
                        round((rp["total_arrived_vehicles"] - r0["total_arrived_vehicles"]) / arr_gain_full, 4)
                        if arr_gain_full > 1.0
                        else None
                    ),
                    "entrapment_reduction_retained_frac": (
                        round((r0["total_simulated_entrapped_vehicles"] - rp["total_simulated_entrapped_vehicles"]) / ent_red_full, 4)
                        if ent_red_full > 1.0
                        else None
                    ),
                    "peak_queue_reduction_retained_frac": (
                        round((r0["peak_network_queue_vehicles"] - rp["peak_network_queue_vehicles"]) / pq_red_full, 4)
                        if pq_red_full > 1.0
                        else None
                    ),
                }

            ad_results[ad_key] = {
                "by_compliance": by_p,
                "retention_vs_full_s4": retention,
                "max_injected_demand_diff": round(inj_diff, 6),
                "stream_monotonicity_violations": int(stream_mono),
            }
            print(
                f"    [{ad_key:23s}] arr: p0={r0['total_arrived_vehicles']:7.1f} -> p25={by_p['0.25']['total_arrived_vehicles']:7.1f} "
                f"-> p50={by_p['0.50']['total_arrived_vehicles']:7.1f} -> p75={by_p['0.75']['total_arrived_vehicles']:7.1f} "
                f"-> p100={r1['total_arrived_vehicles']:7.1f} | "
                f"ent: {r0['total_simulated_entrapped_vehicles']:6.1f} -> {by_p['0.25']['total_simulated_entrapped_vehicles']:6.1f} "
                f"-> {by_p['0.50']['total_simulated_entrapped_vehicles']:6.1f} -> {by_p['0.75']['total_simulated_entrapped_vehicles']:6.1f} "
                f"-> {r1['total_simulated_entrapped_vehicles']:6.1f} | "
                f"p50_ent_ret={retention['0.50']['entrapment_reduction_retained_frac']}"
            )

        payload["fires"][fire_id] = {
            "display_name": bundle["display_name"],
            "region": bundle["region"],
            "biome": bundle["biome"],
            "is_real_demographics": bundle["is_real_demographics"],
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "n_corridors": len(ctx["corridors"]),
            "fire_wall_s": round(time.perf_counter() - t_f0, 2),
            "adapters": ad_results,
        }

        # Atomic checkpoint after each fire
        payload["overall_invariants"] = {
            "G1_pass": bool(
                tot_fifo_all == 0
                and max_mass_all < 1.0e-12
                and tot_mono_all == 0
                and tot_lockouts_all == 0
                and tot_van_ent_all == 0
                and max_inj_diff_all <= 1.0e-4
            ),
            "fifo_violations_total": int(tot_fifo_all),
            "max_mass_conservation_rel_err": float(max_mass_all),
            "monotonicity_violations_total": int(tot_mono_all),
            "false_last_exit_lockouts_total": int(tot_lockouts_all),
            "van_entrapments_total": int(tot_van_ent_all),
            "max_injected_demand_diff": round(float(max_inj_diff_all), 6),
        }
        atomic_write_json(out_path, payload)

    # Aggregate median retention across all fire-adapters where full S4 improves over S1
    agg_ret: dict[str, Any] = {}
    for pk in ("0.25", "0.50", "0.75", "1.00"):
        c_vals, e_vals, q_vals = [], [], []
        for fdata in payload["fires"].values():
            for adata in fdata["adapters"].values():
                ret = adata["retention_vs_full_s4"][pk]
                if ret["clearance_gain_retained_frac"] is not None:
                    c_vals.append(ret["clearance_gain_retained_frac"])
                if ret["entrapment_reduction_retained_frac"] is not None:
                    e_vals.append(ret["entrapment_reduction_retained_frac"])
                if ret["peak_queue_reduction_retained_frac"] is not None:
                    q_vals.append(ret["peak_queue_reduction_retained_frac"])
        agg_ret[pk] = {
            "n_clearance_cases": len(c_vals),
            "median_clearance_gain_retained_frac": round(float(np.median(c_vals)), 4) if c_vals else None,
            "mean_clearance_gain_retained_frac": round(float(np.mean(c_vals)), 4) if c_vals else None,
            "n_entrapment_cases": len(e_vals),
            "median_entrapment_reduction_retained_frac": round(float(np.median(e_vals)), 4) if e_vals else None,
            "mean_entrapment_reduction_retained_frac": round(float(np.mean(e_vals)), 4) if e_vals else None,
            "n_peak_queue_cases": len(q_vals),
            "median_peak_queue_reduction_retained_frac": round(float(np.median(q_vals)), 4) if q_vals else None,
            "mean_peak_queue_reduction_retained_frac": round(float(np.mean(q_vals)), 4) if q_vals else None,
        }
    payload["pooled_retention_summary"] = agg_ret
    atomic_write_json(out_path, payload)
    print(f"\n  Saved atomic Partial-Compliance Sweep JSON -> {out_path}")
    return payload


# ---------------------------------------------------------------------------
# Part 3: EAEV Attacks #1 & #6 — Trigger Timing & Spatial +/-1.5 km Perturbations
# ---------------------------------------------------------------------------

def _dominant_spread_axes(graph: DynamicGraph, fire_head_xy: tuple[float, float] | None) -> tuple[np.ndarray, np.ndarray]:
    """Compute deterministic unit spread axis `u_along` and perpendicular `u_cross` in UTM meters."""
    if graph.node_xy is None or graph.n_edges == 0:
        return np.array([1.0, 0.0]), np.array([0.0, 1.0])
    xy = np.asarray(graph.node_xy, dtype=float)
    t_arr = np.asarray(graph.tail, dtype=np.intp)
    h_arr = np.asarray(graph.head, dtype=np.intp)
    mids = 0.5 * (xy[t_arr] + xy[h_arr])

    burned_t = []
    burned_xy = []
    for e in range(graph.n_edges):
        if graph.B[e]:
            burned_t.append(float(graph.B[e][0][0]))
            burned_xy.append(mids[e])
    if len(burned_t) >= 10:
        bt = np.asarray(burned_t, dtype=float)
        bxy = np.asarray(burned_xy, dtype=float)
        q25 = float(np.quantile(bt, 0.25))
        q75 = float(np.quantile(bt, 0.75))
        early = bxy[bt <= q25]
        late = bxy[bt >= q75]
        if len(early) > 0 and len(late) > 0:
            vec = np.mean(late, axis=0) - np.mean(early, axis=0)
            norm = float(np.hypot(vec[0], vec[1]))
            if norm > 50.0:
                u_along = vec / norm
                u_cross = np.array([-u_along[1], u_along[0]], dtype=float)
                return u_along, u_cross
    # Fallback: fire_head_xy to graph centroid
    if fire_head_xy is not None:
        vec = np.mean(mids, axis=0) - np.asarray(fire_head_xy, dtype=float)
        norm = float(np.hypot(vec[0], vec[1]))
        if norm > 1.0:
            u_along = vec / norm
            u_cross = np.array([-u_along[1], u_along[0]], dtype=float)
            return u_along, u_cross
    return np.array([1.0, 0.0]), np.array([0.0, 1.0])


def _spatially_shift_oracle_adapter(
    graph: DynamicGraph,
    shift_xy: np.ndarray,
    *,
    max_match_m: float = 750.0,
) -> HistoricalOracleAdapter:
    """Rigidly shift reconstructed fire-arrival field by `shift_xy` (meters):
        T_shifted(x_e, y_e) = T_orig(nearest_edge(x_e - dx, y_e - dy)).
    """
    E = graph.n_edges
    if graph.node_xy is None or E == 0:
        return HistoricalOracleAdapter.from_dynamic_graph(graph, use_burnout=True)
    xy = np.asarray(graph.node_xy, dtype=float)
    mids = 0.5 * (xy[np.asarray(graph.tail, dtype=np.intp)] + xy[np.asarray(graph.head, dtype=np.intp)])
    orig_arr = np.array(
        [float(graph.B[e][0][0]) if graph.B[e] else math.inf for e in range(E)],
        dtype=float,
    )
    tree = cKDTree(mids)
    q_pts = mids - shift_xy[None, :]
    dists, idxs = tree.query(q_pts, k=1)

    shifted_map: dict[int, float] = {}
    for e in range(E):
        if float(dists[e]) <= max_match_m:
            t_val = float(orig_arr[int(idxs[e])])
            if math.isfinite(t_val):
                shifted_map[e] = t_val
    return HistoricalOracleAdapter(
        edge_arrival_s=shifted_map,
        use_burnout=True,
        source_label=f"shifted_oracle_dx{int(round(shift_xy[0]))}_dy{int(round(shift_xy[1]))}",
    )


def _perturb_spatial_shift_stream(
    graph: DynamicGraph,
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    shift_xy: np.ndarray,
    eval_edges: Sequence[int],
    *,
    max_match_m: float = 750.0,
) -> dict[float, dict[int, EdgeHazardState]]:
    """Rigidly translate a 2D `EdgeHazardState` field by `shift_xy` meters (`+/- 1.5 km`):

        state_shifted(e, t) = state_base(nearest_edge(mid_e - shift_xy), t)

    Strictly preserves `0 <= CIV <= VAN <= ENG <= 1` monotonicity, causality, and
    unobserved telemetry fail-safety while shifting corridor point-of-impact geometry
    across the road network without re-invoking Layer 1/2 physics.
    """
    if graph.node_xy is None or not eval_edges:
        return {float(t): dict(m) for t, m in base_stream.items()}
    eids = [int(e) for e in eval_edges]
    xy = np.asarray(graph.node_xy, dtype=float)
    t_arr = np.asarray(graph.tail, dtype=np.intp)
    h_arr = np.asarray(graph.head, dtype=np.intp)
    e_arr = np.asarray(eids, dtype=np.intp)
    mids = 0.5 * (xy[t_arr[e_arr]] + xy[h_arr[e_arr]])

    tree = cKDTree(mids)
    q_pts = mids - shift_xy[None, :]
    dists, idxs = tree.query(q_pts, k=1)

    src_map: list[tuple[int, int]] = []
    for i, e in enumerate(eids):
        if float(dists[i]) <= max_match_m:
            src_map.append((e, eids[int(idxs[i])]))
        else:
            src_map.append((e, -1))

    out: dict[float, dict[int, EdgeHazardState]] = {}
    for t, st_map in base_stream.items():
        t_f = float(t)
        tick_out: dict[int, EdgeHazardState] = {}
        for e, src_e in src_map:
            orig_st = st_map.get(e)
            if orig_st is not None and not orig_st.telemetry_observed:
                tick_out[e] = orig_st
            elif src_e >= 0 and src_e in st_map:
                tick_out[e] = dataclasses.replace(st_map[src_e], edge_id=e, t_eval_s=t_f)
            else:
                tick_out[e] = EdgeHazardState(
                    edge_id=e,
                    t_eval_s=t_f,
                    p_passable_civ=1.0,
                    p_passable_van=1.0,
                    p_passable_eng=1.0,
                    p_spot=0.0,
                    dominant_mechanism="NONE",
                    speed_factor=1.0,
                    t_block_est_s=None,
                    telemetry_observed=True,
                    requires_human_review=False,
                    avoid_band_civ=False,
                    q_rad_kw_m2=0.0,
                    hard_fire_overlap=False,
                    coarse_uncertainty_only=False,
                    speed_factor_van=1.0,
                    speed_factor_eng=1.0,
                )
        out[t_f] = tick_out
    return out


def _corridor_blockage_times(
    corridors: Sequence[ExitCorridor],
    stream: Mapping[float, Mapping[int, EdgeHazardState]],
    horizon_s: int,
) -> dict[str, float]:
    """Compute first tick `t` where each corridor's min `p_passable_civ < 0.50`
    (confirmed or observed), or `horizon_s + 3600` if never blocked within `H`.
    """
    ts = sorted(float(t) for t in stream.keys())
    unblocked_sentinel = float(horizon_s + 3600)
    out: dict[str, float] = {}
    for c in corridors:
        t_first = unblocked_sentinel
        for t in ts:
            st_map = stream[t]
            min_pc = min(
                (st_map[e].p_passable_civ for e in c.edges if e in st_map and st_map[e].telemetry_observed),
                default=1.0,
            )
            if min_pc < P_PASSABLE_BLOCK_THRESHOLD:
                t_first = t
                break
        out[c.name] = t_first
    return out


def _compare_corridor_blockage_ordering(
    base_times: Mapping[str, float],
    pert_times: Mapping[str, float],
    horizon_s: int,
) -> dict[str, Any]:
    """Quantify variance in corridor blockage ordering: Kendall's tau, Spearman's rho,
    pairwise inversions, first-blocked corridor identity, and timing shifts (min).
    """
    names = sorted(base_times.keys())
    K = len(names)
    sentinel = float(horizon_s + 3600)
    b_arr = np.array([base_times[nm] for nm in names], dtype=float)
    p_arr = np.array([pert_times[nm] for nm in names], dtype=float)

    # Pairwise rank inversions (strict reversals where i < j in base but i > j in pert)
    comparable_pairs = 0
    inversions = 0
    for i in range(K):
        for j in range(i + 1, K):
            db = b_arr[i] - b_arr[j]
            dp = p_arr[i] - p_arr[j]
            if abs(db) > 1.0e-6 or abs(dp) > 1.0e-6:
                comparable_pairs += 1
                if (db < -1.0e-6 and dp > 1.0e-6) or (db > 1.0e-6 and dp < -1.0e-6):
                    inversions += 1

    if K >= 2 and (np.ptp(b_arr) > 0.0 and np.ptp(p_arr) > 0.0):
        kt = kendalltau(b_arr, p_arr)
        sr = spearmanr(b_arr, p_arr)
        tau_val = None if not math.isfinite(float(kt.statistic)) else round(float(kt.statistic), 4)
        rho_val = None if not math.isfinite(float(sr.statistic)) else round(float(sr.statistic), 4)
    elif K >= 2 and np.allclose(b_arr, p_arr):
        tau_val = 1.0
        rho_val = 1.0
    else:
        tau_val = None
        rho_val = None

    base_blocked = [(base_times[nm], nm) for nm in names if base_times[nm] < sentinel - 1.0]
    pert_blocked = [(pert_times[nm], nm) for nm in names if pert_times[nm] < sentinel - 1.0]
    base_first_min = min(t for t, _ in base_blocked) if base_blocked else None
    pert_first_min = min(t for t, _ in pert_blocked) if pert_blocked else None
    base_first_set = sorted(nm for t, nm in base_blocked if base_first_min is not None and abs(t - base_first_min) <= 1.0e-6)
    pert_first_set = sorted(nm for t, nm in pert_blocked if pert_first_min is not None and abs(t - pert_first_min) <= 1.0e-6)
    first_corridor_preserved = bool(
        (not base_first_set and not pert_first_set)
        or (set(base_first_set) & set(pert_first_set))
    )

    both_blocked_shifts_min = [
        (pert_times[nm] - base_times[nm]) / 60.0
        for nm in names
        if base_times[nm] < sentinel - 1.0 and pert_times[nm] < sentinel - 1.0
    ]
    n_newly_blocked = sum(
        1 for nm in names if base_times[nm] >= sentinel - 1.0 and pert_times[nm] < sentinel - 1.0
    )
    n_newly_unblocked = sum(
        1 for nm in names if base_times[nm] < sentinel - 1.0 and pert_times[nm] >= sentinel - 1.0
    )

    return {
        "n_corridors": K,
        "n_blocked_base": len(base_blocked),
        "n_blocked_perturbed": len(pert_blocked),
        "n_newly_blocked": n_newly_blocked,
        "n_newly_unblocked": n_newly_unblocked,
        "kendall_tau": tau_val,
        "spearman_rho": rho_val,
        "pairwise_inversions": int(inversions),
        "comparable_pairs": int(comparable_pairs),
        "pairwise_inversion_rate": round(inversions / max(1, comparable_pairs), 4),
        "first_blocked_base": base_first_set,
        "first_blocked_perturbed": pert_first_set,
        "first_blocked_preserved": first_corridor_preserved,
        "median_block_shift_min": round(float(np.median(both_blocked_shifts_min)), 2) if both_blocked_shifts_min else None,
        "iqr_block_shift_min": (
            round(float(np.percentile(both_blocked_shifts_min, 75) - np.percentile(both_blocked_shifts_min, 25)), 2)
            if both_blocked_shifts_min
            else None
        ),
        "max_abs_block_shift_min": round(float(np.max(np.abs(both_blocked_shifts_min))), 2) if both_blocked_shifts_min else None,
    }


def run_perturbation_poi_subpixel_sweep(fires: Sequence[str] = ALL_SIX_FIRES) -> dict[str, Any]:
    """EAEV Attacks #1 & #6: Trigger timing (+15/+30/+60 min) and spatial +/-1.5 km
    corridor-arrival offset perturbations across all 6 CA+KR fires.
    """
    print("\n==================== [Exp 12 Sweep 2: EAEV Attacks #1 & #6 POI & Sub-Pixel Perturbations] ====================")
    out_path = RESULTS_EXP12 / "perturbation_poi_subpixel_sweep.json"

    payload: dict[str, Any] = {
        "schema_version": "exp12.perturbation_poi_subpixel_sweep.v1",
        "generated_utc": utc_now_iso(),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "trigger_delays_s": list(TRIGGER_DELAYS_S),
        "spatial_shift_m": SPATIAL_SHIFT_M,
        "n_fires": len(fires),
        "fire_order": list(fires),
        "fires": {},
        "overall_invariants": {},
    }

    max_mass_all = 0.0
    tot_fifo_all = 0
    tot_mono_all = 0
    tot_lockouts_all = 0
    tot_van_ent_all = 0
    s4_strict_pass = 0
    s4_buf_strict_pass = 0
    total_cases = 0
    total_delayed_cases = 0
    all_spatial_taus: list[float] = []
    all_spatial_inv_rates: list[float] = []
    all_spatial_first_preserved: list[bool] = []
    all_timing_taus: list[float] = []

    for fire_id in fires:
        t_f0 = time.perf_counter()
        print(f"\n  [POI & Sub-Pixel Perturbation Sweep: {fire_id}]")
        bundle = load_any_six_fire_bundle(fire_id)
        ctx = _prepare_fire_routing_context(bundle)
        g: DynamicGraph = ctx["graph"]
        snap = ctx["snap"]
        cfg = ctx["cfg"]
        fleet_cfg = ctx["fleet_cfg"]
        corridors = ctx["corridors"]

        u_along, u_cross = _dominant_spread_axes(g, snap.fire_head_xy)
        # Cross-ridge +/- 1.5 km is the primary sub-pixel ridge shift proxy (full S3/S4 CTM + ordering);
        # Along-spread +/- 1.5 km additionally audits corridor blockage ordering variance along the spread axis.
        spatial_scenarios_full = (
            ("spatial_cross_+1.5km", SPATIAL_SHIFT_M * u_cross, True),
            ("spatial_cross_-1.5km", -SPATIAL_SHIFT_M * u_cross, True),
            ("spatial_along_+1.5km", SPATIAL_SHIFT_M * u_along, False),
            ("spatial_along_-1.5km", -SPATIAL_SHIFT_M * u_along, False),
        )

        ad_entries: dict[str, Any] = {}
        for ad_key, base_adapter in (
            ("historical_oracle", bundle["oracle_adapter"]),
            (bundle["pass4_adapter_key"], bundle["pass4_adapter"]),
        ):
            base_stream = base_adapter.evaluate_stream(g, ctx["ticks"], edge_ids=ctx["eval_edges"])
            base_c_times = _corridor_blockage_times(corridors, base_stream, g.H)

            scenarios_to_run: list[tuple[str, str, dict[float, dict[int, EdgeHazardState]], float, bool]] = [
                ("baseline", "baseline", base_stream, 0.0, True)
            ]

            # Attack #1: Initial satellite trigger timing delays (+15, +30, +60 min)
            for delay_s in TRIGGER_DELAYS_S:
                sname = f"trigger_delay_+{delay_s // 60}m"
                p_stream, _ = perturb_p1_time_shift(base_stream, float(delay_s))
                scenarios_to_run.append((sname, "trigger_timing_delay", p_stream, float(delay_s), True))

            # Attack #6: Spatial +/- 1.5 km sub-pixel ridge shift proxy (cross-ridge full CTM + along-spread ordering)
            for sname, svec, run_ctm in spatial_scenarios_full:
                if isinstance(base_adapter, PASS4G4SpottingAdapter):
                    p_stream = _perturb_spatial_shift_stream(g, base_stream, svec, ctx["eval_edges"])
                else:
                    pert_ad = _spatially_shift_oracle_adapter(g, svec)
                    p_stream = pert_ad.evaluate_stream(g, ctx["ticks"], edge_ids=ctx["eval_edges"])
                scenarios_to_run.append((sname, "spatial_subpixel_1.5km", p_stream, 0.0, run_ctm))

            case_rows: dict[str, Any] = {}
            for sname, group, p_stream, delay_s, run_ctm in scenarios_to_run:
                s_mono = sum(count_monotonicity_violations(m) for m in p_stream.values())
                tot_mono_all += s_mono

                pert_c_times = _corridor_blockage_times(corridors, p_stream, g.H)
                ord_cmp = _compare_corridor_blockage_ordering(base_c_times, pert_c_times, g.H)

                if group == "spatial_subpixel_1.5km":
                    if ord_cmp["kendall_tau"] is not None:
                        all_spatial_taus.append(ord_cmp["kendall_tau"])
                    all_spatial_inv_rates.append(ord_cmp["pairwise_inversion_rate"])
                    all_spatial_first_preserved.append(ord_cmp["first_blocked_preserved"])
                elif group == "trigger_timing_delay":
                    if ord_cmp["kendall_tau"] is not None:
                        all_timing_taus.append(ord_cmp["kendall_tau"])

                if not run_ctm:
                    case_rows[sname] = {
                        "group": group,
                        "trigger_delay_s": delay_s,
                        "ctm_evaluated": False,
                        "corridor_blockage_ordering": ord_cmp,
                        "invariants": {
                            "stream_monotonicity_violations": int(s_mono),
                        },
                    }
                    print(
                        f"    [{ad_key:23s} | {sname:21s}] tau={str(ord_cmp['kendall_tau']):>6s} "
                        f"inv={ord_cmp['pairwise_inversions']:2d}/{ord_cmp['comparable_pairs']:2d} "
                        f"1st_ok={str(ord_cmp['first_blocked_preserved']):5s} | (ordering audit)"
                    )
                    continue

                total_cases += 1
                g_van_civ = build_van_passable_graph(g, p_stream, allow_thermal_van_corridors=False)
                g_van_s4 = build_van_passable_graph(g, p_stream, allow_thermal_van_corridors=True)

                r3 = run_strategy_simulation(
                    g, ctx["vpop"], snap.task.shelters, p_stream,
                    strategy="S3", adapter_name=f"{ad_key}:{sname}",
                    corridors=corridors, shared_ctm=ctx["sctm"],
                    origin_fire_s=ctx["origin_fire_s"], cfg=cfg,
                )
                r4 = run_strategy_simulation(
                    g, ctx["vpop"], snap.task.shelters, p_stream,
                    strategy="S4", adapter_name=f"{ad_key}:{sname}",
                    corridors=corridors, shared_ctm=ctx["sctm"],
                    origin_fire_s=ctx["origin_fire_s"], cfg=cfg,
                )
                v3 = solve_deadline_aware_rescue(
                    snap, g_van_civ, r3.d_td_van, fleet_cfg=fleet_cfg,
                    vulnerability_by_node=ctx["vuln_by_node"],
                )
                v4 = solve_deadline_aware_rescue(
                    snap, g_van_s4, r4.d_td_van, fleet_cfg=fleet_cfg,
                    vulnerability_by_node=ctx["vuln_by_node"],
                )

                # For delayed trigger cases, also test operator-level Stage A lag-buffered S4 (`S4_buf`)
                r4_buf = None
                v4_buf = None
                s4_buf_row = None
                s4_buf_delta = None
                if delay_s > 0.0:
                    total_delayed_cases += 1
                    buf_stream = apply_operator_lag_buffer_to_stream(p_stream, lag_bound_s=delay_s)
                    r4_buf = run_strategy_simulation(
                        g, ctx["vpop"], snap.task.shelters, buf_stream,
                        strategy="S4", adapter_name=f"{ad_key}:{sname}:buf",
                        corridors=corridors, shared_ctm=ctx["sctm"],
                        origin_fire_s=ctx["origin_fire_s"], cfg=cfg,
                    )
                    v4_buf = solve_deadline_aware_rescue(
                        snap, g_van_s4, r4_buf.d_td_van, fleet_cfg=fleet_cfg,
                        vulnerability_by_node=ctx["vuln_by_node"],
                    )
                    s4_buf_row = _sim_metrics_compact(r4_buf, v4_buf)
                    s4_buf_delta = round(r4_buf.total_simulated_entrapped_vehicles - r3.total_simulated_entrapped_vehicles, 4)
                    if s4_buf_delta <= 1.0e-6:
                        s4_buf_strict_pass += 1

                for rr, vv in [(r3, v3), (r4, v4)] + ([(r4_buf, v4_buf)] if r4_buf is not None else []):
                    max_mass_all = max(max_mass_all, rr.max_mass_conservation_rel_err)
                    tot_fifo_all += rr.fifo_violations_civ + rr.fifo_violations_van
                    tot_mono_all += rr.monotonicity_violations
                    tot_lockouts_all += rr.false_last_exit_lockouts
                    tot_van_ent_all += vv.van_entrapments

                d_ent = round(r4.total_simulated_entrapped_vehicles - r3.total_simulated_entrapped_vehicles, 4)
                s4_ok = bool(d_ent <= 1.0e-6)
                if s4_ok:
                    s4_strict_pass += 1

                g1_case = bool(
                    r3.fifo_violations_civ == 0 and r3.fifo_violations_van == 0
                    and r4.fifo_violations_civ == 0 and r4.fifo_violations_van == 0
                    and r3.max_mass_conservation_rel_err < 1.0e-12
                    and r4.max_mass_conservation_rel_err < 1.0e-12
                    and s_mono == 0
                    and r3.false_last_exit_lockouts == 0 and r4.false_last_exit_lockouts == 0
                    and v3.van_entrapments == 0 and v4.van_entrapments == 0
                    and (r4_buf is None or (
                        r4_buf.fifo_violations_civ == 0 and r4_buf.fifo_violations_van == 0
                        and r4_buf.max_mass_conservation_rel_err < 1.0e-12
                        and r4_buf.false_last_exit_lockouts == 0
                        and v4_buf.van_entrapments == 0
                    ))
                )

                case_rows[sname] = {
                    "group": group,
                    "trigger_delay_s": delay_s,
                    "ctm_evaluated": True,
                    "corridor_blockage_ordering": ord_cmp,
                    "S3": _sim_metrics_compact(r3, v3),
                    "S4": _sim_metrics_compact(r4, v4),
                    "S4_operator_buffered": s4_buf_row,
                    "invariants": {
                        "G1_pass": g1_case,
                        "stream_monotonicity_violations": int(s_mono),
                        "s4_vs_s3_entrapment_delta": d_ent,
                        "s4_strict_safe": s4_ok,
                        "s4_buf_vs_s3_entrapment_delta": s4_buf_delta,
                        "s4_buf_strict_safe": None if s4_buf_delta is None else bool(s4_buf_delta <= 1.0e-6),
                        "s4_vs_s3_rescue_delta": int(v4.residents_transported - v3.residents_transported),
                    },
                }
                buf_str = f" dEnt_buf={s4_buf_delta:+.2f}" if s4_buf_delta is not None else ""
                print(
                    f"    [{ad_key:23s} | {sname:21s}] tau={str(ord_cmp['kendall_tau']):>6s} "
                    f"inv={ord_cmp['pairwise_inversions']:2d}/{ord_cmp['comparable_pairs']:2d} "
                    f"1st_ok={str(ord_cmp['first_blocked_preserved']):5s} | "
                    f"S3_ent={r3.total_simulated_entrapped_vehicles:6.1f} dEnt(S4-S3)={d_ent:+.2f}{buf_str} | G1={g1_case}"
                )

            ad_entries[ad_key] = {
                "base_corridor_blockage_times_s": {k: (None if v >= g.H + 3500 else int(v)) for k, v in base_c_times.items()},
                "cases": case_rows,
            }

        payload["fires"][fire_id] = {
            "display_name": bundle["display_name"],
            "region": bundle["region"],
            "biome": bundle["biome"],
            "is_real_demographics": bundle["is_real_demographics"],
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "n_corridors": len(corridors),
            "spread_axis_unit_xy": [round(float(u_along[0]), 4), round(float(u_along[1]), 4)],
            "cross_ridge_axis_unit_xy": [round(float(u_cross[0]), 4), round(float(u_cross[1]), 4)],
            "fire_wall_s": round(time.perf_counter() - t_f0, 2),
            "adapters": ad_entries,
        }

        payload["overall_invariants"] = {
            "G1_pass": bool(
                tot_fifo_all == 0
                and max_mass_all < 1.0e-12
                and tot_mono_all == 0
                and tot_lockouts_all == 0
                and tot_van_ent_all == 0
            ),
            "total_cases": int(total_cases),
            "fifo_violations_total": int(tot_fifo_all),
            "max_mass_conservation_rel_err": float(max_mass_all),
            "monotonicity_violations_total": int(tot_mono_all),
            "false_last_exit_lockouts_total": int(tot_lockouts_all),
            "van_entrapments_total": int(tot_van_ent_all),
            "s4_strict_safe_cases": int(s4_strict_pass),
            "s4_strict_safe_rate": round(s4_strict_pass / max(1, total_cases), 4),
            "delayed_cases_total": int(total_delayed_cases),
            "s4_operator_buffered_strict_safe_delayed_cases": int(s4_buf_strict_pass),
            "s4_operator_buffered_strict_safe_rate": round(s4_buf_strict_pass / max(1, total_delayed_cases), 4),
            "spatial_1.5km_ordering_variance": {
                "n_cases_with_tau": len(all_spatial_taus),
                "median_kendall_tau": round(float(np.median(all_spatial_taus)), 4) if all_spatial_taus else None,
                "min_kendall_tau": round(float(np.min(all_spatial_taus)), 4) if all_spatial_taus else None,
                "mean_pairwise_inversion_rate": round(float(np.mean(all_spatial_inv_rates)), 4) if all_spatial_inv_rates else None,
                "first_blocked_preserved_rate": round(sum(all_spatial_first_preserved) / max(1, len(all_spatial_first_preserved)), 4),
            },
            "trigger_delay_ordering_variance": {
                "n_cases_with_tau": len(all_timing_taus),
                "median_kendall_tau": round(float(np.median(all_timing_taus)), 4) if all_timing_taus else None,
                "min_kendall_tau": round(float(np.min(all_timing_taus)), 4) if all_timing_taus else None,
            },
        }
        atomic_write_json(out_path, payload)

    print(f"\n  Saved atomic POI & Sub-Pixel Perturbation Sweep JSON -> {out_path}")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Experiment 12 Corridor-Lift Benchmark & EAEV Audits")
    parser.add_argument("--only-benchmark", action="store_true", help="Run Step 2 Uiseong & Camp Fire benchmark only")
    parser.add_argument("--only-compliance", action="store_true", help="Run Sweep 1 partial-compliance sweep only")
    parser.add_argument("--only-perturbations", action="store_true", help="Run Sweep 2 POI/sub-pixel perturbation sweep only")
    parser.add_argument("--fires", nargs="+", default=list(ALL_SIX_FIRES), help="Subset of fires to run")
    args = parser.parse_args()

    run_all = not (args.only_benchmark or args.only_compliance or args.only_perturbations)
    t0 = time.perf_counter()

    if run_all or args.only_benchmark:
        run_corridor_lift_benchmark()
    if run_all or args.only_compliance:
        run_partial_compliance_sweep(args.fires)
    if run_all or args.only_perturbations:
        run_perturbation_poi_subpixel_sweep(args.fires)

    print(f"\n[Exp 12 Complete] Total wall time: {time.perf_counter() - t0:.1f} s")


if __name__ == "__main__":
    main()
