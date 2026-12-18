"""Experiment 12 Deterministic Mathematical Counterexample & Invariant Unit Tests.

Verifies with zero flakiness:
1. `test_gate_dissipation_lag_amplification`:
   Proves post-hoc leave-by subtraction (`L(u) - lag_bound`) fails under FIFO
   queue/gate dissipation (`theta'(tau) in (-1, 0)`), whereas operator-level
   edge-deadline buffering (`T_tilde_e = T_hat_e - lag_bound` inside backward
   leave-by) prevents entrapment across both single-hop and multi-hop chains.
2. `test_replan_window_ctm_surge_spillback`:
   Proves evaluating forward departure safety at epoch end (`t_k + 300 s`) under
   buffered tributary blockages prevents mid-epoch commitment traps across the
   300 s replanning time interval.
3. `test_correlated_corridor_lift_and_cut_stranding`:
   Proves a Hub-and-Layer Corridor-Lifted graph (`G_lift`) with Bucket-Layered
   FIFO TD-Dijkstra (`B = 8..10` risk buckets) eliminates CTM cell-subdivision
   risk distortion AND detects common-cause corridor cut stranding to trigger
   certified rescue dispatch.
4. Additional invariants: AST Layer 3 decoupling of `src/corridor_lift_router.py`,
   partial-compliance CTM mass conservation (`< 1e-12`), strict FIFO (`0` violations),
   and operator lag-buffer monotonicity preservation.
"""
from __future__ import annotations

import ast
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.corridor_lift_router import (
    CorridorLiftConfig,
    apply_operator_lag_buffer_to_stream,
    backward_leave_by_buffered,
    bucket_layered_backward_leave_by,
    bucket_layered_forward_td_dijkstra,
    bucket_layered_reverse_routing_tree,
    build_corridor_lifted_graph,
    compute_buffered_edge_deadlines,
    detect_corridor_cut_stranding,
    forward_epoch_end_prune_dijkstra,
    naive_posthoc_leave_by,
    run_partial_compliance_simulation,
    simulate_path_traversal_fifo,
    trace_lifted_reverse_route,
)
from src.ctm_traffic import TimeDependentTravelTimes, is_strictly_fifo_knots
from src.data_loader import RealSnapshot, ShelterMeta, VillageMeta
from src.dynamic_router import (
    ExitCorridor,
    RouterConfig,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
)
from src.fleet import FleetConfig
from src.hazard_interface import (
    EdgeHazardState,
    HistoricalOracleAdapter,
    count_monotonicity_violations,
)
from src.model import INF_TIME, DynamicGraph, RoundTripTask
from tests.test_exp10_decoupled_router import _build_parallel_corridor_graph


def _make_state(
    edge_id: int,
    t_eval_s: float,
    *,
    p_civ: float = 1.0,
    p_van: float | None = None,
    p_eng: float | None = None,
    t_block_est_s: float | None = None,
    coarse: bool = False,
) -> EdgeHazardState:
    pv = max(p_civ, 1.0 if p_van is None else p_van)
    pe = max(pv, 1.0 if p_eng is None else p_eng)
    return EdgeHazardState(
        edge_id=edge_id,
        t_eval_s=float(t_eval_s),
        p_passable_civ=p_civ,
        p_passable_van=pv,
        p_passable_eng=pe,
        p_spot=max(0.0, 1.0 - p_civ) * 0.5,
        dominant_mechanism="RADIATION" if p_civ < 0.70 else "NONE",
        speed_factor=1.0 if p_civ >= 0.50 else 0.0,
        t_block_est_s=t_block_est_s,
        telemetry_observed=True,
        requires_human_review=p_civ < 0.70,
        avoid_band_civ=(0.50 <= p_civ < 0.70),
        coarse_uncertainty_only=coarse,
    )


# ---------------------------------------------------------------------------
# 1. Counterexample 1: Gate/Queue Dissipation Lag Amplification
# ---------------------------------------------------------------------------

