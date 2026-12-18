"""Experiment 12 Layer 3 Opt-In Module: Operator-Level Edge-Deadline Buffering,
Hub-and-Layer Corridor Lift (`G_lift`), Bucket-Layered FIFO TD-Dijkstra (`B <= 10`),
Common-Cause Corridor Cut Stranding Detection, and Mixed-Compliance CTM Simulation.

Strictly decoupled from Layer 1 (sensors/fire models) and Layer 2 physics internals:
consumes ONLY `EdgeHazardState` streams from `src/hazard_interface.py`, static road
topology from `DynamicGraph`, frozen hydrodynamic constants from `src/ctm_traffic.py`,
and corridor / router primitives from `src/dynamic_router.py` without modifying any
existing API or frozen file.

Key mathematical guarantees implemented:
1. Operator-level edge-deadline buffering (`T_tilde_e = T_hat_e - delta_lag_e`) inside
   exact FIFO backward leave-by propagation, eliminating queue/gate dissipation lag
   amplification (`theta'(tau) in (-1, 0) => d(A^{-1})/dy = 1/(1 + theta') > 1`)
   that breaks post-hoc subtraction `L(u) - lag_bound`.
2. Epoch-end forward pruning at `t_k + replan_interval_s` (e.g., `t_k + 300 s`) under
   buffered tributary/choke blockages, certifying departure safety across the entire
   replanning time interval `[t_k, t_k + 300 s]` via FIFO monotonicity.
3. Hub-and-Layer Corridor Lift (`G_lift`) grouping road/CTM edges by geographic exit
   corridor (`enumerate_exit_corridors`) so common-cause corridor risk is paid ONCE
   per corridor entry rather than multiplied per CTM cell, paired with exact
   Bucket-Layered FIFO TD-Dijkstra (`B <= 10`) and O(1) Pareto dominance pruning.
4. Common-cause corridor cut stranding detection that distinguishes shared corridor
   cuts from naive independent path counts and triggers certified rescue dispatch.
5. Strictly mass-conserving (`< 1e-12`), strictly FIFO (`0` violations) partial-
   compliance CTM simulation mixing fraction `p` of dynamic `S4` drivers with
   `(1 - p)` static shortest-path `S1` drivers on an identical CTM cell mesh.

All traffic, routing, passability, queue, entrapment-exposure, and assisted-rescue
metrics produced by this module are strictly model outputs on reconstructed timing
in simulated scenarios.
"""
from __future__ import annotations

import dataclasses
import heapq
import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

import numpy as np

from .ctm_traffic import (
    CTM_DT_S,
    MAX_CTM_SLOWDOWN_MULT,
    TD_KNOT_STEP_S,
    WAVE_RATIO_W_OVER_VF,
    TimeDependentTravelTimes,
    _scurve_departure_weights,
    enforce_fifo_knots,
)
from .dynamic_router import (
    DynamicEvacuationRouter,
    EmergencyGateDecision,
    ExitCorridor,
    RouterConfig,
    SharedDynamicCTMNetwork,
    StrategySimulationResult,
    _reverse_multi_source_dijkstra,
    _trace_path,
    _verify_fifo_strict,
    build_shared_dynamic_ctm_network,
    enumerate_exit_corridors,
)
from .hazard_interface import EdgeHazardState, count_monotonicity_violations
from .model import INF_TIME, DynamicGraph, contains_iv
from .traffic_contraflow import POLICE_EMERGENCY_LANE_FACTOR

KIND_HUB = 0
KIND_CORR_INTERNAL = 1
KIND_CORR_ENTRY = 2
KIND_CORR_EXIT = 3


# ---------------------------------------------------------------------------
# 1. Configuration & Result Data Structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CorridorLiftConfig:
    """Configuration for opt-in operator-level buffering and Hub-and-Layer Corridor Lift."""

    n_risk_buckets: int = 10
    max_cumulative_risk: float = 1.50
    lag_bound_s: int = 0
    replan_interval_s: int = 300
    eps_prob: float = 1.0e-6
    block_threshold: float = 0.50
    cut_stranding_prob_threshold: float = 0.25
    common_cause_beta: float = 0.0
    lambda_risk_s: float = 450.0

    def __post_init__(self) -> None:
        if not (2 <= self.n_risk_buckets <= 10):
            raise ValueError(
                f"n_risk_buckets must be in [2, 10], got {self.n_risk_buckets}"
            )
        if self.max_cumulative_risk <= 0.0:
            raise ValueError(
                f"max_cumulative_risk must be > 0, got {self.max_cumulative_risk}"
            )
        if self.lag_bound_s < 0:
            raise ValueError(f"lag_bound_s must be >= 0, got {self.lag_bound_s}")
        if self.replan_interval_s < 0:
            raise ValueError(
                f"replan_interval_s must be >= 0, got {self.replan_interval_s}"
            )
        if not (0.0 <= self.common_cause_beta <= 1.0):
            raise ValueError(
                f"common_cause_beta must be in [0, 1], got {self.common_cause_beta}"
            )


@dataclass
class BufferedLeaveByResult:
    """Output of operator-level buffered exact FIFO backward leave-by propagation."""

    edge_leave_by_arr: list[int]
    node_leave_by: list[int]
    B_tilde: list[int]
    V_tilde: list[int]
    wall_s: float


@dataclass(frozen=True)
class EpochSafeRouteResult:
    """Output of epoch-end forward FIFO TD-Dijkstra pruning at `t_k + replan_interval_s`."""

    feasible: bool
    shelter_node: int | None
    arrival_time_s: int | None
    path_edges: tuple[int, ...]
    epoch_t_s: int
    epoch_end_s: int
    pruned_edges_count: int
    wall_s: float


@dataclass(frozen=True)
class LiftedParetoRoute:
    """One non-dominated `(arrival_time_s, risk_bucket)` route on `G_lift`."""

    shelter_node: int
    arrival_time_s: int
    risk_bucket: int
    exact_corridor_risk: float
    implied_survival_prob: float
    path_edges: tuple[int, ...]
    corridors_entered: tuple[int, ...]


@dataclass
class BucketForwardSearchResult:
    """Exact Pareto frontier returned by Bucket-Layered FIFO TD-Dijkstra on `G_lift`."""

    start_node: int
    depart_t_s: int
    n_risk_buckets: int
    pareto_routes: list[LiftedParetoRoute]
    best_safe_route: LiftedParetoRoute | None
    states_settled: int
    states_pruned_dominance: int
    wall_s: float


@dataclass
class BucketBackwardLeaveByResult:
    """Multi-source exact Pareto backward leave-by `(leave_by_s, risk_bucket)` on `G_lift`."""

    n_risk_buckets: int
    # Per base node `u`: list of non-dominated `(leave_by_s, risk_bucket)` in descending `leave_by_s`
    node_pareto_leave_by: list[list[tuple[int, int]]]
    # Convenience: maximum safe leave-by across all buckets `0..B-1` per base node
    node_max_leave_by: list[int]
    states_settled: int
    states_pruned_dominance: int
    wall_s: float


@dataclass
class BucketReverseRoutingResult:
    """Single-pass county-scale multi-source reverse Bucket-Layered routing on `G_lift`."""

    n_risk_buckets: int
    n_lift_nodes: int
    n_lift_edges: int
    best_cost: list[float]
    next_lift_edge: list[int]
    next_bucket: list[int]
    node_best_route_cost: dict[int, tuple[float, int, float]]
    states_settled: int
    states_pruned_dominance: int
    wall_s: float


@dataclass(frozen=True)
class CutStrandingAlert:
    """Common-cause corridor cut stranding diagnostic and rescue dispatch trigger."""

    origin_node: int
    stranding_prob: float
    naive_independent_stranding_prob: float
    feasible_corridor_ids: tuple[int, ...]
    cut_corridor_ids: tuple[int, ...]
    common_cause_group_cut: int | None
    civ_leave_by_s: int
    epoch_end_s: int
    trigger_rescue_dispatch: bool
    rescue_feasible_van: bool | None
    requires_human_review: bool
    reason: str


# ---------------------------------------------------------------------------
# 2. Operator-Level Edge-Deadline Buffering & Epoch-End Forward Pruning
# ---------------------------------------------------------------------------

def compute_buffered_edge_deadlines(
    graph: DynamicGraph,
    hazard_states: Mapping[int, EdgeHazardState] | None = None,
    *,
    lag_bound_s: int = 0,
    edge_lag_bounds_s: Mapping[int, int] | None = None,
    node_lag_bounds_s: Mapping[int, int] | None = None,
    t_eval_s: float = 0.0,
    block_threshold: float = 0.50,
    include_coarse_blocks: bool = False,
    use_graph_B: bool = True,
) -> tuple[list[int], list[int]]:
    """Compute operator-level buffered edge and node blocking times:

        T_tilde_e = max(0, T_hat_e - delta_lag_e)   (or INF_TIME if never blocked).

    Placing `delta_lag_e` inside the edge/node deadlines BEFORE running backward
    leave-by propagation eliminates lag amplification under queue/gate dissipation
    (`theta'(tau) in (-1, 0)`).
    """
    E = graph.n_edges
    N = graph.n_nodes
    base_lag = max(0, int(lag_bound_s))

    B_tilde: list[int] = [INF_TIME] * E
    for e in range(E):
        t_hat = graph.B[e][0][0] if (use_graph_B and graph.B[e]) else INF_TIME
        if hazard_states is not None and e in hazard_states:
            st = hazard_states[e]
            admit_blk = (not st.coarse_uncertainty_only) or include_coarse_blocks
            if admit_blk and st.t_block_est_s is not None and math.isfinite(st.t_block_est_s):
                t_est = max(0, int(math.floor(st.t_block_est_s)))
                if t_est < t_hat:
                    t_hat = t_est
            if admit_blk and st.telemetry_observed and st.p_passable_civ < block_threshold:
                t_now = max(0, int(math.floor(t_eval_s)))
                if t_now < t_hat:
                    t_hat = t_now
        if t_hat < INF_TIME:
            dl = max(0, int(edge_lag_bounds_s.get(e, base_lag))) if edge_lag_bounds_s is not None else base_lag
            B_tilde[e] = max(0, int(t_hat) - dl)

    V_tilde: list[int] = [INF_TIME] * N
    for u in range(N):
        v_hat = graph.VBlock[u][0][0] if graph.VBlock[u] else INF_TIME
        if v_hat < INF_TIME:
            du = max(0, int(node_lag_bounds_s.get(u, base_lag))) if node_lag_bounds_s is not None else base_lag
            V_tilde[u] = max(0, int(v_hat) - du)

    return B_tilde, V_tilde


