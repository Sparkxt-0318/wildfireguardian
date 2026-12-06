#!/usr/bin/env python3
"""Experiment IV Part B: CMIP6 / IPCC AR6 Climate-Warming Evacuation Stress Projection
Across All 3 Real Biomes (Uiseong-Andong Pine, Camp Fire Chaparral/Timber, Lahaina Grass-Wind).

Evaluates 6 representative real snapshots spanning all 3 biomes:
  - Temperate Mountain Pine (South Korea): Uiseong 12:00 KST, Uiseong 18:00 KST
  - Foothill Chaparral/Timber (California): Camp 08:00 PST, Camp 09:00 PST
  - Coastal Grass-Wind Bottleneck (Hawaii): Lahaina 15:00 HST, Lahaina 15:20 HST

Across 3 literature-grounded CMIP6/IPCC AR6 climate scenarios (18 central cells + low/high
sensitivity bounds for diagnosis & monotonicity):
  - HIST         (Historical 1.00x reference, spotting 500-2,000 m, smoke -50%)
  - SSP2_45_2050 (Mid-century +2.0 C: +15%..+25% spread [1.20x central], +20% spotting, smoke -55%)
  - SSP5_85_2090 (Late-century +4.0 C: +35%..+50% spread [1.425x central], +40% spotting up to 2,800 m, smoke -60%)

Per (snapshot x climate scenario) cell:
  (a) Exact 5-Class Failure-Cause Migration (low / central / high bounds + village transition matrix)
  (b) 5-policy evaluation across 20 held-out OOS climate worlds (360 unseen climate OOS worlds total):
      E4 (Siloed Human), E1 (Nominal), E2 (Static 2.0x PNR), E3_cc100 (M=50 Quantile + CTM + Smoke + Green),
      and ClosedLoop_E3_300s (5-min strictly causal online replanning).
  (c) Climate-Adaptation Resilience Recovery + Physical Tipping-Point Scan + 0 monotonicity violations.
  (d) >= 12 standalone verified climate-stress certificates (18 exported: 1 per cell -> results/certificates/exp4__climate__*.json).

Output:
  results/exp4_climate_projection.json
  results/certificates/exp4__climate__*.json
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
from src.abort_safety import build_conservative_escape_graph
from src.climate_stress import (
    CLIMATE_SCENARIOS,
    ORDERED_SCENARIO_IDS,
    apply_climate_scenario_to_snapshot,
    compute_adaptation_resilience_recovery,
    scan_physical_tipping_point,
    verify_climate_monotonicity,
)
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
from src.data_loader import RealSnapshot, load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.diagnosis import ALL_CAUSES, OPEN_TIER0, diagnose_snapshot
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
from src.lahaina_loader import load_lahaina_snapshot
from src.model import INF_TIME
from src.robust_envelope import attach_fixed_corridor_partition, compute_crew_node_arrivals, scale_snapshot_fire_speed
from src.solvers import solve_p3_parametric
from src.traffic_contraflow import (
    POLICE_REACH_BUFFER_S,
    apply_police_contraflow,
    build_police_corridors,
    build_snapshot_congestion,
    clone_snapshot_with_graph,
)

# 6 representative real snapshots spanning all 3 biomes
SIX_BIOME_SPECS: list[dict] = [
    {
        "short_id": "uiseong_1200kst",
        "biome_key": "korean_mountain_pine",
        "biome_label": "Temperate Mountain Pine (South Korea)",
        "event": "uiseong",
        "arg": "2025-03-25T03:00:00+00:00",
        "src": "fire_discs",
    },
    {
        "short_id": "uiseong_1800kst",
        "biome_key": "korean_mountain_pine",
        "biome_label": "Temperate Mountain Pine (South Korea)",
        "event": "uiseong",
        "arg": "2025-03-25T09:00:00+00:00",
        "src": "choi_raster",
    },
    {
        "short_id": "camp_0800pst",
        "biome_key": "ca_foothill_chaparral",
        "biome_label": "Foothill Chaparral/Timber (California)",
        "event": "camp",
        "arg": "08:00",
        "src": "nist_tn2135_rbf",
    },
    {
        "short_id": "camp_0900pst",
        "biome_key": "ca_foothill_chaparral",
        "biome_label": "Foothill Chaparral/Timber (California)",
        "event": "camp",
        "arg": "09:00",
        "src": "nist_tn2135_rbf",
    },
    {
        "short_id": "lahaina_1500hst",
        "biome_key": "hi_coastal_grass_wind",
        "biome_label": "Coastal Grass-Wind Bottleneck (Hawaii)",
        "event": "lahaina",
        "arg": "15:00",
        "src": "osm_overture_fsri_rbf",
    },
    {
        "short_id": "lahaina_1520hst",
        "biome_key": "hi_coastal_grass_wind",
        "biome_label": "Coastal Grass-Wind Bottleneck (Hawaii)",
        "event": "lahaina",
        "arg": "15:20",
        "src": "osm_overture_fsri_rbf",
    },
]

M_CAL_CLIMATE = 50
N_OOS_PER_CELL = 20
CAL_SEED_BASE = 7026000
OOS_SEED_BASE = 8026000
SETUP_DELAY_S = 600
CLOSED_LOOP_CADENCE_S = 300

POLICY_NAMES = (
    "E4_siloed_human",
    "E1_det_nominal",
    "E2_hist_unadapted",
    "E2_static_pnr",
    "E3_cc100_M50",
    "ClosedLoop_E3_300s",
)


def _peak_rss_mb() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(ru / (1024.0 * 1024.0) if sys.platform == "darwin" else ru / 1024.0, 2)


def _load_biome_snap(spec: dict) -> RealSnapshot:
    ev = spec["event"]
    if ev == "uiseong":
        return load_uiseong_andong_snapshot(spec["arg"], source=spec["src"], tau_load=600)
    if ev == "camp":
        return load_camp_fire_snapshot(spec["arg"], tau_load=600)
    if ev == "lahaina":
        return load_lahaina_snapshot(spec["arg"], tau_load=600)
    raise ValueError(f"Unknown event {ev!r}")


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


def _export_climate_cell_certificate(
    snap_short: str,
    scenario_id: str,
    snap_c: RealSnapshot,
    g_c,
    pcorrs: dict,
    adm_pids: list[int],
    ctm_net,
    ctm_base,
    smoke_map: dict[int, int],
    smoke_sf: float,
    smoke_lead_s: int,
    smoke_dist_m: float,
    e3_oos_summary: dict,
    clim_meta: dict,
    cert_dir: Path,
) -> dict:
    """Export and independently verify 1 standalone climate-stress certificate for this cell."""
    d_td_base_sm = ctm_base.d_td.apply_smoke_slowdown(smoke_map, speed_factor=smoke_sf)
    rt_base = eval_td_round_trip_all_villages(g_c, snap_c.task, d_td_base_sm)
    hg_td = solve_p3_prefix_td(g_c, snap_c.task, d_td_base_sm, k=2, max_delta=3600)

    _, ctm_pol = build_snapshot_ctm(
        snap_c, police_corridors=pcorrs, active_police_pids=adm_pids,
        setup_delay_s=SETUP_DELAY_S, ctm_net=ctm_net,
    )
    d_td_pol_sm = ctm_pol.d_td.apply_smoke_slowdown(smoke_map, speed_factor=smoke_sf)
    rt_pol = eval_td_round_trip_all_villages(g_c, snap_c.task, d_td_pol_sm)

    chosen = None
    # 1. Prefer exact 1-s minimal TD Forest hold (k=1 or k=2 synergy) under climate CTM + smoke
    for v in snap_c.task.villages:
        if not rt_base[v] and hg_td.pareto_unlock_by_village.get(v):
            for S, pts in sorted(hg_td.pareto_unlock_by_village[v].items(), key=lambda kv: (len(kv[0]), kv[0])):
                if 1 <= len(S) <= 2 and pts and all(int(x) <= 3600 for x in pts[0]):
                    mh = exact_min_td_hold_for_corridors(g_c, snap_c.task, d_td_base_sm, v, S, max_hold_s=3600)
                    if mh:
                        chosen = (v, mh, [], d_td_base_sm, ctm_base, True, "TIER_1_FOREST_CTM_SMOKE", "CAUSE_FIRE_HOLDABLE")
                        break
            if chosen is not None:
                break

    # 2. Else Police CTM contraflow unlock or strict leave-by extension
    if chosen is None:
        best_pol = None
        for v in snap_c.task.villages:
            if not rt_base[v] and rt_pol[v]:
                best_pol = (10**6, v)
                break
            if rt_base[v] and rt_pol[v] and rt_pol[v][-1][1] > rt_base[v][-1][1]:
                gain = rt_pol[v][-1][1] - rt_base[v][-1][1]
                if best_pol is None or gain > best_pol[0]:
                    best_pol = (gain, v)
        if best_pol is not None:
            chosen = (best_pol[1], {}, adm_pids, d_td_pol_sm, ctm_pol, False, "TIER_2_POLICE_CTM_SMOKE", "CAUSE_CONGESTION_ONLY")

    # 3. Else threatened Tier 0 baseline with shortest leave-by under climate stress
    if chosen is None:
        t0_cands = [
            (rt_base[v][-1][1], v)
            for v in snap_c.task.villages
            if rt_base[v] and snap_c.village_meta[v].fire_arrival_s is not None
        ]
        t0_cands.sort()
        v_pick = t0_cands[0][1] if t0_cands else next(v for v in snap_c.task.villages if rt_base[v])
        chosen = (v_pick, {}, [], d_td_base_sm, ctm_base, False, "TIER_0_BASELINE", "OPEN_TIER0")

    v_id, holds, act_pids, d_td_def, ctm_used, is_min, tier_lbl, cause_lbl = chosen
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
        raise RuntimeError(f"Could not reconstruct climate witness for {snap_short} {scenario_id} v={v_id}")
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
    smoke_meta = {
        "smoke_speed_factor": float(smoke_sf),
        "smoke_lead_s": int(smoke_lead_s),
        "smoke_dist_m": float(smoke_dist_m),
        "edges_in_smoke_ring": len(smoke_map),
    }
    ens_meta = {
        "policy": "E3_cc100_M50",
        "n_members": int(e3_oos_summary["worlds"]),
        "zero_entrapment_worlds": int(e3_oos_summary["zero_entrapment_worlds"]),
        "zero_entrapment_rate": float(e3_oos_summary["zero_entrapment_rate"]),
        "zero_entrapment_ci95": list(e3_oos_summary["zero_entrapment_ci95"]),
        "crew_reachable_worlds": int(e3_oos_summary["crew_reachable_worlds"]),
    }

    cert = {
        "schema": "wfg-coupled-defense-cert-v1",
        "meta": {
            "experiment": "Experiment IV Part B: CMIP6 Climate-Warming Evacuation Stress Projection",
            "snapshot_id": snap_c.snapshot_id,
            "event": snap_c.event,
            "issue_label": snap_c.issue_label,
            "village_name": snap_c.village_meta[v_id].name,
            "resolution_tier": tier_lbl,
            "cause": cause_lbl,
            "climate_scenario": clim_meta,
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

    fname = f"exp4__climate__{snap_short}__{scenario_id.lower()}__{tier_lbl.lower()}__v{v_id}.json"
    fpath = cert_dir / fname
    fpath.write_text(json.dumps(cert), encoding="utf-8")

    tv0 = time.perf_counter()
    ok, msgs = VCC.verify_certificate(cert, check_minimality=True)
    tv_s = round(time.perf_counter() - tv0, 4)
    return {
        "file": f"results/certificates/{fname}",
        "snap_short": snap_short,
        "scenario_id": scenario_id,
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
    }


def _run_climate_cell_worker(job: tuple[int, str]) -> dict:
    """Evaluate 1 (biome snapshot x climate scenario) cell:
      - Low/central/high 5-class diagnosis sensitivity bounds
      - M=50 calibration + 20 held-out OOS climate worlds across 5 policies
        (E4, E1, E2, E3_cc100_M50, ClosedLoop_E3_300s)
      - 1 independently verified standalone climate certificate
    """
    snap_idx, scenario_id = job
    t0 = time.perf_counter()
    bspec = SIX_BIOME_SPECS[snap_idx]
    sc_idx = ORDERED_SCENARIO_IDS.index(scenario_id)
    snap_hist = _load_biome_snap(bspec)
    snap_clim, cspec = apply_climate_scenario_to_snapshot(snap_hist, scenario_id, bound="central")

    # 1. Exact 5-Class Failure-Cause Diagnosis across low / central / high sensitivity bounds
    diag_bounds: dict[str, dict] = {}
    bounds_to_run = ("central",) if scenario_id == "HIST" else ("low", "central", "high")
    central_diag_report = None
    for bnd in bounds_to_run:
        sb, _ = apply_climate_scenario_to_snapshot(snap_hist, scenario_id, bound=bnd)
        dr, _ = diagnose_snapshot(sb, stress_level="severe", k_max=2, max_hold_s=3600)
        if bnd == "central":
            central_diag_report = dr
        diag_bounds[bnd] = {
            "spread_scale": cspec.spread_scale(bnd),
            "spot_dist_range_m": list(cspec.spot_dist_range_m(bnd)),
            "smoke_speed_factor": cspec.smoke_speed_factor,
            "summary": dr.summary_dict(),
        }
    if scenario_id == "HIST":
        diag_bounds["low"] = diag_bounds["central"]
        diag_bounds["high"] = diag_bounds["central"]

    # Village-level cause map for exact HIST -> Warming migration audit
    central_causes_by_v = {
        str(v): central_diag_report.villages[v].cause
        for v in central_diag_report.threatened_villages
    }

    # 2. Setup coupled pipeline on climate-scaled snapshot (G3r_1000m, severe BPR, Police, CTM)
    sh_set = set(snap_clim.task.shelters)
    cfg = FleetConfig(
        F=2, C_van=8, K=2, shelter_constrained=True,
        priority_mode="trapped_equity_first", dispatcher="milp",
        ilp_time_cap_s=3.0, crew_reachability_filter=True,
    )
    snap_sev, cres_sev = build_snapshot_congestion(snap_clim, stress_level="severe")
    prot = set(snap_clim.task.villages) | sh_set | set(snap_clim.staging_depots)
    crew_tn = compute_crew_node_arrivals(snap_clim.graph, snap_clim.staging_depots)
    g_free_c, _ = build_corridors_g3_reach_aware(snap_clim.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
    snap_c = clone_snapshot_with_graph(snap_clim, g_free_c)

    g_sev_c = attach_fixed_corridor_partition(snap_sev.graph, g_free_c)
    snap_sev_c = clone_snapshot_with_graph(snap_sev, g_sev_c)
    pcorrs = build_police_corridors(
        g_sev_c, cres_sev.D_free, cres_sev.edge_loads, snap_clim.staging_depots, g_approach=g_free_c,
    )
    adm_pids_ranked = [
        pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
        if p.admissible
    ]
    ctm_net_nom, ctm_base_res = build_snapshot_ctm(
        snap_c, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=SETUP_DELAY_S,
    )

    spot_range = cspec.spot_dist_range_m("central")
    smoke_sf = cspec.smoke_speed_factor
    smoke_lead_s = cspec.smoke_lead_s
    smoke_dist_m = cspec.smoke_dist_m

    # Shared threatened target pool
    e1_pids = adm_pids_ranked[:2]
    g_e1_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e1_pids) if e1_pids else g_sev_c
    snap_e1_pol = clone_snapshot_with_graph(snap_sev_c, g_e1_pol)
    hg_e1 = solve_p3_parametric(g_e1_pol, snap_clim.task, k=2, max_delta=3600)
    ctx_e1 = FleetContext(snap_e1_pol, g_e1_pol, hg_e1, cfg)
    threatened_pool = list(ctx_e1.threatened_villages)
    default_starts = [snap_clim.staging_depots[f % len(snap_clim.staging_depots)] for f in range(cfg.F)]

    # Policy E1: Deterministic Nominal MILP on climate-scaled severe BPR (no PNR)
    sched_e1 = select_synergy(ctx_e1)
    e1_holds = dict(sched_e1.budget_holds_s)

    # Policy E4: Siloed Human Baselines (fire-head corridors + top-vol Police + greedy vans)
    e4_pids = adm_pids_ranked[:2]
    fx, fy = snap_clim.fire_head_xy if snap_clim.fire_head_xy else (0.0, 0.0)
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

    # Policy E2: Static 2.0x 3-Speed PNR + Green on severe BPR (same climate forecast, blind to CTM/spotting/smoke)
    def _plan_static_e2(base_snap_sev_c, base_g_free_c, base_cres_sev, base_pcorrs, base_adm_pids, base_threat_pool):
        s2x = scale_snapshot_fire_speed(base_snap_sev_c, 2.0)
        g2x = attach_fixed_corridor_partition(s2x.graph, base_g_free_c)
        cr2x = compute_crew_reachability(g2x, base_snap_sev_c.staging_depots)
        adm_c2x = {cid for cid, info in cr2x.items() if info.get("reachable_with_buffer")}
        pids2 = [
            pid for pid in base_adm_pids
            if all((not g2x.B[e] or g2x.B[e][0][0] >= (base_pcorrs[pid].police_travel_s or 0) + POLICE_REACH_BUFFER_S) for e in base_pcorrs[pid].edges)
        ][:2]
        g_pol2 = apply_police_contraflow(base_snap_sev_c.graph, base_cres_sev.D_free, base_pcorrs, pids2) if pids2 else base_snap_sev_c.graph
        hg2 = solve_p3_parametric(g_pol2, base_snap_sev_c.task, k=2, max_delta=3600)
        imp2: dict[int, float] = {}
        for v in base_threat_pool:
            dem_v = float(base_snap_sev_c.village_meta[v].demand_residents)
            for h in hg2.hyperedges_by_village.get(v, ()):
                for c in h.corridors:
                    if c in adm_c2x:
                        imp2[c] = imp2.get(c, 0.0) + dem_v
        holds2 = {c: 3600 for c in sorted(imp2, key=lambda c: (-imp2[c], c))[:2]}
        g_def2 = g_pol2.apply_defense(holds2) if holds2 else g_pol2
        g_env2 = build_conservative_escape_graph(g_pol2, accel_alpha=2.0, early_shift_s=0, t_now=0)
        d_stat2 = TimeDependentTravelTimes(D_base=list(g_pol2.D), H=g_pol2.H)
        or2 = EscapeOracleTD(g_env2, set(base_snap_sev_c.task.shelters), d_stat2)
        hubs2 = select_green_ensemble_hubs(base_snap_sev_c, g_env2, d_stat2, n_vans=cfg.F)
        tr2 = {v for v in base_threat_pool if not hg2.baseline_vdep.get(v)}
        sch2 = solve_fleet_schedule_td(
            base_snap_sev_c, g_def2, TimeDependentTravelTimes(D_base=list(g_def2.D), H=g_def2.H), cfg,
            trapped_villages=tr2, escape_oracle=or2, max_entrapment_exposure_s=0,
            start_nodes=hubs2, target_villages=base_threat_pool,
        )
        return pids2, holds2, sch2

    e2_pids, e2_holds, sched_e2 = _plan_static_e2(
        snap_sev_c, g_free_c, cres_sev, pcorrs, adm_pids_ranked, threatened_pool,
    )

    # Policy E2_hist_unadapted: Historical (1.0x) static E2 doctrine executed unadapted under warming!
    if scenario_id == "HIST":
        e2h_pids, e2h_holds, sched_e2h = e2_pids, e2_holds, sched_e2
    else:
        snap_h_sev, cres_h_sev = build_snapshot_congestion(snap_hist, stress_level="severe")
        g_h_sev_c = attach_fixed_corridor_partition(snap_h_sev.graph, g_free_c)
        snap_h_sev_c = clone_snapshot_with_graph(snap_h_sev, g_h_sev_c)
        e2h_pids, e2h_holds, sched_e2h = _plan_static_e2(
            snap_h_sev_c, g_free_c, cres_h_sev, pcorrs, adm_pids_ranked, threatened_pool,
        )

    # Policy E3_cc100 (M=50 Calibration Quantile + CTM + Smoke + Green Pre-Staging)
    t_cal0 = time.perf_counter()
    cal_seed = CAL_SEED_BASE + sc_idx * 10000
    anchor_wind, cal_worlds = generate_fire_ensemble(
        snap_c, n_members=M_CAL_CLIMATE, base_seed=cal_seed,
        wind_speed_range=cspec.wind_speed_range,
        spot_dist_range_m=spot_range,
        smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
        smoke_speed_factor=smoke_sf,
    )
    cal_dtds = []
    cal_dists = []
    for w in cal_worlds:
        wn = _world_ctm_network(ctm_net_nom, w.graph)
        cr = run_ctm_simulation(w.graph, wn, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=SETUP_DELAY_S)
        dsm = cr.d_td.apply_smoke_slowdown(w.smoke_start_by_edge, speed_factor=smoke_sf)
        cal_dtds.append(dsm)
        cal_dists.append(_staging_node_arrivals_td(w.graph, dsm, snap_clim.staging_depots))

    g_env_100, d_td_env_100 = build_ensemble_quantile_escape_envelope(
        cal_worlds, cal_dtds, quantile_rank_from_worst=0, base_graph_template=g_free_c,
    )
    oracle_e3 = EscapeOracleTD(g_env_100, sh_set, d_td_env_100)
    e3_hubs = select_green_ensemble_hubs(snap_c, g_env_100, d_td_env_100, n_vans=cfg.F)

    e3_pids: list[int] = []
    for pid in adm_pids_ranked[:8]:
        ok_p = sum(
            1 for m in range(M_CAL_CLIMATE)
            if _police_corridor_reach_from_dist(cal_worlds[m].graph, cal_dists[m], pcorrs[pid])[0]
        )
        if ok_p >= int(math.ceil(0.95 * M_CAL_CLIMATE)):
            e3_pids.append(pid)
            if len(e3_pids) >= 2:
                break

    hg_nom = solve_p3_parametric(g_free_c, snap_clim.task, k=2, max_delta=3600)
    cid_imp: dict[int, float] = {}
    for v in threatened_pool:
        dem_v = float(snap_clim.village_meta[v].demand_residents)
        for h in hg_nom.hyperedges_by_village.get(v, ()):
            for c in h.corridors:
                cid_imp[c] = cid_imp.get(c, 0.0) + dem_v
    top_cids = sorted(cid_imp, key=lambda c: (-cid_imp[c], c))[:24]
    e3_holds: dict[int, int] = {}
    for c in top_cids:
        if sum(1 for m in range(M_CAL_CLIMATE) if _crew_corridor_reach_from_dist(cal_worlds[m].graph, cal_dists[m], c)[0]) == M_CAL_CLIMATE:
            e3_holds[c] = 3600
            if len(e3_holds) >= 2:
                break

    g_env_100_def = g_env_100.apply_defense(e3_holds) if e3_holds else g_env_100
    rt_e3_base = eval_td_round_trip_all_villages(g_env_100, snap_clim.task, d_td_env_100)
    tr_e3 = {v for v in threatened_pool if not rt_e3_base.get(v)}
    sched_e3 = solve_fleet_schedule_td(
        snap_c, g_env_100_def, d_td_env_100, cfg,
        trapped_villages=tr_e3, escape_oracle=oracle_e3,
        max_entrapment_exposure_s=0, start_nodes=e3_hubs, target_villages=threatened_pool,
    )
    cal_wall_s = round(time.perf_counter() - t_cal0, 3)
    del cal_worlds, cal_dtds, cal_dists

    # 3. Generate 20 Held-Out Unseen OOS Climate Worlds & Evaluate All 5 Policies
    oos_seed = OOS_SEED_BASE + sc_idx * 10000
    _, oos_worlds = generate_fire_ensemble(
        snap_c, n_members=N_OOS_PER_CELL, base_seed=oos_seed,
        wind_speed_range=cspec.wind_speed_range,
        spot_dist_range_m=spot_range,
        smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
        smoke_speed_factor=smoke_sf,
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
        "E2_hist_unadapted": (e2h_pids, e2h_holds, sched_e2h.trips, sched_e2h.residents_transported),
        "E2_static_pnr": (e2_pids, e2_holds, sched_e2.trips, sched_e2.residents_transported),
        "E3_cc100_M50": (e3_pids, e3_holds, sched_e3.trips, sched_e3.residents_transported),
    }
    rows_by_pol: dict[str, list[dict]] = {pn: [] for pn in POLICY_NAMES}

    for m, wm in enumerate(oos_worlds):
        gm = wm.graph
        w_net = _world_ctm_network(ctm_net_nom, gm)
        c_base = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=SETUP_DELAY_S)
        dtd_base = c_base.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=smoke_sf)
        dist_base = _staging_node_arrivals_td(gm, dtd_base, snap_clim.staging_depots)
        or_base = EscapeOracleTD(gm, sh_set, dtd_base)
        pol_cache: dict[tuple[int, ...], tuple[TimeDependentTravelTimes, list[int], EscapeOracleTD]] = {
            (): (dtd_base, dist_base, or_base)
        }

        def _realize(pids: list[int], holds: dict[int, int]):
            spids = tuple(pid for pid in pids if _police_corridor_reach_from_dist(gm, dist_base, pcorrs[pid])[0])
            if spids not in pol_cache:
                cp = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=list(spids), setup_delay_s=SETUP_DELAY_S)
                dp = cp.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=smoke_sf)
                dst_p = _staging_node_arrivals_td(gm, dp, snap_clim.staging_depots)
                or_p = EscapeOracleTD(gm, sh_set, dp)
                pol_cache[spids] = (dp, dst_p, or_p)
            dtd_r, dist_r, or_r = pol_cache[spids]
            sholds = {c: d for c, d in holds.items() if _crew_corridor_reach_from_dist(gm, dist_r, c)[0]}
            gr = gm.apply_defense(sholds) if sholds else gm
            crew_ok = (len(sholds) == len(holds)) and (len(spids) == len(pids))
            return gr, dtd_r, or_r, sholds, crew_ok

        for pn, (pids, holds, trips, _) in ol_specs.items():
            gr, dtd_r, or_r, sholds, crew_ok = _realize(pids, holds)
            sim = verify_trips_on_td_world(gr, dtd_r, trips, sh_set, snap_clim.task.tau_load, escape_oracle_true=or_r)
            rows_by_pol[pn].append({
                "member_id": m,
                "zero_entrapment": sim["zero_entrapment"],
                "entrapments": sim["entrapments"],
                "safe_aborts": sim["safe_aborts"],
                "completed_residents": sim["completed_residents"],
                "completed_trips": sim["completed_trips"],
                "planned_trips": sim["planned_trips"],
                "all_crews_reachable": crew_ok,
                "replan_latencies_s": [],
            })
            if pn == "E3_cc100_M50":
                cl_res = CL.simulate_closed_loop_world(
                    snap_c, delta_replan_s=CLOSED_LOOP_CADENCE_S,
                    initial_trips=sched_e3.trips, initial_holds=e3_holds, initial_starts=e3_hubs,
                    g_nom=g_free_c, g_esc_0=g_env_100, d_esc_0=d_td_env_100,
                    wm=wm, g_real=gr, d_td_real=dtd_r, esc_oracle_true=or_r,
                    surv_holds=sholds, cfg=cfg, trapped_set=tr_e3, threatened_pool=threatened_pool,
                    precomp_nom=precomp_nom,
                )
                rows_by_pol["ClosedLoop_E3_300s"].append({
                    "member_id": m,
                    "zero_entrapment": cl_res["zero_entrapment"],
                    "entrapments": cl_res["entrapments"],
                    "safe_aborts": cl_res["safe_aborts_total"],
                    "safe_aborts_proactive": cl_res["safe_aborts_proactive"],
                    "completed_residents": cl_res["completed_residents"],
                    "completed_trips": cl_res["completed_trips"],
                    "planned_trips": len(sched_e3.trips),
                    "all_crews_reachable": crew_ok,
                    "replan_latencies_s": cl_res["replan_latencies_s"],
                })

    pol_summaries: dict[str, dict] = {}
    planned_map = {
        "E4_siloed_human": sched_e4.residents_transported,
        "E1_det_nominal": sched_e1.residents_transported,
        "E2_hist_unadapted": sched_e2h.residents_transported,
        "E2_static_pnr": sched_e2.residents_transported,
        "E3_cc100_M50": sched_e3.residents_transported,
        "ClosedLoop_E3_300s": sched_e3.residents_transported,
    }
    for pn in POLICY_NAMES:
        rows = rows_by_pol[pn]
        nw = len(rows)
        nze = sum(1 for r in rows if r["zero_entrapment"])
        ncr = sum(1 for r in rows if r["all_crews_reachable"])
        tot_ent = sum(r["entrapments"] for r in rows)
        tot_ab = sum(r["safe_aborts"] for r in rows)
        tot_tr = sum(r["planned_trips"] for r in rows)
        res_vals = [r["completed_residents"] for r in rows]
        lats = [x * 1000.0 for r in rows for x in r["replan_latencies_s"]]
        ze_r, ze_lo, ze_hi = wilson_ci95(nze, nw)
        cr_r, cr_lo, cr_hi = wilson_ci95(ncr, nw)
        ent_r, ent_lo, ent_hi = wilson_ci95(nw - nze, nw)
        pol_summaries[pn] = {
            "worlds": nw,
            "zero_entrapment_worlds": nze,
            "entrapped_worlds": nw - nze,
            "zero_entrapment_rate": ze_r,
            "zero_entrapment_ci95": [ze_lo, ze_hi],
            "entrapment_world_rate": ent_r,
            "entrapment_world_ci95": [ent_lo, ent_hi],
            "total_entrapments": tot_ent,
            "total_safe_aborts": tot_ab,
            "total_trips_simulated": tot_tr,
            "crew_reachable_worlds": ncr,
            "crew_reachable_rate": cr_r,
            "crew_reachable_ci95": [cr_lo, cr_hi],
            "planned_residents": int(planned_map[pn]),
            "realized_residents_mean": round(float(np.mean(res_vals)), 2),
            "realized_residents_min": int(min(res_vals)) if res_vals else 0,
            "realized_residents_max": int(max(res_vals)) if res_vals else 0,
            "replan_latency_median_ms": round(float(np.median(lats)), 2) if lats else 0.0,
            "replan_latency_p95_ms": round(float(np.percentile(lats, 95)), 2) if lats else 0.0,
            "_raw_latencies_ms": [round(x, 2) for x in lats],
        }

    # 4. Export & independently verify 1 standalone climate certificate for this cell
    cert_dir = ROOT / "results" / "certificates"
    cert_dir.mkdir(parents=True, exist_ok=True)
    nom_smoke = compute_smoke_ring_start_by_edge(
        g_free_c, anchor_wind["wx"], anchor_wind["wy"],
        smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
    )
    cert_rec = _export_climate_cell_certificate(
        bspec["short_id"], scenario_id, snap_c, g_free_c, pcorrs, adm_pids_ranked[:2],
        ctm_net_nom, ctm_base_res, nom_smoke, smoke_sf, smoke_lead_s, smoke_dist_m,
        pol_summaries["E3_cc100_M50"], cspec.to_dict("central"), cert_dir,
    )

    wall_s = round(time.perf_counter() - t0, 3)
    print(
        f"  [CELL DONE] {bspec['short_id']:16s} x {scenario_id:12s} | "
        f"E2 ZE={pol_summaries['E2_static_pnr']['zero_entrapment_worlds']:2d}/20 (ent={pol_summaries['E2_static_pnr']['total_entrapments']:2d}) | "
        f"E3(M50) ZE={pol_summaries['E3_cc100_M50']['zero_entrapment_worlds']:2d}/20 (ent={pol_summaries['E3_cc100_M50']['total_entrapments']:2d}) | "
        f"CL_E3 ZE={pol_summaries['ClosedLoop_E3_300s']['zero_entrapment_worlds']:2d}/20 (ent={pol_summaries['ClosedLoop_E3_300s']['total_entrapments']:2d}) | "
        f"cert={'VALID' if cert_rec['verified'] else 'FAIL'} | {wall_s:.1f}s",
        flush=True,
    )

    return {
        "short_id": bspec["short_id"],
        "biome_key": bspec["biome_key"],
        "biome_label": bspec["biome_label"],
        "snapshot_id": snap_clim.snapshot_id,
        "scenario_id": scenario_id,
        "climate_spec": cspec.to_dict("central"),
        "diagnosis_bounds": diag_bounds,
        "central_causes_by_village": central_causes_by_v,
        "ctm_base_summary": {
            "n_cells": ctm_base_res.n_cells,
            "total_demand_vehicles": ctm_base_res.total_demand_vehicles,
            "peak_network_queue_vehicles": ctm_base_res.peak_network_queue_vehicles,
            "spillback_junction_steps": ctm_base_res.spillback_junction_steps,
            "max_mass_conservation_rel_err": ctm_base_res.max_mass_conservation_rel_err,
        },
        "cal_wall_s": cal_wall_s,
        "oos_policies": pol_summaries,
        "certificate": cert_rec,
        "wall_s": wall_s,
        "worker_peak_rss_mb": _peak_rss_mb(),
    }


def _run_tipping_and_mono_worker(snap_idx: int) -> dict:
    bspec = SIX_BIOME_SPECS[snap_idx]
    snap_hist = _load_biome_snap(bspec)
    mono = verify_climate_monotonicity(snap_hist)
    tip = scan_physical_tipping_point(snap_hist)
    print(
        f"  [TIP/MONO DONE] {bspec['short_id']:16s} | mono_viol={mono['total_monotonicity_violations']} | "
        f"tip_thresholds={tip['tipping_thresholds']} | wall={mono['wall_s']+tip['wall_s']:.1f}s",
        flush=True,
    )
    return {
        "short_id": bspec["short_id"],
        "biome_key": bspec["biome_key"],
        "biome_label": bspec["biome_label"],
        "monotonicity": mono,
        "tipping_scan": tip,
        "worker_peak_rss_mb": _peak_rss_mb(),
    }


def _aggregate_policy_rows(cells: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for pn in POLICY_NAMES:
        nw = sum(c["oos_policies"][pn]["worlds"] for c in cells)
        nze = sum(c["oos_policies"][pn]["zero_entrapment_worlds"] for c in cells)
        ncr = sum(c["oos_policies"][pn]["crew_reachable_worlds"] for c in cells)
        tot_ent = sum(c["oos_policies"][pn]["total_entrapments"] for c in cells)
        tot_ab = sum(c["oos_policies"][pn]["total_safe_aborts"] for c in cells)
        tot_tr = sum(c["oos_policies"][pn]["total_trips_simulated"] for c in cells)
        plan_sum = sum(c["oos_policies"][pn]["planned_residents"] for c in cells)
        real_sum = sum(c["oos_policies"][pn]["realized_residents_mean"] for c in cells)
        lats = [x for c in cells for x in c["oos_policies"][pn].get("_raw_latencies_ms", [])]
        ze_r, ze_lo, ze_hi = wilson_ci95(nze, nw)
        ent_r, ent_lo, ent_hi = wilson_ci95(nw - nze, nw)
        cr_r, cr_lo, cr_hi = wilson_ci95(ncr, nw)
        opt_gap = round(100.0 * (plan_sum - real_sum) / max(1.0, float(plan_sum)), 2)
        out[pn] = {
            "worlds_total": nw,
            "zero_entrapment_worlds": nze,
            "entrapped_worlds": nw - nze,
            "zero_entrapment_rate": ze_r,
            "zero_entrapment_ci95": [ze_lo, ze_hi],
            "entrapment_world_rate": ent_r,
            "entrapment_world_ci95": [ent_lo, ent_hi],
            "total_entrapments": tot_ent,
            "total_safe_aborts": tot_ab,
            "total_trips_simulated": tot_tr,
            "crew_reachable_worlds": ncr,
            "crew_reachable_rate": cr_r,
            "crew_reachable_ci95": [cr_lo, cr_hi],
            "planned_residents_sum": int(plan_sum),
            "realized_residents_mean_sum": round(real_sum, 2),
            "optimism_gap_pct": opt_gap,
            "replan_latency_median_ms": round(float(np.median(lats)), 2) if lats else 0.0,
            "replan_latency_p95_ms": round(float(np.percentile(lats, 95)), 2) if lats else 0.0,
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Experiment IV Part B: CMIP6 Climate-Warming Evacuation Stress Projection.")
    ap.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 4))
    args = ap.parse_args()

    t0_all = time.perf_counter()
    print(
        f"[Exp IV Part B] Running 3-Biome CMIP6 Climate-Warming Stress Projection | "
        f"6 snapshots x 3 scenarios = 18 cells | M={M_CAL_CLIMATE} cal + {N_OOS_PER_CELL} OOS/cell (360 OOS worlds) | "
        f"workers={args.workers}",
        flush=True,
    )

    # 1. Monotonicity & physical tipping-point scans across all 6 snapshots (3 biomes)
    print("[Exp IV Part B.1] Running 7-step climate monotonicity verification & physical tipping-point scans...", flush=True)
    with ProcessPoolExecutor(max_workers=min(args.workers, 6)) as pool:
        tip_mono_rows = list(pool.map(_run_tipping_and_mono_worker, range(len(SIX_BIOME_SPECS))))

    total_mono_viol = sum(r["monotonicity"]["total_monotonicity_violations"] for r in tip_mono_rows)
    if total_mono_viol > 0:
        print(f"ERROR: Found {total_mono_viol} climate monotonicity violations!", flush=True)
        return 1

    # 2. All 18 (snapshot x scenario) cells (diagnosis bounds + 360 OOS climate worlds + 18 certificates)
    jobs = [(si, sc) for si in range(len(SIX_BIOME_SPECS)) for sc in ORDERED_SCENARIO_IDS]
    print(f"[Exp IV Part B.2] Running {len(jobs)} climate cells ({len(jobs)*M_CAL_CLIMATE} cal + {len(jobs)*N_OOS_PER_CELL} OOS worlds)...", flush=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        cell_rows = list(pool.map(_run_climate_cell_worker, jobs))

    # 3. Compute exact village-level Failure-Cause Migration Matrices (HIST -> SSP2_45, HIST -> SSP5_85)
    by_snap_sc = {(r["short_id"], r["scenario_id"]): r for r in cell_rows}
    migration_by_scenario: dict[str, dict] = {}
    for target_sc in ("SSP2_45_2050", "SSP5_85_2090"):
        mat = {c1: {c2: 0 for c2 in ALL_CAUSES} for c1 in ALL_CAUSES}
        open_degraded = {c2: 0 for c2 in ALL_CAUSES if c2 != OPEN_TIER0}
        per_snap_mig = {}
        for bspec in SIX_BIOME_SPECS:
            sid = bspec["short_id"]
            c_hist = by_snap_sc[(sid, "HIST")]["central_causes_by_village"]
            c_warm = by_snap_sc[(sid, target_sc)]["central_causes_by_village"]
            snap_deg = {c2: 0 for c2 in ALL_CAUSES if c2 != OPEN_TIER0}
            for v, ch in c_hist.items():
                cw = c_warm.get(v, ch)
                mat[ch][cw] += 1
                if ch == OPEN_TIER0 and cw != OPEN_TIER0:
                    open_degraded[cw] += 1
                    snap_deg[cw] += 1
            per_snap_mig[sid] = {
                "hist_open_tier0": sum(1 for x in c_hist.values() if x == OPEN_TIER0),
                "open_degraded_to": snap_deg,
                "open_degraded_total": sum(snap_deg.values()),
            }
        migration_by_scenario[target_sc] = {
            "transition_matrix_all_6snaps": mat,
            "open_tier0_degraded_total": sum(open_degraded.values()),
            "open_tier0_degraded_breakdown": open_degraded,
            "per_snapshot": per_snap_mig,
        }

    # 4. Aggregate failure-cause distributions (low/central/high) & 360-world OOS metrics by scenario and biome
    agg_by_scenario: dict[str, dict] = {}
    for sc in ORDERED_SCENARIO_IDS:
        sc_cells = [r for r in cell_rows if r["scenario_id"] == sc]
        diag_agg_bounds = {}
        for bnd in ("low", "central", "high"):
            diag_agg_bounds[bnd] = {
                "counts_active_threatened": {
                    c: sum(r["diagnosis_bounds"][bnd]["summary"]["counts_active_threatened"][c] for r in sc_cells)
                    for c in ALL_CAUSES
                },
                "counts_all_threatened": {
                    c: sum(r["diagnosis_bounds"][bnd]["summary"]["counts_all_threatened"][c] for r in sc_cells)
                    for c in ALL_CAUSES
                },
            }
        agg_by_scenario[sc] = {
            "climate_spec": CLIMATE_SCENARIOS[sc].to_dict("central"),
            "diagnosis_pooled_6snaps": diag_agg_bounds,
            "oos_120_worlds": _aggregate_policy_rows(sc_cells),
        }

    agg_by_biome_scenario: dict[str, dict] = {}
    for bkey in ("korean_mountain_pine", "ca_foothill_chaparral", "hi_coastal_grass_wind"):
        agg_by_biome_scenario[bkey] = {}
        for sc in ORDERED_SCENARIO_IDS:
            sub = [r for r in cell_rows if r["biome_key"] == bkey and r["scenario_id"] == sc]
            agg_by_biome_scenario[bkey][sc] = {
                "counts_active_central": {
                    c: sum(r["diagnosis_bounds"]["central"]["summary"]["counts_active_threatened"][c] for r in sub)
                    for c in ALL_CAUSES
                },
                "oos_40_worlds": _aggregate_policy_rows(sub),
            }

    # 5. Climate-Adaptation Resilience Recovery (pooled & per-biome)
    resilience_recovery: dict[str, dict] = {}
    for warm_sc in ("SSP2_45_2050", "SSP5_85_2090"):
        hist_p = agg_by_scenario["HIST"]["oos_120_worlds"]
        warm_p = agg_by_scenario[warm_sc]["oos_120_worlds"]
        resilience_recovery[warm_sc] = {
            "pooled_vs_E2_hist_unadapted_using_ClosedLoop_E3": compute_adaptation_resilience_recovery(
                ent_static_hist=hist_p["E2_hist_unadapted"]["total_entrapments"],
                ent_static_warm=warm_p["E2_hist_unadapted"]["total_entrapments"],
                ent_adapted_warm=warm_p["ClosedLoop_E3_300s"]["total_entrapments"],
                res_static_hist=hist_p["E2_hist_unadapted"]["realized_residents_mean_sum"],
                res_static_warm=warm_p["E2_hist_unadapted"]["realized_residents_mean_sum"],
                res_adapted_hist=hist_p["ClosedLoop_E3_300s"]["realized_residents_mean_sum"],
                res_adapted_warm=warm_p["ClosedLoop_E3_300s"]["realized_residents_mean_sum"],
            ),
            "pooled_vs_E2_using_E3_M50": compute_adaptation_resilience_recovery(
                ent_static_hist=hist_p["E2_static_pnr"]["total_entrapments"],
                ent_static_warm=warm_p["E2_static_pnr"]["total_entrapments"],
                ent_adapted_warm=warm_p["E3_cc100_M50"]["total_entrapments"],
                res_static_hist=hist_p["E2_static_pnr"]["realized_residents_mean_sum"],
                res_static_warm=warm_p["E2_static_pnr"]["realized_residents_mean_sum"],
                res_adapted_hist=hist_p["E3_cc100_M50"]["realized_residents_mean_sum"],
                res_adapted_warm=warm_p["E3_cc100_M50"]["realized_residents_mean_sum"],
            ),
            "pooled_vs_E2_using_ClosedLoop_E3": compute_adaptation_resilience_recovery(
                ent_static_hist=hist_p["E2_static_pnr"]["total_entrapments"],
                ent_static_warm=warm_p["E2_static_pnr"]["total_entrapments"],
                ent_adapted_warm=warm_p["ClosedLoop_E3_300s"]["total_entrapments"],
                res_static_hist=hist_p["E2_static_pnr"]["realized_residents_mean_sum"],
                res_static_warm=warm_p["E2_static_pnr"]["realized_residents_mean_sum"],
                res_adapted_hist=hist_p["ClosedLoop_E3_300s"]["realized_residents_mean_sum"],
                res_adapted_warm=warm_p["ClosedLoop_E3_300s"]["realized_residents_mean_sum"],
            ),
            "pooled_vs_E1_using_ClosedLoop_E3": compute_adaptation_resilience_recovery(
                ent_static_hist=hist_p["E1_det_nominal"]["total_entrapments"],
                ent_static_warm=warm_p["E1_det_nominal"]["total_entrapments"],
                ent_adapted_warm=warm_p["ClosedLoop_E3_300s"]["total_entrapments"],
                res_static_hist=hist_p["E1_det_nominal"]["realized_residents_mean_sum"],
                res_static_warm=warm_p["E1_det_nominal"]["realized_residents_mean_sum"],
                res_adapted_hist=hist_p["ClosedLoop_E3_300s"]["realized_residents_mean_sum"],
                res_adapted_warm=warm_p["ClosedLoop_E3_300s"]["realized_residents_mean_sum"],
            ),
            "pooled_vs_E4_using_ClosedLoop_E3": compute_adaptation_resilience_recovery(
                ent_static_hist=hist_p["E4_siloed_human"]["total_entrapments"],
                ent_static_warm=warm_p["E4_siloed_human"]["total_entrapments"],
                ent_adapted_warm=warm_p["ClosedLoop_E3_300s"]["total_entrapments"],
                res_static_hist=hist_p["E4_siloed_human"]["realized_residents_mean_sum"],
                res_static_warm=warm_p["E4_siloed_human"]["realized_residents_mean_sum"],
                res_adapted_hist=hist_p["ClosedLoop_E3_300s"]["realized_residents_mean_sum"],
                res_adapted_warm=warm_p["ClosedLoop_E3_300s"]["realized_residents_mean_sum"],
            ),
        }

    # Strip raw latencies before JSON serialization
    certs = [r["certificate"] for r in cell_rows]
    for r in cell_rows:
        for pn in POLICY_NAMES:
            r["oos_policies"][pn].pop("_raw_latencies_ms", None)

    certs_passed = sum(1 for c in certs if c["verified"])
    wall_all = round(time.perf_counter() - t0_all, 3)

    out = {
        "experiment": "Experiment IV Part B: CMIP6 / IPCC AR6 Climate-Warming Evacuation Stress Projection (3 Biomes, 360 OOS Worlds)",
        "m_calibration": M_CAL_CLIMATE,
        "n_oos_per_cell": N_OOS_PER_CELL,
        "total_cells": len(cell_rows),
        "total_oos_worlds": len(cell_rows) * N_OOS_PER_CELL,
        "total_monotonicity_violations": total_mono_viol,
        "certificates_summary": {
            "total": len(certs),
            "passed": certs_passed,
            "failed": len(certs) - certs_passed,
            "certificates": certs,
        },
        "aggregate_all_360_oos_worlds": _aggregate_policy_rows(cell_rows),
        "aggregate_by_scenario": agg_by_scenario,
        "aggregate_by_biome_and_scenario": agg_by_biome_scenario,
        "failure_cause_migration": migration_by_scenario,
        "climate_adaptation_resilience_recovery": resilience_recovery,
        "monotonicity_and_tipping_by_snapshot": tip_mono_rows,
        "cells": cell_rows,
        "wall_s": wall_all,
        "max_worker_peak_rss_mb": max(
            [r["worker_peak_rss_mb"] for r in cell_rows] + [r["worker_peak_rss_mb"] for r in tip_mono_rows]
        ),
    }

    out_path = ROOT / "results" / "exp4_climate_projection.json"
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print(
        f"\n[Exp IV Part B DONE] wall={wall_all:.1f}s | mono_viol={total_mono_viol} | "
        f"certs={certs_passed}/{len(certs)} VALID | max_rss={out['max_worker_peak_rss_mb']} MB",
        flush=True,
    )
    for sc in ORDERED_SCENARIO_IDS:
        p = agg_by_scenario[sc]["oos_120_worlds"]
        print(
            f"  {sc:12s} (120 OOS w): "
            f"E4={p['E4_siloed_human']['zero_entrapment_worlds']:3d}/120(ent={p['E4_siloed_human']['total_entrapments']:3d}) | "
            f"E1={p['E1_det_nominal']['zero_entrapment_worlds']:3d}/120(ent={p['E1_det_nominal']['total_entrapments']:3d}) | "
            f"E2={p['E2_static_pnr']['zero_entrapment_worlds']:3d}/120(ent={p['E2_static_pnr']['total_entrapments']:3d}) | "
            f"E3(M50)={p['E3_cc100_M50']['zero_entrapment_worlds']:3d}/120(ent={p['E3_cc100_M50']['total_entrapments']:2d}) | "
            f"CL_E3={p['ClosedLoop_E3_300s']['zero_entrapment_worlds']:3d}/120(ent={p['ClosedLoop_E3_300s']['total_entrapments']:2d})",
            flush=True,
        )
    return 0 if (total_mono_viol == 0 and certs_passed == len(certs)) else 1


if __name__ == "__main__":
    sys.exit(main())