def test_gate_dissipation_lag_amplification() -> None:
    """Proves post-hoc subtraction `L(u) - lag_bound` fails under FIFO queue/gate
    dissipation (`theta'(tau) in (-1, 0)`), whereas operator-level edge-deadline
    buffering (`T_tilde_e = T_hat_e - lag_bound` inside backward leave-by) prevents
    entrapment on both single-hop and multi-hop dissipation chains.
    """
    H = 3600
    step_s = 300
    n_knots = H // step_s + 1  # 13 knots: 0, 300, ..., 3600

    # --- Part A: Exact 1-hop dissipation counterexample (theta'(tau) = -0.75 => 4x amplification) ---
    # Nodes: 0 (origin u) --e0--> 1 (gate exit v) --e1--> 2 (shelter s)
    # Edge e0 dissipates linearly from 900 s (t=0) to 225 s (t=900 s):
    #   theta'(tau) = -225 / 300 = -0.75 in (-1, 0), strictly FIFO (1 + theta' = +0.25 > 0).
    # Forecast blocks downstream edge e1 at T_hat = 1125 s; true lag = 120 s => T_true = 1005 s.
    lag_bound = 120
    t_hat_e1 = 1125
    t_true_e1 = t_hat_e1 - lag_bound  # 1005 s

    g1 = DynamicGraph(
        H=H,
        n_nodes=3,
        tail=[0, 1],
        head=[1, 2],
        D=[60, 60],
        waitable=[True, False, True],
        B=[[], [(t_hat_e1, H)]],
        A=[[], [(0, H)]],
        length_m=[1000.0, 1000.0],
    )
    prof_e0 = [900, 675, 450, 225] + [225] * (n_knots - 4)
    assert is_strictly_fifo_knots(prof_e0, step_s)
    # Verify slope theta'(tau) = -0.75 in (-1, 0) on [0, 900]
    for m in range(3):
        slope = (prof_e0[m + 1] - prof_e0[m]) / float(step_s)
        assert -1.0 < slope < 0.0
        assert math.isclose(slope, -0.75, abs_tol=1.0e-12)

    d_td_1 = TimeDependentTravelTimes(D_base=list(g1.D), H=H, step_s=step_s, profiles={0: prof_e0})
    B_true_1 = [INF_TIME, t_true_e1]
    V_true_1 = [INF_TIME, INF_TIME, INF_TIME]

    # Unbuffered backward leave-by gives L_hat(0) = 899 s (A_e0(899) = 1124 = T_hat - 1; A_e0(900) = 1125)
    unbuf_1 = backward_leave_by_buffered(g1, [2], d_td_1, lag_bound_s=0)
    assert unbuf_1.node_leave_by[0] == 899

    # Naive post-hoc subtraction: L_posthoc(0) = 899 - 120 = 779 s
    posthoc_1 = naive_posthoc_leave_by(g1, [2], d_td_1, lag_bound_s=lag_bound)
    assert posthoc_1[0] == 779

    # Physical replay departing at L_posthoc(0) = 779 s:
    #   D_e0(779) = 315 s => arrival at node 1 is 779 + 315 = 1094 s >= 1005 s (ENTRAPPED by 89 s!)
    safe_posthoc, arr_posthoc, fail_e = simulate_path_traversal_fifo(
        g1, d_td_1, [0, 1], posthoc_1[0], B_true=B_true_1, V_true=V_true_1
    )
    assert safe_posthoc is False
    assert fail_e == 1
    assert arr_posthoc == 1094
    assert arr_posthoc >= t_true_e1

    # Operator-level edge-deadline buffering: T_tilde_e1 = T_hat_e1 - 120 = 1005 s INSIDE backward leave-by
    # Amplifies 120 s downstream lag by 1 / (1 - 0.75) = 4x => L_tilde(0) = 899 - 480 = 419 s!
    op_buf_1 = backward_leave_by_buffered(g1, [2], d_td_1, lag_bound_s=lag_bound)
    assert op_buf_1.B_tilde[1] == t_true_e1
    assert op_buf_1.node_leave_by[0] == 419
    assert (unbuf_1.node_leave_by[0] - op_buf_1.node_leave_by[0]) == 4 * lag_bound

    # Every integer departure t in [0, L_tilde(0)] reaches shelter safely with ZERO entrapment;
    # and L_tilde(0) + 1 = 420 s fails (proving exact 1-s tightness!)
    for t_dep in range(0, op_buf_1.node_leave_by[0] + 1):
        ok, _, fe = simulate_path_traversal_fifo(
            g1, d_td_1, [0, 1], t_dep, B_true=B_true_1, V_true=V_true_1
        )
        assert ok is True and fe is None, f"Unexpected entrapment at buffered safe t={t_dep}"
    ok_after, _, fe_after = simulate_path_traversal_fifo(
        g1, d_td_1, [0, 1], op_buf_1.node_leave_by[0] + 1, B_true=B_true_1, V_true=V_true_1
    )
    assert ok_after is False and fe_after == 1

    # --- Part B: Multi-hop dissipation chain (2 dissipating hops => multiplicative lag amplification) ---
    # Nodes: 0 --e0(slope -0.5)--> 1 --e1(slope -0.5)--> 2 --e2(blocked)--> 3 (shelter)
    # Combined amplification = 2 * 2 = 4x across two mild theta' = -0.5 dissipating queues!
    lag_chain = 60
    t_hat_e2 = 1710
    t_true_e2 = t_hat_e2 - lag_chain  # 1650 s
    g2 = DynamicGraph(
        H=H,
        n_nodes=4,
        tail=[0, 1, 2],
        head=[1, 2, 3],
        D=[60, 60, 60],
        waitable=[True, False, False, True],
        B=[[], [], [(t_hat_e2, H)]],
        A=[[], [], [(0, H)]],
        length_m=[1000.0, 1000.0, 1000.0],
    )
    # e0: slope -0.5 on [0, 900]: D(0)=600, D(300)=450, D(600)=300, D(900)=150
    # e1: slope -0.5 on [600, 1500]: D(0..600)=900, D(900)=750, D(1200)=600, D(1500)=450
    prof_c0 = [600, 450, 300, 150] + [150] * (n_knots - 4)
    prof_c1 = [900, 900, 900, 750, 600, 450] + [450] * (n_knots - 6)
    assert is_strictly_fifo_knots(prof_c0, step_s)
    assert is_strictly_fifo_knots(prof_c1, step_s)
    d_td_2 = TimeDependentTravelTimes(D_base=list(g2.D), H=H, step_s=step_s, profiles={0: prof_c0, 1: prof_c1})
    B_true_2 = [INF_TIME, INF_TIME, t_true_e2]
    V_true_2 = [INF_TIME] * 4

    unbuf_2 = backward_leave_by_buffered(g2, [3], d_td_2, lag_bound_s=0)
    posthoc_2 = naive_posthoc_leave_by(g2, [3], d_td_2, lag_bound_s=lag_chain)
    op_buf_2 = backward_leave_by_buffered(g2, [3], d_td_2, lag_bound_s=lag_chain)

    # Verify post-hoc fails while operator-level buffering amplifies 60 s -> 240 s (4x) and stays safe
    ok_ph2, _, fail_ph2 = simulate_path_traversal_fifo(
        g2, d_td_2, [0, 1, 2], posthoc_2[0], B_true=B_true_2, V_true=V_true_2
    )
    assert ok_ph2 is False and fail_ph2 == 2
    assert (unbuf_2.node_leave_by[0] - op_buf_2.node_leave_by[0]) == 4 * lag_chain
    for t_dep in range(0, op_buf_2.node_leave_by[0] + 1, 5):
        ok_op2, _, _ = simulate_path_traversal_fifo(
            g2, d_td_2, [0, 1, 2], t_dep, B_true=B_true_2, V_true=V_true_2
        )
        assert ok_op2 is True
    ok_op2_edge, _, _ = simulate_path_traversal_fifo(
        g2, d_td_2, [0, 1, 2], op_buf_2.node_leave_by[0], B_true=B_true_2, V_true=V_true_2
    )
    assert ok_op2_edge is True