def backward_leave_by_buffered(
    graph: DynamicGraph,
    shelters: Sequence[int],
    d_td: TimeDependentTravelTimes,
    *,
    B_tilde: Sequence[int] | None = None,
    V_tilde: Sequence[int] | None = None,
    lag_bound_s: int = 0,
    edge_lag_bounds_s: Mapping[int, int] | None = None,
    node_lag_bounds_s: Mapping[int, int] | None = None,
    min_dep_cutoff_s: int = 0,
) -> BufferedLeaveByResult:
    """Exact FIFO time-dependent backward leave-by with operator-level edge buffering.

    Computes `best_g[e]` (latest safe arrival time at `head[e]` after traversing `e`)
    and `node_leave_by[u]` (latest safe departure time from node `u`) under buffered
    deadlines `T_tilde_e = T_hat_e - delta_lag_e` INSIDE the backward operator.
    """
    t0 = time.perf_counter()
    H = graph.H
    E = graph.n_edges
    N = graph.n_nodes
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}

    if B_tilde is None or V_tilde is None:
        bt, vt = compute_buffered_edge_deadlines(
            graph,
            lag_bound_s=lag_bound_s,
            edge_lag_bounds_s=edge_lag_bounds_s,
            node_lag_bounds_s=node_lag_bounds_s,
        )
        B_use = bt if B_tilde is None else list(B_tilde)
        V_use = vt if V_tilde is None else list(V_tilde)
    else:
        B_use = list(B_tilde)
        V_use = list(V_tilde)

    has_any_A = any(bool(graph.A[e]) for e in range(E))
    best_g = [-1] * E
    pq: list[tuple[int, int]] = []

    for e in range(E):
        hv = graph.head[e]
        if hv in sh_set:
            if has_any_A:
                if not graph.A[e]:
                    continue
                hi = min(graph.A[e][-1][1], H)
            else:
                hi = H
            if V_use[hv] < INF_TIME:
                hi = min(hi, V_use[hv] - 1)
            if hi >= min_dep_cutoff_s:
                best_g[e] = hi
                heapq.heappush(pq, (-hi, e))

    pred = graph.pred_edges
    tail = graph.tail
    heappop = heapq.heappop
    heappush = heapq.heappush
    latest_dep = d_td.latest_dep_for_arrival

    while pq:
        neg_g, e = heappop(pq)
        ge = -neg_g
        if ge < best_g[e]:
            continue
        if ge < min_dep_cutoff_s:
            break
        dep = latest_dep(e, ge)
        if dep < min_dep_cutoff_s:
            continue
        be_lim = B_use[e] - 1
        if be_lim < dep:
            dep = be_lim
        if dep < min_dep_cutoff_s:
            continue
        tu = tail[e]
        vt_u = V_use[tu]
        if vt_u < INF_TIME and vt_u - 1 < dep:
            dep = vt_u - 1
        if dep < min_dep_cutoff_s:
            continue
        for p in pred[e]:
            if dep > best_g[p]:
                best_g[p] = dep
                heappush(pq, (-dep, p))

    node_lb = [-1] * N
    out_adj = graph.out
    for u in range(N):
        lb = -1
        for j in out_adj[u]:
            gj = best_g[j]
            if gj >= 0:
                dl = latest_dep(j, gj)
                if dl >= 0:
                    cand = dl if dl <= B_use[j] - 1 else (B_use[j] - 1)
                    if cand > lb:
                        lb = cand
        if u in sh_set:
            if graph.AN.get(u):
                lb = max(lb, graph.AN[u][-1][1])
            elif not has_any_A:
                lb = max(lb, H)
        if V_use[u] < INF_TIME and lb >= 0:
            lb = min(lb, V_use[u] - 1)
        node_lb[u] = lb

    return BufferedLeaveByResult(
        edge_leave_by_arr=best_g,
        node_leave_by=node_lb,
        B_tilde=B_use,
        V_tilde=V_use,
        wall_s=round(time.perf_counter() - t0, 6),
    )


def naive_posthoc_leave_by(
    graph: DynamicGraph,
    shelters: Sequence[int],
    d_td: TimeDependentTravelTimes,
    lag_bound_s: int,
) -> list[int]:
    """Post-hoc leave-by subtraction comparator: `L_posthoc(u) = L_unbuffered(u) - lag_bound_s`.

    Provided as an explicit mathematical comparator demonstrating failure under
    queue/gate dissipation (`theta'(tau) in (-1, 0)`).
    """
    unbuf = backward_leave_by_buffered(graph, shelters, d_td, lag_bound_s=0)
    lag = max(0, int(lag_bound_s))
    return [lb - lag if lb >= lag else -1 for lb in unbuf.node_leave_by]


def simulate_path_traversal_fifo(
    graph: DynamicGraph,
    d_td: TimeDependentTravelTimes,
    path_edges: Sequence[int],
    depart_t_s: int,
    *,
    B_true: Sequence[int] | None = None,
    V_true: Sequence[int] | None = None,
) -> tuple[bool, int, int | None]:
    """Verify exact forward physical traversal of `path_edges` departing at `depart_t_s`.

    Returns `(is_safe, final_or_fail_t_s, failed_edge_id_or_None)`.
    """
    H = graph.H
    E = graph.n_edges
    N = graph.n_nodes
    B_use = (
        [graph.B[e][0][0] if graph.B[e] else INF_TIME for e in range(E)]
        if B_true is None
        else list(B_true)
    )
    V_use = (
        [graph.VBlock[u][0][0] if graph.VBlock[u] else INF_TIME for u in range(N)]
        if V_true is None
        else list(V_true)
    )
    has_any_A = any(bool(graph.A[e]) for e in range(E))

    t = int(depart_t_s)
    if not path_edges:
        return False, t, None
    u0 = graph.tail[path_edges[0]]
    if t < 0 or t > H or t >= V_use[u0]:
        return False, t, path_edges[0]

    for idx, e in enumerate(path_edges):
        if t >= B_use[e]:
            return False, t, int(e)
        arr = d_td.arrival_time(e, t)
        hv = graph.head[e]
        if arr > H or arr >= V_use[hv]:
            return False, arr, int(e)
        if idx == len(path_edges) - 1 and has_any_A and graph.A[e]:
            if not contains_iv(graph.A[e], arr):
                return False, arr, int(e)
        t = arr
    return True, t, None


def forward_epoch_end_prune_dijkstra(
    graph: DynamicGraph,
    d_td: TimeDependentTravelTimes,
    start_node: int,
    epoch_t_s: int,
    replan_interval_s: int,
    shelters: Sequence[int],
    *,
    B_tilde: Sequence[int],
    V_tilde: Sequence[int],
    back_g_tilde: Sequence[int] | None = None,
    forbidden_edges: frozenset[int] | None = None,
) -> EpochSafeRouteResult:
    """Forward FIFO TD-Dijkstra evaluating departure safety at epoch end `t_k + replan_interval_s`.

    Because `d_td` is strictly FIFO (`t1 <= t2 => A_e(t1) <= A_e(t2)`), any route
    certified safe when departing at `epoch_end_s = epoch_t_s + replan_interval_s`
    under buffered deadlines `(B_tilde, V_tilde, back_g_tilde)` is provably safe for
    EVERY departure time `t in [epoch_t_s, epoch_end_s]` across the replanning interval.
    """
    t0 = time.perf_counter()
    H = graph.H
    N = graph.n_nodes
    E = graph.n_edges
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}
    t_check = int(epoch_t_s) + max(0, int(replan_interval_s))
    forb = forbidden_edges or frozenset()
    has_any_A = any(bool(graph.A[e]) for e in range(E))

    if t_check < 0 or t_check > H or t_check >= V_tilde[start_node]:
        return EpochSafeRouteResult(
            feasible=False,
            shelter_node=None,
            arrival_time_s=None,
            path_edges=(),
            epoch_t_s=int(epoch_t_s),
            epoch_end_s=t_check,
            pruned_edges_count=0,
            wall_s=round(time.perf_counter() - t0, 6),
        )
    if start_node in sh_set:
        return EpochSafeRouteResult(
            feasible=True,
            shelter_node=int(start_node),
            arrival_time_s=t_check,
            path_edges=(),
            epoch_t_s=int(epoch_t_s),
            epoch_end_s=t_check,
            pruned_edges_count=0,
            wall_s=round(time.perf_counter() - t0, 6),
        )

    best_e: dict[int, int] = {}
    par_e: dict[int, int] = {}
    pq: list[tuple[int, int]] = []
    pruned = 0

    for j in graph.out[start_node]:
        if j in forb or t_check >= B_tilde[j]:
            pruned += 1
            continue
        if back_g_tilde is not None and back_g_tilde[j] < 0:
            pruned += 1
            continue
        arr = d_td.arrival_time(j, t_check)
        hv = graph.head[j]
        if arr > H or arr >= V_tilde[hv]:
            pruned += 1
            continue
        if back_g_tilde is not None and arr > back_g_tilde[j]:
            pruned += 1
            continue
        if arr < best_e.get(j, INF_TIME):
            best_e[j] = arr
            par_e[j] = -1
            heapq.heappush(pq, (arr, j))

    head = graph.head
    succ = graph.succ_edges
    A = graph.A
    heappop = heapq.heappop
    heappush = heapq.heappush
    arr_fn = d_td.arrival_time

    found_edge: int | None = None
    found_t: int | None = None

    while pq:
        t, e = heappop(pq)
        if t > best_e.get(e, INF_TIME):
            continue
        hv = head[e]
        if hv in sh_set:
            ok_sh = (not has_any_A) or (bool(A[e]) and contains_iv(A[e], t))
            if ok_sh and t < V_tilde[hv]:
                found_edge = e
                found_t = t
                break
        for j in succ[e]:
            if j in forb or t >= B_tilde[j]:
                pruned += 1
                continue
            if back_g_tilde is not None and back_g_tilde[j] < 0:
                pruned += 1
                continue
            arr = arr_fn(j, t)
            hvj = head[j]
            if arr > H or arr >= V_tilde[hvj]:
                pruned += 1
                continue
            if back_g_tilde is not None and arr > back_g_tilde[j]:
                pruned += 1
                continue
            if arr < best_e.get(j, INF_TIME):
                best_e[j] = arr
                par_e[j] = e
                heappush(pq, (arr, j))

    if found_edge is None or found_t is None:
        return EpochSafeRouteResult(
            feasible=False,
            shelter_node=None,
            arrival_time_s=None,
            path_edges=(),
            epoch_t_s=int(epoch_t_s),
            epoch_end_s=t_check,
            pruned_edges_count=pruned,
            wall_s=round(time.perf_counter() - t0, 6),
        )

    path_rev: list[int] = []
    cur = found_edge
    while cur != -1:
        path_rev.append(cur)
        cur = par_e[cur]
    path_rev.reverse()

    return EpochSafeRouteResult(
        feasible=True,
        shelter_node=int(head[found_edge]),
        arrival_time_s=int(found_t),
        path_edges=tuple(path_rev),
        epoch_t_s=int(epoch_t_s),
        epoch_end_s=t_check,
        pruned_edges_count=pruned,
        wall_s=round(time.perf_counter() - t0, 6),
    )


# ---------------------------------------------------------------------------
# 3. Hub-and-Layer Corridor Lift (`G_lift`) & Bucket-Layered FIFO TD-Dijkstra
# ---------------------------------------------------------------------------

class LiftedCorridorGraph:
    """Hub-and-Layer Corridor-Lifted road network `G_lift`.

    - Layer HUB (`0 .. N-1`): base road nodes `(u, HUB)` and non-corridor feeder edges.
    - Layer `c` (`c in 0..K-1`): one lightweight layer per geographic exit corridor
      returned by `enumerate_exit_corridors`, containing ONLY nodes incident to edges
      in corridor `c`.
    - Portal edges:
        * Entry `(u, HUB) -> (u, c)`: zero travel time, pays corridor risk `r(c)` ONCE.
        * Internal `(u, c) -> (v, c)`: physical FIFO travel time `D_e(t)` and buffered
          deadline `B_tilde[e]`, ZERO marginal corridor risk (eliminating CTM
          cell-subdivision risk distortion).
        * Exit `(v, c) -> (v, HUB)`: zero travel time, zero risk.
    """

    def __init__(
        self,
        graph: DynamicGraph,
        corridors: Sequence[ExitCorridor],
        *,
        extra_edge_corridor_map: Mapping[int, int] | None = None,
    ) -> None:
        self.base_graph = graph
        self.corridors: tuple[ExitCorridor, ...] = tuple(corridors)
        self.n_base_nodes = graph.n_nodes
        self.n_base_edges = graph.n_edges
        self.n_corridors = len(self.corridors)

        # Map each physical edge belonging to a corridor to its corridor index `0..K-1`
        cid_to_idx = {c.corridor_id: idx for idx, c in enumerate(self.corridors)}
        self.corridor_id_by_idx: list[int] = [c.corridor_id for c in self.corridors]
        self.corridor_idx_by_id: dict[int, int] = cid_to_idx

        edge_to_cidx: dict[int, int] = {}
        corridor_edges_grouped: list[list[int]] = [[] for _ in range(self.n_corridors)]
        for idx, c in enumerate(self.corridors):
            for e in c.edges:
                if 0 <= e < self.n_base_edges and e not in edge_to_cidx:
                    edge_to_cidx[e] = idx
                    corridor_edges_grouped[idx].append(e)
        if extra_edge_corridor_map is not None:
            for e, cid in extra_edge_corridor_map.items():
                if 0 <= e < self.n_base_edges and e not in edge_to_cidx and cid in cid_to_idx:
                    idx = cid_to_idx[cid]
                    edge_to_cidx[e] = idx
                    corridor_edges_grouped[idx].append(e)

        self.edge_to_corridor_idx: dict[int, int] = edge_to_cidx
        self.corridor_edges_grouped: tuple[tuple[int, ...], ...] = tuple(
            tuple(es) for es in corridor_edges_grouped
        )

        # Build lifted nodes: 0..N-1 are HUB nodes; corridor layer nodes appended compactly
        node_base: list[int] = list(range(self.n_base_nodes))
        node_cidx: list[int] = [-1] * self.n_base_nodes
        corr_node_id: dict[tuple[int, int], int] = {}

        def _get_corr_node(u: int, cidx: int) -> int:
            key = (u, cidx)
            nid = corr_node_id.get(key)
            if nid is None:
                nid = len(node_base)
                corr_node_id[key] = nid
                node_base.append(u)
                node_cidx.append(cidx)
            return nid

        # Pre-allocate lifted edges
        lift_tail: list[int] = []
        lift_head: list[int] = []
        lift_phys: list[int] = []
        lift_kind: list[int] = []
        lift_cidx: list[int] = []

        def _add_edge(u_l: int, v_l: int, phys_e: int, kind: int, cidx: int) -> None:
            lift_tail.append(u_l)
            lift_head.append(v_l)
            lift_phys.append(phys_e)
            lift_kind.append(kind)
            lift_cidx.append(cidx)

        corr_entry_nodes: list[set[int]] = [set() for _ in range(self.n_corridors)]
        corr_exit_nodes: list[set[int]] = [set() for _ in range(self.n_corridors)]

        tail = graph.tail
        head = graph.head
        for e in range(self.n_base_edges):
            u = tail[e]
            v = head[e]
            cidx = edge_to_cidx.get(e)
            if cidx is None:
                _add_edge(u, v, e, KIND_HUB, -1)
            else:
                ul = _get_corr_node(u, cidx)
                vl = _get_corr_node(v, cidx)
                _add_edge(ul, vl, e, KIND_CORR_INTERNAL, cidx)
                corr_entry_nodes[cidx].add(u)
                corr_exit_nodes[cidx].add(v)

        # Add corridor entry portals (u, HUB) -> (u, c) and exit portals (v, c) -> (v, HUB)
        for cidx in range(self.n_corridors):
            for u in sorted(corr_entry_nodes[cidx]):
                _add_edge(u, corr_node_id[(u, cidx)], -1, KIND_CORR_ENTRY, cidx)
            for v in sorted(corr_exit_nodes[cidx]):
                _add_edge(corr_node_id[(v, cidx)], v, -1, KIND_CORR_EXIT, cidx)

        self.n_lift_nodes = len(node_base)
        self.n_lift_edges = len(lift_tail)
        self.node_base = node_base
        self.node_cidx = node_cidx
        self.corr_node_id = corr_node_id
        self.lift_tail = lift_tail
        self.lift_head = lift_head
        self.lift_phys = lift_phys
        self.lift_kind = lift_kind
        self.lift_cidx = lift_cidx

        # Flat adjacency lists of tuples for fast single-core inner loops:
        # out_adj[u] = [(le, v, phys_e, kind, cidx), ...]
        # inc_adj[v] = [(le, u, phys_e, kind, cidx), ...]
        out_adj: list[list[tuple[int, int, int, int, int]]] = [[] for _ in range(self.n_lift_nodes)]
        inc_adj: list[list[tuple[int, int, int, int, int]]] = [[] for _ in range(self.n_lift_nodes)]
        for le in range(self.n_lift_edges):
            u_l = lift_tail[le]
            v_l = lift_head[le]
            pe = lift_phys[le]
            kd = lift_kind[le]
            ci = lift_cidx[le]
            out_adj[u_l].append((le, v_l, pe, kd, ci))
            inc_adj[v_l].append((le, u_l, pe, kd, ci))
        self.out_adj = out_adj
        self.inc_adj = inc_adj


