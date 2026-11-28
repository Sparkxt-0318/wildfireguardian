"""Part 3 Benchmark: Multi-Trip Fleet Coupling, Defendability Filters (ON vs OFF),
and Joint Selection Algorithms (GREEDY vs SYNERGY vs EXACT_ILP) on Uiseong-Andong & Camp Fire.

Sweeps:
- Vans F in {1, 2, 3, 5}
- Van capacity C_van in {4, 8, 12}
- Loading dwell tau_load in {300s, 600s, 900s}
- Shelter capacity: unbounded vs constrained
- Defense crews K in {1, 2, 3}
- Operational filters ON vs OFF:
  1. Crew reachability filter (15-min arrival buffer before fire)
  2. Extreme-regime gate (routine-regime vs human-review-flagged hours)

Output: results/part3_fleet_sensitivity.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.corridors import build_corridors_g3
from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.fleet import (
    FleetConfig,
    FleetContext,
    FleetScheduleResult,
    select_exact_ilp,
    select_greedy,
    select_synergy,
)
from src.solvers import solve_p3_parametric


def _summarize_res(res: FleetScheduleResult, gc_g) -> dict:
    return {
        "algorithm": res.extra.get("algorithm", ""),
        "selected_corridors": [
            {
                "id": c,
                "name": gc_g.corridors[c].name,
                "length_m": gc_g.corridors[c].length_m,
                "earliest_block_s": gc_g.corridors[c].earliest_block_s,
                "exact_min_hold_s": res.exact_min_holds_s.get(c, 0),
                "exact_min_hold_min": round(res.exact_min_holds_s.get(c, 0) / 60.0, 2),
            }
            for c in res.selected_corridors
        ],
        "crews_used": len(res.selected_corridors),
        "certified_pickups": res.certified_pickups,
        "additional_pickups_vs_base": res.additional_pickups_vs_base,
        "residents_transported": res.residents_transported,
        "villages_served": len(res.villages_served),
        "villages_unlocked": len(res.villages_unlocked),
        "leave_by_gained_min": res.leave_by_gained_min,
        "crew_minutes_saved_vs_60m": res.crew_minutes_saved_vs_60m,
        "wasted_holds_count": res.wasted_holds_count,
        "wall_s": res.wall_s,
        "synergy_moves_taken": res.extra.get("synergy_moves_taken", 0),
    }


def run_algorithm_comparison(snaps_spec: list[tuple[str, object]], corr_L: float = 1000.0) -> list[dict]:
    """Compare BASELINE vs GREEDY vs SYNERGY vs EXACT_ILP across K in {1, 2, 3} and crew filter ON vs OFF."""
    rows = []
    for label, snap in snaps_spec:
        prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
        gc_g, cmeta = build_corridors_g3(snap.graph, corr_L, prot)
        hg = solve_p3_parametric(gc_g, snap.task, k=2)
        for reach_on in (True, False):
            for K in (1, 2, 3):
                cfg = FleetConfig(
                    F=2, C_van=8, tau_load=600, shelter_constrained=False,
                    K=K, max_hold_s=3600, crew_reachability_filter=reach_on,
                    extreme_regime_gate=True, ilp_time_cap_s=8.0,
                )
                ctx = FleetContext(snap, gc_g, hg, cfg)
                r_g = select_greedy(ctx)
                r_s = select_synergy(ctx)
                r_i = select_exact_ilp(ctx)
                entry = {
                    "case": label,
                    "event": snap.event,
                    "snapshot_id": snap.snapshot_id,
                    "human_review_required": snap.human_review_required,
                    "human_review_reason": snap.human_review_reason,
                    "crew_reachability_filter": reach_on,
                    "admissible_corridors": len(ctx.admissible_corridors),
                    "total_corridors": len(gc_g.corridors),
                    "K": K,
                    "base_pickups": ctx.baseline_schedule.certified_pickups,
                    "base_villages_served": len(ctx.baseline_schedule.villages_served),
                    "base_residents": ctx.baseline_schedule.residents_transported,
                    "GREEDY": _summarize_res(r_g, gc_g),
                    "SYNERGY": _summarize_res(r_s, gc_g),
                    "EXACT_ILP": _summarize_res(r_i, gc_g),
                }
                rows.append(entry)
                print(
                    f"  [ALG] {label:22s} reach={str(reach_on):5s} K={K}: base={entry['base_pickups']:2d} | "
                    f"G={r_g.certified_pickups:2d}(+{r_g.additional_pickups_vs_base}) "
                    f"S={r_s.certified_pickups:2d}(+{r_s.additional_pickups_vs_base},syn={r_s.extra.get('synergy_moves_taken',0)}) "
                    f"ILP={r_i.certified_pickups:2d}(+{r_i.additional_pickups_vs_base}) "
                    f"adm={len(ctx.admissible_corridors)}/{len(gc_g.corridors)}",
                    flush=True,
                )
    return rows


def run_fleet_sensitivity() -> list[dict]:
    """One-at-a-time + key interaction sensitivity sweep over F, C_van, tau_load, shelter_constrained, K
    on one representative Uiseong-Andong snapshot and one Camp Fire snapshot."""
    anchor_cases = [
        ("uiseong_2100KST_choi", lambda tau: load_uiseong_andong_snapshot("2025-03-25T12:00:00+00:00", source="choi_raster", tau_load=tau)),
        ("uiseong_1200KST_discs", lambda tau: load_uiseong_andong_snapshot("2025-03-25T03:00:00+00:00", source="fire_discs", tau_load=tau)),
        ("camp_0830PST", lambda tau: load_camp_fire_snapshot("08:30", tau_load=tau)),
        ("camp_0900PST", lambda tau: load_camp_fire_snapshot("09:00", tau_load=tau)),
    ]

    # Parameter grid (anchored at F=2, C_van=8, tau_load=600, shelter_constrained=False, K=2)
    param_points = [
        # Sweep F in {1, 2, 3, 5}
        ("sweep_F", dict(F=1, C_van=8, tau_load=600, shelter_constrained=False, K=2)),
        ("sweep_F", dict(F=2, C_van=8, tau_load=600, shelter_constrained=False, K=2)),
        ("sweep_F", dict(F=3, C_van=8, tau_load=600, shelter_constrained=False, K=2)),
        ("sweep_F", dict(F=5, C_van=8, tau_load=600, shelter_constrained=False, K=2)),
        # Sweep C_van in {4, 8, 12}
        ("sweep_C_van", dict(F=2, C_van=4, tau_load=600, shelter_constrained=False, K=2)),
        ("sweep_C_van", dict(F=2, C_van=12, tau_load=600, shelter_constrained=False, K=2)),
        # Sweep tau_load in {300, 600, 900}
        ("sweep_tau_load", dict(F=2, C_van=8, tau_load=300, shelter_constrained=False, K=2)),
        ("sweep_tau_load", dict(F=2, C_van=8, tau_load=900, shelter_constrained=False, K=2)),
        # Sweep shelter capacity: constrained vs unbounded (at F=2 and F=5)
        ("sweep_shelter_cap", dict(F=2, C_van=8, tau_load=600, shelter_constrained=True, K=2)),
        ("sweep_shelter_cap", dict(F=5, C_van=8, tau_load=600, shelter_constrained=True, K=2)),
        # Sweep K in {1, 2, 3}
        ("sweep_K", dict(F=2, C_van=8, tau_load=600, shelter_constrained=False, K=1)),
        ("sweep_K", dict(F=2, C_van=8, tau_load=600, shelter_constrained=False, K=3)),
    ]

    rows = []
    for clab, loader in anchor_cases:
        # Cache by tau_load so we only rebuild corridors & P3 once per tau_load!
        by_tau = {}
        for sweep_name, p in param_points:
            tau = p["tau_load"]
            if tau not in by_tau:
                snap = loader(tau)
                prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
                gc_g, _ = build_corridors_g3(snap.graph, 1000.0, prot)
                hg = solve_p3_parametric(gc_g, snap.task, k=2)
                by_tau[tau] = (snap, gc_g, hg)
            snap, gc_g, hg = by_tau[tau]
            cfg = FleetConfig(
                F=p["F"], C_van=p["C_van"], tau_load=tau,
                shelter_constrained=p["shelter_constrained"],
                K=p["K"], max_hold_s=3600, crew_reachability_filter=True,
            )
            ctx = FleetContext(snap, gc_g, hg, cfg)
            syn = select_synergy(ctx)
            rows.append({
                "case": clab,
                "sweep": sweep_name,
                "params": p,
                "base_pickups": ctx.baseline_schedule.certified_pickups,
                "base_villages": len(ctx.baseline_schedule.villages_served),
                "base_residents": ctx.baseline_schedule.residents_transported,
                "coupled_synergy": _summarize_res(syn, gc_g),
            })
            print(
                f"  [SENS] {clab:21s} {sweep_name:17s} F={p['F']} C={p['C_van']:2d} tau={tau:3d} shCap={str(p['shelter_constrained']):5s} K={p['K']} | "
                f"base={ctx.baseline_schedule.certified_pickups:2d}({ctx.baseline_schedule.residents_transported:3d}p) -> "
                f"syn={syn.certified_pickups:2d}(+{syn.additional_pickups_vs_base}, {syn.residents_transported:3d}p, unl={len(syn.villages_unlocked)})",
                flush=True,
            )
    return rows


def main() -> int:
    t0 = time.perf_counter()
    snaps_spec = [
        ("uiseong_0000KST_rout", load_uiseong_andong_snapshot("2025-03-24T15:00:00+00:00", source="fire_discs", tau_load=600)),
        ("uiseong_1200KST_extr", load_uiseong_andong_snapshot("2025-03-25T03:00:00+00:00", source="fire_discs", tau_load=600)),
        ("uiseong_1500KST_extr", load_uiseong_andong_snapshot("2025-03-25T06:00:00+00:00", source="fire_discs", tau_load=600)),
        ("uiseong_2100KST_choi", load_uiseong_andong_snapshot("2025-03-25T12:00:00+00:00", source="choi_raster", tau_load=600)),
        ("camp_0800PST_extr", load_camp_fire_snapshot("08:00", tau_load=600)),
        ("camp_0830PST_extr", load_camp_fire_snapshot("08:30", tau_load=600)),
        ("camp_0900PST_extr", load_camp_fire_snapshot("09:00", tau_load=600)),
    ]
    alg_rows = run_algorithm_comparison(snaps_spec, corr_L=1000.0)
    sens_rows = run_fleet_sensitivity()

    out = {
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "algorithm_and_filter_comparison": alg_rows,
        "fleet_sensitivity": sens_rows,
    }
    out_p = ROOT / "results/part3_fleet_sensitivity.json"
    out_p.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {out_p} in {out['elapsed_s']}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