# ---------------------------------------------------------------------------
# 2. Counterexample 2: 300 s Replanning Interval CTM Surge Spillback Trap
# ---------------------------------------------------------------------------

def test_replan_window_ctm_surge_spillback() -> None:
    """Proves evaluating forward departure safety at epoch end (`t_k + 300 s`) under
    buffered tributary blockages prevents mid-epoch commitment traps across the 300 s
    replanning time interval.
    """
    H = 3600
    step_s = 300
    replan_interval_s = 300
    lag_bound_s = 120
    n_knots = H // step_s + 1

    # Diamond / merge-diverge graph:
    #   Origin 0 has two exits to Shelter 4:
    #     - Route A (Primary Arterial): 0 --e0--> 1 (merge junction) --e1(choke)--> 2 --e2--> 4
    #       Plus Tributary edge e5 (3 -> 1) whose buffered blockage at t = 120 s dumps surging
    #       diversion demand into merge junction 1, driving a CTM queue spillback wave on e0
    #       from 120 s (at t = 0) up to 480 s (at t = 300 s, strictly FIFO).
    #       Downstream choke e1 has forecast block T_hat = 750 s, true/buffered T_tilde = 630 s.
    #     - Route B (Safe Detour):      0 --e3--> 5 --e4--> 4 (total 420 s, never blocked).
    t_hat_choke = 750
    t_true_choke = t_hat_choke - lag_bound_s  # 630 s
    t_hat_trib = 240
    t_true_trib = t_hat_trib - lag_bound_s    # 120 s (mid-epoch!)

    g = DynamicGraph(
        H=H,
        n_nodes=6,
        tail=[0, 1, 2, 0, 5, 3],
        head=[1, 2, 4, 5, 4, 1],
        D=[120, 60, 60, 210, 210, 60],
        waitable=[True, False, False, True, True, False],
        B=[[], [(t_hat_choke, H)], [], [], [], [(t_hat_trib, H)]],
        A=[[], [], [(0, H)], [], [(0, H)], []],
        length_m=[1000.0, 800.0, 800.0, 2200.0, 2200.0, 800.0],
        edge_classes=["primary", "primary", "primary", "secondary", "secondary", "secondary"],
    )

    # Hydrodynamic CTM surge profile on e0 triggered by tributary blockage at t = 120 s:
    #   D_e0(0) = 120 s (light), D_e0(300) = 480 s (4x spillback crawl), strictly FIFO
    prof_e0 = [120, 480, 480, 480] + [240] * (n_knots - 4)
    assert is_strictly_fifo_knots(prof_e0, step_s)
    d_td = TimeDependentTravelTimes(D_base=list(g.D), H=H, step_s=step_s, profiles={0: prof_e0})

    # Operator-buffered deadlines (T_tilde_e = T_hat_e - lag_bound_s) match true arrival times
    B_tilde, V_tilde = compute_buffered_edge_deadlines(g, lag_bound_s=lag_bound_s)
    assert B_tilde[1] == t_true_choke
    assert B_tilde[5] == t_true_trib
    back_res = backward_leave_by_buffered(g, [4], d_td, B_tilde=B_tilde, V_tilde=V_tilde)

    # Naive epoch-start forward check at t_k = 0 (replan_interval_s = 0):
    # At t = 0, Route A takes 120 + 60 + 60 = 240 s (< 420 s for Route B) and arrives at choke e1
    # at t = 120 s < 630 s, so epoch-start check naively commits the cohort to Route A!
    epoch_start_res = forward_epoch_end_prune_dijkstra(
        g, d_td, start_node=0, epoch_t_s=0, replan_interval_s=0, shelters=[4],
        B_tilde=B_tilde, V_tilde=V_tilde, back_g_tilde=back_res.edge_leave_by_arr,
    )
    assert epoch_start_res.feasible is True
    assert epoch_start_res.path_edges == (0, 1, 2)  # Committed onto Route A!

    # Mid-epoch commitment trap: drivers departing across [0, 300 s] on Route A hit the CTM surge
    # wave and arrive at choke e1 AFTER t_true_choke = 630 s -> ENTRAPPED before next replan!
    trapped_mid_epoch_seconds = []
    for t_dep in range(0, replan_interval_s + 1):
        ok, _, fail_e = simulate_path_traversal_fifo(
            g, d_td, epoch_start_res.path_edges, t_dep, B_true=B_tilde, V_true=V_tilde
        )
        if not ok:
            trapped_mid_epoch_seconds.append((t_dep, fail_e))
    # Exact analytical crossing: t + 120 + (t * 360) // 300 >= 630 => 2.2*t >= 510 => t >= 232 s
    assert len(trapped_mid_epoch_seconds) == (300 - 232 + 1)
    assert trapped_mid_epoch_seconds[0] == (232, 1)
    assert trapped_mid_epoch_seconds[-1] == (300, 1)

    # Epoch-end forward pruning at t_k + 300 s under buffered deadlines:
    # Evaluates departure safety at t_check = 300 s where A_e0(300) = 300 + 480 = 780 s >= 630 s,
    # immediately prunes Route A at t_k = 0, and routes onto safe Route B (3, 4)!
    epoch_end_res = forward_epoch_end_prune_dijkstra(
        g, d_td, start_node=0, epoch_t_s=0, replan_interval_s=replan_interval_s, shelters=[4],
        B_tilde=B_tilde, V_tilde=V_tilde, back_g_tilde=back_res.edge_leave_by_arr,
    )
    assert epoch_end_res.feasible is True
    assert epoch_end_res.epoch_end_s == 300
    assert epoch_end_res.pruned_edges_count >= 1
    assert epoch_end_res.path_edges == (3, 4)  # Route B selected before surge!

    # Zero entrapment across EVERY SINGLE SECOND t in [0, 300] (exhaustive verification!)
    for t_dep in range(0, replan_interval_s + 1):
        ok, arr_t, fail_e = simulate_path_traversal_fifo(
            g, d_td, epoch_end_res.path_edges, t_dep, B_true=B_tilde, V_true=V_tilde
        )
        assert ok is True and fail_e is None
        assert arr_t == t_dep + 420


