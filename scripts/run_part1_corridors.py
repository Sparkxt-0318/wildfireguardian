"""Part 1 Benchmark: Corridor Abstraction Comparison (G1, G2, G3[250/500/1000/2000m], G4a, G4b)
across Uiseong-Andong (25 March 2025) and Camp Fire (Paradise, 2018) snapshots.

Output: results/part1_corridors.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.corridors import (
    build_corridors_g1,
    build_corridors_g2,
    build_corridors_g3,
    build_corridors_g3_reach_aware,
    build_corridors_g4,
)
from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.fleet import FleetConfig, FleetContext, compute_crew_reachability, select_synergy
from src.model import INF_TIME
from src.solvers import _baseline_forward_permanent, solve_p3_parametric


def _crew_node_arrivals(snap) -> list[int]:
    """Multi-depot min baseline crew arrival time at every node."""
    best = [INF_TIME] * snap.graph.n_nodes
    for d in snap.staging_depots:
        _, tn = _baseline_forward_permanent(snap.graph, d, 0)
        for i, v in enumerate(tn):
            if v < best[i]:
                best[i] = v
    return best


def eval_snapshot_abstractions(snap, *, run_fleet: bool = True) -> dict:
    prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
    crew_tn = _crew_node_arrivals(snap)
    builders = [
        ("G1", lambda g: build_corridors_g1(g)),
        ("G2", lambda g: build_corridors_g2(g, prot)),
        ("G3_250m", lambda g: build_corridors_g3(g, 250.0, prot)),
        ("G3_500m", lambda g: build_corridors_g3(g, 500.0, prot)),
        ("G3_1000m", lambda g: build_corridors_g3(g, 1000.0, prot)),
        ("G3_2000m", lambda g: build_corridors_g3(g, 2000.0, prot)),
        ("G3r_1000m", lambda g: build_corridors_g3_reach_aware(g, 1000.0, crew_tn, 900, prot)),
        ("G4a_static_bridge", lambda g: build_corridors_g4(g, snap.task.villages, snap.task.shelters, prot, dynamic=False)),
        ("G4b_dynamic_bridge", lambda g: build_corridors_g4(g, snap.task.villages, snap.task.shelters, prot, dynamic=True)),
    ]

    rows = []
    cfg = FleetConfig(F=2, C_van=8, tau_load=600, K=2, max_hold_s=3600, crew_reachability_filter=True)
    for name, fn in builders:
        t0 = time.perf_counter()
        gc, meta = fn(snap.graph)
        build_s = round(time.perf_counter() - t0, 4)
        reach = compute_crew_reachability(gc, snap.staging_depots)
        n_reach = sum(1 for info in reach.values() if info["reachable_with_buffer"])

        hg = solve_p3_parametric(gc, snap.task, k=2)
        base_ok = [v for v in snap.task.villages if hg.baseline_leave_by[v] is not None]
        trapped_unb = [
            v for v in snap.task.villages
            if hg.baseline_leave_by[v] is None and snap.village_meta[v].fire_arrival_s != 0
        ]
        u1 = [v for v in trapped_unb if any(len(S) == 1 for S in hg.pareto_unlock_by_village[v])]
        u2_only = [
            v for v in trapped_unb
            if (not any(len(S) == 1 for S in hg.pareto_unlock_by_village[v]))
            and any(len(S) == 2 for S in hg.pareto_unlock_by_village[v])
        ]
        lb_g5_k1 = 0
        lb_g5_k2 = 0
        max_single_gain_min = 0.0
        for v in base_ok:
            lb0 = hg.baseline_leave_by[v]
            g1_best = max((h.max_vdep_unbounded - lb0 for h in hg.hyperedges_by_village[v] if len(h.corridors) == 1), default=0)
            g2_best = max((h.max_vdep_unbounded - lb0 for h in hg.hyperedges_by_village[v] if len(h.corridors) == 2), default=0)
            if g1_best >= 300:
                lb_g5_k1 += 1
            if g2_best >= 300:
                lb_g5_k2 += 1
            if g1_best / 60.0 > max_single_gain_min:
                max_single_gain_min = g1_best / 60.0

        row = dict(meta)
        row.update({
            "build_s": build_s,
            "crew_reachable_corridors": n_reach,
            "crew_reachable_pct": round(100.0 * n_reach / meta["n_defendable_corridors"], 1) if meta["n_defendable_corridors"] else 0.0,
            "p3_wall_s": round(hg.stats["wall_s"], 4),
            "p3_pops": hg.stats["pops"],
            "trapped_unburned": len(trapped_unb),
            "trapped_unlockable_k1": len(u1),
            "trapped_unlockable_k2_synergy_only": len(u2_only),
            "synergy_pairs_count": len(hg.synergy_pairs),
            "villages_lb_gain_ge_5m_k1": lb_g5_k1,
            "villages_lb_gain_ge_5m_k2": lb_g5_k2,
            "max_single_corridor_lb_gain_min": round(max_single_gain_min, 1),
        })

        if run_fleet:
            ctx = FleetContext(snap, gc, hg, cfg)
            syn = select_synergy(ctx)
            row.update({
                "base_pickups": ctx.baseline_schedule.certified_pickups,
                "synergy_pickups_K2": syn.certified_pickups,
                "synergy_add_pickups_K2": syn.additional_pickups_vs_base,
                "synergy_villages_unlocked_K2": len(syn.villages_unlocked),
                "synergy_lb_gained_min_K2": syn.leave_by_gained_min,
                "synergy_wasted_holds_K2": syn.wasted_holds_count,
                "synergy_corridors_used_K2": len(syn.selected_corridors),
            })
        rows.append(row)
        print(
            f"  {snap.snapshot_id:40s} | {name:18s}: C={meta['n_defendable_corridors']:5d} "
            f"(comp={meta['compression_ratio_vs_g1']:5.1f}x) reach={n_reach:4d} "
            f"u1={len(u1):2d} u2_syn={len(u2_only):2d} lb>=5m(1/2)={lb_g5_k1:2d}/{lb_g5_k2:2d} "
            f"pickups={row.get('base_pickups','-')}+{row.get('synergy_add_pickups_K2','-')} "
            f"P3={hg.stats['wall_s']:.3f}s",
            flush=True,
        )

    return {
        "event": snap.event,
        "snapshot_id": snap.snapshot_id,
        "issue_label": snap.issue_label,
        "human_review_required": snap.human_review_required,
        "n_nodes": snap.graph.n_nodes,
        "n_edges": snap.graph.n_edges,
        "abstractions": rows,
    }


def main() -> int:
    t0 = time.perf_counter()
    snaps = [
        load_uiseong_andong_snapshot("2025-03-24T15:00:00+00:00", source="fire_discs", tau_load=600),
        load_uiseong_andong_snapshot("2025-03-25T03:00:00+00:00", source="fire_discs", tau_load=600),
        load_uiseong_andong_snapshot("2025-03-25T06:00:00+00:00", source="fire_discs", tau_load=600),
        load_uiseong_andong_snapshot("2025-03-25T12:00:00+00:00", source="choi_raster", tau_load=600),
        load_camp_fire_snapshot("07:30", tau_load=600),
        load_camp_fire_snapshot("08:00", tau_load=600),
        load_camp_fire_snapshot("08:30", tau_load=600),
        load_camp_fire_snapshot("09:00", tau_load=600),
    ]
    results = [eval_snapshot_abstractions(s, run_fleet=True) for s in snaps]
    out = {
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "snapshots": results,
    }
    out_p = ROOT / "results/part1_corridors.json"
    out_p.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {out_p} in {out['elapsed_s']}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
