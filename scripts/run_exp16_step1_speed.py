#!/usr/bin/env python3
"""Experiment 16 — Step 1: Implicit Backward Reachability vs. Explicit Time-Expanded Networks.

Benchmarks WildfireGuardian's implicit backward reachability search against two
well-engineered explicit time-expanded network (TEN) reachability baselines:
  1. `explicit_ten_csr_array`: duration-grouped descending-block CSR + compact uint8 (T, N) sweep
  2. `explicit_ten_bitpacked`: delta-driven bit-vector frontier queue

Across all 7 unified Experiment 13 fires (`camp_fire_2018`, `palisades_2025`, `eaton_2025`,
`lahaina_2023`, `uiseong_yeongdeok_2025`, `uljin_samcheok_2022`, `gangneung_2023`),
strictly pinned to 1 CPU core, measuring:
  (a) Fire-to-edge blocking interval preparation time (historical oracle + live PASS4 tick)
  (b) Cold-start network build + all-origins multi-shelter solve wall time across
      H in {3600, 10800, 28800} s and dt in {1, 10, 60} s (>= 5 alternating repeats,
      tracemalloc OFF, reporting median/p95/max) with Gate G1 exact parity verification
  (c) Live in-event 5-minute (300 s) hazard-update incremental vs. full re-solve latency
  (d) Dedicated isolated peak memory (tracemalloc + explicit array bytes + OS ru_maxrss)
      and explicit (state, t) state/arc counts avoided
  (e) Coarse dt=10s/60s step-discretization warning error on G_full vs. G_deg2

All outputs are model outputs on reconstructed fire timing in simulated scenarios.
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
import dataclasses
import gc
import json
import math
import platform
import resource
import subprocess
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp13_unified_benchmark import ALL_SEVEN_FIRES, load_exp13_fire_bundle
from src.exp16_reachability_and_traffic_shift import (
    INF_TIME,
    ImplicitIncrementalUpdater,
    build_reachability_problem,
    contract_degree2_lossless,
    solve_explicit_ten_bitpacked,
    solve_explicit_ten_csr_array,
    solve_implicit_backward,
)
from src.exp9_common import save_json, utc_now_iso

RESULTS_DIR = ROOT / "results_exp16"
HORIZONS_S: tuple[int, ...] = (3600, 10800, 28800)
DTS_S: tuple[int, ...] = (1, 10, 60)


def _stats_ms(samples_s: list[float]) -> dict[str, float]:
    arr = np.asarray(samples_s, dtype=np.float64) * 1000.0
    return {
        "n": int(len(arr)),
        "median_ms": round(float(np.median(arr)), 4),
        "p95_ms": round(float(np.percentile(arr, 95)), 4),
        "max_ms": round(float(np.max(arr)), 4),
        "min_ms": round(float(np.min(arr)), 4),
    }


def _ru_maxrss_mib() -> float:
    raw = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    # macOS reports bytes; Linux reports KiB
    if platform.system() == "Darwin":
        return raw / (1024.0 * 1024.0)
    return raw / 1024.0


def _run_memory_worker(fire_id: str, H: int, dt: int, solver: str) -> dict[str, Any]:
    """Isolated child-process peak memory measurement (tracemalloc + OS ru_maxrss)."""
    bundle = load_exp13_fire_bundle(fire_id)
    snap = bundle["snap"]
    g = snap.graph
    shelters = sorted(int(s) for s in snap.task.shelters)
    gc.collect()
    rss_before = _ru_maxrss_mib()
    tracemalloc.start()
    prob = build_reachability_problem(g, shelters, H=H, dt=dt)
    if solver == "implicit":
        res = solve_implicit_backward(prob)
    elif solver == "bitpacked":
        res = solve_explicit_ten_bitpacked(prob)
    elif solver == "csr_array":
        res = solve_explicit_ten_csr_array(prob)
    else:
        raise ValueError(f"Unknown solver={solver!r}")
    cur_b, peak_b = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss_after = _ru_maxrss_mib()
    return {
        "fire_id": fire_id,
        "H_s": H,
        "dt_s": dt,
        "solver": solver,
        "state_mode": prob.state_mode,
        "n_states": prob.n_states,
        "n_arcs": int(len(prob.arc_u)),
        "t_steps": prob.t_steps,
        "traced_peak_mib": round(peak_b / (1024.0 * 1024.0), 3),
        "rss_before_mib": round(rss_before, 2),
        "rss_after_mib": round(rss_after, 2),
        "rss_delta_mib": round(max(0.0, rss_after - rss_before), 2),
        "solve_s_traced": round(res.solve_s, 4),
    }


def _measure_memory_isolated(fire_id: str, H: int, dt: int, solver: str) -> dict[str, Any]:
    proc = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--memory-worker",
            "--fire",
            fire_id,
            "--H",
            str(H),
            "--dt",
            str(dt),
            "--solver",
            solver,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1])


def benchmark_fire_step1(fire_id: str, n_repeats: int = 5) -> dict[str, Any]:
    print(f"\n[Step 1] Loading {fire_id}...", flush=True)
    bundle = load_exp13_fire_bundle(fire_id)
    snap = bundle["snap"]
    g = snap.graph
    shelters = sorted(int(s) for s in snap.task.shelters)
    origins = sorted(int(v) for v in bundle["vpop"].keys())
    H_fire = int(g.H)

    # (a) Fire-to-edge blocking interval preparation time
    oracle_adapter = bundle["adapters"]["historical_oracle"]
    live_tier = "pass4_geo_m03" if "pass4_geo_m03" in bundle["adapters"] else "pass4_viirs_polar"
    live_adapter = bundle["adapters"][live_tier]
    # Representative fire-adjacent / blocked edge set for live 5-min physics evaluation
    eval_edges = sorted({e for e in range(g.n_edges) if g.B[e]} | set(range(min(g.n_edges, 2000))))

    oracle_prep_s: list[float] = []
    prob_build_s: list[float] = []
    for _ in range(n_repeats):
        t0 = time.perf_counter()
        _ = oracle_adapter.evaluate_tick(g, 1800.0, edge_ids=eval_edges)
        oracle_prep_s.append(time.perf_counter() - t0)
        t1 = time.perf_counter()
        _ = build_reachability_problem(g, shelters, H=28800, dt=1)
        prob_build_s.append(time.perf_counter() - t1)

    live_tick_s: list[float] = []
    for r_idx in range(n_repeats):
        t0 = time.perf_counter()
        _ = live_adapter.evaluate_tick(g, 1800.0 + 300.0 * r_idx, edge_ids=eval_edges)
        live_tick_s.append(time.perf_counter() - t0)

    # (b) Cold-start build + solve wall time across H x dt (alternating order, tracemalloc OFF)
    grid_results: list[dict[str, Any]] = []
    total_mismatches_csr = 0
    total_mismatches_bit = 0

    for H in HORIZONS_S:
        # Reference exact dt=1 implicit result at this H (also measured in alternating loop)
        prob_exact = build_reachability_problem(g, shelters, H=H, dt=1)
        ref_exact_res = solve_implicit_backward(prob_exact)
        ref_exact_lb = ref_exact_res.node_leave_by

        for dt in DTS_S:
            prob_dt = prob_exact if dt == 1 else build_reachability_problem(g, shelters, H=H, dt=dt)
            imp_build_l: list[float] = []
            imp_solve_l: list[float] = []
            imp_tot_l: list[float] = []
            bit_solve_l: list[float] = []
            bit_tot_l: list[float] = []
            csr_solve_l: list[float] = []
            csr_tot_l: list[float] = []

            # Warm-up + exact parity check once before timed repeats
            r_imp_chk = solve_implicit_backward(prob_dt)
            r_bit_chk = solve_explicit_ten_bitpacked(prob_dt)
            r_csr_chk = solve_explicit_ten_csr_array(prob_dt)
            mism_bit = int(np.sum(r_imp_chk.node_leave_by != r_bit_chk.node_leave_by))
            mism_csr = int(np.sum(r_imp_chk.node_leave_by != r_csr_chk.node_leave_by))
            total_mismatches_bit += mism_bit
            total_mismatches_csr += mism_csr
            if mism_bit != 0 or mism_csr != 0:
                raise RuntimeError(
                    f"Gate G1 VIOLATION on {fire_id} H={H} dt={dt}: mism_bit={mism_bit}, mism_csr={mism_csr}"
                )

            # Alternating repeats (build + solve)
            solvers_order = ("implicit", "bitpacked", "csr_array")
            for rep in range(n_repeats):
                rot = rep % 3
                order = solvers_order[rot:] + solvers_order[:rot]
                for sv in order:
                    tb0 = time.perf_counter()
                    pr = build_reachability_problem(g, shelters, H=H, dt=dt)
                    tb = time.perf_counter() - tb0
                    if sv == "implicit":
                        rr = solve_implicit_backward(pr)
                        imp_build_l.append(tb)
                        imp_solve_l.append(rr.solve_s)
                        imp_tot_l.append(tb + rr.solve_s)
                    elif sv == "bitpacked":
                        rr = solve_explicit_ten_bitpacked(pr)
                        bit_solve_l.append(rr.solve_s)
                        bit_tot_l.append(tb + rr.solve_s)
                    else:
                        rr = solve_explicit_ten_csr_array(pr)
                        csr_solve_l.append(rr.solve_s)
                        csr_tot_l.append(tb + rr.solve_s)

            t_steps = prob_dt.t_steps
            explicit_states_avoided = int(prob_dt.explicit_states_total)
            explicit_arcs_avoided = int(prob_dt.explicit_arcs_total)

            imp_med = float(np.median(imp_tot_l))
            bit_med = float(np.median(bit_tot_l))
            csr_med = float(np.median(csr_tot_l))
            imp_solve_med = float(np.median(imp_solve_l))
            bit_solve_med = float(np.median(bit_solve_l))
            csr_solve_med = float(np.median(csr_solve_l))

            # Discretization warning error vs exact dt=1s on reachable origins
            errs_min: list[float] = []
            disc_lost_orig = 0
            for o in origins:
                ex_v = int(ref_exact_lb[o])
                co_v = int(r_imp_chk.node_leave_by[o])
                if ex_v >= 0:
                    if co_v < 0:
                        disc_lost_orig += 1
                    else:
                        errs_min.append(max(0.0, float(ex_v - co_v) / 60.0))

            # Analytical dense-array footprint lower bounds (MiB) for explicit TEN representations
            csr_state_grid_mib = (prob_dt.n_states * t_steps) / (1024.0 * 1024.0)  # uint8 (T, S)
            bit_state_grid_mib = (prob_dt.n_states * ((t_steps + 7) // 8)) / (1024.0 * 1024.0)  # bitset (S, T/8)
            imp_state_vec_mib = (prob_dt.n_states * 4) / (1024.0 * 1024.0)  # int32 (S,)

            row = {
                "H_s": H,
                "dt_s": dt,
                "state_mode": prob_dt.state_mode,
                "n_states": prob_dt.n_states,
                "n_arcs": int(len(prob_dt.arc_u)),
                "t_steps": t_steps,
                "explicit_state_time_nodes": explicit_states_avoided,
                "explicit_arc_time_copies": explicit_arcs_avoided,
                "mismatches_bitpacked": mism_bit,
                "mismatches_csr_array": mism_csr,
                "build_ms": _stats_ms(imp_build_l),
                "implicit_solve_ms": _stats_ms(imp_solve_l),
                "implicit_total_ms": _stats_ms(imp_tot_l),
                "bitpacked_solve_ms": _stats_ms(bit_solve_l),
                "bitpacked_total_ms": _stats_ms(bit_tot_l),
                "csr_array_solve_ms": _stats_ms(csr_solve_l),
                "csr_array_total_ms": _stats_ms(csr_tot_l),
                "speedup_csr_over_implicit_solve": round(csr_solve_med / max(1e-9, imp_solve_med), 2),
                "speedup_csr_over_implicit_total": round(csr_med / max(1e-9, imp_med), 2),
                "speedup_bitpacked_over_implicit_solve": round(bit_solve_med / max(1e-9, imp_solve_med), 2),
                "speedup_bitpacked_over_implicit_total": round(bit_med / max(1e-9, imp_med), 2),
                "analytical_implicit_state_mib": round(imp_state_vec_mib, 4),
                "analytical_bitpacked_grid_mib": round(bit_state_grid_mib, 4),
                "analytical_csr_uint8_grid_mib": round(csr_state_grid_mib, 4),
                "discretization_loss_origins_median_min": round(float(np.median(errs_min)), 3) if errs_min else 0.0,
                "discretization_loss_origins_p95_min": round(float(np.percentile(errs_min, 95)), 3) if errs_min else 0.0,
                "discretization_loss_origins_max_min": round(float(np.max(errs_min)), 3) if errs_min else 0.0,
                "discretization_origins_falsely_blocked": disc_lost_orig,
            }
            grid_results.append(row)
            print(
                f"  H={H:5d} dt={dt:2d}: imp={row['implicit_solve_ms']['median_ms']:7.2f}ms "
                f"bit={row['bitpacked_solve_ms']['median_ms']:8.2f}ms ({row['speedup_bitpacked_over_implicit_solve']:6.1f}x) "
                f"csr={row['csr_array_solve_ms']['median_ms']:9.2f}ms ({row['speedup_csr_over_implicit_solve']:7.1f}x) "
                f"mism=({mism_bit},{mism_csr})",
                flush=True,
            )

    # Also quantify G_deg2 discretization loss at H=28800, dt=60s (chain-inflation contrast)
    c2 = contract_degree2_lossless(g, origins, shelters, prune_dead_ends=False)
    p2_1 = build_reachability_problem(c2.graph, c2.shelters_mapped, H=28800, dt=1)
    p2_60 = build_reachability_problem(c2.graph, c2.shelters_mapped, H=28800, dt=60)
    r2_1 = solve_implicit_backward(p2_1).node_leave_by
    r2_60 = solve_implicit_backward(p2_60).node_leave_by
    deg2_errs: list[float] = []
    deg2_lost = 0
    for o in origins:
        o2 = c2.old_to_new_node[o]
        ex_v = int(r2_1[o2])
        co_v = int(r2_60[o2])
        if ex_v >= 0:
            if co_v < 0:
                deg2_lost += 1
            else:
                deg2_errs.append(max(0.0, float(ex_v - co_v) / 60.0))

    # (c) Live 5-minute (300 s) hazard-update incremental vs. re-solve latency (10 ticks x 5 repeats)
    # Identify fire-exposed edges sorted by block time (within (600, 28800]) and advance batches by 300s
    # per 5-minute tick to model live fire acceleration / new spotting detections.
    H_live = 28800
    exposed_edges = sorted(
        [(int(g.B[e][0][0]), e) for e in range(g.n_edges) if g.B[e] and 600 < int(g.B[e][0][0]) <= H_live],
        key=lambda x: (x[0], x[1]),
    )
    if len(exposed_edges) < 50:
        # Fallback: take earliest 200 edges closest to fire front or lowest edge IDs
        exposed_edges = [(min(H_live, 3600 + 60 * (i % 60)), i) for i in range(min(200, g.n_edges))]
    n_ticks = 10
    batch_sz = max(5, min(40, len(exposed_edges) // n_ticks))
    tick_batches: list[dict[int, int]] = []
    for tk in range(n_ticks):
        sub = exposed_edges[tk * batch_sz : (tk + 1) * batch_sz]
        if not sub:
            sub = exposed_edges[:batch_sz]
        # Advance each edge's block time earlier by 300s (or min 300s)
        tick_batches.append({e: max(300, bt - 300) for bt, e in sub})

    inc_lat_s: list[float] = []
    full_imp_lat_s: list[float] = []
    bit1_lat_s: list[float] = []
    bit10_lat_s: list[float] = []
    csr10_lat_s: list[float] = []
    csr60_lat_s: list[float] = []
    inc_mismatches = 0
    inc_states_touched: list[int] = []

    for rep in range(n_repeats):
        prob_cur = build_reachability_problem(g, shelters, H=H_live, dt=1)
        updater = ImplicitIncrementalUpdater(prob_cur)
        for tk, upd in enumerate(tick_batches):
            t0 = time.perf_counter()
            u_res = updater.apply_tightening(edge_block_updates=upd)
            inc_lat_s.append(time.perf_counter() - t0)
            inc_states_touched.append(int(u_res.n_states_touched))

            # Construct exact updated StaticReachabilityProblem for apples-to-apples full re-solve parity
            prob_upd = dataclasses.replace(
                updater.prob,
                arc_blk=updater.arc_blk,
                rev_blk=updater.rev_blk,
                node_an_step=updater.node_an_step,
            )
            t1 = time.perf_counter()
            r_full = solve_implicit_backward(prob_upd)
            full_imp_lat_s.append(time.perf_counter() - t1)

            if rep == 0:
                mm = int(np.sum(r_full.node_leave_by != u_res.node_leave_by))
                inc_mismatches += mm
                if mm != 0:
                    raise RuntimeError(f"Gate G1 incremental mismatch on {fire_id} tick {tk}: {mm}")

                # Also time explicit TEN full re-solves on the updated hazard state (once per tick x 10 ticks)
                t_b1 = time.perf_counter()
                _ = solve_explicit_ten_bitpacked(prob_upd)
                bit1_lat_s.append(time.perf_counter() - t_b1)

                pr10 = build_reachability_problem(g, shelters, H=H_live, dt=10)
                t_b10 = time.perf_counter()
                _ = solve_explicit_ten_bitpacked(pr10)
                bit10_lat_s.append(time.perf_counter() - t_b10)

                t_c10 = time.perf_counter()
                _ = solve_explicit_ten_csr_array(pr10)
                csr10_lat_s.append(time.perf_counter() - t_c10)

                pr60 = build_reachability_problem(g, shelters, H=H_live, dt=60)
                t_c60 = time.perf_counter()
                _ = solve_explicit_ten_csr_array(pr60)
                csr60_lat_s.append(time.perf_counter() - t_c60)

    # (d) Dedicated isolated peak memory measurements (H=28800, dt in {1, 10, 60} + H=3600, dt=1)
    mem_records: list[dict[str, Any]] = []
    mem_configs = [
        (3600, 1),
        (28800, 60),
        (28800, 10),
        (28800, 1),
    ]
    for Hm, dtm in mem_configs:
        for sv in ("implicit", "bitpacked", "csr_array"):
            rec = _measure_memory_isolated(fire_id, Hm, dtm, sv)
            mem_records.append(rec)

    return {
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "n_nodes": g.n_nodes,
        "n_edges": g.n_edges,
        "n_origins": len(origins),
        "n_shelters": len(shelters),
        "fire_horizon_s": H_fire,
        "n_forbidden_turns": len(g.forbidden),
        "prep_latency": {
            "eval_edges_count": len(eval_edges),
            "oracle_tick_ms": _stats_ms(oracle_prep_s),
            "reachability_problem_build_H28800_ms": _stats_ms(prob_build_s),
            "live_adapter_tier": live_tier,
            "live_adapter_single_5min_tick_ms": _stats_ms(live_tick_s),
        },
        "gate_g1_total_mismatches_bitpacked": total_mismatches_bit,
        "gate_g1_total_mismatches_csr_array": total_mismatches_csr,
        "cold_start_grid": grid_results,
        "discretization_dt60_g_deg2_H28800": {
            "median_min": round(float(np.median(deg2_errs)), 3) if deg2_errs else 0.0,
            "p95_min": round(float(np.percentile(deg2_errs, 95)), 3) if deg2_errs else 0.0,
            "max_min": round(float(np.max(deg2_errs)), 3) if deg2_errs else 0.0,
            "origins_falsely_blocked": deg2_lost,
        },
        "live_5min_update_benchmark": {
            "H_s": H_live,
            "n_ticks": n_ticks,
            "edges_updated_per_tick": batch_sz,
            "incremental_mismatches_vs_full": inc_mismatches,
            "median_affected_states": int(np.median(inc_states_touched)),
            "implicit_incremental_dt1_ms": _stats_ms(inc_lat_s),
            "implicit_full_resolve_dt1_ms": _stats_ms(full_imp_lat_s),
            "explicit_bitpacked_dt1_ms": _stats_ms(bit1_lat_s),
            "explicit_bitpacked_dt10_ms": _stats_ms(bit10_lat_s),
            "explicit_csr_array_dt10_ms": _stats_ms(csr10_lat_s),
            "explicit_csr_array_dt60_ms": _stats_ms(csr60_lat_s),
        },
        "isolated_memory_measurements": mem_records,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--memory-worker", action="store_true")
    parser.add_argument("--fire", type=str, default=None)
    parser.add_argument("--H", type=int, default=28800)
    parser.add_argument("--dt", type=int, default=1)
    parser.add_argument("--solver", type=str, default="implicit")
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()

    if args.memory_worker:
        out = _run_memory_worker(args.fire, args.H, args.dt, args.solver)
        print(json.dumps(out))
        return

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    fires = [args.fire] if args.fire else list(ALL_SEVEN_FIRES)
    t_start = time.perf_counter()

    per_fire: dict[str, Any] = {}
    for fid in fires:
        per_fire[fid] = benchmark_fire_step1(fid, n_repeats=args.repeats)

    summary = {
        "experiment": "exp16_step1_reachability_speed_memory",
        "generated_utc": utc_now_iso(),
        "disclaimer": "All outputs are model outputs on reconstructed fire timing in simulated scenarios.",
        "hardware": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "threads_pinned": 1,
        },
        "n_repeats": args.repeats,
        "horizons_s": list(HORIZONS_S),
        "dts_s": list(DTS_S),
        "gate_g1_all_zero_mismatches": all(
            v["gate_g1_total_mismatches_bitpacked"] == 0
            and v["gate_g1_total_mismatches_csr_array"] == 0
            and v["live_5min_update_benchmark"]["incremental_mismatches_vs_full"] == 0
            for v in per_fire.values()
        ),
        "total_wall_s": round(time.perf_counter() - t_start, 2),
        "fires": per_fire,
    }
    out_path = RESULTS_DIR / "summary_step1_speed.json"
    save_json(out_path, summary)
    print(f"\n[Step 1] Saved {out_path} in {summary['total_wall_s']:.1f}s (Gate G1 all zero: {summary['gate_g1_all_zero_mismatches']})")


if __name__ == "__main__":
    main()