# ---------------------------------------------------------------------------
# 3. Counterexample 3: Hub-and-Layer Corridor Lift & Common-Cause Cut Stranding
# ---------------------------------------------------------------------------

def _build_subdivided_two_corridor_graph(
    n_cells_c0: int,
    *,
    total_time_c0: int = 300,
    total_time_c1: int = 300,
    H: int = 3600,
) -> tuple[DynamicGraph, list[ExitCorridor], list[int], list[int]]:
    """Build 2 edge-disjoint exit corridors from origin 0 to shelters:
    - Corridor 0: subdivided into `n_cells_c0` equal sequential CTM cells (`total_time_c0`)
    - Corridor 1: 1 coarse edge (`total_time_c1`).
    """
    # Nodes:
    #   0: origin
    #   1 .. n_cells_c0: chain along Corridor 0 (node `n_cells_c0` is shelter_0)
    #   n_cells_c0 + 1: shelter_1 for Corridor 1
    sh0 = n_cells_c0
    sh1 = n_cells_c0 + 1
    n_nodes = sh1 + 1

    tail: list[int] = []
    head: list[int] = []
    D: list[int] = []
    length_m: list[float] = []
    edge_names: list[str] = []
    edge_classes: list[str] = []
    node_xy: list[tuple[float, float]] = [(0.0, 0.0)]

    # Corridor 0 subdivided into `n_cells_c0` equal cells
    base_dt = total_time_c0 // n_cells_c0
    rem_dt = total_time_c0 - base_dt * n_cells_c0
    c0_edges: list[int] = []
    for i in range(n_cells_c0):
        u = 0 if i == 0 else i
        v = i + 1
        dt_i = base_dt + (1 if i < rem_dt else 0)
        e_id = len(tail)
        tail.append(u)
        head.append(v)
        D.append(dt_i)
        length_m.append(3500.0 / float(n_cells_c0))
        edge_names.append("Corridor_Safe_Subdivided")
        edge_classes.append("primary")
        c0_edges.append(e_id)
        node_xy.append((3500.0 * (i + 1) / float(n_cells_c0), 1000.0))

    # Corridor 1: 1 coarse edge
    e_c1 = len(tail)
    tail.append(0)
    head.append(sh1)
    D.append(total_time_c1)
    length_m.append(3500.0)
    edge_names.append("Corridor_Risky_Coarse")
    edge_classes.append("primary")
    c1_edges = [e_c1]
    node_xy.append((3500.0, -1000.0))

    A: list[list[tuple[int, int]]] = [[] for _ in range(len(tail))]
    A[c0_edges[-1]] = [(0, H)]
    A[e_c1] = [(0, H)]
    waitable = [False] * n_nodes
    waitable[0] = True
    waitable[sh0] = True
    waitable[sh1] = True

    g = DynamicGraph(
        H=H,
        n_nodes=n_nodes,
        tail=tail,
        head=head,
        D=D,
        waitable=waitable,
        B=[[] for _ in range(len(tail))],
        A=A,
        length_m=length_m,
        node_xy=node_xy,
        edge_names=edge_names,
        edge_classes=edge_classes,
    )
    corridors = enumerate_exit_corridors(g, [0], [sh0, sh1], max_corridors=4)
    return g, corridors, c0_edges, c1_edges


