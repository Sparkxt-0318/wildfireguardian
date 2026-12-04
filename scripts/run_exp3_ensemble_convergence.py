#!/usr/bin/env python3
"""Experiment III Part A: Scenario-Optimization Sample Complexity Sweep (M in {10, 25, 50, 100}).

Across 4 high-intensity real wildfire snapshots:
  - Uiseong-Andong 2025-03-25 12:00 KST (fire_discs)
  - Uiseong-Andong 2025-03-25 18:00 KST (choi_raster)
  - Camp Fire / Paradise 2018-11-08 08:00 PST (nist_tn2135_rbf)
  - Camp Fire / Paradise 2018-11-08 09:00 PST (nist_tn2135_rbf)

Evaluates E3_cc100 (Quantile Envelope + Dynamic CTM + Smoke Ring + Green Pre-Staging)
calibrated on M in {10, 25, 50, 100} stochastic members (plus static E2 M=0 reference)
and tested on a fixed held-out set of 200 unseen OOS worlds per snapshot (800 OOS worlds total).

Measures OOS entrapment rate (with 95% Wilson CI), OOS realized residents picked up,
optimism gap, crew reachability, calibration wall-clock time vs M, and empirical O(1/M)
scenario-optimization convergence.

Output:
  results/exp3_ensemble_convergence.json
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

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.abort_safety import build_conservative_escape_graph
from src.corridors import build_corridors_g3_reach_aware
from src.ctm_traffic import (
    CTMNetwork,
    EscapeOracleTD,
    TimeDependentTravelTimes,
    build_snapshot_ctm,
    eval_td_round_trip_all_villages,
    run_ctm_simulation,
    solve_fleet_schedule_td,
    verify_trips_on_td_world,
)
from src.data_loader import RealSnapshot, load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.fire_ensemble import (
    _crew_corridor_reach_from_dist,
    _police_corridor_reach_from_dist,
    _staging_node_arrivals_td,
    build_ensemble_quantile_escape_envelope,
    generate_fire_ensemble,
    select_green_ensemble_hubs,
    wilson_ci95,
)
from src.fleet import CREW_REACH_BUFFER_S, FleetConfig, FleetContext, compute_crew_reachability
from src.model import INF_TIME
from src.robust_envelope import (
    attach_fixed_corridor_partition,
    compute_crew_node_arrivals,
    scale_snapshot_fire_speed,
)
from src.solvers import solve_p3_parametric
from src.traffic_contraflow import (
    POLICE_REACH_BUFFER_S,
    apply_police_contraflow,
    build_police_corridors,
    build_snapshot_congestion,
    clone_snapshot_with_graph,
)

FOUR_HIGH_INTENSITY_SPECS: list[tuple[str, str, str]] = [
    ("uiseong", "2025-03-25T03:00:00+00:00", "fire_discs"),
    ("uiseong", "2025-03-25T09:00:00+00:00", "choi_raster"),
    ("camp", "08:00", "nist_tn2135_rbf"),
    ("camp", "09:00", "nist_tn2135_rbf"),
]

M_GRID: tuple[int, ...] = (10, 25, 50, 100)
N_OOS_PER_SNAP = 200
CAL_BASE_SEED = 2026000
OOS_BASE_SEED = 2026000 + 2999999  # Disjoint held-out seed block


def _peak_rss_mb() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(ru / (1024.0 * 1024.0) if sys.platform == "darwin" else ru / 1024.0, 2)


def _load_spec(spec: tuple[str, str, str]) -> RealSnapshot:
    ev, arg, src = spec
    if ev == "uiseong":
        return load_uiseong_andong_snapshot(arg, source=src, tau_load=600)
    return load_camp_fire_snapshot(arg, tau_load=600)


def _world_ctm_network(ctm_net_nom: CTMNetwork, gm) -> CTMNetwork:
    w_cells = [
        type(c)(
            cell_id=c.cell_id,
            edges=c.edges,
            start_node=c.start_node,
            end_node=c.end_node,
            length_m=c.length_m,
            eff_length_m=c.eff_length_m,
            v_free_ms=c.v_free_ms,
            w_back_ms=c.w_back_ms,
            q_cap_vps=c.q_cap_vps,
            n_jam=c.n_jam,
            road_class=c.road_class,
            fire_block_s=min((gm.B[e][0][0] if gm.B[e] else INF_TIME) for e in c.edges),
            is_sink=c.is_sink,
        )
        for c in ctm_net_nom.cells
    ]
    return CTMNetwork(
        cells=w_cells,
        edge_to_cell=ctm_net_nom.edge_to_cell,
        origin_cell_demand=ctm_net_nom.origin_cell_demand,
        origin_cell_fire_s={
            cid: (gm.VBlock[c.start_node][0][0] if gm.VBlock[c.start_node] else INF_TIME)
            for cid, c in enumerate(w_cells)
            if cid in ctm_net_nom.origin_cell_demand
        },
        adj_out=ctm_net_nom.adj_out,
        adj_in=ctm_net_nom.adj_in,
        dt_s=ctm_net_nom.dt_s,
        H=ctm_net_nom.H,
        total_demand_vehicles=ctm_net_nom.total_demand_vehicles,
    )


def _run_snapshot_convergence(args_tuple: tuple[tuple[str, str, str], int, tuple[int, ...]]) -> dict:
    spec, n_oos, m_grid = args_tuple
    t0_total = time.perf_counter()
    snap = _load_spec(spec)
    sh_set = set(snap.task.shelters)
    setup_delay_s = 600
    smoke_lead_s = 900
    smoke_dist_m = 500.0
    smoke_speed_factor = 0.50
    spot_dist_range_m = (500.0, 2000.0)

    cfg = FleetConfig(
        F=2, C_van=8, K=2, shelter_constrained=True,
        priority_mode="trapped_equity_first", dispatcher="milp",
        ilp_time_cap_s=3.0, crew_reachability_filter=True,
    )

    # 1. Fixed nominal corridor partition (G3r_1000m), static severe BPR, Police corridors, CTM topology
    snap_sev, cres_sev = build_snapshot_congestion(snap, stress_level="severe")
    g_free_raw = snap.graph
    prot = set(snap.task.villages) | sh_set | set(snap.staging_depots)
    crew_tn_nom = compute_crew_node_arrivals(g_free_raw, snap.staging_depots)
    g_free_c, _ = build_corridors_g3_reach_aware(g_free_raw, 1000.0, crew_tn_nom, CREW_REACH_BUFFER_S, prot)
    snap_c = clone_snapshot_with_graph(snap, g_free_c)

    g_sev_c = attach_fixed_corridor_partition(snap_sev.graph, g_free_c)
    snap_sev_c = clone_snapshot_with_graph(snap_sev, g_sev_c)
    pcorrs = build_police_corridors(
        g_sev_c, cres_sev.D_free, cres_sev.edge_loads, snap.staging_depots, g_approach=g_free_c,
    )
    adm_pids_ranked = [
        pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
        if p.admissible
    ]
    ctm_net_nom, _ = build_snapshot_ctm(
        snap_c, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s,
    )

    # Shared threatened village pool (identical to Experiment II)
    e1_pids = adm_pids_ranked[:2]
    g_e1_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e1_pids) if e1_pids else g_sev_c
    snap_e1_pol = clone_snapshot_with_graph(snap_sev_c, g_e1_pol)
    hg_e1 = solve_p3_parametric(g_e1_pol, snap.task, k=2, max_delta=3600)
    ctx_e1 = FleetContext(snap_e1_pol, g_e1_pol, hg_e1, cfg)
    threatened_pool = list(ctx_e1.threatened_villages)

    # Nominal P3 hypergraph for candidate Forest corridors (same across all M)
    hg_nom_free = solve_p3_parametric(g_free_c, snap.task, k=2, max_delta=3600)
    cand_cids: list[int] = []
    seen_c: set[int] = set()
    cid_impact: dict[int, float] = {}
    for v in threatened_pool:
        dem_v = float(snap.village_meta[v].demand_residents)
        for h in hg_nom_free.hyperedges_by_village.get(v, ()):
            for c in h.corridors:
                if c not in seen_c:
                    seen_c.add(c)
                    cand_cids.append(c)
                cid_impact[c] = cid_impact.get(c, 0.0) + dem_v
    top_cids = sorted(cand_cids, key=lambda c: (-cid_impact.get(c, 0.0), c))[:24]

    # 2. Plan Static E2 Reference (M=0 stochastic members, Sprint 6 2.0x static BPR PNR)
    t0_e2 = time.perf_counter()
    snap_2x = scale_snapshot_fire_speed(snap_sev_c, 2.0)
    g_2x_c = attach_fixed_corridor_partition(snap_2x.graph, g_free_c)
    cr_2x = compute_crew_reachability(g_2x_c, snap.staging_depots)
    adm_c_2x = {cid for cid, info in cr_2x.items() if info.get("reachable_with_buffer")}
    e2_pids = [
        pid for pid in adm_pids_ranked
        if all((not g_2x_c.B[e] or g_2x_c.B[e][0][0] >= (pcorrs[pid].police_travel_s or 0) + POLICE_REACH_BUFFER_S) for e in pcorrs[pid].edges)
    ][:2]
    g_e2_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e2_pids) if e2_pids else g_sev_c
    hg_e2 = solve_p3_parametric(g_e2_pol, snap.task, k=2, max_delta=3600)
    e2_imp: dict[int, float] = {}
    for v in threatened_pool:
        dem_v = float(snap.village_meta[v].demand_residents)
        for h in hg_e2.hyperedges_by_village.get(v, ()):
            for c in h.corridors:
                if c in adm_c_2x:
                    e2_imp[c] = e2_imp.get(c, 0.0) + dem_v
    e2_holds = {c: 3600 for c in sorted(e2_imp, key=lambda c: (-e2_imp[c], c))[:2]}
    g_e2_def = g_e2_pol.apply_defense(e2_holds) if e2_holds else g_e2_pol
    g_env_s6 = build_conservative_escape_graph(g_e2_pol, accel_alpha=2.0, early_shift_s=0, t_now=0)
    d_td_s6_static = TimeDependentTravelTimes(D_base=list(g_e2_pol.D), H=g_e2_pol.H)
    oracle_s6 = EscapeOracleTD(g_env_s6, sh_set, d_td_s6_static)
    e2_hubs = select_green_ensemble_hubs(snap_sev_c, g_env_s6, d_td_s6_static, n_vans=cfg.F)
    sched_e2 = solve_fleet_schedule_td(
        snap_sev_c, g_e2_def, TimeDependentTravelTimes(D_base=list(g_e2_def.D), H=g_e2_def.H), cfg,
        trapped_villages={v for v in threatened_pool if not hg_e2.baseline_vdep.get(v)},
        escape_oracle=oracle_s6, max_entrapment_exposure_s=0,
        start_nodes=e2_hubs, target_villages=threatened_pool,
    )
    e2_cal_s = round(time.perf_counter() - t0_e2, 4)

    # 3. Calibrate E3_cc100 for each M in {10, 25, 50, 100} and record exact wall-clock breakdown
    calibrated_policies: dict[str, dict] = {
        "E2_static_M0": {
            "M": 0,
            "holds": e2_holds,
            "pids": e2_pids,
            "trips": sched_e2.trips,
            "planned_res": sched_e2.residents_transported,
            "planned_trips": len(sched_e2.trips),
            "hubs": e2_hubs,
            "timing": {"ensemble_gen_s": 0.0, "ctm_sim_s": 0.0, "envelope_plan_s": e2_cal_s, "total_cal_s": e2_cal_s},
            "in_sample_ze": None,
        }
    }

    anchor_wind = None
    for M in m_grid:
        t_m0 = time.perf_counter()
        aw, cal_worlds = generate_fire_ensemble(
            snap_c, n_members=M, base_seed=CAL_BASE_SEED,
            spot_dist_range_m=spot_dist_range_m,
            smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
            smoke_speed_factor=smoke_speed_factor,
        )
        anchor_wind = aw
        t_gen = time.perf_counter() - t_m0

        t_ctm0 = time.perf_counter()
        cal_dtds: list[TimeDependentTravelTimes] = []
        for w in cal_worlds:
            w_net = _world_ctm_network(ctm_net_nom, w.graph)
            c_res = run_ctm_simulation(
                w.graph, w_net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s,
            )
            cal_dtds.append(c_res.d_td.apply_smoke_slowdown(w.smoke_start_by_edge, speed_factor=smoke_speed_factor))
        t_ctm = time.perf_counter() - t_ctm0

        t_env0 = time.perf_counter()
        g_env_100, d_td_env_100 = build_ensemble_quantile_escape_envelope(
            cal_worlds, cal_dtds, quantile_rank_from_worst=0, base_graph_template=g_free_c,
        )
        oracle_100 = EscapeOracleTD(g_env_100, sh_set, d_td_env_100)
        e3_hubs = select_green_ensemble_hubs(snap_c, g_env_100, d_td_env_100, n_vans=cfg.F)

        cal_dists = [
            _staging_node_arrivals_td(cal_worlds[m].graph, cal_dtds[m], snap.staging_depots)
            for m in range(M)
        ]

        # Police screening: >= 95% survival (matches >=24/25 = 96% at M=25, 10/10 at M=10, 48/50 at M=50, 95/100 at M=100)
        pol_min_ok = math.ceil(0.95 * M)
        e3_pids: list[int] = []
        for pid in adm_pids_ranked[:8]:
            pinfo = pcorrs[pid]
            ok_cnt = sum(
                1 for m in range(M)
                if _police_corridor_reach_from_dist(cal_worlds[m].graph, cal_dists[m], pinfo)[0]
            )
            if ok_cnt >= pol_min_ok:
                e3_pids.append(pid)
                if len(e3_pids) >= 2:
                    break

        # Forest screening: 100% survival across all M calibration worlds
        e3_holds: dict[int, int] = {}
        for c in top_cids:
            ok_cnt = sum(
                1 for m in range(M)
                if _crew_corridor_reach_from_dist(cal_worlds[m].graph, cal_dists[m], c)[0]
            )
            if ok_cnt == M:
                e3_holds[c] = 3600
                if len(e3_holds) >= 2:
                    break

        g_env_100_def = g_env_100.apply_defense(e3_holds) if e3_holds else g_env_100
        rt_e3_base = eval_td_round_trip_all_villages(g_env_100, snap.task, d_td_env_100)
        tr_e3 = {v for v in threatened_pool if not rt_e3_base.get(v)}
        sched_m = solve_fleet_schedule_td(
            snap_c, g_env_100_def, d_td_env_100, cfg,
            trapped_villages=tr_e3, escape_oracle=oracle_100,
            max_entrapment_exposure_s=0, start_nodes=e3_hubs, target_villages=threatened_pool,
        )
        t_env_plan = time.perf_counter() - t_env0
        t_cal_total = time.perf_counter() - t_m0

        # Quick in-sample verification on calibration worlds (unmitigated conservative upper bound check)
        in_sample_ze = 0
        for m in range(M):
            gm = cal_worlds[m].graph
            g_real_m = gm.apply_defense(e3_holds) if e3_holds else gm
            sim_m = verify_trips_on_td_world(g_real_m, cal_dtds[m], sched_m.trips, sh_set, snap.task.tau_load)
            if sim_m["zero_entrapment"]:
                in_sample_ze += 1

        calibrated_policies[f"E3_cc100_M{M}"] = {
            "M": M,
            "holds": e3_holds,
            "pids": e3_pids,
            "trips": sched_m.trips,
            "planned_res": sched_m.residents_transported,
            "planned_trips": len(sched_m.trips),
            "hubs": e3_hubs,
            "timing": {
                "ensemble_gen_s": round(t_gen, 3),
                "ctm_sim_s": round(t_ctm, 3),
                "envelope_plan_s": round(t_env_plan, 3),
                "total_cal_s": round(t_cal_total, 3),
            },
            "in_sample_ze": in_sample_ze,
        }
        # Free large calibration objects before next M
        del cal_worlds, cal_dtds, cal_dists

    # 4. Generate fixed held-out set of `n_oos = 200` unseen OOS worlds & evaluate ALL calibrated policies
    t0_oos = time.perf_counter()
    _, oos_worlds = generate_fire_ensemble(
        snap_c, n_members=n_oos, base_seed=OOS_BASE_SEED,
        spot_dist_range_m=spot_dist_range_m,
        smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
        smoke_speed_factor=smoke_speed_factor,
    )

    # Precompute base OOS world physics once and reuse across all M in {0, 10, 25, 50, 100}!
    # Also cache Police-modified CTM+smoke per (world_idx, surv_pids) to keep runtime tight.
    oos_results_by_policy: dict[str, dict] = {}
    per_pol_rows: dict[str, list[dict]] = {pk: [] for pk in calibrated_policies}

    for m, wm in enumerate(oos_worlds):
        gm = wm.graph
        w_net = _world_ctm_network(ctm_net_nom, gm)
        c_base = run_ctm_simulation(
            gm, w_net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s,
        )
        dtd_base = c_base.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=smoke_speed_factor)
        dist_base = _staging_node_arrivals_td(gm, dtd_base, snap.staging_depots)
        or_base = EscapeOracleTD(gm, sh_set, dtd_base)

        pol_cache: dict[tuple[int, ...], tuple[TimeDependentTravelTimes, list[int], EscapeOracleTD]] = {
            (): (dtd_base, dist_base, or_base)
        }

        for pk, pinfo in calibrated_policies.items():
            holds = pinfo["holds"]
            pids = pinfo["pids"]
            trips = pinfo["trips"]

            surv_pids = tuple(
                pid for pid in pids
                if _police_corridor_reach_from_dist(gm, dist_base, pcorrs[pid])[0]
            )
            if surv_pids not in pol_cache:
                c_pol = run_ctm_simulation(
                    gm, w_net, police_corridors=pcorrs,
                    active_police_pids=list(surv_pids), setup_delay_s=setup_delay_s,
                )
                dtd_p = c_pol.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=smoke_speed_factor)
                dist_p = _staging_node_arrivals_td(gm, dtd_p, snap.staging_depots)
                or_p = EscapeOracleTD(gm, sh_set, dtd_p)
                pol_cache[surv_pids] = (dtd_p, dist_p, or_p)

            dtd_real, dist_real, esc_or = pol_cache[surv_pids]
            surv_holds = {
                cid: dh for cid, dh in holds.items()
                if _crew_corridor_reach_from_dist(gm, dist_real, cid)[0]
            }
            all_crews_ok = (len(surv_holds) == len(holds)) and (len(surv_pids) == len(pids))
            g_real = gm.apply_defense(surv_holds) if surv_holds else gm
            sim = verify_trips_on_td_world(
                g_real, dtd_real, trips, sh_set, snap.task.tau_load, escape_oracle_true=esc_or,
            )
            per_pol_rows[pk].append({
                "member_id": m,
                "zero_entrapment": sim["zero_entrapment"],
                "entrapments": sim["entrapments"],
                "planned_trips": sim["planned_trips"],
                "completed_trips": sim["completed_trips"],
                "completed_residents": sim["completed_residents"],
                "safe_aborts": sim["safe_aborts"],
                "all_crews_reachable": all_crews_ok,
            })

    oos_eval_s = round(time.perf_counter() - t0_oos, 3)

    for pk, pinfo in calibrated_policies.items():
        rows = per_pol_rows[pk]
        n_w = len(rows)
        n_ze = sum(1 for r in rows if r["zero_entrapment"])
        n_ent_w = n_w - n_ze
        n_crew_ok = sum(1 for r in rows if r["all_crews_reachable"])
        tot_ent = sum(r["entrapments"] for r in rows)
        tot_trips = sum(r["planned_trips"] for r in rows)
        tot_aborts = sum(r["safe_aborts"] for r in rows)
        res_vals = [r["completed_residents"] for r in rows]
        mean_res = float(np.mean(res_vals)) if res_vals else 0.0
        planned_res = int(pinfo["planned_res"])
        opt_gap = round((planned_res - mean_res) / planned_res, 5) if planned_res > 0 else 0.0

        ent_r, ent_lo, ent_hi = wilson_ci95(n_ent_w, n_w)
        ze_r, ze_lo, ze_hi = wilson_ci95(n_ze, n_w)
        cr_r, cr_lo, cr_hi = wilson_ci95(n_crew_ok, n_w)

        oos_results_by_policy[pk] = {
            "M": pinfo["M"],
            "planned_residents": planned_res,
            "planned_trips": int(pinfo["planned_trips"]),
            "assigned_forest_holds": {str(k): v for k, v in pinfo["holds"].items()},
            "assigned_police_pids": list(pinfo["pids"]),
            "green_hubs": list(pinfo["hubs"]),
            "in_sample_ze_worlds": pinfo["in_sample_ze"],
            "calibration_timing": pinfo["timing"],
            "oos_worlds": n_w,
            "oos_entrapped_worlds": n_ent_w,
            "oos_entrapment_rate": ent_r,
            "oos_entrapment_ci95": [ent_lo, ent_hi],
            "oos_zero_entrapment_worlds": n_ze,
            "oos_zero_entrapment_rate": ze_r,
            "oos_zero_entrapment_ci95": [ze_lo, ze_hi],
            "oos_total_entrapments": tot_ent,
            "oos_total_trips_simulated": tot_trips,
            "oos_total_safe_aborts": tot_aborts,
            "oos_crew_reachable_worlds": n_crew_ok,
            "oos_crew_reachable_rate": cr_r,
            "oos_crew_reachable_ci95": [cr_lo, cr_hi],
            "oos_realized_residents_mean": round(mean_res, 2),
            "oos_realized_residents_median": round(float(np.median(res_vals)), 2) if res_vals else 0.0,
            "oos_realized_residents_p10": round(float(np.percentile(res_vals, 10)), 2) if res_vals else 0.0,
            "oos_optimism_gap": opt_gap,
        }

    return {
        "snapshot_id": snap.snapshot_id,
        "event": snap.event,
        "issue_label": snap.issue_label,
        "anchor_wind": anchor_wind,
        "n_oos_worlds": n_oos,
        "oos_eval_s": oos_eval_s,
        "total_wall_s": round(time.perf_counter() - t0_total, 3),
        "peak_rss_mb": _peak_rss_mb(),
        "by_M": oos_results_by_policy,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Experiment III Part A: Scenario-Optimization Sample Complexity Sweep.")
    ap.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 4))
    ap.add_argument("--n-oos", type=int, default=N_OOS_PER_SNAP)
    args = ap.parse_args()

    t0 = time.perf_counter()
    print(
        f"[Exp III Part A] Scenario-Optimization Convergence Sweep: M in {list(M_GRID)} | "
        f"{len(FOUR_HIGH_INTENSITY_SPECS)} snapshots x {args.n_oos} OOS worlds = "
        f"{len(FOUR_HIGH_INTENSITY_SPECS) * args.n_oos} OOS worlds | workers={args.workers}",
        flush=True,
    )

    tasks = [(spec, args.n_oos, M_GRID) for spec in FOUR_HIGH_INTENSITY_SPECS]
    if args.workers > 1:
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            snap_results = list(ex.map(_run_snapshot_convergence, tasks))
    else:
        snap_results = [_run_snapshot_convergence(t) for t in tasks]

    # Pool across all 4 snapshots (800 OOS worlds total)
    policy_keys = ["E2_static_M0"] + [f"E3_cc100_M{M}" for M in M_GRID]
    pooled: dict[str, dict] = {}
    for pk in policy_keys:
        tot_w = sum(r["by_M"][pk]["oos_worlds"] for r in snap_results)
        tot_ent_w = sum(r["by_M"][pk]["oos_entrapped_worlds"] for r in snap_results)
        tot_ze = sum(r["by_M"][pk]["oos_zero_entrapment_worlds"] for r in snap_results)
        tot_ent_ev = sum(r["by_M"][pk]["oos_total_entrapments"] for r in snap_results)
        tot_trips = sum(r["by_M"][pk]["oos_total_trips_simulated"] for r in snap_results)
        tot_aborts = sum(r["by_M"][pk]["oos_total_safe_aborts"] for r in snap_results)
        tot_crew_ok = sum(r["by_M"][pk]["oos_crew_reachable_worlds"] for r in snap_results)
        sum_plan = sum(r["by_M"][pk]["planned_residents"] for r in snap_results)
        sum_real = sum(r["by_M"][pk]["oos_realized_residents_mean"] for r in snap_results)
        cal_times = [r["by_M"][pk]["calibration_timing"]["total_cal_s"] for r in snap_results]
        gen_times = [r["by_M"][pk]["calibration_timing"]["ensemble_gen_s"] for r in snap_results]
        ctm_times = [r["by_M"][pk]["calibration_timing"]["ctm_sim_s"] for r in snap_results]
        env_times = [r["by_M"][pk]["calibration_timing"]["envelope_plan_s"] for r in snap_results]

        ent_r, ent_lo, ent_hi = wilson_ci95(tot_ent_w, tot_w)
        ze_r, ze_lo, ze_hi = wilson_ci95(tot_ze, tot_w)
        cr_r, cr_lo, cr_hi = wilson_ci95(tot_crew_ok, tot_w)
        trip_r, trip_lo, trip_hi = wilson_ci95(tot_ent_ev, tot_trips)
        opt_gap = round((sum_plan - sum_real) / sum_plan, 5) if sum_plan > 0 else 0.0
        M_val = snap_results[0]["by_M"][pk]["M"]

        # Scenario-optimization effective complexity d_hat = (M + 1) * eps_hat
        eff_d = round((M_val + 1) * ent_r, 4) if M_val > 0 else None

        pooled[pk] = {
            "M": M_val,
            "oos_worlds": tot_w,
            "oos_entrapped_worlds": tot_ent_w,
            "oos_entrapment_rate": ent_r,
            "oos_entrapment_ci95": [ent_lo, ent_hi],
            "oos_zero_entrapment_worlds": tot_ze,
            "oos_zero_entrapment_rate": ze_r,
            "oos_zero_entrapment_ci95": [ze_lo, ze_hi],
            "oos_total_entrapments": tot_ent_ev,
            "oos_total_trips_simulated": tot_trips,
            "oos_trip_entrapment_rate": trip_r,
            "oos_trip_entrapment_ci95": [trip_lo, trip_hi],
            "oos_total_safe_aborts": tot_aborts,
            "oos_crew_reachable_worlds": tot_crew_ok,
            "oos_crew_reachable_rate": cr_r,
            "oos_crew_reachable_ci95": [cr_lo, cr_hi],
            "planned_residents_sum_4snaps": sum_plan,
            "oos_realized_residents_sum_4snaps": round(sum_real, 2),
            "oos_optimism_gap": opt_gap,
            "cal_wall_mean_s": round(float(np.mean(cal_times)), 3),
            "cal_wall_median_s": round(float(np.median(cal_times)), 3),
            "cal_wall_max_s": round(float(np.max(cal_times)), 3),
            "cal_breakdown_mean_s": {
                "ensemble_gen_s": round(float(np.mean(gen_times)), 3),
                "ctm_sim_s": round(float(np.mean(ctm_times)), 3),
                "envelope_plan_s": round(float(np.mean(env_times)), 3),
            },
            "effective_support_complexity_d_hat": eff_d,
        }

    # Empirical O(1/M) scaling fit over positive OOS rates (and Calafiore-Campi d/(M+1) check)
    ms_pos = [M for M in M_GRID if pooled[f"E3_cc100_M{M}"]["oos_entrapment_rate"] > 0]
    eps_pos = [pooled[f"E3_cc100_M{M}"]["oos_entrapment_rate"] for M in ms_pos]
    power_law_exponent = None
    if len(ms_pos) >= 2:
        slope, intercept = np.polyfit(np.log(ms_pos), np.log(eps_pos), 1)
        power_law_exponent = round(float(-slope), 4)
    d_hats = [
        pooled[f"E3_cc100_M{M}"]["effective_support_complexity_d_hat"]
        for M in M_GRID
        if pooled[f"E3_cc100_M{M}"]["effective_support_complexity_d_hat"] is not None
    ]

    out = {
        "experiment": "Experiment III Part A: Scenario-Optimization Sample Complexity Sweep (M in {10, 25, 50, 100})",
        "m_grid": list(M_GRID),
        "n_snapshots": len(snap_results),
        "n_oos_per_snapshot": args.n_oos,
        "total_oos_worlds": len(snap_results) * args.n_oos,
        "cal_base_seed": CAL_BASE_SEED,
        "oos_base_seed": OOS_BASE_SEED,
        "wall_s": round(time.perf_counter() - t0, 3),
        "max_worker_peak_rss_mb": max(r["peak_rss_mb"] for r in snap_results),
        "scenario_optimization_fit": {
            "empirical_decay_exponent_beta_in_M_minus_beta": power_law_exponent,
            "mean_effective_support_d_hat": round(float(np.mean(d_hats)), 4) if d_hats else None,
            "max_effective_support_d_hat": round(float(np.max(d_hats)), 4) if d_hats else None,
            "throughput_ratio_M100_vs_M10": round(
                pooled["E3_cc100_M100"]["oos_realized_residents_sum_4snaps"]
                / max(1e-6, pooled["E3_cc100_M10"]["oos_realized_residents_sum_4snaps"]),
                4,
            ),
        },
        "pooled_800_oos": pooled,
        "snapshots": snap_results,
    }

    out_path = ROOT / "results" / "exp3_ensemble_convergence.json"
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print(f"\n[Exp III Part A DONE] wall={out['wall_s']:.1f}s | max RSS={out['max_worker_peak_rss_mb']} MB", flush=True)
    for pk in policy_keys:
        p = pooled[pk]
        print(
            f"  {pk:15s}: OOS entrap={p['oos_entrapped_worlds']:3d}/{p['oos_worlds']} "
            f"({p['oos_entrapment_rate']*100:5.2f}%, CI [{p['oos_entrapment_ci95'][0]*100:4.2f}, {p['oos_entrapment_ci95'][1]*100:4.2f}]%) | "
            f"res={p['oos_realized_residents_sum_4snaps']:6.1f}/{p['planned_residents_sum_4snaps']} "
            f"(gap={p['oos_optimism_gap']*100:4.1f}%) | cal={p['cal_wall_mean_s']:5.1f}s | d_hat={p['effective_support_complexity_d_hat']}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
