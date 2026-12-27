#!/usr/bin/env python3
"""Experiment 16 — Step 2: Lossless Degree-2 Contraction & Conservative Inner-Community Coarsening.

Benchmarks the two-stage spatial contraction pipeline across all 7 unified Exp 13 fires
on 1 pinned CPU core:
  - Stage 2A (`G_deg2` and `G_deg2_pruned`): lossless topological degree-2 chain contraction
    proving 0 s exact leave-by error across 100% of retained nodes & origins while measuring
    node/edge reduction, reachability speedup, and joint multi-shelter flow speedup.
  - Stage 2B (`G_town(r)` and `G_deg2_town(r)` for r in {0, 250, 500, 1000} m): conservative
    inner-community micro-street coarsening preserving full fidelity on arterial/collector
    exit corridors and early fire-exposed roads, verifying 0 unsafe late-departure overestimates
    (`leave_by_coarse(v) <= leave_by_exact(v)` on 100.0% of origins), warning minutes lost
    (median / p95 / max), and reachability + traffic-flow speedup.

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
import platform
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp13_unified_benchmark import ALL_SEVEN_FIRES, load_exp13_fire_bundle
from src.exp16_reachability_and_traffic_shift import (
    _TimeExpandedFlowBuilder,
    build_reachability_problem,
    coarsen_inner_community_conservative,
    contract_degree2_lossless,
    solve_explicit_ten_bitpacked,
    solve_explicit_ten_csr_array,
    solve_implicit_backward,
)
from src.exp9_common import save_json, utc_now_iso

RESULTS_DIR = ROOT / "results_exp16"
RADII_M: tuple[float, ...] = (0.0, 250.0, 500.0, 1000.0)


def _median_ms(samples_s: list[float]) -> float:
    return round(float(np.median(np.asarray(samples_s, dtype=np.float64)) * 1000.0), 4)


def _time_reachability(g, shelters: list[int], H: int, n_repeats: int = 5) -> dict[str, Any]:
    imp_s: list[float] = []
    bit60_s: list[float] = []
    csr60_s: list[float] = []
    p1 = build_reachability_problem(g, shelters, H=H, dt=1)
    p60 = build_reachability_problem(g, shelters, H=min(H, 28800), dt=60)
    for _ in range(n_repeats):
        r1 = solve_implicit_backward(p1)
        imp_s.append(r1.solve_s)
        rb = solve_explicit_ten_bitpacked(p60)
        bit60_s.append(rb.solve_s)
        rc = solve_explicit_ten_csr_array(p60)
        csr60_s.append(rc.solve_s)
    return {
        "implicit_dt1_median_ms": _median_ms(imp_s),
        "bitpacked_dt60_median_ms": _median_ms(bit60_s),
        "csr_array_dt60_median_ms": _median_ms(csr60_s),
    }


def _time_single_flow_t0(
    g,
    origins: list[int],
    shelters: list[int],
    origin_veh: dict[int, float],
    edge_cap_vps: np.ndarray | None = None,
    dt_s: int = 60,
) -> dict[str, Any]:
    """Measure build + exact single t=0 joint multi-shelter Dinic max-flow wall time."""
    t0 = time.perf_counter()
    net = _TimeExpandedFlowBuilder(
        g, origins, shelters, origin_veh,
        dt_s=dt_s, cap_scale=1.0, edge_cap_vps=edge_cap_vps,
    )
    t1 = time.perf_counter()
    f_int, _, _ = net.solve_for_release_steps({o: 0 for o in net.orig_dem_int})
    t2 = time.perf_counter()
    return {
        "dt_s": dt_s,
        "n_te_nodes": net.n_te_nodes,
        "n_te_arcs": int(len(net.base_rows) + len(net.orig_dem_int)),
        "total_demand_veh": round(net.total_demand_int / float(net.flow_scale), 2),
        "max_clearable_veh": round(f_int / float(net.flow_scale), 2),
        "build_s": round(t1 - t0, 4),
        "solve_t0_s": round(t2 - t1, 4),
        "total_s": round(t2 - t0, 4),
    }


def _aggregate_origin_veh(
    old_origin_veh: dict[int, float],
    old_to_new: dict[int, int],
) -> dict[int, float]:
    out: dict[int, float] = {}
    for o, v in old_origin_veh.items():
        if o in old_to_new:
            no = old_to_new[o]
            out[no] = out.get(no, 0.0) + float(v)
    return out


def benchmark_fire_step2(fire_id: str, n_repeats: int = 5) -> dict[str, Any]:
    print(f"\n[Step 2] Loading {fire_id}...", flush=True)
    bundle = load_exp13_fire_bundle(fire_id)
    snap = bundle["snap"]
    g = snap.graph
    H = int(g.H)
    origins = sorted(int(v) for v in bundle["vpop"].keys())
    shelters = sorted(int(s) for s in snap.task.shelters)
    depots = sorted(int(d) for d in snap.staging_depots)
    occ = float(bundle["occupancy"])
    origin_veh = {int(v): max(1.0, float(p) / occ) for v, p in bundle["vpop"].items() if float(p) > 0}

    # Exact baseline on G_full
    base_prob = build_reachability_problem(g, shelters, H=H, dt=1)
    base_lb = solve_implicit_backward(base_prob).node_leave_by
    base_reach_t = _time_reachability(g, shelters, H=H, n_repeats=n_repeats)
    base_flow_t = _time_single_flow_t0(g, origins, shelters, origin_veh, dt_s=60)
    print(
        f"  G_full: N={g.n_nodes} E={g.n_edges} imp={base_reach_t['implicit_dt1_median_ms']:.2f}ms "
        f"flow_t0={base_flow_t['total_s']:.2f}s (TE arcs={base_flow_t['n_te_arcs']})",
        flush=True,
    )

    # Stage 2A: Lossless degree-2 contraction (both strict keep-dead-ends & dead-end-pruned)
    stage2a: dict[str, Any] = {}
    c_deg2_pruned = None
    for key, prune_flag in (("G_deg2", False), ("G_deg2_pruned", True)):
        c2 = contract_degree2_lossless(
            g, origins, shelters, depots=depots, prune_dead_ends=prune_flag
        )
        if prune_flag:
            c_deg2_pruned = c2
        r2_lb = solve_implicit_backward(
            build_reachability_problem(c2.graph, c2.shelters_mapped, H=H, dt=1)
        ).node_leave_by

        # Gate G1: 0 s exact error across 100% of retained nodes & 100% of origins
        mism_all = 0
        max_abs_err = 0
        for old_u, new_u in c2.old_to_new_node.items():
            diff = abs(int(base_lb[old_u]) - int(r2_lb[new_u]))
            if diff != 0:
                mism_all += 1
                max_abs_err = max(max_abs_err, diff)
        mism_orig = sum(
            1 for o in origins if int(base_lb[o]) != int(r2_lb[c2.old_to_new_node[o]])
        )
        if mism_all != 0 or mism_orig != 0:
            raise RuntimeError(
                f"Gate G1 VIOLATION in {key} on {fire_id}: mism_all={mism_all}, mism_orig={mism_orig}"
            )

        rt2 = _time_reachability(c2.graph, c2.shelters_mapped, H=H, n_repeats=n_repeats)
        ov2 = _aggregate_origin_veh(origin_veh, c2.old_to_new_node)
        fl2 = _time_single_flow_t0(
            c2.graph,
            sorted(set(c2.origins_mapped)),
            sorted(set(c2.shelters_mapped)),
            ov2,
            edge_cap_vps=c2.edge_cap_vps,
            dt_s=60,
        )
        stage2a[key] = {
            **c2.stats,
            "mismatches_all_retained_nodes": mism_all,
            "mismatches_origins": mism_orig,
            "max_abs_error_s": max_abs_err,
            "reachability_timing": rt2,
            "reachability_speedup_implicit": round(
                base_reach_t["implicit_dt1_median_ms"] / max(1e-6, rt2["implicit_dt1_median_ms"]), 2
            ),
            "reachability_speedup_csr60": round(
                base_reach_t["csr_array_dt60_median_ms"] / max(1e-6, rt2["csr_array_dt60_median_ms"]), 2
            ),
            "flow_t0_dt60": fl2,
            "flow_t0_speedup": round(base_flow_t["total_s"] / max(1e-6, fl2["total_s"]), 2),
            "te_arc_reduction_frac": round(1.0 - fl2["n_te_arcs"] / max(1, base_flow_t["n_te_arcs"]), 5),
        }
        print(
            f"  {key:13s}: N={c2.graph.n_nodes:5d} ({100*c2.stats['node_reduction_frac']:5.1f}%), "
            f"E={c2.graph.n_edges:5d} ({100*c2.stats['edge_reduction_frac']:5.1f}%), "
            f"mism=0, imp_spd={stage2a[key]['reachability_speedup_implicit']:4.2f}x, "
            f"flow_t0={fl2['total_s']:6.2f}s ({stage2a[key]['flow_t0_speedup']:6.1f}x)",
            flush=True,
        )

    # Stage 2B: Conservative inner-community coarsening G_town(r) on G_full AND composed G_deg2_pruned + G_town(r)
    stage2b_standalone: list[dict[str, Any]] = []
    stage2b_composed: list[dict[str, Any]] = []
    assert c_deg2_pruned is not None

    for label, g_in, orig_in, sh_in, dep_in, cap_in, base_map_fn, target_list in (
        ("G_town", g, origins, shelters, depots, None, lambda o: o, stage2b_standalone),
        (
            "G_deg2_town",
            c_deg2_pruned.graph,
            sorted(set(c_deg2_pruned.origins_mapped)),
            sorted(set(c_deg2_pruned.shelters_mapped)),
            sorted(set(c_deg2_pruned.depots_mapped)),
            c_deg2_pruned.edge_cap_vps,
            lambda o: c_deg2_pruned.old_to_new_node[o],
            stage2b_composed,
        ),
    ):
        for r_m in RADII_M:
            ct = coarsen_inner_community_conservative(
                g_in,
                orig_in,
                sh_in,
                radius_m=r_m,
                depots=dep_in,
                edge_cap_vps=cap_in,
            )
            rt_lb = solve_implicit_backward(
                build_reachability_problem(ct.graph, sorted(set(ct.shelters_mapped)), H=H, dt=1)
            ).node_leave_by

            unsafe = 0
            disc = 0
            loss_min: list[float] = []
            exact_zero_loss = 0
            for o in origins:
                ex_v = int(base_lb[o])
                co_node = ct.old_to_new_node[base_map_fn(o)]
                co_v = int(rt_lb[co_node])
                if co_v > ex_v:
                    unsafe += 1
                if ex_v >= 0:
                    if co_v < 0:
                        disc += 1
                    else:
                        d_m = float(ex_v - co_v) / 60.0
                        loss_min.append(d_m)
                        if d_m == 0.0:
                            exact_zero_loss += 1

            if unsafe != 0:
                raise RuntimeError(
                    f"Gate G1 CONSERVATISM VIOLATION in {label}(r={r_m}) on {fire_id}: unsafe={unsafe}"
                )

            rt_t = _time_reachability(ct.graph, sorted(set(ct.shelters_mapped)), H=H, n_repeats=n_repeats)
            ov_map = {o: ct.old_to_new_node[base_map_fn(o)] for o in origins}
            ov_c = _aggregate_origin_veh(origin_veh, ov_map)
            fl_c = _time_single_flow_t0(
                ct.graph,
                sorted(set(ct.origins_mapped)),
                sorted(set(ct.shelters_mapped)),
                ov_c,
                edge_cap_vps=ct.edge_cap_vps,
                dt_s=60,
            )
            rec = {
                "variant": label,
                "radius_m": float(r_m),
                "orig_full_nodes": g.n_nodes,
                "orig_full_edges": g.n_edges,
                "new_nodes": ct.graph.n_nodes,
                "new_edges": ct.graph.n_edges,
                "node_reduction_vs_full_frac": round(1.0 - ct.graph.n_nodes / max(1, g.n_nodes), 5),
                "edge_reduction_vs_full_frac": round(1.0 - ct.graph.n_edges / max(1, g.n_edges), 5),
                "clusters_formed": int(ct.stats["clusters_formed"]),
                "origins_clustered": int(ct.stats["origins_clustered"]),
                "nodes_absorbed": int(ct.stats["nodes_absorbed"]),
                "coarsen_wall_s": float(ct.stats["wall_s"]),
                "unsafe_late_overestimates": unsafe,
                "disconnected_feasible_origins": disc,
                "n_feasible_origins": len(loss_min) + disc,
                "frac_origins_zero_loss": round(exact_zero_loss / max(1, len(loss_min) + disc), 4),
                "warning_loss_median_min": round(float(np.median(loss_min)), 3) if loss_min else 0.0,
                "warning_loss_mean_min": round(float(np.mean(loss_min)), 3) if loss_min else 0.0,
                "warning_loss_p95_min": round(float(np.percentile(loss_min, 95)), 3) if loss_min else 0.0,
                "warning_loss_max_min": round(float(np.max(loss_min)), 3) if loss_min else 0.0,
                "reachability_timing": rt_t,
                "reachability_speedup_vs_full_implicit": round(
                    base_reach_t["implicit_dt1_median_ms"] / max(1e-6, rt_t["implicit_dt1_median_ms"]), 2
                ),
                "flow_t0_dt60": fl_c,
                "flow_t0_speedup_vs_full": round(base_flow_t["total_s"] / max(1e-6, fl_c["total_s"]), 2),
            }
            target_list.append(rec)
            print(
                f"  {label:11s} r={int(r_m):4d}m: E={ct.graph.n_edges:5d} (-{100*rec['edge_reduction_vs_full_frac']:4.1f}%), "
                f"cl={rec['clusters_formed']:3d}, unsafe={unsafe}, disc={disc}, "
                f"loss(med/p95/max)={rec['warning_loss_median_min']:.2f}/{rec['warning_loss_p95_min']:.2f}/{rec['warning_loss_max_min']:.2f}m, "
                f"flow_spd={rec['flow_t0_speedup_vs_full']:6.1f}x",
                flush=True,
            )

    return {
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "n_nodes": g.n_nodes,
        "n_edges": g.n_edges,
        "n_origins": len(origins),
        "n_shelters": len(shelters),
        "baseline_G_full": {
            "reachability_timing": base_reach_t,
            "flow_t0_dt60": base_flow_t,
        },
        "stage2a_lossless": stage2a,
        "stage2b_town_standalone": stage2b_standalone,
        "stage2b_deg2_plus_town": stage2b_composed,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fire", type=str, default=None)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    fires = [args.fire] if args.fire else list(ALL_SEVEN_FIRES)
    t_start = time.perf_counter()

    per_fire: dict[str, Any] = {}
    for fid in fires:
        per_fire[fid] = benchmark_fire_step2(fid, n_repeats=args.repeats)

    gate_g1_deg2_zero = all(
        v["stage2a_lossless"]["G_deg2"]["mismatches_all_retained_nodes"] == 0
        and v["stage2a_lossless"]["G_deg2_pruned"]["mismatches_all_retained_nodes"] == 0
        for v in per_fire.values()
    )
    gate_g1_town_zero_unsafe = all(
        r["unsafe_late_overestimates"] == 0
        for v in per_fire.values()
        for r in (v["stage2b_town_standalone"] + v["stage2b_deg2_plus_town"])
    )

    summary = {
        "experiment": "exp16_step2_contraction_and_coarsening",
        "generated_utc": utc_now_iso(),
        "disclaimer": "All outputs are model outputs on reconstructed fire timing in simulated scenarios.",
        "hardware": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "threads_pinned": 1,
        },
        "radii_m": list(RADII_M),
        "n_repeats": args.repeats,
        "gate_g1_deg2_zero_error_all_fires": gate_g1_deg2_zero,
        "gate_g1_town_zero_unsafe_all_radii": gate_g1_town_zero_unsafe,
        "total_wall_s": round(time.perf_counter() - t_start, 2),
        "fires": per_fire,
    }
    out_path = RESULTS_DIR / "summary_step2_contraction.json"
    save_json(out_path, summary)
    print(
        f"\n[Step 2] Saved {out_path} in {summary['total_wall_s']:.1f}s "
        f"(G_deg2 zero err: {gate_g1_deg2_zero}, G_town zero unsafe: {gate_g1_town_zero_unsafe})"
    )


if __name__ == "__main__":
    main()