def test_correlated_corridor_lift_and_cut_stranding() -> None:
    """Proves:
    (A) Hub-and-Layer Corridor Lift (`G_lift`) with Bucket-Layered FIFO TD-Dijkstra
        (`B in {8, 9, 10}`) eliminates CTM cell-subdivision risk distortion so corridor
        risk is paid ONCE per corridor entry rather than multiplied across CTM cells.
    (B) Common-cause corridor cut stranding detection identifies both single-corridor
        cuts behind multiple local branches AND correlated multi-corridor ridge cuts,
        triggering certified VAN assisted rescue dispatch with 0 entrapments.
    """
    # --- Part A: CTM Cell-Subdivision Risk Distortion Elimination ---
    p_safe_c0 = 0.85   # True corridor survival = 0.85 (risk = -ln(0.85) = 0.162519)
    p_risky_c1 = 0.55  # True corridor survival = 0.55 (risk = -ln(0.55) = 0.597837)

    g_coarse, corr_coarse, c0_e1, c1_e1 = _build_subdivided_two_corridor_graph(1)
    g_subdiv, corr_subdiv, c0_e20, c1_e20 = _build_subdivided_two_corridor_graph(20)
    assert len(corr_coarse) == 2 and len(corr_subdiv) == 2

    hz_coarse = {
        **{e: _make_state(e, 0.0, p_civ=p_safe_c0) for e in c0_e1},
        **{e: _make_state(e, 0.0, p_civ=p_risky_c1) for e in c1_e1},
    }
    hz_subdiv = {
        **{e: _make_state(e, 0.0, p_civ=p_safe_c0) for e in c0_e20},
        **{e: _make_state(e, 0.0, p_civ=p_risky_c1) for e in c1_e20},
    }

    # Prove naive edge-additive risk (`sum(-ln p_e)`) is severely distorted on the 20-cell corridor:
    naive_risk_c0_subdiv = sum(-math.log(hz_subdiv[e].p_passable_civ) for e in c0_e20)
    naive_risk_c1_subdiv = sum(-math.log(hz_subdiv[e].p_passable_civ) for e in c1_e20)
    assert naive_risk_c0_subdiv > 5.0 * naive_risk_c1_subdiv  # 3.2504 >> 0.5978 -> picks riskier C1!

    # Now verify Hub-and-Layer Corridor Lift (`G_lift`) + Bucket-Layered FIFO TD-Dijkstra across B in {8, 9, 10}
    lifted_coarse = build_corridor_lifted_graph(g_coarse, corridors=corr_coarse)
    lifted_subdiv = build_corridor_lifted_graph(g_subdiv, corridors=corr_subdiv)
    td_coarse = TimeDependentTravelTimes(D_base=list(g_coarse.D), H=g_coarse.H)
    td_subdiv = TimeDependentTravelTimes(D_base=list(g_subdiv.D), H=g_subdiv.H)

    for B in (8, 9, 10):
        cfg = CorridorLiftConfig(n_risk_buckets=B, max_cumulative_risk=1.50)
        res_1 = bucket_layered_forward_td_dijkstra(
            lifted_coarse, td_coarse, start_node=0, depart_t_s=0,
            shelters=[1, 2], hazard_states=hz_coarse, cfg=cfg,
        )
        res_20 = bucket_layered_forward_td_dijkstra(
            lifted_subdiv, td_subdiv, start_node=0, depart_t_s=0,
            shelters=[20, 21], hazard_states=hz_subdiv, cfg=cfg,
        )
        assert res_1.best_safe_route is not None and res_20.best_safe_route is not None

        # Exact invariance to CTM cell subdivision (1 cell vs 20 cells):
        assert res_1.best_safe_route.risk_bucket == res_20.best_safe_route.risk_bucket
        assert math.isclose(
            res_1.best_safe_route.exact_corridor_risk,
            res_20.best_safe_route.exact_corridor_risk,
            abs_tol=1.0e-6,
        )
        assert math.isclose(
            res_20.best_safe_route.exact_corridor_risk,
            -math.log(p_safe_c0),
            abs_tol=1.0e-5,
        )
        assert res_1.best_safe_route.arrival_time_s == res_20.best_safe_route.arrival_time_s == 300
        # Picks the genuinely safer Corridor 0 (shelter 20) instead of riskier Corridor 1 (shelter 21)!
        assert res_20.best_safe_route.shelter_node == 20
        assert res_20.best_safe_route.path_edges == tuple(c0_e20)

        # Verify reverse routing tree & backward leave-by match forward search identically
        rev_res = bucket_layered_reverse_routing_tree(
            lifted_subdiv, [20, 21], g_subdiv.D, hz_subdiv, cfg=cfg, origins=[0]
        )
        _, b_rev, t_rev = rev_res.node_best_route_cost[0]
        edges_rev, _ = trace_lifted_reverse_route(lifted_subdiv, rev_res, 0, b_rev, [20, 21])
        assert b_rev == res_20.best_safe_route.risk_bucket
        assert int(round(t_rev)) == 300
        assert edges_rev == tuple(c0_e20)

        bk_res = bucket_layered_backward_leave_by(
            lifted_subdiv, [20, 21], td_subdiv, hz_subdiv, cfg=cfg
        )
        assert bk_res.node_max_leave_by[0] == g_subdiv.H - 300
        assert any(b == res_20.best_safe_route.risk_bucket for _, b in bk_res.node_pareto_leave_by[0])

    # --- Part B1: Single-Corridor Cut Behind Multiple Local Branches -> Triggers Rescue Dispatch ---
    # Topology:
    #   Origin 0 has TWO local feeder branches (0 -> 1 -> 3 and 0 -> 2 -> 3) that BOTH merge into
    #   ONE shared geographic exit corridor C0 (3 -> 4 -> 5, where 5 is shelter/depot).
    #   C0 has p_civ = 0.60 (common-cause failure prob = 0.40 >= 0.25), while p_van = 0.90 (VAN safe!).
    #   Naive local-branch counting computes (1 - 0.60)^2 = 0.16 < 0.25 (MISSES stranding!).
    H_cut = 7200
    tail_c = [0, 1, 0, 2, 3, 4,   5, 4, 3, 1, 3, 2]
    head_c = [1, 3, 2, 3, 4, 5,   4, 3, 1, 0, 2, 0]
    D_c =    [60, 60, 65, 65, 90, 90,  90, 90, 60, 60, 65, 65]
    len_c =  [500.0] * len(tail_c)
    rev_c =  [9, 8, 11, 10, 7, 6,  5, 4, 1, 0, 3, 2]
    A_c: list[list[tuple[int, int]]] = [[] for _ in range(len(tail_c))]
    A_c[5] = [(0, H_cut - 120)]
    g_cut = DynamicGraph(
        H=H_cut,
        n_nodes=6,
        tail=tail_c,
        head=head_c,
        D=D_c,
        waitable=[True, False, False, False, False, True],
        B=[[] for _ in range(len(tail_c))],
        A=A_c,
        length_m=len_c,
        reverse_edge=rev_c,
        node_xy=[(0.0, 0.0), (500.0, 300.0), (500.0, -300.0), (1000.0, 0.0), (1500.0, 0.0), (2000.0, 0.0)],
        edge_names=["Feeder_N", "Feeder_N", "Feeder_S", "Feeder_S", "Canyon_Exit", "Canyon_Exit"] * 2,
        edge_classes=["secondary", "secondary", "secondary", "secondary", "primary", "primary"] * 2,
    )
    # Explicit shared corridor C0 = (4, 5) downstream of the two local branches
    shared_corr = ExitCorridor(
        corridor_id=0,
        name="Canyon_Exit (C0)",
        edges=(4, 5),
        reverse_edges=(6, 7),
        origin_node=3,
        shelter_node=5,
        length_m=1000.0,
        free_flow_s=180,
        bottleneck_cap_vps=0.5,
    )
    lifted_cut = build_corridor_lifted_graph(g_cut, corridors=[shared_corr])
    hz_cut = {
        e: _make_state(
            e, 0.0,
            p_civ=0.60 if e in (4, 5, 6, 7) else 1.0,
            p_van=0.90 if e in (4, 5, 6, 7) else 1.0,
            p_eng=0.95 if e in (4, 5, 6, 7) else 1.0,
        )
        for e in range(g_cut.n_edges)
    }
    td_cut = TimeDependentTravelTimes(D_base=list(g_cut.D), H=H_cut)
    cfg_cut = CorridorLiftConfig(n_risk_buckets=10, cut_stranding_prob_threshold=0.25)

    alerts = detect_corridor_cut_stranding(
        lifted_cut,
        origins=[0],
        shelters=[5],
        hazard_states=hz_cut,
        d_td_civ=td_cut,
        epoch_t_s=0,
        cfg=cfg_cut,
        d_td_van=td_cut,
        B_tilde_van=[INF_TIME] * g_cut.n_edges,
        V_tilde_van=[INF_TIME] * g_cut.n_nodes,
    )
    assert len(alerts) == 1
    al = alerts[0]
    assert al.origin_node == 0
    assert al.cut_corridor_ids == (0,)
    assert math.isclose(al.stranding_prob, 0.40, abs_tol=1.0e-6)
    # Naive independent local-branch calculation underestimates stranding as 0.40^2 = 0.16 < 0.25!
    assert math.isclose(al.naive_independent_stranding_prob, 0.16, abs_tol=1.0e-6)
    assert al.stranding_prob > al.naive_independent_stranding_prob
    assert al.trigger_rescue_dispatch is True
    assert al.rescue_feasible_van is True
    assert al.requires_human_review is True
    assert al.reason == "single_corridor_cut_stranding"

    # Triggered origin dispatches certified-safe VAN rescue with 0 entrapments
    vmeta = {
        0: VillageMeta(
            node=0, place_id="v0", name="Canyon_Community", area="Test",
            demand_residents=16, pop_total=120.0, residents65=40.0,
            vulnerable=True, lonlat=(0.0, 0.0), xy=(0.0, 0.0), fire_arrival_s=None,
        )
    }
    smeta = {
        5: ShelterMeta(
            node=5, shelter_id="sh5", name="Safe_Hub", capacity=200,
            lonlat=(0.02, 0.0), xy=(2000.0, 0.0), fire_arrival_s=None,
        )
    }
    snap_cut = RealSnapshot(
        event="synthetic_cut_stranding",
        snapshot_id="cut_t0",
        issue_label="t=0",
        data_source="synthetic",
        graph=g_cut,
        task=RoundTripTask(depot=5, villages=[al.origin_node], tau_load=600, depot_ready_t=0, shelters=[5]),
        staging_depots=[5],
        staging_names={5: "Safe_Hub"},
        village_meta=vmeta,
        shelter_meta=smeta,
        fire_head_xy=(1500.0, 200.0),
        human_review_required=True,
        human_review_reason="Common-cause corridor cut stranding trigger",
    )
    g_van_cut = build_van_passable_graph(g_cut, {0.0: hz_cut}, allow_thermal_van_corridors=True)
    rescue = solve_deadline_aware_rescue(
        snap_cut, g_van_cut, td_cut, fleet_cfg=FleetConfig(F=2, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    )
    assert rescue.residents_transported == 16
    assert rescue.trips_completed == 2
    assert rescue.van_entrapments == 0

    # --- Part B2: Correlated Multi-Corridor Common-Cause Group Cut ---
    g_par, orig_p, sh_p, corr_e_p = _build_parallel_corridor_graph(2, H=H_cut)
    corrs_p = enumerate_exit_corridors(g_par, [orig_p], sh_p, max_corridors=4)
    assert len(corrs_p) == 2
    lifted_p = build_corridor_lifted_graph(g_par, corridors=corrs_p)
    # Each corridor individually has P_surv = 0.80 => naive independent failure = 0.20^2 = 0.04,
    # yet both lie in common-cause ridge group 1 with shared failure prob 0.45 >= 0.25!
    hz_p = {e: _make_state(e, 0.0, p_civ=0.80, p_van=0.95, p_eng=0.98) for e in range(g_par.n_edges)}
    td_p = TimeDependentTravelTimes(D_base=list(g_par.D), H=H_cut)
    alerts_p = detect_corridor_cut_stranding(
        lifted_p,
        origins=[orig_p],
        shelters=sh_p,
        hazard_states=hz_p,
        d_td_civ=td_p,
        epoch_t_s=0,
        cfg=cfg_cut,
        corridor_group_map={corrs_p[0].corridor_id: 1, corrs_p[1].corridor_id: 1},
        common_cause_group_fail_prob={1: 0.45},
    )
    assert len(alerts_p) == 1
    assert alerts_p[0].common_cause_group_cut == 1
    assert math.isclose(alerts_p[0].stranding_prob, 0.45, abs_tol=1.0e-6)
    assert math.isclose(alerts_p[0].naive_independent_stranding_prob, 0.04, abs_tol=1.0e-6)
    assert alerts_p[0].trigger_rescue_dispatch is True
    assert alerts_p[0].reason == "common_cause_group_cut_stranding"


# ---------------------------------------------------------------------------
# 4. Architecture Decoupling, Lag-Buffer Stream & Partial-Compliance Invariants
# ---------------------------------------------------------------------------

def test_corridor_lift_layer3_ast_decoupling() -> None:
    """Opt-in `src/corridor_lift_router.py` must import zero Layer 1/2 physics internals."""
    tree = ast.parse((ROOT / "src" / "corridor_lift_router.py").read_text(encoding="utf-8"))
    forbidden = {
        "pass4", "pass4_v3", "pass4_memory", "pass4_memory_v2",
        "spotting_kernel", "sat_layers", "korean_fuel_physics",
    }
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.update(alias.name.split("."))
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.update(node.module.split("."))
    assert not (imported & forbidden), f"Layer 3 corridor_lift_router imported forbidden modules: {sorted(imported & forbidden)}"


def test_operator_lag_buffer_stream_preserves_monotonicity() -> None:
    """Buffering `t_block_est_s` by `lag_bound_s` preserves CIV <= VAN <= ENG and lowers deadlines."""
    g, _, _, _ = _build_parallel_corridor_graph(
        3, corridor_travel_s=[180, 200, 220], corridor_block_s={0: 2400, 1: 3600}, H=7200
    )
    ad = HistoricalOracleAdapter.from_dynamic_graph(g, use_burnout=True)
    ticks = [float(t) for t in range(0, 7201, 600)]
    base = ad.evaluate_stream(g, ticks)
    buf = apply_operator_lag_buffer_to_stream(base, lag_bound_s=900.0)
    assert sum(count_monotonicity_violations(m) for m in buf.values()) == 0
    # Edge 0 had t_block_est_s = 2400 at t = 0 => buffered to 1500
    assert base[0.0][0].t_block_est_s == 2400.0
    assert buf[0.0][0].t_block_est_s == 1500.0


def test_partial_compliance_conservation_fifo_and_endpoints() -> None:
    """Partial-compliance CTM simulator preserves exact mass (< 1e-12), 0 FIFO violations,
    identical injected demand across p in {0, 0.25, 0.50, 0.75, 1.0}, and matches S1/S4 endpoints.
    """
    g, orig, shelters, _ = _build_parallel_corridor_graph(
        4, corridor_travel_s=[160, 200, 220, 250], corridor_block_s={0: 1800}, H=5400
    )
    ad = HistoricalOracleAdapter.from_dynamic_graph(g, use_burnout=True)
    ticks = [float(t) for t in range(0, 5401, 300)]
    stream = ad.evaluate_stream(g, ticks)
    cfg = RouterConfig(mobilization_horizon_s=1800, occupancy=2.0)
    corrs = enumerate_exit_corridors(g, [orig], shelters, max_corridors=6)
    sctm = build_shared_dynamic_ctm_network(g, {orig: 1200.0}, shelters, corrs, dt_s=cfg.dt_s)

    ref_s1 = run_strategy_simulation(
        g, {orig: 2400.0}, shelters, stream, strategy="S1", corridors=corrs, shared_ctm=sctm, cfg=cfg
    )
    ref_s4 = run_strategy_simulation(
        g, {orig: 2400.0}, shelters, stream, strategy="S4", corridors=corrs, shared_ctm=sctm, cfg=cfg
    )

    res_by_p = {}
    for p in (0.0, 0.25, 0.50, 0.75, 1.0):
        r = run_partial_compliance_simulation(
            g, {orig: 2400.0}, shelters, stream,
            compliance_frac=p, corridors=corrs, shared_ctm=sctm, cfg=cfg,
        )
        res_by_p[p] = r
        assert r.max_mass_conservation_rel_err < 1.0e-12
        assert r.fifo_violations_civ == 0 and r.fifo_violations_van == 0
        assert r.monotonicity_violations == 0
        assert r.false_last_exit_lockouts == 0
        assert abs(r.total_injected_vehicles - ref_s1.total_injected_vehicles) <= 1.0e-6

    # Endpoint exact parity with S1 (p=0.0) and S4 (p=1.0)
    assert math.isclose(res_by_p[0.0].total_arrived_vehicles, ref_s1.total_arrived_vehicles, abs_tol=1.0e-2)
    assert math.isclose(res_by_p[0.0].total_simulated_entrapped_vehicles, ref_s1.total_simulated_entrapped_vehicles, abs_tol=1.0e-2)
    assert math.isclose(res_by_p[1.0].total_arrived_vehicles, ref_s4.total_arrived_vehicles, abs_tol=1.0e-2)
    assert math.isclose(res_by_p[1.0].total_simulated_entrapped_vehicles, ref_s4.total_simulated_entrapped_vehicles, abs_tol=1.0e-2)
    # Increasing compliance improves arrival and cuts entrapment vs unguided S1
    assert res_by_p[1.0].total_arrived_vehicles > res_by_p[0.0].total_arrived_vehicles
    assert res_by_p[0.50].total_simulated_entrapped_vehicles < res_by_p[0.0].total_simulated_entrapped_vehicles


def test_exp12_frozen_files_unmodified_vs_base() -> None:
    """Confirm permanently frozen physics/CTM/interface/data assets remain untouched vs 2ae1507
    (src/dynamic_router.py is intentionally extended by Exp 11 and untouched in Exp 12 commit bab942c)."""
    import subprocess

    frozen = [
        "src/pass4.py",
        "src/pass4_memory.py",
        "src/pass4_v3.py",
        "src/ctm_traffic.py",
        "src/hazard_interface.py",
        "data_cache",
        "results",
        "results_exp10",
    ]
    proc = subprocess.run(
        ["git", "diff", "--name-only", "2ae1507", "--", *frozen],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "", f"Frozen files modified vs 2ae1507: {proc.stdout}"


def test_exp12_artifacts_invariants_and_subsecond_benchmark() -> None:
    """Verify all three Exp 12 atomic JSON artifacts pass Gate (G1) and sub-second scaling."""
    import json

    rdir = ROOT / "results_exp12"
    p_bench = rdir / "corridor_lift_benchmark.json"
    p_comp = rdir / "partial_compliance_sweep.json"
    p_pert = rdir / "perturbation_poi_subpixel_sweep.json"
    if not (p_bench.exists() and p_comp.exists() and p_pert.exists()):
        pytest.skip("Exp 12 result JSONs not yet generated")

    bench = json.loads(p_bench.read_text(encoding="utf-8"))
    assert set(bench["fires"].keys()) == {"uiseong_yeongdeok_2025", "camp_fire_2018"}
    assert bench["fires"]["uiseong_yeongdeok_2025"]["n_edges"] == 43826
    assert bench["fires"]["camp_fire_2018"]["n_edges"] == 32722
    for fdata in bench["fires"].values():
        for adata in fdata["adapters"].values():
            for bkey in ("B=8", "B=10"):
                row = adata["by_bucket_count"][bkey]
                assert row["sub_second_reverse"] is True
                assert row["sub_second_backward"] is True
                assert row["reverse_all_origins_max_s"] < 1.0
                assert row["backward_leave_by_max_s"] < 1.0

    comp = json.loads(p_comp.read_text(encoding="utf-8"))
    assert comp["n_fires"] == 6
    inv_c = comp["overall_invariants"]
    assert inv_c["G1_pass"] is True
    assert inv_c["fifo_violations_total"] == 0
    assert inv_c["max_mass_conservation_rel_err"] < 1.0e-12
    assert inv_c["monotonicity_violations_total"] == 0
    assert inv_c["false_last_exit_lockouts_total"] == 0
    assert inv_c["van_entrapments_total"] == 0
    assert inv_c["max_injected_demand_diff"] <= 1.0e-4

    pert = json.loads(p_pert.read_text(encoding="utf-8"))
    assert pert["n_fires"] == 6
    inv_p = pert["overall_invariants"]
    assert inv_p["G1_pass"] is True
    assert inv_p["total_cases"] == 72
    assert inv_p["fifo_violations_total"] == 0
    assert inv_p["max_mass_conservation_rel_err"] < 1.0e-12
    assert inv_p["monotonicity_violations_total"] == 0
    assert inv_p["false_last_exit_lockouts_total"] == 0
    assert inv_p["van_entrapments_total"] == 0

