#!/usr/bin/env python3
"""Experiment IV Part A: 3rd Real Historical Wildfire Validation — 8 August 2023 Lahaina, Maui
(Coastal Grass-Wind Biome: invasive dry grass + Hurricane Dora ENE-to-WSW downslope wind +
ocean-pinched Honoapiilani Highway / Lahaina Bypass coastal bottleneck).

Full Tiers 0-2 Pipeline (exact parity with Uiseong-Andong & Camp Fire):
  1. Exact 5-Class Failure-Cause Diagnosis (mild 2x, severe 4x, gridlock 6x + Dynamic CTM)
     across all 3 historical replay snapshots (15:00 HST, 15:20 HST, 15:40 HST).
  2. G3r_1000m + P3 (k=2) + Exact MILP + Dynamic CTM queue spillback (including named
     corridor telemetry for Honoapiilani Hwy, Lahaina Bypass, Keawe St, Papalaua St,
     Front St, Lahainaluna Rd and Police contraflow setup_delay_s in {0, 600, 1200}s).
  3. 25-member calibration + 20 held-out OOS stochastic fire ensemble (75 cal + 60 OOS
     worlds across the 3 Lahaina snapshots) comparing E4 (Siloed Human), E1 (Nominal),
     E2 (Static 2.0x PNR), E3_cc95, E3_cc100 (Open-Loop Quantile + CTM + Smoke + Green),
     ClosedLoop_E2_300s, and ClosedLoop_E3_300s (5-min causal online replanning).
  4. Export and independently verify >= 18 standalone certificates
     (results/certificates/exp4__lahaina__*.json) using zero-solver-import
     verify_coupled_certificate.py (target: 100% [VALID]).

Output:
  results/exp4_lahaina_validation.json
  results/certificates/exp4__lahaina__*.json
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
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import verify_coupled_certificate as VCC
import run_exp3_closed_loop_replanning as CL
import run_exp3_topology_generalization as TG
from src.abort_safety import build_conservative_escape_graph
from src.corridors import build_corridors_g3_reach_aware
from src.ctm_traffic import (
    CTMNetwork,
    EscapeOracleTD,
    TimeDependentTravelTimes,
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
from src.data_loader import DWELL_SHELTER_S, RealSnapshot
from src.diagnosis import ALL_CAUSES, diagnose_snapshot
from src.fire_ensemble import (
    _crew_corridor_reach_from_dist,
    _police_corridor_reach_from_dist,
    _staging_node_arrivals_td,
    build_ensemble_quantile_escape_envelope,
    compute_smoke_ring_start_by_edge,
    generate_fire_ensemble,
    get_snapshot_anchor_wind,
    select_green_ensemble_hubs,
    wilson_ci95,
)
from src.fleet import CREW_REACH_BUFFER_S, FleetConfig, FleetContext, compute_crew_reachability, select_synergy
from src.lahaina_loader import LAHAINA_ISSUES_MIN, load_lahaina_snapshot
from src.model import INF_TIME
from src.robust_envelope import attach_fixed_corridor_partition, compute_crew_node_arrivals, scale_snapshot_fire_speed
from src.solvers import eval_round_trip_all_villages, solve_p3_parametric
from src.traffic_contraflow import (
    POLICE_REACH_BUFFER_S,
    apply_police_contraflow,
    build_police_corridors,
    build_snapshot_congestion,
    clone_snapshot_with_graph,
)

LAHAINA_SNAPSHOT_TIMES: tuple[str, ...] = ("15:00", "15:20", "15:40")
N_CAL = 25
N_OOS = 20
CAL_BASE_SEED = 5026000
OOS_BASE_SEED = 5026000 + 999983
SETUP_DELAY_S = 600
SMOKE_LEAD_S = 900
SMOKE_DIST_M = 500.0
SMOKE_SPEED_FACTOR = 0.50
SPOT_DIST_RANGE_M = (500.0, 2000.0)
TARGET_CERTS_PER_SNAP = 6

KEY_LAHAINA_CORRIDORS: tuple[tuple[str, str], ...] = (
    ("Honoapiilani Highway", "honoapiilani"),
    ("Lahaina Bypass", "lahaina bypass"),
    ("Keawe Street", "keawe"),
    ("Papalaua Street", "papalaua"),
    ("Front Street", "front st"),
    ("Lahainaluna Road", "lahainaluna"),
)


def _peak_rss_mb() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(ru / (1024.0 * 1024.0) if sys.platform == "darwin" else ru / 1024.0, 2)


def _world_ctm_network(ctm_net_nom: CTMNetwork, gm) -> CTMNetwork:
    w_cells = [
        type(c)(
            cell_id=c.cell_id, edges=c.edges, start_node=c.start_node, end_node=c.end_node,
            length_m=c.length_m, eff_length_m=c.eff_length_m, v_free_ms=c.v_free_ms,
            w_back_ms=c.w_back_ms, q_cap_vps=c.q_cap_vps, n_jam=c.n_jam,
            road_class=c.road_class,
            fire_block_s=min((gm.B[e][0][0] if gm.B[e] else INF_TIME) for e in c.edges),
            is_sink=c.is_sink,
        )
        for c in ctm_net_nom.cells
    ]
    return CTMNetwork(
        cells=w_cells, edge_to_cell=ctm_net_nom.edge_to_cell,
        origin_cell_demand=ctm_net_nom.origin_cell_demand,
        origin_cell_fire_s={}, adj_out=ctm_net_nom.adj_out, adj_in=ctm_net_nom.adj_in,
        dt_s=ctm_net_nom.dt_s, H=ctm_net_nom.H,
        total_demand_vehicles=ctm_net_nom.total_demand_vehicles,
    )


def _audit_named_corridors(snap: RealSnapshot, ctm_net: CTMNetwork, ctm_base, ctm_pol600) -> list[dict]:
    """Extract hydrodynamic CTM bottleneck telemetry for Lahaina's real named evacuation roads."""
    g = snap.graph
    out: list[dict] = []
    for display_name, substr in KEY_LAHAINA_CORRIDORS:
        matched_edges = [
            e for e in range(g.n_edges)
            if g.edge_names and g.edge_names[e] and substr in g.edge_names[e].lower()
        ]
        matched_cells = sorted({ctm_net.edge_to_cell[e] for e in matched_edges if e in ctm_net.edge_to_cell})
        tot_len_m = sum(g.length_m[e] for e in matched_edges) / 2.0  # approx undirected centerline length
        blocks = [g.B[e][0][0] for e in matched_edges if g.B[e]]
        earliest_b = min(blocks) if blocks else None
        n_blocked_t0 = sum(1 for e in matched_edges if g.B[e] and g.B[e][0][0] == 0)
        n_blocked_h = len(blocks)

        peak_rho_base = (
            max((ctm_base.cell_peak_density_ratio[c] for c in matched_cells if c < len(ctm_base.cell_peak_density_ratio)), default=0.0)
            if matched_cells else 0.0
        )
        peak_rho_pol = (
            max((ctm_pol600.cell_peak_density_ratio[c] for c in matched_cells if c < len(ctm_pol600.cell_peak_density_ratio)), default=0.0)
            if matched_cells else 0.0
        )
        peak_mult_base = max(
            (ctm_base.d_td.peak_travel_time(e) / max(1.0, float(g.D[e])) for e in matched_edges),
            default=1.0,
        )
        peak_mult_pol = max(
            (ctm_pol600.d_td.peak_travel_time(e) / max(1.0, float(g.D[e])) for e in matched_edges),
            default=1.0,
        )
        mean_peak_mult_loaded_base = [
            ctm_base.d_td.peak_travel_time(e) / max(1.0, float(g.D[e]))
            for e in matched_edges
            if e in ctm_net.edge_to_cell
        ]
        out.append({
            "corridor": display_name,
            "directed_edges": len(matched_edges),
            "approx_centerline_km": round(tot_len_m / 1000.0, 2),
            "edges_fire_affected": n_blocked_h,
            "edges_burning_t0": n_blocked_t0,
            "earliest_block_s": earliest_b,
            "ctm_loaded_cells": len(matched_cells),
            "ctm_peak_density_ratio_base": round(float(peak_rho_base), 3),
            "ctm_peak_density_ratio_pol600": round(float(peak_rho_pol), 3),
            "ctm_peak_tt_mult_base": round(float(peak_mult_base), 2),
            "ctm_peak_tt_mult_pol600": round(float(peak_mult_pol), 2),
            "ctm_mean_loaded_tt_mult_base": round(float(np.mean(mean_peak_mult_loaded_base)), 2) if mean_peak_mult_loaded_base else 1.0,
            "gridlock_reproduced": bool(peak_rho_base >= 0.60 or peak_mult_base >= 2.5),
        })
    return out


