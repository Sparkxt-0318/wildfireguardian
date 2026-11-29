"""Sprint 7 Full-Loop Benchmark: Exact Failure-Cause Diagnosis + Tier 2 Traffic/Police Contraflow
+ Tier 3 Weather/Night-Gated Helicopter MILP & Certified Local TRA Fallback across all 12 real snapshots.

Outputs:
- results/part7_diagnosis_and_traffic.json
- results/part7_aerial_and_tra.json
- results/certificates/full_loop__*.json (independently verified by verify_coupled_certificate.py)
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import heapq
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

from src.abort_safety import EscapeOracle, analyze_trip_abort_safety
from src.aerial_tra import (
    PRE_FIRE_EVAC_REQUIRED,
    TRA_CERTIFIED,
    WIND_CEILING_SWEEP_MS,
    AviationGateConfig,
    HelicopterConfig,
    TRAConfig,
    build_conservative_node_fire_arrivals,
    evaluate_aviation_gate,
    evaluate_snapshot_tier3,
    find_candidate_tra_nodes,
    solve_exact_helicopter_milp,
    solve_local_tra_fallback,
)
from src.certificate import build_full_loop_certificate
from src.corridors import build_corridors_g3_reach_aware
from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.diagnosis import (
    ALL_CAUSES,
    CAUSE_CONGESTION_ONLY,
    CAUSE_FIRE_HOLDABLE,
    CAUSE_JOINT_FIRE_AND_CONGESTION,
    CAUSE_UNHOLDABLE_CUTOFF,
    OPEN_TIER0,
    diagnose_snapshot,
    diagnose_villages,
)
from src.fleet import CREW_REACH_BUFFER_S
from src.model import DynamicGraph, RoundTripTask
from src.robust_envelope import compute_crew_node_arrivals
from src.solvers import eval_round_trip_all_villages, solve_p3_parametric
from src.traffic_contraflow import (
    STRESS_LEVELS,
    apply_police_contraflow,
    build_clear_graph,
    build_police_corridors,
    build_snapshot_congestion,
    check_police_monotonicity_single,
    evaluate_three_agency_suite,
)
import verify_coupled_certificate as VCC


SNAPSHOT_SPECS: list[tuple[str, str, str]] = [
    ("uiseong", "2025-03-24T15:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-24T16:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T03:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T05:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T06:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T07:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T09:00:00+00:00", "choi_raster"),
    ("uiseong", "2025-03-25T12:00:00+00:00", "choi_raster"),
    ("camp", "07:30", "nist"),
    ("camp", "08:00", "nist"),
    ("camp", "08:30", "nist"),
    ("camp", "09:00", "nist"),
]


def _load_spec(spec: tuple[str, str, str]):
    kind, arg1, arg2 = spec
    if kind == "uiseong":
        return load_uiseong_andong_snapshot(arg1, source=arg2, tau_load=600)
    return load_camp_fire_snapshot(arg1, tau_load=600)


def _pack_policy(pol, snap, gc_forest=None) -> dict:
    sc = pol.schedule
    fc_list = []
    for cid in pol.forest_corridors:
        cinfo = gc_forest.corridors.get(cid) if (gc_forest is not None and cid in gc_forest.corridors) else None
        fc_list.append({
            "corridor_id": cid,
            "name": cinfo.name if cinfo is not None else f"C{cid}",
            "exact_min_hold_min": round(pol.forest_exact_min_holds_s.get(cid, 0) / 60.0, 2),
        })
    return {
        "policy_name": pol.policy_name,
        "certified_pickups": sc.certified_pickups,
        "additional_pickups_vs_unmitigated": sc.additional_pickups_vs_base,
        "unique_villages_served": len(sc.villages_served),
        "residents_transported": sc.residents_transported,
        "trapped_villages_rescued": len(sc.trapped_villages_rescued),
        "trapped_villages_rescued_names": [snap.village_meta[v].name for v in sorted(sc.trapped_villages_rescued)],
        "trapped_pickups": sc.trapped_pickups,
        "trapped_residents": sc.trapped_residents_transported,
        "forest_corridors": fc_list,
        "police_corridors": [
            {"police_id": pid, "name": nm}
            for pid, nm in zip(pol.police_corridors, pol.police_corridor_names)
        ],
        "wall_s": pol.wall_s,
    }


def _run_one_snapshot_worker(spec: tuple[str, str, str]) -> dict:
    """Run complete Part 1 + Part 2 + Part 3 analysis for one real snapshot."""
    t_snap = time.perf_counter()
    snap = _load_spec(spec)
    sid = snap.snapshot_id

    # --- PART 1: Exact Failure-Cause Diagnosis across mild (2x), severe (4x), gridlock (6x) ---
    diag_by_stress: dict[str, dict] = {}
    diag_objs: dict[str, tuple] = {}
    for stress in ("mild", "severe", "gridlock"):
        rep, aux = diagnose_snapshot(snap, stress_level=stress, k_max=2, max_hold_s=3600, crew_reachability_filter=True)
        diag_objs[stress] = (rep, aux)
        sample_examples = {}
        for cause in (CAUSE_CONGESTION_ONLY, CAUSE_FIRE_HOLDABLE, CAUSE_JOINT_FIRE_AND_CONGESTION):
            vs_c = rep.villages_by_cause(cause, include_burning_t0=False)
            sample_examples[cause] = [
                {
                    "village": v,
                    "name": rep.villages[v].village_name,
                    "sub_reason": rep.villages[v].sub_reason,
                    "congestion_delay_s": rep.villages[v].congestion_delay_s,
                    "forest_holds_s": rep.villages[v].witness_forest_holds_s,
                    "police_corridors": rep.villages[v].witness_police_corridors,
                }
                for v in vs_c[:5]
            ]
        diag_by_stress[stress] = {
            **rep.summary_dict(),
            "joint_police_corridor_sets": [list(ps) for ps in rep.joint_police_corridor_sets],
            "sample_villages_by_cause": sample_examples,
        }

    # --- PART 2: Tier 2 Traffic & Police Contraflow 5-Policy Bake-Off ---
    traffic_by_stress: dict[str, dict] = {}
    for stress in ("severe", "gridlock"):
        rep_s, _ = diag_objs[stress]
        suite = evaluate_three_agency_suite(
            snap,
            stress_level=stress,
            F=2, C_van=8, tau_load=600,
            K_forest=2, M_police=2,
            crew_reachability_filter=True,
            priority_mode="throughput_first",
            extra_joint_police_sets=rep_s.joint_police_corridor_sets,
        )
        gc_f = suite["joint_forest_graph"]
        gc_0 = diag_objs[stress][1]["gc_cong"]
        pols = suite["policies"]
        # Exact edge-by-edge entrapment check + per-trip PNR abort-safety audit on joint_3agency
        jnt_pol = pols["joint_3agency"]
        g_jnt_p = apply_police_contraflow(
            suite["snap_cong"].graph, suite["congestion_result"].D_free,
            suite["police_corridors"], jnt_pol.police_corridors,
        )
        g_jnt_p_corr = g_jnt_p.with_corridors(gc_f.corridor_of_edge, gc_f.corridors)
        g_jnt_def = g_jnt_p_corr.apply_defense(jnt_pol.forest_holds_s) if jnt_pol.forest_holds_s else g_jnt_p_corr
        B_jnt_def = [g_jnt_def.B[e][0][0] if g_jnt_def.B[e] else (1 << 50) for e in range(g_jnt_def.n_edges)]
        from src.fleet_milp import _verify_trips_valid_on_graph
        entrapments_nominal = 0 if _verify_trips_valid_on_graph(g_jnt_def, B_jnt_def, jnt_pol.schedule.trips) else len(jnt_pol.schedule.trips)
        esc_oracle = EscapeOracle(g_jnt_p_corr, set(snap.task.shelters))
        pnr_zero_exp_trips = 0
        max_pnr_exp_s = 0
        for tr in jnt_pol.schedule.trips:
            ab = analyze_trip_abort_safety(g_jnt_p_corr, g_jnt_def, tr, snap.task.shelters, oracle_base=esc_oracle)
            exp_s = int(ab["entrapment_exposure_s"])
            if exp_s == 0:
                pnr_zero_exp_trips += 1
            if exp_s > max_pnr_exp_s:
                max_pnr_exp_s = exp_s

        traffic_by_stress[stress] = {
            "stress_level": stress,
            "peak_multiplier": suite["peak_multiplier"],
            "congestion_summary": suite["congestion_summary"],
            "policies": {
                "unmitigated": _pack_policy(pols["unmitigated"], snap, gc_0),
                "forest_only": _pack_policy(pols["forest_only"], snap, gc_0),
                "police_only": _pack_policy(pols["police_only"], snap, gc_0),
                "joint_3agency": _pack_policy(pols["joint_3agency"], snap, gc_f),
                "naive_h_pol": _pack_policy(pols["naive_h_pol"], snap, gc_0),
            },
            "cross_agency_synergy": suite["cross_agency_synergy"],
            "monotonicity_violations": suite["monotonicity_violations"],
            "safety_audit": {
                "entrapments_certified_plan": entrapments_nominal,
                "total_joint_trips": len(jnt_pol.schedule.trips),
                "pnr_full_abort_safe_trips": pnr_zero_exp_trips,
                "max_pnr_entrapment_exposure_s": max_pnr_exp_s,
            },
            "wall_s": suite["wall_s"],
        }

    # Also run trapped_equity_first on severe congestion when joint/fire/congestion-trapped villages exist
    # (captures trapped-village rescue synergy even when throughput_first focuses on rapid open loops!)
    rep_sev, aux_sev = diag_objs["severe"]
    equity_suite_out = None
    has_actionable_trapped = (
        rep_sev.counts_active_threatened[CAUSE_CONGESTION_ONLY] > 0
        or rep_sev.counts_active_threatened[CAUSE_FIRE_HOLDABLE] > 0
        or rep_sev.counts_active_threatened[CAUSE_JOINT_FIRE_AND_CONGESTION] > 0
    )
    if has_actionable_trapped:
        eq_suite = evaluate_three_agency_suite(
            snap,
            stress_level="severe",
            F=2, C_van=8, tau_load=600,
            K_forest=2, M_police=2,
            crew_reachability_filter=True,
            priority_mode="trapped_equity_first",
            extra_joint_police_sets=rep_sev.joint_police_corridor_sets,
        )
        pols_eq = eq_suite["policies"]
        equity_suite_out = {
            "policies": {
                "unmitigated": _pack_policy(pols_eq["unmitigated"], snap, aux_sev["gc_cong"]),
                "forest_only": _pack_policy(pols_eq["forest_only"], snap, aux_sev["gc_cong"]),
                "police_only": _pack_policy(pols_eq["police_only"], snap, aux_sev["gc_cong"]),
                "joint_3agency": _pack_policy(pols_eq["joint_3agency"], snap, eq_suite["joint_forest_graph"]),
                "naive_h_pol": _pack_policy(pols_eq["naive_h_pol"], snap, aux_sev["gc_cong"]),
            },
            "cross_agency_synergy": eq_suite["cross_agency_synergy"],
            "monotonicity_violations": eq_suite["monotonicity_violations"],
            "wall_s": eq_suite["wall_s"],
        }

    # Explicit Real-Snapshot Police Monotonicity Check (test adding top-2 admissible police corridors)
    pol_corrs_sev = aux_sev["police_corridors"]
    cong_res_sev = aux_sev["congestion_result"]
    adm_pids = sorted(
        (pid for pid, p in pol_corrs_sev.items() if p.admissible),
        key=lambda pid: (-pol_corrs_sev[pid].total_delay_saved_s, pid),
    )
    real_mono_checks = 0
    real_mono_viols = 0
    if adm_pids:
        ok1, _, _ = check_police_monotonicity_single(snap, cong_res_sev, pol_corrs_sev, (), adm_pids[0], F=2, C_van=8, tau_load=600)
        real_mono_checks += 1
        if not ok1:
            real_mono_viols += 1
        if len(adm_pids) >= 2:
            ok2, _, _ = check_police_monotonicity_single(
                snap, cong_res_sev, pol_corrs_sev, (adm_pids[0],), adm_pids[1], F=2, C_van=8, tau_load=600
            )
            real_mono_checks += 1
            if not ok2:
                real_mono_viols += 1

    # --- PART 3: Tier 3 Weather/Night-Gated Helicopter Rescue + Certified Local TRA Fallback ---
    # Target: all villages classified as CAUSE_UNHOLDABLE_CUTOFF under severe congestion
    unholdable_vs = rep_sev.villages_by_cause(CAUSE_UNHOLDABLE_CUTOFF, include_burning_t0=True)
    g_cong_sev = aux_sev["snap_cong"].graph

    # Default operational gate (20.0 m/s, VFR nvg=False, H_heli=2)
    t3_default = evaluate_snapshot_tier3(
        snap, g_cong_sev, unholdable_vs, wind_ceiling_ms=20.0, nvg_enabled=False, H_heli=2
    )
    # Full wind-ceiling x NVG x H_heli sensitivity sweep
    sensitivity: dict[str, dict] = {}
    for w_ceil in WIND_CEILING_SWEEP_MS:
        for nvg in (False, True):
            for h_cnt in (1, 2):
                key = f"w{int(w_ceil)}_nvg{int(nvg)}_H{h_cnt}"
                out_t3 = evaluate_snapshot_tier3(
                    snap, g_cong_sev, unholdable_vs,
                    wind_ceiling_ms=w_ceil, nvg_enabled=nvg, H_heli=h_cnt,
                )
                sensitivity[key] = {
                    "wind_ceiling_ms": w_ceil,
                    "nvg_enabled": nvg,
                    "H_heli": h_cnt,
                    "gate": out_t3["aviation_gate"].to_dict(),
                    "summary": out_t3["summary"],
                    "heli_wall_s": out_t3["helicopter"].wall_s,
                    "heli_milp_status": out_t3["helicopter"].milp_status,
                }

    # Full-loop coverage funnel (under severe 4x congestion + 20 m/s default gate, plus NVG & 25 m/s views)
    c_all = rep_sev.counts_all_threatened
    c_act = rep_sev.counts_active_threatened
    t3_def_sum = t3_default["summary"]
    t3_nvg_sum = sensitivity["w20_nvg1_H2"]["summary"]
    t3_w25_sum = sensitivity["w25_nvg0_H2"]["summary"]
    funnel = {
        "threatened_total": len(rep_sev.threatened_villages),
        "threatened_active_nonburning": len(rep_sev.active_threatened_villages),
        "already_burning_t0": len(rep_sev.threatened_villages) - len(rep_sev.active_threatened_villages),
        "tier0_open": c_all[OPEN_TIER0],
        "tier1_forest_holdable": c_all[CAUSE_FIRE_HOLDABLE],
        "tier2_police_congestion_only": c_all[CAUSE_CONGESTION_ONLY],
        "joint_tier1_2_synergy": c_all[CAUSE_JOINT_FIRE_AND_CONGESTION],
        "tier3_unholdable_total": c_all[CAUSE_UNHOLDABLE_CUTOFF],
        "tier3_default_20ms_vfr": {
            "heli_rescued": t3_def_sum["heli_villages_rescued"],
            "tra_certified": t3_def_sum["tra_certified_villages"],
            "pre_fire_evac_required": t3_def_sum["pre_fire_evac_required_villages"],
            "aviation_status": t3_def_sum["aviation_status"],
        },
        "tier3_20ms_nvg_H2": {
            "heli_rescued": t3_nvg_sum["heli_villages_rescued"],
            "tra_certified": t3_nvg_sum["tra_certified_villages"],
            "pre_fire_evac_required": t3_nvg_sum["pre_fire_evac_required_villages"],
            "aviation_status": t3_nvg_sum["aviation_status"],
        },
        "tier3_25ms_vfr_H2": {
            "heli_rescued": t3_w25_sum["heli_villages_rescued"],
            "tra_certified": t3_w25_sum["tra_certified_villages"],
            "pre_fire_evac_required": t3_w25_sum["pre_fire_evac_required_villages"],
            "aviation_status": t3_w25_sum["aviation_status"],
        },
    }

    # Sample TRA-certified villages for narrative reporting
    tra_examples = [
        r.to_dict()
        for v, r in sorted(t3_default["tra_results"].items())
        if r.status == TRA_CERTIFIED
    ][:5]

    return {
        "snapshot_id": sid,
        "event": snap.event,
        "issue_label": snap.issue_label,
        "weather": {
            "wind_ms": snap.extra.get("wind_ms"),
            "wind_source": snap.extra.get("wind_source"),
            "local_hour": snap.extra.get("local_hour"),
            "local_tz": snap.extra.get("local_tz"),
        },
        "diagnosis_by_stress": diag_by_stress,
        "traffic_bakeoff_by_stress": traffic_by_stress,
        "traffic_equity_severe": equity_suite_out,
        "real_police_monotonicity": {
            "checks": real_mono_checks,
            "violations": real_mono_viols,
        },
        "tier3_default_20ms_vfr": {
            "gate": t3_default["aviation_gate"].to_dict(),
            "summary": t3_default["summary"],
            "tra_certified_examples": tra_examples,
        },
        "tier3_sensitivity": sensitivity,
        "coverage_funnel": funnel,
        "total_snapshot_wall_s": round(time.perf_counter() - t_snap, 2),
    }


def _local_ball_nodes(g: DynamicGraph, src: int, radius_m: float = 2600.0) -> set[int]:
    dist = {src: 0.0}
    pq = [(0.0, src)]
    while pq:
        dm, u = heapq.heappop(pq)
        if dm > dist[u] + 1e-9:
            continue
        for e in g.out[u]:
            nd = dm + g.length_m[e]
            if nd <= radius_m and nd < dist.get(g.head[e], 1e18):
                dist[g.head[e]] = nd
                heapq.heappush(pq, (nd, g.head[e]))
    return set(dist.keys())


def _export_full_loop_certificates(cert_dir: Path) -> list[dict]:
    """Export and independently verify >= 8 real-event full-loop certificates covering:
      - Tier 2 Police contraflow (`CAUSE_CONGESTION_ONLY`)
      - Joint Tier 1+2 cross-agency synergy (`CAUSE_JOINT_FIRE_AND_CONGESTION`)
      - Tier 3 flyable Helicopter rescue (NVG 20 m/s & daytime 25 m/s)
      - Tier 3 grounded -> Certified Local TRA fallback
      - Honest PRE_FIRE_EVAC_REQUIRED proofs
    """
    cert_dir.mkdir(parents=True, exist_ok=True)
    exported: list[dict] = []

    def _save_and_verify(filename: str, cert: dict, *, check_min: bool = True) -> dict:
        out_path = cert_dir / filename
        out_path.write_text(json.dumps(cert, indent=2), encoding="utf-8")
        ok, msgs = VCC.verify_certificate(cert, check_minimality=check_min)
        if not ok:
            raise AssertionError(f"Certificate {filename} FAILED standalone verification: {msgs}")
        rec = {
            "file": filename,
            "event": cert["event"],
            "snapshot": cert["snapshot"],
            "village": cert["task"]["village"],
            "village_name": (cert.get("metadata") or {}).get("village_name", ""),
            "resolution_tier": cert["full_loop_escalation"]["resolution_tier"],
            "cause": cert["full_loop_escalation"]["diagnosis"]["cause"],
            "verified": ok,
            "verifier_messages": msgs,
        }
        exported.append(rec)
        print(f"  [CERT VALID] {filename} -> {rec['resolution_tier']} ({rec['cause']})")
        return rec

    # Cache loaded snapshots & diagnosis aux
    snaps_needed = {
        "u00": load_uiseong_andong_snapshot("2025-03-24T15:00:00+00:00", source="fire_discs", tau_load=600),
        "u12": load_uiseong_andong_snapshot("2025-03-25T03:00:00+00:00", source="fire_discs", tau_load=600),
        "u14": load_uiseong_andong_snapshot("2025-03-25T05:00:00+00:00", source="fire_discs", tau_load=600),
        "u18": load_uiseong_andong_snapshot("2025-03-25T09:00:00+00:00", source="choi_raster", tau_load=600),
        "c0800": load_camp_fire_snapshot("08:00", tau_load=600),
        "c0830": load_camp_fire_snapshot("08:30", tau_load=600),
        "c0900": load_camp_fire_snapshot("09:00", tau_load=600),
    }

    # --- 1 & 2 & 3: TIER_2_POLICE (Congestion-Only unlocks) ---
    for tag, skey, stress in [
        ("camp_0800_tier2_police", "c0800", "severe"),
        ("camp_0830_tier2_police", "c0830", "severe"),
        ("uiseong_1400_tier2_police", "u14", "severe"),
    ]:
        snap = snaps_needed[skey]
        rep, aux = diagnose_snapshot(snap, stress_level=stress, k_max=2, max_hold_s=3600)
        g_cong = aux["snap_cong"].graph
        D_free = aux["congestion_result"].D_free
        pol_corrs = aux["police_corridors"]
        adm_pids = [pid for pid, p in pol_corrs.items() if p.admissible]
        for v in rep.villages_by_cause(CAUSE_CONGESTION_ONLY, include_burning_t0=False):
            diag = rep.villages[v]
            # Try witness_police_corridors (all admissible on route) -> prune to minimal subset unlocking v!
            cand_pids = [p for p in diag.witness_police_corridors if p in adm_pids]
            if not cand_pids:
                continue
            g_p = apply_police_contraflow(g_cong, D_free, pol_corrs, cand_pids)
            stask = RoundTripTask(snap.task.depot, [v], snap.task.tau_load, 0, snap.task.shelters)
            if not eval_round_trip_all_villages(g_p, stask)[v]:
                continue
            # Prune unnecessary police corridors
            min_pids = list(cand_pids)
            for p in list(min_pids):
                sub = [x for x in min_pids if x != p]
                if sub and eval_round_trip_all_villages(apply_police_contraflow(g_cong, D_free, pol_corrs, sub), stask)[v]:
                    min_pids = sub
            cert = build_full_loop_certificate(
                g_cong, D_free, snap.task, v,
                resolution_tier="TIER_2_POLICE",
                diagnosis_block={
                    "cause": CAUSE_CONGESTION_ONLY,
                    "sub_reason": diag.sub_reason,
                    "feasible_on_g_cong": False,
                    "feasible_on_g_free": True,
                },
                police_corridors=pol_corrs,
                active_police_pids=min_pids,
                include_abort_safety=True,
                event=snap.event,
                snapshot=snap.snapshot_id,
                metadata={
                    "village_name": snap.village_meta[v].name,
                    "stress_level": stress,
                    "police_corridor_names": [pol_corrs[p].name for p in min_pids],
                },
            )
            _save_and_verify(f"full_loop__{tag}__v{v}.json", cert, check_min=False)
            break

    # --- 4 & 5: JOINT_TIER_1_2 (Cross-Agency Forest Hold + Police Contraflow Synergy) ---
    joint_exported = 0
    for tag, skey, stress, filt in [
        ("uiseong_1200_joint_t1_t2", "u12", "severe", True),
        ("uiseong_0000_joint_t1_t2", "u00", "severe", True),
        ("camp_0830_joint_t1_t2", "c0830", "severe", True),
        ("camp_0800_joint_t1_t2_prepos", "c0800", "severe", False),
    ]:
        if joint_exported >= 2 and skey == "c0800":
            continue
        snap = snaps_needed[skey]
        rep, aux = diagnose_snapshot(snap, stress_level=stress, k_max=2, max_hold_s=3600, crew_reachability_filter=filt)
        g_cong_base = aux["snap_cong"].graph
        gc_free = aux["gc_free"]
        g_cong = g_cong_base.with_corridors(gc_free.corridor_of_edge, gc_free.corridors)
        D_free = aux["congestion_result"].D_free
        pol_corrs = aux["police_corridors"]
        adm_pids = [pid for pid, p in pol_corrs.items() if p.admissible]
        for v in rep.villages_by_cause(CAUSE_JOINT_FIRE_AND_CONGESTION, include_burning_t0=False):
            diag = rep.villages[v]
            if not diag.witness_forest_holds_s:
                continue
            cand_pids = [p for p in diag.witness_police_corridors if p in adm_pids]
            if not cand_pids:
                # Fallback: test all admissible police corridors
                cand_pids = adm_pids[:2]
            if not cand_pids:
                continue
            # Verify joint succeeds with exact minimal forest holds under cand_pids, AND neither alone succeeds!
            g_pol_v = apply_police_contraflow(g_cong, D_free, pol_corrs, cand_pids)
            stask = RoundTripTask(snap.task.depot, [v], snap.task.tau_load, 0, snap.task.shelters)
            if eval_round_trip_all_villages(g_pol_v, stask)[v]:
                continue  # Police alone worked
            hg_pv = solve_p3_parametric(g_pol_v, stask, k=2)
            best_holds = None
            for S, pts in hg_pv.pareto_unlock_by_village[v].items():
                if S and len(S) <= 2 and pts and all(0 < int(d) <= 3600 for d in pts[0]):
                    h_cand = {int(S[i]): int(pts[0][i]) for i in range(len(S))}
                    # Check Forest alone on g_cong fails!
                    if not eval_round_trip_all_villages(g_cong.apply_defense(h_cand), stask)[v]:
                        best_holds = h_cand
                        break
            if best_holds is None:
                continue
            # Prune unnecessary police corridors while preserving joint unlock
            min_pids = list(cand_pids)
            for p in list(min_pids):
                sub = [x for x in min_pids if x != p]
                if sub:
                    g_sub = apply_police_contraflow(g_cong, D_free, pol_corrs, sub)
                    if eval_round_trip_all_villages(g_sub.apply_defense(best_holds), stask)[v]:
                        min_pids = sub
            # Re-verify exact 1-second minimality of best_holds under min_pids
            g_pol_min = apply_police_contraflow(g_cong, D_free, pol_corrs, min_pids)
            is_min = True
            for cid, d in best_holds.items():
                red = dict(best_holds)
                if d == 1:
                    del red[cid]
                else:
                    red[cid] = d - 1
                if eval_round_trip_all_villages(g_pol_min.apply_defense(red), stask)[v]:
                    is_min = False
                    break
            cert = build_full_loop_certificate(
                g_cong, D_free, snap.task, v,
                resolution_tier="JOINT_TIER_1_2",
                diagnosis_block={
                    "cause": CAUSE_JOINT_FIRE_AND_CONGESTION,
                    "sub_reason": diag.sub_reason,
                    "feasible_on_g_cong": False,
                    "feasible_on_g_free": False,
                    "verify_single_agency_infeasible": True,
                },
                corridor_holds=best_holds,
                police_corridors=pol_corrs,
                active_police_pids=min_pids,
                is_exact_minimal_delta=is_min,
                include_abort_safety=True,
                event=snap.event,
                snapshot=snap.snapshot_id,
                metadata={
                    "village_name": snap.village_meta[v].name,
                    "stress_level": stress,
                    "forest_corridor_names": [g_cong.corridors[c].name for c in sorted(best_holds)],
                    "police_corridor_names": [pol_corrs[p].name for p in min_pids],
                },
            )
            _save_and_verify(f"full_loop__{tag}__v{v}.json", cert, check_min=is_min)
            joint_exported += 1
            break

    # --- 6 & 7: TIER_3_HELICOPTER (Flyable NVG 20 m/s on Uiseong 00:00 + Daytime 25 m/s on Camp 08:00) ---
    for tag, skey, w_ceil, nvg in [
        ("uiseong_0000_tier3_heli_nvg20", "u00", 20.0, True),
        ("camp_0800_tier3_heli_day25", "c0800", 25.0, False),
    ]:
        snap = snaps_needed[skey]
        rep, aux = diagnose_snapshot(snap, stress_level="severe", k_max=2, max_hold_s=3600)
        unh = rep.villages_by_cause(CAUSE_UNHOLDABLE_CUTOFF, include_burning_t0=True)
        g_cong = aux["snap_cong"].graph
        D_free = aux["congestion_result"].D_free
        t3 = evaluate_snapshot_tier3(snap, g_cong, unh, wind_ceiling_ms=w_ceil, nvg_enabled=nvg, H_heli=2)
        if t3["helicopter"].sorties:
            sw = t3["helicopter"].sorties[0]
            v = sw.village
            coords_sub = {
                nd: (snap.village_meta[nd].lonlat if nd in snap.village_meta else snap.shelter_meta[nd].lonlat)
                for nd in {sw.start_node, sw.village, sw.shelter}
            }
            nfa_sub = {
                nd: (snap.village_meta[nd].fire_arrival_s if nd in snap.village_meta else snap.shelter_meta[nd].fire_arrival_s)
                for nd in {sw.start_node, sw.village, sw.shelter}
            }
            cert = build_full_loop_certificate(
                g_cong, D_free, snap.task, v,
                resolution_tier="TIER_3_HELICOPTER",
                diagnosis_block={
                    "cause": CAUSE_UNHOLDABLE_CUTOFF,
                    "sub_reason": rep.villages[v].sub_reason,
                    "feasible_on_g_cong": False,
                    "feasible_on_g_free": False,
                },
                tier3_aviation={
                    "gate": t3["aviation_gate"].to_dict(),
                    "use_geodetic": True,
                    "cruise_speed_kmh": 180.0,
                    "heli_capacity": 6,
                    "load_dwell_s": 480,
                    "unload_dwell_s": 300,
                    "sortie_witness": sw.to_dict(),
                },
                node_coords=coords_sub,
                node_fire_arrival_s=nfa_sub,
                event=snap.event,
                snapshot=snap.snapshot_id,
                metadata={
                    "village_name": snap.village_meta[v].name,
                    "shelter_name": snap.shelter_meta[sw.shelter].name,
                    "wind_ceiling_ms": w_ceil,
                    "nvg_enabled": nvg,
                },
            )
            _save_and_verify(f"full_loop__{tag}__v{v}.json", cert, check_min=False)

    # --- 8 & 9: TIER_3_LOCAL_TRA (Grounded High-Wind -> Certified Local TRA <= 2 km) ---
    for tag, skey in [
        ("uiseong_1800_grounded_tra", "u18"),
        ("camp_0900_grounded_tra", "c0900"),
    ]:
        snap = snaps_needed[skey]
        rep, aux = diagnose_snapshot(snap, stress_level="severe", k_max=2, max_hold_s=3600)
        unh = rep.villages_by_cause(CAUSE_UNHOLDABLE_CUTOFF, include_burning_t0=True)
        g_cong = aux["snap_cong"].graph
        D_free = aux["congestion_result"].D_free
        t3 = evaluate_snapshot_tier3(snap, g_cong, unh, wind_ceiling_ms=20.0, nvg_enabled=False, H_heli=2)
        node_fa_all = t3["node_fire_arrivals"]
        # Prefer designated shelter/school TRA if available, else walk to wide arterial junction
        tra_ok_list = [
            r for r in t3["tra_results"].values()
            if r.status == TRA_CERTIFIED
        ]
        tra_ok_list.sort(key=lambda r: (0 if r.tra_type == "designated_shelter_or_school" else 1, 0 if r.mode == "walk" else 1, r.travel_time_s or 999999, r.village))
        if tra_ok_list:
            r_tra = tra_ok_list[0]
            v = r_tra.village
            ball = _local_ball_nodes(g_cong, v, 2600.0) | {v, r_tra.tra_node}
            nfa_sub = {u: node_fa_all[u] for u in ball if node_fa_all[u] is not None}
            cand_in_ball = sorted(u for u in ball if u in t3["tra_candidates"])
            cert = build_full_loop_certificate(
                g_cong, D_free, snap.task, v,
                resolution_tier="TIER_3_LOCAL_TRA",
                diagnosis_block={
                    "cause": CAUSE_UNHOLDABLE_CUTOFF,
                    "sub_reason": rep.villages[v].sub_reason,
                    "feasible_on_g_cong": False,
                    "feasible_on_g_free": False,
                },
                tier3_aviation={"gate": t3["aviation_gate"].to_dict()},
                tier3_tra={
                    **r_tra.to_dict(),
                    "max_radius_m": 2000.0,
                    "walk_speed_ms": 1.2,
                    "candidate_tra_nodes": cand_in_ball,
                },
                node_fire_arrival_s=nfa_sub,
                event=snap.event,
                snapshot=snap.snapshot_id,
                metadata={
                    "village_name": snap.village_meta[v].name,
                    "tra_name": r_tra.tra_name,
                    "tra_type": r_tra.tra_type,
                },
            )
            _save_and_verify(f"full_loop__{tag}__v{v}.json", cert, check_min=False)

    # --- 10 & 11: PRE_FIRE_EVAC_REQUIRED (Honest Mathematical Impossibility Proofs) ---
    for tag, skey in [
        ("uiseong_1200_prefire_evac", "u12"),
        ("camp_0830_prefire_evac", "c0830"),
    ]:
        snap = snaps_needed[skey]
        rep, aux = diagnose_snapshot(snap, stress_level="severe", k_max=2, max_hold_s=3600)
        unh = rep.villages_by_cause(CAUSE_UNHOLDABLE_CUTOFF, include_burning_t0=True)
        g_cong = aux["snap_cong"].graph
        D_free = aux["congestion_result"].D_free
        t3 = evaluate_snapshot_tier3(snap, g_cong, unh, wind_ceiling_ms=20.0, nvg_enabled=False, H_heli=2)
        node_fa_all = t3["node_fire_arrivals"]
        # Pick an active (non-burning at t=0!) PRE_FIRE_EVAC_REQUIRED village for the sharpest proof
        pf_list = [
            r for r in t3["tra_results"].values()
            if r.status == PRE_FIRE_EVAC_REQUIRED and node_fa_all[r.village] != 0
        ]
        if not pf_list:
            pf_list = [r for r in t3["tra_results"].values() if r.status == PRE_FIRE_EVAC_REQUIRED]
        if pf_list:
            pf_list.sort(key=lambda r: (0 if r.reason == "FIRE_BLOCKS_ALL_LOCAL_TRA_ROUTES" else 1, r.village))
            r_pf = pf_list[0]
            v = r_pf.village
            ball = _local_ball_nodes(g_cong, v, 2600.0) | {v}
            nfa_sub = {u: node_fa_all[u] for u in ball if node_fa_all[u] is not None}
            cand_in_ball = sorted(u for u in ball if u in t3["tra_candidates"])
            cert = build_full_loop_certificate(
                g_cong, D_free, snap.task, v,
                resolution_tier="PRE_FIRE_EVAC_REQUIRED",
                diagnosis_block={
                    "cause": CAUSE_UNHOLDABLE_CUTOFF,
                    "sub_reason": rep.villages[v].sub_reason,
                    "feasible_on_g_cong": False,
                    "feasible_on_g_free": False,
                },
                tier3_aviation={"gate": t3["aviation_gate"].to_dict()},
                tier3_tra={
                    **r_pf.to_dict(),
                    "max_radius_m": 2000.0,
                    "walk_speed_ms": 1.2,
                    "candidate_tra_nodes": cand_in_ball,
                },
                node_fire_arrival_s=nfa_sub,
                event=snap.event,
                snapshot=snap.snapshot_id,
                metadata={
                    "village_name": snap.village_meta[v].name,
                    "village_fire_arrival_s": snap.village_meta[v].fire_arrival_s,
                },
            )
            _save_and_verify(f"full_loop__{tag}__v{v}.json", cert, check_min=False)

    return exported


def main() -> int:
    t0 = time.perf_counter()
    print("=== Sprint 7 Full-Loop Benchmark across all 12 real snapshots ===")
    workers = min(4, os.cpu_count() or 2)
    print(f"Running 12 snapshots across {workers} worker processes...")

    results_list: list[dict] = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_run_one_snapshot_worker, SNAPSHOT_SPECS):
            sid = res["snapshot_id"]
            d_sev = res["diagnosis_by_stress"]["severe"]["counts_all_threatened"]
            t_sev = res["traffic_bakeoff_by_stress"]["severe"]["policies"]
            syn = res["traffic_bakeoff_by_stress"]["severe"]["cross_agency_synergy"]
            t3s = res["tier3_default_20ms_vfr"]["summary"]
            print(
                f"  Done {sid:42s} ({res['total_snapshot_wall_s']:5.1f}s) | "
                f"Diag(4x)={d_sev} | "
                f"Pickups(Base/For/Pol/Jnt/HPOL)=({t_sev['unmitigated']['certified_pickups']}/"
                f"{t_sev['forest_only']['certified_pickups']}/{t_sev['police_only']['certified_pickups']}/"
                f"{t_sev['joint_3agency']['certified_pickups']}/{t_sev['naive_h_pol']['certified_pickups']}) "
                f"Syn={syn['has_strict_synergy']} | "
                f"T3(20m/s)={t3s['aviation_status']} TRA={t3s['tra_certified_villages']} PreFire={t3s['pre_fire_evac_required_villages']}"
            )
            results_list.append(res)

    results_dir = ROOT / "results"
    results_dir.mkdir(parents=True, exist_ok=True)

    # Save Output 1: results/part7_diagnosis_and_traffic.json
    p7_diag_traffic = {
        "benchmark": "part7_diagnosis_and_traffic",
        "stress_levels": STRESS_LEVELS,
        "fleet_config": {"F": 2, "C_van": 8, "tau_load": 600, "K_forest": 2, "M_police": 2, "crew_reachability_filter": True},
        "total_real_police_monotonicity_checks": sum(r["real_police_monotonicity"]["checks"] for r in results_list),
        "total_real_police_monotonicity_violations": (
            sum(r["real_police_monotonicity"]["violations"] for r in results_list)
            + sum(r["traffic_bakeoff_by_stress"]["severe"]["monotonicity_violations"] for r in results_list)
            + sum(r["traffic_bakeoff_by_stress"]["gridlock"]["monotonicity_violations"] for r in results_list)
        ),
        "snapshots": [
            {
                "snapshot_id": r["snapshot_id"],
                "event": r["event"],
                "issue_label": r["issue_label"],
                "weather": r["weather"],
                "diagnosis_by_stress": r["diagnosis_by_stress"],
                "traffic_bakeoff_by_stress": r["traffic_bakeoff_by_stress"],
                "traffic_equity_severe": r["traffic_equity_severe"],
                "real_police_monotonicity": r["real_police_monotonicity"],
                "wall_s": r["total_snapshot_wall_s"],
            }
            for r in results_list
        ],
    }
    (results_dir / "part7_diagnosis_and_traffic.json").write_text(
        json.dumps(p7_diag_traffic, indent=2), encoding="utf-8"
    )

    # Export & verify full-loop certificates
    print("\n=== Exporting & Independently Verifying Full-Loop Certificates ===")
    certs_exported = _export_full_loop_certificates(results_dir / "certificates")

    # Save Output 2: results/part7_aerial_and_tra.json
    p7_aerial_tra = {
        "benchmark": "part7_aerial_and_tra",
        "wind_ceiling_sweep_ms": list(WIND_CEILING_SWEEP_MS),
        "helicopter_params": {
            "capacity": 6, "cruise_speed_kmh": 180.0, "load_dwell_s": 480,
            "unload_dwell_s": 300, "lz_margin_s": 300,
        },
        "tra_params": {"max_radius_m": 2000.0, "walk_speed_ms": 1.2, "allow_local_shuttle": True},
        "certificates_exported": certs_exported,
        "snapshots": [
            {
                "snapshot_id": r["snapshot_id"],
                "event": r["event"],
                "issue_label": r["issue_label"],
                "weather": r["weather"],
                "tier3_default_20ms_vfr": r["tier3_default_20ms_vfr"],
                "tier3_sensitivity": r["tier3_sensitivity"],
                "coverage_funnel": r["coverage_funnel"],
            }
            for r in results_list
        ],
    }
    (results_dir / "part7_aerial_and_tra.json").write_text(
        json.dumps(p7_aerial_tra, indent=2), encoding="utf-8"
    )

    print(f"\nCompleted Sprint 7 benchmark in {time.perf_counter() - t0:.1f}s.")
    print(f"Exported & verified {len(certs_exported)} full-loop certificates.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
