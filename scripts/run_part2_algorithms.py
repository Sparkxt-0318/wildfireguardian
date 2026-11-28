"""Part 2 Benchmark: Cold/Warm Single-Core Runtime, Peak Memory, and Exactness of P3 vs P2 vs P1.

Measures:
- Cold runtime via fresh subprocesses (single core, OMP_NUM_THREADS=1)
- Warm runtime (median of 5 runs after 1 warmup)
- Peak traced memory (tracemalloc MiB)
- Exactness & discretization penalty: P3 exact Delta_t* vs P1/P2 discrete {15, 30, 60} min

Output: results/part2_solvers_benchmark.json
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.corridors import build_corridors_g2, build_corridors_g3, build_corridors_g4
from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.solvers import solve_p1_discrete, solve_p2_incremental, solve_p3_parametric


def _load_case(event: str, snap_arg: str, corr_mode: str):
    if event == "uiseong_discs":
        snap = load_uiseong_andong_snapshot(snap_arg, source="fire_discs", tau_load=600)
    elif event == "uiseong_choi":
        snap = load_uiseong_andong_snapshot(snap_arg, source="choi_raster", tau_load=600)
    elif event == "camp":
        snap = load_camp_fire_snapshot(snap_arg, tau_load=600)
    else:
        raise ValueError(event)

    prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
    if corr_mode == "G4b":
        gc_g, meta = build_corridors_g4(snap.graph, snap.task.villages, snap.task.shelters, prot, dynamic=True)
    elif corr_mode == "G3_1000m":
        gc_g, meta = build_corridors_g3(snap.graph, 1000.0, prot)
    elif corr_mode == "G3_2000m":
        gc_g, meta = build_corridors_g3(snap.graph, 2000.0, prot)
    elif corr_mode == "G2":
        gc_g, meta = build_corridors_g2(snap.graph, prot)
    else:
        raise ValueError(corr_mode)
    return snap, gc_g, meta


def _run_single_method(snap, gc_g, method: str, k: int, *, track_memory: bool = False, max_c_p1: int | None = None, max_pairs: int | None = None) -> dict:
    delays = (900, 1800, 3600)
    n_c = len(gc_g.defendable_corridor_ids())
    n_pairs_total = n_c * (n_c - 1) // 2

    if method == "P3":
        hg = solve_p3_parametric(gc_g, snap.task, k=k, track_memory=track_memory)
        return {
            "method": f"P3_k{k}",
            "k": k,
            "exact_full": True,
            "wall_s": hg.stats["wall_s"],
            "projected_full_wall_s": hg.stats["wall_s"],
            "peak_mem_mib": round(hg.stats["peak_mem_bytes"] / (1024 * 1024), 3),
            "n_corridors": n_c,
            "pops": hg.stats["pops"],
            "pushes": hg.stats["pushes"],
            "pruned": hg.stats["pruned"],
            "synergy_pairs": len(hg.synergy_pairs),
        }
    elif method == "P2_discrete":
        hg = solve_p2_incremental(gc_g, snap.task, k=k, mode="discrete", discrete_delays=delays, max_pairs=max_pairs, track_memory=track_memory)
        exact_full = (k == 1) or (max_pairs is None) or (hg.stats["pairs_checked"] >= n_pairs_total)
        wall = hg.stats["wall_s"]
        proj = wall
        if not exact_full and hg.stats["pairs_checked"] > 0:
            # Project pair phase linearly from measured pairs_checked
            proj = wall * (n_pairs_total / hg.stats["pairs_checked"])
        return {
            "method": f"P2_discrete_k{k}",
            "k": k,
            "exact_full": exact_full,
            "wall_s": wall,
            "projected_full_wall_s": proj,
            "peak_mem_mib": round(hg.stats["peak_mem_bytes"] / (1024 * 1024), 3),
            "n_corridors": n_c,
            "eval_calls": hg.stats["eval_calls"],
            "delta_pops": hg.stats["delta_pops"],
            "pruned_skips": hg.stats["pruned_skips"],
            "pairs_checked": hg.stats["pairs_checked"],
            "pairs_total": n_pairs_total,
        }
    elif method == "P2_exact":
        hg = solve_p2_incremental(gc_g, snap.task, k=k, mode="exact", max_pairs=max_pairs, track_memory=track_memory)
        exact_full = (k == 1) or (max_pairs is None) or (hg.stats["pairs_checked"] >= n_pairs_total)
        wall = hg.stats["wall_s"]
        proj = wall if exact_full else (wall * (n_pairs_total / max(1, hg.stats["pairs_checked"])))
        return {
            "method": f"P2_exact_k{k}",
            "k": k,
            "exact_full": exact_full,
            "wall_s": wall,
            "projected_full_wall_s": proj,
            "peak_mem_mib": round(hg.stats["peak_mem_bytes"] / (1024 * 1024), 3),
            "n_corridors": n_c,
            "eval_calls": hg.stats["eval_calls"],
            "delta_pops": hg.stats["delta_pops"],
            "pruned_skips": hg.stats["pruned_skips"],
            "pairs_checked": hg.stats["pairs_checked"],
            "pairs_total": n_pairs_total,
        }
    elif method == "P1_discrete":
        # If max_c_p1 is set (< n_c), slice corridors cleanly so P1 measures exact per-run cost without multi-hour sweeps
        if max_c_p1 is not None and max_c_p1 < n_c:
            keep = set(gc_g.defendable_corridor_ids()[:max_c_p1])
            sub_corrs = {c: info for c, info in gc_g.corridors.items() if c in keep}
            sub_c_of_e = [c if c in keep else None for c in gc_g.corridor_of_edge]
            sub_g = gc_g.with_corridors(sub_c_of_e, sub_corrs)
            hg = solve_p1_discrete(sub_g, snap.task, k=k, discrete_delays=delays, max_pairs=max_pairs, track_memory=track_memory)
            wall = hg.stats["wall_s"]
            total_runs = (1 + 3 * n_c) if k == 1 else (1 + 3 * n_c + 9 * n_pairs_total)
            proj = wall * (total_runs / max(1, hg.stats["full_solver_runs"]))
            return {
                "method": f"P1_discrete_k{k}",
                "k": k,
                "exact_full": False,
                "measured_corridors": max_c_p1,
                "wall_s": wall,
                "projected_full_wall_s": proj,
                "peak_mem_mib": round(hg.stats["peak_mem_bytes"] / (1024 * 1024), 3),
                "n_corridors": n_c,
                "full_solver_runs_measured": hg.stats["full_solver_runs"],
                "full_solver_runs_total": total_runs,
                "pairs_checked": hg.stats["pairs_checked"],
                "pairs_total": n_pairs_total,
            }
        hg = solve_p1_discrete(gc_g, snap.task, k=k, discrete_delays=delays, max_pairs=max_pairs, track_memory=track_memory)
        exact_full = (k == 1) or (max_pairs is None) or (hg.stats["pairs_checked"] >= n_pairs_total)
        wall = hg.stats["wall_s"]
        if exact_full:
            proj = wall
        else:
            # 1 base + 3*n_c (k=1) + 9*n_pairs_total (k=2)
            total_runs = 1 + 3 * n_c + 9 * n_pairs_total
            proj = wall * (total_runs / max(1, hg.stats["full_solver_runs"]))
        return {
            "method": f"P1_discrete_k{k}",
            "k": k,
            "exact_full": exact_full,
            "wall_s": wall,
            "projected_full_wall_s": proj,
            "peak_mem_mib": round(hg.stats["peak_mem_bytes"] / (1024 * 1024), 3),
            "n_corridors": n_c,
            "full_solver_runs_measured": hg.stats["full_solver_runs"],
            "pairs_checked": hg.stats["pairs_checked"],
            "pairs_total": n_pairs_total,
        }
    else:
        raise ValueError(method)


def _measure_cold_subprocess(event: str, snap_arg: str, corr_mode: str, method: str, k: int, max_c_p1: int | None, max_pairs: int | None, track_mem: bool = False) -> dict:
    """Spawn a clean single-core subprocess to measure TRUE un-instrumented COLD wall time
    (track_mem=False) or isolated peak traced memory (track_mem=True)."""
    cmd = [
        sys.executable, str(Path(__file__).resolve()),
        "--worker", event, snap_arg, corr_mode, method, str(k),
        str(max_c_p1 if max_c_p1 is not None else -1),
        str(max_pairs if max_pairs is not None else -1),
        "1" if track_mem else "0",
    ]
    env = dict(os.environ)
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, check=True)
    return json.loads(proc.stdout.strip().splitlines()[-1])


def analyze_discretization_gap() -> dict:
    """Quantify exact minimum hold Delta_t* distribution and discretization penalty of {15, 30, 60} min."""
    cases = [
        ("uiseong_1200KST", load_uiseong_andong_snapshot("2025-03-25T03:00:00+00:00", source="fire_discs", tau_load=600)),
        ("uiseong_1500KST", load_uiseong_andong_snapshot("2025-03-25T06:00:00+00:00", source="fire_discs", tau_load=600)),
        ("uiseong_2100KST_choi", load_uiseong_andong_snapshot("2025-03-25T12:00:00+00:00", source="choi_raster", tau_load=600)),
        ("camp_0800PST", load_camp_fire_snapshot("08:00", tau_load=600)),
        ("camp_0830PST", load_camp_fire_snapshot("08:30", tau_load=600)),
        ("camp_0900PST", load_camp_fire_snapshot("09:00", tau_load=600)),
    ]
    grid_s = (900, 1800, 3600)
    unlock_records = []
    for label, snap in cases:
        prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
        gc_g, _ = build_corridors_g3(snap.graph, 1000.0, prot)
        hg = solve_p3_parametric(gc_g, snap.task, k=2)
        for v in snap.task.villages:
            if hg.baseline_leave_by[v] is not None:
                continue
            pmap = hg.pareto_unlock_by_village[v]
            if not pmap:
                continue
            # Pick minimum-crew, minimum-total-hold exact unlock profile for this trapped village
            best_S, best_d = min(
                ((S, d) for S, pts in pmap.items() if S for d in pts),
                key=lambda x: (len(x[0]), sum(x[1])),
            )
            sum_exact_s = sum(best_d)
            # What does discrete {15, 30, 60} min need?
            if all(d <= 3600 for d in best_d):
                disc_holds = tuple(next(g for g in grid_s if g >= d) for d in best_d)
                missed_by_60m = False
                overhold_s = sum(disc_holds) - sum_exact_s
            else:
                disc_holds = None
                missed_by_60m = True
                overhold_s = None
            unlock_records.append({
                "case": label,
                "village": snap.village_meta[v].name,
                "k_needed": len(best_S),
                "corridors": [gc_g.corridors[c].name for c in best_S],
                "exact_holds_s": list(best_d),
                "exact_holds_min": [round(d / 60.0, 2) for d in best_d],
                "discrete_holds_s": list(disc_holds) if disc_holds is not None else None,
                "overhold_min": round(overhold_s / 60.0, 2) if overhold_s is not None else None,
                "missed_by_60m_cap": missed_by_60m,
                "short_hold_le_25m": all(d <= 1500 for d in best_d),
            })

    exact_mins = [m for r in unlock_records for m in r["exact_holds_min"]]
    overholds = [r["overhold_min"] for r in unlock_records if r["overhold_min"] is not None]
    return {
        "n_trapped_unlocks_sampled": len(unlock_records),
        "n_requiring_k2_synergy": sum(1 for r in unlock_records if r["k_needed"] == 2),
        "n_short_hold_le_25min": sum(1 for r in unlock_records if r["short_hold_le_25m"]),
        "n_missed_by_60m_grid": sum(1 for r in unlock_records if r["missed_by_60m_cap"]),
        "median_exact_hold_min": round(statistics.median(exact_mins), 2) if exact_mins else None,
        "median_discrete_overhold_min": round(statistics.median(overholds), 2) if overholds else None,
        "total_discrete_overhold_crew_min": round(sum(overholds), 2),
        "records": unlock_records,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", nargs=8, default=None)
    args = ap.parse_args()

    if args.worker is not None:
        event, snap_arg, corr_mode, method, k_s, mc_s, mp_s, tm_s = args.worker
        k = int(k_s)
        max_c = None if int(mc_s) < 0 else int(mc_s)
        max_p = None if int(mp_s) < 0 else int(mp_s)
        track_mem = tm_s == "1"
        snap, gc_g, _ = _load_case(event, snap_arg, corr_mode)
        res = _run_single_method(snap, gc_g, method, k, track_memory=track_mem, max_c_p1=max_c, max_pairs=max_p)
        print(json.dumps(res))
        return 0

    t0 = time.perf_counter()
    # Benchmark suite across real-event scales
    configs = [
        # (case_label, event, snap_arg, corr_mode, methods_spec)
        (
            "Uiseong_1200KST_G4b", "uiseong_discs", "2025-03-25T03:00:00+00:00", "G4b",
            [("P1_discrete", 1, None, None), ("P2_discrete", 1, None, None), ("P2_exact", 1, None, None), ("P3", 1, None, None),
             ("P1_discrete", 2, None, 20), ("P2_discrete", 2, None, 200), ("P2_exact", 2, None, 100), ("P3", 2, None, None)],
        ),
        (
            "Uiseong_1200KST_G3_1000m", "uiseong_discs", "2025-03-25T03:00:00+00:00", "G3_1000m",
            [("P1_discrete", 1, 40, None), ("P2_discrete", 1, None, None), ("P2_exact", 1, None, None), ("P3", 1, None, None),
             ("P1_discrete", 2, 10, 15), ("P2_discrete", 2, None, 150), ("P2_exact", 2, None, 80), ("P3", 2, None, None)],
        ),
        (
            "Uiseong_2100KST_choi_G3_1000m", "uiseong_choi", "2025-03-25T12:00:00+00:00", "G3_1000m",
            [("P1_discrete", 1, 40, None), ("P2_discrete", 1, None, None), ("P2_exact", 1, None, None), ("P3", 1, None, None),
             ("P2_discrete", 2, None, 150), ("P3", 2, None, None)],
        ),
        (
            "Camp_0830PST_G4b", "camp", "08:30", "G4b",
            [("P1_discrete", 1, 40, None), ("P2_discrete", 1, None, None), ("P2_exact", 1, None, None), ("P3", 1, None, None),
             ("P2_discrete", 2, None, 200), ("P3", 2, None, None)],
        ),
        (
            "Camp_0900PST_G3_1000m", "camp", "09:00", "G3_1000m",
            [("P1_discrete", 1, 40, None), ("P2_discrete", 1, None, None), ("P2_exact", 1, None, None), ("P3", 1, None, None),
             ("P1_discrete", 2, 10, 15), ("P2_discrete", 2, None, 150), ("P2_exact", 2, None, 80), ("P3", 2, None, None)],
        ),
        (
            "Camp_0900PST_G2", "camp", "09:00", "G2",
            [("P1_discrete", 1, 30, None), ("P2_discrete", 1, None, None), ("P2_exact", 1, None, None), ("P3", 1, None, None),
             ("P3", 2, None, None)],
        ),
    ]

    bench_rows = []
    for clab, event, snap_arg, corr_mode, mspecs in configs:
        snap, gc_g, meta = _load_case(event, snap_arg, corr_mode)
        print(f"=== {clab}: nodes={gc_g.n_nodes} edges={gc_g.n_edges} corrs={meta['n_defendable_corridors']} ===", flush=True)
        case_out = {
            "case": clab,
            "event": snap.event,
            "snapshot_id": snap.snapshot_id,
            "corridor_mode": corr_mode,
            "n_nodes": gc_g.n_nodes,
            "n_edges": gc_g.n_edges,
            "n_corridors": meta["n_defendable_corridors"],
            "n_pairs_total": meta["n_defendable_corridors"] * (meta["n_defendable_corridors"] - 1) // 2,
            "methods": [],
        }
        for method, k, max_c, max_p in mspecs:
            # 1. Pure un-instrumented COLD run in fresh single-core subprocess (NO tracemalloc CPU tax!)
            cold = _measure_cold_subprocess(event, snap_arg, corr_mode, method, k, max_c, max_p, track_mem=False)
            # 2. Isolated peak memory measurement (full graph for P3, small representative cap for P1/P2 since O(1)/eval)
            mem_mc = 3 if method == "P1_discrete" else max_c
            mem_mp = 2 if method == "P1_discrete" and k == 2 else (10 if method.startswith("P2") and k == 2 else max_p)
            mem_res = _measure_cold_subprocess(event, snap_arg, corr_mode, method, k, mem_mc, mem_mp, track_mem=True)
            # 3. Warm runs (1 warmup + 3-5 timed runs in-process without tracemalloc)
            n_warm = 5 if cold["wall_s"] < 1.0 else (3 if cold["wall_s"] < 4.0 else 1)
            gc.collect()
            _ = _run_single_method(snap, gc_g, method, k, track_memory=False, max_c_p1=max_c, max_pairs=max_p)
            warm_times = []
            for _ in range(n_warm):
                r_w = _run_single_method(snap, gc_g, method, k, track_memory=False, max_c_p1=max_c, max_pairs=max_p)
                warm_times.append(r_w["wall_s"])
            warm_med = statistics.median(warm_times)
            scale = cold["projected_full_wall_s"] / max(1e-9, cold["wall_s"])
            entry = dict(cold)
            entry.update({
                "peak_mem_mib": mem_res["peak_mem_mib"],
                "cold_wall_s": round(cold["wall_s"], 4),
                "cold_projected_full_s": round(cold["projected_full_wall_s"], 4),
                "warm_wall_s_median": round(warm_med, 4),
                "warm_projected_full_s": round(warm_med * scale, 4),
                "n_warm_trials": n_warm,
            })
            case_out["methods"].append(entry)
            tag = "EXACT" if entry["exact_full"] else "PROJ"
            print(
                f"  {entry['method']:18s} [{tag:5s}]: cold={entry['cold_wall_s']:7.3f}s "
                f"(full={entry['cold_projected_full_s']:9.3f}s) warm={entry['warm_wall_s_median']:7.3f}s "
                f"(full={entry['warm_projected_full_s']:9.3f}s) mem={entry['peak_mem_mib']:6.2f} MiB",
                flush=True,
            )
        bench_rows.append(case_out)

    disc_gap = analyze_discretization_gap()
    out = {
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "single_core": True,
        "benchmarks": bench_rows,
        "discretization_gap": disc_gap,
    }
    out_p = ROOT / "results/part2_solvers_benchmark.json"
    out_p.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {out_p} in {out['elapsed_s']}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
