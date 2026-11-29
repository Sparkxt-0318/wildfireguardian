"""Part 6C Benchmark: Abort-Safe / Point-of-No-Return (PNR) Recourse Certification &
Rolling-Horizon Surprise-Reality Simulation across 8 real-event snapshots × 4 surprise shocks.

Evaluates:
1. Rolling-Horizon Surprise-Reality Simulation on 8 snapshots:
   - Uiseong-Andong: 12:00, 14:00, 18:00, 21:00 KST
   - Camp Fire: 07:30, 08:00, 08:30, 09:00 PST
   across 4 surprise scenarios:
   - S1a: Mid-fire acceleration to 1.5x at t_shock = 30 min
   - S1b: Mid-fire acceleration to 2.0x at t_shock = 30 min
   - S2:  Corridor hold collapse / early crew pull-back at earliest_block + 50% * Delta_t*
   - S3:  Unpredicted near-front road blockage 20 min earlier than forecast
   comparing 3 online policies:
   - O1_static_nominal
   - O2_reactive_replan
   - O3_proactive_robust_pnr (Green 2.0x-safe hub pre-staging + Robust corridor holds +
     PNR abort-safe dispatch gating + online P3/MILP recourse -> target: 0 entrapped vans!)
2. Real-fire PNR case studies & standalone-verified PNR certificates (`results/certificates/pnr__*.json`)
   independently checked by `verify_coupled_certificate.py` (Parts i-iv).

Output:
- results/part6_rolling_horizon_recourse.json
- results/certificates/pnr__*.json
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.abort_safety import run_rolling_horizon_comparison
from src.certificate import build_coupled_certificate
from src.corridors import build_corridors_g3_reach_aware
from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.fleet import CREW_REACH_BUFFER_S, FleetConfig, FleetContext, select_synergy
from src.robust_envelope import compute_crew_node_arrivals, scale_snapshot_fire_speed
from src.solvers import solve_p3_parametric
import verify_coupled_certificate as VCC


def _load_8_rh_snapshots():
    uiseong_specs = [
        ("2025-03-25T03:00:00+00:00", "fire_discs"),  # 12:00 KST
        ("2025-03-25T05:00:00+00:00", "fire_discs"),  # 14:00 KST
        ("2025-03-25T09:00:00+00:00", "choi_raster"), # 18:00 KST
        ("2025-03-25T12:00:00+00:00", "choi_raster"), # 21:00 KST
    ]
    snaps = [load_uiseong_andong_snapshot(iso, source=src, tau_load=600) for iso, src in uiseong_specs]
    for hm in ("07:30", "08:00", "08:30", "09:00"):
        snaps.append(load_camp_fire_snapshot(hm, tau_load=600))
    return snaps


def _export_pnr_certificates(snaps, cert_dir: Path) -> list[dict]:
    """Export and independently verify real-fire PNR certificates (both Uiseong & Camp Fire)
    showcasing loading, outbound, and full_abort_safe PNR profiles with exact abort-escape witnesses."""
    cert_dir.mkdir(parents=True, exist_ok=True)
    exported: list[dict] = []

    snap_by_id = {s.snapshot_id: s for s in snaps}
    # Also include Uiseong 00:00 KST for the headline 일직점곡로 2-corridor trapped-village case study
    snap_u00 = load_uiseong_andong_snapshot("2025-03-24T15:00:00+00:00", source="fire_discs", tau_load=600)
    snap_by_id[snap_u00.snapshot_id] = snap_u00

    targets = [
        ("uiseong_fire_discs_20250324T1500Z_0000KST", "trapped_equity_first", True, "uiseong_0000_iljik"),
        ("uiseong_fire_discs_20250325T0300Z_1200KST", "trapped_equity_first", True, "uiseong_1200_equity"),
        ("uiseong_fire_discs_20250325T0500Z_1400KST", "throughput_first", True, "uiseong_1400_chumok"),
        ("uiseong_choi_raster_20250325T1200Z_2100KST", "throughput_first", True, "uiseong_2100_andong"),
        ("camp_20181108_0800PST", "throughput_first", True, "camp_0800_skyway"),
        ("camp_20181108_0800PST", "trapped_equity_first", False, "camp_0800_concow_prepos"),
        ("camp_20181108_0830PST", "trapped_equity_first", False, "camp_0830_edenroc_prepos"),
        ("camp_20181108_0900PST", "trapped_equity_first", False, "camp_0900_clark_prepos"),
    ]

    for sid, pmode, filt_on, tag in targets:
        snap = snap_by_id.get(sid)
        if snap is None:
            continue
        prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
        crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
        gc, _ = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
        hg = solve_p3_parametric(gc, snap.task, k=2)
        g_15x = scale_snapshot_fire_speed(snap, 1.5).graph
        g_20x = scale_snapshot_fire_speed(snap, 2.0).graph

        cfg = FleetConfig(
            F=2, C_van=8, tau_load=600, shelter_constrained=False,
            K=2, max_hold_s=3600, crew_reachability_filter=filt_on,
            extreme_regime_gate=filt_on, dispatcher="milp",
            priority_mode=pmode, tail_completion=True,
        )
        ctx = FleetContext(snap, gc, hg, cfg)
        res = select_synergy(ctx)

        # Pick a concrete village + minimal hold set to certify with full PNR analysis
        target_v = None
        holds_s: dict[int, int] = {}
        is_min = False

        # Prefer exact-minimal trapped-village unlock matching selected corridors (starting from primary depot!)
        sel_set = set(res.selected_corridors)
        for v in sorted(ctx.baseline_trapped_villages):
            if hg.baseline_leave_by.get(v) is not None:
                continue
            for S, pts in hg.pareto_unlock_by_village[v].items():
                if not S or len(S) > 2 or not pts:
                    continue
                if sel_set and not set(S).issubset(sel_set):
                    continue
                if all(int(d) <= 3600 for d in pts[0]) and (not filt_on or all(c in ctx.admissible_set for c in S)):
                    target_v = v
                    holds_s = {S[i]: int(pts[0][i]) for i in range(len(S))}
                    is_min = True
                    break
            if target_v is not None:
                break
        # Second pass: any primary-depot trapped village unlockable by k<=2 corridors (e.g. Camp 09:00 Clark Road!)
        if target_v is None and not filt_on:
            for v in sorted(snap.task.villages):
                if hg.baseline_leave_by.get(v) is not None:
                    continue
                for S, pts in hg.pareto_unlock_by_village[v].items():
                    if S and len(S) <= 2 and pts and all(int(d) <= 3600 for d in pts[0]):
                        target_v = v
                        holds_s = {S[i]: int(pts[0][i]) for i in range(len(S))}
                        is_min = True
                        break
                if target_v is not None:
                    break

        # Fallback: first village whose certified leave-by strictly increases under selected holds (or top P3 hyperedge)
        if target_v is None and res.exact_min_holds_s:
            holds_s = {c: int(d) for c, d in res.exact_min_holds_s.items() if d > 0}
            for tr in res.trips:
                lb0 = hg.baseline_leave_by.get(tr.village)
                if lb0 is None or tr.depart_village_t > lb0:
                    target_v = tr.village
                    break
        if target_v is None:
            # Find any admissible single/pair P3 hyperedge extending leave-by >= 600s
            best_cand = None
            for v in ctx.threatened_villages:
                lb0 = hg.baseline_leave_by.get(v)
                if lb0 is None:
                    continue
                for he in hg.hyperedges_by_village[v]:
                    if not he.corridors or len(he.corridors) > 2:
                        continue
                    if filt_on and not all(c in ctx.admissible_set for c in he.corridors):
                        continue
                    hb = {c: 900 for c in he.corridors}
                    lb1 = he.leave_by_under(hb)
                    if lb1 is not None and lb1 - lb0 >= 300:
                        if best_cand is None or (lb1 - lb0) > best_cand[0]:
                            best_cand = (lb1 - lb0, v, hb)
            if best_cand is not None:
                _, target_v, holds_s = best_cand

        if target_v is None or not holds_s:
            continue

        try:
            cert = build_coupled_certificate(
                gc,
                snap.task,
                target_v,
                holds_s,
                event=snap.event,
                snapshot=snap.snapshot_id,
                is_exact_minimal_delta=is_min,
                include_abort_safety=True,
                g_15x=g_15x,
                g_20x=g_20x,
                metadata={
                    "tag": tag,
                    "priority_mode": pmode,
                    "crew_reachability_filter": filt_on,
                    "village_name": snap.village_meta[target_v].name,
                    "corridor_names": {str(c): gc.corridors[c].name for c in holds_s},
                },
            )
            ok, msgs = VCC.verify_certificate(cert)
            if ok:
                fname = f"pnr__{tag}__v{target_v}.json"
                out_path = cert_dir / fname
                out_path.write_text(json.dumps(cert, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
                ab = cert["abort_safety"]
                wit = cert["defense_claim"]["witness_round_trip"]
                exported.append({
                    "file": f"results/certificates/{fname}",
                    "tag": tag,
                    "event": snap.event,
                    "snapshot_id": snap.snapshot_id,
                    "issue_label": snap.issue_label,
                    "village_node": target_v,
                    "village_name": snap.village_meta[target_v].name,
                    "baseline_feasible": cert["baseline_claim"]["feasible"],
                    "corridors": {str(c): gc.corridors[c].name for c in holds_s},
                    "holds_min": {str(c): round(d / 60.0, 2) for c, d in holds_s.items()},
                    "is_exact_minimal_delta": is_min,
                    "trip_arrive_village_min": round(wit["village_arrive_t"] / 60.0, 1),
                    "trip_load_end_min": round(wit["load_end_t"] / 60.0, 1),
                    "trip_depart_village_min": round(wit["village_depart_t"] / 60.0, 1),
                    "pnr_phase": ab["pnr_phase"],
                    "pnr_abort_hold_min": round(ab["pnr_abort_hold_s"] / 60.0, 1) if ab["pnr_abort_hold_s"] is not None else None,
                    "pnr_accel_1_5x_min": round(ab["pnr_accel_1_5x_s"] / 60.0, 1) if ab["pnr_accel_1_5x_s"] is not None else None,
                    "pnr_accel_2_0x_min": round(ab["pnr_accel_2_0x_s"] / 60.0, 1) if ab["pnr_accel_2_0x_s"] is not None else None,
                    "entrapment_exposure_min": round(ab["entrapment_exposure_s"] / 60.0, 1),
                    "entrapment_exposure_1_5x_min": round(ab["entrapment_exposure_1_5x_s"] / 60.0, 1) if ab["entrapment_exposure_1_5x_s"] is not None else None,
                    "entrapment_exposure_2_0x_min": round(ab["entrapment_exposure_2_0x_s"] / 60.0, 1) if ab["entrapment_exposure_2_0x_s"] is not None else None,
                    "abort_shelter_node": ab["abort_shelter_node"],
                    "abort_shelter_name": (
                        snap.shelter_meta[ab["abort_shelter_node"]].name
                        if ab["abort_shelter_node"] in snap.shelter_meta
                        else None
                    ),
                    "abort_shelter_arrive_min": round(ab["abort_shelter_arrive_t"] / 60.0, 1) if ab["abort_shelter_arrive_t"] is not None else None,
                    "abort_escape_edges_count": len(ab["abort_witness_legs"]),
                    "verified": True,
                    "verify_messages": msgs,
                })
                print(
                    f"  [CERT VALID] {fname}: village={snap.village_meta[target_v].name} | "
                    f"phase={ab['pnr_phase']} | pnr={ab['pnr_abort_hold_s']}s | "
                    f"exp={ab['entrapment_exposure_s']}s | pnr_2x={ab['pnr_accel_2_0x_s']}s",
                    flush=True,
                )
        except Exception as exc:
            print(f"  [CERT SKIP] {tag}: {exc}", flush=True)

    return exported


def main() -> None:
    t0_all = time.perf_counter()
    snaps = _load_8_rh_snapshots()

    # Reuse cached robust packets from part6_parallel_envelope.json if available (zero duplicated 3-speed work!)
    rob_by_id: dict[str, dict] = {}
    p6b_path = ROOT / "results" / "part6_parallel_envelope.json"
    if p6b_path.exists():
        p6b = json.loads(p6b_path.read_text(encoding="utf-8"))
        for pkt in p6b.get("packets", []):
            rob_by_id[pkt["snapshot_id"]] = pkt

    rh_runs: list[dict] = []
    for snap in snaps:
        t_s = time.perf_counter()
        res = run_rolling_horizon_comparison(
            snap,
            F=2, C_van=8, tau_load=600, K=2, max_hold_s=3600, corr_L=1000.0,
            priority_mode="throughput_first",
            robust_packet=rob_by_id.get(snap.snapshot_id),
        )
        res["wall_s"] = round(time.perf_counter() - t_s, 2)
        rh_runs.append(res)

        s_line = []
        for sk in ("S1a_accel_1.5x", "S1b_accel_2.0x", "S2_hold_collapse", "S3_early_block_20m"):
            sc = res["scenarios"][sk]
            e1, e2, e3 = sc["O1_static_nominal"]["entrapped_vans"], sc["O2_reactive_replan"]["entrapped_vans"], sc["O3_proactive_robust_pnr"]["entrapped_vans"]
            p1, p2, p3 = sc["O1_static_nominal"]["certified_pickups"], sc["O2_reactive_replan"]["certified_pickups"], sc["O3_proactive_robust_pnr"]["certified_pickups"]
            s_line.append(f"{sk[:3]}:p=({p1},{p2},{p3}),e=({e1},{e2},{e3})")
        print(f"[{snap.snapshot_id}] ({res['wall_s']}s) " + " | ".join(s_line), flush=True)

    # Also run trapped_equity_first rolling-horizon on Uiseong 12:00 & Camp 08:30 (active trapped-rescue holds!)
    equity_rh_runs: list[dict] = []
    for snap in snaps:
        if snap.snapshot_id in ("uiseong_fire_discs_20250325T0300Z_1200KST", "camp_20181108_0830PST"):
            res_eq = run_rolling_horizon_comparison(
                snap,
                F=2, C_van=8, tau_load=600, K=2, max_hold_s=3600, corr_L=1000.0,
                priority_mode="trapped_equity_first",
                robust_packet=rob_by_id.get(snap.snapshot_id),
            )
            equity_rh_runs.append(res_eq)

    # Aggregate O1 vs O2 vs O3 across all 8 snapshots × 4 surprises = 32 scenarios
    policies = ("O1_static_nominal", "O2_reactive_replan", "O3_proactive_robust_pnr")
    scenarios = ("S1a_accel_1.5x", "S1b_accel_2.0x", "S2_hold_collapse", "S3_early_block_20m")
    agg_by_policy: dict[str, dict] = {}
    agg_by_scenario: dict[str, dict] = {}

    for pol in policies:
        agg_by_policy[pol] = {
            "total_pickups": 0,
            "total_residents": 0,
            "total_unique_villages": 0,
            "total_trapped_rescued": 0,
            "total_entrapped_vans": 0,
            "scenarios_with_entrapment": 0,
            "total_aborted_safely": 0,
            "total_route_blocked_disruptions": 0,
        }
    for sk in scenarios:
        agg_by_scenario[sk] = {}
        for pol in policies:
            agg_by_scenario[sk][pol] = {
                "total_pickups": 0,
                "total_residents": 0,
                "total_entrapped_vans": 0,
                "scenarios_with_entrapment": 0,
                "total_aborted_safely": 0,
                "total_route_blocked_disruptions": 0,
            }

    for run in rh_runs:
        for sk in scenarios:
            for pol in policies:
                d = run["scenarios"][sk][pol]
                for bucket in (agg_by_policy[pol], agg_by_scenario[sk][pol]):
                    bucket["total_pickups"] += d["certified_pickups"]
                    bucket["total_residents"] += d["residents_transported"]
                    bucket["total_entrapped_vans"] += d["entrapped_vans"]
                    bucket["scenarios_with_entrapment"] += 1 if d["entrapped_vans"] > 0 else 0
                    bucket["total_aborted_safely"] += d["aborted_safely_count"]
                    bucket["total_route_blocked_disruptions"] += d["route_blocked_disruptions"]
                agg_by_policy[pol]["total_unique_villages"] += d["unique_villages_served"]
                agg_by_policy[pol]["total_trapped_rescued"] += d["trapped_villages_rescued"]

    # Export & verify real-fire PNR certificates
    print("\nExporting & standalone-verifying real-fire PNR certificates...", flush=True)
    pnr_certs = _export_pnr_certificates(snaps, ROOT / "results" / "certificates")

    out = {
        "schema": "wfg-part6-rolling-horizon-recourse-v1",
        "total_wall_s": round(time.perf_counter() - t0_all, 2),
        "n_snapshots": len(rh_runs),
        "n_surprise_scenarios_per_snapshot": len(scenarios),
        "total_policy_runs": len(rh_runs) * len(scenarios),
        "aggregate_by_policy": agg_by_policy,
        "aggregate_by_scenario": agg_by_scenario,
        "runs_throughput_first": rh_runs,
        "runs_trapped_equity_first_targeted": equity_rh_runs,
        "pnr_certificates_verified": pnr_certs,
    }
    out_path = ROOT / "results" / "part6_rolling_horizon_recourse.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved {out_path} in {out['total_wall_s']}s | O3 total entrapped = {agg_by_policy['O3_proactive_robust_pnr']['total_entrapped_vans']}")


if __name__ == "__main__":
    main()