def build_corridor_lifted_graph(
    graph: DynamicGraph,
    origins: Sequence[int] | None = None,
    shelters: Sequence[int] | None = None,
    *,
    corridors: Sequence[ExitCorridor] | None = None,
    max_corridors: int = 12,
    allowed_edges: frozenset[int] | None = None,
    extra_edge_corridor_map: Mapping[int, int] | None = None,
) -> LiftedCorridorGraph:
    """Construct `G_lift` grouping road/CTM edges by geographic exit corridors."""
    if corridors is None:
        if origins is None or shelters is None:
            raise ValueError("Provide either `corridors` or both `origins` and `shelters`.")
        corridors = enumerate_exit_corridors(
            graph,
            origins,
            shelters,
            max_corridors=max_corridors,
            allowed_edges=allowed_edges,
        )
    return LiftedCorridorGraph(
        graph,
        corridors,
        extra_edge_corridor_map=extra_edge_corridor_map,
    )


def compute_lifted_risk_buckets(
    lifted: LiftedCorridorGraph,
    hazard_states: Mapping[int, EdgeHazardState],
    cfg: CorridorLiftConfig = CorridorLiftConfig(),
) -> tuple[list[int], list[float], list[float], list[int], list[float]]:
    """Compute corridor-level and hub-edge risk weights and discrete buckets `0..B-1`.

    For each geographic exit corridor `c`:
        P_surv(c) = min_{e in C_c} p_passable_civ(e)
        r(c)      = -ln(max(eps, P_surv(c)))
    paid ONCE on corridor entry (`KIND_CORR_ENTRY`), strictly invariant to the number
    of CTM cells or OSM sub-edges inside corridor `c`.

    Returns `(corr_bucket, corr_risk, corr_p_surv, hub_bucket, hub_risk)`.
    """
    B = cfg.n_risk_buckets
    step = cfg.max_cumulative_risk / float(B - 1)
    eps = cfg.eps_prob

    def _to_bucket(r: float) -> int:
        if r <= 1.0e-9:
            return 0
        return min(B - 1, max(1, int(math.ceil(r / step))))

    corr_p_surv: list[float] = [1.0] * lifted.n_corridors
    corr_risk: list[float] = [0.0] * lifted.n_corridors
    corr_bucket: list[int] = [0] * lifted.n_corridors
    for cidx, edges in enumerate(lifted.corridor_edges_grouped):
        if not edges:
            continue
        p_min = 1.0
        for e in edges:
            st = hazard_states.get(e)
            if st is not None and st.p_passable_civ < p_min:
                p_min = float(st.p_passable_civ)
        p_clamped = max(eps, min(1.0, p_min))
        r_c = 0.0 if p_clamped >= 1.0 - 1.0e-9 else -math.log(p_clamped)
        corr_p_surv[cidx] = p_min
        corr_risk[cidx] = r_c
        corr_bucket[cidx] = _to_bucket(r_c)

    E = lifted.n_base_edges
    hub_risk: list[float] = [0.0] * E
    hub_bucket: list[int] = [0] * E
    edge_in_corr = lifted.edge_to_corridor_idx
    len_m = lifted.base_graph.length_m
    for e, st in hazard_states.items():
        if 0 <= e < E and e not in edge_in_corr:
            p_e = max(eps, min(1.0, float(st.p_passable_civ)))
            if p_e < 1.0 - 1.0e-9:
                r_e = -math.log(p_e)
                hub_risk[e] = r_e
                # Normalize local feeder risk by 350 m CTM cell scale with nearest-bucket
                # quantization so short residential OSM sub-edges inside a mild smoke halo
                # do not artificially saturate `B` before reaching an exit corridor.
                el = max(1.0, float(len_m[e])) if len_m else 350.0
                r_scaled = r_e * min(1.0, el / 350.0)
                hub_bucket[e] = min(B - 1, int(round(r_scaled / step)))

    return corr_bucket, corr_risk, corr_p_surv, hub_bucket, hub_risk


def bucket_layered_forward_td_dijkstra(
    lifted: LiftedCorridorGraph,
    d_td: TimeDependentTravelTimes,
    start_node: int,
    depart_t_s: int,
    shelters: Sequence[int],
    hazard_states: Mapping[int, EdgeHazardState],
    *,
    cfg: CorridorLiftConfig = CorridorLiftConfig(),
    B_tilde: Sequence[int] | None = None,
    V_tilde: Sequence[int] | None = None,
    back_g_tilde: Sequence[int] | None = None,
    blocked_mask: np.ndarray | None = None,
    max_risk_bucket: int | None = None,
) -> BucketForwardSearchResult:
    """Exact Bucket-Layered FIFO TD-Dijkstra on `G_lift` with O(1) dominance pruning.

    Pops `(t, b, u_lift)` in lexicographically non-decreasing `(t, b)` order.
    Because `d_td` is FIFO and portal/edge risks are non-negative, any state popped
    with `b >= best_settled_bucket[u_lift]` is strictly Pareto-dominated by an
    already-settled earlier-or-equal-time, lower-or-equal-risk state at `u_lift`,
    yielding exact O(1) dominance pruning across all `B <= 10` risk buckets.
    """
    t0 = time.perf_counter()
    g = lifted.base_graph
    H = g.H
    N = g.n_nodes
    E = g.n_edges
    B = cfg.n_risk_buckets
    b_lim = B - 1 if max_risk_bucket is None else min(B - 1, max(0, int(max_risk_bucket)))
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}

    if B_tilde is None or V_tilde is None:
        bt, vt = compute_buffered_edge_deadlines(
            g, hazard_states, lag_bound_s=cfg.lag_bound_s, t_eval_s=float(depart_t_s),
            block_threshold=cfg.block_threshold,
        )
        B_use = bt if B_tilde is None else list(B_tilde)
        V_use = vt if V_tilde is None else list(V_tilde)
    else:
        B_use = list(B_tilde)
        V_use = list(V_tilde)

    corr_bucket, corr_risk, _, hub_bucket, hub_risk = compute_lifted_risk_buckets(
        lifted, hazard_states, cfg=cfg
    )

    if depart_t_s < 0 or depart_t_s > H or depart_t_s >= V_use[start_node]:
        return BucketForwardSearchResult(
            start_node=int(start_node),
            depart_t_s=int(depart_t_s),
            n_risk_buckets=B,
            pareto_routes=[],
            best_safe_route=None,
            states_settled=0,
            states_pruned_dominance=0,
            wall_s=round(time.perf_counter() - t0, 6),
        )

    N_lift = lifted.n_lift_nodes
    total_states = N_lift * B
    best_t = [INF_TIME] * total_states
    par_u = [-1] * total_states
    par_b = [-1] * total_states
    par_le = [-1] * total_states
    best_settled_bucket = [B] * N_lift

    best_t[start_node * B] = int(depart_t_s)
    pq: list[tuple[int, int, int]] = [(int(depart_t_s), 0, int(start_node))]

    out_adj = lifted.out_adj
    lift_phys = lifted.lift_phys
    lift_kind = lifted.lift_kind
    lift_cidx = lifted.lift_cidx
    head_base = g.head
    A = g.A
    has_any_A = any(bool(A[e]) for e in range(E))
    arr_fn = d_td.arrival_time
    heappop = heapq.heappop
    heappush = heapq.heappush

    states_settled = 0
    states_pruned = 0
    best_shelter_bucket = B
    shelter_hits: list[tuple[int, int, int]] = []

    while pq:
        t, b, u = heappop(pq)
        if b >= best_settled_bucket[u]:
            states_pruned += 1
            continue
        idx_u = u * B + b
        if t > best_t[idx_u]:
            continue
        best_settled_bucket[u] = b
        states_settled += 1

        if u < N and u in sh_set:
            if b < best_shelter_bucket:
                best_shelter_bucket = b
                shelter_hits.append((t, b, u))
                if b == 0:
                    # Globally optimal (earliest possible time AND zero risk bucket)
                    break
            continue

        for le, v, phys_e, kind, cidx in out_adj[u]:
            if kind == KIND_CORR_ENTRY:
                nb = b + corr_bucket[cidx]
                if nb > b_lim or nb >= best_settled_bucket[v]:
                    continue
                arr = t
            elif kind == KIND_CORR_EXIT:
                nb = b
                if nb >= best_settled_bucket[v]:
                    continue
                arr = t
            else:
                if blocked_mask is not None and blocked_mask[phys_e]:
                    continue
                if t >= B_use[phys_e]:
                    continue
                if back_g_tilde is not None and back_g_tilde[phys_e] < 0:
                    continue
                nb = b if kind == KIND_CORR_INTERNAL else (b + hub_bucket[phys_e])
                if nb > b_lim or nb >= best_settled_bucket[v]:
                    continue
                arr = arr_fn(phys_e, t)
                hv = head_base[phys_e]
                if arr > H or arr >= V_use[hv]:
                    continue
                if back_g_tilde is not None and arr > back_g_tilde[phys_e]:
                    continue
                if hv in sh_set and has_any_A:
                    if not (A[phys_e] and contains_iv(A[phys_e], arr)):
                        continue
            idx_v = v * B + nb
            if arr < best_t[idx_v]:
                best_t[idx_v] = arr
                par_u[idx_v] = u
                par_b[idx_v] = b
                par_le[idx_v] = le
                heappush(pq, (arr, nb, v))

    pareto_routes: list[LiftedParetoRoute] = []
    for arr_t, b_sh, sh_u in shelter_hits:
        edges_rev: list[int] = []
        corrs_entered: list[int] = []
        seen_cidx: set[int] = set()
        exact_r = 0.0
        cu, cb = sh_u, b_sh
        while True:
            idx_c = cu * B + cb
            le = par_le[idx_c]
            if le < 0:
                break
            pe = lift_phys[le]
            kd = lift_kind[le]
            ci = lift_cidx[le]
            if pe >= 0:
                edges_rev.append(pe)
                if kd == KIND_HUB:
                    exact_r += hub_risk[pe]
            elif kd == KIND_CORR_ENTRY:
                corrs_entered.append(lifted.corridor_id_by_idx[ci])
                if ci not in seen_cidx:
                    seen_cidx.add(ci)
                    exact_r += corr_risk[ci]
            nu = par_u[idx_c]
            nb = par_b[idx_c]
            cu, cb = nu, nb
        edges_rev.reverse()
        corrs_entered.reverse()
        pareto_routes.append(
            LiftedParetoRoute(
                shelter_node=int(sh_u),
                arrival_time_s=int(arr_t),
                risk_bucket=int(b_sh),
                exact_corridor_risk=round(exact_r, 6),
                implied_survival_prob=round(math.exp(-exact_r), 6),
                path_edges=tuple(edges_rev),
                corridors_entered=tuple(corrs_entered),
            )
        )

    # Select lowest-risk (then earliest-arrival) Pareto-optimal safe route
    best_safe = (
        min(pareto_routes, key=lambda r: (r.risk_bucket, r.exact_corridor_risk, r.arrival_time_s))
        if pareto_routes
        else None
    )

    return BucketForwardSearchResult(
        start_node=int(start_node),
        depart_t_s=int(depart_t_s),
        n_risk_buckets=B,
        pareto_routes=pareto_routes,
        best_safe_route=best_safe,
        states_settled=states_settled,
        states_pruned_dominance=states_pruned,
        wall_s=round(time.perf_counter() - t0, 6),
    )


