"""Part 5A Benchmark: Old EDF Dispatcher vs New Exact Multi-Trip MILP Dispatcher
on G3r_1000m + P3 (k=2) across all 12 real-event snapshots (Uiseong-Andong & Camp Fire).

Verifies:
1. Side-by-side pickups, villages unlocked, residents transported, runtime, lexicographic vs
   strict pickup-only wasted holds, and H1/H2/H3 comparison (filter ON vs OFF).
2. Real-event monotonicity audit across all 12 snapshots (0 violations target for Exact MILP).
3. Explicit confirmation of whether the two legacy EDF artifacts are eliminated:
   (a) Uiseong 00:00/01:00 KST filter_OFF zero-hold +1 artifact,
   (b) Uiseong 15:00/18:00 KST H3 -1 pickup drop below baseline.
4. Part 3 joint selection comparison (GREEDY vs SYNERGY vs EXACT_ILP, K in {1, 2, 3} and
   shelter_constrained in {False, True}) on 4 anchor snapshots.

Output: results/part5_exact_fleet_vs_edf.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.baselines import run_h1_nearest_fire, run_h2_village_entrance, run_h3_siloed_agencies
from src.corridors import build_corridors_g3_reach_aware
from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.fleet import (
    CREW_REACH_BUFFER_S,
    FleetConfig,
    FleetContext,
    FleetScheduleResult,
    select_exact_ilp,
    select_greedy,
    select_synergy,
)
from src.robust_envelope import compute_crew_node_arrivals
from src.solvers import solve_p3_parametric


def _summarize(res: FleetScheduleResult, gc_g) -> dict:
    return {
        "algorithm": res.extra.get("algorithm", "BASELINE"),
        "dispatcher": res.extra.get("dispatcher", ""),
        "crews_committed": len(res.selected_corridors),
        "certified_pickups": res.certified_pickups,
        "additional_pickups_vs_base": res.additional_pickups_vs_base,
        "villages_served": len(res.villages_served),
        "villages_unlocked": len(res.villages_unlocked),
        "residents_transported": res.residents_transported,
        "leave_by_gained_min": res.leave_by_gained_min,
        "crew_minutes_saved_vs_60m": res.crew_minutes_saved_vs_60m,
        "wasted_holds_lex": res.wasted_holds_count,
        "wasted_holds_strict_pickup": res.strict_pickup_wasted_holds_count,
        "wall_s": res.wall_s,
        "milp_iters": res.extra.get("milp_iters"),
        "milp_cuts": res.extra.get("milp_cuts"),
        "monotonicity_guard_used": res.extra.get("monotonicity_guard_used"),
        "corridors": [
            {
                "id": c,
                "name": gc_g.corridors[c].name,
                "exact_min_hold_s": res.exact_min_holds_s.get(c, 0),
                "exact_min_hold_min": round(res.exact_min_holds_s.get(c, 0) / 60.0, 2),
                "wasted_lex": c in res.wasted_corridor_ids,
                "wasted_strict_pickup": c in res.strict_pickup_wasted_corridor_ids,
            }
            for c in res.selected_corridors
        ],
    }


def _load_all_12_snapshots():
    uiseong_specs = [
        ("2025-03-24T15:00:00+00:00", "fire_discs"),  # 00:00 KST (routine)
        ("2025-03-24T16:00:00+00:00", "fire_discs"),  # 01:00 KST (routine)
        ("2025-03-25T03:00:00+00:00", "fire_discs"),  # 12:00 KST (human review)
        ("2025-03-25T05:00:00+00:00", "fire_discs"),  # 14:00 KST (human review)
        ("2025-03-25T06:00:00+00:00", "fire_discs"),  # 15:00 KST (human review)
        ("2025-03-25T07:00:00+00:00", "fire_discs"),  # 16:00 KST (human review)
        ("2025-03-25T09:00:00+00:00", "choi_raster"), # 18:00 KST (human review)
        ("2025-03-25T12:00:00+00:00", "choi_raster"), # 21:00 KST (human review)
    ]
    snaps = [load_uiseong_andong_snapshot(iso, source=src, tau_load=600) for iso, src in uiseong_specs]
    for hm in ("07:30", "08:00", "08:30", "09:00"):
        snaps.append(load_camp_fire_snapshot(hm, tau_load=600))
    return snaps


def _aggregate_suite(snap_rows: list[dict], dispatcher: str, fkey: str, event_filter: str | None = None) -> dict:
    methods = ["BASELINE", "COUPLED_GREEDY", "COUPLED_SYNERGY", "COUPLED_EXACT_ILP", "H1_NEAREST_FIRE", "H2_VILLAGE_ENTRANCE", "H3_SILOED_AGENCIES"]
    filtered = [r for r in snap_rows if event_filter is None or r["event"] == event_filter]
    out = {"n_snapshots": len(filtered)}
    for m in methods:
        vals = [r["dispatchers"][dispatcher][fkey][m] for r in filtered]
        tot_crews = sum(v["crews_committed"] for v in vals)
        tot_w_lex = sum(v["wasted_holds_lex"] for v in vals)
        tot_w_sp = sum(v["wasted_holds_strict_pickup"] for v in vals)
        out[m] = {
            "total_certified_pickups": sum(v["certified_pickups"] for v in vals),
            "total_additional_pickups": sum(v["additional_pickups_vs_base"] for v in vals),
            "total_villages_served": sum(v["villages_served"] for v in vals),
            "total_villages_unlocked": sum(v["villages_unlocked"] for v in vals),
            "total_residents_transported": sum(v["residents_transported"] for v in vals),
            "total_leave_by_gained_min": round(sum(v["leave_by_gained_min"] for v in vals), 2),
            "total_crew_minutes_saved_vs_60m": round(sum(v["crew_minutes_saved_vs_60m"] for v in vals), 2),
            "total_crews_committed": tot_crews,
            "total_wasted_holds_lex": tot_w_lex,
            "wasted_hold_lex_rate_pct": round(100.0 * tot_w_lex / tot_crews, 1) if tot_crews else 0.0,
            "total_wasted_holds_strict_pickup": tot_w_sp,
            "wasted_hold_strict_pickup_rate_pct": round(100.0 * tot_w_sp / tot_crews, 1) if tot_crews else 0.0,
            "mean_wall_s": round(sum(v["wall_s"] for v in vals) / max(1, len(vals)), 3),
        }
    return out


def main() -> None:
    t0_all = time.perf_counter()
    snaps = _load_all_12_snapshots()

    snap_rows = []
    monotonicity_audit = {"edf": {"checks": 0, "violations": 0, "details": []}, "milp": {"checks": 0, "violations": 0, "details": []}}

    # Cache (gc, hg) per snapshot so Part 3 mini-sweep reuses them cleanly
    built_cache = {}

    for snap in snaps:
        prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
        crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
        gc_g, cmeta = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
        hg = solve_p3_parametric(gc_g, snap.task, k=2)
        built_cache[snap.snapshot_id] = (snap, gc_g, hg)

        by_disp = {}
        for disp in ("edf", "milp"):
            by_f = {}
            for reach_on in (True, False):
                fkey = "filter_ON" if reach_on else "filter_OFF"
                cfg = FleetConfig(
                    F=2, C_van=8, tau_load=600, shelter_constrained=False,
                    K=2, max_hold_s=3600, crew_reachability_filter=reach_on,
                    extreme_regime_gate=True, ilp_time_cap_s=8.0, dispatcher=disp,
                )
                ctx = FleetContext(snap, gc_g, hg, cfg)
                r_base = ctx.baseline_schedule
                r_g = select_greedy(ctx)
                r_s = select_synergy(ctx)
                r_i = select_exact_ilp(ctx)
                r_h1 = run_h1_nearest_fire(ctx)
                r_h2 = run_h2_village_entrance(ctx)
                r_h3 = run_h3_siloed_agencies(ctx)

                # Real-event monotonicity audit on filter_ON: check every evaluated hold set vs baseline!
                if reach_on:
                    for tag, res_chk in (
                        ("GREEDY", r_g), ("SYNERGY", r_s), ("EXACT_ILP", r_i),
                        ("H1", r_h1), ("H2", r_h2), ("H3", r_h3),
                    ):
                        monotonicity_audit[disp]["checks"] += 1
                        if res_chk.certified_pickups < r_base.certified_pickups:
                            monotonicity_audit[disp]["violations"] += 1
                            monotonicity_audit[disp]["details"].append({
                                "snapshot_id": snap.snapshot_id,
                                "method": tag,
                                "base_pickups": r_base.certified_pickups,
                                "held_pickups": res_chk.certified_pickups,
                            })
                    # Also test 3 admissible top-surrogate singletons directly on raw certify_schedule
                    cands_adm = [c for c in ctx.admissible_corridors[:3]]
                    for c in cands_adm:
                        rc = ctx.certify_schedule({c: 3600}, mode="coupled")
                        monotonicity_audit[disp]["checks"] += 1
                        if rc.certified_pickups < r_base.certified_pickups:
                            monotonicity_audit[disp]["violations"] += 1
                            monotonicity_audit[disp]["details"].append({
                                "snapshot_id": snap.snapshot_id,
                                "method": f"singleton_c{c}",
                                "base_pickups": r_base.certified_pickups,
                                "held_pickups": rc.certified_pickups,
                            })

                by_f[fkey] = {
                    "admissible_corridors": len(ctx.admissible_corridors),
                    "total_corridors": len(gc_g.corridors),
                    "BASELINE": _summarize(r_base, gc_g),
                    "COUPLED_GREEDY": _summarize(r_g, gc_g),
                    "COUPLED_SYNERGY": _summarize(r_s, gc_g),
                    "COUPLED_EXACT_ILP": _summarize(r_i, gc_g),
                    "H1_NEAREST_FIRE": _summarize(r_h1, gc_g),
                    "H2_VILLAGE_ENTRANCE": _summarize(r_h2, gc_g),
                    "H3_SILOED_AGENCIES": _summarize(r_h3, gc_g),
                }
            by_disp[disp] = by_f

        row = {
            "event": snap.event,
            "snapshot_id": snap.snapshot_id,
            "issue_label": snap.issue_label,
            "human_review_required": snap.human_review_required,
            "corridor_mode": "G3r_1000m",
            "n_corridors": cmeta["n_defendable_corridors"],
            "p3_wall_s": hg.stats.get("wall_s", 0.0),
            "dispatchers": by_disp,
        }
        snap_rows.append(row)

        edf_on = by_disp["edf"]["filter_ON"]
        milp_on = by_disp["milp"]["filter_ON"]
        print(
            f"[{snap.snapshot_id:44s}] "
            f"EDF: base={edf_on['BASELINE']['certified_pickups']:2d} syn={edf_on['COUPLED_SYNERGY']['certified_pickups']:2d}({edf_on['COUPLED_SYNERGY']['additional_pickups_vs_base']:+d}, {edf_on['COUPLED_SYNERGY']['wall_s']:.2f}s) H3={edf_on['H3_SILOED_AGENCIES']['certified_pickups']:2d} | "
            f"MILP: base={milp_on['BASELINE']['certified_pickups']:2d} syn={milp_on['COUPLED_SYNERGY']['certified_pickups']:2d}({milp_on['COUPLED_SYNERGY']['additional_pickups_vs_base']:+d}, {milp_on['COUPLED_SYNERGY']['wall_s']:.2f}s) H3={milp_on['H3_SILOED_AGENCIES']['certified_pickups']:2d}",
            flush=True,
        )

    # Part 3 joint selection mini-sweep (K in {1, 2, 3} + shelter_constrained True/False) on 4 anchor snapshots
    anchor_ids = [
        "uiseong_choi_raster_20250325T0900Z_1800KST",
        "uiseong_choi_raster_20250325T1200Z_2100KST",
        "camp_20181108_0830PST",
        "camp_20181108_0900PST",
    ]
    part3_comparison = []
    for sid in anchor_ids:
        snap, gc_g, hg = built_cache[sid]
        for sh_con in (False, True):
            Ks = (1, 2, 3) if not sh_con else (2,)
            for K in Ks:
                entry = {"snapshot_id": sid, "shelter_constrained": sh_con, "K": K}
                for disp in ("edf", "milp"):
                    cfg = FleetConfig(
                        F=2, C_van=8, tau_load=600, shelter_constrained=sh_con,
                        K=K, max_hold_s=3600, crew_reachability_filter=True,
                        extreme_regime_gate=True, ilp_time_cap_s=8.0, dispatcher=disp,
                    )
                    ctx = FleetContext(snap, gc_g, hg, cfg)
                    r_g = select_greedy(ctx)
                    r_s = select_synergy(ctx)
                    r_i = select_exact_ilp(ctx)
                    entry[disp] = {
                        "base_pickups": ctx.baseline_schedule.certified_pickups,
                        "GREEDY": _summarize(r_g, gc_g),
                        "SYNERGY": _summarize(r_s, gc_g),
                        "EXACT_ILP": _summarize(r_i, gc_g),
                    }
                part3_comparison.append(entry)
                print(
                    f"  [P3] {sid:42s} sh_con={str(sh_con):5s} K={K} | "
                    f"EDF: B={entry['edf']['base_pickups']:2d} G={entry['edf']['GREEDY']['certified_pickups']:2d} S={entry['edf']['SYNERGY']['certified_pickups']:2d} I={entry['edf']['EXACT_ILP']['certified_pickups']:2d} | "
                    f"MILP: B={entry['milp']['base_pickups']:2d} G={entry['milp']['GREEDY']['certified_pickups']:2d} S={entry['milp']['SYNERGY']['certified_pickups']:2d} I={entry['milp']['EXACT_ILP']['certified_pickups']:2d}",
                    flush=True,
                )

    # Explicit artifact-elimination check summary
    artifact_checks = {"uiseong_0000_0100_zero_hold_artifact": {}, "uiseong_1500_1800_h3_negative_drop": {}}
    for disp in ("edf", "milp"):
        z_cases = []
        for r in snap_rows:
            if "0000KST" in r["snapshot_id"] or "0100KST" in r["snapshot_id"]:
                d_off = r["dispatchers"][disp]["filter_OFF"]
                syn = d_off["COUPLED_SYNERGY"]
                z_cases.append({
                    "snapshot_id": r["snapshot_id"],
                    "base_pickups": d_off["BASELINE"]["certified_pickups"],
                    "synergy_pickups": syn["certified_pickups"],
                    "crews_committed": syn["crews_committed"],
                    "zero_hold_artifact_present": bool(syn["crews_committed"] == 0 and syn["additional_pickups_vs_base"] > 0),
                })
        artifact_checks["uiseong_0000_0100_zero_hold_artifact"][disp] = z_cases

        h3_cases = []
        for r in snap_rows:
            if "1500KST" in r["snapshot_id"] or "1800KST" in r["snapshot_id"]:
                d_on = r["dispatchers"][disp]["filter_ON"]
                bp = d_on["BASELINE"]["certified_pickups"]
                h3p = d_on["H3_SILOED_AGENCIES"]["certified_pickups"]
                h3_cases.append({
                    "snapshot_id": r["snapshot_id"],
                    "base_pickups": bp,
                    "h3_pickups": h3p,
                    "delta_vs_base": h3p - bp,
                    "h3_negative_drop_present": bool(h3p < bp),
                })
        artifact_checks["uiseong_1500_1800_h3_negative_drop"][disp] = h3_cases

    out = {
        "corridor_mode": "G3r_1000m",
        "elapsed_s": round(time.perf_counter() - t0_all, 2),
        "monotonicity_audit_12_real_snapshots": monotonicity_audit,
        "artifact_elimination_checks": artifact_checks,
        "aggregates": {
            "all_12_snapshots": {
                disp: {
                    fk: _aggregate_suite(snap_rows, disp, fk)
                    for fk in ("filter_ON", "filter_OFF")
                }
                for disp in ("edf", "milp")
            },
            "uiseong_8_snapshots": {
                disp: {
                    fk: _aggregate_suite(snap_rows, disp, fk, event_filter="uiseong_andong_2025")
                    for fk in ("filter_ON", "filter_OFF")
                }
                for disp in ("edf", "milp")
            },
            "camp_4_snapshots": {
                disp: {
                    fk: _aggregate_suite(snap_rows, disp, fk, event_filter="camp_fire_2018")
                    for fk in ("filter_ON", "filter_OFF")
                }
                for disp in ("edf", "milp")
            },
        },
        "part3_anchor_comparison": part3_comparison,
        "snapshots": snap_rows,
    }

    out_path = ROOT / "results" / "part5_exact_fleet_vs_edf.json"
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nWrote {out_path} in {out['elapsed_s']}s")
    print("Monotonicity audit (12 real snapshots):", {k: {kk: vv for kk, vv in v.items() if kk != "details"} for k, v in monotonicity_audit.items()})
    print("Artifact checks:", json.dumps(artifact_checks, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
