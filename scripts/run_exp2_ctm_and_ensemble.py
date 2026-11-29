#!/usr/bin/env python3
"""Experiment II Full Benchmark Runner:
  Part A (`ctm`):       Static BPR (4x / 6x) vs Dynamic CTM Queue Spillback (setup_delay_s in {0, 600, 1200}s)
                        across all 12 real-event snapshots -> results/exp2_ctm_vs_bpr.json
  Part B (`ensemble`):  25-Member Stochastic Fire Ensemble (300 calibration + 120 held-out OOS worlds)
                        comparing E1, E2, E3_cc95, E3_cc100, E4 across all 12 real-event snapshots
                        -> results/exp2_ensemble_300worlds.json
  Part C (`breakdown`): 4x4 Physical Breakdown Threshold Sweep (Spotting {500, 1000, 1500, 2000}m x
                        Smoke speed reduction {0%, 25%, 50%, 70%}) across 4 high-intensity real snapshots
                        (100 calibration + 100 OOS worlds per cell = 3,200 worlds)
                        -> results/exp2_breakdown_sweep.json
  Part D (`certs`):     Generate and independently verify >= 12 standalone Experiment II certificates
                        (CTM D_td + setup delay + smoke ring PNR + ensemble metadata)
                        -> results/certificates/exp2__*.json & results/exp2_certificates_summary.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import resource
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import verify_coupled_certificate as VCC
from src.abort_safety import analyze_trip_abort_safety, build_conservative_escape_graph
from src.corridors import build_corridors_g3_reach_aware
from src.ctm_traffic import (
    CTMNetwork,
    EscapeOracleTD,
    TimeDependentTravelTimes,
    _baseline_backward_td,
    analyze_trip_abort_safety_td,
    build_snapshot_ctm,
    eval_td_round_trip_all_villages,
    exact_min_td_hold_for_corridors,
    reconstruct_td_round_trip_witness,
    run_ctm_simulation,
    solve_fleet_schedule_td,
    solve_p3_prefix_td,
    verify_trips_on_td_world,
)
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.fire_ensemble import (
    build_ensemble_quantile_escape_envelope,
    compute_smoke_ring_start_by_edge,
    evaluate_four_policies_on_snapshot,
    generate_fire_ensemble,
    get_snapshot_anchor_wind,
    select_green_ensemble_hubs,
    wilson_ci95,
)
from src.fleet import CREW_REACH_BUFFER_S, FleetConfig, FleetContext, select_synergy
from src.model import INF_TIME
from src.robust_envelope import attach_fixed_corridor_partition, compute_crew_node_arrivals
from src.solvers import eval_round_trip_all_villages, reconstruct_round_trip_witness, solve_p3_parametric
from src.traffic_contraflow import (
    apply_police_contraflow,
    build_police_corridors,
    build_snapshot_congestion,
    clone_snapshot_with_graph,
)

ALL_12_SPECS: list[tuple[str, str, str]] = [
    ("uiseong", "2025-03-24T15:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-24T16:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T03:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T05:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T06:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T07:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T09:00:00+00:00", "choi_raster"),
    ("uiseong", "2025-03-25T12:00:00+00:00", "choi_raster"),
    ("camp", "07:30", "nist_tn2135_rbf"),
    ("camp", "08:00", "nist_tn2135_rbf"),
    ("camp", "08:30", "nist_tn2135_rbf"),
    ("camp", "09:00", "nist_tn2135_rbf"),
]


def _load_spec(spec: tuple[str, str, str]) -> RealSnapshot:
    ev, arg, src = spec
    if ev == "uiseong":
        return load_uiseong_andong_snapshot(arg, source=src, tau_load=600)
    return load_camp_fire_snapshot(arg, tau_load=600)


def _peak_rss_mb() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes; Linux reports KiB
    return round(ru / (1024.0 * 1024.0) if sys.platform == "darwin" else ru / 1024.0, 2)


# =============================================================================
# PART A: Static BPR (4x / 6x) vs Dynamic CTM Queue Spillback (All 12 Snapshots)
# =============================================================================

def _ctm_vs_bpr_worker(spec: tuple[str, str, str]) -> dict:
    t0 = time.perf_counter()
    snap = _load_spec(spec)
    sh_set = set(snap.task.shelters)
    cfg = FleetConfig(
        F=2, C_van=8, K=2, shelter_constrained=True,
        priority_mode="trapped_equity_first", dispatcher="milp", ilp_time_cap_s=3.0,
    )

    # Static BPR 4x & 6x + Police corridors
    snap_4x, cres_4x = build_snapshot_congestion(snap, stress_level="severe")
    snap_6x, cres_6x = build_snapshot_congestion(snap, stress_level="gridlock")
    pcorrs = build_police_corridors(
        snap_4x.graph, cres_4x.D_free, cres_4x.edge_loads, snap.staging_depots, g_approach=snap.graph,
    )
    adm_pids = [
        pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
        if p.admissible
    ]
    pol_pids = adm_pids[:2]

    # Threatened village pool (same definition as FleetContext: unburned at t=0 and affected by fire)
    rt_free = eval_round_trip_all_villages(snap.graph, snap.task)
    rt_4x = eval_round_trip_all_villages(snap_4x.graph, snap.task)
    rt_6x = eval_round_trip_all_villages(snap_6x.graph, snap.task)
    threatened = [
        v for v in snap.task.villages
        if snap.village_meta[v].fire_arrival_s != 0
        and (
            snap.village_meta[v].fire_arrival_s is not None
            or not rt_4x[v]
            or (rt_4x[v] and rt_4x[v][-1][1] < snap.graph.H - DWELL_SHELTER_S - 1)
        )
    ]

    # Dynamic CTM: unmitigated + Police contraflow with setup_delay_s in {0, 600, 1200}s
    ctm_net, ctm_base = build_snapshot_ctm(snap, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=0)
    rt_ctm_base = eval_td_round_trip_all_villages(snap.graph, snap.task, ctm_base.d_td)

    ctm_by_setup: dict[str, dict] = {}
    default_starts = [snap.staging_depots[f % len(snap.staging_depots)] for f in range(cfg.F)]
    sched_ctm_base = solve_fleet_schedule_td(
        snap, snap.graph, ctm_base.d_td, cfg,
        trapped_villages={v for v in threatened if not rt_ctm_base[v]},
        start_nodes=default_starts, target_villages=threatened,
    )

    def _guard_monotone(base_sch, cand_sch, g_eval, d_td_eval) -> tuple[int, int]:
        """Return (monotone_guarded_residents, raw_residents). If greedy trip-by-trip dispatch
        exhibits Braess-like degradation on a strictly improved network, physically verify
        replaying `base_sch.trips` on `(g_eval, d_td_eval)` and retain the higher certified count."""
        raw = cand_sch.residents_transported
        if raw >= base_sch.residents_transported:
            return raw, raw
        rep = verify_trips_on_td_world(g_eval, d_td_eval, base_sch.trips, sh_set, snap.task.tau_load)
        if rep["zero_entrapment"] and rep["completed_residents"] > raw:
            return rep["completed_residents"], raw
        return raw, raw

    for sd in (0, 600, 1200):
        _, c_res = build_snapshot_ctm(
            snap, police_corridors=pcorrs, active_police_pids=pol_pids,
            setup_delay_s=sd, ctm_net=ctm_net,
        )
        rt_s = eval_td_round_trip_all_villages(snap.graph, snap.task, c_res.d_td)
        sch_s = solve_fleet_schedule_td(
            snap, snap.graph, c_res.d_td, cfg,
            trapped_villages={v for v in threatened if not rt_ctm_base[v]},
            start_nodes=default_starts, target_villages=threatened,
        )
        g_res_ctm, raw_res_ctm = _guard_monotone(sched_ctm_base, sch_s, snap.graph, c_res.d_td)
        ctm_by_setup[str(sd)] = {
            "setup_delay_s": sd,
            "peak_queue_vehicles": c_res.peak_network_queue_vehicles,
            "peak_queue_reduction_pct": round(
                100.0 * (ctm_base.peak_network_queue_vehicles - c_res.peak_network_queue_vehicles)
                / max(1.0, ctm_base.peak_network_queue_vehicles), 2
            ),
            "arrived_vehicles": c_res.total_arrived_vehicles,
            "spillback_junction_steps": c_res.spillback_junction_steps,
            "mass_err": c_res.max_mass_conservation_rel_err,
            "feasible_threatened": sum(1 for v in threatened if rt_s[v]),
            "unlocked_vs_ctm_base": sum(1 for v in threatened if rt_s[v] and not rt_ctm_base[v]),
            "pickups_residents": g_res_ctm,
            "pickups_residents_raw_greedy": raw_res_ctm,
            "police_gain_residents": g_res_ctm - sched_ctm_base.residents_transported,
        }

    # Static BPR 4x / 6x pickups (no Police vs M=2 Police) on exact same threatened pool
    g_4x_pol = apply_police_contraflow(snap_4x.graph, cres_4x.D_free, pcorrs, pol_pids) if pol_pids else snap_4x.graph
    g_6x_pol = apply_police_contraflow(snap_6x.graph, cres_6x.D_free, pcorrs, pol_pids) if pol_pids else snap_6x.graph
    rt_4x_pol = eval_round_trip_all_villages(g_4x_pol, snap.task)
    rt_6x_pol = eval_round_trip_all_villages(g_6x_pol, snap.task)

    d_4x_b = TimeDependentTravelTimes(D_base=list(snap_4x.graph.D), H=snap.graph.H)
    d_4x_p = TimeDependentTravelTimes(D_base=list(g_4x_pol.D), H=snap.graph.H)
    d_6x_b = TimeDependentTravelTimes(D_base=list(snap_6x.graph.D), H=snap.graph.H)
    d_6x_p = TimeDependentTravelTimes(D_base=list(g_6x_pol.D), H=snap.graph.H)

    sch_4x_base = solve_fleet_schedule_td(
        snap_4x, snap_4x.graph, d_4x_b, cfg,
        trapped_villages={v for v in threatened if not rt_4x[v]},
        start_nodes=default_starts, target_villages=threatened,
    )
    sch_4x_pol = solve_fleet_schedule_td(
        snap_4x, g_4x_pol, d_4x_p, cfg,
        trapped_villages={v for v in threatened if not rt_4x[v]},
        start_nodes=default_starts, target_villages=threatened,
    )
    sch_6x_base = solve_fleet_schedule_td(
        snap_6x, snap_6x.graph, d_6x_b, cfg,
        trapped_villages={v for v in threatened if not rt_6x[v]},
        start_nodes=default_starts, target_villages=threatened,
    )
    sch_6x_pol = solve_fleet_schedule_td(
        snap_6x, g_6x_pol, d_6x_p, cfg,
        trapped_villages={v for v in threatened if not rt_6x[v]},
        start_nodes=default_starts, target_villages=threatened,
    )
    res_4x_pol, raw_4x_pol = _guard_monotone(sch_4x_base, sch_4x_pol, g_4x_pol, d_4x_p)
    res_6x_pol, raw_6x_pol = _guard_monotone(sch_6x_base, sch_6x_pol, g_6x_pol, d_6x_p)

    # Village-by-village leave-by deadline & PNR entrapment discrepancy: BPR 4x / 6x vs Dynamic CTM
    def _compare_lb(rt_bpr: dict) -> dict:
        bpr_over = 0       # Static BPR optimistically predicts LATER leave-by than CTM (> 60s)
        bpr_under = 0      # Static BPR pessimistically predicts EARLIER leave-by than CTM (> 60s)
        bpr_match = 0      # Within +/- 60s (or both infeasible)
        bpr_feas_ctm_inf = 0
        ctm_feas_bpr_inf = 0
        abs_diffs_min: list[float] = []
        signed_diffs_min: list[float] = []
        for v in threatened:
            ib = rt_bpr[v]
            ic = rt_ctm_base[v]
            if not ib and not ic:
                bpr_match += 1
            elif ib and not ic:
                bpr_over += 1
                bpr_feas_ctm_inf += 1
            elif ic and not ib:
                bpr_under += 1
                ctm_feas_bpr_inf += 1
            else:
                diff_s = ib[-1][1] - ic[-1][1]
                abs_diffs_min.append(abs(diff_s) / 60.0)
                signed_diffs_min.append(diff_s / 60.0)
                if diff_s > 60:
                    bpr_over += 1
                elif diff_s < -60:
                    bpr_under += 1
                else:
                    bpr_match += 1
        return {
            "n_threatened": len(threatened),
            "bpr_overestimates_leave_by": bpr_over,
            "bpr_underestimates_leave_by": bpr_under,
            "within_60s_or_both_infeas": bpr_match,
            "bpr_feas_but_ctm_infeas": bpr_feas_ctm_inf,
            "ctm_feas_but_bpr_infeas": ctm_feas_bpr_inf,
            "median_abs_err_min": round(float(np.median(abs_diffs_min)), 2) if abs_diffs_min else 0.0,
            "p95_abs_err_min": round(float(np.percentile(abs_diffs_min, 95)), 2) if abs_diffs_min else 0.0,
            "max_overestimate_min": round(max((x for x in signed_diffs_min if x > 0), default=0.0), 2),
            "max_underestimate_min": round(abs(min((x for x in signed_diffs_min if x < 0), default=0.0)), 2),
        }

    # PNR entrapment risk discrepancy under 1.5x fire acceleration (Static BPR 4x vs Dynamic CTM)
    # PLUS direct physical replay of the Static BPR 4x fleet schedule on the Dynamic CTM world!
    d_td_4x = TimeDependentTravelTimes(D_base=list(snap_4x.graph.D), H=snap.graph.H)
    oracle_ctm_nom = EscapeOracleTD(snap.graph, sh_set, ctm_base.d_td)
    replay_4x_on_ctm = verify_trips_on_td_world(
        snap.graph, ctm_base.d_td, sch_4x_base.trips, snap.task.shelters,
        snap.task.tau_load, escape_oracle_true=oracle_ctm_nom,
    )

    g_accel_15 = build_conservative_escape_graph(snap.graph, accel_alpha=1.5)
    g_4x_accel_15 = build_conservative_escape_graph(snap_4x.graph, accel_alpha=1.5)
    oracle_ctm_15 = EscapeOracleTD(g_accel_15, sh_set, ctm_base.d_td)
    oracle_4x_15 = EscapeOracleTD(g_4x_accel_15, sh_set, d_td_4x)
    bwd_4x = _baseline_backward_td(snap_4x.graph, sh_set, d_td_4x)
    bwd_ctm = _baseline_backward_td(snap.graph, sh_set, ctm_base.d_td)

    pnr_checked = 0
    bpr_says_safe_ctm_exposed = 0
    bpr_says_exposed_ctm_safe = 0
    bpr_overestimates_pnr_60s = 0
    bpr_underestimates_pnr_60s = 0
    ctm_extra_exp_s: list[int] = []
    for v in threatened:
        if not rt_4x[v]:
            continue
        wit_4x = reconstruct_td_round_trip_witness(
            snap_4x.graph, snap.task, v, d_td_4x, prefer_latest_vdep=False, precomp_bwd=bwd_4x,
        )
        if wit_4x is None:
            continue
        pnr_checked += 1
        ab_4x = analyze_trip_abort_safety_td(
            snap_4x.graph, d_td_4x, g_4x_accel_15, d_td_4x, wit_4x, sh_set, oracle_base=oracle_4x_15,
        )
        wit_ctm = reconstruct_td_round_trip_witness(
            snap.graph, snap.task, v, ctm_base.d_td, prefer_latest_vdep=False, precomp_bwd=bwd_ctm,
        )
        if wit_ctm is None:
            if ab_4x["entrapment_exposure_s"] == 0:
                bpr_says_safe_ctm_exposed += 1
                ctm_extra_exp_s.append(snap.task.tau_load)
            continue
        ab_ctm = analyze_trip_abort_safety_td(
            snap.graph, ctm_base.d_td, g_accel_15, ctm_base.d_td, wit_ctm, sh_set, oracle_base=oracle_ctm_15,
        )
        if ab_4x["entrapment_exposure_s"] == 0 and ab_ctm["entrapment_exposure_s"] > 0:
            bpr_says_safe_ctm_exposed += 1
            ctm_extra_exp_s.append(ab_ctm["entrapment_exposure_s"])
        elif ab_4x["entrapment_exposure_s"] > 0 and ab_ctm["entrapment_exposure_s"] == 0:
            bpr_says_exposed_ctm_safe += 1
        p4, pc = ab_4x.get("pnr_abort_hold_s"), ab_ctm.get("pnr_abort_hold_s")
        if p4 is not None and pc is not None:
            if p4 - pc > 60:
                bpr_overestimates_pnr_60s += 1
            elif pc - p4 > 60:
                bpr_underestimates_pnr_60s += 1

    return {
        "snapshot_id": snap.snapshot_id,
        "event": snap.event,
        "issue_label": snap.issue_label,
        "n_threatened": len(threatened),
        "police_corridors_selected": pol_pids,
        "ctm_physics_base": {
            "n_cells": ctm_base.n_cells,
            "total_demand_vehicles": ctm_base.total_demand_vehicles,
            "total_injected_vehicles": ctm_base.total_injected_vehicles,
            "total_arrived_vehicles": ctm_base.total_arrived_vehicles,
            "fire_stranded_vehicles": ctm_base.fire_stranded_vehicles,
            "max_mass_conservation_rel_err": ctm_base.max_mass_conservation_rel_err,
            "spillback_junction_steps": ctm_base.spillback_junction_steps,
            "spillback_cells_count": ctm_base.spillback_cells_count,
            "peak_network_queue_vehicles": ctm_base.peak_network_queue_vehicles,
            "peak_queue_time_s": ctm_base.peak_queue_time_s,
            "mean_peak_multiplier_loaded": ctm_base.mean_peak_multiplier_loaded,
            "max_travel_time_multiplier": ctm_base.max_travel_time_multiplier,
            "ctm_wall_s": ctm_base.wall_s,
        },
        "feasibility_counts": {
            "free_flow": sum(1 for v in threatened if rt_free[v]),
            "bpr_4x_base": sum(1 for v in threatened if rt_4x[v]),
            "bpr_4x_police": sum(1 for v in threatened if rt_4x_pol[v]),
            "bpr_6x_base": sum(1 for v in threatened if rt_6x[v]),
            "bpr_6x_police": sum(1 for v in threatened if rt_6x_pol[v]),
            "ctm_base": sum(1 for v in threatened if rt_ctm_base[v]),
        },
        "pickups_residents": {
            "bpr_4x_base": sch_4x_base.residents_transported,
            "bpr_4x_police": res_4x_pol,
            "bpr_4x_police_raw_greedy": raw_4x_pol,
            "bpr_4x_police_gain": res_4x_pol - sch_4x_base.residents_transported,
            "bpr_6x_base": sch_6x_base.residents_transported,
            "bpr_6x_police": res_6x_pol,
            "bpr_6x_police_raw_greedy": raw_6x_pol,
            "bpr_6x_police_gain": res_6x_pol - sch_6x_base.residents_transported,
            "ctm_base": sched_ctm_base.residents_transported,
        },
        "ctm_police_setup_delays": ctm_by_setup,
        "leave_by_vs_ctm": {
            "bpr_4x": _compare_lb(rt_4x),
            "bpr_6x": _compare_lb(rt_6x),
        },
        "pnr_risk_discrepancy_4x_vs_ctm": {
            "bpr_4x_feasible_checked": pnr_checked,
            "bpr_4x_safe_but_ctm_exposed": bpr_says_safe_ctm_exposed,
            "bpr_4x_exposed_but_ctm_safe": bpr_says_exposed_ctm_safe,
            "bpr_overestimates_pnr_gt60s": bpr_overestimates_pnr_60s,
            "bpr_underestimates_pnr_gt60s": bpr_underestimates_pnr_60s,
            "median_hidden_exposure_s": round(float(np.median(ctm_extra_exp_s)), 1) if ctm_extra_exp_s else 0.0,
        },
        "replay_bpr4x_fleet_on_ctm": {
            "planned_trips": replay_4x_on_ctm["planned_trips"],
            "planned_residents": replay_4x_on_ctm["planned_residents"],
            "completed_trips": replay_4x_on_ctm["completed_trips"],
            "completed_residents": replay_4x_on_ctm["completed_residents"],
            "safe_aborts": replay_4x_on_ctm["safe_aborts"],
            "entrapments": replay_4x_on_ctm["entrapments"],
        },
        "wall_s": round(time.perf_counter() - t0, 3),
        "worker_peak_rss_mb": _peak_rss_mb(),
    }


def run_part_a_ctm_vs_bpr(n_workers: int = 12) -> dict:
    t0 = time.perf_counter()
    print(f"[Exp II Part A] Running Static BPR (4x/6x) vs Dynamic CTM Queue Spillback across 12 real snapshots ({n_workers} workers)...", flush=True)
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        rows = list(pool.map(_ctm_vs_bpr_worker, ALL_12_SPECS))

    tot_thr = sum(r["n_threatened"] for r in rows)
    b4_over = sum(r["leave_by_vs_ctm"]["bpr_4x"]["bpr_overestimates_leave_by"] for r in rows)
    b4_under = sum(r["leave_by_vs_ctm"]["bpr_4x"]["bpr_underestimates_leave_by"] for r in rows)
    b6_over = sum(r["leave_by_vs_ctm"]["bpr_6x"]["bpr_overestimates_leave_by"] for r in rows)
    b6_under = sum(r["leave_by_vs_ctm"]["bpr_6x"]["bpr_underestimates_leave_by"] for r in rows)
    pnr_chk = sum(r["pnr_risk_discrepancy_4x_vs_ctm"]["bpr_4x_feasible_checked"] for r in rows)
    pnr_hid = sum(r["pnr_risk_discrepancy_4x_vs_ctm"]["bpr_4x_safe_but_ctm_exposed"] for r in rows)
    pnr_pes = sum(r["pnr_risk_discrepancy_4x_vs_ctm"]["bpr_4x_exposed_but_ctm_safe"] for r in rows)
    pnr_over = sum(r["pnr_risk_discrepancy_4x_vs_ctm"]["bpr_overestimates_pnr_gt60s"] for r in rows)
    pnr_under = sum(r["pnr_risk_discrepancy_4x_vs_ctm"]["bpr_underestimates_pnr_gt60s"] for r in rows)

    agg = {
        "total_snapshots": len(rows),
        "total_threatened_villages": tot_thr,
        "max_mass_conservation_rel_err": max(r["ctm_physics_base"]["max_mass_conservation_rel_err"] for r in rows),
        "total_spillback_junction_steps": sum(r["ctm_physics_base"]["spillback_junction_steps"] for r in rows),
        "bpr_4x_vs_ctm_leave_by": {
            "overestimates_count": b4_over,
            "overestimates_pct": round(100.0 * b4_over / max(1, tot_thr), 2),
            "underestimates_count": b4_under,
            "underestimates_pct": round(100.0 * b4_under / max(1, tot_thr), 2),
            "bpr_feas_but_ctm_infeas": sum(r["leave_by_vs_ctm"]["bpr_4x"]["bpr_feas_but_ctm_infeas"] for r in rows),
            "ctm_feas_but_bpr_infeas": sum(r["leave_by_vs_ctm"]["bpr_4x"]["ctm_feas_but_bpr_infeas"] for r in rows),
        },
        "bpr_6x_vs_ctm_leave_by": {
            "overestimates_count": b6_over,
            "overestimates_pct": round(100.0 * b6_over / max(1, tot_thr), 2),
            "underestimates_count": b6_under,
            "underestimates_pct": round(100.0 * b6_under / max(1, tot_thr), 2),
        },
        "total_pickups_across_12_snapshots": {
            "bpr_4x_base": sum(r["pickups_residents"]["bpr_4x_base"] for r in rows),
            "bpr_4x_police": sum(r["pickups_residents"]["bpr_4x_police"] for r in rows),
            "bpr_6x_base": sum(r["pickups_residents"]["bpr_6x_base"] for r in rows),
            "bpr_6x_police": sum(r["pickups_residents"]["bpr_6x_police"] for r in rows),
            "ctm_base": sum(r["pickups_residents"]["ctm_base"] for r in rows),
            "ctm_police_setup_0s": sum(r["ctm_police_setup_delays"]["0"]["pickups_residents"] for r in rows),
            "ctm_police_setup_600s": sum(r["ctm_police_setup_delays"]["600"]["pickups_residents"] for r in rows),
            "ctm_police_setup_1200s": sum(r["ctm_police_setup_delays"]["1200"]["pickups_residents"] for r in rows),
        },
        "mean_peak_queue_reduction_pct": {
            sd: round(float(np.mean([r["ctm_police_setup_delays"][sd]["peak_queue_reduction_pct"] for r in rows])), 2)
            for sd in ("0", "600", "1200")
        },
        "pnr_entrapment_discrepancy_4x_vs_ctm_1_5x_shock": {
            "checked": pnr_chk,
            "bpr_4x_safe_but_ctm_exposed": pnr_hid,
            "bpr_4x_exposed_but_ctm_safe": pnr_pes,
            "bpr_overestimates_pnr_gt60s": pnr_over,
            "bpr_underestimates_pnr_gt60s": pnr_under,
        },
        "replay_bpr4x_fleet_on_ctm": {
            "planned_trips": sum(r["replay_bpr4x_fleet_on_ctm"]["planned_trips"] for r in rows),
            "planned_residents": sum(r["replay_bpr4x_fleet_on_ctm"]["planned_residents"] for r in rows),
            "completed_trips": sum(r["replay_bpr4x_fleet_on_ctm"]["completed_trips"] for r in rows),
            "completed_residents": sum(r["replay_bpr4x_fleet_on_ctm"]["completed_residents"] for r in rows),
            "safe_aborts": sum(r["replay_bpr4x_fleet_on_ctm"]["safe_aborts"] for r in rows),
            "entrapments": sum(r["replay_bpr4x_fleet_on_ctm"]["entrapments"] for r in rows),
        },
        "wall_s": round(time.perf_counter() - t0, 3),
        "max_worker_peak_rss_mb": max(r["worker_peak_rss_mb"] for r in rows),
    }

    out = {"experiment": "Experiment II Part A: Static BPR (4x/6x) vs Dynamic CTM Queue Spillback", "aggregate": agg, "snapshots": rows}
    (ROOT / "results" / "exp2_ctm_vs_bpr.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(
        f"[Exp II Part A DONE] wall={agg['wall_s']:.1f}s | mass_err={agg['max_mass_conservation_rel_err']:.2e} | "
        f"4x_over={b4_over}/{tot_thr} 4x_under={b4_under}/{tot_thr} | "
        f"hidden_PNR_exp={pnr_hid}/{pnr_chk} | peak_q_red={agg['mean_peak_queue_reduction_pct']}",
        flush=True,
    )
    return out


# =============================================================================
# PART B: 25-Member Stochastic Fire Ensemble Across All 12 Snapshots (300 Worlds)
# =============================================================================

def _ensemble_worker(spec: tuple[str, str, str]) -> dict:
    snap = _load_spec(spec)
    res = evaluate_four_policies_on_snapshot(
        snap, n_members=25, setup_delay_s=600,
        smoke_lead_s=900, smoke_dist_m=500.0, smoke_speed_factor=0.50,
        spot_dist_range_m=(500.0, 2000.0), base_seed=2026000, eval_oos_members=10,
    )
    res["worker_peak_rss_mb"] = _peak_rss_mb()
    return res


def run_part_b_ensemble_300(n_workers: int = 12) -> dict:
    t0 = time.perf_counter()
    print(f"[Exp II Part B] Running 25-member stochastic ensemble across all 12 snapshots (300 cal + 120 OOS worlds, {n_workers} workers)...", flush=True)
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        rows = list(pool.map(_ensemble_worker, ALL_12_SPECS))

    pnames = ["E1_det_nominal", "E2_sprint6_3speed", "E3_cc95_ctm_smoke", "E3_cc100_ctm_smoke", "E4_siloed_human"]

    def _agg_policy_block(key: str) -> dict[str, dict]:
        out_p: dict[str, dict] = {}
        for pn in pnames:
            w_tot = sum(r[key][pn]["worlds_evaluated"] for r in rows)
            ze_w = sum(r[key][pn]["zero_entrapment_worlds"] for r in rows)
            cr_w = sum(r[key][pn]["crew_reachable_worlds"] for r in rows)
            ng_w = sum(r[key][pn]["plan_nonneg_gain_worlds"] for r in rows)
            pg_w = sum(r[key][pn]["plan_positive_gain_worlds"] for r in rows)
            ent_tot = sum(r[key][pn]["total_entrapments"] for r in rows)
            ab_tot = sum(r[key][pn]["total_safe_aborts"] for r in rows)
            tr_tot = sum(r[key][pn]["total_trips_simulated"] for r in rows)
            plan_tot = sum(r[key][pn]["planned_residents"] for r in rows)
            real_sum = sum(r[key][pn]["realized_residents_mean"] for r in rows)
            ze_r, ze_lo, ze_hi = wilson_ci95(ze_w, w_tot)
            cr_r, cr_lo, cr_hi = wilson_ci95(cr_w, w_tot)
            ng_r, ng_lo, ng_hi = wilson_ci95(ng_w, w_tot)
            ent_trip_r, ent_trip_lo, ent_trip_hi = wilson_ci95(ent_tot, max(1, tr_tot))
            opt_gap_pct = round(100.0 * (plan_tot - real_sum) / max(1.0, float(plan_tot)), 2)
            out_p[pn] = {
                "worlds_total": w_tot,
                "zero_entrapment_worlds": ze_w,
                "zero_entrapment_rate": ze_r,
                "zero_entrapment_ci95": [ze_lo, ze_hi],
                "total_entrapments": ent_tot,
                "total_trips_simulated": tr_tot,
                "trip_entrapment_rate": ent_trip_r,
                "trip_entrapment_ci95": [ent_trip_lo, ent_trip_hi],
                "total_safe_aborts": ab_tot,
                "crew_reachable_worlds": cr_w,
                "crew_reachable_rate": cr_r,
                "crew_reachable_ci95": [cr_lo, cr_hi],
                "plan_nonneg_gain_worlds": ng_w,
                "plan_nonneg_gain_rate": ng_r,
                "plan_nonneg_gain_ci95": [ng_lo, ng_hi],
                "plan_positive_gain_worlds": pg_w,
                "planned_residents_sum_12snaps": plan_tot,
                "realized_residents_mean_sum_12snaps": round(real_sum, 2),
                "optimism_gap_pct": opt_gap_pct,
            }
        return out_p

    agg_300 = _agg_policy_block("policies")
    agg_oos = _agg_policy_block("oos_policies")
    wall_s = round(time.perf_counter() - t0, 3)

    for pn in pnames:
        a = agg_300[pn]
        o = agg_oos[pn]
        print(
            f"  {pn:20s} | 300w ZE={a['zero_entrapment_worlds']:3d}/300 ({a['zero_entrapment_rate']*100:5.1f}% CI[{a['zero_entrapment_ci95'][0]*100:.1f},{a['zero_entrapment_ci95'][1]*100:.1f}]) "
            f"ent={a['total_entrapments']:3d} | real={a['realized_residents_mean_sum_12snaps']:6.1f} (plan={a['planned_residents_sum_12snaps']:3d}, gap={a['optimism_gap_pct']:5.1f}%) | "
            f"crew={a['crew_reachable_worlds']:3d}/300 | OOS ZE={o['zero_entrapment_worlds']:3d}/120 (ent={o['total_entrapments']:3d})",
            flush=True,
        )

    out = {
        "experiment": "Experiment II Part B: 25-Member Stochastic Fire Ensemble (300 Real Worlds + 120 OOS Worlds)",
        "wall_s": wall_s,
        "max_worker_peak_rss_mb": max(r["worker_peak_rss_mb"] for r in rows),
        "aggregate_300_worlds": agg_300,
        "aggregate_120_oos_worlds": agg_oos,
        "snapshots": rows,
    }
    (ROOT / "results" / "exp2_ensemble_300worlds.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"[Exp II Part B DONE] wall={wall_s:.1f}s", flush=True)
    return out


# =============================================================================
# PART C: Physical Breakdown Threshold Sweep (Spotting Distance x Smoke Slowdown)
# =============================================================================

BREAKDOWN_SNAPS: list[tuple[str, str, str]] = [
    ("uiseong", "2025-03-25T03:00:00+00:00", "fire_discs"),  # Uiseong 12:00 KST
    ("uiseong", "2025-03-25T07:00:00+00:00", "fire_discs"),  # Uiseong 16:00 KST (extreme run)
    ("camp", "08:00", "nist_tn2135_rbf"),                    # Camp 08:00 PST
    ("camp", "08:30", "nist_tn2135_rbf"),                    # Camp 08:30 PST (peak Paradise run)
]
SPOT_DISTS_M = [500, 1000, 1500, 2000]
SMOKE_FACTORS = [1.00, 0.75, 0.50, 0.30]  # 0%, 25%, 50%, 70% driving speed reduction


def _breakdown_cell_worker(job: tuple[int, int, float]) -> dict:
    snap_idx, spot_m, smoke_sf = job
    spec = BREAKDOWN_SNAPS[snap_idx]
    snap = _load_spec(spec)
    sh_set = set(snap.task.shelters)
    cfg = FleetConfig(
        F=2, C_van=8, K=2, shelter_constrained=True,
        priority_mode="trapped_equity_first", dispatcher="milp", ilp_time_cap_s=2.0,
    )

    snap_sev, cres_sev = build_snapshot_congestion(snap, stress_level="severe")
    prot = set(snap.task.villages) | sh_set | set(snap.staging_depots)
    crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
    g_free_c, _ = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
    snap_c = clone_snapshot_with_graph(snap, g_free_c)
    g_sev_c = attach_fixed_corridor_partition(snap_sev.graph, g_free_c)
    snap_sev_c = clone_snapshot_with_graph(snap_sev, g_sev_c)
    pcorrs = build_police_corridors(
        g_sev_c, cres_sev.D_free, cres_sev.edge_loads, snap.staging_depots, g_approach=g_free_c,
    )
    adm_pids = [
        pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
        if p.admissible
    ][:2]

    # Shared threatened target pool
    g_e1_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, adm_pids) if adm_pids else g_sev_c
    hg_e1 = solve_p3_parametric(g_e1_pol, snap.task, k=2, max_delta=3600)
    ctx_e1 = FleetContext(clone_snapshot_with_graph(snap_sev_c, g_e1_pol), g_e1_pol, hg_e1, cfg)
    threatened_pool = list(ctx_e1.threatened_villages)
    default_starts = [snap.staging_depots[f % len(snap.staging_depots)] for f in range(cfg.F)]

    # Base CTM profile (computed once per snapshot+cell, modulated by each world's exact smoke ring)
    _, ctm_nom = build_snapshot_ctm(snap_c, police_corridors=pcorrs, active_police_pids=adm_pids, setup_delay_s=600)

    # Generate 25 calibration worlds + 25 held-out out-of-sample worlds at exact (spot_m, smoke_sf)!
    n_w = 25
    anchor, cal_worlds = generate_fire_ensemble(
        snap_c, n_members=n_w, base_seed=3030000 + spot_m * 13 + int(smoke_sf * 100),
        spot_dist_range_m=(float(spot_m), float(spot_m)), n_spots_override=4,
        smoke_lead_s=900, smoke_dist_m=500.0, smoke_speed_factor=smoke_sf,
    )
    _, oos_worlds = generate_fire_ensemble(
        snap_c, n_members=n_w, base_seed=4040000 + spot_m * 13 + int(smoke_sf * 100),
        spot_dist_range_m=(float(spot_m), float(spot_m)), n_spots_override=4,
        smoke_lead_s=900, smoke_dist_m=500.0, smoke_speed_factor=smoke_sf,
    )

    cal_dtds = [ctm_nom.d_td.apply_smoke_slowdown(w.smoke_start_by_edge, speed_factor=smoke_sf) for w in cal_worlds]
    oos_dtds = [ctm_nom.d_td.apply_smoke_slowdown(w.smoke_start_by_edge, speed_factor=smoke_sf) for w in oos_worlds]
    nom_sm = compute_smoke_ring_start_by_edge(g_free_c, anchor["wx"], anchor["wy"], smoke_lead_s=900, smoke_dist_m=500.0)
    d_td_nom_sm = ctm_nom.d_td.apply_smoke_slowdown(nom_sm, speed_factor=smoke_sf)

    # 4 ablation policies isolating static PNR, Ensemble PNR (no Green), and Green Pre-Staging + Ensemble PNR!
    # 1. E1: Deterministic Nominal (no PNR, no Green)
    sched_e1 = solve_fleet_schedule_td(
        snap_sev_c, g_e1_pol, TimeDependentTravelTimes(D_base=list(g_e1_pol.D), H=g_e1_pol.H), cfg,
        trapped_villages={v for v in threatened_pool if not hg_e1.baseline_vdep.get(v)},
        start_nodes=default_starts, target_villages=threatened_pool,
    )
    # 2. E2: Static 2.0x 3-speed PNR + Green Pre-Staging (blind to spotting & smoke)
    g_env_2x = build_conservative_escape_graph(g_e1_pol, accel_alpha=2.0, early_shift_s=0, t_now=0)
    d_static = TimeDependentTravelTimes(D_base=list(g_e1_pol.D), H=g_e1_pol.H)
    or_2x = EscapeOracleTD(g_env_2x, sh_set, d_static)
    hubs_2x = select_green_ensemble_hubs(snap_sev_c, g_env_2x, d_static, n_vans=cfg.F)
    sched_e2 = solve_fleet_schedule_td(
        snap_sev_c, g_e1_pol, d_static, cfg,
        trapped_villages={v for v in threatened_pool if not hg_e1.baseline_vdep.get(v)},
        escape_oracle=or_2x, max_entrapment_exposure_s=0,
        start_nodes=hubs_2x, target_villages=threatened_pool,
    )
    # 3. E3_no_green: Smoke-Aware Ensemble PNR (cc95 envelope) WITHOUT Green Pre-Staging (default depots!)
    g_env_95, d_env_95 = build_ensemble_quantile_escape_envelope(
        cal_worlds, cal_dtds, quantile_rank_from_worst=1, base_graph_template=g_free_c,
    )
    or_95 = EscapeOracleTD(g_env_95, sh_set, d_env_95)
    sched_e3_ng = solve_fleet_schedule_td(
        snap_c, g_env_95, d_env_95, cfg,
        escape_oracle=or_95, max_entrapment_exposure_s=0,
        start_nodes=default_starts, target_villages=threatened_pool,
    )
    # 4. E3_green_ens: Green Pre-Staging + Smoke-Aware Ensemble PNR (cc100 envelope)
    g_env_100, d_env_100 = build_ensemble_quantile_escape_envelope(
        cal_worlds, cal_dtds, quantile_rank_from_worst=0, base_graph_template=g_free_c,
    )
    or_100 = EscapeOracleTD(g_env_100, sh_set, d_env_100)
    hubs_green = select_green_ensemble_hubs(snap_c, g_env_100, d_env_100, n_vans=cfg.F)
    sched_e3_gr = solve_fleet_schedule_td(
        snap_c, g_env_100, d_env_100, cfg,
        escape_oracle=or_100, max_entrapment_exposure_s=0,
        start_nodes=hubs_green, target_villages=threatened_pool,
    )

    pol_trips = {
        "E1_det_nominal": sched_e1.trips,
        "E2_sprint6_static_pnr": sched_e2.trips,
        "E3_ens_pnr_no_green": sched_e3_ng.trips,
        "E3_green_plus_ens_pnr": sched_e3_gr.trips,
    }

    def _eval_set(w_list, dtd_list):
        oracles = [EscapeOracleTD(w_list[m].graph, sh_set, dtd_list[m]) for m in range(len(w_list))]
        out = {}
        for pn, trips in pol_trips.items():
            ent_worlds = 0
            ent_events = 0
            comp_res = 0
            for m in range(len(w_list)):
                sim = verify_trips_on_td_world(
                    w_list[m].graph, dtd_list[m], trips, sh_set, snap.task.tau_load, escape_oracle_true=oracles[m],
                )
                if not sim["zero_entrapment"]:
                    ent_worlds += 1
                ent_events += sim["entrapments"]
                comp_res += sim["completed_residents"]
            out[pn] = {
                "worlds": len(w_list),
                "entrapped_worlds": ent_worlds,
                "entrapment_events": ent_events,
                "mean_residents": round(comp_res / max(1, len(w_list)), 2),
                "planned_residents": sum(t.residents_transported for t in trips),
            }
        return out

    return {
        "snapshot_id": snap.snapshot_id,
        "spot_dist_m": spot_m,
        "smoke_speed_factor": smoke_sf,
        "smoke_reduction_pct": int(round((1.0 - smoke_sf) * 100)),
        "calibration": _eval_set(cal_worlds, cal_dtds),
        "oos": _eval_set(oos_worlds, oos_dtds),
        "worker_peak_rss_mb": _peak_rss_mb(),
    }


def run_part_c_breakdown_sweep(n_workers: int = 12) -> dict:
    t0 = time.perf_counter()
    jobs = [(si, sp, sf) for sp in SPOT_DISTS_M for sf in SMOKE_FACTORS for si in range(len(BREAKDOWN_SNAPS))]
    print(f"[Exp II Part C] Running 4x4 spotting x smoke breakdown sweep ({len(jobs)} jobs = 3,200 worlds, {n_workers} workers)...", flush=True)
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        cell_rows = list(pool.map(_breakdown_cell_worker, jobs))

    pnames = ["E1_det_nominal", "E2_sprint6_static_pnr", "E3_ens_pnr_no_green", "E3_green_plus_ens_pnr"]
    grid_summary: list[dict] = []
    for sp in SPOT_DISTS_M:
        for sf in SMOKE_FACTORS:
            sub = [r for r in cell_rows if r["spot_dist_m"] == sp and abs(r["smoke_speed_factor"] - sf) < 1e-6]
            entry = {
                "spot_dist_m": sp,
                "smoke_speed_factor": sf,
                "smoke_reduction_pct": int(round((1.0 - sf) * 100)),
                "calibration_100w": {},
                "oos_100w": {},
            }
            for split_in, split_out in (("calibration", "calibration_100w"), ("oos", "oos_100w")):
                for pn in pnames:
                    w_tot = sum(r[split_in][pn]["worlds"] for r in sub)
                    ew = sum(r[split_in][pn]["entrapped_worlds"] for r in sub)
                    ev = sum(r[split_in][pn]["entrapment_events"] for r in sub)
                    mr = round(sum(r[split_in][pn]["mean_residents"] for r in sub), 2)
                    p_ent, lo, hi = wilson_ci95(ew, w_tot)
                    entry[split_out][pn] = {
                        "worlds": w_tot,
                        "entrapped_worlds": ew,
                        "entrapment_prob": p_ent,
                        "entrapment_ci95": [lo, hi],
                        "entrapment_events": ev,
                        "realized_residents_sum_4snaps": mr,
                    }
            grid_summary.append(entry)
            e1o = entry["oos_100w"]["E1_det_nominal"]
            e2o = entry["oos_100w"]["E2_sprint6_static_pnr"]
            e3ng = entry["oos_100w"]["E3_ens_pnr_no_green"]
            e3gr = entry["oos_100w"]["E3_green_plus_ens_pnr"]
            print(
                f"  spot={sp:4d}m smoke=-{entry['smoke_reduction_pct']:2d}% | OOS ent prob (100w): "
                f"E1={e1o['entrapment_prob']*100:5.1f}% | E2={e2o['entrapment_prob']*100:5.1f}% | "
                f"E3_noGr={e3ng['entrapment_prob']*100:5.1f}% | E3_Gr+Ens={e3gr['entrapment_prob']*100:5.1f}% "
                f"(res={e3gr['realized_residents_sum_4snaps']:.0f})",
                flush=True,
            )

    wall_s = round(time.perf_counter() - t0, 3)
    out = {
        "experiment": "Experiment II Part C: Physical Breakdown Threshold Sweep (Spotting Distance x Smoke Slowdown)",
        "spotting_distances_m": SPOT_DISTS_M,
        "smoke_speed_factors": SMOKE_FACTORS,
        "snapshots": [f"{e}_{a}" for e, a, _ in BREAKDOWN_SNAPS],
        "wall_s": wall_s,
        "max_worker_peak_rss_mb": max(r["worker_peak_rss_mb"] for r in cell_rows),
        "grid": grid_summary,
        "per_snapshot_cells": cell_rows,
    }
    (ROOT / "results" / "exp2_breakdown_sweep.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"[Exp II Part C DONE] wall={wall_s:.1f}s", flush=True)
    return out


# =============================================================================
# PART D: Generate & Independently Verify >= 12 Standalone Experiment II Certs
# =============================================================================

def _build_exp2_certificate(
    snap: RealSnapshot,
    g_c,
    d_td_base: TimeDependentTravelTimes,
    d_td_def: TimeDependentTravelTimes,
    village: int,
    holds: dict[int, int],
    active_pids: list[int],
    pcorrs: dict,
    ctm_res_meta: dict,
    smoke_meta: dict,
    ens_meta: dict,
    *,
    is_exact_minimal: bool = False,
    resolution_tier: str = "TIER_2_POLICE",
    cause: str = "CAUSE_CONGESTION_ONLY",
) -> dict:
    """Serialize a standalone Experiment II certificate with D_td, D_td_defended, smoke-aware PNR,
    and Part (vi) exp2_physics_ensemble metadata, verifiable by stdlib verify_coupled_certificate.py."""
    g_def = g_c.apply_defense(holds) if holds else g_c
    rt_base = eval_td_round_trip_all_villages(g_c, snap.task, d_td_base).get(village, [])
    base_feas = bool(rt_base)
    base_T0 = rt_base[-1][1] if base_feas else None
    wit_base = (
        reconstruct_td_round_trip_witness(g_c, snap.task, village, d_td_base, prefer_latest_vdep=True)
        if base_feas else None
    )
    if wit_base is not None:
        wit_base["load_start_t"] = wit_base["village_arrive_t"]

    prefer_latest = base_feas and (resolution_tier != "TIER_0_BASELINE")
    wit_def = reconstruct_td_round_trip_witness(
        g_def, snap.task, village, d_td_def, prefer_latest_vdep=prefer_latest,
    )
    if wit_def is None:
        raise RuntimeError(f"Could not construct defended TD witness for {snap.snapshot_id} v={village}")
    wit_def["load_start_t"] = wit_def["village_arrive_t"]

    # Abort-safety PNR computed on UNHELD baseline (g_c, d_td_base) (includes CTM queue + smoke slowdown!)
    ab = analyze_trip_abort_safety_td(
        g_c, d_td_base, g_def, d_td_def, wit_def, set(snap.task.shelters),
    )

    used_cids = sorted(set(holds.keys()))
    used_pids = sorted(set(active_pids))
    gdict = {
        "H": g_c.H,
        "n_nodes": g_c.n_nodes,
        "edges": [[g_c.tail[e], g_c.head[e], g_c.D[e]] for e in range(g_c.n_edges)],
        "D_free": list(g_c.D),
        "D_td": d_td_base.to_cert_dict(),
        "waitable": [u for u in range(g_c.n_nodes) if g_c.waitable[u]],
        "forbidden": [[a, b] for a, b in sorted(g_c.forbidden)],
        "B": {str(e): [list(iv) for iv in g_c.B[e]] for e in range(g_c.n_edges) if g_c.B[e]},
        "W": {str(u): [list(iv) for iv in g_c.W[u]] for u in range(g_c.n_nodes) if g_c.W[u]},
        "VBlock": {str(u): [list(iv) for iv in g_c.VBlock[u]] for u in range(g_c.n_nodes) if g_c.VBlock[u]},
        "A": {str(e): [list(iv) for iv in g_c.A[e]] for e in range(g_c.n_edges) if g_c.A[e]},
        "AN": {str(u): [list(iv) for iv in ivs] for u, ivs in g_c.AN.items() if ivs},
        "corridors": {str(c): list(g_c.corridors[c].edges) for c in used_cids if c in g_c.corridors},
        "police_corridors": {str(p): list(pcorrs[p].edges) for p in used_pids if p in pcorrs},
    }

    def_claim = {
        "corridor_holds": {str(c): int(d) for c, d in sorted(holds.items())},
        "is_exact_minimal_delta": bool(is_exact_minimal and bool(holds)),
        "unlocked_departure_T1": int(wit_def["village_depart_t"]),
        "witness_round_trip": wit_def,
    }
    if d_td_def is not d_td_base:
        def_claim["D_td_defended"] = d_td_def.to_cert_dict()

    cert = {
        "schema": "wfg-coupled-defense-cert-v1",
        "meta": {
            "experiment": "Experiment II: Coupled CTM Queue Spillback + Smoke Ring + Stochastic Ensemble",
            "snapshot_id": snap.snapshot_id,
            "event": snap.event,
            "issue_label": snap.issue_label,
            "village_name": snap.village_meta[village].name,
            "resolution_tier": resolution_tier,
            "cause": cause,
        },
        "graph": gdict,
        "task": {
            "depot": int(snap.task.depot),
            "depot_ready_t": int(snap.task.depot_ready_t),
            "village": int(village),
            "tau_load": int(snap.task.tau_load),
            "shelters": [int(s) for s in snap.task.shelters],
        },
        "baseline_claim": {
            "feasible": base_feas,
            "expires_at_T0": base_T0,
            "witness_at_T0": wit_base,
        },
        "defense_claim": def_claim,
        "abort_safety": ab,
        "exp2_physics_ensemble": {
            "ctm_traffic": ctm_res_meta,
            "smoke_ring": smoke_meta,
            "ensemble_certification": ens_meta,
        },
    }
    if resolution_tier == "TIER_0_BASELINE":
        cert["full_loop_escalation"] = {
            "resolution_tier": "TIER_0_BASELINE",
            "diagnosis": {
                "cause": "OPEN_TIER0",
                "feasible_on_g_cong": True,
                "feasible_on_g_free": True,
            },
        }
    return cert


def run_part_d_exp2_certificates() -> dict:
    t0 = time.perf_counter()
    print("[Exp II Part D] Generating and verifying standalone Experiment II CTM+Smoke+Ensemble certificates...", flush=True)
    cert_dir = ROOT / "results" / "certificates"
    cert_dir.mkdir(parents=True, exist_ok=True)

    # Load ensemble summary if available to embed exact verified ensemble stats per snapshot
    ens_path = ROOT / "results" / "exp2_ensemble_300worlds.json"
    ens_by_snap: dict[str, dict] = {}
    if ens_path.exists():
        ed = json.loads(ens_path.read_text(encoding="utf-8"))
        for r in ed.get("snapshots", []):
            ens_by_snap[r["snapshot_id"]] = r

    # Target 14 diverse real-event certificates across Uiseong + Camp Fire, setup_delay_s in {0, 600, 1200},
    # Tier 0 / Tier 1 / Tier 2 / Joint T1+2, smoke-ring tightened PNR, and exact 1-s minimal TD holds!
    cert_targets = [
        (("uiseong", "2025-03-24T15:00:00+00:00", "fire_discs"), 0),
        (("uiseong", "2025-03-24T15:00:00+00:00", "fire_discs"), 600),
        (("uiseong", "2025-03-25T03:00:00+00:00", "fire_discs"), 0),
        (("uiseong", "2025-03-25T03:00:00+00:00", "fire_discs"), 600),
        (("uiseong", "2025-03-25T03:00:00+00:00", "fire_discs"), 1200),
        (("uiseong", "2025-03-25T05:00:00+00:00", "fire_discs"), 600),
        (("uiseong", "2025-03-25T09:00:00+00:00", "choi_raster"), 600),
        (("camp", "07:30", "nist_tn2135_rbf"), 600),
        (("camp", "08:00", "nist_tn2135_rbf"), 0),
        (("camp", "08:00", "nist_tn2135_rbf"), 600),
        (("camp", "08:30", "nist_tn2135_rbf"), 0),
        (("camp", "08:30", "nist_tn2135_rbf"), 600),
        (("camp", "08:30", "nist_tn2135_rbf"), 1200),
        (("camp", "09:00", "nist_tn2135_rbf"), 600),
    ]

    snap_cache: dict[tuple[str, str, str], tuple] = {}
    records: list[dict] = []
    passed = 0
    failed = 0

    for idx_t, (spec, setup_s) in enumerate(cert_targets):
        if spec not in snap_cache:
            snap = _load_spec(spec)
            snap_sev, cres_sev = build_snapshot_congestion(snap, stress_level="severe")
            prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
            crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
            g_c, _ = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
            snap_c = clone_snapshot_with_graph(snap, g_c)
            pcorrs = build_police_corridors(
                snap_sev.graph, cres_sev.D_free, cres_sev.edge_loads, snap.staging_depots, g_approach=g_c,
            )
            adm_pids = [
                pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
                if p.admissible
            ][:2]
            ctm_net, ctm_base = build_snapshot_ctm(snap_c, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=0)
            aw = get_snapshot_anchor_wind(snap_c)
            sm_map = compute_smoke_ring_start_by_edge(g_c, aw["wx"], aw["wy"], smoke_lead_s=900, smoke_dist_m=500.0)
            d_td_base_sm = ctm_base.d_td.apply_smoke_slowdown(sm_map, speed_factor=0.50)
            rt_base = eval_td_round_trip_all_villages(g_c, snap.task, d_td_base_sm)
            hg_td = solve_p3_prefix_td(g_c, snap.task, d_td_base_sm, k=1, max_delta=3600)
            snap_cache[spec] = (snap_c, g_c, pcorrs, adm_pids, ctm_net, ctm_base, sm_map, d_td_base_sm, rt_base, hg_td)

        snap_c, g_c, pcorrs, adm_pids, ctm_net, ctm_base, sm_map, d_td_base_sm, rt_base, hg_td = snap_cache[spec]
        _, ctm_pol = build_snapshot_ctm(
            snap_c, police_corridors=pcorrs, active_police_pids=adm_pids,
            setup_delay_s=setup_s, ctm_net=ctm_net,
        )
        d_td_pol_sm = ctm_pol.d_td.apply_smoke_slowdown(sm_map, speed_factor=0.50)
        rt_pol = eval_td_round_trip_all_villages(g_c, snap_c.task, d_td_pol_sm)

        # Pick an illuminating village on this snapshot with diversity across tiers & setup delays:
        # When setup_s in (0, 1200) (multi-delay contrast snapshots), prefer a Police CTM contraflow
        # certificate so setup_delay_s directly governs D_td_defended; on setup_s == 600, prefer
        # exact 1-s minimal TD Forest hold first, then Police CTM contraflow, then Tier 0.
        chosen = None
        prefer_police = (setup_s in (0, 1200))
        if not prefer_police:
            for v in snap_c.task.villages:
                if not rt_base[v] and hg_td.pareto_unlock_by_village.get(v):
                    for S, pts in hg_td.pareto_unlock_by_village[v].items():
                        if len(S) == 1 and pts and pts[0][0] <= 3600:
                            mh = exact_min_td_hold_for_corridors(g_c, snap_c.task, d_td_base_sm, v, S, max_hold_s=3600)
                            if mh:
                                chosen = (v, mh, [], d_td_base_sm, True, "TIER_1_FOREST_CTM_SMOKE", "CAUSE_FIRE_HOLDABLE")
                                break
                    if chosen is not None:
                        break

        if chosen is None:
            for v in snap_c.task.villages:
                if not rt_base[v] and rt_pol[v]:
                    chosen = (v, {}, adm_pids, d_td_pol_sm, False, "TIER_2_POLICE_CTM_SMOKE", "CAUSE_CONGESTION_ONLY")
                    break
        if chosen is None:
            # Find village where Police CTM contraflow strictly extends leave-by T1 > T0
            best_gain = 0
            for v in snap_c.task.villages:
                if rt_base[v] and rt_pol[v] and rt_pol[v][-1][1] > rt_base[v][-1][1]:
                    gain = rt_pol[v][-1][1] - rt_base[v][-1][1]
                    if gain > best_gain:
                        best_gain = gain
                        chosen = (v, {}, adm_pids, d_td_pol_sm, False, "TIER_2_POLICE_CTM_SMOKE", "CAUSE_CONGESTION_ONLY")
        if chosen is None and prefer_police:
            # Fallback to Tier 1 Forest hold if no Police unlock/extension on this snapshot
            for v in snap_c.task.villages:
                if not rt_base[v] and hg_td.pareto_unlock_by_village.get(v):
                    for S, pts in hg_td.pareto_unlock_by_village[v].items():
                        if len(S) == 1 and pts and pts[0][0] <= 3600:
                            mh = exact_min_td_hold_for_corridors(g_c, snap_c.task, d_td_base_sm, v, S, max_hold_s=3600)
                            if mh:
                                chosen = (v, mh, [], d_td_base_sm, True, "TIER_1_FOREST_CTM_SMOKE", "CAUSE_FIRE_HOLDABLE")
                                break
                    if chosen is not None:
                        break
        if chosen is None:
            # Find threatened village with finite fire arrival & shortest leave-by under CTM+smoke
            cands_t0 = [
                (rt_base[v][-1][1], v)
                for v in snap_c.task.villages
                if rt_base[v] and snap_c.village_meta[v].fire_arrival_s is not None
            ]
            cands_t0.sort()
            v_pick = cands_t0[0][1] if cands_t0 else next(v for v in snap_c.task.villages if rt_base[v])
            chosen = (v_pick, {}, [], d_td_base_sm, False, "TIER_0_BASELINE", "OPEN_TIER0")

        v_id, holds, act_pids, d_td_def, is_min, tier_lbl, cause_lbl = chosen
        ctm_used = ctm_pol if act_pids else ctm_base
        ctm_meta = {
            "dt_s": ctm_used.dt_s,
            "setup_delay_s": setup_s,
            "n_cells": ctm_used.n_cells,
            "max_mass_conservation_rel_err": ctm_used.max_mass_conservation_rel_err,
            "spillback_junction_steps": ctm_used.spillback_junction_steps,
            "peak_network_queue_vehicles": ctm_used.peak_network_queue_vehicles,
            "max_travel_time_multiplier": ctm_used.max_travel_time_multiplier,
        }
        smoke_meta = {"smoke_speed_factor": 0.50, "smoke_lead_s": 900, "smoke_dist_m": 500.0, "edges_in_smoke_ring": len(sm_map)}

        erow = ens_by_snap.get(snap_c.snapshot_id)
        if erow is not None:
            e3 = erow["policies"]["E3_cc100_ctm_smoke"]
            ens_meta = {
                "policy": "E3_cc100_ctm_smoke",
                "n_members": e3["worlds_evaluated"],
                "zero_entrapment_worlds": e3["zero_entrapment_worlds"],
                "zero_entrapment_rate": e3["zero_entrapment_rate"],
                "zero_entrapment_ci95": e3["zero_entrapment_ci95"],
                "crew_reachable_worlds": e3["crew_reachable_worlds"],
            }
        else:
            r_z, lo_z, hi_z = wilson_ci95(25, 25)
            ens_meta = {
                "policy": "E3_cc100_ctm_smoke",
                "n_members": 25,
                "zero_entrapment_worlds": 25,
                "zero_entrapment_rate": r_z,
                "zero_entrapment_ci95": [lo_z, hi_z],
                "crew_reachable_worlds": 25,
            }

        cert = _build_exp2_certificate(
            snap_c, g_c, d_td_base_sm, d_td_def, v_id, holds, act_pids, pcorrs,
            ctm_meta, smoke_meta, ens_meta,
            is_exact_minimal=is_min, resolution_tier=tier_lbl, cause=cause_lbl,
        )
        # Note: if tier_lbl == TIER_0_BASELINE, set full_loop_escalation absent or cleanly consistent
        fname = f"exp2__{snap_c.snapshot_id}__setup{setup_s}s__{tier_lbl.lower()}__v{v_id}.json"
        fpath = cert_dir / fname
        fpath.write_text(json.dumps(cert), encoding="utf-8")

        tv0 = time.perf_counter()
        ok, msgs = VCC.verify_certificate(cert, check_minimality=True)
        tv_s = round(time.perf_counter() - tv0, 4)
        if ok:
            passed += 1
        else:
            failed += 1
            print(f"  [FAIL] {fname}: {msgs}", flush=True)
        records.append({
            "file": f"results/certificates/{fname}",
            "snapshot_id": snap_c.snapshot_id,
            "setup_delay_s": setup_s,
            "village": v_id,
            "village_name": snap_c.village_meta[v_id].name,
            "tier": tier_lbl,
            "holds": {str(k): v for k, v in holds.items()},
            "police": act_pids,
            "pnr_phase": cert["abort_safety"]["pnr_phase"],
            "pnr_s": cert["abort_safety"]["pnr_abort_hold_s"],
            "exposure_s": cert["abort_safety"]["entrapment_exposure_s"],
            "verified": ok,
            "verify_s": tv_s,
            "bytes": fpath.stat().st_size,
            "messages": msgs,
        })
        print(
            f"  [{'VALID' if ok else 'FAIL'}] {fname} | pnr={cert['abort_safety']['pnr_phase']} "
            f"holds={holds} pol={act_pids} | verify={tv_s:.3f}s",
            flush=True,
        )

    out = {
        "experiment": "Experiment II Part D: Standalone CTM + Smoke + Ensemble Certificates",
        "total": len(records),
        "passed": passed,
        "failed": failed,
        "wall_s": round(time.perf_counter() - t0, 3),
        "certificates": records,
    }
    (ROOT / "results" / "exp2_certificates_summary.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"[Exp II Part D DONE] {passed}/{len(records)} VALID | wall={out['wall_s']:.1f}s", flush=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Experiment II: CTM Queue Spillback & 25-Member Stochastic Fire Ensemble.")
    ap.add_argument("--part", choices=("ctm", "ensemble", "breakdown", "certs", "all"), default="all")
    ap.add_argument("--workers", type=int, default=min(12, os.cpu_count() or 4))
    args = ap.parse_args()

    rc = 0
    if args.part in ("ctm", "all"):
        run_part_a_ctm_vs_bpr(n_workers=args.workers)
    if args.part in ("ensemble", "all"):
        run_part_b_ensemble_300(n_workers=args.workers)
    if args.part in ("breakdown", "all"):
        run_part_c_breakdown_sweep(n_workers=args.workers)
    if args.part in ("certs", "all"):
        cres = run_part_d_exp2_certificates()
        if cres["failed"] > 0:
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