def bucket_layered_backward_leave_by(
    lifted: LiftedCorridorGraph,
    shelters: Sequence[int],
    d_td: TimeDependentTravelTimes,
    hazard_states: Mapping[int, EdgeHazardState],
    *,
    cfg: CorridorLiftConfig = CorridorLiftConfig(),
    B_tilde: Sequence[int] | None = None,
    V_tilde: Sequence[int] | None = None,
    t_eval_s: float = 0.0,
    min_dep_cutoff_s: int = 0,
) -> BucketBackwardLeaveByResult:
    """Multi-source exact FIFO backward leave-by across all `B <= 10` risk buckets on `G_lift`.

    Pops `(-L, b, v_lift)` in descending `L` (ascending `b` tie-break) with exact O(1)
    dominance pruning `b >= best_settled_bucket[v_lift]`, computing the Pareto frontier
    of `(leave_by_s, risk_bucket)` for EVERY node in ONE pass.
    """
    t0 = time.perf_counter()
    g = lifted.base_graph
    H = g.H
    N = g.n_nodes
    E = g.n_edges
    B = cfg.n_risk_buckets
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}

    if B_tilde is None or V_tilde is None:
        bt, vt = compute_buffered_edge_deadlines(
            g, hazard_states, lag_bound_s=cfg.lag_bound_s, t_eval_s=t_eval_s,
            block_threshold=cfg.block_threshold,
        )
        B_use = bt if B_tilde is None else list(B_tilde)
        V_use = vt if V_tilde is None else list(V_tilde)
    else:
        B_use = list(B_tilde)
        V_use = list(V_tilde)

    corr_bucket, _, _, hub_bucket, _ = compute_lifted_risk_buckets(
        lifted, hazard_states, cfg=cfg
    )

    N_lift = lifted.n_lift_nodes
    best_L = [-1] * (N_lift * B)
    best_settled_bucket = [B] * N_lift
    pq: list[tuple[int, int, int]] = []

    for s in sh_set:
        hi = H
        if V_use[s] < INF_TIME:
            hi = min(hi, V_use[s] - 1)
        if hi >= min_dep_cutoff_s:
            best_L[s * B] = hi
            heapq.heappush(pq, (-hi, 0, s))

    inc_adj = lifted.inc_adj
    tail_base = g.tail
    head_base = g.head
    A = g.A
    has_any_A = any(bool(A[e]) for e in range(E))
    latest_dep = d_td.latest_dep_for_arrival
    heappop = heapq.heappop
    heappush = heapq.heappush

    node_pareto: list[list[tuple[int, int]]] = [[] for _ in range(N)]
    node_max_lb = [-1] * N
    states_settled = 0
    states_pruned = 0

    while pq:
        neg_L, b, v = heappop(pq)
        lv = -neg_L
        if b >= best_settled_bucket[v]:
            states_pruned += 1
            continue
        if lv < best_L[v * B + b]:
            continue
        if lv < min_dep_cutoff_s:
            break
        best_settled_bucket[v] = b
        states_settled += 1

        if v < N:
            node_pareto[v].append((lv, b))
            if lv > node_max_lb[v]:
                node_max_lb[v] = lv

        for _, u, phys_e, kind, cidx in inc_adj[v]:
            if kind == KIND_CORR_EXIT:
                nb = b
                if nb >= best_settled_bucket[u]:
                    continue
                dep = lv
            elif kind == KIND_CORR_ENTRY:
                nb = b + corr_bucket[cidx]
                if nb >= B or nb >= best_settled_bucket[u]:
                    continue
                dep = lv
            else:
                hv = head_base[phys_e]
                arr_cap = lv
                if hv in sh_set and has_any_A:
                    if not A[phys_e]:
                        continue
                    a_hi = A[phys_e][-1][1]
                    if a_hi < arr_cap:
                        arr_cap = a_hi
                if arr_cap < min_dep_cutoff_s:
                    continue
                nb = b if kind == KIND_CORR_INTERNAL else (b + hub_bucket[phys_e])
                if nb >= B or nb >= best_settled_bucket[u]:
                    continue
                dep = latest_dep(phys_e, arr_cap)
                if dep < min_dep_cutoff_s:
                    continue
                be_lim = B_use[phys_e] - 1
                if be_lim < dep:
                    dep = be_lim
                if dep < min_dep_cutoff_s:
                    continue
                tu = tail_base[phys_e]
                vt_u = V_use[tu]
                if vt_u < INF_TIME and vt_u - 1 < dep:
                    dep = vt_u - 1
                if dep < min_dep_cutoff_s:
                    continue
            idx_u = u * B + nb
            if dep > best_L[idx_u]:
                best_L[idx_u] = dep
                heappush(pq, (-dep, nb, u))

    return BucketBackwardLeaveByResult(
        n_risk_buckets=B,
        node_pareto_leave_by=node_pareto,
        node_max_leave_by=node_max_lb,
        states_settled=states_settled,
        states_pruned_dominance=states_pruned,
        wall_s=round(time.perf_counter() - t0, 6),
    )


def bucket_layered_reverse_routing_tree(
    lifted: LiftedCorridorGraph,
    shelters: Sequence[int],
    edge_time_s: Sequence[float] | np.ndarray,
    hazard_states: Mapping[int, EdgeHazardState],
    *,
    cfg: CorridorLiftConfig = CorridorLiftConfig(),
    blocked_mask: Sequence[bool] | np.ndarray | None = None,
    origins: Sequence[int] | None = None,
) -> BucketReverseRoutingResult:
    """Single-pass county-scale multi-source reverse Bucket-Layered Dijkstra on `G_lift`.

    Computes non-dominated `(travel_time_s, risk_bucket)` shelter paths for ALL origins
    simultaneously in one pass with O(1) dominance pruning (`best_settled_bucket`).
    Designed for sub-second single-core execution on Uiseong (43,826 edges) and Camp Fire.
    """
    t0 = time.perf_counter()
    g = lifted.base_graph
    N = g.n_nodes
    B = cfg.n_risk_buckets
    N_lift = lifted.n_lift_nodes
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}

    corr_bucket, corr_risk, _, hub_bucket, _ = compute_lifted_risk_buckets(
        lifted, hazard_states, cfg=cfg
    )

    inf = math.inf
    total_states = N_lift * B
    best_cost = [inf] * total_states
    next_le = [-1] * total_states
    next_b = [-1] * total_states
    best_settled_bucket = [B] * N_lift

    pq: list[tuple[float, int, int]] = []
    for s in sh_set:
        best_cost[s * B] = 0.0
        heapq.heappush(pq, (0.0, 0, s))

    inc_adj = lifted.inc_adj
    blk = blocked_mask
    et = edge_time_s
    heappop = heapq.heappop
    heappush = heapq.heappush

    states_settled = 0
    states_pruned = 0

    while pq:
        c_v, b, v = heappop(pq)
        if b >= best_settled_bucket[v]:
            states_pruned += 1
            continue
        if c_v > best_cost[v * B + b] + 1.0e-12:
            continue
        best_settled_bucket[v] = b
        states_settled += 1

        for le, u, phys_e, kind, cidx in inc_adj[v]:
            if kind == KIND_CORR_EXIT:
                nb = b
                if nb >= best_settled_bucket[u]:
                    continue
                nc = c_v
            elif kind == KIND_CORR_ENTRY:
                nb = b + corr_bucket[cidx]
                if nb >= B or nb >= best_settled_bucket[u]:
                    continue
                nc = c_v
            else:
                if blk is not None and blk[phys_e]:
                    continue
                nb = b if kind == KIND_CORR_INTERNAL else (b + hub_bucket[phys_e])
                if nb >= B or nb >= best_settled_bucket[u]:
                    continue
                w_e = float(et[phys_e])
                if not math.isfinite(w_e):
                    continue
                nc = c_v + w_e
            idx_u = u * B + nb
            if nc < best_cost[idx_u]:
                best_cost[idx_u] = nc
                next_le[idx_u] = le
                next_b[idx_u] = b
                heappush(pq, (nc, nb, u))

    # Pick optimal composite route (travel_time + lambda_risk_s * bucket_risk) per requested origin
    risk_step = cfg.max_cumulative_risk / float(B - 1)
    lam = cfg.lambda_risk_s
    node_best: dict[int, tuple[float, int, float]] = {}
    check_nodes = range(N) if origins is None else origins
    for u in check_nodes:
        if not (0 <= u < N):
            continue
        base_idx = u * B
        best_obj = inf
        best_pair: tuple[float, int, float] | None = None
        for b in range(B):
            tc = best_cost[base_idx + b]
            if tc < inf:
                obj = tc + lam * (b * risk_step)
                if obj < best_obj:
                    best_obj = obj
                    best_pair = (obj, b, tc)
        if best_pair is not None:
            node_best[int(u)] = best_pair

    return BucketReverseRoutingResult(
        n_risk_buckets=B,
        n_lift_nodes=N_lift,
        n_lift_edges=lifted.n_lift_edges,
        best_cost=best_cost,
        next_lift_edge=next_le,
        next_bucket=next_b,
        node_best_route_cost=node_best,
        states_settled=states_settled,
        states_pruned_dominance=states_pruned,
        wall_s=round(time.perf_counter() - t0, 6),
    )