def _export_lahaina_certificates(
    snap_c: RealSnapshot,
    g_c,
    pcorrs: dict,
    adm_pids: list[int],
    ctm_net: CTMNetwork,
    ctm_base,
    e3_cal_summary: dict,
    cert_dir: Path,
    target_certs: int = TARGET_CERTS_PER_SNAP,
) -> list[dict]:
    """Export and independently verify >= 6 standalone certificates for one Lahaina snapshot."""
    aw = get_snapshot_anchor_wind(snap_c)
    sm_map = compute_smoke_ring_start_by_edge(g_c, aw["wx"], aw["wy"], smoke_lead_s=SMOKE_LEAD_S, smoke_dist_m=SMOKE_DIST_M)
    d_td_base_sm = ctm_base.d_td.apply_smoke_slowdown(sm_map, speed_factor=SMOKE_SPEED_FACTOR)
    rt_base = eval_td_round_trip_all_villages(g_c, snap_c.task, d_td_base_sm)
    hg_td = solve_p3_prefix_td(g_c, snap_c.task, d_td_base_sm, k=2, max_delta=3600)

    _, ctm_pol600 = build_snapshot_ctm(
        snap_c, police_corridors=pcorrs, active_police_pids=adm_pids,
        setup_delay_s=SETUP_DELAY_S, ctm_net=ctm_net,
    )
    d_td_pol600_sm = ctm_pol600.d_td.apply_smoke_slowdown(sm_map, speed_factor=SMOKE_SPEED_FACTOR)
    rt_pol600 = eval_td_round_trip_all_villages(g_c, snap_c.task, d_td_pol600_sm)

    ens_meta = {
        "policy": "E3_cc100_ctm_smoke",
        "n_members": int(e3_cal_summary["worlds"]),
        "zero_entrapment_worlds": int(e3_cal_summary["zero_entrapment_worlds"]),
        "zero_entrapment_rate": float(e3_cal_summary["zero_entrapment_rate"]),
        "zero_entrapment_ci95": list(e3_cal_summary["zero_entrapment_ci95"]),
        "crew_reachable_worlds": int(e3_cal_summary["crew_reachable_worlds"]),
    }
    smoke_meta = {
        "smoke_speed_factor": SMOKE_SPEED_FACTOR,
        "smoke_lead_s": SMOKE_LEAD_S,
        "smoke_dist_m": SMOKE_DIST_M,
        "edges_in_smoke_ring": len(sm_map),
    }

    chosen_cases: list[tuple[int, dict[int, int], list[int], object, object, bool, str, str]] = []
    used_vs: set[int] = set()

    # 1. Up to 3 exact 1-s minimal TD Forest Service holds (k=1 or k=2 synergy)
    for v in snap_c.task.villages:
        if len(chosen_cases) >= 3:
            break
        if not rt_base[v] and hg_td.pareto_unlock_by_village.get(v):
            for S, pts in sorted(hg_td.pareto_unlock_by_village[v].items(), key=lambda kv: (len(kv[0]), kv[0])):
                if 1 <= len(S) <= 2 and pts and all(int(x) <= 3600 for x in pts[0]):
                    mh = exact_min_td_hold_for_corridors(g_c, snap_c.task, d_td_base_sm, v, S, max_hold_s=3600)
                    if mh:
                        chosen_cases.append((v, mh, [], d_td_base_sm, ctm_base, True, "TIER_1_FOREST_CTM_SMOKE", "CAUSE_FIRE_HOLDABLE"))
                        used_vs.add(v)
                        break

    # 2. Up to 2 Tier 2 Police CTM contraflow unlocks or strict leave-by extensions
    t2_cands: list[tuple[int, int]] = []
    for v in snap_c.task.villages:
        if v in used_vs:
            continue
        if not rt_base[v] and rt_pol600[v]:
            t2_cands.append((10**6, v))
        elif rt_base[v] and rt_pol600[v] and rt_pol600[v][-1][1] > rt_base[v][-1][1]:
            t2_cands.append((rt_pol600[v][-1][1] - rt_base[v][-1][1], v))
    t2_cands.sort(reverse=True)
    for _, v in t2_cands[:2]:
        if len(chosen_cases) >= target_certs:
            break
        chosen_cases.append((v, {}, adm_pids, d_td_pol600_sm, ctm_pol600, False, "TIER_2_POLICE_CTM_SMOKE", "CAUSE_CONGESTION_ONLY"))
        used_vs.add(v)

    # 3. Fill remainder up to target_certs with threatened Tier 0 baseline villages (earliest leave-by first)
    t0_cands = [
        (rt_base[v][-1][1], v)
        for v in snap_c.task.villages
        if v not in used_vs and rt_base[v] and snap_c.village_meta[v].fire_arrival_s is not None
    ]
    t0_cands.sort()
    for _, v in t0_cands:
        if len(chosen_cases) >= target_certs:
            break
        chosen_cases.append((v, {}, [], d_td_base_sm, ctm_base, False, "TIER_0_BASELINE", "OPEN_TIER0"))
        used_vs.add(v)

    # Fallback to any remaining feasible village if needed
    if len(chosen_cases) < target_certs:
        for v in snap_c.task.villages:
            if len(chosen_cases) >= target_certs:
                break
            if v not in used_vs and rt_base[v]:
                chosen_cases.append((v, {}, [], d_td_base_sm, ctm_base, False, "TIER_0_BASELINE", "OPEN_TIER0"))
                used_vs.add(v)

    records: list[dict] = []
    for v_id, holds, act_pids, d_td_def, ctm_used, is_min, tier_lbl, cause_lbl in chosen_cases:
        g_def = g_c.apply_defense(holds) if holds else g_c
        base_feas = bool(rt_base[v_id])
        base_T0 = rt_base[v_id][-1][1] if base_feas else None
        wit_base = (
            reconstruct_td_round_trip_witness(g_c, snap_c.task, v_id, d_td_base_sm, prefer_latest_vdep=True)
            if base_feas else None
        )
        if wit_base is not None:
            wit_base["load_start_t"] = wit_base["village_arrive_t"]

        prefer_latest = base_feas and (tier_lbl != "TIER_0_BASELINE")
        wit_def = reconstruct_td_round_trip_witness(g_def, snap_c.task, v_id, d_td_def, prefer_latest_vdep=prefer_latest)
        if wit_def is None:
            continue
        wit_def["load_start_t"] = wit_def["village_arrive_t"]

        ab = analyze_trip_abort_safety_td(g_c, d_td_base_sm, g_def, d_td_def, wit_def, set(snap_c.task.shelters))
        used_cids = sorted(set(holds.keys()))
        used_pids = sorted(set(act_pids))

        gdict = {
            "H": g_c.H,
            "n_nodes": g_c.n_nodes,
            "edges": [[g_c.tail[e], g_c.head[e], g_c.D[e]] for e in range(g_c.n_edges)],
            "D_free": list(g_c.D),
            "D_td": d_td_base_sm.to_cert_dict(),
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
            "is_exact_minimal_delta": bool(is_min and bool(holds)),
            "unlocked_departure_T1": int(wit_def["village_depart_t"]),
            "witness_round_trip": wit_def,
        }
        if d_td_def is not d_td_base_sm:
            def_claim["D_td_defended"] = d_td_def.to_cert_dict()

        ctm_meta = {
            "dt_s": ctm_used.dt_s,
            "setup_delay_s": SETUP_DELAY_S,
            "n_cells": ctm_used.n_cells,
            "max_mass_conservation_rel_err": ctm_used.max_mass_conservation_rel_err,
            "spillback_junction_steps": ctm_used.spillback_junction_steps,
            "peak_network_queue_vehicles": ctm_used.peak_network_queue_vehicles,
            "max_travel_time_multiplier": ctm_used.max_travel_time_multiplier,
        }
        cert = {
            "schema": "wfg-coupled-defense-cert-v1",
            "meta": {
                "experiment": "Experiment IV Part A: 2023 Lahaina, Maui Wildfire (Coastal Grass-Wind Biome)",
                "snapshot_id": snap_c.snapshot_id,
                "event": snap_c.event,
                "issue_label": snap_c.issue_label,
                "village_name": snap_c.village_meta[v_id].name,
                "resolution_tier": tier_lbl,
                "cause": cause_lbl,
            },
            "graph": gdict,
            "task": {
                "depot": int(snap_c.task.depot),
                "depot_ready_t": int(snap_c.task.depot_ready_t),
                "village": int(v_id),
                "tau_load": int(snap_c.task.tau_load),
                "shelters": [int(s) for s in snap_c.task.shelters],
            },
            "baseline_claim": {
                "feasible": base_feas,
                "expires_at_T0": base_T0,
                "witness_at_T0": wit_base,
            },
            "defense_claim": def_claim,
            "abort_safety": ab,
            "exp2_physics_ensemble": {
                "ctm_traffic": ctm_meta,
                "smoke_ring": smoke_meta,
                "ensemble_certification": ens_meta,
            },
        }
        if tier_lbl == "TIER_0_BASELINE":
            cert["full_loop_escalation"] = {
                "resolution_tier": "TIER_0_BASELINE",
                "diagnosis": {
                    "cause": "OPEN_TIER0",
                    "feasible_on_g_cong": True,
                    "feasible_on_g_free": True,
                },
            }

        fname = f"exp4__lahaina__{snap_c.snapshot_id}__{tier_lbl.lower()}__v{v_id}.json"
        fpath = cert_dir / fname
        fpath.write_text(json.dumps(cert), encoding="utf-8")

        tv0 = time.perf_counter()
        ok, msgs = VCC.verify_certificate(cert, check_minimality=True)
        tv_s = round(time.perf_counter() - tv0, 4)
        records.append({
            "file": f"results/certificates/{fname}",
            "snapshot_id": snap_c.snapshot_id,
            "village": v_id,
            "village_name": snap_c.village_meta[v_id].name,
            "tier": tier_lbl,
            "holds": {str(k): v for k, v in holds.items()},
            "police": act_pids,
            "pnr_phase": ab["pnr_phase"],
            "pnr_s": ab["pnr_abort_hold_s"],
            "exposure_s": ab["entrapment_exposure_s"],
            "verified": ok,
            "verify_s": tv_s,
            "bytes": fpath.stat().st_size,
            "messages": msgs,
        })
    return records


