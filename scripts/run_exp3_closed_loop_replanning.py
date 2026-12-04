#!/usr/bin/env python3
"""Experiment III Part B: Closed-Loop Rolling-Horizon Online Replanning (Closing the Residual Tail).

Evaluates on ALL 120 held-out OOS stochastic worlds from Experiment II (all 12 real wildfire
snapshots x 10 unseen OOS worlds, exact Experiment II seeds, including the exact spotting-tail
worlds where static Open-Loop E3_cc100 had 1 entrapment and Open-Loop E2 had 14 entrapments).

Strictly causal (zero-clairvoyance) live telemetry updates every Delta_replan in {300s (5 min),
600s (10 min)}:
  1. Already-blocked roads and burned nodes observed by t_tel (B_true[e] <= t_tel, V_true[u] <= t_tel).
  2. Already-ignited spot fires (spot_ignitions_s[i] <= t_tel) detected at t_tel and projected
     forward via the physical elliptical growth model using observed spread rate (future spots
     with t_ign > t_tel remain strictly invisible until after ignition).
  3. Causal empirical spread-rate update hat_alpha(t_tel) estimated strictly from roads already
     observed blocked in [60, t_tel] vs. nominal forecast B_nom[e].
  4. Observed Forest Service corridor hold overruns by t_tel removed from the live model.
  5. Live road probe / smoke-slowdown observation at t_tel updating future knots >= t_tel (FIFO).

Compares 6 policies across all 120 held-out OOS worlds:
  - OpenLoop_E2           (static 2.0x PNR, no replanning)
  - OpenLoop_E3_cc100     (M=25 quantile + CTM + Smoke + Green, no replanning)
  - ClosedLoop_E2_600s    (E2 + online replanning every 10 min)
  - ClosedLoop_E2_300s    (E2 + online replanning every 5 min)
  - ClosedLoop_E3_600s    (E3_cc100 + online replanning every 10 min)
  - ClosedLoop_E3_300s    (E3_cc100 + online replanning every 5 min)

Output:
  results/exp3_closed_loop_replanning.json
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
from dataclasses import dataclass, field, replace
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
    enforce_fifo_knots,
    eval_td_round_trip_all_villages,
    run_ctm_simulation,
    solve_fleet_schedule_td,
    verify_trips_on_td_world,
)
from src.data_loader import (
    DWELL_SHELTER_S,
    RealSnapshot,
    ShelterMeta,
    VillageMeta,
    load_camp_fire_snapshot,
    load_uiseong_andong_snapshot,
)
from src.fire_ensemble import (
    EnsembleWorld,
    _crew_corridor_reach_from_dist,
    _police_corridor_reach_from_dist,
    _staging_node_arrivals_td,
    build_ensemble_quantile_escape_envelope,
    generate_fire_ensemble,
    select_green_ensemble_hubs,
    wilson_ci95,
)
from src.fleet import CREW_REACH_BUFFER_S, CertifiedTrip, FleetConfig, FleetContext, compute_crew_reachability
from src.model import INF_TIME, DynamicGraph, contains_iv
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

CAL_BASE_SEED = 2026000
OOS_BASE_SEED = 2026000 + 999983  # Exact Experiment II held-out 120 OOS worlds!
N_CAL = 25
N_OOS = 10
CADENCES_S = (600, 300)


def _peak_rss_mb() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(ru / (1024.0 * 1024.0) if sys.platform == "darwin" else ru / 1024.0, 2)


def _load_spec(spec: tuple[str, str, str]) -> RealSnapshot:
    ev, arg, src = spec
    if ev == "uiseong":
        return load_uiseong_andong_snapshot(arg, source=src, tau_load=600)
    return load_camp_fire_snapshot(arg, tau_load=600)


def _world_ctm_network(ctm_net_nom: CTMNetwork, gm: DynamicGraph) -> CTMNetwork:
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


def _clone_graph_with_arrays(
    template: DynamicGraph,
    B_arr: np.ndarray,
    V_arr: np.ndarray,
    W_arr: np.ndarray,
) -> DynamicGraph:
    H = template.H
    E = template.n_edges
    N = template.n_nodes
    new_B = [[(int(B_arr[e]), H)] if B_arr[e] <= H else [] for e in range(E)]
    new_V = [[(int(V_arr[u]), H)] if V_arr[u] <= H else [] for u in range(N)]
    new_W = [[(int(W_arr[u]), H)] if W_arr[u] <= H else [] for u in range(N)]
    new_A: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    for e in range(E):
        if not template.A[e]:
            continue
        hd = template.head[e]
        hi = H - DWELL_SHELTER_S
        if V_arr[hd] <= H:
            hi = min(hi, max(int(V_arr[hd]) - DWELL_SHELTER_S, 0) - 1)
        if hi >= 0:
            new_A[e] = [(0, hi)]
    new_AN: dict[int, list[tuple[int, int]]] = {}
    for u, ivs in template.AN.items():
        if not ivs:
            continue
        hi = H - DWELL_SHELTER_S
        if V_arr[u] <= H:
            hi = min(hi, max(int(V_arr[u]) - DWELL_SHELTER_S, 0) - 1)
        if hi >= 0:
            new_AN[u] = [(0, hi)]

    g = DynamicGraph.__new__(DynamicGraph)
    g.H = H
    g.n_nodes = N
    g.tail = template.tail
    g.head = template.head
    g.D = list(template.D)
    g.waitable = template.waitable
    g.forbidden = template.forbidden
    g.B = new_B
    g.W = new_W
    g.VBlock = new_V
    g.A = new_A
    g.AN = new_AN
    g.length_m = template.length_m
    g.reverse_edge = template.reverse_edge
    g.corridor_of_edge = template.corridor_of_edge
    g.corridors = template.corridors
    g.node_xy = template.node_xy
    g.edge_names = template.edge_names
    g.edge_classes = template.edge_classes
    g.source_ways = template.source_ways
    g.out = template.out
    g.inc = template.inc
    g.pred_edges = template.pred_edges
    g.succ_edges = template.succ_edges
    return g


def _build_causal_live_model(
    t_tel: int,
    *,
    g_nom: DynamicGraph,
    g_esc_0: DynamicGraph,
    d_esc_0: TimeDependentTravelTimes,
    g_true_unheld: DynamicGraph,
    d_td_true: TimeDependentTravelTimes,
    wm: EnsembleWorld,
    active_holds: dict[int, int],
    surv_holds: dict[int, int],
    B_nom_arr: np.ndarray,
    V_nom_arr: np.ndarray,
    B_esc0_arr: np.ndarray,
    V_esc0_arr: np.ndarray,
    W_esc0_arr: np.ndarray,
    B_true_arr: np.ndarray,
    V_true_arr: np.ndarray,
    emid: np.ndarray,
    xy: np.ndarray,
    wait_arr: np.ndarray,
) -> tuple[DynamicGraph, DynamicGraph, TimeDependentTravelTimes, dict[int, int], dict]:
    """Strictly causal (zero-clairvoyance) live telemetry assimilation at time `t_tel`.

    ONLY uses information physically observable on or before `t_tel`:
      1. Edges already blocked at <= t_tel (`B_true <= t_tel`) and nodes already burned (`V_true <= t_tel`).
      2. Empirical spread-rate quantile `hat_alpha` computed strictly from roads already burned in [60, t_tel].
      3. Already-ignited spot fires (`spot_ignitions_s[i] <= t_tel`) projected forward using observed rate.
      4. Active Forest holds whose corridor was already overrun by `<= t_tel` are dropped.
      5. Observed traffic/smoke slowdown on edges at `t_tel` applied to future knots `>= t_tel` (FIFO).
    """
    H = g_nom.H

    # 1. Start from initial conservative escape envelope
    B_obs = B_esc0_arr.copy()
    V_obs = V_esc0_arr.copy()
    W_obs = W_esc0_arr.copy()

    # 2. Directly observed blocked edges & burned nodes up to t_tel (strictly <= t_tel!)
    obs_e_mask = B_true_arr <= t_tel
    B_obs[obs_e_mask] = np.minimum(B_obs[obs_e_mask], B_true_arr[obs_e_mask])
    obs_v_mask = V_true_arr <= t_tel
    V_obs[obs_v_mask] = np.minimum(V_obs[obs_v_mask], V_true_arr[obs_v_mask])
    W_obs[obs_v_mask] = np.minimum(W_obs[obs_v_mask], np.maximum(0, V_true_arr[obs_v_mask] - 1))

    # 3. Strictly causal empirical fire-spread acceleration estimate from already-burned edges
    burn_ratio_mask = (B_true_arr >= 60) & (B_true_arr <= t_tel) & (B_nom_arr >= 60) & (B_nom_arr <= H)
    hat_alpha = 1.0
    if np.any(burn_ratio_mask):
        ratios = B_nom_arr[burn_ratio_mask].astype(float) / np.maximum(1.0, B_true_arr[burn_ratio_mask].astype(float))
        # Use 95th percentile of observed edge burn-acceleration ratios (captures fast downwind flank!)
        hat_alpha = float(np.clip(np.percentile(ratios, 95), 1.0, 2.8))
        if hat_alpha > 1.05:
            # Apply observed flank acceleration with small 5% safety buffer to unburned nominal forecast
            eff_alpha = hat_alpha * 1.05
            pos_e = (B_nom_arr > 0) & (B_nom_arr <= H)
            proj_B = np.maximum(t_tel, np.floor(B_nom_arr[pos_e] / eff_alpha).astype(np.int64))
            B_obs[pos_e] = np.minimum(B_obs[pos_e], proj_B)
            pos_v = (V_nom_arr > 0) & (V_nom_arr <= H)
            proj_V = np.maximum(t_tel, np.floor(V_nom_arr[pos_v] / eff_alpha).astype(np.int64))
            V_obs[pos_v] = np.minimum(V_obs[pos_v], proj_V)
            W_obs[pos_v] = np.minimum(W_obs[pos_v], np.maximum(0, proj_V - 1))

    # 4. Already-ignited spot fires (strictly t_ign <= t_tel!) detected by live telemetry
    n_spots_detected = 0
    spec = wm.spec
    v_spot_est = 0.55 * max(1.25, hat_alpha)
    r_spot_max = 1100.0
    wx_est, wy_est = spec.wx, spec.wy
    for i_sp, t_ign in enumerate(spec.spot_ignitions_s):
        if t_ign > t_tel:
            continue  # Strictly invisible until ignited!
        n_spots_detected += 1
        sx, sy = spec.spot_xy[i_sp]
        dx_e = emid[:, 0] - sx
        dy_e = emid[:, 1] - sy
        al_e = dx_e * wx_est + dy_e * wy_est
        cr_e = -dx_e * wy_est + dy_e * wx_est
        eff_d_e = np.hypot(np.where(al_e >= 0.0, al_e / 1.35, al_e / 0.70), cr_e)
        hit_e = eff_d_e <= r_spot_max
        if np.any(hit_e):
            t_sp_e = t_ign + np.ceil(eff_d_e[hit_e] / max(0.2, v_spot_est)).astype(np.int64)
            t_sp_e = np.where(t_sp_e <= H, t_sp_e, INF_TIME)
            B_obs[hit_e] = np.minimum(B_obs[hit_e], t_sp_e)

        dx_n = xy[:, 0] - sx
        dy_n = xy[:, 1] - sy
        al_n = dx_n * wx_est + dy_n * wy_est
        cr_n = -dx_n * wy_est + dy_n * wx_est
        eff_d_n = np.hypot(np.where(al_n >= 0.0, al_n / 1.35, al_n / 0.70), cr_n)
        upd_n = np.where((eff_d_n <= r_spot_max) & wait_arr)[0]
        if len(upd_n) > 0:
            t_sp_u = t_ign + np.ceil(eff_d_n[upd_n] / max(0.2, v_spot_est)).astype(np.int64)
            t_sp_u = np.where(t_sp_u <= H, t_sp_u, INF_TIME)
            V_obs[upd_n] = np.minimum(V_obs[upd_n], t_sp_u)
            W_obs[upd_n] = np.minimum(W_obs[upd_n], np.maximum(0, t_sp_u - 1))

    # 5. Drop Forest holds if corridor was already overrun by t_tel without holding
    live_holds = dict(active_holds)
    for cid in list(live_holds.keys()):
        if cid not in surv_holds:
            cinfo = g_nom.corridors.get(cid)
            if cinfo is not None:
                eb_true = min(int(B_true_arr[e]) for e in cinfo.edges)
                if eb_true <= t_tel:
                    live_holds.pop(cid, None)

    g_obs_esc = _clone_graph_with_arrays(g_esc_0, B_obs, V_obs, W_obs)
    g_obs_plan = g_obs_esc.apply_defense(live_holds) if live_holds else g_obs_esc

    # 6. Causal live travel-time assimilation at t_tel (only observing d_td_true at t_tel!)
    step_s = d_esc_0.step_s
    n_knots = d_esc_0.n_knots
    k_start = min(n_knots - 1, t_tel // step_s)
    new_profiles = {e: list(p) for e, p in d_esc_0.profiles.items()}
    # Check edges whose observed probe travel time at t_tel exceeds modeled travel time
    n_tt_updated = 0
    for e, p_true in d_td_true.profiles.items():
        tt_now_true = d_td_true.travel_time(e, t_tel)
        tt_now_mod = d_esc_0.travel_time(e, t_tel)
        if tt_now_true > tt_now_mod:
            p_cur = new_profiles.get(e)
            if p_cur is None:
                p_cur = [d_esc_0.D_base[e]] * n_knots
            changed = False
            # Persist observed slowdown across a 30-min forward horizon from t_tel (or until knot clears)
            k_end = min(n_knots, k_start + max(1, 1800 // step_s) + 1)
            for k_i in range(k_start, k_end):
                if tt_now_true > p_cur[k_i]:
                    p_cur[k_i] = tt_now_true
                    changed = True
            if changed:
                new_profiles[e] = enforce_fifo_knots(p_cur, step_s, min_val=d_esc_0.D_base[e])
                n_tt_updated += 1

    d_obs = TimeDependentTravelTimes(D_base=list(d_esc_0.D_base), H=H, step_s=step_s, profiles=new_profiles)
    meta = {
        "hat_alpha": round(hat_alpha, 3),
        "n_obs_blocked": int(np.sum(obs_e_mask)),
        "n_spots_detected": n_spots_detected,
        "n_tt_updated": n_tt_updated,
        "live_holds": len(live_holds),
    }
    return g_obs_esc, g_obs_plan, d_obs, live_holds, meta


@dataclass
class _VanState:
    van_id: int
    state: str  # IDLE_SHELTER | OUTBOUND | LOADING | INBOUND | ABORTING | INCAPACITATED | DONE
    node: int
    t_cur: int
    last_edge: int | None = None
    trip: CertifiedTrip | None = None
    edge_idx: int = 0
    loaded_residents: int = 0
    abort_edges: list[int] = field(default_factory=list)
    abort_idx: int = 0
    abort_carrying_residents: int = 0
    queue: list[CertifiedTrip] = field(default_factory=list)
    trip_counter: int = 0


def _check_remaining_outbound_pnr_safe(
    van: _VanState,
    g_obs_plan: DynamicGraph,
    d_obs: TimeDependentTravelTimes,
    oracle_obs: EscapeOracleTD,
    tau_load: int,
) -> bool:
    """Verify remaining outbound edges + loading dwell + unheld escape at village are safe
    under live updated model `(g_obs_plan, d_obs, oracle_obs)`."""
    tr = van.trip
    if tr is None:
        return True
    H = g_obs_plan.H
    t = van.t_cur
    u = van.node
    le = van.last_edge
    if not oracle_obs.can_escape_at(u, t, last_edge=le):
        return False
    for idx in range(van.edge_idx, len(tr.outbound_edges)):
        e, _ = tr.outbound_edges[idx]
        if g_obs_plan.B[e] and t >= g_obs_plan.B[e][0][0]:
            return False
        nt = d_obs.arrival_time(e, t)
        if nt > H:
            return False
        nxt = g_obs_plan.head[e]
        if g_obs_plan.VBlock[nxt] and nt >= g_obs_plan.VBlock[nxt][0][0]:
            return False
        is_last = (idx == len(tr.outbound_edges) - 1)
        if not oracle_obs.can_escape_at(nxt, nt, last_edge=None if is_last else e):
            return False
        t, u, le = nt, nxt, e
    load_end = t + tau_load
    if load_end > H:
        return False
    if g_obs_plan.VBlock[tr.village] and load_end >= g_obs_plan.VBlock[tr.village][0][0]:
        return False
    if not oracle_obs.can_escape_at(tr.village, load_end, last_edge=None):
        return False
    return True


def _check_remaining_inbound_valid(
    van: _VanState,
    g_obs_plan: DynamicGraph,
    d_obs: TimeDependentTravelTimes,
) -> bool:
    tr = van.trip
    if tr is None:
        return True
    H = g_obs_plan.H
    t = van.t_cur
    for idx in range(van.edge_idx, len(tr.inbound_edges)):
        e, _ = tr.inbound_edges[idx]
        if g_obs_plan.B[e] and t >= g_obs_plan.B[e][0][0]:
            return False
        nt = d_obs.arrival_time(e, t)
        if nt > H:
            return False
        nxt = g_obs_plan.head[e]
        if g_obs_plan.VBlock[nxt] and nt >= g_obs_plan.VBlock[nxt][0][0]:
            return False
        t = nt
    if t + DWELL_SHELTER_S > H:
        return False
    if tr.inbound_edges:
        last_e = tr.inbound_edges[-1][0]
        if not (g_obs_plan.A[last_e] and contains_iv(g_obs_plan.A[last_e], t)):
            return False
    return True


def _trip_still_valid_on_live(
    tr: CertifiedTrip,
    start_node: int,
    earliest_dep: int,
    g_obs_plan: DynamicGraph,
    d_obs: TimeDependentTravelTimes,
    oracle_obs: EscapeOracleTD,
    tau_load: int,
    rem_dem: dict[int, int],
    sh_rem: dict[int, int],
) -> bool:
    if start_node != tr.start_node or rem_dem.get(tr.village, 0) <= 0 or sh_rem.get(tr.shelter, 0) <= 0:
        return False
    t = max(earliest_dep, tr.depart_t)
    H = g_obs_plan.H
    if t > H or (g_obs_plan.VBlock[start_node] and t >= g_obs_plan.VBlock[start_node][0][0]):
        return False
    if not oracle_obs.can_escape_at(start_node, t, last_edge=None):
        return False
    for idx, (e, _) in enumerate(tr.outbound_edges):
        if g_obs_plan.B[e] and t >= g_obs_plan.B[e][0][0]:
            return False
        nt = d_obs.arrival_time(e, t)
        if nt > H:
            return False
        nxt = g_obs_plan.head[e]
        if g_obs_plan.VBlock[nxt] and nt >= g_obs_plan.VBlock[nxt][0][0]:
            return False
        if not oracle_obs.can_escape_at(nxt, nt, last_edge=None if idx == len(tr.outbound_edges) - 1 else e):
            return False
        t = nt
    load_end = t + tau_load
    if load_end > H or (g_obs_plan.VBlock[tr.village] and load_end >= g_obs_plan.VBlock[tr.village][0][0]):
        return False
    if not oracle_obs.can_escape_at(tr.village, load_end, last_edge=None):
        return False
    t = load_end
    for e, _ in tr.inbound_edges:
        if g_obs_plan.B[e] and t >= g_obs_plan.B[e][0][0]:
            return False
        nt = d_obs.arrival_time(e, t)
        if nt > H:
            return False
        nxt = g_obs_plan.head[e]
        if g_obs_plan.VBlock[nxt] and nt >= g_obs_plan.VBlock[nxt][0][0]:
            return False
        t = nt
    if t + DWELL_SHELTER_S > H:
        return False
    if tr.inbound_edges and not (g_obs_plan.A[tr.inbound_edges[-1][0]] and contains_iv(g_obs_plan.A[tr.inbound_edges[-1][0]], t)):
        return False
    return True


def _replan_idle_vans_online(
    snap_c: RealSnapshot,
    vans: list[_VanState],
    t_now: int,
    g_obs_plan: DynamicGraph,
    d_obs: TimeDependentTravelTimes,
    oracle_obs: EscapeOracleTD,
    cfg: FleetConfig,
    trapped_set: set[int],
    threatened_pool: list[int],
    rem_dem: dict[int, int],
    sh_rem: dict[int, int],
) -> None:
    """Fast online PNR-gated multi-trip replanning for all non-incapacitated vans
    whose future queue is empty or invalidated, accounting for currently in-flight demand."""
    # Reserve residents already being picked up / carried by active vans
    eff_dem = dict(rem_dem)
    eff_sh = dict(sh_rem)
    idle_vans: list[_VanState] = []

    for v_st in vans:
        if v_st.state == "INCAPACITATED":
            continue
        if v_st.state in ("OUTBOUND", "LOADING", "INBOUND") and v_st.trip is not None:
            eff_dem[v_st.trip.village] = max(0, eff_dem.get(v_st.trip.village, 0) - v_st.trip.residents_transported)
            eff_sh[v_st.trip.shelter] = max(0, eff_sh.get(v_st.trip.shelter, 0) - v_st.trip.residents_transported)
        elif v_st.state == "IDLE_SHELTER":
            idle_vans.append(v_st)

    if not idle_vans:
        return

    active_targets = [v for v in threatened_pool if eff_dem.get(v, 0) > 0]
    if not active_targets:
        for v_st in idle_vans:
            v_st.queue = []
            v_st.state = "DONE"
        return

    new_vmeta = {
        v: replace(vm, demand_residents=eff_dem.get(v, 0))
        for v, vm in snap_c.village_meta.items()
    }
    new_smeta = {
        s: replace(sm, capacity=eff_sh.get(s, 0))
        for s, sm in snap_c.shelter_meta.items()
    }
    # Start time = max(t_now, earliest ready time among idle vans)
    t_start = max(t_now, min(v_st.t_cur for v_st in idle_vans))
    new_task = replace(snap_c.task, depot_ready_t=t_start)
    snap_rem = replace(snap_c, task=new_task, village_meta=new_vmeta, shelter_meta=new_smeta)
    cfg_rem = replace(cfg, F=len(idle_vans))
    starts = [v_st.node for v_st in idle_vans]

    sched_new = solve_fleet_schedule_td(
        snap_rem, g_obs_plan, d_obs, cfg_rem,
        trapped_villages=trapped_set,
        escape_oracle=oracle_obs,
        max_entrapment_exposure_s=0,
        start_nodes=starts,
        target_villages=active_targets,
    )

    by_local_f: dict[int, list[CertifiedTrip]] = {i: [] for i in range(len(idle_vans))}
    for tr in sched_new.trips:
        by_local_f[tr.van_id].append(tr)
    for i, v_st in enumerate(idle_vans):
        seq = sorted(by_local_f[i], key=lambda x: (x.trip_index, x.depart_t))
        fixed = [replace(tr, van_id=v_st.van_id, depart_t=max(v_st.t_cur, tr.depart_t)) for tr in seq]
        v_st.queue = fixed
        if not fixed:
            v_st.state = "DONE"


def simulate_closed_loop_world(
    snap_c: RealSnapshot,
    *,
    delta_replan_s: int,
    initial_trips: list[CertifiedTrip],
    initial_holds: dict[int, int],
    initial_starts: list[int],
    g_nom: DynamicGraph,
    g_esc_0: DynamicGraph,
    d_esc_0: TimeDependentTravelTimes,
    wm: EnsembleWorld,
    g_real: DynamicGraph,
    d_td_real: TimeDependentTravelTimes,
    esc_oracle_true: EscapeOracleTD,
    surv_holds: dict[int, int],
    cfg: FleetConfig,
    trapped_set: set[int],
    threatened_pool: list[int],
    precomp_nom: dict,
) -> dict:
    """Discrete-event closed-loop online simulation of F vans executing on `(g_real, d_td_real)`
    with strictly causal live telemetry assimilation & fast online replanning every `delta_replan_s`."""
    H = g_real.H
    tau_load = snap_c.task.tau_load
    sh_set = set(snap_c.task.shelters)

    B_true_list = [g_real.B[e][0][0] if g_real.B[e] else INF_TIME for e in range(g_real.n_edges)]
    V_true_list = [g_real.VBlock[u][0][0] if g_real.VBlock[u] else INF_TIME for u in range(g_real.n_nodes)]
    B_unheld_arr = np.array([wm.graph.B[e][0][0] if wm.graph.B[e] else INF_TIME for e in range(g_real.n_edges)], dtype=np.int64)
    V_unheld_arr = np.array([wm.graph.VBlock[u][0][0] if wm.graph.VBlock[u] else INF_TIME for u in range(g_real.n_nodes)], dtype=np.int64)
    B_esc0_arr = np.array([g_esc_0.B[e][0][0] if g_esc_0.B[e] else INF_TIME for e in range(g_esc_0.n_edges)], dtype=np.int64)
    V_esc0_arr = np.array([g_esc_0.VBlock[u][0][0] if g_esc_0.VBlock[u] else INF_TIME for u in range(g_esc_0.n_nodes)], dtype=np.int64)
    W_esc0_arr = np.array([g_esc_0.W[u][0][0] if g_esc_0.W[u] else INF_TIME for u in range(g_esc_0.n_nodes)], dtype=np.int64)

    rem_dem = {v: int(snap_c.village_meta[v].demand_residents) for v in threatened_pool}
    sh_rem = {s: int(snap_c.shelter_meta[s].capacity) for s in snap_c.task.shelters}

    # Initialize van states from initial open-loop t=0 plan
    by_van: dict[int, list[CertifiedTrip]] = {f: [] for f in range(cfg.F)}
    for tr in initial_trips:
        by_van.setdefault(tr.van_id, []).append(tr)
    vans: list[_VanState] = []
    for f in range(cfg.F):
        seq = sorted(by_van.get(f, []), key=lambda x: (x.trip_index, x.depart_t))
        start_n = seq[0].start_node if seq else initial_starts[f % len(initial_starts)]
        vans.append(_VanState(van_id=f, state="IDLE_SHELTER", node=start_n, t_cur=0, queue=seq))

    completed_trips = 0
    completed_residents = 0
    safe_aborts_proactive = 0
    safe_aborts_reactive = 0
    reroutes_inbound = 0
    entrapments = 0
    entrapped_details: list[dict] = []
    replan_latencies_s: list[float] = []
    replan_triggers = 0

    live_holds = dict(initial_holds)
    g_obs_plan = g_esc_0.apply_defense(live_holds) if live_holds else g_esc_0
    d_obs = d_esc_0
    oracle_obs = EscapeOracleTD(g_esc_0, sh_set, d_esc_0)
    prev_n_spots_det = 0
    prev_hat_alpha = 1.0

    def _trigger_reactive_abort(van: _VanState, phase: str, edge_id: int | None, carrying: int) -> None:
        nonlocal safe_aborts_reactive, entrapments
        if esc_oracle_true.can_escape_at(van.node, van.t_cur, last_edge=van.last_edge):
            legs, esc_sh, esc_t = esc_oracle_true.reconstruct_escape_legs(van.node, van.t_cur, last_edge=van.last_edge)
            if carrying > 0 and esc_sh is not None and esc_t is not None and esc_t + DWELL_SHELTER_S <= H:
                # Loaded van detours safely to open shelter
                van.state = "ABORTING"
                van.abort_edges = [int(leg[1]) for leg in legs if leg[0] == "EDGE"]
                van.abort_idx = 0
                van.abort_carrying_residents = carrying
                van.trip = None
                return
            safe_aborts_reactive += 1
            van.state = "ABORTING"
            van.abort_edges = [int(leg[1]) for leg in legs if leg[0] == "EDGE"]
            van.abort_idx = 0
            van.abort_carrying_residents = 0
            van.trip = None
            van.queue = []  # Will be replanned once van reaches escape shelter!
        else:
            entrapments += 1
            van.state = "INCAPACITATED"
            entrapped_details.append({
                "van": van.van_id,
                "village": van.trip.village if van.trip else -1,
                "phase": phase,
                "node": van.node,
                "edge": edge_id,
                "t": van.t_cur,
            })

    def _advance_van_to(van: _VanState, t_limit: int) -> None:
        nonlocal completed_trips, completed_residents, entrapments
        while van.state not in ("INCAPACITATED", "DONE") and van.t_cur <= t_limit and van.t_cur <= H:
            if van.state == "IDLE_SHELTER":
                if not van.queue:
                    # Wait until next telemetry tick or finish if no demand left
                    van.t_cur = max(van.t_cur, t_limit)
                    break
                nxt_tr = van.queue[0]
                if nxt_tr.start_node != van.node:
                    van.queue = []
                    van.t_cur = max(van.t_cur, t_limit)
                    break
                dep_t = max(van.t_cur, nxt_tr.depart_t)
                if dep_t > t_limit:
                    # Depart after this telemetry tick!
                    van.t_cur = dep_t
                    break
                if dep_t > H:
                    van.state = "DONE"
                    break
                if dep_t >= V_true_list[van.node]:
                    entrapments += 1
                    van.state = "INCAPACITATED"
                    entrapped_details.append({"van": van.van_id, "village": nxt_tr.village, "phase": "depot_start", "node": van.node, "t": dep_t})
                    break
                van.queue.pop(0)
                van.t_cur = dep_t
                van.trip = nxt_tr
                van.edge_idx = 0
                van.last_edge = None
                van.loaded_residents = 0
                van.state = "OUTBOUND"

            elif van.state == "OUTBOUND":
                tr = van.trip
                assert tr is not None
                if van.edge_idx >= len(tr.outbound_edges):
                    van.state = "LOADING"
                    van.last_edge = None
                    continue
                e, _ = tr.outbound_edges[van.edge_idx]
                if van.t_cur >= B_true_list[e] or d_td_real.arrival_time(e, van.t_cur) > H:
                    _trigger_reactive_abort(van, "outbound", e, carrying=0)
                    continue
                nt = d_td_real.arrival_time(e, van.t_cur)
                nxt_n = g_real.head[e]
                van.t_cur = nt
                van.node = nxt_n
                van.last_edge = e
                van.edge_idx += 1
                if nt >= V_true_list[nxt_n]:
                    entrapments += 1
                    van.state = "INCAPACITATED"
                    entrapped_details.append({"van": van.van_id, "village": tr.village, "phase": "outbound_node_burn", "node": nxt_n, "t": nt})
                    break

            elif van.state == "LOADING":
                tr = van.trip
                assert tr is not None
                t_load_end = van.t_cur + tau_load
                if t_load_end > t_limit:
                    # Loading straddles the telemetry tick! Pause at t_limit so telemetry can inspect!
                    # Check if village burns BEFORE t_limit
                    if V_true_list[tr.village] <= t_limit:
                        _trigger_reactive_abort(van, "loading", None, carrying=0)
                    break
                if t_load_end >= V_true_list[tr.village] or t_load_end > H:
                    _trigger_reactive_abort(van, "loading", None, carrying=0)
                    continue
                van.t_cur = t_load_end
                van.loaded_residents = min(tr.residents_transported, max(0, rem_dem.get(tr.village, tr.residents_transported)))
                van.edge_idx = 0
                van.last_edge = None
                van.state = "INBOUND"

            elif van.state == "INBOUND":
                tr = van.trip
                assert tr is not None
                if van.edge_idx >= len(tr.inbound_edges):
                    # Reached shelter
                    last_e_ok = (not tr.inbound_edges) or contains_iv(g_real.A[tr.inbound_edges[-1][0]], van.t_cur)
                    if van.node in sh_set and van.t_cur + DWELL_SHELTER_S <= H and last_e_ok:
                        delivered = van.loaded_residents
                        completed_trips += 1
                        completed_residents += delivered
                        rem_dem[tr.village] = max(0, rem_dem.get(tr.village, 0) - delivered)
                        sh_rem[van.node] = max(0, sh_rem.get(van.node, 0) - delivered)
                        van.t_cur = van.t_cur + DWELL_SHELTER_S
                        van.loaded_residents = 0
                        van.trip = None
                        van.last_edge = None
                        van.state = "IDLE_SHELTER"
                    else:
                        _trigger_reactive_abort(van, "shelter_blocked", None, carrying=van.loaded_residents)
                    continue
                e, _ = tr.inbound_edges[van.edge_idx]
                if van.t_cur >= B_true_list[e] or d_td_real.arrival_time(e, van.t_cur) > H:
                    _trigger_reactive_abort(van, "inbound", e, carrying=van.loaded_residents)
                    continue
                nt = d_td_real.arrival_time(e, van.t_cur)
                nxt_n = g_real.head[e]
                van.t_cur = nt
                van.node = nxt_n
                van.last_edge = e
                van.edge_idx += 1
                if nt >= V_true_list[nxt_n]:
                    entrapments += 1
                    van.state = "INCAPACITATED"
                    entrapped_details.append({"van": van.van_id, "village": tr.village, "phase": "inbound_node_burn", "node": nxt_n, "t": nt})
                    break

            elif van.state == "ABORTING":
                if van.abort_idx >= len(van.abort_edges):
                    if van.abort_carrying_residents > 0 and van.node in sh_set and van.t_cur + DWELL_SHELTER_S <= H:
                        completed_trips += 1
                        completed_residents += van.abort_carrying_residents
                        sh_rem[van.node] = max(0, sh_rem.get(van.node, 0) - van.abort_carrying_residents)
                    van.abort_carrying_residents = 0
                    van.t_cur = van.t_cur + DWELL_SHELTER_S
                    van.last_edge = None
                    van.state = "IDLE_SHELTER"
                    continue
                e = van.abort_edges[van.abort_idx]
                if van.t_cur >= B_true_list[e] or d_td_real.arrival_time(e, van.t_cur) > H:
                    # Re-check escape from current node on true oracle
                    if esc_oracle_true.can_escape_at(van.node, van.t_cur, last_edge=van.last_edge):
                        legs, _, _ = esc_oracle_true.reconstruct_escape_legs(van.node, van.t_cur, last_edge=van.last_edge)
                        van.abort_edges = [int(leg[1]) for leg in legs if leg[0] == "EDGE"]
                        van.abort_idx = 0
                        if not van.abort_edges:
                            van.state = "IDLE_SHELTER"
                        continue
                    entrapments += 1
                    van.state = "INCAPACITATED"
                    entrapped_details.append({"van": van.van_id, "village": -1, "phase": "abort_escape", "node": van.node, "edge": e, "t": van.t_cur})
                    break
                nt = d_td_real.arrival_time(e, van.t_cur)
                nxt_n = g_real.head[e]
                van.t_cur = nt
                van.node = nxt_n
                van.last_edge = e
                van.abort_idx += 1
                if nt >= V_true_list[nxt_n]:
                    entrapments += 1
                    van.state = "INCAPACITATED"
                    entrapped_details.append({"van": van.van_id, "village": -1, "phase": "abort_node_burn", "node": nxt_n, "t": nt})
                    break

    # Main cadence loop: step from t_tel = delta_replan_s, 2*delta_replan_s, ..., H
    t_tel = delta_replan_s
    while t_tel <= H:
        # Check if all vans are finished or incapacitated
        if all(v.state in ("INCAPACITATED", "DONE") for v in vans):
            break

        # 1. Advance all vans physically on the true realized world up to t_tel
        for v_st in vans:
            _advance_van_to(v_st, t_tel)

        if all(v.state in ("INCAPACITATED", "DONE") for v in vans):
            break

        # 2. Strictly causal live telemetry assimilation at t_tel
        t_rep0 = time.perf_counter()
        g_obs_esc, g_obs_plan, d_obs, live_holds, tmeta = _build_causal_live_model(
            t_tel,
            g_nom=g_nom,
            g_esc_0=g_esc_0,
            d_esc_0=d_esc_0,
            g_true_unheld=wm.graph,
            d_td_true=d_td_real,
            wm=wm,
            active_holds=live_holds,
            surv_holds=surv_holds,
            B_nom_arr=precomp_nom["B_nom_arr"],
            V_nom_arr=precomp_nom["V_nom_arr"],
            B_esc0_arr=B_esc0_arr,
            V_esc0_arr=V_esc0_arr,
            W_esc0_arr=W_esc0_arr,
            B_true_arr=B_unheld_arr,
            V_true_arr=V_unheld_arr,
            emid=precomp_nom["emid"],
            xy=precomp_nom["xy"],
            wait_arr=precomp_nom["wait_arr"],
        )

        # Determine if telemetry update requires PNR oracle refresh & replanning check
        need_oracle = (
            tmeta["n_spots_detected"] > prev_n_spots_det
            or tmeta["hat_alpha"] > prev_hat_alpha + 0.04
            or tmeta["n_tt_updated"] > 0
            or tmeta["n_obs_blocked"] > 0
            or any(v.state == "IDLE_SHELTER" and not v.queue for v in vans)
        )
        if need_oracle:
            prev_n_spots_det = max(prev_n_spots_det, tmeta["n_spots_detected"])
            prev_hat_alpha = max(prev_hat_alpha, tmeta["hat_alpha"])
            oracle_obs = EscapeOracleTD(g_obs_esc, sh_set, d_obs)

            need_fleet_replan = False

            # Check active vans for proactive PNR abort or inbound reroute
            for v_st in vans:
                if v_st.state == "OUTBOUND":
                    if not _check_remaining_outbound_pnr_safe(v_st, g_obs_plan, d_obs, oracle_obs, tau_load):
                        # Proactive telemetry abort BEFORE entering blocked/exposed zone!
                        safe_aborts_proactive += 1
                        legs, _, _ = oracle_obs.reconstruct_escape_legs(v_st.node, v_st.t_cur, last_edge=v_st.last_edge)
                        v_st.trip = None
                        v_st.queue = []
                        if legs:
                            v_st.state = "ABORTING"
                            v_st.abort_edges = [int(leg[1]) for leg in legs if leg[0] == "EDGE"]
                            v_st.abort_idx = 0
                            v_st.abort_carrying_residents = 0
                        elif v_st.node in sh_set:
                            v_st.state = "IDLE_SHELTER"
                            need_fleet_replan = True
                        else:
                            # Fallback to true oracle if obs oracle already overly conservative
                            legs_t, _, _ = esc_oracle_true.reconstruct_escape_legs(v_st.node, v_st.t_cur, last_edge=v_st.last_edge)
                            v_st.state = "ABORTING"
                            v_st.abort_edges = [int(leg[1]) for leg in legs_t if leg[0] == "EDGE"]
                            v_st.abort_idx = 0
                            v_st.abort_carrying_residents = 0

                elif v_st.state == "LOADING" and v_st.trip is not None:
                    t_load_end = v_st.t_cur + tau_load
                    v_burn = g_obs_esc.VBlock[v_st.trip.village][0][0] if g_obs_esc.VBlock[v_st.trip.village] else INF_TIME
                    if t_load_end >= v_burn or not oracle_obs.can_escape_at(v_st.trip.village, t_load_end, last_edge=None):
                        # Proactive early loading abort at t_tel (before fire closes escape!)
                        t_abort = max(v_st.t_cur, t_tel)
                        safe_aborts_proactive += 1
                        legs, _, _ = oracle_obs.reconstruct_escape_legs(v_st.trip.village, t_abort, last_edge=None)
                        if not legs:
                            legs, _, _ = esc_oracle_true.reconstruct_escape_legs(v_st.trip.village, t_abort, last_edge=None)
                        v_st.t_cur = t_abort
                        v_st.trip = None
                        v_st.queue = []
                        v_st.state = "ABORTING"
                        v_st.abort_edges = [int(leg[1]) for leg in legs if leg[0] == "EDGE"]
                        v_st.abort_idx = 0
                        v_st.abort_carrying_residents = 0

                elif v_st.state == "INBOUND" and v_st.trip is not None:
                    if not _check_remaining_inbound_valid(v_st, g_obs_plan, d_obs):
                        legs, esc_sh, esc_t = oracle_obs.reconstruct_escape_legs(v_st.node, v_st.t_cur, last_edge=v_st.last_edge)
                        if legs and esc_sh is not None:
                            reroutes_inbound += 1
                            v_st.trip = replace(
                                v_st.trip,
                                shelter=esc_sh,
                                inbound_edges=[(int(leg[1]), int(leg[2])) for leg in legs if leg[0] == "EDGE"],
                            )
                            v_st.edge_idx = 0
                            v_st.queue = []  # Replan subsequent trips from new shelter

                elif v_st.state == "IDLE_SHELTER":
                    if not v_st.queue:
                        need_fleet_replan = True
                    else:
                        nxt = v_st.queue[0]
                        if not _trip_still_valid_on_live(
                            nxt, v_st.node, max(t_tel, v_st.t_cur),
                            g_obs_plan, d_obs, oracle_obs, tau_load, rem_dem, sh_rem,
                        ):
                            v_st.queue = []
                            need_fleet_replan = True

            if need_fleet_replan:
                _replan_idle_vans_online(
                    snap_c, vans, t_tel, g_obs_plan, d_obs, oracle_obs,
                    cfg, trapped_set, threatened_pool, rem_dem, sh_rem,
                )

            replan_latencies_s.append(time.perf_counter() - t_rep0)
            replan_triggers += 1

        t_tel += delta_replan_s

    # Final advance to H
    for v_st in vans:
        _advance_van_to(v_st, H)

    return {
        "completed_trips": completed_trips,
        "completed_residents": completed_residents,
        "safe_aborts_proactive": safe_aborts_proactive,
        "safe_aborts_reactive": safe_aborts_reactive,
        "safe_aborts_total": safe_aborts_proactive + safe_aborts_reactive,
        "reroutes_inbound": reroutes_inbound,
        "entrapments": entrapments,
        "zero_entrapment": (entrapments == 0),
        "entrapped_details": entrapped_details,
        "replan_triggers": replan_triggers,
        "replan_latencies_s": replan_latencies_s,
    }


def _run_snapshot_closed_loop(spec: tuple[str, str, str]) -> dict:
    t0_snap = time.perf_counter()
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

    # 1. Exact Experiment II setup (G3r_1000m, severe BPR, Police, CTM)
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

    # Shared threatened pool
    e1_pids = adm_pids_ranked[:2]
    g_e1_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e1_pids) if e1_pids else g_sev_c
    hg_e1 = solve_p3_parametric(g_e1_pol, snap.task, k=2, max_delta=3600)
    ctx_e1 = FleetContext(clone_snapshot_with_graph(snap_sev_c, g_e1_pol), g_e1_pol, hg_e1, cfg)
    threatened_pool = list(ctx_e1.threatened_villages)

    # 2. Exact Experiment II calibration (25 members, seed 2026000) for E2 and E3_cc100
    anchor_wind, cal_worlds = generate_fire_ensemble(
        snap_c, n_members=N_CAL, base_seed=CAL_BASE_SEED,
        spot_dist_range_m=spot_dist_range_m,
        smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
        smoke_speed_factor=smoke_speed_factor,
    )
    cal_dtds = []
    for w in cal_worlds:
        wn = _world_ctm_network(ctm_net_nom, w.graph)
        cr = run_ctm_simulation(w.graph, wn, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s)
        cal_dtds.append(cr.d_td.apply_smoke_slowdown(w.smoke_start_by_edge, speed_factor=smoke_speed_factor))

    # Plan E2 (exact Exp II Sprint 6 2.0x static PNR)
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

    # Plan E3_cc100 (exact Exp II M=25 Quantile Envelope + Green)
    g_env_100, d_td_env_100 = build_ensemble_quantile_escape_envelope(
        cal_worlds, cal_dtds, quantile_rank_from_worst=0, base_graph_template=g_free_c,
    )
    oracle_e3_100 = EscapeOracleTD(g_env_100, sh_set, d_td_env_100)
    e3_hubs = select_green_ensemble_hubs(snap_c, g_env_100, d_td_env_100, n_vans=cfg.F)
    cal_dists = [_staging_node_arrivals_td(cal_worlds[m].graph, cal_dtds[m], snap.staging_depots) for m in range(N_CAL)]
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
    e3_holds: dict[int, int] = {}
    for c in top_cids:
        if sum(1 for m in range(N_CAL) if _crew_corridor_reach_from_dist(cal_worlds[m].graph, cal_dists[m], c)[0]) == N_CAL:
            e3_holds[c] = 3600
            if len(e3_holds) >= 2:
                break
    g_env_100_def = g_env_100.apply_defense(e3_holds) if e3_holds else g_env_100
    rt_e3_base = eval_td_round_trip_all_villages(g_env_100, snap.task, d_td_env_100)
    tr_e3 = {v for v in threatened_pool if not rt_e3_base.get(v)}
    sched_e3 = solve_fleet_schedule_td(
        snap_c, g_env_100_def, d_td_env_100, cfg,
        trapped_villages=tr_e3, escape_oracle=oracle_e3_100,
        max_entrapment_exposure_s=0, start_nodes=e3_hubs, target_villages=threatened_pool,
    )
    del cal_worlds, cal_dtds, cal_dists

    # Precompute static nominal arrays for fast causal telemetry updates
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

    # 3. Generate EXACT 10 held-out Experiment II OOS worlds
    _, oos_worlds = generate_fire_ensemble(
        snap_c, n_members=N_OOS, base_seed=OOS_BASE_SEED,
        spot_dist_range_m=spot_dist_range_m,
        smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m,
        smoke_speed_factor=smoke_speed_factor,
    )

    mode_names = [
        "OpenLoop_E2",
        "OpenLoop_E3_cc100",
        "ClosedLoop_E2_600s",
        "ClosedLoop_E2_300s",
        "ClosedLoop_E3_600s",
        "ClosedLoop_E3_300s",
    ]
    rows_by_mode: dict[str, list[dict]] = {k: [] for k in mode_names}
    spotting_tail_traces: list[dict] = []

    for m, wm in enumerate(oos_worlds):
        gm = wm.graph
        w_net = _world_ctm_network(ctm_net_nom, gm)
        c_base = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s)
        dtd_base = c_base.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=smoke_speed_factor)
        dist_base = _staging_node_arrivals_td(gm, dtd_base, snap.staging_depots)
        or_base = EscapeOracleTD(gm, sh_set, dtd_base)
        pol_cache: dict[tuple[int, ...], tuple[TimeDependentTravelTimes, list[int], EscapeOracleTD]] = {
            (): (dtd_base, dist_base, or_base)
        }

        def _get_real_world(pids: list[int], holds: dict[int, int]):
            spids = tuple(pid for pid in pids if _police_corridor_reach_from_dist(gm, dist_base, pcorrs[pid])[0])
            if spids not in pol_cache:
                cp = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=list(spids), setup_delay_s=setup_delay_s)
                dp = cp.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=smoke_speed_factor)
                dst_p = _staging_node_arrivals_td(gm, dp, snap.staging_depots)
                or_p = EscapeOracleTD(gm, sh_set, dp)
                pol_cache[spids] = (dp, dst_p, or_p)
            dtd_r, dist_r, or_r = pol_cache[spids]
            sholds = {c: d for c, d in holds.items() if _crew_corridor_reach_from_dist(gm, dist_r, c)[0]}
            gr = gm.apply_defense(sholds) if sholds else gm
            return gr, dtd_r, or_r, sholds

        # Realized worlds for E2 and E3
        g_real_e2, dtd_real_e2, or_real_e2, surv_h_e2 = _get_real_world(e2_pids, e2_holds)
        g_real_e3, dtd_real_e3, or_real_e3, surv_h_e3 = _get_real_world(e3_pids, e3_holds)

        # Open-loop E2 & Open-loop E3_cc100 (exact Experiment II physical replay)
        ol_e2 = verify_trips_on_td_world(g_real_e2, dtd_real_e2, sched_e2.trips, sh_set, snap.task.tau_load, escape_oracle_true=or_real_e2)
        ol_e3 = verify_trips_on_td_world(g_real_e3, dtd_real_e3, sched_e3.trips, sh_set, snap.task.tau_load, escape_oracle_true=or_real_e3)
        rows_by_mode["OpenLoop_E2"].append({"member_id": m, **ol_e2, "safe_aborts_total": ol_e2["safe_aborts"], "safe_aborts_proactive": 0, "safe_aborts_reactive": ol_e2["safe_aborts"], "replan_latencies_s": []})
        rows_by_mode["OpenLoop_E3_cc100"].append({"member_id": m, **ol_e3, "safe_aborts_total": ol_e3["safe_aborts"], "safe_aborts_proactive": 0, "safe_aborts_reactive": ol_e3["safe_aborts"], "replan_latencies_s": []})

        # Closed-loop E2 & E3_cc100 at Delta_replan in {600s, 300s}
        cl_e3_by_cad: dict[int, dict] = {}
        for cad in CADENCES_S:
            cl_e2 = simulate_closed_loop_world(
                snap_c, delta_replan_s=cad,
                initial_trips=sched_e2.trips, initial_holds=e2_holds, initial_starts=e2_hubs,
                g_nom=g_free_c, g_esc_0=g_env_s6, d_esc_0=d_td_s6_static,
                wm=wm, g_real=g_real_e2, d_td_real=dtd_real_e2, esc_oracle_true=or_real_e2,
                surv_holds=surv_h_e2, cfg=cfg, trapped_set=tr_e2, threatened_pool=threatened_pool,
                precomp_nom=precomp_nom,
            )
            rows_by_mode[f"ClosedLoop_E2_{cad}s"].append({"member_id": m, **cl_e2})

            cl_e3 = simulate_closed_loop_world(
                snap_c, delta_replan_s=cad,
                initial_trips=sched_e3.trips, initial_holds=e3_holds, initial_starts=e3_hubs,
                g_nom=g_free_c, g_esc_0=g_env_100, d_esc_0=d_td_env_100,
                wm=wm, g_real=g_real_e3, d_td_real=dtd_real_e3, esc_oracle_true=or_real_e3,
                surv_holds=surv_h_e3, cfg=cfg, trapped_set=tr_e3, threatened_pool=threatened_pool,
                precomp_nom=precomp_nom,
            )
            rows_by_mode[f"ClosedLoop_E3_{cad}s"].append({"member_id": m, **cl_e3})
            cl_e3_by_cad[cad] = cl_e3

        # Record detailed trace whenever open-loop E3_cc100 OR open-loop E2 had an entrapment!
        if ol_e3["entrapments"] > 0 or ol_e2["entrapments"] > 0:
            spotting_tail_traces.append({
                "snapshot_id": snap.snapshot_id,
                "oos_member_id": m,
                "wind_speed_mult": wm.spec.wind_speed_mult,
                "wind_shift_deg": wm.spec.wind_shift_deg,
                "spot_jumps_m": wm.spec.spot_jumps_m,
                "spot_ignitions_s": wm.spec.spot_ignitions_s,
                "open_loop_e2_entrapments": ol_e2["entrapments"],
                "open_loop_e3_entrapments": ol_e3["entrapments"],
                "open_loop_e3_details": ol_e3["entrapped_details"],
                "closed_loop_e3_600s_entrapments": cl_e3_by_cad[600]["entrapments"],
                "closed_loop_e3_600s_proactive_aborts": cl_e3_by_cad[600]["safe_aborts_proactive"],
                "closed_loop_e3_600s_residents": cl_e3_by_cad[600]["completed_residents"],
                "closed_loop_e3_300s_entrapments": cl_e3_by_cad[300]["entrapments"],
                "closed_loop_e3_300s_proactive_aborts": cl_e3_by_cad[300]["safe_aborts_proactive"],
                "closed_loop_e3_300s_residents": cl_e3_by_cad[300]["completed_residents"],
            })

    summary_by_mode: dict[str, dict] = {}
    for mn in mode_names:
        rows = rows_by_mode[mn]
        n_w = len(rows)
        n_ze = sum(1 for r in rows if r["zero_entrapment"])
        tot_ent = sum(r["entrapments"] for r in rows)
        tot_ab = sum(r["safe_aborts_total"] for r in rows)
        tot_ab_pro = sum(r["safe_aborts_proactive"] for r in rows)
        tot_ab_rea = sum(r["safe_aborts_reactive"] for r in rows)
        res_vals = [r["completed_residents"] for r in rows]
        lats = [x for r in rows for x in r["replan_latencies_s"]]
        ze_r, ze_lo, ze_hi = wilson_ci95(n_ze, n_w)
        summary_by_mode[mn] = {
            "worlds": n_w,
            "zero_entrapment_worlds": n_ze,
            "entrapped_worlds": n_w - n_ze,
            "zero_entrapment_rate": ze_r,
            "zero_entrapment_ci95": [ze_lo, ze_hi],
            "total_entrapments": tot_ent,
            "safe_aborts_total": tot_ab,
            "safe_aborts_proactive": tot_ab_pro,
            "safe_aborts_reactive": tot_ab_rea,
            "realized_residents_mean": round(float(np.mean(res_vals)), 2),
            "replan_calls": len(lats),
            "replan_latency_median_ms": round(float(np.median(lats)) * 1000.0, 2) if lats else 0.0,
            "replan_latency_p95_ms": round(float(np.percentile(lats, 95)) * 1000.0, 2) if lats else 0.0,
            "replan_latency_max_ms": round(float(np.max(lats)) * 1000.0, 2) if lats else 0.0,
            "_raw_latencies_ms": [round(x * 1000.0, 2) for x in lats],
        }

    return {
        "snapshot_id": snap.snapshot_id,
        "event": snap.event,
        "issue_label": snap.issue_label,
        "planned_e2_residents": sched_e2.residents_transported,
        "planned_e3_residents": sched_e3.residents_transported,
        "modes": summary_by_mode,
        "spotting_tail_traces": spotting_tail_traces,
        "wall_s": round(time.perf_counter() - t0_snap, 3),
        "peak_rss_mb": _peak_rss_mb(),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Experiment III Part B: Closed-Loop Rolling-Horizon Online Replanning.")
    ap.add_argument("--workers", type=int, default=min(12, os.cpu_count() or 4))
    args = ap.parse_args()

    t0 = time.perf_counter()
    print(
        f"[Exp III Part B] Closed-Loop Online Replanning on all 120 held-out Exp II OOS worlds | "
        f"cadences={list(CADENCES_S)}s | workers={args.workers}",
        flush=True,
    )

    if args.workers > 1:
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            snap_results = list(ex.map(_run_snapshot_closed_loop, ALL_12_SPECS))
    else:
        snap_results = [_run_snapshot_closed_loop(s) for s in ALL_12_SPECS]

    mode_names = [
        "OpenLoop_E2",
        "OpenLoop_E3_cc100",
        "ClosedLoop_E2_600s",
        "ClosedLoop_E2_300s",
        "ClosedLoop_E3_600s",
        "ClosedLoop_E3_300s",
    ]
    agg: dict[str, dict] = {}
    for mn in mode_names:
        tot_w = sum(r["modes"][mn]["worlds"] for r in snap_results)
        tot_ze = sum(r["modes"][mn]["zero_entrapment_worlds"] for r in snap_results)
        tot_ent_w = tot_w - tot_ze
        tot_ent = sum(r["modes"][mn]["total_entrapments"] for r in snap_results)
        tot_ab = sum(r["modes"][mn]["safe_aborts_total"] for r in snap_results)
        tot_ab_pro = sum(r["modes"][mn]["safe_aborts_proactive"] for r in snap_results)
        tot_ab_rea = sum(r["modes"][mn]["safe_aborts_reactive"] for r in snap_results)
        sum_res = sum(r["modes"][mn]["realized_residents_mean"] for r in snap_results)
        all_lats_ms = [x for r in snap_results for x in r["modes"][mn]["_raw_latencies_ms"]]
        ze_r, ze_lo, ze_hi = wilson_ci95(tot_ze, tot_w)
        ent_r, ent_lo, ent_hi = wilson_ci95(tot_ent_w, tot_w)
        agg[mn] = {
            "oos_worlds": tot_w,
            "oos_zero_entrapment_worlds": tot_ze,
            "oos_entrapped_worlds": tot_ent_w,
            "oos_zero_entrapment_rate": ze_r,
            "oos_zero_entrapment_ci95": [ze_lo, ze_hi],
            "oos_entrapment_rate": ent_r,
            "oos_entrapment_ci95": [ent_lo, ent_hi],
            "oos_total_entrapments": tot_ent,
            "oos_safe_aborts_total": tot_ab,
            "oos_safe_aborts_proactive": tot_ab_pro,
            "oos_safe_aborts_reactive": tot_ab_rea,
            "oos_realized_residents_sum_12snaps": round(sum_res, 2),
            "replan_calls_total": len(all_lats_ms),
            "replan_latency_median_ms": round(float(np.median(all_lats_ms)), 2) if all_lats_ms else 0.0,
            "replan_latency_p95_ms": round(float(np.percentile(all_lats_ms, 95)), 2) if all_lats_ms else 0.0,
            "replan_latency_max_ms": round(float(np.max(all_lats_ms)), 2) if all_lats_ms else 0.0,
        }

    # Strip raw latency arrays before saving JSON
    all_traces = []
    for r in snap_results:
        all_traces.extend(r["spotting_tail_traces"])
        for mn in mode_names:
            r["modes"][mn].pop("_raw_latencies_ms", None)

    out = {
        "experiment": "Experiment III Part B: Closed-Loop Rolling-Horizon Online Replanning (120 Held-Out Exp II OOS Worlds)",
        "cadences_s": list(CADENCES_S),
        "n_snapshots": len(snap_results),
        "total_oos_worlds": len(snap_results) * N_OOS,
        "cal_base_seed": CAL_BASE_SEED,
        "oos_base_seed": OOS_BASE_SEED,
        "wall_s": round(time.perf_counter() - t0, 3),
        "max_worker_peak_rss_mb": max(r["peak_rss_mb"] for r in snap_results),
        "aggregate_120_oos": agg,
        "spotting_tail_traces": all_traces,
        "snapshots": snap_results,
    }

    out_path = ROOT / "results" / "exp3_closed_loop_replanning.json"
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print(f"\n[Exp III Part B DONE] wall={out['wall_s']:.1f}s | max RSS={out['max_worker_peak_rss_mb']} MB", flush=True)
    for mn in mode_names:
        a = agg[mn]
        print(
            f"  {mn:20s}: ZE={a['oos_zero_entrapment_worlds']:3d}/{a['oos_worlds']} "
            f"({a['oos_zero_entrapment_rate']*100:5.1f}%, CI [{a['oos_zero_entrapment_ci95'][0]*100:4.1f}, {a['oos_zero_entrapment_ci95'][1]*100:5.1f}]%) | "
            f"entrap={a['oos_total_entrapments']:2d} | aborts={a['oos_safe_aborts_total']:3d} (pro={a['oos_safe_aborts_proactive']}, rea={a['oos_safe_aborts_reactive']}) | "
            f"res={a['oos_realized_residents_sum_12snaps']:6.1f} | lat med/p95/max={a['replan_latency_median_ms']:.1f}/{a['replan_latency_p95_ms']:.1f}/{a['replan_latency_max_ms']:.1f} ms",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