def trace_lifted_reverse_route(
    lifted: LiftedCorridorGraph,
    res: BucketReverseRoutingResult,
    start_node: int,
    bucket: int,
    shelters: Sequence[int],
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Reconstruct physical `(path_edges, corridors_entered)` from a reverse routing result."""
    sh_set = set(int(s) for s in shelters)
    B = res.n_risk_buckets
    cu = int(start_node)
    cb = int(bucket)
    if cu in sh_set or cb < 0 or cb >= B:
        return (), ()

    edges_out: list[int] = []
    corrs_out: list[int] = []
    seen: set[tuple[int, int]] = set()
    lift_head = lifted.lift_head
    lift_phys = lifted.lift_phys
    lift_kind = lifted.lift_kind
    lift_cidx = lifted.lift_cidx

    while not (cu < lifted.n_base_nodes and cu in sh_set):
        state = (cu, cb)
        if state in seen:
            return (), ()
        seen.add(state)
        idx = cu * B + cb
        le = res.next_lift_edge[idx]
        if le < 0:
            return (), ()
        pe = lift_phys[le]
        kd = lift_kind[le]
        if pe >= 0:
            edges_out.append(pe)
        elif kd == KIND_CORR_ENTRY:
            corrs_out.append(lifted.corridor_id_by_idx[lift_cidx[le]])
        cb = res.next_bucket[idx]
        cu = lift_head[le]

    return tuple(edges_out), tuple(corrs_out)


# ---------------------------------------------------------------------------
# 4. Common-Cause Corridor Cut Stranding Detection & Rescue Dispatch Trigger
# ---------------------------------------------------------------------------

def detect_corridor_cut_stranding(
    lifted: LiftedCorridorGraph,
    origins: Sequence[int],
    shelters: Sequence[int],
    hazard_states: Mapping[int, EdgeHazardState],
    d_td_civ: TimeDependentTravelTimes,
    *,
    epoch_t_s: int = 0,
    cfg: CorridorLiftConfig = CorridorLiftConfig(),
    B_tilde_civ: Sequence[int] | None = None,
    V_tilde_civ: Sequence[int] | None = None,
    d_td_van: TimeDependentTravelTimes | None = None,
    B_tilde_van: Sequence[int] | None = None,
    V_tilde_van: Sequence[int] | None = None,
    tau_load_s: int = 600,
    corridor_group_map: Mapping[int, int] | None = None,
    common_cause_group_fail_prob: Mapping[int, float] | None = None,
) -> list[CutStrandingAlert]:
    """Detect origins exposed to common-cause corridor cut stranding and trigger rescue.

    Evaluates exact epoch-end buffered feasibility (`t_check = epoch_t_s + replan_interval_s`)
    on `G_lift`:
      1. If `L_tilde_civ(u) < epoch_end_s`: all corridors expired -> `stranding_prob = 1.0`.
      2. For each geographic exit corridor `c`, tests whether blocking `c` alone drops
         `L_tilde_civ^{(-c)}(u) < epoch_end_s` (a single-corridor cut). Even if origin `u`
         has multiple local feeder branches merging into `c`, true common-cause stranding
         is `>= 1 - P_surv(c)`, whereas naive independent-branch counting assumes `(1 - p)^k`.
      3. If `corridor_group_map` maps multiple corridors into a shared common-cause hazard
         group `g` (e.g., same downwind ridge / fire front), tests whether removing group `g`
         disconnects `u` -> common-cause group cut stranding.
      4. Triggers `trigger_rescue_dispatch = True` whenever
         `stranding_prob >= cfg.cut_stranding_prob_threshold`.
    """
    g = lifted.base_graph
    epoch_end_s = int(epoch_t_s) + max(0, int(cfg.replan_interval_s))
    if B_tilde_civ is None or V_tilde_civ is None:
        bt_c, vt_c = compute_buffered_edge_deadlines(
            g, hazard_states, lag_bound_s=cfg.lag_bound_s, t_eval_s=float(epoch_t_s),
            block_threshold=cfg.block_threshold,
        )
        B_c = bt_c if B_tilde_civ is None else list(B_tilde_civ)
        V_c = vt_c if V_tilde_civ is None else list(V_tilde_civ)
    else:
        B_c = list(B_tilde_civ)
        V_c = list(V_tilde_civ)

    _, _, corr_p_surv, _, _ = compute_lifted_risk_buckets(lifted, hazard_states, cfg=cfg)
    p_surv_by_cid = {
        lifted.corridor_id_by_idx[idx]: corr_p_surv[idx]
        for idx in range(lifted.n_corridors)
    }

    lb_full = backward_leave_by_buffered(
        g, shelters, d_td_civ, B_tilde=B_c, V_tilde=V_c, min_dep_cutoff_s=0
    )

    # Single-corridor cut tests: mask corridor `c` edges and check epoch-end feasibility
    lb_minus_corr: dict[int, list[int]] = {}
    for cidx, edges in enumerate(lifted.corridor_edges_grouped):
        cid = lifted.corridor_id_by_idx[cidx]
        B_mod = list(B_c)
        for e in edges:
            B_mod[e] = 0
        lb_m = backward_leave_by_buffered(
            g, shelters, d_td_civ, B_tilde=B_mod, V_tilde=V_c, min_dep_cutoff_s=epoch_end_s
        )
        lb_minus_corr[cid] = lb_m.node_leave_by

    # Optional common-cause hazard group cut tests
    group_to_cids: dict[int, list[int]] = defaultdict(list)
    if corridor_group_map is not None:
        for cid, gid in corridor_group_map.items():
            if cid in p_surv_by_cid:
                group_to_cids[int(gid)].append(int(cid))
    lb_minus_group: dict[int, list[int]] = {}
    for gid, cids in group_to_cids.items():
        B_mod = list(B_c)
        for cid in cids:
            cidx = lifted.corridor_idx_by_id[cid]
            for e in lifted.corridor_edges_grouped[cidx]:
                B_mod[e] = 0
        lb_g = backward_leave_by_buffered(
            g, shelters, d_td_civ, B_tilde=B_mod, V_tilde=V_c, min_dep_cutoff_s=epoch_end_s
        )
        lb_minus_group[gid] = lb_g.node_leave_by

    # Optional VAN rescue feasibility check
    lb_van_nodes: list[int] | None = None
    if d_td_van is not None and B_tilde_van is not None:
        V_v = list(V_c) if V_tilde_van is None else list(V_tilde_van)
        lb_van = backward_leave_by_buffered(
            g, shelters, d_td_van, B_tilde=B_tilde_van, V_tilde=V_v, min_dep_cutoff_s=0
        )
        lb_van_nodes = lb_van.node_leave_by

    # Exact per-corridor reachability: which origins can escape via corridor `c` at `epoch_end_s`
    # Seed backward from edges in `c` using their full-graph safe arrival deadlines `lb_full.edge_leave_by_arr`
    corr_reach_origs: dict[int, set[int]] = {}
    for cidx, edges in enumerate(lifted.corridor_edges_grouped):
        cid = lifted.corridor_id_by_idx[cidx]
        if p_surv_by_cid[cid] < cfg.block_threshold:
            corr_reach_origs[cid] = set()
            continue
        best_c = [-1] * g.n_edges
        pq_c: list[tuple[int, int]] = []
        for e in edges:
            ge = lb_full.edge_leave_by_arr[e]
            if ge >= epoch_end_s:
                best_c[e] = ge
                heapq.heappush(pq_c, (-ge, e))
        while pq_c:
            neg_ge, e = heapq.heappop(pq_c)
            ge = -neg_ge
            if ge < best_c[e] or ge < epoch_end_s:
                continue
            dep = d_td_civ.latest_dep_for_arrival(e, ge)
            dep = min(dep, B_c[e] - 1)
            tu = g.tail[e]
            if V_c[tu] < INF_TIME:
                dep = min(dep, V_c[tu] - 1)
            if dep < epoch_end_s:
                continue
            for p in g.pred_edges[e]:
                if dep > best_c[p]:
                    best_c[p] = dep
                    heapq.heappush(pq_c, (-dep, p))
        reach_u: set[int] = set()
        for u in origins:
            if not (0 <= int(u) < g.n_nodes):
                continue
            for j in g.out[u]:
                if best_c[j] >= epoch_end_s:
                    dl = min(d_td_civ.latest_dep_for_arrival(j, best_c[j]), B_c[j] - 1)
                    if V_c[u] < INF_TIME:
                        dl = min(dl, V_c[u] - 1)
                    if dl >= epoch_end_s:
                        reach_u.add(int(u))
                        break
        corr_reach_origs[cid] = reach_u

    alerts: list[CutStrandingAlert] = []
    for u in sorted({int(o) for o in origins if 0 <= int(o) < g.n_nodes}):
        lb_u = lb_full.node_leave_by[u]
        n_open_local_branches = 0
        for j in g.out[u]:
            gj = lb_full.edge_leave_by_arr[j]
            if gj >= 0 and B_c[j] > epoch_end_s:
                dl = min(d_td_civ.latest_dep_for_arrival(j, gj), B_c[j] - 1)
                if V_c[u] < INF_TIME:
                    dl = min(dl, V_c[u] - 1)
                if dl >= epoch_end_s:
                    n_open_local_branches += 1

        if lb_u < epoch_end_s:
            van_ok = (
                None
                if lb_van_nodes is None
                else bool(lb_van_nodes[u] >= int(epoch_t_s) + int(tau_load_s))
            )
            alerts.append(
                CutStrandingAlert(
                    origin_node=u,
                    stranding_prob=1.0,
                    naive_independent_stranding_prob=1.0,
                    feasible_corridor_ids=(),
                    cut_corridor_ids=(),
                    common_cause_group_cut=None,
                    civ_leave_by_s=int(lb_u),
                    epoch_end_s=epoch_end_s,
                    trigger_rescue_dispatch=True,
                    rescue_feasible_van=van_ok,
                    requires_human_review=True,
                    reason="all_corridors_expired_before_epoch_end",
                )
            )
            continue

        cut_cids = tuple(
            sorted(cid for cid, lbm in lb_minus_corr.items() if lbm[u] < epoch_end_s)
        )
        group_cuts = [
            gid for gid, lbg in lb_minus_group.items() if lbg[u] < epoch_end_s
        ]

        # Feasible corridors actually reachable from `u` at `epoch_end_s`
        feas_cids = tuple(
            sorted(cid for cid, rset in corr_reach_origs.items() if u in rset)
        )

        if cut_cids:
            # Every safe path from `u` must traverse every corridor in `cut_cids`
            p_all_cuts_survive = 1.0
            for cid in cut_cids:
                p_all_cuts_survive *= max(0.0, min(1.0, p_surv_by_cid[cid]))
            p_strand = round(1.0 - p_all_cuts_survive, 6)
            # Naive independent local-branch estimate mistakes `k` local branches for independent exits
            min_p_cut = min(p_surv_by_cid[cid] for cid in cut_cids)
            naive_p = round((1.0 - min_p_cut) ** max(1, n_open_local_branches), 6)
            reason = "single_corridor_cut_stranding"
            cc_grp = None
        elif group_cuts:
            best_g = None
            best_ps = 0.0
            for gid in group_cuts:
                cids = group_to_cids[gid]
                indep_fail = 1.0
                for cid in cids:
                    indep_fail *= 1.0 - max(0.0, min(1.0, p_surv_by_cid[cid]))
                q_cc = (
                    float(common_cause_group_fail_prob.get(gid, 0.0))
                    if common_cause_group_fail_prob is not None
                    else cfg.common_cause_beta * max(1.0 - p_surv_by_cid[cid] for cid in cids)
                )
                ps_g = max(indep_fail, q_cc)
                if ps_g > best_ps:
                    best_ps = ps_g
                    best_g = gid
            p_strand = round(best_ps, 6)
            indep_prod = 1.0
            for cid in group_to_cids[best_g]:  # type: ignore[index]
                indep_prod *= 1.0 - max(0.0, min(1.0, p_surv_by_cid[cid]))
            naive_p = round(indep_prod, 6)
            cc_grp = best_g
            reason = "common_cause_group_cut_stranding"
        else:
            indep_prod = 1.0
            max_single_fail = 0.0
            for cid in feas_cids:
                q_c = 1.0 - max(0.0, min(1.0, p_surv_by_cid[cid]))
                indep_prod *= q_c
                if q_c > max_single_fail:
                    max_single_fail = q_c
            p_strand = round(max(indep_prod, cfg.common_cause_beta * max_single_fail), 6)
            naive_p = round(indep_prod, 6)
            cc_grp = None
            reason = "multi_corridor_redundant"

        trig = bool(p_strand >= cfg.cut_stranding_prob_threshold - 1.0e-9)
        van_ok = (
            None
            if lb_van_nodes is None
            else bool(lb_van_nodes[u] >= int(epoch_t_s) + int(tau_load_s))
        )
        alerts.append(
            CutStrandingAlert(
                origin_node=u,
                stranding_prob=p_strand,
                naive_independent_stranding_prob=naive_p,
                feasible_corridor_ids=feas_cids,
                cut_corridor_ids=cut_cids,
                common_cause_group_cut=cc_grp,
                civ_leave_by_s=int(lb_u),
                epoch_end_s=epoch_end_s,
                trigger_rescue_dispatch=trig,
                rescue_feasible_van=van_ok,
                requires_human_review=trig,
                reason=reason,
            )
        )

    return alerts


# ---------------------------------------------------------------------------
# 5. Operator-Level Lag Buffering Adapter for `EdgeHazardState` Streams
# ---------------------------------------------------------------------------

def apply_operator_lag_buffer_to_stream(
    hazard_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    lag_bound_s: float,
) -> dict[float, dict[int, EdgeHazardState]]:
    """Apply operator-level safety buffer `T_tilde_e = max(0, T_hat_e - lag_bound_s)`
    to `t_block_est_s` across an `EdgeHazardState` stream without altering Layer 1/2.

    Prevents Stage A corridor open-duration inflation under lagging arrival forecasts
    while strictly preserving `CIV <= VAN <= ENG` monotonicity and causality.
    """
    lag = max(0.0, float(lag_bound_s))
    if lag <= 0.0:
        return {float(t): dict(m) for t, m in hazard_stream.items()}
    out: dict[float, dict[int, EdgeHazardState]] = {}
    for t, st_map in hazard_stream.items():
        t_f = float(t)
        tick_out: dict[int, EdgeHazardState] = {}
        for e, st in st_map.items():
            if st.t_block_est_s is not None and math.isfinite(st.t_block_est_s):
                tb_buf = max(0.0, float(st.t_block_est_s) - lag)
                tick_out[e] = dataclasses.replace(st, t_block_est_s=tb_buf)
            else:
                tick_out[e] = st
        out[t_f] = tick_out
    return out


# ---------------------------------------------------------------------------
# 6. Partial-Compliance Dynamic CTM Simulator (Fraction p S4 + (1-p) S1)
# ---------------------------------------------------------------------------

def run_partial_compliance_simulation(
    graph: DynamicGraph,
    origin_pop: Mapping[int, float],
    shelters: Sequence[int],
    hazard_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    *,
    compliance_frac: float,
    adapter_name: str = "fixed_stream",
    corridors: Sequence[ExitCorridor] | None = None,
    shared_ctm: SharedDynamicCTMNetwork | None = None,
    origin_fire_s: Mapping[int, int] | None = None,
    cfg: RouterConfig = RouterConfig(),
    core_origins: Sequence[int] | None = None,
) -> StrategySimulationResult:
    """Simulate imperfect driver compliance on an identical hydrodynamic CTM mesh.

    Fraction `p = compliance_frac in [0, 1]` of every origin's civilian vehicles
    follows dynamic `S4` guidance while `(1 - p)` follows unguided static shortest-path
    routing (`S1`). Both populations interact physically inside the same CTM cells,
    sharing queue spillback and merge bottlenecks with exact mass conservation (`< 1e-12`)
    and strict FIFO (`0` violations).
    """
    t0_sim = time.perf_counter()
    p = float(compliance_frac)
    if not (0.0 <= p <= 1.0):
        raise ValueError(f"compliance_frac must be in [0, 1], got {p}")

    H = graph.H
    dt = cfg.dt_s
    knot_step = cfg.knot_step_s
    upd_step = cfg.update_interval_s
    n_steps = max(1, H // dt)
    n_knots = (H + knot_step - 1) // knot_step + 1

    sh_list = sorted({int(s) for s in shelters if 0 <= int(s) < graph.n_nodes})
    sh_set = set(sh_list)
    origin_veh = {
        int(v): max(1.0, float(pop) / float(cfg.occupancy))
        for v, pop in origin_pop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }

    if corridors is None:
        corridors = enumerate_exit_corridors(
            graph, list(origin_veh.keys()), sh_list,
            max_corridors=cfg.max_corridors, core_origins=core_origins,
        )
    if shared_ctm is None:
        shared_ctm = build_shared_dynamic_ctm_network(
            graph, origin_veh, sh_list, corridors, dt_s=dt, target_cell_len_m=cfg.target_cell_len_m
        )

    n_cells = len(shared_ctm.cells)
    label = f"S4_p{int(round(p * 100)):03d}"
    if n_cells == 0:
        empty_td = TimeDependentTravelTimes(D_base=list(graph.D), H=H, step_s=knot_step, profiles={})
        return StrategySimulationResult(
            strategy=label, adapter_name=adapter_name,
            total_demand_vehicles=0.0, total_injected_vehicles=0.0, total_arrived_vehicles=0.0,
            arrival_rate=1.0, total_remaining_vehicles=0.0,
            fire_stranded_in_cells_vehicles=0.0, origin_buf_stranded_vehicles=0.0,
            total_simulated_entrapped_vehicles=0.0, uninjected_burned_demand_vehicles=0.0,
            hazard_exposure_veh_s=0.0, high_risk_exposure_veh_s=0.0,
            peak_network_queue_vehicles=0.0, peak_queue_time_s=0,
            mean_peak_multiplier_loaded=1.0, max_travel_time_multiplier=1.0,
            spillback_junction_steps=0, spillback_cells_count=0,
            corridor_entropy_bits=0.0, corridor_flow_shares={},
            route_switches_total=0, mean_switches_per_cohort=0.0,
            last_exit_protection_activations=0, false_last_exit_lockouts=0,
            human_review_ticks=0, gate_pass_ticks=0, gate_fail_ticks=0,
            reservation_releases=0, min_clearance_prob_when_reserved=None,
            fallback_contraflow_active_ticks=0, fallback_thermal_emg_active_ticks=0,
            max_mass_conservation_rel_err=0.0, fifo_violations_civ=0, fifo_violations_van=0,
            monotonicity_violations=0, routing_update_median_s=0.0, routing_update_p95_s=0.0,
            routing_update_max_s=0.0, sim_wall_s=0.0, d_td_civ=empty_td, d_td_van=empty_td,
        )

    use_s4 = p > 1.0e-12
    use_s1 = (1.0 - p) > 1.0e-12

    router_s4 = (
        DynamicEvacuationRouter(
            graph, origin_veh, sh_list, strategy="S4", corridors=corridors,
            cfg=cfg, allowed_edges=shared_ctm.allowed_edges, core_origins=core_origins,
        )
        if use_s4
        else None
    )
    router_s1 = (
        DynamicEvacuationRouter(
            graph, origin_veh, sh_list, strategy="S1", corridors=corridors,
            cfg=cfg, allowed_edges=shared_ctm.allowed_edges, core_origins=core_origins,
        )
        if use_s1
        else None
    )

    # Unified cohort list: tagged ("S4", o, k) with share p*share and ("S1", o, k) with share (1-p)*share
    cohort_keys: list[tuple[str, int, int]] = []
    cohort_shares: list[float] = []
    if router_s4 is not None:
        for ck in sorted(router_s4.cohorts.keys()):
            cohort_keys.append(("S4", ck[0], ck[1]))
            cohort_shares.append(p * router_s4.cohorts[ck].demand_share)
    if router_s1 is not None:
        for ck in sorted(router_s1.cohorts.keys()):
            cohort_keys.append(("S1", ck[0], ck[1]))
            cohort_shares.append((1.0 - p) * router_s1.cohorts[ck].demand_share)

    n_cohorts = len(cohort_keys)
    cohort_idx_map = {ck: i for i, ck in enumerate(cohort_keys)}
    cohort_origin = np.array([ck[1] for ck in cohort_keys], dtype=np.int64)
    cohort_total_dem = np.array(
        [origin_veh[ck[1]] * cohort_shares[i] for i, ck in enumerate(cohort_keys)], dtype=float
    )
    cohort_fire = np.array(
        [
            int(origin_fire_s[ck[1]])
            if (origin_fire_s is not None and ck[1] in origin_fire_s and origin_fire_s[ck[1]] is not None)
            else (graph.VBlock[ck[1]][0][0] if graph.VBlock[ck[1]] else INF_TIME)
            for ck in cohort_keys
        ],
        dtype=np.int64,
    )

    stream_ts = sorted(float(t) for t in hazard_stream.keys())
    if not stream_ts:
        raise ValueError("hazard_stream must contain at least one timestamp")

    def _hazard_at(t_s: float) -> Mapping[int, EdgeHazardState]:
        best_t = stream_ts[0]
        for ts in stream_ts:
            if ts <= t_s + 1.0e-6:
                best_t = ts
            else:
                break
        return hazard_stream[best_t]

    L_eff = np.array([c.eff_length_m for c in shared_ctm.cells], dtype=float)
    vf = np.array([c.v_free_ms for c in shared_ctm.cells], dtype=float)
    wb = np.array([c.w_back_ms for c in shared_ctm.cells], dtype=float)
    q_base = np.array([c.q_cap_vps * dt for c in shared_ctm.cells], dtype=float)
    n_jam_phys = np.array([c.n_jam for c in shared_ctm.cells], dtype=float)
    alpha_send = np.minimum(1.0, vf * float(dt) / L_eff)
    wave_recv = np.minimum(1.0, wb * float(dt) / L_eff)
    fire_block = np.array([c.fire_block_s for c in shared_ctm.cells], dtype=np.int64)
    is_sink = np.array([c.is_sink for c in shared_ctm.cells], dtype=bool)
    sink_idx = np.where(is_sink)[0]
    rho_c = WAVE_RATIO_W_OVER_VF / (1.0 + WAVE_RATIO_W_OVER_VF)

    # Seed default entry cells identically across all compliance fractions
    base_disallowed = np.ones(graph.n_edges, dtype=bool)
    for e in shared_ctm.allowed_edges:
        base_disallowed[e] = False
    _, _nxt_seed = _reverse_multi_source_dijkstra(
        graph, sh_list, np.maximum(1.0, np.asarray(graph.D, dtype=float)), base_disallowed
    )
    cohort_entry_cell = np.full(n_cohorts, -1, dtype=np.int64)
    for ci_s, ck_s in enumerate(cohort_keys):
        p_s = _trace_path(graph, ck_s[1], _nxt_seed, sh_set)
        if p_s and p_s[0] in shared_ctm.edge_to_cell:
            cohort_entry_cell[ci_s] = int(shared_ctm.edge_to_cell[p_s[0]])

    cohort_buf = np.zeros(n_cohorts, dtype=float)
    dep_w = _scurve_departure_weights(n_steps, dt, t_mob_s=cfg.mobilization_horizon_s)
    cum_w_remaining = np.ones(n_steps + 1, dtype=float)
    if n_steps > 0:
        cum_w_remaining[:-1] = np.maximum(0.0, 1.0 - np.cumsum(np.concatenate([[0.0], dep_w[:-1]])))
        cum_w_remaining[-1] = 0.0

    n = np.zeros(n_cells, dtype=float)
    cur_adj_out: list[list[tuple[int, float]]] = [list(x) for x in shared_ctm.fallback_adj_out]
    cell_speed_civ = np.ones(n_cells, dtype=float)
    cell_p_civ = np.ones(n_cells, dtype=float)
    edge_mult_live = np.ones(graph.n_edges, dtype=float)

    knot_mult_civ = np.ones((n_cells, n_knots), dtype=float)
    knot_spd_civ = np.ones((n_cells, n_knots), dtype=float)
    knot_reserved_edges: list[frozenset[int]] = [frozenset() for _ in range(n_knots)]
    knot_contraflow_edges: list[frozenset[int]] = [frozenset() for _ in range(n_knots)]
    knot_thermal_emg_edges: list[frozenset[int]] = [frozenset() for _ in range(n_knots)]
    knot_spd_van_edges: list[dict[int, float]] = [{} for _ in range(n_knots)]

    knot_steps_per_sample = max(1, knot_step // dt)
    upd_steps_per_tick = max(1, upd_step // dt)
    cell_peak_rho = np.zeros(n_cells, dtype=float)
    cell_had_spillback = np.zeros(n_cells, dtype=bool)
    corridor_cum_injected_veh: dict[int, float] = defaultdict(float)

    cum_injected = 0.0
    cum_arrived = 0.0
    uninjected_burned = 0.0
    max_mass_err = 0.0
    spillback_junc_steps = 0
    peak_net_q = 0.0
    peak_q_t = 0
    hazard_exposure_veh_s = 0.0
    high_risk_exposure_veh_s = 0.0

    upd_walls: list[float] = []
    switches_total = 0
    last_exit_activations = 0
    false_lockouts_total = 0
    human_review_ticks = 0
    mono_viol_total = 0
    gate_pass_ticks = 0
    gate_fail_ticks = 0
    reservation_releases = 0
    min_clear_prob_reserved: float | None = None
    fb_contraflow_ticks = 0
    fb_thermal_ticks = 0
    gate_trace: list[dict[str, Any]] = []
    cur_gate_dec: EmergencyGateDecision | None = None

    edge_to_cell = shared_ctm.edge_to_cell
    cells = shared_ctm.cells
    ref_router = router_s4 if router_s4 is not None else router_s1
    assert ref_router is not None

    simple_u_arr = np.zeros(0, dtype=np.int64)
    simple_v_arr = np.zeros(0, dtype=np.int64)
    diverge_list: list[int] = []
    merge_list: list[int] = []
    merge_in_pairs: dict[int, list[tuple[int, float]]] = {}

    def _rebuild_junction_tables() -> None:
        nonlocal simple_u_arr, simple_v_arr, diverge_list, merge_list, merge_in_pairs
        adj_in_c: list[list[int]] = [[] for _ in range(n_cells)]
        for u in range(n_cells):
            if is_sink[u]:
                continue
            for v, frac in cur_adj_out[u]:
                if frac > 0.0:
                    adj_in_c[v].append(u)
        su_l: list[int] = []
        sv_l: list[int] = []
        comp_t: set[int] = set()
        div_s: set[int] = set()
        for u in range(n_cells):
            if is_sink[u]:
                continue
            outs = cur_adj_out[u]
            if len(outs) == 1:
                v = outs[0][0]
                if len(adj_in_c[v]) == 1:
                    su_l.append(u)
                    sv_l.append(v)
                else:
                    comp_t.add(v)
            elif len(outs) > 1:
                div_s.add(u)
                for v, _ in outs:
                    comp_t.add(v)
        simple_u_arr = np.array(su_l, dtype=np.int64)
        simple_v_arr = np.array(sv_l, dtype=np.int64)
        diverge_list = sorted(div_s)
        merge_list = sorted(comp_t)
        m_pairs: dict[int, list[tuple[int, float]]] = {}
        for v in merge_list:
            pairs: list[tuple[int, float]] = []
            for u in adj_in_c[v]:
                for nxt, frac in cur_adj_out[u]:
                    if nxt == v:
                        pairs.append((u, frac))
                        break
            m_pairs[v] = pairs
        merge_in_pairs = m_pairs

    def _compute_cell_mults() -> np.ndarray:
        rho = np.clip(n / np.maximum(n_jam_phys, 1.0e-9), 0.0, 1.0)
        mult_arr = np.ones(n_cells, dtype=float)
        cong = rho > rho_c
        if np.any(cong):
            denom = np.maximum(WAVE_RATIO_W_OVER_VF * (1.0 - rho[cong]), 1.0e-6)
            mult_arr[cong] = np.clip(rho[cong] / denom, 1.0, MAX_CTM_SLOWDOWN_MULT)
        return mult_arr

    for step_idx in range(n_steps):
        t_cur = step_idx * dt

        if step_idx % upd_steps_per_tick == 0:
            hz = _hazard_at(float(t_cur))
            for cid_c, cell_obj in enumerate(cells):
                pcs = [hz[e].p_passable_civ for e in cell_obj.edges if e in hz]
                spds = [hz[e].speed_factor for e in cell_obj.edges if e in hz]
                cell_p_civ[cid_c] = min(pcs) if pcs else 1.0
                cell_speed_civ[cid_c] = min(spds) if spds else 1.0

            cur_mults = _compute_cell_mults()
            edge_mult_live.fill(1.0)
            for e, cid_c in edge_to_cell.items():
                edge_mult_live[e] = float(cur_mults[cid_c])

            # Total remaining active civilian demand across BOTH compliant & non-compliant populations
            w_rem = float(cum_w_remaining[step_idx])
            open_now = t_cur < fire_block
            rem_orig_tot: dict[int, float] = defaultdict(float)
            for i_c in range(n_cohorts):
                o_n = int(cohort_origin[i_c])
                if t_cur < cohort_fire[i_c]:
                    ec_i = int(cohort_entry_cell[i_c])
                    buf_active = float(cohort_buf[i_c]) if (ec_i < 0 or open_now[ec_i]) else 0.0
                    rem_orig_tot[o_n] += buf_active + float(cohort_total_dem[i_c]) * w_rem
            in_net_active_veh = float(n[open_now].sum())
            if in_net_active_veh > 0.0 and rem_orig_tot:
                tot_o = sum(rem_orig_tot.values())
                if tot_o > 0.0:
                    scale_in = (tot_o + in_net_active_veh) / tot_o
                    for o_n in list(rem_orig_tot.keys()):
                        rem_orig_tot[o_n] *= scale_in
            elif in_net_active_veh > 0.0 and not rem_orig_tot and ref_router.origins:
                rem_orig_tot[ref_router.origins[0]] = in_net_active_veh

            rem_evac_s = max(600.0, float(cfg.evac_clearance_horizon_s - t_cur))
            combined_routes: dict[tuple[str, int, int], tuple[int, ...]] = {}
            wall_tick = 0.0

            if router_s4 is not None:
                upd_s4 = router_s4.compute_routing_update(
                    t_eval_s=float(t_cur),
                    hazard_states=hz,
                    live_ctm_mult=edge_mult_live,
                    remaining_origin_demand_veh=rem_orig_tot,
                    rem_evac_interval_s=rem_evac_s,
                )
                wall_tick += upd_s4.wall_s
                switches_total += upd_s4.switches_this_tick
                last_exit_activations += upd_s4.last_exit_protection_count
                false_lockouts_total += upd_s4.false_last_exit_lockouts
                mono_viol_total += upd_s4.monotonicity_violations
                if upd_s4.requires_human_review:
                    human_review_ticks += 1
                cur_gate_dec = upd_s4.gate_decision
                for ck, pe in upd_s4.cohort_routes.items():
                    combined_routes[("S4", ck[0], ck[1])] = pe

            if router_s1 is not None:
                upd_s1 = router_s1.compute_routing_update(
                    t_eval_s=float(t_cur),
                    hazard_states=hz,
                    live_ctm_mult=edge_mult_live,
                    remaining_origin_demand_veh=rem_orig_tot,
                    rem_evac_interval_s=rem_evac_s,
                )
                if router_s4 is None:
                    wall_tick += upd_s1.wall_s
                    mono_viol_total += upd_s1.monotonicity_violations
                for ck, pe in upd_s1.cohort_routes.items():
                    combined_routes[("S1", ck[0], ck[1])] = pe

            upd_walls.append(wall_tick)

            if cur_gate_dec is not None:
                if cur_gate_dec.gate_passed:
                    gate_pass_ticks += 1
                    cp = cur_gate_dec.remaining_civ_clearance_prob
                    if min_clear_prob_reserved is None or cp < min_clear_prob_reserved:
                        min_clear_prob_reserved = cp
                else:
                    gate_fail_ticks += 1
                if cur_gate_dec.released_previous_reservation:
                    reservation_releases += 1
                if cur_gate_dec.contraflow_inbound_edges:
                    fb_contraflow_ticks += 1
                if cur_gate_dec.thermal_emergency_only_edges:
                    fb_thermal_ticks += 1

            # Blend compliant (S4) and non-compliant (S1) diverge turn fractions in CTM
            turn_w: list[dict[int, float]] = [{} for _ in range(n_cells)]
            for ck_full, path_e in combined_routes.items():
                ci = cohort_idx_map[ck_full]
                if not path_e:
                    continue
                cell_seq: list[int] = []
                for e in path_e:
                    cc = edge_to_cell.get(e)
                    if cc is not None and (not cell_seq or cell_seq[-1] != cc):
                        cell_seq.append(cc)
                if not cell_seq:
                    continue
                cohort_entry_cell[ci] = cell_seq[0]
                wt = max(0.001, float(cohort_buf[ci]) + float(cohort_total_dem[ci]) * w_rem)
                for j in range(len(cell_seq) - 1):
                    c_a = cell_seq[j]
                    c_b = cell_seq[j + 1]
                    if is_sink[c_a]:
                        break
                    if cells[c_b].end_node == cells[c_a].start_node:
                        continue
                    turn_w[c_a][c_b] = turn_w[c_a].get(c_b, 0.0) + wt

            for c_a in range(n_cells):
                if is_sink[c_a]:
                    cur_adj_out[c_a] = []
                    continue
                tw = turn_w[c_a]
                if tw:
                    tot_w = sum(tw.values())
                    cur_adj_out[c_a] = [(c_b, w / tot_w) for c_b, w in sorted(tw.items())]
                elif use_s4:
                    open_old = [(c_b, f) for c_b, f in cur_adj_out[c_a] if t_cur < fire_block[c_b]]
                    if open_old:
                        s_f = sum(f for _, f in open_old)
                        cur_adj_out[c_a] = [(c_b, f / s_f) for c_b, f in open_old]
                    else:
                        open_nbrs = [c_b for c_b in shared_ctm.static_out_neighbors[c_a] if t_cur < fire_block[c_b]]
                        if open_nbrs:
                            u_f = 1.0 / float(len(open_nbrs))
                            cur_adj_out[c_a] = [(c_b, u_f) for c_b in open_nbrs]

            _rebuild_junction_tables()

        open_mask = t_cur < fire_block
        spd_flow_factor = np.where(cell_speed_civ > 0.35, cell_speed_civ, 0.35)
        q_t = np.where(open_mask, q_base * spd_flow_factor, 0.0)
        alpha_t = np.minimum(1.0, alpha_send * spd_flow_factor)

        if step_idx % knot_steps_per_sample == 0:
            k_idx = step_idx // knot_steps_per_sample
            if k_idx < n_knots:
                rho = np.clip(n / np.maximum(n_jam_phys, 1.0e-9), 0.0, 1.0)
                cell_peak_rho = np.maximum(cell_peak_rho, rho)
                knot_mult_civ[:, k_idx] = _compute_cell_mults()
                knot_spd_civ[:, k_idx] = np.where(cell_speed_civ > 0.20, cell_speed_civ, 0.20)
                if cur_gate_dec is not None:
                    knot_reserved_edges[k_idx] = cur_gate_dec.reserved_edges
                    knot_contraflow_edges[k_idx] = cur_gate_dec.contraflow_inbound_edges
                    knot_thermal_emg_edges[k_idx] = cur_gate_dec.thermal_emergency_only_edges
                hz_k = _hazard_at(float(t_cur))
                knot_spd_van_edges[k_idx] = {
                    e: max(0.25, st.effective_speed_factor("VAN"))
                    for e, st in hz_k.items()
                    if st.effective_speed_factor("VAN") < 0.99
                }

        w_step = float(dep_w[step_idx])
        if w_step > 0.0 and n_cohorts > 0:
            valid_entry = cohort_entry_cell >= 0
            can_mob = (t_cur < cohort_fire) & valid_entry
            step_dem = cohort_total_dem * w_step
            new_veh = np.where(can_mob, step_dem, 0.0)
            uninj_step = np.where(~can_mob, step_dem, 0.0)
            cohort_buf += new_veh
            cum_injected += float(new_veh.sum())
            uninjected_burned += float(uninj_step.sum())

            for i_c in range(n_cohorts):
                nv = float(new_veh[i_c])
                if nv > 0.0:
                    tag, o_n, k_i = cohort_keys[i_c]
                    r_use = router_s4 if tag == "S4" else router_s1
                    cid_r = r_use.cohorts[(o_n, k_i)].corridor_id if r_use is not None else None
                    if cid_r is not None:
                        corridor_cum_injected_veh[cid_r] += nv

        if n_cohorts > 0:
            by_entry: dict[int, list[int]] = defaultdict(list)
            for i_c in range(n_cohorts):
                ec = int(cohort_entry_cell[i_c])
                if ec >= 0 and cohort_buf[i_c] > 1.0e-12 and open_mask[ec]:
                    by_entry[ec].append(i_c)
            for ec, idxs in by_entry.items():
                avail_room = max(0.0, float(n_jam_phys[ec] - n[ec]))
                cap_in = min(avail_room, float(q_t[ec]))
                if cap_in <= 1.0e-12:
                    continue
                tot_wait = sum(float(cohort_buf[i_c]) for i_c in idxs)
                if tot_wait <= cap_in:
                    for i_c in idxs:
                        ent = float(cohort_buf[i_c])
                        n[ec] += ent
                        cohort_buf[i_c] = 0.0
                else:
                    scale = cap_in / tot_wait
                    for i_c in idxs:
                        ent = float(cohort_buf[i_c]) * scale
                        n[ec] += ent
                        cohort_buf[i_c] -= ent

        S = np.where(open_mask, np.minimum(alpha_t * n, q_t), 0.0)
        R = np.where(open_mask, np.minimum(q_t, wave_recv * np.maximum(0.0, n_jam_phys - n)), 0.0)
        inflow = np.zeros(n_cells, dtype=float)
        outflow = np.zeros(n_cells, dtype=float)

        if len(simple_u_arr) > 0:
            su = S[simple_u_arr]
            rv = R[simple_v_arr]
            fl = np.minimum(su, rv)
            outflow[simple_u_arr] += fl
            inflow[simple_v_arr] += fl
            sb_mask = (su > 1.0e-6) & (fl + 1.0e-6 < su)
            if np.any(sb_mask):
                spillback_junc_steps += int(sb_mask.sum())
                cell_had_spillback[simple_u_arr[sb_mask]] = True

        div_allowed_S: dict[int, float] = {}
        for u in diverge_list:
            su = float(S[u])
            if su <= 1.0e-12:
                div_allowed_S[u] = 0.0
                continue
            lim = su
            for v, frac in cur_adj_out[u]:
                if frac > 0.0:
                    lim = min(lim, float(R[v]) / frac)
            div_allowed_S[u] = max(0.0, lim)
            if lim + 1.0e-6 < su:
                spillback_junc_steps += 1
                cell_had_spillback[u] = True

        for v in merge_list:
            rv = float(R[v])
            pairs = merge_in_pairs[v]
            demands = []
            tot_d = 0.0
            for u, frac in pairs:
                su_eff = div_allowed_S[u] if u in div_allowed_S else float(S[u])
                d_uv = su_eff * frac
                demands.append((u, d_uv, float(q_t[u]) + 1.0e-9))
                tot_d += d_uv
            if tot_d <= 1.0e-12:
                continue
            if tot_d <= rv + 1.0e-12:
                for u, d_uv, _ in demands:
                    outflow[u] += d_uv
                    inflow[v] += d_uv
            else:
                spillback_junc_steps += 1
                rem_r = rv
                active = list(demands)
                alloc = {u: 0.0 for u, _, _ in demands}
                while active and rem_r > 1.0e-12:
                    tot_p = sum(pr for _, _, pr in active)
                    next_act = []
                    used = 0.0
                    for u, d_rem, pr in active:
                        share = rem_r * (pr / tot_p)
                        if d_rem <= share + 1.0e-12:
                            alloc[u] += d_rem
                            used += d_rem
                        else:
                            alloc[u] += share
                            used += share
                            next_act.append((u, d_rem - share, pr))
                    rem_r = max(0.0, rem_r - used)
                    if len(next_act) == len(active):
                        break
                    active = next_act
                for u, d_uv, _ in demands:
                    fl = alloc[u]
                    outflow[u] += fl
                    inflow[v] += fl
                    if fl + 1.0e-6 < d_uv:
                        cell_had_spillback[u] = True

        if len(sink_idx) > 0:
            sink_fl = S[sink_idx]
            outflow[sink_idx] += sink_fl
            cum_arrived += float(sink_fl.sum())

        n = n + inflow - outflow
        n = np.where(n < 0.0, 0.0, n)

        exp_mask = cell_p_civ < cfg.avoid_threshold
        if np.any(exp_mask):
            hazard_exposure_veh_s += float(np.sum(n[exp_mask] * (1.0 - cell_p_civ[exp_mask]))) * float(dt)
        hi_mask = (cell_p_civ < cfg.block_threshold) | (~open_mask)
        if np.any(hi_mask):
            high_risk_exposure_veh_s += float(np.sum(n[hi_mask])) * float(dt)

        q_now = float(np.maximum(0.0, n - rho_c * n_jam_phys).sum() + cohort_buf.sum())
        if q_now > peak_net_q:
            peak_net_q = q_now
            peak_q_t = t_cur

        if step_idx % 60 == 0 or step_idx == n_steps - 1:
            tot_present = float(n.sum() + cohort_buf.sum() + cum_arrived)
            err = abs(tot_present - cum_injected) / max(1.0, cum_injected)
            if err > max_mass_err:
                max_mass_err = err

    if n_knots > 1:
        knot_mult_civ[:, -1] = knot_mult_civ[:, -2]
        knot_spd_civ[:, -1] = knot_spd_civ[:, -2]
        knot_reserved_edges[-1] = knot_reserved_edges[-2]
        knot_contraflow_edges[-1] = knot_contraflow_edges[-2]
        knot_thermal_emg_edges[-1] = knot_thermal_emg_edges[-2]
        knot_spd_van_edges[-1] = knot_spd_van_edges[-2]

    fire_stranded_cells = float(n[fire_block < H].sum())
    orig_buf_stranded = 0.0
    for i_c in range(n_cohorts):
        if cohort_buf[i_c] > 0.0:
            ec = int(cohort_entry_cell[i_c])
            if cohort_fire[i_c] < H or (ec >= 0 and fire_block[ec] < H):
                orig_buf_stranded += float(cohort_buf[i_c])
    tot_entrapped = fire_stranded_cells + orig_buf_stranded
    tot_rem = float(n.sum() + cohort_buf.sum())

    profiles_civ: dict[int, list[int]] = {}
    profiles_van: dict[int, list[int]] = {}
    rev_arr = graph.reverse_edge
    classes = graph.edge_classes
    D_free_int = graph.D
    peak_mults: list[float] = []
    max_mult_seen = 1.0

    cand_profile_edges: set[int] = set(edge_to_cell.keys())
    for e in list(cand_profile_edges):
        rv = rev_arr[e]
        if rv is not None and 0 <= rv < graph.n_edges:
            cand_profile_edges.add(rv)
    for k in range(n_knots):
        cand_profile_edges.update(knot_reserved_edges[k])
        cand_profile_edges.update(knot_contraflow_edges[k])
        cand_profile_edges.update(knot_thermal_emg_edges[k])

    for e in sorted(cand_profile_edges):
        d0 = max(1, int(D_free_int[e]))
        cid_e = edge_to_cell.get(e)
        rv = rev_arr[e]
        cid_rev = edge_to_cell.get(rv) if (rv is not None and 0 <= rv < graph.n_edges) else None
        cls = classes[e] if classes else None
        opp_spill = 0.40 if cls in ("motorway", "trunk") else 0.85

        vals_civ = [d0] * n_knots
        vals_van = [d0] * n_knots
        changed_c = False
        changed_v = False

        for k in range(n_knots):
            m_c = 1.0
            if cid_e is not None:
                m_c = max(m_c, float(knot_mult_civ[cid_e, k]) / float(knot_spd_civ[cid_e, k]))
            if cid_rev is not None:
                m_rev = float(knot_mult_civ[cid_rev, k])
                if m_rev > 1.0:
                    m_c = max(m_c, 1.0 + opp_spill * (m_rev - 1.0))
            m_c = min(MAX_CTM_SLOWDOWN_MULT * 1.5, m_c)
            vc = max(d0, int(round(d0 * m_c)))
            vals_civ[k] = vc
            if vc != d0:
                changed_c = True

            if use_s4:
                spd_v = float(knot_spd_van_edges[k].get(e, 1.0))
                if e in knot_reserved_edges[k]:
                    mv = 1.0 / max(0.25, spd_v)
                elif e in knot_thermal_emg_edges[k]:
                    mv = 1.0 / max(0.25, spd_v)
                elif e in knot_contraflow_edges[k]:
                    mv = max(1.0, POLICE_EMERGENCY_LANE_FACTOR * (1.0 / max(0.25, spd_v)))
                else:
                    mv = m_c
                vv = max(d0, int(round(d0 * min(MAX_CTM_SLOWDOWN_MULT * 1.5, mv))))
            else:
                vv = vc
            vals_van[k] = vv
            if vv != d0:
                changed_v = True

        if changed_c:
            fifo_c = enforce_fifo_knots(vals_civ, knot_step, min_val=d0)
            profiles_civ[e] = fifo_c
            if cid_e is not None and cell_peak_rho[cid_e] > 0.01:
                pm = max(fifo_c) / float(d0)
                peak_mults.append(pm)
                if pm > max_mult_seen:
                    max_mult_seen = pm
        if changed_v:
            profiles_van[e] = enforce_fifo_knots(vals_van, knot_step, min_val=d0)

    d_td_civ = TimeDependentTravelTimes(D_base=list(graph.D), H=H, step_s=knot_step, profiles=profiles_civ)
    d_td_van = TimeDependentTravelTimes(D_base=list(graph.D), H=H, step_s=knot_step, profiles=profiles_van)
    fifo_v_civ = _verify_fifo_strict(d_td_civ)
    fifo_v_van = _verify_fifo_strict(d_td_van)

    tot_corr_flow = sum(corridor_cum_injected_veh.values())
    corr_name_by_id = {c.corridor_id: c.name for c in ref_router.corridors}
    corr_shares: dict[str, float] = {}
    entropy_bits = 0.0
    if tot_corr_flow > 0.0:
        for cid_r, flw in sorted(corridor_cum_injected_veh.items()):
            p_r = flw / tot_corr_flow
            if p_r > 0.0:
                entropy_bits -= p_r * math.log2(p_r)
                corr_shares[corr_name_by_id.get(cid_r, f"Corridor_{cid_r}")] = round(p_r, 4)

    upd_arr = np.asarray(upd_walls, dtype=float) if upd_walls else np.zeros(1, dtype=float)
    tot_dem_all = float(sum(origin_veh.values()))

    return StrategySimulationResult(
        strategy=label,
        adapter_name=adapter_name,
        total_demand_vehicles=round(tot_dem_all, 2),
        total_injected_vehicles=round(cum_injected, 2),
        total_arrived_vehicles=round(cum_arrived, 2),
        arrival_rate=round(cum_arrived / max(1.0, tot_dem_all), 4),
        total_remaining_vehicles=round(tot_rem, 2),
        fire_stranded_in_cells_vehicles=round(fire_stranded_cells, 2),
        origin_buf_stranded_vehicles=round(orig_buf_stranded, 2),
        total_simulated_entrapped_vehicles=round(tot_entrapped, 2),
        uninjected_burned_demand_vehicles=round(uninjected_burned, 2),
        hazard_exposure_veh_s=round(hazard_exposure_veh_s, 1),
        high_risk_exposure_veh_s=round(high_risk_exposure_veh_s, 1),
        peak_network_queue_vehicles=round(peak_net_q, 2),
        peak_queue_time_s=int(peak_q_t),
        mean_peak_multiplier_loaded=round(float(np.mean(peak_mults)) if peak_mults else 1.0, 4),
        max_travel_time_multiplier=round(float(max_mult_seen), 4),
        spillback_junction_steps=int(spillback_junc_steps),
        spillback_cells_count=int(cell_had_spillback.sum()),
        corridor_entropy_bits=round(float(entropy_bits), 4),
        corridor_flow_shares=corr_shares,
        route_switches_total=int(switches_total),
        mean_switches_per_cohort=round(switches_total / max(1, n_cohorts), 3),
        last_exit_protection_activations=int(last_exit_activations),
        false_last_exit_lockouts=int(false_lockouts_total),
        human_review_ticks=int(human_review_ticks),
        gate_pass_ticks=int(gate_pass_ticks),
        gate_fail_ticks=int(gate_fail_ticks),
        reservation_releases=int(reservation_releases),
        min_clearance_prob_when_reserved=min_clear_prob_reserved,
        fallback_contraflow_active_ticks=int(fb_contraflow_ticks),
        fallback_thermal_emg_active_ticks=int(fb_thermal_ticks),
        max_mass_conservation_rel_err=float(max_mass_err),
        fifo_violations_civ=int(fifo_v_civ),
        fifo_violations_van=int(fifo_v_van),
        monotonicity_violations=int(mono_viol_total),
        routing_update_median_s=round(float(np.median(upd_arr)), 5),
        routing_update_p95_s=round(float(np.percentile(upd_arr, 95)), 5),
        routing_update_max_s=round(float(np.max(upd_arr)), 5),
        sim_wall_s=round(time.perf_counter() - t0_sim, 3),
        d_td_civ=d_td_civ,
        d_td_van=d_td_van,
        gate_trace=gate_trace,
    )


__all__ = [
    "KIND_CORR_ENTRY",
    "KIND_CORR_EXIT",
    "KIND_CORR_INTERNAL",
    "KIND_HUB",
    "BucketBackwardLeaveByResult",
    "BucketForwardSearchResult",
    "BucketReverseRoutingResult",
    "BufferedLeaveByResult",
    "CorridorLiftConfig",
    "CutStrandingAlert",
    "EpochSafeRouteResult",
    "LiftedCorridorGraph",
    "LiftedParetoRoute",
    "apply_operator_lag_buffer_to_stream",
    "backward_leave_by_buffered",
    "bucket_layered_backward_leave_by",
    "bucket_layered_forward_td_dijkstra",
    "bucket_layered_reverse_routing_tree",
    "build_corridor_lifted_graph",
    "compute_buffered_edge_deadlines",
    "compute_lifted_risk_buckets",
    "detect_corridor_cut_stranding",
    "forward_epoch_end_prune_dijkstra",
    "naive_posthoc_leave_by",
    "run_partial_compliance_simulation",
    "simulate_path_traversal_fifo",
    "trace_lifted_reverse_route",
]