def _run_lahaina_snapshot_worker(issue_hhmm: str) -> dict:
    t0 = time.perf_counter()
    snap = load_lahaina_snapshot(issue_hhmm, tau_load=600)
    sh_set = set(snap.task.shelters)
    cfg = FleetConfig(
        F=2, C_van=8, K=2, shelter_constrained=True,
        priority_mode="trapped_equity_first", dispatcher="milp",
        ilp_time_cap_s=3.0, crew_reachability_filter=True,
    )

    # 1. Corridor partition G3r_1000m + topology audit
    t_g3 = time.perf_counter()
    prot = set(snap.task.villages) | sh_set | set(snap.staging_depots)
    crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
    g_free_c, _ = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
    g3_wall = round(time.perf_counter() - t_g3, 4)
    snap_c = clone_snapshot_with_graph(snap, g_free_c)
    topo_metrics = TG.compute_topology_metrics(snap, g_free_c)

    # 2. Exact 5-Class Failure-Cause Diagnosis across mild (2x), severe (4x), gridlock (6x)
    diagnosis_by_stress: dict[str, dict] = {}
    for sl in ("mild", "severe", "gridlock"):
        dr, _ = diagnose_snapshot(snap, stress_level=sl, k_max=2, max_hold_s=3600)
        diagnosis_by_stress[sl] = dr.summary_dict()

    # 3. Severe BPR, Police Corridors, Dynamic CTM (setup_delay in {0, 600, 1200}s), & Named Corridor Audit
    snap_sev, cres_sev = build_snapshot_congestion(snap, stress_level="severe")
    snap_grid, cres_grid = build_snapshot_congestion(snap, stress_level="gridlock")
    g_sev_c = attach_fixed_corridor_partition(snap_sev.graph, g_free_c)
    snap_sev_c = clone_snapshot_with_graph(snap_sev, g_sev_c)
    pcorrs = build_police_corridors(
        g_sev_c, cres_sev.D_free, cres_sev.edge_loads, snap.staging_depots, g_approach=g_free_c,
    )
    adm_pids_ranked = [
        pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
        if p.admissible
    ]
    top_pids = adm_pids_ranked[:2]

    t_ctm = time.perf_counter()
    ctm_net_nom, ctm_base = build_snapshot_ctm(
        snap_c, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=0,
    )
    ctm_wall = round(time.perf_counter() - t_ctm, 4)

    rt_free = eval_round_trip_all_villages(g_free_c, snap.task)
    rt_4x = eval_round_trip_all_villages(snap_sev.graph, snap.task)
    rt_6x = eval_round_trip_all_villages(snap_grid.graph, snap.task)
    rt_ctm_base = eval_td_round_trip_all_villages(g_free_c, snap.task, ctm_base.d_td)

    default_starts = [snap.staging_depots[f % len(snap.staging_depots)] for f in range(cfg.F)]
    e1_pids = top_pids
    g_e1_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e1_pids) if e1_pids else g_sev_c
    snap_e1_pol = clone_snapshot_with_graph(snap_sev_c, g_e1_pol)
    t_p3 = time.perf_counter()
    hg_e1 = solve_p3_parametric(g_e1_pol, snap.task, k=2, max_delta=3600)
    p3_wall = round(time.perf_counter() - t_p3, 4)
    ctx_e1 = FleetContext(snap_e1_pol, g_e1_pol, hg_e1, cfg)
    threatened_pool = list(ctx_e1.threatened_villages)
    t_milp = time.perf_counter()
    sched_e1 = select_synergy(ctx_e1)
    milp_wall = round(time.perf_counter() - t_milp, 4)
    e1_holds = dict(sched_e1.budget_holds_s)

    # Dynamic CTM across Police contraflow setup delays {0, 600, 1200}s
    sched_ctm_base = solve_fleet_schedule_td(
        snap_c, g_free_c, ctm_base.d_td, cfg,
        trapped_villages={v for v in threatened_pool if not rt_ctm_base[v]},
        start_nodes=default_starts, target_villages=threatened_pool,
    )
    ctm_setup_rows: dict[str, dict] = {}
    ctm_pol600 = None
    for sd in (0, 600, 1200):
        _, c_sd = build_snapshot_ctm(
            snap_c, police_corridors=pcorrs, active_police_pids=top_pids,
            setup_delay_s=sd, ctm_net=ctm_net_nom,
        )
        if sd == 600:
            ctm_pol600 = c_sd
        rt_sd = eval_td_round_trip_all_villages(g_free_c, snap.task, c_sd.d_td)
        sch_sd = solve_fleet_schedule_td(
            snap_c, g_free_c, c_sd.d_td, cfg,
            trapped_villages={v for v in threatened_pool if not rt_ctm_base[v]},
            start_nodes=default_starts, target_villages=threatened_pool,
        )
        ctm_setup_rows[str(sd)] = {
            "setup_delay_s": sd,
            "peak_queue_vehicles": c_sd.peak_network_queue_vehicles,
            "peak_queue_reduction_pct": round(
                100.0 * (ctm_base.peak_network_queue_vehicles - c_sd.peak_network_queue_vehicles)
                / max(1.0, ctm_base.peak_network_queue_vehicles), 2
            ),
            "arrived_vehicles": c_sd.total_arrived_vehicles,
            "spillback_junction_steps": c_sd.spillback_junction_steps,
            "mass_err": c_sd.max_mass_conservation_rel_err,
            "feasible_threatened": sum(1 for v in threatened_pool if rt_sd[v]),
            "unlocked_vs_ctm_base": sum(1 for v in threatened_pool if rt_sd[v] and not rt_ctm_base[v]),
            "pickups_residents": sch_sd.residents_transported,
        }

    named_corridors = _audit_named_corridors(snap_c, ctm_net_nom, ctm_base, ctm_pol600)

    # 4. Plan E4, E2, E3_cc95, E3_cc100 on 25-member Calibration Ensemble
    anchor_wind, cal_worlds = generate_fire_ensemble(
        snap_c, n_members=N_CAL, base_seed=CAL_BASE_SEED,
        spot_dist_range_m=SPOT_DIST_RANGE_M,
        smoke_lead_s=SMOKE_LEAD_S, smoke_dist_m=SMOKE_DIST_M,
        smoke_speed_factor=SMOKE_SPEED_FACTOR,
    )
    cal_dtds = []
    cal_dists = []
    cal_oracles = []
    for w in cal_worlds:
        wn = _world_ctm_network(ctm_net_nom, w.graph)
        cr = run_ctm_simulation(w.graph, wn, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=SETUP_DELAY_S)
        dsm = cr.d_td.apply_smoke_slowdown(w.smoke_start_by_edge, speed_factor=SMOKE_SPEED_FACTOR)
        cal_dtds.append(dsm)
        cal_dists.append(_staging_node_arrivals_td(w.graph, dsm, snap.staging_depots))
        cal_oracles.append(EscapeOracleTD(w.graph, sh_set, dsm))

    # E4: Siloed Human
    e4_pids = adm_pids_ranked[:2]
    fx, fy = snap.fire_head_xy if snap.fire_head_xy else (0.0, 0.0)
    c_h1 = sorted(
        g_free_c.defendable_corridor_ids(),
        key=lambda c: (
            math.hypot(
                float(np.mean([g_free_c.node_xy[g_free_c.tail[e]][0] for e in g_free_c.corridors[c].edges])) - fx,
                float(np.mean([g_free_c.node_xy[g_free_c.tail[e]][1] for e in g_free_c.corridors[c].edges])) - fy,
            ),
            c,
        ),
    )[:2]
    e4_holds = {c: 3600 for c in c_h1}
    g_e4_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e4_pids) if e4_pids else g_sev_c
    g_e4_def = g_e4_pol.apply_defense(e4_holds) if e4_holds else g_e4_pol
    cfg_e4 = FleetConfig(F=2, C_van=8, K=2, shelter_constrained=True, priority_mode="throughput_first")
    sched_e4 = solve_fleet_schedule_td(
        snap_sev_c, g_e4_def, TimeDependentTravelTimes(D_base=list(g_e4_def.D), H=g_e4_def.H), cfg_e4,
        start_nodes=default_starts, target_villages=threatened_pool,
    )

    # E2: Static 2.0x 3-Speed PNR + Green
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
    tr_e2 = {v for v in threatened_pool if not hg_e2.baseline_vdep.get(v)}
    sched_e2 = solve_fleet_schedule_td(
        snap_sev_c, g_e2_def, TimeDependentTravelTimes(D_base=list(g_e2_def.D), H=g_e2_def.H), cfg,
        trapped_villages=tr_e2, escape_oracle=oracle_s6, max_entrapment_exposure_s=0,
        start_nodes=e2_hubs, target_villages=threatened_pool,
    )

    # E3_cc95 & E3_cc100: Quantile Envelope + CTM + Smoke + Green Pre-Staging
    g_env_95, d_td_env_95 = build_ensemble_quantile_escape_envelope(
        cal_worlds, cal_dtds, quantile_rank_from_worst=1, base_graph_template=g_free_c,
    )
    g_env_100, d_td_env_100 = build_ensemble_quantile_escape_envelope(
        cal_worlds, cal_dtds, quantile_rank_from_worst=0, base_graph_template=g_free_c,
    )
    oracle_e3_95 = EscapeOracleTD(g_env_95, sh_set, d_td_env_95)
    oracle_e3_100 = EscapeOracleTD(g_env_100, sh_set, d_td_env_100)
    e3_hubs_95 = select_green_ensemble_hubs(snap_c, g_env_95, d_td_env_95, n_vans=cfg.F)
    e3_hubs_100 = select_green_ensemble_hubs(snap_c, g_env_100, d_td_env_100, n_vans=cfg.F)

    e3_pids: list[int] = []
    for pid in adm_pids_ranked[:8]:
        if sum(1 for m in range(N_CAL) if _police_corridor_reach_from_dist(cal_worlds[m].graph, cal_dists[m], pcorrs[pid])[0]) >= N_CAL - 1:
            e3_pids.append(pid)
            if len(e3_pids) >= 2:
                break

    hg_nom = solve_p3_parametric(g_free_c, snap.task, k=2, max_delta=3600)
    cid_imp: dict[int, float] = {}
    for v in threatened_pool:
        dem_v = float(snap.village_meta[v].demand_residents)
        for h in hg_nom.hyperedges_by_village.get(v, ()):
            for c in h.corridors:
                cid_imp[c] = cid_imp.get(c, 0.0) + dem_v
    top_cids = sorted(cid_imp, key=lambda c: (-cid_imp[c], c))[:24]
    e3_holds_95: dict[int, int] = {}
    e3_holds_100: dict[int, int] = {}
    for c in top_cids:
        ok_c = sum(1 for m in range(N_CAL) if _crew_corridor_reach_from_dist(cal_worlds[m].graph, cal_dists[m], c)[0])
        if ok_c >= N_CAL - 1 and len(e3_holds_95) < 2:
            e3_holds_95[c] = 3600
        if ok_c == N_CAL and len(e3_holds_100) < 2:
            e3_holds_100[c] = 3600
        if len(e3_holds_95) >= 2 and len(e3_holds_100) >= 2:
            break

    g_env_95_def = g_env_95.apply_defense(e3_holds_95) if e3_holds_95 else g_env_95
    g_env_100_def = g_env_100.apply_defense(e3_holds_100) if e3_holds_100 else g_env_100
    rt_e3_base = eval_td_round_trip_all_villages(g_env_100, snap.task, d_td_env_100)
    tr_e3 = {v for v in threatened_pool if not rt_e3_base.get(v)}
    sched_e3_95 = solve_fleet_schedule_td(
        snap_c, g_env_95_def, d_td_env_95, cfg,
        trapped_villages=tr_e3, escape_oracle=oracle_e3_95,
        max_entrapment_exposure_s=0, start_nodes=e3_hubs_95, target_villages=threatened_pool,
    )
    sched_e3_100 = solve_fleet_schedule_td(
        snap_c, g_env_100_def, d_td_env_100, cfg,
        trapped_villages=tr_e3, escape_oracle=oracle_e3_100,
        max_entrapment_exposure_s=0, start_nodes=e3_hubs_100, target_villages=threatened_pool,
    )

    xy = np.array(g_free_c.node_xy, dtype=float)
    tail_a = np.array(g_free_c.tail, dtype=np.int64)
    head_a = np.array(g_free_c.head, dtype=np.int64)
    precomp_nom = {
        "B_nom_arr": np.array([g_free_c.B[e][0][0] if g_free_c.B[e] else INF_TIME for e in range(g_free_c.n_edges)], dtype=np.int64),
        "V_nom_arr": np.array([g_free_c.VBlock[u][0][0] if g_free_c.VBlock[u] else INF_TIME for u in range(g_free_c.n_nodes)], dtype=np.int64),
        "emid": 0.5 * (xy[tail_a] + xy[head_a]),
        "xy": xy,
        "wait_arr": np.array(g_free_c.waitable, dtype=bool),
    }

    ol_specs = {
        "E4_siloed_human": (e4_pids, e4_holds, sched_e4.trips, sched_e4.residents_transported),
        "E1_det_nominal": (e1_pids, e1_holds, sched_e1.trips, sched_e1.residents_transported),
        "E2_sprint6_3speed": (e2_pids, e2_holds, sched_e2.trips, sched_e2.residents_transported),
        "E3_cc95_ctm_smoke": (e3_pids, e3_holds_95, sched_e3_95.trips, sched_e3_95.residents_transported),
        "E3_cc100_ctm_smoke": (e3_pids, e3_holds_100, sched_e3_100.trips, sched_e3_100.residents_transported),
    }

    def _evaluate_worlds(worlds_list, dtds_opt=None, dists_opt=None, oracles_opt=None, run_closed_loop: bool = False) -> dict[str, dict]:
        pnames = list(ol_specs.keys()) + (["ClosedLoop_E2_300s", "ClosedLoop_E3_300s"] if run_closed_loop else [])
        rows_map: dict[str, list[dict]] = {pn: [] for pn in pnames}
        for m, wm in enumerate(worlds_list):
            gm = wm.graph
            w_net = _world_ctm_network(ctm_net_nom, gm)
            if dtds_opt is not None:
                dtd_b, dist_b, or_b = dtds_opt[m], dists_opt[m], oracles_opt[m]
            else:
                cb = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=SETUP_DELAY_S)
                dtd_b = cb.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=SMOKE_SPEED_FACTOR)
                dist_b = _staging_node_arrivals_td(gm, dtd_b, snap.staging_depots)
                or_b = EscapeOracleTD(gm, sh_set, dtd_b)
            pol_cache = {(): (dtd_b, dist_b, or_b)}

            def _realize(pids, holds):
                spids = tuple(pid for pid in pids if _police_corridor_reach_from_dist(gm, dist_b, pcorrs[pid])[0])
                if spids not in pol_cache:
                    cp = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=list(spids), setup_delay_s=SETUP_DELAY_S)
                    dp = cp.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=SMOKE_SPEED_FACTOR)
                    dst_p = _staging_node_arrivals_td(gm, dp, snap.staging_depots)
                    or_p = EscapeOracleTD(gm, sh_set, dp)
                    pol_cache[spids] = (dp, dst_p, or_p)
                dtd_r, dist_r, or_r = pol_cache[spids]
                sholds = {c: d for c, d in holds.items() if _crew_corridor_reach_from_dist(gm, dist_r, c)[0]}
                gr = gm.apply_defense(sholds) if sholds else gm
                crew_ok = (len(sholds) == len(holds)) and (len(spids) == len(pids))
                return gr, dtd_r, or_r, sholds, crew_ok

            for pn, (pids, holds, trips, _) in ol_specs.items():
                gr, dtd_r, or_r, sholds, crew_ok = _realize(pids, holds)
                sim = verify_trips_on_td_world(gr, dtd_r, trips, sh_set, snap.task.tau_load, escape_oracle_true=or_r)
                rows_map[pn].append({
                    "zero_entrapment": sim["zero_entrapment"],
                    "entrapments": sim["entrapments"],
                    "safe_aborts": sim["safe_aborts"],
                    "safe_aborts_proactive": 0,
                    "completed_residents": sim["completed_residents"],
                    "planned_trips": sim["planned_trips"],
                    "all_crews_reachable": crew_ok,
                    "replan_latencies_s": [],
                })
                if run_closed_loop and pn == "E2_sprint6_3speed":
                    cl2 = CL.simulate_closed_loop_world(
                        snap_c, delta_replan_s=300,
                        initial_trips=sched_e2.trips, initial_holds=e2_holds, initial_starts=e2_hubs,
                        g_nom=g_free_c, g_esc_0=g_env_s6, d_esc_0=d_td_s6_static,
                        wm=wm, g_real=gr, d_td_real=dtd_r, esc_oracle_true=or_r,
                        surv_holds=sholds, cfg=cfg, trapped_set=tr_e2, threatened_pool=threatened_pool,
                        precomp_nom=precomp_nom,
                    )
                    rows_map["ClosedLoop_E2_300s"].append({
                        "zero_entrapment": cl2["zero_entrapment"],
                        "entrapments": cl2["entrapments"],
                        "safe_aborts": cl2["safe_aborts_total"],
                        "safe_aborts_proactive": cl2["safe_aborts_proactive"],
                        "completed_residents": cl2["completed_residents"],
                        "planned_trips": len(sched_e2.trips),
                        "all_crews_reachable": crew_ok,
                        "replan_latencies_s": cl2["replan_latencies_s"],
                    })
                if run_closed_loop and pn == "E3_cc100_ctm_smoke":
                    cl3 = CL.simulate_closed_loop_world(
                        snap_c, delta_replan_s=300,
                        initial_trips=sched_e3_100.trips, initial_holds=e3_holds_100, initial_starts=e3_hubs_100,
                        g_nom=g_free_c, g_esc_0=g_env_100, d_esc_0=d_td_env_100,
                        wm=wm, g_real=gr, d_td_real=dtd_r, esc_oracle_true=or_r,
                        surv_holds=sholds, cfg=cfg, trapped_set=tr_e3, threatened_pool=threatened_pool,
                        precomp_nom=precomp_nom,
                    )
                    rows_map["ClosedLoop_E3_300s"].append({
                        "zero_entrapment": cl3["zero_entrapment"],
                        "entrapments": cl3["entrapments"],
                        "safe_aborts": cl3["safe_aborts_total"],
                        "safe_aborts_proactive": cl3["safe_aborts_proactive"],
                        "completed_residents": cl3["completed_residents"],
                        "planned_trips": len(sched_e3_100.trips),
                        "all_crews_reachable": crew_ok,
                        "replan_latencies_s": cl3["replan_latencies_s"],
                    })

        out_p: dict[str, dict] = {}
        plan_res_map = {k: v[3] for k, v in ol_specs.items()}
        plan_res_map["ClosedLoop_E2_300s"] = sched_e2.residents_transported
        plan_res_map["ClosedLoop_E3_300s"] = sched_e3_100.residents_transported
        for pn in pnames:
            rows = rows_map[pn]
            nw = len(rows)
            nze = sum(1 for r in rows if r["zero_entrapment"])
            ncr = sum(1 for r in rows if r["all_crews_reachable"])
            tot_ent = sum(r["entrapments"] for r in rows)
            tot_ab = sum(r["safe_aborts"] for r in rows)
            tot_ab_pro = sum(r["safe_aborts_proactive"] for r in rows)
            tot_tr = sum(r["planned_trips"] for r in rows)
            res_vals = [r["completed_residents"] for r in rows]
            lats = [x * 1000.0 for r in rows for x in r["replan_latencies_s"]]
            ze_r, ze_lo, ze_hi = wilson_ci95(nze, nw)
            cr_r, cr_lo, cr_hi = wilson_ci95(ncr, nw)
            out_p[pn] = {
                "worlds": nw,
                "zero_entrapment_worlds": nze,
                "entrapped_worlds": nw - nze,
                "zero_entrapment_rate": ze_r,
                "zero_entrapment_ci95": [ze_lo, ze_hi],
                "total_entrapments": tot_ent,
                "total_safe_aborts": tot_ab,
                "safe_aborts_proactive": tot_ab_pro,
                "total_trips_simulated": tot_tr,
                "crew_reachable_worlds": ncr,
                "crew_reachable_rate": cr_r,
                "crew_reachable_ci95": [cr_lo, cr_hi],
                "planned_residents": int(plan_res_map[pn]),
                "realized_residents_mean": round(float(np.mean(res_vals)), 2),
                "realized_residents_min": int(min(res_vals)) if res_vals else 0,
                "realized_residents_max": int(max(res_vals)) if res_vals else 0,
                "replan_latency_median_ms": round(float(np.median(lats)), 2) if lats else 0.0,
                "replan_latency_p95_ms": round(float(np.percentile(lats, 95)), 2) if lats else 0.0,
                "replan_latency_max_ms": round(float(np.max(lats)), 2) if lats else 0.0,
                "_raw_latencies_ms": [round(x, 2) for x in lats],
            }
        return out_p

    cal_summary = _evaluate_worlds(cal_worlds, cal_dtds, cal_dists, cal_oracles, run_closed_loop=False)
    del cal_worlds, cal_dtds, cal_dists, cal_oracles

    _, oos_worlds = generate_fire_ensemble(
        snap_c, n_members=N_OOS, base_seed=OOS_BASE_SEED,
        spot_dist_range_m=SPOT_DIST_RANGE_M,
        smoke_lead_s=SMOKE_LEAD_S, smoke_dist_m=SMOKE_DIST_M,
        smoke_speed_factor=SMOKE_SPEED_FACTOR,
    )
    oos_summary = _evaluate_worlds(oos_worlds, run_closed_loop=True)

    # 5. Export & independently verify >= 6 standalone certificates for this snapshot
    cert_dir = ROOT / "results" / "certificates"
    cert_dir.mkdir(parents=True, exist_ok=True)
    certs = _export_lahaina_certificates(
        snap_c, g_free_c, pcorrs, top_pids, ctm_net_nom, ctm_base,
        cal_summary["E3_cc100_ctm_smoke"], cert_dir, target_certs=TARGET_CERTS_PER_SNAP,
    )

    wall_s = round(time.perf_counter() - t0, 3)
    print(
        f"[Lahaina {issue_hhmm} HST DONE] wall={wall_s:.1f}s | CTM peakQ={ctm_base.peak_network_queue_vehicles:.0f} "
        f"spill={ctm_base.spillback_junction_steps} mass_err={ctm_base.max_mass_conservation_rel_err:.1e} | "
        f"OOS(20w): E4={oos_summary['E4_siloed_human']['zero_entrapment_worlds']}/20 "
        f"E1={oos_summary['E1_det_nominal']['zero_entrapment_worlds']}/20 "
        f"E2={oos_summary['E2_sprint6_3speed']['zero_entrapment_worlds']}/20 "
        f"E3={oos_summary['E3_cc100_ctm_smoke']['zero_entrapment_worlds']}/20 "
        f"CL_E3={oos_summary['ClosedLoop_E3_300s']['zero_entrapment_worlds']}/20 | "
        f"certs={sum(1 for c in certs if c['verified'])}/{len(certs)} VALID",
        flush=True,
    )

    return {
        "issue_hhmm": issue_hhmm,
        "snapshot_id": snap.snapshot_id,
        "issue_label": snap.issue_label,
        "data_source": snap.data_source,
        "anchor_wind": anchor_wind,
        "topology_metrics": topo_metrics,
        "pipeline_timings_s": {"g3r_1000m": g3_wall, "p3_k2": p3_wall, "ctm": ctm_wall, "exact_milp": milp_wall},
        "diagnosis_by_stress": diagnosis_by_stress,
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
        },
        "ctm_police_setup_delays": ctm_setup_rows,
        "feasibility_threatened": {
            "n_threatened": len(threatened_pool),
            "free_flow": sum(1 for v in threatened_pool if rt_free[v]),
            "bpr_4x": sum(1 for v in threatened_pool if rt_4x[v]),
            "bpr_6x": sum(1 for v in threatened_pool if rt_6x[v]),
            "ctm_base": sum(1 for v in threatened_pool if rt_ctm_base[v]),
        },
        "named_corridors_ctm": named_corridors,
        "e3_green_hubs": [
            {"node": h, "name": snap.shelter_meta[h].name if h in snap.shelter_meta else str(h)}
            for h in e3_hubs_100
        ],
        "calibration_25w": cal_summary,
        "oos_20w": oos_summary,
        "certificates": certs,
        "wall_s": wall_s,
        "worker_peak_rss_mb": _peak_rss_mb(),
    }


