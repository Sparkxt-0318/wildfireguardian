"""Experiment I, Part 1: Exhaustive Real-Event Certificate Corpus Generation & Verification.

Generates and independently verifies a standalone JSON certificate (`wfg-coupled-defense-cert-v1`)
for EVERY threatened village-snapshot across all 12 real-event snapshots (Uiseong-Andong 8 +
Camp Fire 4) under `G3r_1000m + P3(k=2) + Exact MILP + Abort-Safe PNR` at `severe (4x)` congestion.

Every single certificate is serialized to full standalone JSON, parsed fresh, and independently
verified by the zero-solver-import `verify_coupled_certificate.py` with `check_minimality=True`.

Outputs:
- results/cert_corpus/{snapshot_id}.certs.jsonl.xz   (all ~1,244 standalone JSON certificates)
- results/cert_corpus/samples/*.json                 (raw sample JSONs covering every tier/cause/phase)
- results/cert_corpus/MANIFEST.json                  (corpus index & checksums)
- results/exp1_exhaustive_certs.json                 (complete metrics, timing & byte-size stats)
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import lzma
import math
import os
import resource
import statistics
import sys
import time
import tracemalloc
from pathlib import Path

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.abort_safety import EscapeOracle, analyze_trip_abort_safety
from src.certificate import build_full_loop_certificate, serialize_graph_for_certificate
from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.diagnosis import (
    CAUSE_CONGESTION_ONLY,
    CAUSE_FIRE_HOLDABLE,
    CAUSE_JOINT_FIRE_AND_CONGESTION,
    CAUSE_UNHOLDABLE_CUTOFF,
    OPEN_TIER0,
    diagnose_snapshot,
)
from src.fleet import CREW_REACH_BUFFER_S, compute_crew_reachability
from src.model import RoundTripTask
from src.solvers import eval_round_trip_all_villages, solve_p3_parametric
from src.traffic_contraflow import (
    apply_police_contraflow,
    police_restored_edge_time,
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

CORPUS_DIR = ROOT / "results" / "cert_corpus"
SAMPLES_DIR = CORPUS_DIR / "samples"


def _load_spec(spec: tuple[str, str, str]):
    kind, arg1, arg2 = spec
    if kind == "uiseong":
        return load_uiseong_andong_snapshot(arg1, source=arg2, tau_load=600)
    return load_camp_fire_snapshot(arg1, tau_load=600)


def _quantile(vals: list[float], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil(q * len(s))) - 1))
    return float(s[idx])


def _pid_has_restoration(g_cong, D_free, pol_corrs, pid: int, factor: float) -> bool:
    pinfo = pol_corrs.get(pid)
    if pinfo is None:
        return False
    return any(
        police_restored_edge_time(D_free[e], g_cong.D[e], factor=factor) < g_cong.D[e]
        for e in pinfo.edges
    )


def _prune_police_pids_for_village(
    g_cong,
    D_free,
    pol_corrs,
    single_task: RoundTripTask,
    village: int,
    cand_pids: list[int],
    factor: float,
) -> list[int] | None:
    """Return a minimal unlocking subset of `cand_pids` at `factor`, or None if `cand_pids` fails."""
    active = [p for p in cand_pids if _pid_has_restoration(g_cong, D_free, pol_corrs, p, factor)]
    if not active:
        return None
    g_p = apply_police_contraflow(g_cong, D_free, pol_corrs, active, factor=factor)
    if not eval_round_trip_all_villages(g_p, single_task)[village]:
        return None
    # Greedily prune redundant corridors (keep only strictly necessary corridors)
    for pid in list(active):
        if len(active) <= 1:
            break
        trial = [p for p in active if p != pid]
        g_t = apply_police_contraflow(g_cong, D_free, pol_corrs, trial, factor=factor)
        if eval_round_trip_all_villages(g_t, single_task)[village]:
            active = trial
    return sorted(active)


def _find_minimal_joint_plan(
    gc_cong_free_corr,
    D_free,
    pol_corrs,
    single_task: RoundTripTask,
    village: int,
    adm_forest_cids: set[int],
    cand_pids: list[int],
    adm_pids: list[int],
    *,
    k_max: int = 2,
    max_hold_s: int = 3600,
) -> tuple[list[int], float, dict[int, int]] | None:
    """Find minimal `(active_pids, factor, exact_1s_minimal_holds)` where neither Forest holds alone
    nor Police alone unlocks `village`, while combining them unlocks `village` with exact 1s minimality."""
    for factor in (1.2, 1.0):
        for seed_pids in (cand_pids, adm_pids):
            valid_seed = [p for p in seed_pids if _pid_has_restoration(gc_cong_free_corr, D_free, pol_corrs, p, factor)]
            if not valid_seed:
                continue
            g_pol = apply_police_contraflow(gc_cong_free_corr, D_free, pol_corrs, valid_seed, factor=factor)
            g_pol_c = g_pol.with_corridors(gc_cong_free_corr.corridor_of_edge, gc_cong_free_corr.corridors)
            # If police alone already unlocks, cannot be a joint plan at this factor/seed
            if eval_round_trip_all_villages(g_pol_c, single_task)[village]:
                continue
            hg = solve_p3_parametric(g_pol_c, single_task, k=k_max, max_delta=max_hold_s)
            pmap = hg.pareto_unlock_by_village.get(village, {})
            best_key = None
            best_holds = None
            for S, pts in pmap.items():
                if not S or len(S) > k_max:
                    continue
                if not all(c in adm_forest_cids for c in S):
                    continue
                for pt in pts:
                    if all(0 < int(d) <= max_hold_s for d in pt):
                        holds_cand = {int(S[i]): int(pt[i]) for i in range(len(S))}
                        # Confirm Forest holds alone on g_cong do NOT unlock
                        if eval_round_trip_all_villages(gc_cong_free_corr.apply_defense(holds_cand), single_task)[village]:
                            continue
                        key = (len(S), sum(int(d) for d in pt), S, pt)
                        if best_key is None or key < best_key:
                            best_key = key
                            best_holds = holds_cand
            if best_holds is None:
                continue
            # Prune redundant police corridors while preserving unlock under best_holds
            active = list(valid_seed)
            for pid in list(active):
                if len(active) <= 1:
                    break
                trial = [p for p in active if p != pid]
                g_t = apply_police_contraflow(gc_cong_free_corr, D_free, pol_corrs, trial, factor=factor)
                g_tc = g_t.with_corridors(gc_cong_free_corr.corridor_of_edge, gc_cong_free_corr.corridors)
                if eval_round_trip_all_villages(g_tc.apply_defense(best_holds), single_task)[village]:
                    active = trial
            # Re-solve exact 1-second minimal holds on pruned police set!
            g_fin = apply_police_contraflow(gc_cong_free_corr, D_free, pol_corrs, active, factor=factor)
            g_fin_c = g_fin.with_corridors(gc_cong_free_corr.corridor_of_edge, gc_cong_free_corr.corridors)
            hg_fin = solve_p3_parametric(g_fin_c, single_task, k=k_max, max_delta=max_hold_s)
            pmap_fin = hg_fin.pareto_unlock_by_village.get(village, {})
            best_key2 = None
            best_holds2 = None
            for S, pts in pmap_fin.items():
                if not S or len(S) > k_max or not all(c in adm_forest_cids for c in S):
                    continue
                for pt in pts:
                    if all(0 < int(d) <= max_hold_s for d in pt):
                        hc = {int(S[i]): int(pt[i]) for i in range(len(S))}
                        if eval_round_trip_all_villages(gc_cong_free_corr.apply_defense(hc), single_task)[village]:
                            continue
                        key = (len(S), sum(int(d) for d in pt), S, pt)
                        if best_key2 is None or key < best_key2:
                            best_key2 = key
                            best_holds2 = hc
            if best_holds2 is not None:
                return sorted(active), factor, best_holds2
    return None


def _run_snapshot_exhaustive_certs(spec: tuple[str, str, str]) -> dict:
    """Generate and independently verify a standalone JSON certificate for every threatened village
    in one real-event snapshot under severe (4x) congestion."""
    t_wall0 = time.perf_counter()
    verify_tracemalloc_peak_mb = 0.0

    snap = _load_spec(spec)
    sid = snap.snapshot_id
    rep, aux = diagnose_snapshot(
        snap,
        stress_level="severe",
        k_max=2,
        max_hold_s=3600,
        crew_reachability_filter=True,
    )

    gc_cong = aux["gc_cong"]
    gc_free = aux["gc_free"]
    cong_res = aux["congestion_result"]
    D_free = cong_res.D_free
    pol_corrs = aux["police_corridors"]
    task = snap.task

    # Also keep a view of gc_cong carrying gc_free's corridor partition (for Joint Tier 1+2 and upper-bound proofs)
    gc_cong_free_corr = gc_cong.with_corridors(gc_free.corridor_of_edge, gc_free.corridors)

    # Precompute snapshot-wide structures once (reused ONLY for cert construction, NEVER passed to verifier!)
    base_gdict_cong = serialize_graph_for_certificate(gc_cong, corridor_ids=[])
    base_gdict_cong["D_free"] = [int(x) for x in D_free]
    base_gdict_free_corr = serialize_graph_for_certificate(gc_cong_free_corr, corridor_ids=[])
    base_gdict_free_corr["D_free"] = [int(x) for x in D_free]

    rt_cong_all = eval_round_trip_all_villages(gc_cong, task)
    oracle_cong = EscapeOracle(gc_cong, set(task.shelters))
    adm_pids = sorted(pid for pid, p in pol_corrs.items() if p.admissible)

    # Crew-reachable corridors on gc_free (and on g_pol_all) for joint plans & upper-bound infeasibility proofs
    cr_free = compute_crew_reachability(gc_free, snap.staging_depots, buffer_s=CREW_REACH_BUFFER_S)
    adm_forest_free = {c for c, info in cr_free.items() if info["reachable_with_buffer"]}
    adm_forest_free_sorted = sorted(adm_forest_free)
    g_free_all_adm_held = gc_free.apply_defense({c: 3600 for c in adm_forest_free_sorted}) if adm_forest_free_sorted else gc_free
    rt_free_all_adm_held = eval_round_trip_all_villages(g_free_all_adm_held, task)

    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    corpus_path = CORPUS_DIR / f"{sid}.certs.jsonl.xz"

    records: list[dict] = []
    tier_counts: dict[str, int] = {}
    cause_counts: dict[str, int] = {}
    sub_reason_counts: dict[str, int] = {}
    pnr_phase_counts: dict[str, int] = {}
    verify_times_s: list[float] = []
    raw_sizes_bytes: list[int] = []
    n_passed = 0
    n_failed = 0
    failures: list[dict] = []
    n_minimality_verified = 0
    n_single_agency_infeas_verified = 0
    n_upper_bound_infeas_verified = 0
    n_pnr_verified = 0
    saved_sample_keys: set[str] = set()
    sample_files: list[dict] = []

    with lzma.open(corpus_path, "wt", encoding="utf-8", preset=3) as xz_fh:
        for v in rep.threatened_villages:
            d = rep.villages[v]
            shelters_v = list(
                task.village_shelters[v]
                if (task.village_shelters is not None and v in task.village_shelters)
                else task.shelters
            )
            single_task = RoundTripTask(
                depot=task.depot,
                villages=[v],
                tau_load=task.tau_load,
                depot_ready_t=task.depot_ready_t,
                shelters=shelters_v,
            )

            diag_block = {
                "cause": d.cause,
                "sub_reason": d.sub_reason,
                "feasible_on_g_cong": bool(d.feasible_cong),
                "feasible_on_g_free": bool(d.feasible_free),
            }

            g_for_cert = gc_cong
            pre_gdict = base_gdict_cong
            holds: dict[int, int] = {}
            act_pids: list[int] = []
            pol_factor = 1.2
            is_min_delta = False
            inc_abort = False
            ground_infeas = None
            extra_cids: list[int] = []
            extra_pids: list[int] = []

            if d.cause == OPEN_TIER0:
                res_tier = "TIER_0_BASELINE"
                inc_abort = True
            elif d.cause == CAUSE_FIRE_HOLDABLE:
                res_tier = "TIER_1_FOREST"
                holds = dict(d.witness_forest_holds_s)
                is_min_delta = True
                inc_abort = True
            elif d.cause == CAUSE_CONGESTION_ONLY:
                pruned = _prune_police_pids_for_village(
                    gc_cong, D_free, pol_corrs, single_task, v,
                    list(d.witness_police_corridors), 1.2,
                )
                chosen_factor = 1.2
                if pruned is None:
                    pruned = _prune_police_pids_for_village(
                        gc_cong, D_free, pol_corrs, single_task, v, adm_pids, 1.2,
                    )
                if pruned is None:
                    chosen_factor = 1.0
                    pruned = _prune_police_pids_for_village(
                        gc_cong, D_free, pol_corrs, single_task, v,
                        list(d.witness_police_corridors), 1.0,
                    )
                if pruned is None:
                    pruned = _prune_police_pids_for_village(
                        gc_cong, D_free, pol_corrs, single_task, v, adm_pids, 1.0,
                    )
                if pruned is not None:
                    res_tier = "TIER_2_POLICE"
                    act_pids = pruned
                    pol_factor = chosen_factor
                    inc_abort = True
                else:
                    res_tier = "GROUND_INFEASIBLE_TIERS_0_2"
                    ground_infeas = {
                        "sub_reason": "POLICE_BUFFER_EXCEEDED_ON_CONGESTED_ROUTE",
                        "admissible_police_corridors": adm_pids,
                    }
                    extra_pids = list(adm_pids)
            elif d.cause == CAUSE_JOINT_FIRE_AND_CONGESTION:
                g_for_cert = gc_cong_free_corr
                pre_gdict = base_gdict_free_corr
                jplan = _find_minimal_joint_plan(
                    gc_cong_free_corr, D_free, pol_corrs, single_task, v,
                    adm_forest_free, list(d.witness_police_corridors), adm_pids,
                    k_max=2, max_hold_s=3600,
                )
                if jplan is not None:
                    act_pids, pol_factor, holds = jplan
                    res_tier = "JOINT_TIER_1_2"
                    is_min_delta = True
                    inc_abort = True
                    diag_block["verify_single_agency_infeasible"] = True
                else:
                    # Fallback if admissible police corridors could not support joint unlock
                    res_tier = "GROUND_INFEASIBLE_TIERS_0_2"
                    ground_infeas = {
                        "sub_reason": "POLICE_BUFFER_EXCEEDED_ON_CONGESTED_ROUTE",
                        "admissible_police_corridors": adm_pids,
                    }
                    extra_pids = list(adm_pids)
            else:
                # CAUSE_UNHOLDABLE_CUTOFF -> exact ground Tiers 0-2 infeasibility proof
                res_tier = "GROUND_INFEASIBLE_TIERS_0_2"
                g_for_cert = gc_cong_free_corr
                pre_gdict = base_gdict_free_corr
                ground_infeas = {"sub_reason": d.sub_reason}
                if d.sub_reason in ("CREW_UNREACHABLE_BEFORE_FIRE", "EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET"):
                    if adm_forest_free_sorted and not rt_free_all_adm_held.get(v):
                        ground_infeas["upper_bound_infeasible_holds"] = {
                            str(c): 3600 for c in adm_forest_free_sorted
                        }
                        extra_cids = list(adm_forest_free_sorted)

            cert = build_full_loop_certificate(
                g_for_cert,
                D_free,
                task,
                v,
                resolution_tier=res_tier,
                diagnosis_block=diag_block,
                corridor_holds=holds or None,
                police_corridors=pol_corrs,
                active_police_pids=act_pids or None,
                police_factor=pol_factor,
                ground_infeasibility=ground_infeas,
                extra_corridor_ids=extra_cids or None,
                extra_police_pids=extra_pids or None,
                event=snap.event,
                snapshot=sid,
                is_exact_minimal_delta=is_min_delta,
                include_abort_safety=inc_abort,
                include_length_m=False,
                precomputed_base_gdict=pre_gdict,
                precomputed_base_ivs=rt_cong_all[v],
                precomputed_oracle_base=oracle_cong,
                metadata={
                    "experiment": "exp1_exhaustive_certs",
                    "stress_level": "severe_4x",
                    "corridor_abstraction": "G3r_1000m",
                    "village_name": d.village_name,
                    "demand_residents": int(snap.village_meta[v].demand_residents),
                    "fire_arrival_s": snap.village_meta[v].fire_arrival_s,
                },
            )

            raw_json = json.dumps(cert, separators=(",", ":"), ensure_ascii=False)
            raw_bytes = raw_json.encode("utf-8")
            raw_size = len(raw_bytes)
            sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
            xz_fh.write(raw_json + "\n")

            # Parse fresh & verify independently with zero-solver-import verifier! (No tracemalloc overhead on timing)
            cert_fresh = json.loads(raw_json)
            t_v0 = time.perf_counter()
            ok, msgs = VCC.verify_certificate(cert_fresh, check_minimality=True)
            v_dt = time.perf_counter() - t_v0
            if verify_tracemalloc_peak_mb == 0.0:
                tracemalloc.start()
                VCC.verify_certificate(json.loads(raw_json), check_minimality=False)
                _, pk_b = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                verify_tracemalloc_peak_mb = round(pk_b / (1024 * 1024), 2)

            verify_times_s.append(v_dt)
            raw_sizes_bytes.append(raw_size)
            tier_counts[res_tier] = tier_counts.get(res_tier, 0) + 1
            cause_counts[d.cause] = cause_counts.get(d.cause, 0) + 1
            if ground_infeas is not None:
                sr = ground_infeas["sub_reason"]
                sub_reason_counts[sr] = sub_reason_counts.get(sr, 0) + 1
                if ground_infeas.get("upper_bound_infeasible_holds"):
                    n_upper_bound_infeas_verified += 1
            if is_min_delta and holds:
                n_minimality_verified += 1
            if diag_block.get("verify_single_agency_infeasible"):
                n_single_agency_infeas_verified += 1
            pnr_ph = None
            pnr_exp = None
            if cert.get("abort_safety") is not None:
                n_pnr_verified += 1
                pnr_ph = cert["abort_safety"]["pnr_phase"]
                pnr_exp = int(cert["abort_safety"]["entrapment_exposure_s"])
                pnr_phase_counts[pnr_ph] = pnr_phase_counts.get(pnr_ph, 0) + 1

            if ok:
                n_passed += 1
            else:
                n_failed += 1
                failures.append({
                    "snapshot_id": sid,
                    "village": v,
                    "village_name": d.village_name,
                    "cause": d.cause,
                    "resolution_tier": res_tier,
                    "messages": msgs,
                })

            # Save representative raw sample JSONs (at most 1 per distinct (event, tier, sub/phase) archetype!)
            arch_key = (
                f"{snap.event}__{res_tier}__{ground_infeas['sub_reason']}"
                if ground_infeas is not None
                else f"{snap.event}__{res_tier}__{pnr_ph}"
            )
            if ok and arch_key not in saved_sample_keys and (
                res_tier in ("TIER_1_FOREST", "JOINT_TIER_1_2")
                or (sid in ("uiseong_fire_discs_20250325T0300Z_1200KST", "uiseong_fire_discs_20250325T0700Z_1600KST", "camp_20181108_0830PST"))
            ):
                saved_sample_keys.add(arch_key)
                sname = f"exp1__{sid}__{res_tier.lower()}__v{v}.json"
                spath = SAMPLES_DIR / sname
                spath.write_bytes(raw_bytes)
                sample_files.append({
                    "file": str(spath.relative_to(ROOT)),
                    "snapshot_id": sid,
                    "village": v,
                    "village_name": d.village_name,
                    "cause": d.cause,
                    "resolution_tier": res_tier,
                    "pnr_phase": pnr_ph,
                    "sub_reason": ground_infeas["sub_reason"] if ground_infeas else d.sub_reason,
                    "raw_bytes": raw_size,
                    "sha256": sha256_hex,
                })

            records.append({
                "village": v,
                "village_name": d.village_name,
                "cause": d.cause,
                "sub_reason": ground_infeas["sub_reason"] if ground_infeas else d.sub_reason,
                "resolution_tier": res_tier,
                "police_factor": pol_factor if act_pids else None,
                "holds": {str(k): int(val) for k, val in sorted(holds.items())},
                "active_police_corridors": act_pids,
                "pnr_phase": pnr_ph,
                "pnr_entrapment_exposure_s": pnr_exp,
                "verified": ok,
                "verify_s": round(v_dt, 5),
                "raw_bytes": raw_size,
                "sha256": sha256_hex,
            })

    wall_s = time.perf_counter() - t_wall0
    # On macOS ru_maxrss is in bytes; on Linux in KiB
    rss_raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_rss_mb = rss_raw / (1024 * 1024) if sys.platform == "darwin" else rss_raw / 1024.0

    xz_bytes = corpus_path.stat().st_size
    return {
        "snapshot_id": sid,
        "event": snap.event,
        "issue_label": snap.issue_label,
        "n_threatened": len(rep.threatened_villages),
        "n_passed": n_passed,
        "n_failed": n_failed,
        "tier_counts": tier_counts,
        "cause_counts": cause_counts,
        "ground_infeas_sub_reasons": sub_reason_counts,
        "pnr_phase_counts": pnr_phase_counts,
        "n_minimality_verified": n_minimality_verified,
        "n_single_agency_infeas_verified": n_single_agency_infeas_verified,
        "n_upper_bound_infeas_verified": n_upper_bound_infeas_verified,
        "n_pnr_verified": n_pnr_verified,
        "corpus_file": str(corpus_path.relative_to(ROOT)),
        "corpus_xz_bytes": xz_bytes,
        "raw_total_bytes": sum(raw_sizes_bytes),
        "verify_times_s": verify_times_s,
        "raw_sizes_bytes": raw_sizes_bytes,
        "verify_median_s": round(statistics.median(verify_times_s), 5) if verify_times_s else 0.0,
        "verify_p95_s": round(_quantile(verify_times_s, 0.95), 5),
        "verify_max_s": round(max(verify_times_s), 5) if verify_times_s else 0.0,
        "wall_s": round(wall_s, 3),
        "peak_mem_mb": round(peak_rss_mb, 2),
        "verify_tracemalloc_peak_mb": verify_tracemalloc_peak_mb,
        "failures": failures,
        "sample_files": sample_files,
        "records": records,
    }


def main() -> int:
    t0 = time.perf_counter()
    # Clean previous sample files if re-running cleanly
    if SAMPLES_DIR.exists():
        for old_f in SAMPLES_DIR.glob("exp1__*.json"):
            old_f.unlink()

    n_workers = min(12, os.cpu_count() or 4)
    print(f"[Exp I Part 1] Generating & verifying exhaustive real-event certificate corpus across 12 snapshots ({n_workers} workers)...", flush=True)
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        snap_results = list(pool.map(_run_snapshot_exhaustive_certs, SNAPSHOT_SPECS))

    all_vtimes: list[float] = []
    all_sizes: list[int] = []
    tot_certs = 0
    tot_pass = 0
    tot_fail = 0
    tot_xz_bytes = 0
    tot_raw_bytes = 0
    tot_tier: dict[str, int] = {}
    tot_cause: dict[str, int] = {}
    tot_sub: dict[str, int] = {}
    tot_pnr: dict[str, int] = {}
    tot_min_v = 0
    tot_single_v = 0
    tot_ub_v = 0
    tot_pnr_v = 0
    all_failures: list[dict] = []
    all_samples: list[dict] = []
    max_worker_mem_mb = 0.0

    manifest_entries = []
    compact_snaps = []
    for sr in snap_results:
        tot_certs += sr["n_threatened"]
        tot_pass += sr["n_passed"]
        tot_fail += sr["n_failed"]
        tot_xz_bytes += sr["corpus_xz_bytes"]
        tot_raw_bytes += sr["raw_total_bytes"]
        tot_min_v += sr["n_minimality_verified"]
        tot_single_v += sr["n_single_agency_infeas_verified"]
        tot_ub_v += sr["n_upper_bound_infeas_verified"]
        tot_pnr_v += sr["n_pnr_verified"]
        all_vtimes.extend(sr["verify_times_s"])
        all_sizes.extend(sr["raw_sizes_bytes"])
        all_failures.extend(sr["failures"])
        all_samples.extend(sr["sample_files"])
        max_worker_mem_mb = max(max_worker_mem_mb, sr["peak_mem_mb"])
        for k, v in sr["tier_counts"].items():
            tot_tier[k] = tot_tier.get(k, 0) + v
        for k, v in sr["cause_counts"].items():
            tot_cause[k] = tot_cause.get(k, 0) + v
        for k, v in sr["ground_infeas_sub_reasons"].items():
            tot_sub[k] = tot_sub.get(k, 0) + v
        for k, v in sr["pnr_phase_counts"].items():
            tot_pnr[k] = tot_pnr.get(k, 0) + v

        print(
            f"  {sr['snapshot_id']}: {sr['n_passed']}/{sr['n_threatened']} VALID | "
            f"med={sr['verify_median_s']*1000:.1f}ms p95={sr['verify_p95_s']*1000:.1f}ms "
            f"max={sr['verify_max_s']*1000:.1f}ms | xz={sr['corpus_xz_bytes']/1024:.1f}KB | "
            f"wall={sr['wall_s']:.1f}s peak={sr['peak_mem_mb']:.1f}MB",
            flush=True,
        )
        manifest_entries.append({
            "snapshot_id": sr["snapshot_id"],
            "event": sr["event"],
            "corpus_file": sr["corpus_file"],
            "n_certificates": sr["n_threatened"],
            "n_passed": sr["n_passed"],
            "corpus_xz_bytes": sr["corpus_xz_bytes"],
            "raw_total_bytes": sr["raw_total_bytes"],
        })
        sr_clean = {k: v for k, v in sr.items() if k not in ("verify_times_s", "raw_sizes_bytes", "records")}
        compact_snaps.append(sr_clean)

    samples_disk_bytes = sum(p.stat().st_size for p in SAMPLES_DIR.glob("*.json"))
    total_wall_s = time.perf_counter() - t0

    summary = {
        "experiment": "Experiment I Part 1: Exhaustive Real-Event Certificate Corpus",
        "stack": "G3r_1000m + P3(k=2) + Exact MILP + Abort-Safe PNR",
        "stress_level": "severe (4x)",
        "total_snapshots": len(SNAPSHOT_SPECS),
        "total_certificates": tot_certs,
        "total_passed": tot_pass,
        "total_failed": tot_fail,
        "pass_rate_pct": round(100.0 * tot_pass / max(1, tot_certs), 4),
        "breakdown_by_resolution_tier": tot_tier,
        "breakdown_by_diagnosis_cause": tot_cause,
        "breakdown_by_ground_infeas_sub_reason": tot_sub,
        "breakdown_by_pnr_phase": tot_pnr,
        "proof_checks_verified": {
            "exact_1s_minimality_certs": tot_min_v,
            "single_agency_infeasibility_certs": tot_single_v,
            "upper_bound_all_adm_holds_infeas_certs": tot_ub_v,
            "abort_safety_pnr_certs": tot_pnr_v,
        },
        "verification_time_s": {
            "min": round(min(all_vtimes), 5) if all_vtimes else 0.0,
            "p25": round(_quantile(all_vtimes, 0.25), 5),
            "median": round(statistics.median(all_vtimes), 5) if all_vtimes else 0.0,
            "p75": round(_quantile(all_vtimes, 0.75), 5),
            "p95": round(_quantile(all_vtimes, 0.95), 5),
            "p99": round(_quantile(all_vtimes, 0.99), 5),
            "max": round(max(all_vtimes), 5) if all_vtimes else 0.0,
            "total_cpu_s": round(sum(all_vtimes), 3),
        },
        "certificate_raw_bytes": {
            "min": min(all_sizes) if all_sizes else 0,
            "p25": int(_quantile([float(x) for x in all_sizes], 0.25)),
            "median": int(statistics.median(all_sizes)) if all_sizes else 0,
            "p75": int(_quantile([float(x) for x in all_sizes], 0.75)),
            "p95": int(_quantile([float(x) for x in all_sizes], 0.95)),
            "max": max(all_sizes) if all_sizes else 0,
            "total_uncompressed_mb": round(tot_raw_bytes / (1024 * 1024), 2),
        },
        "storage": {
            "corpus_jsonl_xz_mb": round(tot_xz_bytes / (1024 * 1024), 3),
            "sample_raw_json_count": len(all_samples),
            "sample_raw_json_mb": round(samples_disk_bytes / (1024 * 1024), 3),
            "total_cert_corpus_dir_mb": round((tot_xz_bytes + samples_disk_bytes) / (1024 * 1024), 3),
            "compression_ratio": round(tot_raw_bytes / max(1, tot_xz_bytes), 1),
        },
        "runtime_and_memory": {
            "wall_s": round(total_wall_s, 3),
            "n_workers": n_workers,
            "max_worker_peak_tracemalloc_mb": round(max_worker_mem_mb, 2),
        },
        "failures": all_failures,
        "sample_files": all_samples,
        "snapshots": compact_snaps,
    }

    (ROOT / "results" / "exp1_exhaustive_certs.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (CORPUS_DIR / "MANIFEST.json").write_text(
        json.dumps({
            "total_certificates": tot_certs,
            "total_passed": tot_pass,
            "pass_rate_pct": summary["pass_rate_pct"],
            "corpus_files": manifest_entries,
            "sample_files": all_samples,
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(
        f"\n[Exp I Part 1 DONE] {tot_pass}/{tot_certs} ({summary['pass_rate_pct']:.2f}%) VALID | "
        f"med={summary['verification_time_s']['median']*1000:.1f}ms "
        f"p95={summary['verification_time_s']['p95']*1000:.1f}ms "
        f"max={summary['verification_time_s']['max']*1000:.1f}ms | "
        f"raw={summary['certificate_raw_bytes']['total_uncompressed_mb']:.1f}MB -> "
        f"xz={summary['storage']['corpus_jsonl_xz_mb']:.2f}MB ({summary['storage']['compression_ratio']}x) | "
        f"samples={len(all_samples)} ({summary['storage']['sample_raw_json_mb']:.1f}MB) | "
        f"wall={total_wall_s:.1f}s",
        flush=True,
    )
    return 0 if tot_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
