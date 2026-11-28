"""Part 4 Real-Event Bake-Off: Coupled Defense + Multi-Trip Pickup vs Human-Commander Baselines (H1, H2, H3)
on Uiseong-Andong (25 March 2025) and Camp Fire (Paradise, 8 Nov 2018).

Also:
- Catalogs concrete geographic case studies (named corridors, named villages, exact Delta_t*,
  crew-minutes saved, H1/H2/H3 wasted holds, and real non-submodular 2-corridor synergies).
- Emits real-event JSON certificates in results/certificates/ and independently verifies
  every certificate using standalone stdlib-only verify_coupled_certificate.py.

Outputs:
- results/part4_bakeoff_uiseong.json
- results/part4_bakeoff_camp.json
- results/certificates/*.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.baselines import run_h1_nearest_fire, run_h2_village_entrance, run_h3_siloed_agencies
from src.certificate import build_coupled_certificate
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
import verify_coupled_certificate as VCC


def _serialize_fleet_result(res: FleetScheduleResult, snap, gc_g) -> dict:
    corr_details = []
    for c in res.selected_corridors:
        ci = gc_g.corridors[c]
        hold_s = res.exact_min_holds_s.get(c, 0)
        corr_details.append({
            "corridor_id": c,
            "name": ci.name,
            "road_names": ci.road_names,
            "length_m": ci.length_m,
            "earliest_block_s": ci.earliest_block_s,
            "earliest_block_min": round(ci.earliest_block_s / 60.0, 1) if ci.earliest_block_s is not None else None,
            "exact_min_hold_s": hold_s,
            "exact_min_hold_min": round(hold_s / 60.0, 2),
            "wasted": c in res.wasted_corridor_ids,
            "marginal_additional_pickups": res.per_corridor_additional_pickups.get(c, 0),
        })
    unlocked_details = [
        {
            "node": v,
            "place_id": snap.village_meta[v].place_id,
            "name": snap.village_meta[v].name,
            "area": snap.village_meta[v].area,
            "demand_residents": snap.village_meta[v].demand_residents,
            "fire_arrival_min": round(snap.village_meta[v].fire_arrival_s / 60.0, 1)
            if snap.village_meta[v].fire_arrival_s is not None
            else None,
        }
        for v in sorted(res.villages_unlocked)
    ]
    trip_summaries = [
        {
            "van_id": tr.van_id,
            "trip_index": tr.trip_index,
            "village": tr.village_name,
            "depart_start_min": round(tr.depart_t / 60.0, 1),
            "arrive_village_min": round(tr.arrive_village_t / 60.0, 1),
            "depart_village_min": round(tr.depart_village_t / 60.0, 1),
            "shelter": tr.shelter_name,
            "arrive_shelter_min": round(tr.arrive_shelter_t / 60.0, 1),
            "residents": tr.residents_transported,
        }
        for tr in res.trips
    ]
    return {
        "algorithm": res.extra.get("algorithm", "BASELINE"),
        "crews_committed": len(res.selected_corridors),
        "certified_pickups": res.certified_pickups,
        "additional_pickups_vs_base": res.additional_pickups_vs_base,
        "residents_transported": res.residents_transported,
        "villages_served": len(res.villages_served),
        "villages_unlocked_count": len(res.villages_unlocked),
        "villages_unlocked": unlocked_details,
        "leave_by_gained_min": res.leave_by_gained_min,
        "crew_minutes_saved_vs_60m": res.crew_minutes_saved_vs_60m,
        "wasted_holds_count": res.wasted_holds_count,
        "corridors": corr_details,
        "wall_s": res.wall_s,
        "synergy_moves_taken": res.extra.get("synergy_moves_taken", 0),
        "trips_sample": trip_summaries[:12],
    }


def _extract_synergy_catalog(snap, gc_g, hg) -> list[dict]:
    """Catalog every genuine non-submodular 2-corridor synergy found by P3(k=2) on this snapshot."""
    catalog = []
    for (c1, c2), vs in sorted(hg.synergy_pairs.items()):
        ci1, ci2 = gc_g.corridors[c1], gc_g.corridors[c2]
        v_entries = []
        for v in sorted(vs):
            pts = hg.pareto_unlock_by_village[v].get((c1, c2), [])
            vm = snap.village_meta[v]
            v_entries.append({
                "node": v,
                "name": vm.name,
                "area": vm.area,
                "lonlat": list(vm.lonlat),
                "demand_residents": vm.demand_residents,
                "pareto_holds_s": [list(p) for p in pts],
                "pareto_holds_min": [[round(x / 60.0, 2) for x in p] for p in pts],
            })
        catalog.append({
            "pair": [c1, c2],
            "corridor_1": {"id": c1, "name": ci1.name, "road_names": ci1.road_names, "length_m": ci1.length_m, "earliest_block_min": round(ci1.earliest_block_s / 60.0, 1) if ci1.earliest_block_s else None},
            "corridor_2": {"id": c2, "name": ci2.name, "road_names": ci2.road_names, "length_m": ci2.length_m, "earliest_block_min": round(ci2.earliest_block_s / 60.0, 1) if ci2.earliest_block_s else None},
            "n_villages_unlocked": len(v_entries),
            "villages": v_entries,
        })
    return catalog


def evaluate_event_suite(
    event_name: str,
    snaps: list,
    *,
    corr_L: float = 1000.0,
    F: int = 2,
    C_van: int = 8,
    tau_load: int = 600,
    K: int = 2,
    cert_dir: Path,
    max_certs: int = 4,
) -> dict:
    t0 = time.perf_counter()
    snap_results = []
    certs_exported = []

    for snap in snaps:
        prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
        gc_g, cmeta = build_corridors_g3(snap.graph, corr_L, prot)
        hg = solve_p3_parametric(gc_g, snap.task, k=2)
        synergies = _extract_synergy_catalog(snap, gc_g, hg)

        by_filter = {}
        for reach_on in (True, False):
            fkey = "filter_ON" if reach_on else "filter_OFF"
            cfg = FleetConfig(
                F=F, C_van=C_van, tau_load=tau_load, shelter_constrained=False,
                K=K, max_hold_s=3600, crew_reachability_filter=reach_on,
                extreme_regime_gate=True, ilp_time_cap_s=8.0,
            )
            ctx = FleetContext(snap, gc_g, hg, cfg)
            r_base = ctx.baseline_schedule
            r_g = select_greedy(ctx)
            r_s = select_synergy(ctx)
            r_i = select_exact_ilp(ctx)
            r_h1 = run_h1_nearest_fire(ctx)
            r_h2 = run_h2_village_entrance(ctx)
            r_h3 = run_h3_siloed_agencies(ctx)

            by_filter[fkey] = {
                "admissible_corridors": len(ctx.admissible_corridors),
                "total_corridors": len(gc_g.corridors),
                "threatened_villages": len(ctx.threatened_villages),
                "BASELINE": _serialize_fleet_result(r_base, snap, gc_g),
                "COUPLED_GREEDY": _serialize_fleet_result(r_g, snap, gc_g),
                "COUPLED_SYNERGY": _serialize_fleet_result(r_s, snap, gc_g),
                "COUPLED_EXACT_ILP": _serialize_fleet_result(r_i, snap, gc_g),
                "H1_NEAREST_FIRE": _serialize_fleet_result(r_h1, snap, gc_g),
                "H2_VILLAGE_ENTRANCE": _serialize_fleet_result(r_h2, snap, gc_g),
                "H3_SILOED_AGENCIES": _serialize_fleet_result(r_h3, snap, gc_g),
            }

            if reach_on:
                print(
                    f"  [{event_name:7s}] {snap.snapshot_id:42s} hr={str(snap.human_review_required):5s} | "
                    f"base={r_base.certified_pickups:2d} | SYN={r_s.certified_pickups:2d}(+{r_s.additional_pickups_vs_base},w={r_s.wasted_holds_count}) "
                    f"ILP={r_i.certified_pickups:2d}(+{r_i.additional_pickups_vs_base},w={r_i.wasted_holds_count}) | "
                    f"H1={r_h1.certified_pickups:2d}(w={r_h1.wasted_holds_count}) "
                    f"H2={r_h2.certified_pickups:2d}(w={r_h2.wasted_holds_count}) "
                    f"H3={r_h3.certified_pickups:2d}(w={r_h3.wasted_holds_count}) | syn2={len(synergies)}",
                    flush=True,
                )

            # Export independently verified JSON certificates on real events!
            if reach_on and len(certs_exported) < max_certs:
                # Priority 1: Real 2-corridor synergy unlock certificate!
                for syn in synergies:
                    if len(certs_exported) >= max_certs:
                        break
                    v_ent = syn["villages"][0]
                    v_node = v_ent["node"]
                    c1, c2 = syn["pair"]
                    d1, d2 = v_ent["pareto_holds_s"][0]
                    cert = build_coupled_certificate(
                        gc_g, snap.task, v_node, {c1: d1, c2: d2},
                        event=snap.event, snapshot=snap.snapshot_id,
                        is_exact_minimal_delta=True,
                        metadata={
                            "kind": "real_2corridor_synergy_unlock",
                            "village_name": v_ent["name"],
                            "corridor_names": [syn["corridor_1"]["name"], syn["corridor_2"]["name"]],
                        },
                    )
                    ok, msgs = VCC.verify_certificate(cert, check_minimality=True)
                    assert ok, f"Real synergy cert failed verification: {msgs}"
                    cname = f"{snap.snapshot_id}__synergy2__v{v_node}.json"
                    cpath = cert_dir / cname
                    cpath.write_text(json.dumps(cert), encoding="utf-8")
                    certs_exported.append({
                        "file": str(cpath.relative_to(ROOT)),
                        "kind": "real_2corridor_synergy_unlock",
                        "snapshot": snap.snapshot_id,
                        "village": v_ent["name"],
                        "holds_s": {str(c1): d1, str(c2): d2},
                        "verified": ok,
                        "messages": msgs,
                    })
                # Priority 2: Real 1-corridor unlock or leave-by extension certificate from COUPLED_SYNERGY!
                if len(certs_exported) < max_certs and r_s.selected_corridors:
                    # Find a village that gained leave-by or unlocked under r_s.exact_min_holds_s
                    active_holds = {c: d for c, d in r_s.exact_min_holds_s.items() if d > 0}
                    if active_holds:
                        # Prefer a trapped village unlocked by active_holds, else an expiring village with leave-by gain
                        chosen_v = None
                        chosen_holds = None
                        for v in snap.task.villages:
                            if hg.baseline_leave_by[v] is None:
                                for S, pts in hg.pareto_unlock_by_village[v].items():
                                    if S and all(c in active_holds for c in S):
                                        chosen_v = v
                                        chosen_holds = dict(zip(S, pts[0]))
                                        break
                            if chosen_v is not None:
                                break
                        if chosen_v is None:
                            # Pick village with largest leave-by gain under active_holds
                            best_g = 0
                            for v in ctx.threatened_villages:
                                lb0 = hg.baseline_leave_by[v]
                                if lb0 is None:
                                    continue
                                for he in hg.hyperedges_by_village[v]:
                                    lb1 = he.leave_by_under(active_holds)
                                    if lb1 is not None and lb1 - lb0 > best_g:
                                        best_g = lb1 - lb0
                                        chosen_v = v
                                        chosen_holds = {c: active_holds[c] for c in he.corridors if c in active_holds}
                        if chosen_v is not None and chosen_holds:
                            is_trapped = hg.baseline_leave_by[chosen_v] is None
                            cert = build_coupled_certificate(
                                gc_g, snap.task, chosen_v, chosen_holds,
                                event=snap.event, snapshot=snap.snapshot_id,
                                is_exact_minimal_delta=is_trapped,
                                metadata={
                                    "kind": "real_trapped_unlock" if is_trapped else "real_leave_by_extension",
                                    "village_name": snap.village_meta[chosen_v].name,
                                    "corridor_names": [gc_g.corridors[c].name for c in chosen_holds],
                                },
                            )
                            ok, msgs = VCC.verify_certificate(cert, check_minimality=is_trapped)
                            assert ok, f"Real cert failed verification: {msgs}"
                            cname = f"{snap.snapshot_id}__coupled__v{chosen_v}.json"
                            cpath = cert_dir / cname
                            cpath.write_text(json.dumps(cert), encoding="utf-8")
                            certs_exported.append({
                                "file": str(cpath.relative_to(ROOT)),
                                "kind": "real_trapped_unlock" if is_trapped else "real_leave_by_extension",
                                "snapshot": snap.snapshot_id,
                                "village": snap.village_meta[chosen_v].name,
                                "holds_s": {str(k): v for k, v in chosen_holds.items()},
                                "verified": ok,
                                "messages": msgs,
                            })

        snap_results.append({
            "event": snap.event,
            "snapshot_id": snap.snapshot_id,
            "issue_label": snap.issue_label,
            "data_source": snap.data_source,
            "human_review_required": snap.human_review_required,
            "human_review_reason": snap.human_review_reason,
            "corridor_mode": f"G3_{int(corr_L)}m",
            "corridor_summary": cmeta,
            "p3_wall_s": round(hg.stats["wall_s"], 4),
            "synergies_k2": synergies,
            "results": by_filter,
        })

    # Aggregate summary metrics (overall AND stratified by extreme-regime gate!)
    def _agg(subset: list[dict], fkey: str) -> dict:
        algs = ["BASELINE", "COUPLED_GREEDY", "COUPLED_SYNERGY", "COUPLED_EXACT_ILP", "H1_NEAREST_FIRE", "H2_VILLAGE_ENTRANCE", "H3_SILOED_AGENCIES"]
        out_a = {}
        for a in algs:
            tot_pickups = sum(s["results"][fkey][a]["certified_pickups"] for s in subset)
            tot_add = sum(s["results"][fkey][a]["additional_pickups_vs_base"] for s in subset)
            tot_res = sum(s["results"][fkey][a]["residents_transported"] for s in subset)
            tot_unl = sum(s["results"][fkey][a]["villages_unlocked_count"] for s in subset)
            tot_lb = round(sum(s["results"][fkey][a]["leave_by_gained_min"] for s in subset), 2)
            tot_saved = round(sum(s["results"][fkey][a]["crew_minutes_saved_vs_60m"] for s in subset), 2)
            tot_wasted = sum(s["results"][fkey][a]["wasted_holds_count"] for s in subset)
            tot_committed = sum(s["results"][fkey][a]["crews_committed"] for s in subset)
            out_a[a] = {
                "n_snapshots": len(subset),
                "total_certified_pickups": tot_pickups,
                "total_additional_pickups": tot_add,
                "total_residents_transported": tot_res,
                "total_villages_unlocked": tot_unl,
                "total_leave_by_gained_min": tot_lb,
                "total_crew_minutes_saved_vs_60m": tot_saved,
                "total_wasted_holds": tot_wasted,
                "total_crews_committed": tot_committed,
                "wasted_hold_rate_pct": round(100.0 * tot_wasted / tot_committed, 1) if tot_committed else 0.0,
            }
        return out_a

    routine_snaps = [s for s in snap_results if not s["human_review_required"]]
    extreme_snaps = [s for s in snap_results if s["human_review_required"]]

    return {
        "event": event_name,
        "params": {"corr_L_m": corr_L, "F": F, "C_van": C_van, "tau_load_s": tau_load, "K": K},
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "aggregate_all_gate_OFF": {
            "filter_ON": _agg(snap_results, "filter_ON"),
            "filter_OFF": _agg(snap_results, "filter_OFF"),
        },
        "aggregate_routine_gate_ON": {
            "filter_ON": _agg(routine_snaps, "filter_ON") if routine_snaps else {},
            "filter_OFF": _agg(routine_snaps, "filter_OFF") if routine_snaps else {},
        },
        "aggregate_human_review_gate_ON": {
            "filter_ON": _agg(extreme_snaps, "filter_ON") if extreme_snaps else {},
            "filter_OFF": _agg(extreme_snaps, "filter_OFF") if extreme_snaps else {},
        },
        "certificates_verified": certs_exported,
        "snapshots": snap_results,
    }


def main() -> int:
    cert_dir = ROOT / "results/certificates"
    cert_dir.mkdir(parents=True, exist_ok=True)

    print("=== Running Uiseong-Andong (25 March 2025) Full Bake-Off ===", flush=True)
    uiseong_snaps = [
        load_uiseong_andong_snapshot("2025-03-24T15:00:00+00:00", source="fire_discs", tau_load=600),  # 25 Mar 00:00 KST [routine]
        load_uiseong_andong_snapshot("2025-03-24T16:00:00+00:00", source="fire_discs", tau_load=600),  # 25 Mar 01:00 KST [routine]
        load_uiseong_andong_snapshot("2025-03-25T03:00:00+00:00", source="fire_discs", tau_load=600),  # 25 Mar 12:00 KST [extreme]
        load_uiseong_andong_snapshot("2025-03-25T05:00:00+00:00", source="fire_discs", tau_load=600),  # 25 Mar 14:00 KST [extreme]
        load_uiseong_andong_snapshot("2025-03-25T06:00:00+00:00", source="fire_discs", tau_load=600),  # 25 Mar 15:00 KST [extreme]
        load_uiseong_andong_snapshot("2025-03-25T07:00:00+00:00", source="fire_discs", tau_load=600),  # 25 Mar 16:00 KST [extreme]
        load_uiseong_andong_snapshot("2025-03-25T09:00:00+00:00", source="choi_raster", tau_load=600), # 25 Mar 18:00 KST [extreme, wildfire/data]
        load_uiseong_andong_snapshot("2025-03-25T12:00:00+00:00", source="choi_raster", tau_load=600), # 25 Mar 21:00 KST [extreme, wildfire/data]
    ]
    res_u = evaluate_event_suite("uiseong", uiseong_snaps, corr_L=1000.0, F=2, C_van=8, tau_load=600, K=2, cert_dir=cert_dir, max_certs=5)
    (ROOT / "results/part4_bakeoff_uiseong.json").write_text(json.dumps(res_u, indent=2, ensure_ascii=False), encoding="utf-8")

    print("=== Running Camp Fire (Paradise, 8 Nov 2018) Full Bake-Off ===", flush=True)
    camp_snaps = [
        load_camp_fire_snapshot("07:30", tau_load=600),
        load_camp_fire_snapshot("08:00", tau_load=600),
        load_camp_fire_snapshot("08:30", tau_load=600),
        load_camp_fire_snapshot("09:00", tau_load=600),
    ]
    res_c = evaluate_event_suite("camp", camp_snaps, corr_L=1000.0, F=2, C_van=8, tau_load=600, K=2, cert_dir=cert_dir, max_certs=5)
    (ROOT / "results/part4_bakeoff_camp.json").write_text(json.dumps(res_c, indent=2, ensure_ascii=False), encoding="utf-8")

    print(
        f"Done! Uiseong certs={len(res_u['certificates_verified'])}, Camp certs={len(res_c['certificates_verified'])}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