def _aggregate_block(snaps: list[dict], key: str, pnames: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for pn in pnames:
        nw = sum(s[key][pn]["worlds"] for s in snaps)
        nze = sum(s[key][pn]["zero_entrapment_worlds"] for s in snaps)
        ncr = sum(s[key][pn]["crew_reachable_worlds"] for s in snaps)
        tot_ent = sum(s[key][pn]["total_entrapments"] for s in snaps)
        tot_ab = sum(s[key][pn]["total_safe_aborts"] for s in snaps)
        tot_ab_pro = sum(s[key][pn]["safe_aborts_proactive"] for s in snaps)
        tot_tr = sum(s[key][pn]["total_trips_simulated"] for s in snaps)
        plan_sum = sum(s[key][pn]["planned_residents"] for s in snaps)
        real_sum = sum(s[key][pn]["realized_residents_mean"] for s in snaps)
        lats = [x for s in snaps for x in s[key][pn].get("_raw_latencies_ms", [])]
        ze_r, ze_lo, ze_hi = wilson_ci95(nze, nw)
        cr_r, cr_lo, cr_hi = wilson_ci95(ncr, nw)
        opt_gap = round(100.0 * (plan_sum - real_sum) / max(1.0, float(plan_sum)), 2)
        out[pn] = {
            "worlds_total": nw,
            "zero_entrapment_worlds": nze,
            "entrapped_worlds": nw - nze,
            "zero_entrapment_rate": ze_r,
            "zero_entrapment_ci95": [ze_lo, ze_hi],
            "total_entrapments": tot_ent,
            "total_safe_aborts": tot_ab,
            "safe_aborts_proactive": tot_ab_pro,
            "total_trips_simulated": tot_tr,
            "crew_reachable_worlds": ncr,
            "crew_reachable_rate": cr_r,
            "crew_reachable_ci95": [cr_lo, cr_hi],
            "planned_residents_sum_3snaps": int(plan_sum),
            "realized_residents_mean_sum_3snaps": round(real_sum, 2),
            "optimism_gap_pct": opt_gap,
            "replan_latency_median_ms": round(float(np.median(lats)), 2) if lats else 0.0,
            "replan_latency_p95_ms": round(float(np.percentile(lats, 95)), 2) if lats else 0.0,
            "replan_latency_max_ms": round(float(np.max(lats)), 2) if lats else 0.0,
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Experiment IV Part A: 2023 Lahaina, Maui Wildfire Full Tiers 0-2 Validation.")
    ap.add_argument("--workers", type=int, default=min(3, os.cpu_count() or 3))
    args = ap.parse_args()

    t0 = time.perf_counter()
    print(
        f"[Exp IV Part A] Running 2023 Lahaina, Maui Validation (15:00 / 15:20 / 15:40 HST) | "
        f"75 cal + 60 OOS worlds + ClosedLoop_300s + >=18 certificates | workers={args.workers}",
        flush=True,
    )
    # Warm static cache in main process before spawning workers
    load_lahaina_snapshot("15:00", tau_load=600)

    if args.workers > 1:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            snap_rows = list(pool.map(_run_lahaina_snapshot_worker, LAHAINA_SNAPSHOT_TIMES))
    else:
        snap_rows = [_run_lahaina_snapshot_worker(hh) for hh in LAHAINA_SNAPSHOT_TIMES]

    cal_pnames = ["E4_siloed_human", "E1_det_nominal", "E2_sprint6_3speed", "E3_cc95_ctm_smoke", "E3_cc100_ctm_smoke"]
    oos_pnames = cal_pnames + ["ClosedLoop_E2_300s", "ClosedLoop_E3_300s"]

    agg_cal = _aggregate_block(snap_rows, "calibration_25w", cal_pnames)
    agg_oos = _aggregate_block(snap_rows, "oos_20w", oos_pnames)

    all_certs = [c for s in snap_rows for c in s["certificates"]]
    certs_passed = sum(1 for c in all_certs if c["verified"])

    for s in snap_rows:
        for pn in cal_pnames:
            s["calibration_25w"][pn].pop("_raw_latencies_ms", None)
        for pn in oos_pnames:
            s["oos_20w"][pn].pop("_raw_latencies_ms", None)

    wall_s = round(time.perf_counter() - t0, 3)
    out = {
        "experiment": "Experiment IV Part A: 8 August 2023 Lahaina, Maui Wildfire (Coastal Grass-Wind Biome)",
        "snapshots_evaluated": list(LAHAINA_SNAPSHOT_TIMES),
        "n_cal_per_snapshot": N_CAL,
        "n_oos_per_snapshot": N_OOS,
        "aggregate_75_cal_worlds": agg_cal,
        "aggregate_60_oos_worlds": agg_oos,
        "certificates_summary": {
            "total": len(all_certs),
            "passed": certs_passed,
            "failed": len(all_certs) - certs_passed,
            "verify_s_median": round(float(np.median([c["verify_s"] for c in all_certs])), 4) if all_certs else 0.0,
            "verify_s_max": round(float(np.max([c["verify_s"] for c in all_certs])), 4) if all_certs else 0.0,
        },
        "snapshots": snap_rows,
        "wall_s": wall_s,
        "max_worker_peak_rss_mb": max(s["worker_peak_rss_mb"] for s in snap_rows),
    }

    out_path = ROOT / "results" / "exp4_lahaina_validation.json"
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print(
        f"\n[Exp IV Part A DONE] wall={wall_s:.1f}s | certs={certs_passed}/{len(all_certs)} VALID | "
        f"max_rss={out['max_worker_peak_rss_mb']} MB",
        flush=True,
    )
    for pn in oos_pnames:
        a = agg_oos[pn]
        print(
            f"  {pn:20s}: OOS ZE={a['zero_entrapment_worlds']:2d}/60 "
            f"({a['zero_entrapment_rate']*100:5.1f}%, CI[{a['zero_entrapment_ci95'][0]*100:4.1f},{a['zero_entrapment_ci95'][1]*100:5.1f}]%) | "
            f"ent={a['total_entrapments']:2d} | aborts={a['total_safe_aborts']:2d} | "
            f"res={a['realized_residents_mean_sum_3snaps']:5.1f} (gap={a['optimism_gap_pct']:5.1f}%)",
            flush=True,
        )
    return 0 if certs_passed == len(all_certs) and len(all_certs) >= 18 else 1


if __name__ == "__main__":
    sys.exit(main())
