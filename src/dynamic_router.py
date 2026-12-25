"""Experiment 10 Layer 3: Dynamic Dispersed Evacuation Router, Hydrodynamic CTM,
2-Stage Probabilistic Emergency-Corridor Gate, and Deadline-Aware Assisted Rescue.

Strictly decoupled from Layer 1 (sensors/fire models) and Layer 2 physics internals:
consumes ONLY `EdgeHazardState` streams from `src/hazard_interface.py`, static road
topology from `DynamicGraph`, frozen hydrodynamic constants from `src/ctm_traffic.py`,
and Exp 9 real Census/MOIS vulnerability overlays.

Strategies implemented on identical fixed hazard streams and identical CTM physics:
  - S1: Static shortest-path routing (fixed at t = 0)
  - S2: Congestion-only dynamic routing (Waze-style; hazard-blind except hard fire overlap)
  - S3: Dispersed hazard-aware dynamic routing (shared-edge overlap dispersion +
        continuous survival risk + [0.50, 0.70) avoid band + hysteresis + last-exit protection)
  - S4: Dispersed hazard-aware dynamic routing + 2-stage probabilistic gated ENG/VAN
        corridor reservation (gate threshold >= 0.90) + automatic release rule +
        contraflow inbound & thermally CIV-blocked/VAN-passable fallback +
        deadline-aware multi-trip assisted rescue (F=4, C_van=8, tau_load=600 s).

All metrics produced by this module are model outputs on reconstructed timing in
simulated scenarios.
"""
from __future__ import annotations

import heapq
import math
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from .ctm_traffic import (
    CTM_DT_S,
    K_JAM_VEH_PER_M_PER_LANE,
    MAX_CTM_SLOWDOWN_MULT,
    PERSONS_PER_EVAC_VEHICLE,
    ROAD_CLASS_LANES,
    ROAD_CLASS_SAT_FLOW_VPS_PER_LANE,
    TARGET_CELL_LENGTH_M,
    TD_KNOT_STEP_S,
    WAVE_RATIO_W_OVER_VF,
    CTMCell,
    TimeDependentTravelTimes,
    _scurve_departure_weights,
    enforce_fifo_knots,
    is_strictly_fifo_knots,
)
from .data_loader import DWELL_SHELTER_S, RealSnapshot
from .fleet import FleetConfig
from .hazard_interface import (
    EdgeHazardState,
    HazardAdapter,
    count_monotonicity_violations,
)
from .model import INF_TIME, DynamicGraph, contains_iv
from .traffic_contraflow import POLICE_EMERGENCY_LANE_FACTOR

VALID_STRATEGIES = frozenset({"S1", "S2", "S3", "S4"})


# ---------------------------------------------------------------------------
# 1. Configuration & Data Structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RouterConfig:
    """Frozen default parameters from `results_exp10/PROTOCOL_EXP10_DECOUPLED_ROUTER.md`."""

    # Update cadence & traffic discretization
    update_interval_s: int = 300
    dt_s: int = CTM_DT_S
    knot_step_s: int = TD_KNOT_STEP_S
    mobilization_horizon_s: int = 3600
    occupancy: float = 1.8
    target_cell_len_m: float = TARGET_CELL_LENGTH_M

    # Dispersed civilian cost weights (S3 / S4)
    eps_prob: float = 1.0e-6
    alpha_disp: float = 2.5
    gamma_disp: float = 2.0
    lambda_risk_s: float = 450.0
    lambda_avoid_s: float = 180.0
    lambda_eta_s: float = 300.0
    eta_lookahead_s: float = 1800.0
    beta_corr: float = 2.0
    n_dispersion_batches: int = 6

    # Route-switch hysteresis
    min_dwell_s: int = 600
    switch_threshold_frac: float = 0.15

    # Passability & 2-stage probabilistic emergency gate
    block_threshold: float = 0.50
    avoid_threshold: float = 0.70
    gate_prob_threshold: float = 0.90
    max_corridors: int = 12

    # Evacuation clearing interval for Stage A/B capacity check
    evac_clearance_horizon_s: int = 7200

    # Opt-in Exp 11 timing safety buffer, epoch hold horizon, & conservative survival discount
    # for Stage A/B gate (defaults 0.0 / None preserve bit-exact Exp 10 baselines)
    lag_safety_buffer_s: float = 0.0
    survival_margin_discount: float = 0.0
    strict_in_network_demand: bool | None = None
    gate_hold_horizon_s: float = 0.0

    def __post_init__(self) -> None:
        if self.update_interval_s <= 0 or self.dt_s <= 0:
            raise ValueError("update_interval_s and dt_s must be > 0")
        if not (0.0 < self.gate_prob_threshold <= 1.0):
            raise ValueError(f"gate_prob_threshold must be in (0, 1], got {self.gate_prob_threshold}")
        if not (0.0 <= self.switch_threshold_frac < 1.0):
            raise ValueError(f"switch_threshold_frac must be in [0, 1), got {self.switch_threshold_frac}")
        if self.n_dispersion_batches < 1:
            raise ValueError("n_dispersion_batches must be >= 1")
        if self.lag_safety_buffer_s < 0.0 or not math.isfinite(self.lag_safety_buffer_s):
            raise ValueError(f"lag_safety_buffer_s must be finite and >= 0, got {self.lag_safety_buffer_s}")
        if not (0.0 <= self.survival_margin_discount < 1.0) or not math.isfinite(self.survival_margin_discount):
            raise ValueError(f"survival_margin_discount must be in [0, 1), got {self.survival_margin_discount}")
        if self.gate_hold_horizon_s < 0.0 or not math.isfinite(self.gate_hold_horizon_s):
            raise ValueError(f"gate_hold_horizon_s must be finite and >= 0, got {self.gate_hold_horizon_s}")

    @property
    def effective_strict_in_network_demand(self) -> bool:
        if self.strict_in_network_demand is not None:
            return bool(self.strict_in_network_demand)
        return (
            self.lag_safety_buffer_s > 0.0
            or self.survival_margin_discount > 0.0
            or self.gate_hold_horizon_s > 0.0
        )


@dataclass(frozen=True)
class ExitCorridor:
    """Spatially distinct, undirected-edge-disjoint exit corridor out of the evacuation core."""

    corridor_id: int
    name: str
    edges: tuple[int, ...]
    reverse_edges: tuple[int, ...]
    origin_node: int
    shelter_node: int
    length_m: float
    free_flow_s: int
    bottleneck_cap_vps: float
    centroid_xy: tuple[float, float] | None = None


@dataclass(frozen=True)
class CorridorCapacityStatus:
    """Stage A corridor CTM capacity & survival summary over the evacuation time interval."""

    corridor_id: int
    name: str
    viable_civ: bool
    bottleneck_cap_vps: float
    open_duration_s: float
    clearable_capacity_veh: float
    survival_prob_civ: float
    min_p_civ: float
    min_p_van: float
    min_p_eng: float
    thermally_passable_emergency_only: bool
    t_block_est_s: float | None


@dataclass(frozen=True)
class EmergencyGateDecision:
    """Stage B probabilistic gate verdict + automatic release + fallback priority sets."""

    t_eval_s: float
    gate_passed: bool
    reserved_corridor_id: int | None
    reserved_corridor_name: str | None
    remaining_civ_clearance_prob: float
    gate_threshold: float
    remaining_demand_veh: float
    viable_civ_corridors_count: int
    total_enumerated_corridors: int
    released_previous_reservation: bool
    release_reason: str | None
    reserved_edges: frozenset[int]
    contraflow_inbound_edges: frozenset[int]
    thermal_emergency_only_edges: frozenset[int]
    corridor_statuses: tuple[CorridorCapacityStatus, ...]


@dataclass
class CohortRouteState:
    """Per-(origin, cohort) persistent route state for route-switch hysteresis."""

    origin_node: int
    cohort_idx: int
    demand_share: float
    edges: tuple[int, ...] = ()
    corridor_id: int | None = None
    last_switch_t: float = -1.0e12
    switches_count: int = 0
    protected_last_exit: bool = False


@dataclass
class RoutingUpdateReport:
    """Structured output of a single routing update tick `t_u`."""

    t_eval_s: float
    strategy: str
    wall_s: float
    n_active_cohorts: int
    switches_this_tick: int
    last_exit_protection_count: int
    false_last_exit_lockouts: int
    requires_human_review: bool
    monotonicity_violations: int
    gate_decision: EmergencyGateDecision | None
    cohort_routes: dict[tuple[int, int], tuple[int, ...]]
    corridor_assigned_veh: dict[int, float]


@dataclass
class SharedDynamicCTMNetwork:
    """Shared ~350 m contracted CTM cell mesh used identically across S1, S2, S3, and S4."""

    cells: list[CTMCell]
    edge_to_cell: dict[int, int]
    allowed_edges: frozenset[int]
    static_out_neighbors: list[list[int]]
    fallback_adj_out: list[list[tuple[int, float]]]
    dt_s: int
    H: int
    n_candidate_edges: int


@dataclass
class RescueTripRecord:
    van_id: int
    village_node: int
    village_name: str
    shelter_node: int
    depart_t: int
    arrive_village_t: int
    load_end_t: int
    arrive_shelter_t: int
    residents_picked: int
    leave_by_s: int
    margin_s: int
    vulnerability_weight: float
    certified_safe: bool


@dataclass
class AssistedRescueResult:
    residents_transported: int
    total_demand_residents: int
    trips_completed: int
    vulnerable_origins_served: int
    total_origins_with_demand: int
    elderly_65_plus_covered: float
    disability_pop_covered: float
    zero_veh_hh_covered: float
    mean_rescue_margin_s: float
    min_rescue_margin_s: float | None
    van_entrapments: int
    fleet_wall_s: float
    trips: list[RescueTripRecord] = field(default_factory=list)
    certified_trips: list[Any] = field(default_factory=list)
    milp_meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class StrategySimulationResult:
    strategy: str
    adapter_name: str
    total_demand_vehicles: float
    total_injected_vehicles: float
    total_arrived_vehicles: float
    arrival_rate: float
    total_remaining_vehicles: float
    fire_stranded_in_cells_vehicles: float
    origin_buf_stranded_vehicles: float
    total_simulated_entrapped_vehicles: float
    uninjected_burned_demand_vehicles: float
    hazard_exposure_veh_s: float
    high_risk_exposure_veh_s: float
    peak_network_queue_vehicles: float
    peak_queue_time_s: int
    mean_peak_multiplier_loaded: float
    max_travel_time_multiplier: float
    spillback_junction_steps: int
    spillback_cells_count: int
    corridor_entropy_bits: float
    corridor_flow_shares: dict[str, float]
    route_switches_total: int
    mean_switches_per_cohort: float
    last_exit_protection_activations: int
    false_last_exit_lockouts: int
    human_review_ticks: int
    gate_pass_ticks: int
    gate_fail_ticks: int
    reservation_releases: int
    min_clearance_prob_when_reserved: float | None
    fallback_contraflow_active_ticks: int
    fallback_thermal_emg_active_ticks: int
    max_mass_conservation_rel_err: float
    fifo_violations_civ: int
    fifo_violations_van: int
    monotonicity_violations: int
    routing_update_median_s: float
    routing_update_p95_s: float
    routing_update_max_s: float
    sim_wall_s: float
    d_td_civ: TimeDependentTravelTimes
    d_td_van: TimeDependentTravelTimes
    rescue: AssistedRescueResult | None = None
    gate_trace: list[dict[str, Any]] = field(default_factory=list)
    edge_timeseries: dict[int, list[dict[str, float]]] = field(default_factory=dict)
    # Optional Exp 15 wildfire FD & background-flow telemetry (defaults preserve Exp 10-14 schema)
    capacity_scale: float = 1.0
    free_flow_speed_scale: float = 1.0
    background_injected_vehicles: float = 0.0
    background_arrived_vehicles: float = 0.0
    background_stranded_vehicles: float = 0.0
    background_mass_conservation_rel_err: float = 0.0
    # Optional SW2 multi-modal & contraflow-transition telemetry (default None preserves Exp 10-18 schema)
    multimodal_telemetry: Any | None = None


# ---------------------------------------------------------------------------
# 2. Road-Class Capacity & Graph Utilities
# ---------------------------------------------------------------------------

def edge_capacity_vps(graph: DynamicGraph, e: int) -> float:
    """Return hydrodynamic saturation capacity (veh/s) of directed edge `e`."""
    cls = graph.edge_classes[e] if graph.edge_classes else None
    lanes = ROAD_CLASS_LANES.get(cls, 1.0)
    sat = ROAD_CLASS_SAT_FLOW_VPS_PER_LANE.get(cls, 0.24)
    return float(lanes * sat)


def edge_lanes(graph: DynamicGraph, e: int) -> float:
    cls = graph.edge_classes[e] if graph.edge_classes else None
    return float(ROAD_CLASS_LANES.get(cls, 1.0))


def _corridor_name_from_edges(graph: DynamicGraph, edges: Sequence[int], cid: int) -> str:
    if graph.edge_names:
        cnt = Counter(
            nm for e in edges if (nm := graph.edge_names[e])
        )
        if cnt:
            top_name = cnt.most_common(1)[0][0]
            return f"{top_name} (C{cid})"
    return f"Corridor_{cid}"


def _path_midpoint_xy(graph: DynamicGraph, edges: Sequence[int]) -> tuple[float, float] | None:
    if graph.node_xy is None or not edges:
        return None
    tot_len = sum(max(1.0, float(graph.length_m[e])) for e in edges)
    half = 0.5 * tot_len
    acc = 0.0
    for e in edges:
        el = max(1.0, float(graph.length_m[e]))
        if acc + el >= half:
            x0, y0 = graph.node_xy[graph.tail[e]]
            x1, y1 = graph.node_xy[graph.head[e]]
            return (0.5 * (x0 + x1), 0.5 * (y0 + y1))
        acc += el
    x0, y0 = graph.node_xy[graph.tail[edges[-1]]]
    x1, y1 = graph.node_xy[graph.head[edges[-1]]]
    return (0.5 * (x0 + x1), 0.5 * (y0 + y1))


def _reverse_multi_source_dijkstra(
    graph: DynamicGraph,
    shelters: Sequence[int],
    edge_cost: np.ndarray,
    blocked_mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute shortest-cost path from every node to nearest shelter in `O((V + E) log V)`."""
    N = graph.n_nodes
    dist = np.full(N, math.inf, dtype=float)
    next_edge = np.full(N, -1, dtype=np.int64)
    pq: list[tuple[float, int]] = []
    for s in shelters:
        si = int(s)
        if 0 <= si < N and dist[si] > 0.0:
            dist[si] = 0.0
            heapq.heappush(pq, (0.0, si))

    inc = graph.inc
    tail = graph.tail
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist[u] + 1.0e-12:
            continue
        for e in inc[u]:
            if blocked_mask[e]:
                continue
            c = float(edge_cost[e])
            if not math.isfinite(c):
                continue
            v = tail[e]
            nd = d + c
            if nd < dist[v]:
                dist[v] = nd
                next_edge[v] = e
                heapq.heappush(pq, (nd, v))
    return dist, next_edge


def _trace_path(graph: DynamicGraph, start: int, next_edge: np.ndarray, sh_set: set[int]) -> tuple[int, ...]:
    if start in sh_set:
        return ()
    cur = int(start)
    if next_edge[cur] < 0:
        return ()
    seen: set[int] = set()
    out: list[int] = []
    head = graph.head
    while cur not in sh_set and cur not in seen:
        e = int(next_edge[cur])
        if e < 0:
            return ()
        seen.add(cur)
        out.append(e)
        cur = head[e]
    return tuple(out) if cur in sh_set else ()


def _reachable_from_shelters(
    graph: DynamicGraph,
    shelters: Sequence[int],
    blocked_mask: np.ndarray,
) -> bytearray:
    """Single O(V + E) reverse BFS returning 1 for every node that can reach a shelter."""
    N = graph.n_nodes
    visited = bytearray(N)
    stack: list[int] = []
    for s in shelters:
        si = int(s)
        if 0 <= si < N and not visited[si]:
            visited[si] = 1
            stack.append(si)
    inc = graph.inc
    tail = graph.tail
    while stack:
        u = stack.pop()
        for e in inc[u]:
            if blocked_mask[e]:
                continue
            v = tail[e]
            if not visited[v]:
                visited[v] = 1
                stack.append(v)
    return visited


def _verify_all_origins_connected(
    graph: DynamicGraph,
    active_origins: Sequence[int],
    shelters: Sequence[int],
    blocked_mask: np.ndarray,
) -> bool:
    """Fast reverse BFS checking whether every active origin can still reach a shelter."""
    visited = _reachable_from_shelters(graph, shelters, blocked_mask)
    N = graph.n_nodes
    return all(bool(visited[int(o)]) for o in active_origins if 0 <= int(o) < N)


def _reverse_widest_safe_horizon(
    graph: DynamicGraph,
    shelters: Sequence[int],
    edge_safe_horizon: np.ndarray,
    blocked_mask: np.ndarray,
) -> np.ndarray:
    """Exact O((V + E) log V) Pollack widest-path reverse Dijkstra computing, for every node `v`,
    the maximum bottleneck safe-until deadline `B*(v) = max_{P: v~>S} min_{e in P} H_safe(e)`."""
    N = graph.n_nodes
    best_b = np.full(N, -math.inf, dtype=float)
    pq: list[tuple[float, int]] = []
    for s in shelters:
        si = int(s)
        if 0 <= si < N and best_b[si] < math.inf:
            best_b[si] = math.inf
            heapq.heappush(pq, (-math.inf, si))
    inc = graph.inc
    tail = graph.tail
    while pq:
        neg_b, u = heapq.heappop(pq)
        b = -neg_b
        if b < best_b[u]:
            continue
        for e in inc[u]:
            if blocked_mask[e]:
                continue
            nb = min(b, float(edge_safe_horizon[e]))
            v = tail[e]
            if nb > best_b[v]:
                best_b[v] = nb
                heapq.heappush(pq, (-nb, v))
    return best_b


# ---------------------------------------------------------------------------
# 3. Multi-Corridor Enumeration (Spatially Distinct / Edge-Disjoint Exits)
# ---------------------------------------------------------------------------

def enumerate_exit_corridors(
    graph: DynamicGraph,
    origins: Sequence[int],
    shelters: Sequence[int],
    *,
    max_corridors: int = 12,
    min_spatial_sep_m: float | None = None,
    core_origins: Sequence[int] | None = None,
    allowed_edges: frozenset[int] | None = None,
) -> list[ExitCorridor]:
    """Identify spatially distinct, undirected-edge-disjoint exit corridors from the road graph.

    Automatically focuses on the interior/threatened evacuation core on county-scale
    graphs so perimeter origins sitting beside shelters do not yield trivial 1-edge exits,
    while preserving exact `K`-corridor recovery on synthetic bottleneck/redundancy graphs.
    """
    N = graph.n_nodes
    E = graph.n_edges
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}
    orig_list = sorted({int(o) for o in origins if 0 <= int(o) < N and int(o) not in sh_set})
    if not orig_list or not sh_set or E == 0:
        return []

    base_cost = np.maximum(1.0, np.asarray(graph.D, dtype=float))
    base_blk = np.zeros(E, dtype=bool)
    if allowed_edges is not None:
        base_blk[:] = True
        for e in allowed_edges:
            base_blk[e] = False

    # Determine spatial scale and interior evacuation core
    graph_span_m = 0.0
    if graph.node_xy is not None and len(graph.node_xy) > 1:
        xy = np.asarray(graph.node_xy, dtype=float)
        graph_span_m = float(math.hypot(np.ptp(xy[:, 0]), np.ptp(xy[:, 1])))

    if core_origins is not None:
        core_set = [int(o) for o in core_origins if 0 <= int(o) < N and int(o) not in sh_set]
    else:
        dist_sh, _ = _reverse_multi_source_dijkstra(graph, list(sh_set), base_cost, base_blk)
        finite_d = [float(dist_sh[o]) for o in orig_list if math.isfinite(dist_sh[o])]
        if not finite_d:
            return []
        max_d = max(finite_d)
        if graph_span_m > 5000.0 and max_d > 600.0:
            # Prefer fire-threatened interior origins when VBlock is present; else >= 35% max distance
            vblk_origs = [o for o in orig_list if graph.VBlock[o] and math.isfinite(dist_sh[o]) and dist_sh[o] >= 180.0]
            if vblk_origs:
                core_set = vblk_origs
            else:
                core_set = [o for o in orig_list if math.isfinite(dist_sh[o]) and dist_sh[o] >= 0.35 * max_d]
            if not core_set:
                core_set = orig_list
        else:
            core_set = orig_list

    # Adaptive spatial separation threshold: 0 on small synthetic graphs, 750 m on county networks
    if min_spatial_sep_m is None:
        sep_m = 750.0 if graph_span_m > 10000.0 else 0.0
    else:
        sep_m = max(0.0, float(min_spatial_sep_m))

    # Minimum corridor length on large county networks to ignore tiny perimeter stubs
    min_len_m = 1000.0 if graph_span_m > 10000.0 else 0.0

    forbidden = base_blk.copy()
    used_midpoints: list[tuple[float, float]] = []
    used_major_names: set[str] = set()
    corridors: list[ExitCorridor] = []

    # Gentle preference for arterial roads when extracting primary exit trunks
    arterial_weight = np.ones(E, dtype=float)
    if graph.edge_classes and graph_span_m > 5000.0:
        for e, cls in enumerate(graph.edge_classes):
            if cls in ("motorway", "trunk", "primary"):
                arterial_weight[e] = 0.85
            elif cls in ("secondary", "tertiary"):
                arterial_weight[e] = 0.92
            else:
                arterial_weight[e] = 1.15
    search_cost = base_cost * arterial_weight

    max_attempts = max(max_corridors * 4, 24)
    attempts = 0
    while len(corridors) < max_corridors and attempts < max_attempts:
        attempts += 1
        dist = np.full(N, math.inf, dtype=float)
        par_e = np.full(N, -1, dtype=np.int64)
        src_origin = np.full(N, -1, dtype=np.int64)
        pq: list[tuple[float, int]] = []
        for o in core_set:
            if dist[o] > 0.0:
                dist[o] = 0.0
                src_origin[o] = o
                heapq.heappush(pq, (0.0, o))

        found_sh = -1
        out_adj = graph.out
        head = graph.head
        while pq:
            d, u = heapq.heappop(pq)
            if d > dist[u] + 1.0e-12:
                continue
            if u in sh_set:
                found_sh = u
                break
            for e in out_adj[u]:
                if forbidden[e]:
                    continue
                v = head[e]
                nd = d + float(search_cost[e])
                if nd < dist[v]:
                    dist[v] = nd
                    par_e[v] = e
                    src_origin[v] = src_origin[u]
                    heapq.heappush(pq, (nd, v))

        if found_sh < 0:
            break

        # Reconstruct path
        edges_rev: list[int] = []
        cur = found_sh
        while par_e[cur] >= 0:
            e = int(par_e[cur])
            edges_rev.append(e)
            cur = graph.tail[e]
        edges_rev.reverse()
        if not edges_rev:
            break
        orig_u = cur

        # Mark all used edges (and their reverse edges) forbidden for strict undirected edge-disjointness
        rev_edges_list: list[int] = []
        for e in edges_rev:
            forbidden[e] = True
            rv = graph.reverse_edge[e]
            if rv is not None and 0 <= rv < E:
                forbidden[rv] = True
                rev_edges_list.append(int(rv))

        tot_len_m = float(sum(max(1.0, float(graph.length_m[e])) for e in edges_rev))
        if tot_len_m < min_len_m:
            continue

        mid_xy = _path_midpoint_xy(graph, edges_rev)
        if sep_m > 0.0 and mid_xy is not None:
            too_close = any(
                math.hypot(mid_xy[0] - mx, mid_xy[1] - my) < sep_m
                for mx, my in used_midpoints
            )
            if too_close:
                continue

        # Also avoid duplicating the same named divided highway on county graphs
        if graph.edge_names and graph_span_m > 10000.0:
            named_cnt = Counter(
                (graph.edge_names[e], max(1.0, float(graph.length_m[e])))
                for e in edges_rev
                if graph.edge_names[e]
            )
            len_by_nm: dict[str, float] = defaultdict(float)
            for e in edges_rev:
                nm = graph.edge_names[e]
                if nm:
                    len_by_nm[nm] += max(1.0, float(graph.length_m[e]))
            if len_by_nm:
                dom_nm, dom_len = max(len_by_nm.items(), key=lambda kv: kv[1])
                if dom_len >= 0.45 * tot_len_m and dom_nm in used_major_names:
                    continue
                if dom_len >= 0.45 * tot_len_m:
                    used_major_names.add(dom_nm)

        cid = len(corridors)
        cap_vps = min(edge_capacity_vps(graph, e) for e in edges_rev)
        ff_s = int(sum(max(1, int(graph.D[e])) for e in edges_rev))
        cname = _corridor_name_from_edges(graph, edges_rev, cid)
        corridors.append(
            ExitCorridor(
                corridor_id=cid,
                name=cname,
                edges=tuple(edges_rev),
                reverse_edges=tuple(reversed(rev_edges_list)),
                origin_node=int(orig_u),
                shelter_node=int(found_sh),
                length_m=round(tot_len_m, 1),
                free_flow_s=ff_s,
                bottleneck_cap_vps=round(cap_vps, 4),
                centroid_xy=mid_xy,
            )
        )
        if mid_xy is not None:
            used_midpoints.append(mid_xy)

    return corridors


# ---------------------------------------------------------------------------
# 4. 2-Stage Probabilistic Emergency-Corridor Activation Gate
# ---------------------------------------------------------------------------

def exact_poisson_binomial_clearance_prob(
    capacities_veh: Sequence[float],
    survival_probs: Sequence[float],
    demand_veh: float,
    *,
    max_dp_bins: int = 600,
) -> float:
    """Compute P(sum_j Cap_j * X_j >= demand_veh) for independent X_j ~ Bernoulli(p_j).

    Exact for <= 14 corridors via dictionary DP over reachable capacity sums (capped
    cleanly at `demand_veh`); uses conservative floor-quantized DP when > 14 corridors
    so the returned probability is strictly conservative and deterministic.
    """
    dem = float(demand_veh)
    if dem <= 1.0e-9:
        return 1.0
    pairs = [
        (float(c), min(1.0, max(0.0, float(p))))
        for c, p in zip(capacities_veh, survival_probs)
        if float(c) > 0.0 and float(p) > 0.0
    ]
    if not pairs:
        return 0.0
    if sum(c for c, _ in pairs) + 1.0e-9 < dem:
        return 0.0

    if len(pairs) <= 14:
        # Exact capped-sum DP (any sum >= dem merges into key `dem`)
        dist: dict[float, float] = {0.0: 1.0}
        for cap, p in pairs:
            q = 1.0 - p
            nxt: dict[float, float] = defaultdict(float)
            for s, pr in dist.items():
                if q > 0.0:
                    nxt[s] += pr * q
                ns = dem if (s + cap >= dem - 1.0e-9) else round(s + cap, 6)
                nxt[ns] += pr * p
            dist = nxt
        return float(min(1.0, max(0.0, dist.get(dem, 0.0))))

    # Conservative floor-binned DP for large corridor counts
    bin_size = max(1.0, dem / float(max_dp_bins))
    target_bin = int(math.ceil(dem / bin_size))
    dp = np.zeros(target_bin + 1, dtype=float)
    dp[0] = 1.0
    for cap, p in pairs:
        step = int(math.floor(cap / bin_size))
        if step <= 0:
            continue
        ndp = dp * (1.0 - p)
        if step >= target_bin:
            ndp[target_bin] += float(dp.sum()) * p
        else:
            ndp[step:target_bin] += dp[: target_bin - step] * p
            ndp[target_bin] += float(dp[target_bin - step :].sum()) * p
        dp = ndp
    return float(min(1.0, max(0.0, dp[target_bin])))


def evaluate_emergency_corridor_gate(
    graph: DynamicGraph,
    corridors: Sequence[ExitCorridor],
    hazard_states: Mapping[int, EdgeHazardState],
    active_origins: Sequence[int],
    shelters: Sequence[int],
    remaining_demand_veh: float,
    t_eval_s: float,
    rem_evac_interval_s: float,
    *,
    gate_threshold: float = 0.90,
    block_threshold: float = 0.50,
    prev_reserved_corridor_id: int | None = None,
    prev_viable_corridor_ids: frozenset[int] | None = None,
    base_blocked_mask: np.ndarray | None = None,
    loaded_outbound_edges: Iterable[int] = (),
    lag_safety_buffer_s: float = 0.0,
    survival_margin_discount: float = 0.0,
    corridor_last_blocked_t: Mapping[int, float] | None = None,
    edge_last_blocked_t: Mapping[int, float] | None = None,
    edge_last_emg_blocked_t: Mapping[int, float] | None = None,
    in_network_occupied_nodes: Sequence[int] = (),
    occupied_nodes_by_corridor: Mapping[int, Sequence[int]] | None = None,
    hold_horizon_s: float = 0.0,
    capacity_scale: float = 1.0,
) -> EmergencyGateDecision:
    """Execute Stage A (corridor capacity & survival) + Stage B (probabilistic clearance
    gate + automatic release rule + contraflow inbound & thermal-tiering fallback).

    When opt-in `lag_safety_buffer_s > 0.0` (or `hold_horizon_s > 0.0`), Stage A & Stage B
    jointly enforce universal timing, burnout-cooldown, and topological cut invariants:
      1. Pre-arrival tightening + replanning hold commitment: effective blocking time is
         tightened to `t_blk_eff = t_blk - lag_safety_buffer_s`; any corridor or cut edge
         with `t_blk_eff <= t_eval + hold_horizon_s` is treated as non-viable in both
         Stage A capacity accounting and Stage B sub-basin connectivity verification.
      2. Post-blocking burnout cooldown (corridor-level and graph-edge-level): any corridor
         or edge observed blocked at `t_prev` within `t_eval - t_prev <= lag_safety_buffer_s`
         remains non-viable for civilian gating (and responder reservation if emergency-blocked).
      3. Mid-transit CTM vehicle cut protection: any currently connected occupied CTM node
         (`in_network_occupied_nodes` / `occupied_nodes_by_corridor`) must remain connected
         to a shelter when candidate corridor `c*` is reserved, even after origin departure
         waves complete (`active_origins == []`).
    When opt-in `survival_margin_discount > 0.0`, threatened corridors (`t_blk is not None`
    or `min_p_civ < 0.999`) reduce `survival_prob_civ` by `survival_margin_discount`.
    """
    N = graph.n_nodes
    E = graph.n_edges
    t_eval = float(t_eval_s)
    rem_dur = max(0.0, float(rem_evac_interval_s))
    dem_rem = max(0.0, float(remaining_demand_veh))
    buf_s = max(0.0, float(lag_safety_buffer_s))
    hold_s = max(0.0, float(hold_horizon_s))
    buffer_active = (buf_s > 0.0) or (hold_s > 0.0)
    surv_disc = max(0.0, min(0.999999, float(survival_margin_discount)))

    def _in_cooldown(last_map: Mapping[int, float] | None, key: int) -> bool:
        if buf_s <= 0.0 or last_map is None or key not in last_map:
            return False
        t_last = float(last_map[key])
        return t_last <= t_eval + 1.0e-9 and (t_eval - t_last) <= buf_s + 1.0e-9

    # Stage A: Compute each corridor's CTM capacity and survival over [t_eval, t_eval + rem_dur]
    statuses: list[CorridorCapacityStatus] = []
    status_by_id: dict[int, CorridorCapacityStatus] = {}
    corr_by_id: dict[int, ExitCorridor] = {c.corridor_id: c for c in corridors}

    for c in corridors:
        if not c.edges:
            continue
        sts = [hazard_states[e] for e in c.edges if e in hazard_states]
        if not sts:
            min_pc = min_pv = min_pe = 1.0
            mean_spd = 1.0
            t_blk = None
            has_hard_blk = False
        else:
            min_pc = min(s.p_passable_civ for s in sts)
            min_pv = min(s.p_passable_van for s in sts)
            min_pe = min(s.p_passable_eng for s in sts)
            mean_spd = float(np.mean([max(0.15, s.speed_factor) for s in sts]))
            blk_times = [s.t_block_est_s for s in sts if s.t_block_est_s is not None]
            t_blk = float(min(blk_times)) if blk_times else None
            has_hard_blk = any(
                (s.p_passable_civ < block_threshold) and (not s.coarse_uncertainty_only) and s.telemetry_observed
                for s in sts
            )

        has_base_blk = (base_blocked_mask is not None) and any(
            0 <= e < E and bool(base_blocked_mask[e]) for e in c.edges
        )
        viable = (min_pc >= block_threshold) and (not has_hard_blk) and (not has_base_blk)
        # Apply opt-in two-sided timing safety buffer & hold commitment (default 0.0 -> Exp 10 identical)
        if viable and buffer_active:
            if t_blk is not None and (t_blk - buf_s) <= t_eval + hold_s + 1.0e-9:
                viable = False
            elif _in_cooldown(corridor_last_blocked_t, c.corridor_id):
                viable = False
            elif any(_in_cooldown(edge_last_blocked_t, e) for e in c.edges):
                viable = False

        if viable:
            if t_blk is None:
                open_dur = rem_dur
            else:
                t_blk_eff = t_blk - buf_s
                open_dur = max(0.0, min(t_eval + rem_dur, t_blk_eff) - t_eval)
            cap_veh = c.bottleneck_cap_vps * float(capacity_scale) * open_dur * mean_spd
            p_surv = min_pc
            if surv_disc > 0.0 and (t_blk is not None or min_pc < 0.999):
                p_surv = max(0.0, p_surv - surv_disc)
        else:
            open_dur = 0.0
            cap_veh = 0.0
            p_surv = 0.0

        therm_emg_only = (min_pc < block_threshold) and (
            min_pv >= block_threshold or min_pe >= block_threshold
        )
        cs = CorridorCapacityStatus(
            corridor_id=c.corridor_id,
            name=c.name,
            viable_civ=viable,
            bottleneck_cap_vps=c.bottleneck_cap_vps,
            open_duration_s=round(open_dur, 1),
            clearable_capacity_veh=round(cap_veh, 2),
            survival_prob_civ=round(p_surv, 6),
            min_p_civ=round(min_pc, 6),
            min_p_van=round(min_pv, 6),
            min_p_eng=round(min_pe, 6),
            thermally_passable_emergency_only=therm_emg_only,
            t_block_est_s=t_blk,
        )
        statuses.append(cs)
        status_by_id[c.corridor_id] = cs

    viable_ids = [s.corridor_id for s in statuses if s.viable_civ]
    viable_set = frozenset(viable_ids)

    # Check if a civilian exit became blocked mid-evacuation since last tick
    civ_exit_lost_mid_evac = (
        prev_viable_corridor_ids is not None
        and len(prev_viable_corridor_ids - viable_set) > 0
    )

    # Base civilian blocked mask for connectivity verification
    if base_blocked_mask is not None:
        civ_blk = base_blocked_mask.copy()
    else:
        civ_blk = np.zeros(E, dtype=bool)
        for e, st in hazard_states.items():
            if 0 <= int(e) < E and st.p_passable_civ < block_threshold:
                civ_blk[int(e)] = True

    # Stage B: Evaluate candidate corridors for dedicated ENG/VAN reservation
    best_cid: int | None = None
    best_prob = 0.0
    prev_still_valid = False
    prev_prob = 0.0

    if len(viable_ids) >= 2:
        valid_active_origs = [int(o) for o in active_origins if 0 <= int(o) < N]
        raw_reach = _reachable_from_shelters(graph, shelters, civ_blk)
        u_cost_arr: np.ndarray | None = None
        h_safe_arr: np.ndarray | None = None
        u_base: np.ndarray | None = None
        b_base: np.ndarray | None = None

        if buffer_active:
            is_unsafe = np.zeros(E, dtype=bool)
            cooldown_edge = np.zeros(E, dtype=bool)
            for c_obj in corridors:
                cs_obj = status_by_id.get(c_obj.corridor_id)
                c_cd = _in_cooldown(corridor_last_blocked_t, c_obj.corridor_id)
                if cs_obj is not None and not cs_obj.viable_civ:
                    for e in c_obj.edges:
                        if 0 <= e < E:
                            is_unsafe[e] = True
                            if c_cd:
                                cooldown_edge[e] = True
            if buf_s > 0.0 and edge_last_blocked_t is not None:
                for e_k in edge_last_blocked_t.keys():
                    ei = int(e_k)
                    if 0 <= ei < E and _in_cooldown(edge_last_blocked_t, ei):
                        is_unsafe[ei] = True
                        cooldown_edge[ei] = True
            for e_k, st_e in hazard_states.items():
                ei = int(e_k)
                if (
                    0 <= ei < E
                    and st_e.t_block_est_s is not None
                    and (float(st_e.t_block_est_s) - buf_s) <= t_eval + hold_s + 1.0e-9
                ):
                    is_unsafe[ei] = True

            d_free_arr = np.maximum(1.0, np.asarray(graph.D, dtype=float))
            u_cost_arr = np.where(is_unsafe, d_free_arr, 0.0)
            h_safe_arr = np.full(E, math.inf, dtype=float)
            for ei in np.where(is_unsafe)[0]:
                e_idx = int(ei)
                if cooldown_edge[e_idx]:
                    h_safe_arr[e_idx] = t_eval - buf_s
                else:
                    st_e = hazard_states.get(e_idx)
                    tb_e = (
                        float(st_e.t_block_est_s)
                        if (st_e is not None and st_e.t_block_est_s is not None)
                        else t_eval
                    )
                    h_safe_arr[e_idx] = tb_e - buf_s

            u_base, _ = _reverse_multi_source_dijkstra(graph, shelters, u_cost_arr, civ_blk)
            b_base = _reverse_widest_safe_horizon(graph, shelters, h_safe_arr, civ_blk)

        def _candidate_preserves_connectivity(cand_id: int) -> bool:
            cand_edges = corr_by_id[cand_id].edges
            occ_nodes: list[int] = [int(u) for u in in_network_occupied_nodes if 0 <= int(u) < N]
            if occupied_nodes_by_corridor is not None:
                for cid_occ, nodes_occ in occupied_nodes_by_corridor.items():
                    if int(cid_occ) != cand_id:
                        for u in nodes_occ:
                            iu = int(u)
                            if 0 <= iu < N:
                                occ_nodes.append(iu)

            test_raw = civ_blk.copy()
            for e in cand_edges:
                test_raw[e] = True

            if not buffer_active:
                vis_raw = _reachable_from_shelters(graph, shelters, test_raw)
                if not all(bool(vis_raw[o]) for o in valid_active_origs):
                    return False
                if not all(bool(vis_raw[u]) for u in occ_nodes if raw_reach[u]):
                    return False
                return True

            assert u_cost_arr is not None and h_safe_arr is not None
            assert u_base is not None and b_base is not None
            u_cand, _ = _reverse_multi_source_dijkstra(graph, shelters, u_cost_arr, test_raw)
            for o in valid_active_origs:
                if not math.isfinite(u_cand[o]):
                    return False
                if math.isfinite(u_base[o]) and u_cand[o] > u_base[o] + 1.0e-9:
                    return False
            for u in occ_nodes:
                if math.isfinite(u_base[u]):
                    if not math.isfinite(u_cand[u]) or u_cand[u] > u_base[u] + 1.0e-9:
                        return False

            b_cand = _reverse_widest_safe_horizon(graph, shelters, h_safe_arr, test_raw)
            for w in (*valid_active_origs, *(u for u in occ_nodes if math.isfinite(u_base[u]))):
                bw = b_base[w]
                if math.isinf(bw) and bw > 0.0:
                    if not (math.isinf(b_cand[w]) and b_cand[w] > 0.0):
                        return False
                elif math.isfinite(bw) and b_cand[w] < bw - 1.0e-9:
                    return False

            return True

        for cand_id in viable_ids:
            cs_cand = status_by_id[cand_id]
            if cs_cand.min_p_van < block_threshold and cs_cand.min_p_eng < block_threshold:
                continue
            if any(_in_cooldown(edge_last_emg_blocked_t, e) for e in corr_by_id[cand_id].edges):
                continue
            rem_ids = [j for j in viable_ids if j != cand_id]
            rem_caps = [status_by_id[j].clearable_capacity_veh for j in rem_ids]
            rem_probs = [status_by_id[j].survival_prob_civ for j in rem_ids]
            p_clear = exact_poisson_binomial_clearance_prob(rem_caps, rem_probs, dem_rem)

            # Check topological & buffered connectivity for active origins + mid-transit CTM vehicles
            if p_clear >= gate_threshold - 1.0e-12:
                if not _candidate_preserves_connectivity(cand_id):
                    p_clear = 0.0

            if cand_id == prev_reserved_corridor_id:
                prev_prob = p_clear
                if p_clear >= gate_threshold - 1.0e-12:
                    prev_still_valid = True

            if p_clear >= gate_threshold - 1.0e-12:
                if best_cid is None or (p_clear > best_prob + 1.0e-9) or (
                    abs(p_clear - best_prob) <= 1.0e-9 and cs_cand.bottleneck_cap_vps > status_by_id[best_cid].bottleneck_cap_vps
                ):
                    best_cid = cand_id
                    best_prob = p_clear
            elif best_cid is None and p_clear > best_prob:
                best_prob = p_clear

    # Automatic release rule + stability preservation
    released_prev = False
    release_reason: str | None = None
    chosen_cid: int | None = None
    chosen_prob = best_prob

    if prev_reserved_corridor_id is not None:
        if civ_exit_lost_mid_evac and not prev_still_valid:
            released_prev = True
            release_reason = "civilian_exit_blocked_mid_evacuation"
        elif not prev_still_valid:
            released_prev = True
            release_reason = "clearance_prob_below_threshold"

    if best_cid is not None:
        if prev_reserved_corridor_id is not None and prev_still_valid and not civ_exit_lost_mid_evac:
            chosen_cid = prev_reserved_corridor_id
            chosen_prob = prev_prob
        elif prev_reserved_corridor_id is not None and civ_exit_lost_mid_evac and not prev_still_valid:
            # Release immediately upon mid-evacuation exit loss; do not jump-reserve if unstable
            chosen_cid = None
            chosen_prob = prev_prob
        else:
            chosen_cid = best_cid
            chosen_prob = best_prob

    gate_passed = chosen_cid is not None

    # Build emergency priority edge sets
    reserved_edges_set: set[int] = set()
    if gate_passed and chosen_cid is not None:
        c_res = corr_by_id[chosen_cid]
        reserved_edges_set.update(c_res.edges)
        reserved_edges_set.update(c_res.reverse_edges)

    # Contraflow inbound lanes: opposing lanes of outbound corridors / loaded outbound edges
    # (never removes outbound civilian lanes; strictly uses opposing inbound lanes!)
    contraflow_set: set[int] = set()
    outbound_sources = set(loaded_outbound_edges)
    for c in corridors:
        outbound_sources.update(c.edges)
    for e in outbound_sources:
        rv = graph.reverse_edge[e]
        if rv is None or rv == e or not (0 <= rv < E):
            continue
        if _in_cooldown(edge_last_emg_blocked_t, int(rv)):
            continue
        st_rv = hazard_states.get(rv)
        if st_rv is None or st_rv.p_passable_van >= block_threshold or st_rv.p_passable_eng >= block_threshold:
            contraflow_set.add(int(rv))

    # Corridors/edges thermally blocked for CIV (> 2.5 kW/m^2 or debris) yet passable for VAN/ENG
    thermal_emg_set: set[int] = set()
    for e, st in hazard_states.items():
        ei = int(e)
        if _in_cooldown(edge_last_emg_blocked_t, ei):
            continue
        if st.is_thermally_passable_for_emergency(threshold=block_threshold):
            thermal_emg_set.add(ei)

    return EmergencyGateDecision(
        t_eval_s=t_eval,
        gate_passed=gate_passed,
        reserved_corridor_id=chosen_cid,
        reserved_corridor_name=corr_by_id[chosen_cid].name if chosen_cid is not None else None,
        remaining_civ_clearance_prob=round(float(chosen_prob), 6),
        gate_threshold=float(gate_threshold),
        remaining_demand_veh=round(dem_rem, 2),
        viable_civ_corridors_count=len(viable_ids),
        total_enumerated_corridors=len(statuses),
        released_previous_reservation=released_prev,
        release_reason=release_reason,
        reserved_edges=frozenset(reserved_edges_set),
        contraflow_inbound_edges=frozenset(contraflow_set),
        thermal_emergency_only_edges=frozenset(thermal_emg_set),
        corridor_statuses=tuple(statuses),
    )


# ---------------------------------------------------------------------------
# 5. Dynamic Dispersed Router (Backend-Agnostic Layer 3 Core)
# ---------------------------------------------------------------------------

class DynamicEvacuationRouter:
    """Backend-agnostic dynamic evacuation router supporting S1, S2, S3, and S4.

    Operates directly on any `DynamicGraph` and any `EdgeHazardState` map without
    importing Layer 1 sensors or Layer 2 physics internals.
    """

    def __init__(
        self,
        graph: DynamicGraph,
        origin_demand_veh: Mapping[int, float],
        shelters: Sequence[int],
        *,
        strategy: str = "S3",
        corridors: Sequence[ExitCorridor] | None = None,
        cfg: RouterConfig = RouterConfig(),
        allowed_edges: frozenset[int] | None = None,
        core_origins: Sequence[int] | None = None,
        capacity_scale: float = 1.0,
        free_flow_speed_scale: float = 1.0,
        traffic_realism: Any | None = None,
    ) -> None:
        if strategy not in VALID_STRATEGIES:
            raise ValueError(f"Unknown strategy={strategy!r}; expected {sorted(VALID_STRATEGIES)}")
        if not math.isfinite(capacity_scale) or not (0.1 <= float(capacity_scale) <= 2.0):
            raise ValueError(f"capacity_scale must be finite in [0.1, 2.0], got {capacity_scale}")
        if not math.isfinite(free_flow_speed_scale) or not (0.25 <= float(free_flow_speed_scale) <= 2.0):
            raise ValueError(f"free_flow_speed_scale must be finite in [0.25, 2.0], got {free_flow_speed_scale}")
        self.capacity_scale = float(capacity_scale)
        self.free_flow_speed_scale = float(free_flow_speed_scale)
        self.graph = graph
        self.strategy = strategy
        self.cfg = cfg
        self.shelters = sorted({int(s) for s in shelters if 0 <= int(s) < graph.n_nodes})
        self.shelter_set = set(self.shelters)
        self.allowed_edges = allowed_edges

        self.origin_demand_veh: dict[int, float] = {
            int(o): float(d)
            for o, d in origin_demand_veh.items()
            if float(d) > 0.0 and 0 <= int(o) < graph.n_nodes and int(o) not in self.shelter_set
        }
        self.origins = sorted(self.origin_demand_veh.keys())
        self.total_initial_demand_veh = float(sum(self.origin_demand_veh.values()))

        # Enumerate spatially distinct / edge-disjoint exit corridors before routing
        if corridors is not None:
            self.corridors = list(corridors)
        else:
            self.corridors = enumerate_exit_corridors(
                graph,
                self.origins,
                self.shelters,
                max_corridors=cfg.max_corridors,
                core_origins=core_origins,
                allowed_edges=allowed_edges,
            )

        # Edge-to-corridor lookup for corridor telemetry & flow shares
        self.edge_to_corridor: dict[int, int] = {}
        for c in self.corridors:
            for e in c.edges:
                self.edge_to_corridor[e] = c.corridor_id

        # Precompute static edge arrays for vectorized cost assembly
        E = graph.n_edges
        self.D_free = np.maximum(1.0, np.asarray(graph.D, dtype=float))
        if self.free_flow_speed_scale != 1.0:
            self.D_free = self.D_free / self.free_flow_speed_scale
        self.length_m = np.maximum(1.0, np.asarray(graph.length_m, dtype=float))
        self.norm_len = np.maximum(0.25, self.length_m / 350.0)
        _lane_ov_r = traffic_realism.edge_lanes if (traffic_realism is not None and getattr(traffic_realism, "edge_lanes", None) is not None) else None
        if _lane_ov_r is not None:
            self.cap_vps = np.array([_lane_ov_r.capacity_vps_for_edge(graph, e) for e in range(E)], dtype=float)
        else:
            self.cap_vps = np.array([edge_capacity_vps(graph, e) for e in range(E)], dtype=float)
        if self.capacity_scale != 1.0:
            self.cap_vps = self.cap_vps * self.capacity_scale
        self.cap_mob_veh = np.maximum(1.0, self.cap_vps * float(cfg.mobilization_horizon_s))
        self.base_disallowed = np.zeros(E, dtype=bool)
        if allowed_edges is not None:
            self.base_disallowed[:] = True
            for e in allowed_edges:
                self.base_disallowed[e] = False

        # Partition each origin into `n_cohorts` routing cohorts for dispersed load balancing
        # (S1 and S2 use 1 cohort/origin since they do not spatially disperse)
        n_batches = cfg.n_dispersion_batches if strategy in ("S3", "S4") else 1
        self.n_batches = max(1, int(n_batches))
        self.cohorts: dict[tuple[int, int], CohortRouteState] = {}
        self.batch_cohorts: list[list[tuple[int, int]]] = [[] for _ in range(self.n_batches)]

        for o in self.origins:
            dem = self.origin_demand_veh[o]
            if self.n_batches == 1:
                k_cnt = 1
            else:
                # Split large/synthetic origins cleanly across batches so even a 1-origin
                # multi-exit graph disperses smoothly while preserving per-cohort hysteresis
                k_cnt = self.n_batches if len(self.origins) <= 20 else min(self.n_batches, max(2, int(round(dem / 80.0))))
                k_cnt = max(1, min(self.n_batches, k_cnt))
            share = 1.0 / float(k_cnt)
            for k in range(k_cnt):
                ckey = (o, k)
                self.cohorts[ckey] = CohortRouteState(origin_node=o, cohort_idx=k, demand_share=share)
                # Interleave origins across batches for balanced dispersion
                b_idx = (k + (o % self.n_batches)) % self.n_batches
                self.batch_cohorts[b_idx].append(ckey)

        self._prev_reserved_cid: int | None = None
        self._prev_viable_cids: frozenset[int] | None = None
        self._corridor_last_blocked_t: dict[int, float] = {}
        self._edge_last_blocked_t: dict[int, float] = {}
        self._edge_last_emg_blocked_t: dict[int, float] = {}
        self._static_initialized = False

    def _corridor_for_path(self, edges: Sequence[int]) -> int | None:
        if not edges or not self.edge_to_corridor:
            return None
        cnt = Counter(self.edge_to_corridor[e] for e in edges if e in self.edge_to_corridor)
        return cnt.most_common(1)[0][0] if cnt else None

    def _path_cost(self, edges: Sequence[int], edge_cost: np.ndarray, blocked: np.ndarray) -> float:
        if not edges:
            return math.inf
        tot = 0.0
        for e in edges:
            if blocked[e]:
                return math.inf
            c = float(edge_cost[e])
            if not math.isfinite(c):
                return math.inf
            tot += c
        return tot

    def compute_routing_update(
        self,
        t_eval_s: float,
        hazard_states: Mapping[int, EdgeHazardState],
        *,
        live_ctm_mult: np.ndarray | None = None,
        remaining_origin_demand_veh: Mapping[int, float] | None = None,
        rem_evac_interval_s: float | None = None,
        extra_in_network_demand_veh: float = 0.0,
        in_network_occupied_nodes: Sequence[int] = (),
        occupied_nodes_by_corridor: Mapping[int, Sequence[int]] | None = None,
    ) -> RoutingUpdateReport:
        """Compute one dynamic routing update at tick `t_eval_s` (single-core timed)."""
        t0_wall = time.perf_counter()
        E = self.graph.n_edges
        cfg = self.cfg
        t_eval = float(t_eval_s)
        mono_viol = count_monotonicity_violations(hazard_states)

        rem_dem_map = (
            {o: float(remaining_origin_demand_veh.get(o, 0.0)) for o in self.origins}
            if remaining_origin_demand_veh is not None
            else dict(self.origin_demand_veh)
        )
        active_origins = [o for o in self.origins if rem_dem_map.get(o, 0.0) > 1.0e-6]
        total_rem_dem = float(sum(rem_dem_map.get(o, 0.0) for o in active_origins)) + max(
            0.0, float(extra_in_network_demand_veh)
        )

        # S1: Static shortest-path routing (computed once at t = 0, never switches)
        if self.strategy == "S1":
            if not self._static_initialized:
                _, nxt = _reverse_multi_source_dijkstra(
                    self.graph, self.shelters, self.D_free, self.base_disallowed
                )
                for ckey, cst in self.cohorts.items():
                    path = _trace_path(self.graph, cst.origin_node, nxt, self.shelter_set)
                    cst.edges = path
                    cst.corridor_id = self._corridor_for_path(path)
                    cst.last_switch_t = t_eval
                self._static_initialized = True
            corr_veh: dict[int, float] = defaultdict(float)
            routes_out: dict[tuple[int, int], tuple[int, ...]] = {}
            for ckey, cst in self.cohorts.items():
                routes_out[ckey] = cst.edges
                d_c = rem_dem_map.get(cst.origin_node, 0.0) * cst.demand_share
                if cst.corridor_id is not None and d_c > 0.0:
                    corr_veh[cst.corridor_id] += d_c
            return RoutingUpdateReport(
                t_eval_s=t_eval,
                strategy="S1",
                wall_s=round(time.perf_counter() - t0_wall, 5),
                n_active_cohorts=len(routes_out),
                switches_this_tick=0,
                last_exit_protection_count=0,
                false_last_exit_lockouts=0,
                requires_human_review=False,
                monotonicity_violations=mono_viol,
                gate_decision=None,
                cohort_routes=routes_out,
                corridor_assigned_veh=dict(corr_veh),
            )

        # Extract per-edge arrays from Layer 2 EdgeHazardState
        ctm_m = np.ones(E, dtype=float) if live_ctm_mult is None else np.maximum(1.0, np.asarray(live_ctm_mult, dtype=float))
        p_civ = np.ones(E, dtype=float)
        p_spot = np.zeros(E, dtype=float)
        spd_civ = np.ones(E, dtype=float)
        avoid_civ = np.zeros(E, dtype=bool)
        hard_overlap = np.zeros(E, dtype=bool)
        coarse_unc = np.zeros(E, dtype=bool)
        tel_obs = np.ones(E, dtype=bool)
        t_blk_est = np.full(E, math.inf, dtype=float)
        any_edge_hr = False

        for e, st in hazard_states.items():
            if 0 <= e < E:
                p_civ[e] = st.p_passable_civ
                p_spot[e] = st.p_spot
                spd_civ[e] = st.speed_factor
                avoid_civ[e] = st.avoid_band_civ
                hard_overlap[e] = st.hard_fire_overlap
                coarse_unc[e] = st.coarse_uncertainty_only
                tel_obs[e] = st.telemetry_observed
                if st.t_block_est_s is not None:
                    t_blk_est[e] = float(st.t_block_est_s)
                if st.requires_human_review:
                    any_edge_hr = True

        # S2: Congestion-only dynamic routing (Waze-style: hazard-blind except hard fire overlap)
        if self.strategy == "S2":
            blk_s2 = self.base_disallowed | hard_overlap
            cost_s2 = self.D_free * ctm_m
            _, nxt = _reverse_multi_source_dijkstra(self.graph, self.shelters, cost_s2, blk_s2)
            fallback_nxt_s2: np.ndarray | None = None
            switches = 0
            corr_veh = defaultdict(float)
            routes_out = {}
            for ckey, cst in self.cohorts.items():
                cand = _trace_path(self.graph, cst.origin_node, nxt, self.shelter_set)
                if not cand:
                    if cst.edges:
                        cand = cst.edges
                    else:
                        # Fallback to congested shortest path without hard-overlap exclusion so
                        # origin demand still enters the physical CTM road network honestly
                        if fallback_nxt_s2 is None:
                            _, fallback_nxt_s2 = _reverse_multi_source_dijkstra(
                                self.graph, self.shelters, cost_s2, self.base_disallowed
                            )
                        cand = _trace_path(self.graph, cst.origin_node, fallback_nxt_s2, self.shelter_set)
                if cand != cst.edges:
                    if cst.edges:
                        switches += 1
                        cst.switches_count += 1
                    cst.edges = cand
                    cst.corridor_id = self._corridor_for_path(cand)
                    cst.last_switch_t = t_eval
                routes_out[ckey] = cst.edges
                d_c = rem_dem_map.get(cst.origin_node, 0.0) * cst.demand_share
                if cst.corridor_id is not None and d_c > 0.0:
                    corr_veh[cst.corridor_id] += d_c
            return RoutingUpdateReport(
                t_eval_s=t_eval,
                strategy="S2",
                wall_s=round(time.perf_counter() - t0_wall, 5),
                n_active_cohorts=len(routes_out),
                switches_this_tick=switches,
                last_exit_protection_count=0,
                false_last_exit_lockouts=0,
                requires_human_review=False,
                monotonicity_violations=mono_viol,
                gate_decision=None,
                cohort_routes=routes_out,
                corridor_assigned_veh=dict(corr_veh),
            )

        # S3 & S4: Dispersed hazard-aware dynamic routing (+ 2-stage emergency gate for S4)
        blk_confirmed = self.base_disallowed | ((p_civ < cfg.block_threshold) & tel_obs & (~coarse_unc))
        blk_coarse = (p_civ < cfg.block_threshold) & ((~tel_obs) | coarse_unc)
        blk_strict = blk_confirmed | blk_coarse

        # S4: Run 2-stage probabilistic emergency-corridor activation gate BEFORE civilian routing
        gate_dec: EmergencyGateDecision | None = None
        reserved_mask = np.zeros(E, dtype=bool)
        if self.strategy == "S4":
            loaded_edges = {e for cst in self.cohorts.values() for e in cst.edges}
            rem_evac = (
                float(rem_evac_interval_s)
                if rem_evac_interval_s is not None
                else max(600.0, float(cfg.evac_clearance_horizon_s) - t_eval)
            )
            # Record raw blocked edges & corridors causally for burnout-reopen cooldown
            for e_hz, st_hz in hazard_states.items():
                ei = int(e_hz)
                if 0 <= ei < E:
                    if st_hz.p_passable_civ < cfg.block_threshold:
                        self._edge_last_blocked_t[ei] = t_eval
                    if (
                        st_hz.p_passable_van < cfg.block_threshold
                        and st_hz.p_passable_eng < cfg.block_threshold
                    ):
                        self._edge_last_emg_blocked_t[ei] = t_eval
            for c_obj in self.corridors:
                if not c_obj.edges:
                    continue
                if any(
                    (e in hazard_states) and (hazard_states[e].p_passable_civ < cfg.block_threshold)
                    for e in c_obj.edges
                ):
                    self._corridor_last_blocked_t[c_obj.corridor_id] = t_eval

            gate_dec = evaluate_emergency_corridor_gate(
                self.graph,
                self.corridors,
                hazard_states,
                active_origins,
                self.shelters,
                total_rem_dem,
                t_eval,
                rem_evac,
                gate_threshold=cfg.gate_prob_threshold,
                block_threshold=cfg.block_threshold,
                prev_reserved_corridor_id=self._prev_reserved_cid,
                prev_viable_corridor_ids=self._prev_viable_cids,
                base_blocked_mask=blk_strict,
                loaded_outbound_edges=loaded_edges,
                lag_safety_buffer_s=cfg.lag_safety_buffer_s,
                survival_margin_discount=cfg.survival_margin_discount,
                corridor_last_blocked_t=self._corridor_last_blocked_t if cfg.lag_safety_buffer_s > 0.0 else None,
                edge_last_blocked_t=self._edge_last_blocked_t if cfg.lag_safety_buffer_s > 0.0 else None,
                edge_last_emg_blocked_t=self._edge_last_emg_blocked_t if cfg.lag_safety_buffer_s > 0.0 else None,
                in_network_occupied_nodes=in_network_occupied_nodes,
                occupied_nodes_by_corridor=occupied_nodes_by_corridor,
                hold_horizon_s=cfg.gate_hold_horizon_s,
                capacity_scale=self.capacity_scale,
            )
            self._prev_reserved_cid = gate_dec.reserved_corridor_id
            self._prev_viable_cids = frozenset(
                cs.corridor_id for cs in gate_dec.corridor_statuses if cs.viable_civ
            )
            if gate_dec.gate_passed and gate_dec.reserved_corridor_id is not None:
                for c in self.corridors:
                    if c.corridor_id == gate_dec.reserved_corridor_id:
                        for e in c.edges:
                            reserved_mask[e] = True
                        break

        blk_routing = blk_strict | reserved_mask

        # Base non-load edge cost components (live CTM + hazard survival risk + avoid band + causal ETA)
        eff_spd = np.where(spd_civ > 0.15, spd_civ, 0.15)
        tau_live = self.D_free * ctm_m / eff_spd
        risk_term = cfg.lambda_risk_s * self.norm_len * (-np.log(np.maximum(cfg.eps_prob, p_civ)))
        avoid_intensity = np.where(
            avoid_civ,
            np.clip((cfg.avoid_threshold - p_civ) / max(1.0e-6, cfg.avoid_threshold - cfg.block_threshold), 0.0, 1.0),
            0.0,
        )
        avoid_term = cfg.lambda_avoid_s * self.norm_len * avoid_intensity
        eta_rem = np.maximum(0.0, t_blk_est - t_eval)
        eta_urg = np.where(
            np.isfinite(t_blk_est) & (eta_rem < cfg.eta_lookahead_s),
            1.0 - eta_rem / max(1.0, cfg.eta_lookahead_s),
            0.0,
        )
        eta_term = cfg.lambda_eta_s * self.norm_len * eta_urg
        base_edge_cost = tau_live + risk_term + avoid_term + eta_term
        hazard_exposed_mask = (p_civ < 0.95) | (p_spot > 0.01)

        # Incremental dispersed batch assignment with route-switch hysteresis
        load_veh = np.zeros(E, dtype=float)
        switches = 0
        last_exit_protected_cohorts = 0
        false_lockouts = 0
        req_hr = False
        denom_tot_dem = max(1.0, total_rem_dem)

        # Lazy recovery tree for Last-Exit Protection (re-admits coarse-uncertainty edges only)
        recovery_nxt: np.ndarray | None = None
        recovery_blk = blk_confirmed | reserved_mask
        # Maximum survival-margin objective: primary = -log(max(eps, p_civ)), tie-break = live travel time
        recovery_cost = (
            1000.0 * self.norm_len * (-np.log(np.maximum(cfg.eps_prob, p_civ)))
            + 0.01 * tau_live
        )

        # Pre-seed load from cohorts that are locked by dwell-time hysteresis (still safe & unreserved)
        locked_cohorts: set[tuple[int, int]] = set()
        for ckey, cst in self.cohorts.items():
            if not cst.edges:
                continue
            cur_still_valid = all(not blk_routing[e] for e in cst.edges)
            if cur_still_valid and (t_eval - cst.last_switch_t) < cfg.min_dwell_s - 1.0e-9:
                locked_cohorts.add(ckey)
                d_c = rem_dem_map.get(cst.origin_node, 0.0) * cst.demand_share
                if d_c > 0.0:
                    for e in cst.edges:
                        load_veh[e] += d_c

        for b_idx in range(self.n_batches):
            batch = self.batch_cohorts[b_idx]
            if not batch:
                continue
            # Build dispersed edge cost incorporating current cumulative shared-edge load
            load_ratio = load_veh / self.cap_mob_veh
            disp_mult = 1.0 + cfg.alpha_disp * np.power(load_ratio, cfg.gamma_disp)
            corr_pen = np.where(
                hazard_exposed_mask,
                cfg.beta_corr * self.D_free * (load_veh / denom_tot_dem),
                0.0,
            )
            step_cost = base_edge_cost + tau_live * (disp_mult - 1.0) + corr_pen

            _, nxt = _reverse_multi_source_dijkstra(self.graph, self.shelters, step_cost, blk_routing)

            for ckey in batch:
                cst = self.cohorts[ckey]
                d_c = rem_dem_map.get(cst.origin_node, 0.0) * cst.demand_share
                if ckey in locked_cohorts:
                    continue

                cand = _trace_path(self.graph, cst.origin_node, nxt, self.shelter_set)
                used_last_exit = False

                # Last-Exit Protection Rule: NEVER hard-block final remaining exit on coarse uncertainty!
                if not cand:
                    if recovery_nxt is None:
                        _, recovery_nxt = _reverse_multi_source_dijkstra(
                            self.graph, self.shelters, recovery_cost, recovery_blk
                        )
                    cand = _trace_path(self.graph, cst.origin_node, recovery_nxt, self.shelter_set)
                    if cand:
                        used_last_exit = True
                        last_exit_protected_cohorts += 1
                        req_hr = True
                    else:
                        # Check if a coarse-only lockout occurred even with confirmed edges open
                        if _verify_all_origins_connected(self.graph, [cst.origin_node], self.shelters, blk_confirmed):
                            # Emergency fallback: release reserved edges for this disconnected origin too
                            _, rec2 = _reverse_multi_source_dijkstra(
                                self.graph, self.shelters, recovery_cost, blk_confirmed
                            )
                            cand = _trace_path(self.graph, cst.origin_node, rec2, self.shelter_set)
                            if cand:
                                used_last_exit = True
                                last_exit_protected_cohorts += 1
                                req_hr = True
                            else:
                                false_lockouts += 1

                if not cand:
                    # Physically surrounded by confirmed burnover (no coarse-only exit exists)
                    continue

                cst.protected_last_exit = used_last_exit
                if not cst.edges:
                    cst.edges = cand
                    cst.corridor_id = self._corridor_for_path(cand)
                    cst.last_switch_t = t_eval
                else:
                    cur_blocked_or_reserved = any(
                        (blk_confirmed[e] if used_last_exit else blk_routing[e]) for e in cst.edges
                    )
                    if cur_blocked_or_reserved:
                        # Mandatory immediate reroute (bypass hysteresis)
                        if cand != cst.edges:
                            switches += 1
                            cst.switches_count += 1
                            cst.edges = cand
                            cst.corridor_id = self._corridor_for_path(cand)
                            cst.last_switch_t = t_eval
                    elif cand != cst.edges:
                        dwell_ok = (t_eval - cst.last_switch_t) >= cfg.min_dwell_s - 1.0e-9
                        active_blk = recovery_blk if used_last_exit else blk_routing
                        active_cost = recovery_cost if used_last_exit else step_cost
                        j_cur = self._path_cost(cst.edges, active_cost, active_blk)
                        j_cand = self._path_cost(cand, active_cost, active_blk)
                        if dwell_ok and j_cand <= (1.0 - cfg.switch_threshold_frac) * j_cur:
                            switches += 1
                            cst.switches_count += 1
                            cst.edges = cand
                            cst.corridor_id = self._corridor_for_path(cand)
                            cst.last_switch_t = t_eval

                if d_c > 0.0:
                    for e in cst.edges:
                        load_veh[e] += d_c

        corr_veh = defaultdict(float)
        routes_out = {}
        for ckey, cst in self.cohorts.items():
            routes_out[ckey] = cst.edges
            d_c = rem_dem_map.get(cst.origin_node, 0.0) * cst.demand_share
            if cst.corridor_id is not None and d_c > 0.0:
                corr_veh[cst.corridor_id] += d_c

        if any_edge_hr and last_exit_protected_cohorts > 0:
            req_hr = True
        elif any(
            hazard_states[e].requires_human_review
            for edges in routes_out.values()
            for e in edges
            if e in hazard_states
        ):
            req_hr = True

        return RoutingUpdateReport(
            t_eval_s=t_eval,
            strategy=self.strategy,
            wall_s=round(time.perf_counter() - t0_wall, 5),
            n_active_cohorts=len(routes_out),
            switches_this_tick=switches,
            last_exit_protection_count=last_exit_protected_cohorts,
            false_last_exit_lockouts=false_lockouts,
            requires_human_review=req_hr,
            monotonicity_violations=mono_viol,
            gate_decision=gate_dec,
            cohort_routes=routes_out,
            corridor_assigned_veh=dict(corr_veh),
        )


# ---------------------------------------------------------------------------
# 6. Shared Dynamic Hydrodynamic CTM Network & Simulator (Identical Across S1-S4)
# ---------------------------------------------------------------------------

def build_shared_dynamic_ctm_network(
    graph: DynamicGraph,
    origin_demand_veh: Mapping[int, float],
    shelters: Sequence[int],
    corridors: Sequence[ExitCorridor],
    *,
    dt_s: int = CTM_DT_S,
    target_cell_len_m: float = TARGET_CELL_LENGTH_M,
    extra_monitor_edges: Sequence[int] | None = None,
    background_corridor_paths: Mapping[int, Sequence[int]] | None = None,
    traffic_realism: Any | None = None,
) -> SharedDynamicCTMNetwork:
    """Build a shared ~350 m contracted CTM cell mesh spanning all candidate egress routes.

    Covers: (a) all S1 shortest paths, (b) 4 spatial shelter-sector escape trees,
    (c) 6 load-dispersed alternative trees, and (d) all enumerated exit corridors
    (plus full graph coverage for small networks E <= 2000). Identical across S1-S4!
    """
    N = graph.n_nodes
    E = graph.n_edges
    sh_list = sorted({int(s) for s in shelters if 0 <= int(s) < N})
    sh_set = set(sh_list)
    origins = sorted({int(o) for o, d in origin_demand_veh.items() if float(d) > 0.0 and int(o) not in sh_set})

    if not origins or not sh_list or E == 0:
        return SharedDynamicCTMNetwork(
            cells=[], edge_to_cell={}, allowed_edges=frozenset(),
            static_out_neighbors=[], fallback_adj_out=[], dt_s=dt_s, H=graph.H, n_candidate_edges=0,
        )

    D_free = np.maximum(1.0, np.asarray(graph.D, dtype=float))
    no_blk = np.zeros(E, dtype=bool)
    _lane_ov = traffic_realism.edge_lanes if (traffic_realism is not None and getattr(traffic_realism, "edge_lanes", None) is not None) else None
    if _lane_ov is not None:
        cap_mob = np.maximum(1.0, np.array([_lane_ov.capacity_vps_for_edge(graph, e) * 3600.0 for e in range(E)], dtype=float))
    else:
        cap_mob = np.maximum(1.0, np.array([edge_capacity_vps(graph, e) * 3600.0 for e in range(E)], dtype=float))

    cand_edges: set[int] = set()
    cand_turns: dict[tuple[int, int], float] = defaultdict(float)
    origin_entry_edges: set[int] = set()

    def _add_path(path: Sequence[int], weight: float = 1.0) -> None:
        if not path:
            return
        origin_entry_edges.add(int(path[0]))
        for idx, e in enumerate(path):
            cand_edges.add(int(e))
            if idx > 0:
                prev_e = int(path[idx - 1])
                if graph.reverse_edge[prev_e] != e:
                    cand_turns[(prev_e, int(e))] += weight

    # (a) Primary shortest paths (exact S1 routes)
    _, nxt0 = _reverse_multi_source_dijkstra(graph, sh_list, D_free, no_blk)
    primary_turns: dict[tuple[int, int], float] = defaultdict(float)
    for o in origins:
        p = _trace_path(graph, o, nxt0, sh_set)
        w = max(1.0, float(origin_demand_veh[o]))
        _add_path(p, w)
        for idx in range(1, len(p)):
            primary_turns[(p[idx - 1], p[idx])] += w

    # (b) All enumerated exit corridors
    for c in corridors:
        _add_path(c.edges, 10.0)

    # (c) Spatial shelter-sector trees (4 quadrants when coordinates exist, else 2 halves)
    if len(sh_list) >= 2:
        if graph.node_xy is not None:
            xs = [graph.node_xy[s][0] for s in sh_list]
            ys = [graph.node_xy[s][1] for s in sh_list]
            mx, my = float(np.median(xs)), float(np.median(ys))
            sectors = [
                [s for s in sh_list if graph.node_xy[s][0] <= mx and graph.node_xy[s][1] <= my],
                [s for s in sh_list if graph.node_xy[s][0] <= mx and graph.node_xy[s][1] > my],
                [s for s in sh_list if graph.node_xy[s][0] > mx and graph.node_xy[s][1] <= my],
                [s for s in sh_list if graph.node_xy[s][0] > mx and graph.node_xy[s][1] > my],
            ]
            sectors = [sec for sec in sectors if sec]
        else:
            mid = len(sh_list) // 2
            sectors = [sh_list[:mid], sh_list[mid:]]
        for sec in sectors:
            _, nxt_s = _reverse_multi_source_dijkstra(graph, sec, D_free, no_blk)
            for o in origins:
                _add_path(_trace_path(graph, o, nxt_s, sh_set), 0.5)

    # (d) 6 incremental load-penalized dispersed trees (discovers all major arterial bypasses)
    load = np.zeros(E, dtype=float)
    for _ in range(6):
        c_disp = D_free * (1.0 + 3.0 * np.power(load / cap_mob, 2.0))
        _, nxt_d = _reverse_multi_source_dijkstra(graph, sh_list, c_disp, no_blk)
        for o in origins:
            p = _trace_path(graph, o, nxt_d, sh_set)
            _add_path(p, 0.5)
            w = float(origin_demand_veh[o]) / 6.0
            for e in p:
                load[e] += w

    # (e) For small synthetic graphs (E <= 2000), include every edge that can reach a shelter
    if E <= 2000:
        dist_sh, _ = _reverse_multi_source_dijkstra(graph, sh_list, D_free, no_blk)
        for e in range(E):
            if math.isfinite(dist_sh[graph.head[e]]):
                cand_edges.add(e)
        for e1 in list(cand_edges):
            u_end = graph.head[e1]
            if u_end in sh_set:
                continue
            for e2 in graph.out[u_end]:
                if e2 in cand_edges and graph.reverse_edge[e1] != e2:
                    cand_turns[(e1, e2)] += 0.1

    # (f) Optional monitored sensor edges (e.g., matched PeMS loop detectors)
    if extra_monitor_edges:
        for e_mon_raw in extra_monitor_edges:
            e_mon = int(e_mon_raw)
            if 0 <= e_mon < E:
                cand_edges.add(e_mon)
                tail_path = _trace_path(graph, graph.head[e_mon], nxt0, sh_set)
                if tail_path:
                    _add_path([e_mon, *tail_path], 0.25)

    # (g) Optional regional background freeway corridor paths (Exp 15 opt-in; default None -> bit-exact)
    if background_corridor_paths is None and traffic_realism is not None:
        _rp_bg = getattr(traffic_realism, "ramp_profile", None)
        if _rp_bg is not None:
            background_corridor_paths = _rp_bg.combined_corridor_paths()
    if background_corridor_paths:
        for e_entry_raw, bg_edges in background_corridor_paths.items():
            clean_bg = [int(e_b) for e_b in bg_edges if 0 <= int(e_b) < E]
            if clean_bg:
                origin_entry_edges.add(int(e_entry_raw))
                _add_path(clean_bg, 0.25)

    # (h) Optional SW2 mid-corridor on-ramp/off-ramp & transit-bus cell split boundaries
    rail_hub_nodes_build: set[int] = set()
    bus_only_turns: set[tuple[int, int]] = set()
    if traffic_realism is not None:
        _rp = getattr(traffic_realism, "ramp_profile", None)
        if _rp is not None:
            for e_r in getattr(_rp, "mid_onramp_inflow_vph", ()):
                ei_r = int(e_r)
                if 0 <= ei_r < E:
                    origin_entry_edges.add(ei_r)
                    cand_edges.add(ei_r)
            for e_r in getattr(_rp, "mid_offramp_exit_frac", ()):
                ei_r = int(e_r)
                if 0 <= ei_r < E:
                    origin_entry_edges.add(ei_r)
                    cand_edges.add(ei_r)
        _mm = getattr(traffic_realism, "multimodal", None)
        if _mm is not None and getattr(_mm, "rail_shuttle", None) is not None:
            for _rh in _mm.rail_shuttle.hub_nodes:
                if 0 <= int(_rh) < N:
                    rail_hub_nodes_build.add(int(_rh))
        if _mm is not None and getattr(_mm, "transit_bus", None) is not None:
            _bus_targets = sorted(sh_set | rail_hub_nodes_build) if rail_hub_nodes_build else sh_list
            _bus_tset = set(_bus_targets)
            if rail_hub_nodes_build:
                _, _nxt_bus_b = _reverse_multi_source_dijkstra(graph, _bus_targets, D_free, no_blk)
            else:
                _nxt_bus_b = nxt0
            for h_node in _mm.transit_bus.hub_demand_buses:
                hn = int(h_node)
                if 0 <= hn < N and hn not in _bus_tset:
                    p_h = _trace_path(graph, hn, _nxt_bus_b, _bus_tset)
                    if p_h:
                        # Keep bus-to-rail feeder turns out of civilian cand_turns so civilian
                        # cars never divert onto non-shelter bus/rail dead-end branches.
                        origin_entry_edges.add(int(p_h[0]))
                        for idx_b, eb in enumerate(p_h):
                            cand_edges.add(int(eb))
                            if idx_b > 0:
                                prev_eb = int(p_h[idx_b - 1])
                                if graph.reverse_edge[prev_eb] != eb:
                                    bus_only_turns.add((prev_eb, int(eb)))

    active_edges = sorted(cand_edges)
    out_active: dict[int, list[int]] = {e: [] for e in active_edges}
    in_active: dict[int, list[int]] = {e: [] for e in active_edges}
    for (e1, e2), w in cand_turns.items():
        if w > 0.0 and e1 in out_active and e2 in in_active:
            out_active[e1].append(e2)
            in_active[e2].append(e1)
    for e1, e2 in bus_only_turns:
        if e1 in out_active and e2 in in_active:
            out_active[e1].append(e2)
            in_active[e2].append(e1)
    for e in active_edges:
        out_active[e] = sorted(set(out_active[e]))
        in_active[e] = sorted(set(in_active[e]))

    # Corridor membership boundary breaks
    edge_to_cid: dict[int, int] = {}
    for c in corridors:
        for e in c.edges:
            edge_to_cid[e] = c.corridor_id

    def _edge_block(e: int) -> int:
        return graph.B[e][0][0] if graph.B[e] else INF_TIME

    visited: set[int] = set()
    cells: list[CTMCell] = []
    edge_to_cell: dict[int, int] = {}

    def _is_chain_start(e: int) -> bool:
        if len(in_active[e]) != 1:
            return True
        if e in origin_entry_edges:
            return True
        p = in_active[e][0]
        if len(out_active[p]) != 1:
            return True
        if graph.head[p] in sh_set or graph.head[p] in rail_hub_nodes_build:
            return True
        if edge_to_cid.get(p) != edge_to_cid.get(e):
            return True
        return False

    start_order = [e for e in active_edges if _is_chain_start(e)] + [
        e for e in active_edges if not _is_chain_start(e)
    ]

    def _emit_cell(chain_edges: list[int]) -> int:
        cid = len(cells)
        tot_len = sum(max(1.0, float(graph.length_m[e])) for e in chain_edges)
        tot_dt = sum(max(1, int(graph.D[e])) for e in chain_edges)
        vf = max(4.0, min(30.0, tot_len / float(tot_dt)))
        wb = vf * WAVE_RATIO_W_OVER_VF
        if _lane_ov is not None:
            q_min = min(_lane_ov.capacity_vps_for_edge(graph, e) for e in chain_edges)
            lanes_min = min(_lane_ov.lanes_for_edge(graph, e) for e in chain_edges)
        else:
            q_min = min(edge_capacity_vps(graph, e) for e in chain_edges)
            lanes_min = min(edge_lanes(graph, e) for e in chain_edges)
        eff_len = max(tot_len, vf * float(dt_s))
        n_jam = max(4.0, K_JAM_VEH_PER_M_PER_LANE * lanes_min * eff_len)
        fb = min(_edge_block(e) for e in chain_edges)
        cls_rep = graph.edge_classes[chain_edges[0]] if graph.edge_classes else None
        end_n = graph.head[chain_edges[-1]]
        is_sink = (end_n in sh_set) and (len(out_active[chain_edges[-1]]) == 0)
        cells.append(
            CTMCell(
                cell_id=cid,
                edges=list(chain_edges),
                start_node=graph.tail[chain_edges[0]],
                end_node=end_n,
                length_m=tot_len,
                eff_length_m=eff_len,
                v_free_ms=vf,
                w_back_ms=wb,
                q_cap_vps=q_min,
                n_jam=n_jam,
                road_class=cls_rep,
                fire_block_s=fb,
                is_sink=is_sink,
            )
        )
        for e in chain_edges:
            edge_to_cell[e] = cid
        return cid

    for e0 in start_order:
        if e0 in visited:
            continue
        cur: int | None = e0
        buf: list[int] = []
        buf_len = 0.0
        buf_b0 = _edge_block(cur)
        cid0 = edge_to_cid.get(cur)
        while cur is not None and cur not in visited:
            visited.add(cur)
            elen = max(1.0, float(graph.length_m[cur]))
            buf.append(cur)
            buf_len += elen
            nxts = out_active[cur]
            if (
                len(nxts) != 1
                or graph.head[cur] in sh_set
                or graph.head[cur] in rail_hub_nodes_build
                or nxts[0] in visited
                or len(in_active[nxts[0]]) != 1
                or nxts[0] in origin_entry_edges
                or edge_to_cid.get(nxts[0]) != cid0
            ):
                _emit_cell(buf)
                break
            nxt = nxts[0]
            b_nxt = _edge_block(nxt)
            fire_jump = (
                (buf_b0 == INF_TIME) != (b_nxt == INF_TIME)
                or (buf_b0 < INF_TIME and abs(b_nxt - buf_b0) > 300)
            )
            lane_jump = (
                _lane_ov is not None
                and abs(_lane_ov.lanes_for_edge(graph, nxt) - _lane_ov.lanes_for_edge(graph, cur)) >= 0.99
            )
            if buf_len >= target_cell_len_m or fire_jump or lane_jump:
                _emit_cell(buf)
                buf = []
                buf_len = 0.0
                buf_b0 = b_nxt
            cur = nxt

    n_cells = len(cells)
    out_raw: list[dict[int, float]] = [{} for _ in range(n_cells)]
    prim_raw: list[dict[int, float]] = [{} for _ in range(n_cells)]
    for (e1, e2), w in cand_turns.items():
        c1 = edge_to_cell.get(e1)
        c2 = edge_to_cell.get(e2)
        if c1 is not None and c2 is not None and c1 != c2:
            out_raw[c1][c2] = out_raw[c1].get(c2, 0.0) + w
    for (e1, e2), w in primary_turns.items():
        c1 = edge_to_cell.get(e1)
        c2 = edge_to_cell.get(e2)
        if c1 is not None and c2 is not None and c1 != c2:
            prim_raw[c1][c2] = prim_raw[c1].get(c2, 0.0) + w

    static_out_neighbors: list[list[int]] = [[] for _ in range(n_cells)]
    fallback_adj_out: list[list[tuple[int, float]]] = [[] for _ in range(n_cells)]
    for c1 in range(n_cells):
        if cells[c1].end_node in sh_set:
            cells[c1].is_sink = True
            static_out_neighbors[c1] = []
            fallback_adj_out[c1] = []
            continue
        cells[c1].is_sink = False
        nbrs = sorted(out_raw[c1].keys())
        static_out_neighbors[c1] = nbrs
        src_map = prim_raw[c1] if prim_raw[c1] else out_raw[c1]
        tot = sum(src_map.values())
        if tot > 0.0:
            fallback_adj_out[c1] = [(c2, w / tot) for c2, w in sorted(src_map.items())]

    return SharedDynamicCTMNetwork(
        cells=cells,
        edge_to_cell=edge_to_cell,
        allowed_edges=frozenset(edge_to_cell.keys()),
        static_out_neighbors=static_out_neighbors,
        fallback_adj_out=fallback_adj_out,
        dt_s=dt_s,
        H=graph.H,
        n_candidate_edges=len(edge_to_cell),
    )


def _verify_fifo_strict(d_td: TimeDependentTravelTimes, sample_stride_s: int = 120) -> int:
    violations = 0
    for e, prof in d_td.profiles.items():
        if not is_strictly_fifo_knots(prof, d_td.step_s):
            violations += 1
            continue
        prev = d_td.arrival_time(e, 0)
        for t in range(sample_stride_s, d_td.H + 1, sample_stride_s):
            cur = d_td.arrival_time(e, t)
            if cur < prev:
                violations += 1
                break
            prev = cur
    return violations


def run_strategy_simulation(
    graph: DynamicGraph,
    origin_pop: Mapping[int, float],
    shelters: Sequence[int],
    hazard_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    *,
    strategy: str,
    adapter_name: str = "fixed_stream",
    corridors: Sequence[ExitCorridor] | None = None,
    shared_ctm: SharedDynamicCTMNetwork | None = None,
    origin_fire_s: Mapping[int, int] | None = None,
    cfg: RouterConfig = RouterConfig(),
    core_origins: Sequence[int] | None = None,
    monitor_edges: Sequence[int] | None = None,
    departure_weights_override: Sequence[float] | None = None,
    capacity_scale: float = 1.0,
    free_flow_speed_scale: float = 1.0,
    per_origin_departure_weights: Mapping[int, Sequence[float]] | None = None,
    background_edge_inflow_vph: Mapping[int, Sequence[float]] | None = None,
    background_corridor_paths: Mapping[int, Sequence[int]] | None = None,
    traffic_realism: Any | None = None,
) -> StrategySimulationResult:
    """Run one complete dynamic CTM + routing simulation for `strategy in {S1, S2, S3, S4}`
    on a fixed pre-evaluated `hazard_stream` and identical CTM hydrodynamics.

    Guarantees exact mass conservation (`< 1e-12`), strict FIFO `d_td_civ` / `d_td_van`
    (`0` violations), and `0` `CIV <= VAN <= ENG` monotonicity violations.
    """
    t0_sim = time.perf_counter()
    if strategy not in VALID_STRATEGIES:
        raise ValueError(f"Unsupported strategy={strategy!r}")
    cap_scale = float(capacity_scale)
    spd_scale = float(free_flow_speed_scale)
    if not math.isfinite(cap_scale) or not (0.1 <= cap_scale <= 2.0):
        raise ValueError(f"capacity_scale must be finite in [0.1, 2.0], got {capacity_scale}")
    if not math.isfinite(spd_scale) or not (0.25 <= spd_scale <= 2.0):
        raise ValueError(f"free_flow_speed_scale must be finite in [0.25, 2.0], got {free_flow_speed_scale}")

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
            graph, list(origin_veh.keys()), sh_list, max_corridors=cfg.max_corridors, core_origins=core_origins
        )
    if traffic_realism is not None:
        _rp_sim = getattr(traffic_realism, "ramp_profile", None)
        if _rp_sim is not None:
            if background_edge_inflow_vph is None:
                background_edge_inflow_vph = _rp_sim.combined_background_inflow_vph()
            if background_corridor_paths is None:
                background_corridor_paths = _rp_sim.combined_corridor_paths()

    if shared_ctm is None:
        shared_ctm = build_shared_dynamic_ctm_network(
            graph,
            origin_veh,
            sh_list,
            corridors,
            dt_s=dt,
            target_cell_len_m=cfg.target_cell_len_m,
            extra_monitor_edges=monitor_edges,
            background_corridor_paths=background_corridor_paths,
            traffic_realism=traffic_realism,
        )

    n_cells = len(shared_ctm.cells)
    if n_cells == 0:
        empty_td = TimeDependentTravelTimes(D_base=list(graph.D), H=H, step_s=knot_step, profiles={})
        return StrategySimulationResult(
            strategy=strategy, adapter_name=adapter_name,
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

    router = DynamicEvacuationRouter(
        graph,
        origin_veh,
        sh_list,
        strategy=strategy,
        corridors=corridors,
        cfg=cfg,
        allowed_edges=shared_ctm.allowed_edges,
        core_origins=core_origins,
        capacity_scale=cap_scale,
        free_flow_speed_scale=spd_scale,
        traffic_realism=traffic_realism,
    )

    # Sorted hazard stream timestamps for causal lookup (latest tick <= t_cur)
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

    # Vectorized CTM cell physical parameters (n_jam_phys NEVER drops when fire blocks!)
    L_eff = np.array([c.eff_length_m for c in shared_ctm.cells], dtype=float)
    vf = np.array([c.v_free_ms for c in shared_ctm.cells], dtype=float)
    wb = np.array([c.w_back_ms for c in shared_ctm.cells], dtype=float)
    q_base = np.array([c.q_cap_vps * dt for c in shared_ctm.cells], dtype=float)
    if spd_scale != 1.0:
        vf = vf * spd_scale
        wb = wb * spd_scale
    if cap_scale != 1.0:
        q_base = q_base * cap_scale
    n_jam_phys = np.array([c.n_jam for c in shared_ctm.cells], dtype=float)
    alpha_send = np.minimum(1.0, vf * float(dt) / L_eff)
    wave_recv = np.minimum(1.0, wb * float(dt) / L_eff)
    # Physical ground-truth fire arrival time on each cell (reconstructed timing)
    fire_block = np.array([c.fire_block_s for c in shared_ctm.cells], dtype=np.int64)
    is_sink = np.array([c.is_sink for c in shared_ctm.cells], dtype=bool)
    sink_idx = np.where(is_sink)[0]
    rho_c = WAVE_RATIO_W_OVER_VF / (1.0 + WAVE_RATIO_W_OVER_VF)  # 0.25

    # Cohort arrays for exact origin buffer conservation
    cohort_keys = sorted(router.cohorts.keys())
    n_cohorts = len(cohort_keys)
    cohort_idx_map = {ck: i for i, ck in enumerate(cohort_keys)}
    cohort_origin = np.array([ck[0] for ck in cohort_keys], dtype=np.int64)
    cohort_total_dem = np.array(
        [origin_veh[ck[0]] * router.cohorts[ck].demand_share for ck in cohort_keys], dtype=float
    )
    cohort_fire = np.array(
        [
            int(origin_fire_s[ck[0]])
            if (origin_fire_s is not None and ck[0] in origin_fire_s and origin_fire_s[ck[0]] is not None)
            else (graph.VBlock[ck[0]][0][0] if graph.VBlock[ck[0]] else INF_TIME)
            for ck in cohort_keys
        ],
        dtype=np.int64,
    )
    cohort_entry_cell = np.full(n_cohorts, -1, dtype=np.int64)
    # Seed default entry cells from free-flow shortest paths so every unburned origin
    # injects identical civilian demand across S1-S4 (preventing hidden uninjected drops)
    _, _nxt_seed = _reverse_multi_source_dijkstra(
        graph, sh_list, np.maximum(1.0, np.asarray(graph.D, dtype=float)), router.base_disallowed
    )
    for ci_s, ck_s in enumerate(cohort_keys):
        p_s = _trace_path(graph, ck_s[0], _nxt_seed, sh_set)
        if p_s and p_s[0] in shared_ctm.edge_to_cell:
            cohort_entry_cell[ci_s] = int(shared_ctm.edge_to_cell[p_s[0]])
    cohort_buf = np.zeros(n_cohorts, dtype=float)
    cohort_injected = np.zeros(n_cohorts, dtype=float)

    if departure_weights_override is not None:
        dep_w = np.asarray(departure_weights_override, dtype=float)
        if len(dep_w) != n_steps:
            raise ValueError(f"departure_weights_override len={len(dep_w)} != n_steps={n_steps}")
        if np.any(dep_w < 0.0) or not np.all(np.isfinite(dep_w)):
            raise ValueError("departure_weights_override must be finite and non-negative")
        s_dw = float(dep_w.sum())
        if s_dw <= 0.0:
            raise ValueError("departure_weights_override sum must be > 0")
        dep_w = dep_w / s_dw
    else:
        dep_w = _scurve_departure_weights(n_steps, dt, t_mob_s=cfg.mobilization_horizon_s)
    cum_w_remaining = np.ones(n_steps + 1, dtype=float)
    if n_steps > 0:
        cum_w_remaining[:-1] = np.maximum(0.0, 1.0 - np.cumsum(np.concatenate([[0.0], dep_w[:-1]])))
        cum_w_remaining[-1] = 0.0

    # Optional per-origin staggered departure weights (default None -> bit-exact single dep_w)
    use_per_origin_dep = per_origin_departure_weights is not None
    cohort_dep_w: np.ndarray | None = None
    cohort_cum_w_rem: np.ndarray | None = None
    if use_per_origin_dep and n_cohorts > 0:
        assert per_origin_departure_weights is not None
        norm_by_orig: dict[int, np.ndarray] = {}
        for o_raw, seq_w in per_origin_departure_weights.items():
            o_int = int(o_raw)
            arr_w = np.asarray(seq_w, dtype=float)
            if len(arr_w) != n_steps:
                raise ValueError(
                    f"per_origin_departure_weights[{o_int}] len={len(arr_w)} != n_steps={n_steps}"
                )
            if np.any(arr_w < 0.0) or not np.all(np.isfinite(arr_w)):
                raise ValueError(f"per_origin_departure_weights[{o_int}] must be finite and non-negative")
            sw = float(arr_w.sum())
            if sw <= 0.0:
                raise ValueError(f"per_origin_departure_weights[{o_int}] sum must be > 0")
            norm_by_orig[o_int] = arr_w / sw
        cohort_dep_w = np.empty((n_cohorts, n_steps), dtype=float)
        cohort_cum_w_rem = np.ones((n_cohorts, n_steps + 1), dtype=float)
        for i_c in range(n_cohorts):
            w_row = norm_by_orig.get(int(cohort_origin[i_c]), dep_w)
            cohort_dep_w[i_c, :] = w_row
            if n_steps > 0:
                cohort_cum_w_rem[i_c, :-1] = np.maximum(
                    0.0, 1.0 - np.cumsum(np.concatenate([[0.0], w_row[:-1]]))
                )
                cohort_cum_w_rem[i_c, -1] = 0.0

    # Dynamic state arrays
    n = np.zeros(n_cells, dtype=float)
    has_bg = bool(background_edge_inflow_vph)
    n_evac = np.zeros(n_cells, dtype=float) if has_bg else n
    n_bg = np.zeros(n_cells, dtype=float) if has_bg else np.empty(0, dtype=float)
    bg_entry_cells: list[int] = []
    bg_inflow_veh_step: list[np.ndarray] = []
    bg_buf = np.zeros(0, dtype=float)
    bg_adj_out: list[list[tuple[int, float]]] = [[] for _ in range(n_cells)] if has_bg else []
    bg_is_sink = np.zeros(n_cells, dtype=bool) if has_bg else np.empty(0, dtype=bool)
    bg_sink_idx = np.zeros(0, dtype=np.int64)
    cum_bg_injected = 0.0
    cum_bg_arrived = 0.0
    max_bg_mass_err = 0.0

    if has_bg:
        assert background_edge_inflow_vph is not None
        bg_turns: list[dict[int, float]] = [{} for _ in range(n_cells)]
        n_bins_5m = max(1, H // knot_step)
        for e_bg_raw, vph_seq in sorted(background_edge_inflow_vph.items(), key=lambda kv: int(kv[0])):
            e_bg = int(e_bg_raw)
            cid_entry = shared_ctm.edge_to_cell.get(e_bg)
            if cid_entry is None:
                continue
            vph_arr = np.asarray(vph_seq, dtype=float)
            if np.any(vph_arr < 0.0) or not np.all(np.isfinite(vph_arr)):
                raise ValueError(f"background_edge_inflow_vph[{e_bg}] must be finite and non-negative")
            if len(vph_arr) == n_steps:
                vph_steps = vph_arr
            elif len(vph_arr) == n_bins_5m:
                vph_steps = np.repeat(vph_arr, max(1, knot_step // dt))[:n_steps]
                if len(vph_steps) < n_steps:
                    vph_steps = np.pad(vph_steps, (0, n_steps - len(vph_steps)), mode="edge")
            else:
                raise ValueError(
                    f"background_edge_inflow_vph[{e_bg}] len={len(vph_arr)} must equal n_steps={n_steps} "
                    f"or n_5min_bins={n_bins_5m}"
                )
            bg_entry_cells.append(int(cid_entry))
            bg_inflow_veh_step.append(vph_steps * (float(dt) / 3600.0))

            # Build background cell-chain routing along supplied corridor path or fallback tree
            bg_path_edges = (
                background_corridor_paths.get(e_bg)
                if background_corridor_paths is not None
                else None
            )
            if bg_path_edges:
                c_seq: list[int] = []
                for ep in bg_path_edges:
                    cc = shared_ctm.edge_to_cell.get(int(ep))
                    if cc is not None and (not c_seq or c_seq[-1] != cc):
                        c_seq.append(cc)
                if c_seq:
                    for j in range(len(c_seq) - 1):
                        bg_turns[c_seq[j]][c_seq[j + 1]] = bg_turns[c_seq[j]].get(c_seq[j + 1], 0.0) + 1.0
                    bg_is_sink[c_seq[-1]] = True
            else:
                # Fallback: follow shared_ctm.fallback_adj_out to natural sink(s)
                vis_bg: set[int] = set()
                q_bg = [int(cid_entry)]
                while q_bg:
                    c_u = q_bg.pop(0)
                    if c_u in vis_bg:
                        continue
                    vis_bg.add(c_u)
                    if is_sink[c_u] or not shared_ctm.fallback_adj_out[c_u]:
                        bg_is_sink[c_u] = True
                        continue
                    for c_v, frac in shared_ctm.fallback_adj_out[c_u]:
                        if frac > 0.0:
                            bg_turns[c_u][c_v] = bg_turns[c_u].get(c_v, 0.0) + float(frac)
                            if c_v not in vis_bg:
                                q_bg.append(c_v)

        for c_u in range(n_cells):
            if bg_is_sink[c_u]:
                bg_adj_out[c_u] = []
            elif bg_turns[c_u]:
                tot_bw = sum(bg_turns[c_u].values())
                bg_adj_out[c_u] = [(c_v, w / tot_bw) for c_v, w in sorted(bg_turns[c_u].items())]
        bg_buf = np.zeros(len(bg_entry_cells), dtype=float)
        bg_sink_idx = np.where(bg_is_sink)[0]
        if len(bg_entry_cells) == 0:
            has_bg = False
            n_evac = n
    cur_adj_out: list[list[tuple[int, float]]] = [list(x) for x in shared_ctm.fallback_adj_out]
    cell_speed_civ = np.ones(n_cells, dtype=float)
    cell_p_civ = np.ones(n_cells, dtype=float)
    edge_mult_live = np.ones(graph.n_edges, dtype=float)

    # Knot recordings for strictly FIFO CIV and VAN travel-time profiles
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

    # Aggregated routing / gate telemetry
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
    # Optional SW2 Traffic Realism precomputations (0 cost when traffic_realism is None)
    _tr_lane_ov = traffic_realism.edge_lanes if (traffic_realism is not None and getattr(traffic_realism, "edge_lanes", None) is not None) else None
    _tr_ramp = traffic_realism.ramp_profile if (traffic_realism is not None and getattr(traffic_realism, "ramp_profile", None) is not None) else None
    _tr_asym = traffic_realism.asymmetric_merge if (traffic_realism is not None and getattr(traffic_realism, "asymmetric_merge", None) is not None) else None
    _tr_cf = traffic_realism.contraflow_transition if (traffic_realism is not None and getattr(traffic_realism, "contraflow_transition", None) is not None) else None
    _tr_mm = traffic_realism.multimodal if (traffic_realism is not None and getattr(traffic_realism, "multimodal", None) is not None) else None
    _tr_fd = traffic_realism.fundamental_diagram if (traffic_realism is not None and getattr(traffic_realism, "fundamental_diagram", None) is not None) else None

    cell_lanes_arr = np.array(
        [
            max(1.0, min(_tr_lane_ov.lanes_for_edge(graph, e_c) for e_c in c.edges))
            if (_tr_lane_ov is not None and c.edges)
            else (max(1.0, min(edge_lanes(graph, e_c) for e_c in c.edges)) if c.edges else 1.0)
            for c in cells
        ],
        dtype=float,
    )
    merge_prio_mult = (
        np.array([_tr_asym.cell_priority_multiplier(c.road_class) for c in cells], dtype=float)
        if _tr_asym is not None
        else None
    )
    merge_turb_cap = float(_tr_asym.merge_turbulence_cap_frac) if _tr_asym is not None else 1.0

    # Pre-expanded mid-corridor off-ramp exit fractions (strictly mass-conserving)
    bg_offramp_frac_steps: dict[int, np.ndarray] = {}
    if has_bg and _tr_ramp is not None and _tr_ramp.mid_offramp_exit_frac:
        n_bins_5m_r = max(1, H // knot_step)
        for e_off_raw, frac_seq in sorted(_tr_ramp.mid_offramp_exit_frac.items(), key=lambda kv: int(kv[0])):
            cid_off = edge_to_cell.get(int(e_off_raw))
            if cid_off is None or bg_is_sink[cid_off]:
                continue
            f_arr = np.clip(np.asarray(frac_seq, dtype=float), 0.0, 0.85)
            if len(f_arr) == n_steps:
                f_steps = f_arr
            elif len(f_arr) == n_bins_5m_r:
                f_steps = np.repeat(f_arr, max(1, knot_step // dt))[:n_steps]
                if len(f_steps) < n_steps:
                    f_steps = np.pad(f_steps, (0, n_steps - len(f_steps)), mode="edge")
            else:
                raise ValueError(f"mid_offramp_exit_frac[{e_off_raw}] len={len(f_arr)} invalid")
            if cid_off in bg_offramp_frac_steps:
                bg_offramp_frac_steps[cid_off] = np.clip(
                    1.0 - (1.0 - bg_offramp_frac_steps[cid_off]) * (1.0 - f_steps), 0.0, 0.85
                )
            else:
                bg_offramp_frac_steps[cid_off] = f_steps

    # Contraflow setup-delay transition state
    cf_act_t = np.full(n_cells, math.inf, dtype=float)
    cf_rel_t = np.full(n_cells, math.inf, dtype=float)
    scheduled_cf_cells: set[int] = set()
    cf_ramp_cell_steps = 0
    cf_peak_mult = 1.0
    if _tr_cf is not None and _tr_cf.scheduled_edge_activations:
        for e_cf_raw, (ta_s, tr_s) in _tr_cf.scheduled_edge_activations.items():
            cid_cf = edge_to_cell.get(int(e_cf_raw))
            if cid_cf is not None:
                scheduled_cf_cells.add(cid_cf)
                cf_act_t[cid_cf] = min(cf_act_t[cid_cf], float(ta_s))
                if tr_s is not None:
                    cf_rel_t[cid_cf] = min(cf_rel_t[cid_cf], float(tr_s))

    # Multi-modal: emergency apparatus opposing-lane drag time intervals (deduplicated per cell),
    # transit bus species, and intermodal rail shuttle hubs
    apparatus_cell_intervals: dict[int, list[tuple[float, float, float]]] = defaultdict(list)
    apparatus_drag_steps = 0
    if _tr_mm is not None and _tr_mm.emergency_apparatus is not None:
        _app_spec = _tr_mm.emergency_apparatus
        for e_app, (tw0, tw1) in _app_spec.counterflow_active_windows.items():
            cid_a = edge_to_cell.get(int(e_app))
            if cid_a is not None:
                apparatus_cell_intervals[cid_a].append(
                    (float(tw0), float(tw1), _app_spec.opposing_capacity_factor(float(cell_lanes_arr[cid_a])))
                )

    has_bus = bool(_tr_mm is not None and _tr_mm.transit_bus is not None and _tr_mm.transit_bus.hub_demand_buses)
    bus_pce = float(_tr_mm.transit_bus.pce) if has_bus else 2.5
    bus_pax_per_veh = float(_tr_mm.transit_bus.pax_per_bus) if has_bus else 40.0
    n_bus = np.zeros(n_cells, dtype=float) if has_bus else np.empty(0, dtype=float)
    bus_hub_entry_cells: list[int] = []
    bus_hub_total_dem: list[float] = []
    bus_buf = np.zeros(0, dtype=float)
    bus_dep_w = np.zeros(0, dtype=float)
    bus_next_cell = np.full(n_cells, -1, dtype=np.int64) if has_bus else np.empty(0, dtype=np.int64)
    bus_is_sink = np.zeros(n_cells, dtype=bool) if has_bus else np.empty(0, dtype=bool)
    cum_bus_injected = 0.0
    cum_bus_arrived = 0.0
    max_bus_mass_err = 0.0

    has_rail = bool(_tr_mm is not None and _tr_mm.rail_shuttle is not None and _tr_mm.rail_shuttle.hub_nodes)
    rail_hub_nodes = set(int(h) for h in _tr_mm.rail_shuttle.hub_nodes) if has_rail else set()
    rail_sink_cells = {c_i for c_i, c_o in enumerate(cells) if c_o.end_node in rail_hub_nodes} if has_rail else set()
    rail_shelter_sink_idx = (
        np.array(sorted(c_i for c_i in rail_sink_cells if is_sink[c_i]), dtype=np.int64)
        if has_rail
        else np.empty(0, dtype=np.int64)
    )
    rail_pax_waiting = 0.0
    rail_pax_arrived = 0.0
    rail_pax_boarded = 0.0
    max_rail_mass_err = 0.0
    _sim_rail_step_fn = None
    if has_rail:
        from .traffic_realism import simulate_rail_shuttle_transfer_step as _sim_rail_step_fn

    if has_bus:
        assert _tr_mm is not None and _tr_mm.transit_bus is not None
        tb_spec = _tr_mm.transit_bus
        bus_targets = sorted(sh_set | rail_hub_nodes) if has_rail else sh_list
        _, nxt_bus = _reverse_multi_source_dijkstra(
            graph, bus_targets, np.maximum(1.0, np.asarray(graph.D, dtype=float)), router.base_disallowed
        )
        bus_tset = set(bus_targets)
        for h_node, b_cnt in sorted(tb_spec.hub_demand_buses.items()):
            if float(b_cnt) <= 0.0:
                continue
            p_b = _trace_path(graph, int(h_node), nxt_bus, bus_tset)
            c_seq_b: list[int] = []
            for eb in p_b:
                cc = edge_to_cell.get(int(eb))
                if cc is not None and (not c_seq_b or c_seq_b[-1] != cc):
                    c_seq_b.append(cc)
            if c_seq_b:
                bus_hub_entry_cells.append(c_seq_b[0])
                bus_hub_total_dem.append(float(b_cnt))
                for j_b in range(len(c_seq_b) - 1):
                    bus_next_cell[c_seq_b[j_b]] = c_seq_b[j_b + 1]
                bus_is_sink[c_seq_b[-1]] = True
        bus_buf = np.zeros(len(bus_hub_entry_cells), dtype=float)
        if not bus_hub_entry_cells:
            has_bus = False
        else:
            start_k = max(0, min(n_steps - 1, int(round(tb_spec.departure_start_s / float(dt)))))
            raw_bw = np.zeros(n_steps, dtype=float)
            rem_steps = max(1, n_steps - start_k)
            raw_bw[start_k:] = _scurve_departure_weights(rem_steps, dt, t_mob_s=int(tb_spec.mobilization_horizon_s))
            bus_dep_w = raw_bw / max(1.0e-12, float(raw_bw.sum()))

    if has_rail and (not has_bus) and len(rail_shelter_sink_idx) == 0:
        raise ValueError(
            "RailShuttleHubSpec with transit_bus=None requires at least one hub_node in shelters "
            "for civilian park-and-ride transfers"
        )

    # Optional per-edge 5-minute CTM sensor telemetry accumulators (default disabled)
    mon_pairs: list[tuple[int, int]] = []
    if monitor_edges:
        seen_mon: set[int] = set()
        for e_raw in monitor_edges:
            e_i = int(e_raw)
            if e_i not in seen_mon and e_i in edge_to_cell:
                seen_mon.add(e_i)
                mon_pairs.append((e_i, int(edge_to_cell[e_i])))
    mon_lanes = (
        np.array(
            [
                float(_tr_lane_ov.monitor_lanes_for_edge(graph, c.edges[0]))
                if (_tr_lane_ov is not None and c.edges)
                else (max(1.0, min(edge_lanes(graph, e_c) for e_c in c.edges)) if c.edges else 1.0)
                for c in cells
            ],
            dtype=float,
        )
        if mon_pairs
        else np.empty(0, dtype=float)
    )
    mon_acc_out = {e_i: 0.0 for e_i, _ in mon_pairs}
    mon_acc_n = {e_i: 0.0 for e_i, _ in mon_pairs}
    mon_acc_spd = {e_i: 0.0 for e_i, _ in mon_pairs}
    mon_acc_open = {e_i: 0.0 for e_i, _ in mon_pairs}
    mon_acc_cnt = 0
    mon_series: dict[int, list[dict[str, float]]] = {e_i: [] for e_i, _ in mon_pairs}
    corr_edge_sets = {c.corridor_id: frozenset(c.edges) for c in router.corridors}
    cell_subset_corridor: list[int | None] = [None] * n_cells
    for cid_c, c_obj in enumerate(cells):
        if c_obj.edges:
            c0_id = router.edge_to_corridor.get(c_obj.edges[0])
            if c0_id is not None and all(e in corr_edge_sets[c0_id] for e in c_obj.edges):
                cell_subset_corridor[cid_c] = c0_id

    # Cached junction structure rebuilt only when routing updates change `cur_adj_out`
    simple_u_arr = np.zeros(0, dtype=np.int64)
    simple_v_arr = np.zeros(0, dtype=np.int64)
    diverge_list: list[int] = []
    merge_list: list[int] = []
    merge_in_pairs: dict[int, list[tuple[int, float]]] = {}
    # Two-species junction tables (populated only when `has_bg` is True)
    simple_2_u = np.zeros(0, dtype=np.int64)
    simple_2_v = np.zeros(0, dtype=np.int64)
    simple_2_fev = np.zeros(0, dtype=float)
    simple_2_fbg = np.zeros(0, dtype=float)
    diverge_2_list: list[int] = []
    merge_2_list: list[int] = []
    comb_out_2: list[list[tuple[int, float, float]]] = []
    merge_2_in_triples: dict[int, list[tuple[int, float, float]]] = {}

    def _rebuild_junction_tables() -> None:
        nonlocal simple_u_arr, simple_v_arr, diverge_list, merge_list, merge_in_pairs
        nonlocal simple_2_u, simple_2_v, simple_2_fev, simple_2_fbg
        nonlocal diverge_2_list, merge_2_list, comb_out_2, merge_2_in_triples
        if not has_bg:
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
            return

        # Two-species combined outgoing/incoming junction tables
        c_out: list[list[tuple[int, float, float]]] = [[] for _ in range(n_cells)]
        c_in: list[list[tuple[int, float, float]]] = [[] for _ in range(n_cells)]
        for u in range(n_cells):
            ev_map = {} if is_sink[u] else {v: f for v, f in cur_adj_out[u] if f > 0.0}
            bg_map = {} if bg_is_sink[u] else {v: f for v, f in bg_adj_out[u] if f > 0.0}
            if not ev_map and not bg_map:
                continue
            nbrs_u = sorted(set(ev_map.keys()) | set(bg_map.keys()))
            row_u: list[tuple[int, float, float]] = []
            for v in nbrs_u:
                fe = float(ev_map.get(v, 0.0))
                fb = float(bg_map.get(v, 0.0))
                row_u.append((v, fe, fb))
                c_in[v].append((u, fe, fb))
            c_out[u] = row_u

        su2: list[int] = []
        sv2: list[int] = []
        sfe2: list[float] = []
        sfb2: list[float] = []
        div2: set[int] = set()
        mer2: set[int] = set()
        for u in range(n_cells):
            outs = c_out[u]
            if len(outs) == 1:
                v, fe, fb = outs[0]
                if len(c_in[v]) == 1:
                    su2.append(u)
                    sv2.append(v)
                    sfe2.append(fe)
                    sfb2.append(fb)
                else:
                    mer2.add(v)
            elif len(outs) > 1:
                div2.add(u)
                for v, _, _ in outs:
                    mer2.add(v)
        simple_2_u = np.array(su2, dtype=np.int64)
        simple_2_v = np.array(sv2, dtype=np.int64)
        simple_2_fev = np.array(sfe2, dtype=float)
        simple_2_fbg = np.array(sfb2, dtype=float)
        diverge_2_list = sorted(div2)
        merge_2_list = sorted(mer2)
        comb_out_2 = c_out
        merge_2_in_triples = {v: c_in[v] for v in merge_2_list}

    _fd_cell_max_mult = (
        np.where(
            cell_lanes_arr >= float(_tr_fd.hov_min_lanes) - 1.0e-6,
            float(_tr_fd.multilane_hov_max_mult),
            float(MAX_CTM_SLOWDOWN_MULT),
        )
        if (_tr_fd is not None and _tr_fd.enable_multilane_hov_cap)
        else None
    )

    def _compute_cell_mults() -> np.ndarray:
        n_eff_m = (n + n_bus * bus_pce) if has_bus else n
        rho = np.clip(n_eff_m / np.maximum(n_jam_phys, 1.0e-9), 0.0, 1.0)
        mult_arr = np.ones(n_cells, dtype=float)
        if _tr_fd is not None:
            rho_bp = float(_tr_fd.bp_rho_frac) * rho_c
            sub = (rho > rho_bp) & (rho <= rho_c)
            if np.any(sub):
                u_s = (rho[sub] - rho_bp) / max(1.0e-6, rho_c - rho_bp)
                sub_m = 1.0 + (float(_tr_fd.crit_slowdown_mult) - 1.0) * (u_s * u_s)
                cap_hi_sub = _fd_cell_max_mult[sub] if _fd_cell_max_mult is not None else MAX_CTM_SLOWDOWN_MULT
                mult_arr[sub] = np.clip(sub_m, 1.0, cap_hi_sub)
        cong = rho > rho_c
        if np.any(cong):
            denom = np.maximum(WAVE_RATIO_W_OVER_VF * (1.0 - rho[cong]), 1.0e-6)
            base_m = rho[cong] / denom
            if _tr_fd is not None:
                base_m = np.maximum(float(_tr_fd.crit_slowdown_mult), base_m)
            cap_hi = _fd_cell_max_mult[cong] if _fd_cell_max_mult is not None else MAX_CTM_SLOWDOWN_MULT
            mult_arr[cong] = np.clip(base_m, 1.0, cap_hi)
        if cap_scale != 1.0:
            # Trapezoidal Daganzo capacity plateau: when free-flow demand exceeds scaled q_base,
            # kinematic speed drops as v = q_cap / k (mult_cap = (alpha_send * n) / q_base)
            ff_send = alpha_send * n_eff_m
            cap_sat = ff_send > q_base
            if np.any(cap_sat):
                mult_cap = ff_send[cap_sat] / np.maximum(q_base[cap_sat], 1.0e-9)
                cap_hi_s = _fd_cell_max_mult[cap_sat] if _fd_cell_max_mult is not None else MAX_CTM_SLOWDOWN_MULT
                mult_arr[cap_sat] = np.clip(
                    np.maximum(mult_arr[cap_sat], mult_cap), 1.0, cap_hi_s
                )
        if _fd_cell_max_mult is not None:
            mult_arr = np.minimum(mult_arr, _fd_cell_max_mult)
        return mult_arr

    for step_idx in range(n_steps):
        t_cur = step_idx * dt

        # Periodic routing update tick (t = 0, 300, 600, ...)
        if step_idx % upd_steps_per_tick == 0:
            hz = _hazard_at(float(t_cur))
            # Update cell-level hazard speed_factor and p_civ
            for cid_c, cell_obj in enumerate(cells):
                pcs = [hz[e].p_passable_civ for e in cell_obj.edges if e in hz]
                spds = [hz[e].speed_factor for e in cell_obj.edges if e in hz]
                cell_p_civ[cid_c] = min(pcs) if pcs else 1.0
                cell_speed_civ[cid_c] = min(spds) if spds else 1.0

            # Live CTM multiplier mapped to graph edges
            cur_mults = _compute_cell_mults()
            edge_mult_live.fill(1.0)
            for e, cid_c in edge_to_cell.items():
                edge_mult_live[e] = float(cur_mults[cid_c])

            # Compute remaining active unarrived civilian demand per origin
            # (exclude vehicles already permanently stranded in burned cells/origins)
            w_rem = float(cum_w_remaining[step_idx])
            open_now = t_cur < fire_block
            rem_orig_dem: dict[int, float] = defaultdict(float)
            for i_c in range(n_cohorts):
                o_n = int(cohort_origin[i_c])
                if t_cur < cohort_fire[i_c]:
                    ec_i = int(cohort_entry_cell[i_c])
                    buf_active = float(cohort_buf[i_c]) if (ec_i < 0 or open_now[ec_i]) else 0.0
                    w_rem_c = float(cohort_cum_w_rem[i_c, step_idx]) if cohort_cum_w_rem is not None else w_rem
                    rem_orig_dem[o_n] += buf_active + float(cohort_total_dem[i_c]) * w_rem_c
            # Add currently moving (non-stranded) in-network evacuee vehicles proportionally for Stage B
            in_net_active_veh = float(n_evac[open_now].sum()) if has_bg else float(n[open_now].sum())
            extra_in_net_dem = 0.0
            if in_net_active_veh > 0.0 and rem_orig_dem:
                tot_o = sum(rem_orig_dem.values())
                if tot_o > 0.0:
                    scale_in = (tot_o + in_net_active_veh) / tot_o
                    for o_n in list(rem_orig_dem.keys()):
                        rem_orig_dem[o_n] *= scale_in
                elif cfg.effective_strict_in_network_demand:
                    # Origin buffers drained to 0.0 while active vehicles remain moving inside CTM cells
                    extra_in_net_dem = in_net_active_veh
            elif in_net_active_veh > 0.0 and not rem_orig_dem and router.origins:
                # All departure waves done, but active vehicles are still moving through corridors
                if cfg.effective_strict_in_network_demand:
                    extra_in_net_dem = in_net_active_veh
                else:
                    rem_orig_dem[router.origins[0]] = in_net_active_veh

            in_net_occ_nodes: list[int] = []
            occ_by_corr: dict[int, list[int]] = defaultdict(list)
            if cfg.effective_strict_in_network_demand and in_net_active_veh > 0.0:
                occ_cell_idxs = np.where(open_now & (~is_sink) & (n > 1.0e-3))[0]
                seen_non_corr: set[int] = set()
                seen_by_corr: dict[int, set[int]] = defaultdict(set)
                for cid_occ in occ_cell_idxs:
                    c_idx = int(cid_occ)
                    u_end = int(cells[c_idx].end_node)
                    sub_cid = cell_subset_corridor[c_idx]
                    if sub_cid is None:
                        if u_end not in seen_non_corr:
                            seen_non_corr.add(u_end)
                            in_net_occ_nodes.append(u_end)
                    else:
                        if u_end not in seen_by_corr[sub_cid]:
                            seen_by_corr[sub_cid].add(u_end)
                            occ_by_corr[sub_cid].append(u_end)

            upd = router.compute_routing_update(
                t_eval_s=float(t_cur),
                hazard_states=hz,
                live_ctm_mult=edge_mult_live,
                remaining_origin_demand_veh=rem_orig_dem,
                rem_evac_interval_s=max(600.0, float(cfg.evac_clearance_horizon_s - t_cur)),
                extra_in_network_demand_veh=extra_in_net_dem,
                in_network_occupied_nodes=in_net_occ_nodes,
                occupied_nodes_by_corridor=occ_by_corr if occ_by_corr else None,
            )
            upd_walls.append(upd.wall_s)
            switches_total += upd.switches_this_tick
            last_exit_activations += upd.last_exit_protection_count
            false_lockouts_total += upd.false_last_exit_lockouts
            mono_viol_total += upd.monotonicity_violations
            if upd.requires_human_review:
                human_review_ticks += 1

            cur_gate_dec = upd.gate_decision
            if cur_gate_dec is not None:
                if _tr_cf is not None:
                    # Dynamically track contraflow corridor activation, release, and re-activation
                    active_cf_cells: set[int] = set()
                    for e_cf_in in cur_gate_dec.contraflow_inbound_edges:
                        rv_out = graph.reverse_edge[e_cf_in]
                        if rv_out is not None and rv_out in edge_to_cell:
                            active_cf_cells.add(int(edge_to_cell[rv_out]))
                    for cid_c in active_cf_cells:
                        if cid_c in scheduled_cf_cells:
                            continue
                        if (not math.isfinite(cf_act_t[cid_c])) or math.isfinite(cf_rel_t[cid_c]):
                            cf_act_t[cid_c] = float(t_cur)
                        cf_rel_t[cid_c] = math.inf
                    for cid_c in range(n_cells):
                        if (
                            cid_c not in scheduled_cf_cells
                            and math.isfinite(cf_act_t[cid_c])
                            and (cid_c not in active_cf_cells)
                            and (not math.isfinite(cf_rel_t[cid_c]))
                        ):
                            cf_rel_t[cid_c] = float(t_cur)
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
                if step_idx % (upd_steps_per_tick * 2) == 0 or cur_gate_dec.gate_passed or cur_gate_dec.released_previous_reservation:
                    gate_trace.append({
                        "t_s": int(t_cur),
                        "gate_passed": cur_gate_dec.gate_passed,
                        "reserved_corridor": cur_gate_dec.reserved_corridor_name,
                        "clearance_prob": cur_gate_dec.remaining_civ_clearance_prob,
                        "remaining_demand_veh": cur_gate_dec.remaining_demand_veh,
                        "viable_civ_corridors": cur_gate_dec.viable_civ_corridors_count,
                        "released_previous": cur_gate_dec.released_previous_reservation,
                        "release_reason": cur_gate_dec.release_reason,
                        "contraflow_edges": len(cur_gate_dec.contraflow_inbound_edges),
                        "thermal_emg_edges": len(cur_gate_dec.thermal_emergency_only_edges),
                    })

            # Translate updated cohort routes into dynamic CTM cell diverge turn fractions
            turn_w: list[dict[int, float]] = [{} for _ in range(n_cells)]
            for ck, path_e in upd.cohort_routes.items():
                ci = cohort_idx_map[ck]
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
                w_rem_ci = float(cohort_cum_w_rem[ci, step_idx]) if cohort_cum_w_rem is not None else w_rem
                wt = max(0.01, float(cohort_buf[ci]) + float(cohort_total_dem[ci]) * w_rem_ci)
                for j in range(len(cell_seq) - 1):
                    c_a = cell_seq[j]
                    c_b = cell_seq[j + 1]
                    if is_sink[c_a]:
                        break
                    # Forbid direct 2-cell ping-pong U-turns
                    if cells[c_b].end_node == cells[c_a].start_node:
                        continue
                    turn_w[c_a][c_b] = turn_w[c_a].get(c_b, 0.0) + wt

            # Update `cur_adj_out` for cells with active route assignments, retaining safe fallback
            for c_a in range(n_cells):
                if is_sink[c_a]:
                    cur_adj_out[c_a] = []
                    continue
                tw = turn_w[c_a]
                if tw:
                    tot_w = sum(tw.values())
                    cur_adj_out[c_a] = [(c_b, w / tot_w) for c_b, w in sorted(tw.items())]
                elif strategy != "S1":
                    # In-transit vehicles whose downstream cell burned divert to any open neighbor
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

        # Effective cell open mask and outflow capacity under ground-truth physical fire
        open_mask = t_cur < fire_block
        # Smoke visibility degrades civilian cell flow speed gently on open cells (floor 0.35x)
        spd_flow_factor = np.where(cell_speed_civ > 0.35, cell_speed_civ, 0.35)
        q_t = np.where(open_mask, q_base * spd_flow_factor, 0.0)
        alpha_t = np.minimum(1.0, alpha_send * spd_flow_factor)

        # Opt-in SW2 contraflow setup-delay ramp & fire apparatus opposing-lane drag
        if _tr_cf is not None:
            for cid_cf in np.where(np.isfinite(cf_act_t))[0]:
                ci_cf = int(cid_cf)
                if open_mask[ci_cf]:
                    t_rel_c = float(cf_rel_t[ci_cf]) if math.isfinite(cf_rel_t[ci_cf]) else None
                    m_cf = _tr_cf.capacity_multiplier(float(t_cur), float(cf_act_t[ci_cf]), t_rel_c)
                    # Safety-margin gate: opt-in < 1.0 staging drag must never reduce outbound
                    # capacity when fire arrival precedes contraflow completion (prevents S4 > S3).
                    if m_cf < 1.0 and float(fire_block[ci_cf]) < float(cf_act_t[ci_cf]) + _tr_cf.clearing_delay_s + _tr_cf.ramp_duration_s:
                        m_cf = 1.0
                    if m_cf != 1.0:
                        q_t[ci_cf] *= m_cf
                        cf_ramp_cell_steps += 1
                        if m_cf > cf_peak_mult:
                            cf_peak_mult = m_cf
        if apparatus_cell_intervals:
            for cid_a, intervals in apparatus_cell_intervals.items():
                if not open_mask[cid_a]:
                    continue
                worst_drag = 1.0
                active_any = False
                for tw0, tw1, drag_fac in intervals:
                    if tw0 <= t_cur <= tw1:
                        active_any = True
                        if drag_fac < worst_drag:
                            worst_drag = drag_fac
                if active_any:
                    q_t[cid_a] *= worst_drag
                    apparatus_drag_steps += 1

        # Record knot travel-time multipliers for CIV and VAN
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

        # 0. Optional SW2 transit-bus hub priority loading & PCE-coupled step
        bus_pce_in_cell = n_bus * bus_pce if has_bus else None
        if has_bus:
            bw_step = float(bus_dep_w[step_idx])
            if bw_step > 0.0:
                for hi, ec_b in enumerate(bus_hub_entry_cells):
                    if open_mask[ec_b]:
                        nb_new = bus_hub_total_dem[hi] * bw_step
                        bus_buf[hi] += nb_new
                        cum_bus_injected += nb_new
            for hi, ec_b in enumerate(bus_hub_entry_cells):
                if bus_buf[hi] > 1.0e-12 and open_mask[ec_b]:
                    room_pce = max(0.0, float(n_jam_phys[ec_b] - n[ec_b] - n_bus[ec_b] * bus_pce))
                    cap_bus = min(room_pce / bus_pce, float(q_t[ec_b]) / bus_pce)
                    if cap_bus > 1.0e-12:
                        ent_b = min(float(bus_buf[hi]), cap_bus)
                        n_bus[ec_b] += ent_b
                        bus_buf[hi] -= ent_b
            bus_pce_in_cell = n_bus * bus_pce

        # 1. Inject civilian departure wave into cohort origin buffers (strictly conserved)
        if cohort_dep_w is not None:
            w_vec = cohort_dep_w[:, step_idx]
            has_dep_step = bool(np.any(w_vec > 0.0)) and n_cohorts > 0
            step_dem_vec = cohort_total_dem * w_vec if has_dep_step else None
        else:
            w_step = float(dep_w[step_idx])
            has_dep_step = (w_step > 0.0) and n_cohorts > 0
            step_dem_vec = cohort_total_dem * w_step if has_dep_step else None

        if has_dep_step and step_dem_vec is not None:
            valid_entry = cohort_entry_cell >= 0
            entry_safe = np.zeros(n_cohorts, dtype=bool)
            if np.any(valid_entry):
                entry_safe[valid_entry] = open_mask[cohort_entry_cell[valid_entry]]
            can_mob = (t_cur < cohort_fire) & valid_entry
            new_veh = np.where(can_mob, step_dem_vec, 0.0)
            uninj_step = np.where(~can_mob, step_dem_vec, 0.0)
            cohort_buf += new_veh
            cohort_injected += new_veh
            cum_injected += float(new_veh.sum())
            uninjected_burned += float(uninj_step.sum())

            # Track corridor cumulative injection share for spatial dispersion entropy
            for i_c in range(n_cohorts):
                nv = float(new_veh[i_c])
                if nv > 0.0:
                    cid_r = router.cohorts[cohort_keys[i_c]].corridor_id
                    if cid_r is not None:
                        corridor_cum_injected_veh[cid_r] += nv

        # Release waiting cohort buffers into their assigned entry cells (proportional if shared)
        if n_cohorts > 0:
            by_entry: dict[int, list[int]] = defaultdict(list)
            for i_c in range(n_cohorts):
                ec = int(cohort_entry_cell[i_c])
                if ec >= 0 and cohort_buf[i_c] > 1.0e-12 and open_mask[ec]:
                    by_entry[ec].append(i_c)
            for ec, idxs in by_entry.items():
                used_pce = float(n[ec]) + (float(bus_pce_in_cell[ec]) if bus_pce_in_cell is not None else 0.0)
                avail_room = max(0.0, float(n_jam_phys[ec] - used_pce))
                cap_in = min(avail_room, float(q_t[ec]))
                if cap_in <= 1.0e-12:
                    continue
                tot_wait = sum(float(cohort_buf[i_c]) for i_c in idxs)
                if tot_wait <= cap_in:
                    for i_c in idxs:
                        ent = float(cohort_buf[i_c])
                        if has_bg:
                            n_evac[ec] += ent
                        n[ec] += ent
                        cohort_buf[i_c] = 0.0
                else:
                    scale = cap_in / tot_wait
                    for i_c in idxs:
                        ent = float(cohort_buf[i_c]) * scale
                        if has_bg:
                            n_evac[ec] += ent
                        n[ec] += ent
                        cohort_buf[i_c] -= ent

        # 1b. Optional routine regional background boundary inflow (Exp 15 opt-in)
        if has_bg:
            for bi, c_bg in enumerate(bg_entry_cells):
                if open_mask[c_bg]:
                    inj_bg = float(bg_inflow_veh_step[bi][step_idx])
                    if inj_bg > 0.0:
                        bg_buf[bi] += inj_bg
                        cum_bg_injected += inj_bg
                    if bg_buf[bi] > 1.0e-12:
                        used_pce_bg = float(n[c_bg]) + (float(bus_pce_in_cell[c_bg]) if bus_pce_in_cell is not None else 0.0)
                        avail_bg = max(0.0, float(n_jam_phys[c_bg] - used_pce_bg))
                        cap_bg = min(avail_bg, float(q_t[c_bg]))
                        if cap_bg > 1.0e-12:
                            ent_bg = min(float(bg_buf[bi]), cap_bg)
                            n_bg[c_bg] += ent_bg
                            n[c_bg] += ent_bg
                            bg_buf[bi] -= ent_bg

        # 2. Daganzo CTM Sending & Receiving Flows (PCE-coupled when transit buses are active)
        rail_step_pax_in = 0.0
        if has_bus and bus_pce_in_cell is not None:
            n_tot_pce = n + bus_pce_in_cell
            S_tot_pce = np.where(open_mask, np.minimum(alpha_t * n_tot_pce, q_t), 0.0)
            R_tot_pce = np.where(open_mask, np.minimum(q_t, wave_recv * np.maximum(0.0, n_jam_phys - n_tot_pce)), 0.0)
            inv_pce = np.where(n_tot_pce > 1.0e-15, 1.0 / np.maximum(n_tot_pce, 1.0e-15), 0.0)
            S_bus_pce = S_tot_pce * (bus_pce_in_cell * inv_pce)
            S = S_tot_pce - S_bus_pce
            # Advance conserved transit buses along dedicated shelter/rail-hub paths first
            inflow_bus = np.zeros(n_cells, dtype=float)
            outflow_bus = np.zeros(n_cells, dtype=float)
            R_used_by_bus = np.zeros(n_cells, dtype=float)
            for u_b in np.where(S_bus_pce > 1.0e-12)[0]:
                ui = int(u_b)
                if bus_is_sink[ui]:
                    b_out = float(S_bus_pce[ui]) / bus_pce
                    outflow_bus[ui] += b_out
                    cum_bus_arrived += b_out
                    if has_rail and ui in rail_sink_cells:
                        rail_step_pax_in += b_out * bus_pax_per_veh
                else:
                    vb = int(bus_next_cell[ui])
                    if vb >= 0:
                        rem_rv = max(0.0, float(R_tot_pce[vb] - R_used_by_bus[vb]))
                        fl_pce = min(float(S_bus_pce[ui]), rem_rv)
                        if fl_pce > 0.0:
                            b_fl = fl_pce / bus_pce
                            outflow_bus[ui] += b_fl
                            inflow_bus[vb] += b_fl
                            R_used_by_bus[vb] += fl_pce
            n_bus = np.where(n_bus + inflow_bus - outflow_bus < 0.0, 0.0, n_bus + inflow_bus - outflow_bus)
            R = np.maximum(0.0, R_tot_pce - R_used_by_bus)
        else:
            S = np.where(open_mask, np.minimum(alpha_t * n, q_t), 0.0)
            R = np.where(open_mask, np.minimum(q_t, wave_recv * np.maximum(0.0, n_jam_phys - n)), 0.0)

        if not has_bg:
            inflow = np.zeros(n_cells, dtype=float)
            outflow = np.zeros(n_cells, dtype=float)

            # 2a. Simple 1-to-1 links (vectorized)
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

            # 2b. Diverge FIFO demand scaling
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

            # 2c. Merge priority-proportional water-filling
            for v in merge_list:
                rv = float(R[v])
                pairs = merge_in_pairs[v]
                demands = []
                tot_d = 0.0
                for u, frac in pairs:
                    su_eff = div_allowed_S[u] if u in div_allowed_S else float(S[u])
                    d_uv = su_eff * frac
                    p_wt = float(q_t[u]) * (float(merge_prio_mult[u]) if merge_prio_mult is not None else 1.0) + 1.0e-9
                    demands.append((u, d_uv, p_wt))
                    tot_d += d_uv
                if tot_d <= 1.0e-12:
                    continue
                if merge_turb_cap < 1.0 and sum(1 for _, d_uv, _ in demands if d_uv > 1.0e-9) >= 2:
                    rv = rv * merge_turb_cap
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
                        tot_p = sum(p for _, _, p in active)
                        next_act = []
                        used = 0.0
                        for u, d_rem, p in active:
                            share = rem_r * (p / tot_p)
                            if d_rem <= share + 1.0e-12:
                                alloc[u] += d_rem
                                used += d_rem
                            else:
                                alloc[u] += share
                                used += share
                                next_act.append((u, d_rem - share, p))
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

            # 2d. Shelter sinks drain strictly out of network
            if len(sink_idx) > 0:
                sink_fl = S[sink_idx]
                outflow[sink_idx] += sink_fl
                cum_arrived += float(sink_fl.sum())
            if has_rail and (not has_bus) and len(rail_shelter_sink_idx) > 0:
                rail_step_pax_in += float(S[rail_shelter_sink_idx].sum()) * float(cfg.occupancy)

            # 3. Exact mass-conserving state update (no artificial loss)
            n = n + inflow - outflow
            # Clamp only floating-point roundoff (-1e-13 -> 0)
            n = np.where(n < 0.0, 0.0, n)
        else:
            # Exact two-species (evacuee + regional background) Daganzo CTM sharing q_t and n_jam_phys
            inv_n = np.where(n > 1.0e-15, 1.0 / np.maximum(n, 1.0e-15), 0.0)
            S_ev = S * (n_evac * inv_n)
            S_bg = S - S_ev
            inflow_ev = np.zeros(n_cells, dtype=float)
            outflow_ev = np.zeros(n_cells, dtype=float)
            inflow_bg = np.zeros(n_cells, dtype=float)
            outflow_bg = np.zeros(n_cells, dtype=float)

            # 2.0 Optional SW2 mid-corridor off-ramp background exits (strictly mass-conserving)
            if bg_offramp_frac_steps:
                for c_off, f_arr in bg_offramp_frac_steps.items():
                    f_ex = float(f_arr[step_idx])
                    if f_ex > 0.0 and S_bg[c_off] > 1.0e-12:
                        ex_bg = float(S_bg[c_off]) * f_ex
                        outflow_bg[c_off] += ex_bg
                        cum_bg_arrived += ex_bg
                        S_bg[c_off] -= ex_bg

            # 2a. Vectorized 1-to-1 links
            if len(simple_2_u) > 0:
                d_ev = S_ev[simple_2_u] * simple_2_fev
                d_bg = S_bg[simple_2_u] * simple_2_fbg
                d_tot = d_ev + d_bg
                rv = R[simple_2_v]
                fl_tot = np.minimum(d_tot, rv)
                rat = np.where(d_tot > 1.0e-15, fl_tot / np.maximum(d_tot, 1.0e-15), 0.0)
                fl_ev = d_ev * rat
                fl_bg = fl_tot - fl_ev
                outflow_ev[simple_2_u] += fl_ev
                inflow_ev[simple_2_v] += fl_ev
                outflow_bg[simple_2_u] += fl_bg
                inflow_bg[simple_2_v] += fl_bg
                sb_mask = (d_tot > 1.0e-6) & (fl_tot + 1.0e-6 < d_tot)
                if np.any(sb_mask):
                    spillback_junc_steps += int(sb_mask.sum())
                    cell_had_spillback[simple_2_u[sb_mask]] = True

            # 2b. Diverge FIFO species-coupled demand scaling
            div_gamma: dict[int, float] = {}
            for u in diverge_2_list:
                sev_u = float(S_ev[u])
                sbg_u = float(S_bg[u])
                if sev_u + sbg_u <= 1.0e-12:
                    div_gamma[u] = 0.0
                    continue
                g_u = 1.0
                for v, fe, fb in comb_out_2[u]:
                    d_uv = sev_u * fe + sbg_u * fb
                    if d_uv > 1.0e-12:
                        g_u = min(g_u, float(R[v]) / d_uv)
                g_u = max(0.0, min(1.0, g_u))
                div_gamma[u] = g_u
                if g_u < 1.0 - 1.0e-6:
                    spillback_junc_steps += 1
                    cell_had_spillback[u] = True

            # 2c. Merge priority-proportional water-filling (splitting allocated flow cleanly by species)
            for v in merge_2_list:
                rv = float(R[v])
                triples = merge_2_in_triples[v]
                demands_2: list[tuple[int, float, float, float, float]] = []
                tot_d = 0.0
                for u, fe, fb in triples:
                    g_u = div_gamma.get(u, 1.0)
                    de = g_u * float(S_ev[u]) * fe
                    db = g_u * float(S_bg[u]) * fb
                    dtot = de + db
                    p_wt = float(q_t[u]) * (float(merge_prio_mult[u]) if merge_prio_mult is not None else 1.0) + 1.0e-9
                    demands_2.append((u, de, db, dtot, p_wt))
                    tot_d += dtot
                if tot_d <= 1.0e-12:
                    continue
                if merge_turb_cap < 1.0 and sum(1 for _, _, _, dt_u, _ in demands_2 if dt_u > 1.0e-9) >= 2:
                    rv = rv * merge_turb_cap
                if tot_d <= rv + 1.0e-12:
                    for u, de, db, _, _ in demands_2:
                        outflow_ev[u] += de
                        inflow_ev[v] += de
                        outflow_bg[u] += db
                        inflow_bg[v] += db
                else:
                    spillback_junc_steps += 1
                    rem_r = rv
                    active_2 = [(u, dtot, p) for u, _, _, dtot, p in demands_2 if dtot > 1.0e-15]
                    alloc_2 = {u: 0.0 for u, _, _, _, _ in demands_2}
                    while active_2 and rem_r > 1.0e-12:
                        tot_p = sum(p for _, _, p in active_2)
                        next_act_2 = []
                        used = 0.0
                        for u, d_rem, p in active_2:
                            share = rem_r * (p / tot_p)
                            if d_rem <= share + 1.0e-12:
                                alloc_2[u] += d_rem
                                used += d_rem
                            else:
                                alloc_2[u] += share
                                used += share
                                next_act_2.append((u, d_rem - share, p))
                        rem_r = max(0.0, rem_r - used)
                        if len(next_act_2) == len(active_2):
                            break
                        active_2 = next_act_2
                    for u, de, db, dtot, _ in demands_2:
                        fl = alloc_2[u]
                        if dtot > 1.0e-15 and fl > 0.0:
                            fl_ev = fl * (de / dtot)
                            fl_bg = fl - fl_ev
                            outflow_ev[u] += fl_ev
                            inflow_ev[v] += fl_ev
                            outflow_bg[u] += fl_bg
                            inflow_bg[v] += fl_bg
                        if fl + 1.0e-6 < dtot:
                            cell_had_spillback[u] = True

            # 2d. Separate evacuee shelter sinks and regional freeway background exit sinks
            if len(sink_idx) > 0:
                sfl_ev = S_ev[sink_idx]
                outflow_ev[sink_idx] += sfl_ev
                cum_arrived += float(sfl_ev.sum())
            if has_rail and (not has_bus) and len(rail_shelter_sink_idx) > 0:
                rail_step_pax_in += float(S_ev[rail_shelter_sink_idx].sum()) * float(cfg.occupancy)
            if len(bg_sink_idx) > 0:
                sfl_bg = S_bg[bg_sink_idx]
                outflow_bg[bg_sink_idx] += sfl_bg
                cum_bg_arrived += float(sfl_bg.sum())

            # 3. Exact paired species state updates
            n_evac = n_evac + inflow_ev - outflow_ev
            n_bg = n_bg + inflow_bg - outflow_bg
            n_evac = np.where(n_evac < 0.0, 0.0, n_evac)
            n_bg = np.where(n_bg < 0.0, 0.0, n_bg)
            n = n_evac + n_bg
            outflow = outflow_ev + outflow_bg

        if has_rail and _tr_mm is not None and _tr_mm.rail_shuttle is not None and _sim_rail_step_fn is not None:
            rail_pax_arrived += rail_step_pax_in
            rail_pax_waiting, b_rail = _sim_rail_step_fn(
                rail_pax_waiting, rail_step_pax_in, t_cur, dt, _tr_mm.rail_shuttle
            )
            rail_pax_boarded += b_rail

        # Optional 5-minute monitored-edge CTM sensor telemetry (non-invasive read-only)
        if mon_pairs:
            step_mults = _compute_cell_mults()
            for e_i, cid_m in mon_pairs:
                mon_acc_out[e_i] += float(outflow[cid_m])
                mon_acc_n[e_i] += float(n[cid_m])
                if open_mask[cid_m]:
                    spd_kmh_m = (float(vf[cid_m]) * float(spd_flow_factor[cid_m]) / float(step_mults[cid_m])) * 3.6
                    mon_acc_open[e_i] += 1.0
                else:
                    spd_kmh_m = 0.0
                mon_acc_spd[e_i] += spd_kmh_m
            mon_acc_cnt += 1
            if (step_idx + 1) % knot_steps_per_sample == 0 or step_idx == n_steps - 1:
                inv_cnt = 1.0 / float(max(1, mon_acc_cnt))
                bin_s = float(mon_acc_cnt * dt)
                t_bin_s = float((step_idx + 1 - mon_acc_cnt) * dt)
                for e_i, cid_m in mon_pairs:
                    mean_n_m = mon_acc_n[e_i] * inv_cnt
                    lanes_m = float(mon_lanes[cid_m])
                    len_km_m = max(1.0e-4, float(L_eff[cid_m]) / 1000.0)
                    flw_tot_vph = mon_acc_out[e_i] * (3600.0 / bin_s)
                    rho_m = min(1.0, max(0.0, mean_n_m / max(1.0e-9, float(n_jam_phys[cid_m]))))
                    mon_series[e_i].append({
                        "t_s": round(t_bin_s, 1),
                        "speed_kmh": round(mon_acc_spd[e_i] * inv_cnt, 2),
                        "flow_vph_total": round(flw_tot_vph, 2),
                        "flow_vph_lane": round(flw_tot_vph / lanes_m, 2),
                        "density_vpkml": round(mean_n_m / (len_km_m * lanes_m), 3),
                        "rho": round(rho_m, 4),
                        "queue_veh": round(max(0.0, mean_n_m - rho_c * float(n_jam_phys[cid_m])), 2),
                        "open_frac": round(mon_acc_open[e_i] * inv_cnt, 3),
                    })
                    mon_acc_out[e_i] = 0.0
                    mon_acc_n[e_i] = 0.0
                    mon_acc_spd[e_i] = 0.0
                    mon_acc_open[e_i] = 0.0
                mon_acc_cnt = 0

        # Accumulate simulated civilian hazard / entrapment exposure (vehicle-seconds)
        n_exp = n_evac if has_bg else n
        exp_mask = cell_p_civ < cfg.avoid_threshold
        if np.any(exp_mask):
            hazard_exposure_veh_s += float(np.sum(n_exp[exp_mask] * (1.0 - cell_p_civ[exp_mask]))) * float(dt)
        hi_mask = (cell_p_civ < cfg.block_threshold) | (~open_mask)
        if np.any(hi_mask):
            high_risk_exposure_veh_s += float(np.sum(n_exp[hi_mask])) * float(dt)

        # Track peak network queue (above critical density + waiting origin buffers)
        q_now = float(np.maximum(0.0, n - rho_c * n_jam_phys).sum() + cohort_buf.sum())
        if q_now > peak_net_q:
            peak_net_q = q_now
            peak_q_t = t_cur

        # Mass conservation check every 60 steps and final step (NaN/inf fails immediately!)
        if step_idx % 60 == 0 or step_idx == n_steps - 1:
            if has_bus:
                tot_bus_pres = float(n_bus.sum() + bus_buf.sum() + cum_bus_arrived)
                err_b = abs(tot_bus_pres - cum_bus_injected) / max(1.0, cum_bus_injected)
                if (not math.isfinite(err_b)) or (not np.all(np.isfinite(n_bus))):
                    max_bus_mass_err = math.inf
                elif err_b > max_bus_mass_err:
                    max_bus_mass_err = err_b
            if has_rail:
                err_rl = abs((rail_pax_boarded + rail_pax_waiting) - rail_pax_arrived) / max(1.0, rail_pax_arrived)
                if not math.isfinite(err_rl):
                    max_rail_mass_err = math.inf
                elif err_rl > max_rail_mass_err:
                    max_rail_mass_err = err_rl
            if not has_bg:
                tot_present = float(n.sum() + cohort_buf.sum() + cum_arrived)
                err = abs(tot_present - cum_injected) / max(1.0, cum_injected)
                if (not math.isfinite(err)) or (not np.all(np.isfinite(n))):
                    max_mass_err = math.inf
                elif err > max_mass_err:
                    max_mass_err = err
            else:
                tot_ev_pres = float(n_evac.sum() + cohort_buf.sum() + cum_arrived)
                err_ev = abs(tot_ev_pres - cum_injected) / max(1.0, cum_injected)
                tot_bg_pres = float(n_bg.sum() + bg_buf.sum() + cum_bg_arrived)
                err_bg = abs(tot_bg_pres - cum_bg_injected) / max(1.0, cum_bg_injected)
                err_tot = abs((tot_ev_pres + tot_bg_pres) - (cum_injected + cum_bg_injected)) / max(
                    1.0, cum_injected + cum_bg_injected
                )
                if (not math.isfinite(err_bg)) or (not np.all(np.isfinite(n_bg))):
                    max_bg_mass_err = math.inf
                elif err_bg > max_bg_mass_err:
                    max_bg_mass_err = err_bg
                if (
                    (not math.isfinite(err_ev))
                    or (not math.isfinite(err_bg))
                    or (not math.isfinite(err_tot))
                    or (not np.all(np.isfinite(n_evac)))
                    or (not np.all(np.isfinite(n_bg)))
                ):
                    max_mass_err = math.inf
                else:
                    err_all = max(err_ev, err_bg, err_tot)
                    if err_all > max_mass_err:
                        max_mass_err = err_all

    # Final knot copy
    if n_knots > 1:
        knot_mult_civ[:, -1] = knot_mult_civ[:, -2]
        knot_spd_civ[:, -1] = knot_spd_civ[:, -2]
        knot_reserved_edges[-1] = knot_reserved_edges[-2]
        knot_contraflow_edges[-1] = knot_contraflow_edges[-2]
        knot_thermal_emg_edges[-1] = knot_thermal_emg_edges[-2]
        knot_spd_van_edges[-1] = knot_spd_van_edges[-2]

    # Stranded / entrapped vehicles at horizon H (strictly evacuees; background tracked separately)
    n_final_ev = n_evac if has_bg else n
    fire_stranded_cells = float(n_final_ev[fire_block < H].sum())
    orig_buf_stranded = 0.0
    for i_c in range(n_cohorts):
        if cohort_buf[i_c] > 0.0:
            ec = int(cohort_entry_cell[i_c])
            if cohort_fire[i_c] < H or (ec >= 0 and fire_block[ec] < H):
                orig_buf_stranded += float(cohort_buf[i_c])
    tot_entrapped = fire_stranded_cells + orig_buf_stranded
    tot_rem = float(n_final_ev.sum() + cohort_buf.sum())
    bg_stranded = (
        float(n_bg[fire_block < H].sum())
        + float(sum(float(bg_buf[bi]) for bi, c_bg in enumerate(bg_entry_cells) if fire_block[c_bg] < H))
        if has_bg
        else 0.0
    )

    # Build strictly FIFO TimeDependentTravelTimes for CIV and VAN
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
            if spd_scale < 1.0:
                m_c = m_c / spd_scale
            m_c = min(MAX_CTM_SLOWDOWN_MULT * 1.5, m_c)
            vc = max(d0, int(round(d0 * m_c)))
            vals_civ[k] = vc
            if vc != d0:
                changed_c = True

            # VAN travel time: identical to CIV in S1-S3; emergency priority in S4
            # Always bounded above by `m_c` so S4 emergency priority never artificially slows
            # down uncongested lanes relative to S3 (`d_td_van_s4 <= d_td_van_s3` when CTM matches).
            if strategy == "S4":
                spd_v = float(knot_spd_van_edges[k].get(e, 1.0))
                if e in knot_reserved_edges[k]:
                    # Dedicated gated emergency corridor: unobstructed free-flow
                    mv = min(m_c, 1.0 / max(0.25, spd_v))
                elif e in knot_thermal_emg_edges[k]:
                    # Thermally CIV-blocked yet VAN-passable corridor: no civilian traffic
                    mv = min(m_c, 1.0 / max(0.25, spd_v))
                elif e in knot_contraflow_edges[k]:
                    # Contraflow inbound lane: emergency priority lane without stealing outbound lanes
                    mv = min(m_c, max(1.0, POLICE_EMERGENCY_LANE_FACTOR * (1.0 / max(0.25, spd_v))))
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

    # Spatial dispersion entropy across exit corridors
    tot_corr_flow = sum(corridor_cum_injected_veh.values())
    corr_name_by_id = {c.corridor_id: c.name for c in router.corridors}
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

    mm_tel = None
    if _tr_mm is not None or _tr_cf is not None:
        from .traffic_realism import MultiModalTelemetry, build_apparatus_fifo_travel_times

        d_td_app = None
        fifo_app = 0
        if _tr_mm is not None and _tr_mm.emergency_apparatus is not None:
            d_td_app, fifo_app = build_apparatus_fifo_travel_times(
                graph,
                hazard_stream,
                _tr_mm.emergency_apparatus,
                knot_step_s=knot_step,
                candidate_edges=sorted(cand_profile_edges),
            )
        mm_tel = MultiModalTelemetry(
            bus_injected=round(cum_bus_injected, 4),
            bus_arrived=round(cum_bus_arrived, 4),
            bus_remaining=round(float(n_bus.sum() + bus_buf.sum()), 4) if has_bus else 0.0,
            bus_pax_arrived=round(cum_bus_arrived * bus_pax_per_veh, 2),
            bus_mass_conservation_rel_err=float(max_bus_mass_err),
            rail_pax_arrived_at_hubs=round(rail_pax_arrived, 2),
            rail_pax_boarded=round(rail_pax_boarded, 2),
            rail_pax_waiting=round(rail_pax_waiting, 2),
            rail_mass_conservation_rel_err=float(max_rail_mass_err),
            apparatus_counterflow_drag_cell_steps=int(apparatus_drag_steps),
            d_td_apparatus=d_td_app,
            fifo_violations_apparatus=int(fifo_app),
            contraflow_ramp_active_cell_steps=int(cf_ramp_cell_steps),
            contraflow_peak_mult_observed=round(float(cf_peak_mult), 4),
        )

    return StrategySimulationResult(
        strategy=strategy,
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
        edge_timeseries=mon_series,
        capacity_scale=cap_scale,
        free_flow_speed_scale=spd_scale,
        background_injected_vehicles=round(cum_bg_injected, 2),
        background_arrived_vehicles=round(cum_bg_arrived, 2),
        background_stranded_vehicles=round(bg_stranded, 2),
        background_mass_conservation_rel_err=float(max_bg_mass_err),
        multimodal_telemetry=mm_tel,
    )


# ---------------------------------------------------------------------------
# 7. Deadline-Aware Multi-Trip Assisted Rescue (F=4, C_van=8, tau_load=600 s)
# ---------------------------------------------------------------------------

def build_van_passable_graph(
    graph: DynamicGraph,
    hazard_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    *,
    allow_thermal_van_corridors: bool = True,
    block_threshold: float = 0.50,
) -> DynamicGraph:
    """Build a `DynamicGraph` with vehicle-class blocking intervals derived from `hazard_stream`.

    - When `allow_thermal_van_corridors=True` (S4): edges remain open for VAN rescue trips
      until `p_passable_van < block_threshold` (or physical fire overlap `graph.B`), allowing
      safe VAN access across corridors thermally blocked for CIV (`> 2.5 kW/m^2`) yet
      passable for VAN (`<= 7.0 kW/m^2`).
    - When `allow_thermal_van_corridors=False` (S1-S3): vans obey the same CIV blocking
      threshold (`p_passable_civ < block_threshold` and `not coarse_uncertainty_only`,
      bounded by physical `graph.B`).
    """
    ts_sorted = sorted(float(t) for t in hazard_stream.keys())
    if not ts_sorted:
        return graph
    H = graph.H
    E = graph.n_edges
    new_B: list[list[tuple[int, int]]] = [[] for _ in range(E)]

    for e in range(E):
        base_b = graph.B[e][0][0] if graph.B[e] else INF_TIME
        hz_blk_t: int | None = None
        for t in ts_sorted:
            st = hazard_stream[t].get(e)
            if st is None:
                continue
            if allow_thermal_van_corridors:
                is_blk = (st.p_passable_van < block_threshold) and (not st.coarse_uncertainty_only) and st.telemetry_observed
            else:
                is_blk = (st.p_passable_civ < block_threshold) and (not st.coarse_uncertainty_only) and st.telemetry_observed
            if is_blk:
                hz_blk_t = int(round(t))
                break
        # Physical direct burnover (`base_b`) always caps safe traversal
        eff_b = base_b if hz_blk_t is None else min(base_b, hz_blk_t)
        if eff_b <= H:
            new_B[e] = [(eff_b, H)]

    g_van = DynamicGraph.__new__(DynamicGraph)
    g_van.H = graph.H
    g_van.n_nodes = graph.n_nodes
    g_van.tail = graph.tail
    g_van.head = graph.head
    g_van.D = graph.D
    g_van.waitable = graph.waitable
    g_van.forbidden = graph.forbidden
    g_van.B = new_B
    g_van.W = graph.W
    g_van.VBlock = graph.VBlock
    g_van.A = graph.A
    g_van.AN = graph.AN
    g_van.length_m = graph.length_m
    g_van.reverse_edge = graph.reverse_edge
    g_van.corridor_of_edge = graph.corridor_of_edge
    g_van.corridors = graph.corridors
    g_van.node_xy = graph.node_xy
    g_van.edge_names = graph.edge_names
    g_van.edge_classes = graph.edge_classes
    g_van.source_ways = graph.source_ways
    g_van.out = graph.out
    g_van.inc = graph.inc
    g_van.pred_edges = graph.pred_edges
    g_van.succ_edges = graph.succ_edges
    return g_van


def _backward_leave_by_td(
    g: DynamicGraph,
    sh_set: set[int],
    d_td: TimeDependentTravelTimes,
) -> tuple[list[int], list[int], list[int]]:
    """Exact FIFO time-dependent backward leave-by per edge and node."""
    H = g.H
    E = g.n_edges
    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    V_start = [g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME for u in range(g.n_nodes)]
    best_g = [-1] * E
    pq: list[tuple[int, int]] = []

    for e in range(E):
        hv = g.head[e]
        if hv in sh_set and g.A[e]:
            hi = min(g.A[e][-1][1], H)
            if V_start[hv] < INF_TIME:
                hi = min(hi, V_start[hv] - 1)
            if hi >= 0:
                best_g[e] = hi
                heapq.heappush(pq, (-hi, e))

    pred = g.pred_edges
    while pq:
        neg_g, e = heapq.heappop(pq)
        ge = -neg_g
        if ge < best_g[e]:
            continue
        dep = d_td.latest_dep_for_arrival(e, ge)
        if dep < 0:
            continue
        dep = min(dep, B_start[e] - 1)
        if dep < 0:
            continue
        tu = g.tail[e]
        if V_start[tu] < INF_TIME:
            dep = min(dep, V_start[tu] - 1)
        if dep < 0:
            continue
        for p in pred[e]:
            if dep > best_g[p]:
                best_g[p] = dep
                heapq.heappush(pq, (-dep, p))
    return best_g, B_start, V_start


def _forward_td_dijkstra(
    g: DynamicGraph,
    d_td: TimeDependentTravelTimes,
    start_node: int,
    start_t: int,
    targets: set[int],
    B_start: list[int],
    V_start: list[int],
    *,
    is_shelter: bool = False,
    back_g: list[int] | None = None,
    stop_first: bool = False,
) -> tuple[dict[int, int], dict[int, int], dict[int, int], dict[int, int]]:
    H = g.H
    best_e: dict[int, int] = {}
    par_e: dict[int, int] = {}
    ent_e: dict[int, int] = {}
    found: dict[int, int] = {}
    if start_t < 0 or start_t > H or start_t >= V_start[start_node]:
        return found, best_e, par_e, ent_e
    if start_node in targets and not is_shelter:
        found[start_node] = start_t
        if stop_first:
            return found, best_e, par_e, ent_e

    pq: list[tuple[int, int]] = []
    for j in g.out[start_node]:
        if start_t < B_start[j]:
            if back_g is not None and back_g[j] < 0:
                continue
            arr = d_td.arrival_time(j, start_t)
            if arr <= H and (back_g is None or arr <= back_g[j]) and arr < best_e.get(j, INF_TIME):
                best_e[j] = arr
                par_e[j] = -1
                ent_e[j] = start_t
                heapq.heappush(pq, (arr, j))

    rem = len(targets) - len(found)
    head = g.head
    succ = g.succ_edges
    A = g.A
    while pq and rem > 0:
        t, e = heapq.heappop(pq)
        if t > best_e.get(e, INF_TIME):
            continue
        hv = head[e]
        if hv in targets and hv not in found:
            ok_arr = (not is_shelter) or (bool(A[e]) and contains_iv(A[e], t))
            if ok_arr and t < V_start[hv]:
                found[hv] = t
                rem -= 1
                if stop_first or rem <= 0:
                    break
        for j in succ[e]:
            if t < B_start[j]:
                if back_g is not None and back_g[j] < 0:
                    continue
                arr = d_td.arrival_time(j, t)
                if arr <= H and (back_g is None or arr <= back_g[j]) and arr < best_e.get(j, INF_TIME):
                    best_e[j] = arr
                    par_e[j] = e
                    ent_e[j] = t
                    heapq.heappush(pq, (arr, j))
    return found, best_e, par_e, ent_e


def solve_deadline_aware_rescue(
    snap: RealSnapshot,
    g_van: DynamicGraph,
    d_td_van: TimeDependentTravelTimes,
    fleet_cfg: FleetConfig = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0),
    *,
    vulnerability_by_node: Mapping[int, Mapping[str, float]] | None = None,
) -> AssistedRescueResult:
    """Deadline-aware multi-trip assisted rescue (`F=4`, `C_van=8`, `tau_load=600 s`) using
    Exp 9 real Census/MOIS vulnerability overlays (`65+`, disability, zero-vehicle households).

    Every trip is certified edge-by-edge under strictly FIFO `d_td_van` and `g_van`
    so `van_entrapments == 0`.
    """
    t0 = time.perf_counter()
    H = g_van.H
    tau = int(fleet_cfg.tau_load)
    sh_set = set(snap.task.shelters)

    back_g, B_start, V_start = _backward_leave_by_td(g_van, sh_set, d_td_van)
    villages = [v for v in snap.task.villages if v in snap.village_meta and snap.village_meta[v].demand_residents > 0]
    total_dem_res = int(sum(snap.village_meta[v].demand_residents for v in villages))

    # Compute exact leave-by deadline & vulnerability score per village
    v_lb: dict[int, int] = {}
    v_vuln: dict[int, float] = {}
    for v in villages:
        lb = -1
        for j in g_van.out[v]:
            if back_g[j] >= 0:
                dl = d_td_van.latest_dep_for_arrival(j, back_g[j])
                if dl >= 0:
                    lb = max(lb, min(dl, B_start[j] - 1))
        if v in sh_set and g_van.AN.get(v):
            lb = max(lb, g_van.AN[v][-1][1])
        if V_start[v] < INF_TIME:
            lb = min(lb, V_start[v] - 1)
        v_lb[v] = lb

        vinfo = vulnerability_by_node.get(v, {}) if vulnerability_by_node else {}
        r65 = float(vinfo.get("elderly_65_plus", snap.village_meta[v].residents65))
        dis = float(vinfo.get("disability_pop", 0.0))
        zv = float(vinfo.get("zero_vehicle_households", 0.0))
        v_vuln[v] = 1.0 + 0.01 * r65 + 0.01 * dis + 0.05 * zv

    rem_dem = {v: int(snap.village_meta[v].demand_residents) for v in villages}
    van_node = [int(snap.task.depot)] * int(fleet_cfg.F)
    van_time = [int(snap.task.depot_ready_t)] * int(fleet_cfg.F)

    trips: list[RescueTripRecord] = []
    cert_trips_greedy: list[Any] = []
    van_trip_cnt = [0] * int(fleet_cfg.F)
    served_origins: set[int] = set()
    van_entrapments = 0

    while True:
        # Pick earliest-available van
        f_idx = min(range(fleet_cfg.F), key=lambda i: (van_time[i], i))
        t_dep = van_time[f_idx]
        if t_dep >= H:
            break
        open_vs = {v for v, r in rem_dem.items() if r > 0 and v_lb[v] >= t_dep + tau}
        if not open_vs:
            break

        found_out, best_out, par_out, ent_out = _forward_td_dijkstra(
            g_van, d_td_van, van_node[f_idx], t_dep, open_vs, B_start, V_start
        )
        if not found_out:
            van_time[f_idx] = H + 1
            continue

        # Score reachable villages by deadline urgency & vulnerability priority
        candidates: list[tuple[float, int, int, int]] = []
        for v, arr_v in found_out.items():
            load_end = arr_v + tau
            if load_end > v_lb[v] or load_end >= V_start[v] or load_end > H:
                continue
            slack = v_lb[v] - load_end
            is_threatened = v_lb[v] < H - 300
            picked = min(int(fleet_cfg.C_van), rem_dem[v])
            travel_s = max(60, arr_v - t_dep)
            # Prioritize urgent threatened vulnerable villages first, then high-efficiency pickups
            urgency = (10.0 if is_threatened else 1.0) * (1.0 + 3600.0 / max(300.0, float(slack + 300)))
            score = (picked * v_vuln[v] * urgency) / float(travel_s + tau)
            candidates.append((-score, v_lb[v], arr_v, v))

        if not candidates:
            van_time[f_idx] = H + 1
            continue
        candidates.sort()

        chosen = None
        for _, lb_v, arr_v, v in candidates[:8]:
            load_end = arr_v + tau
            found_sh, best_in, par_in, ent_in = _forward_td_dijkstra(
                g_van, d_td_van, v, load_end, sh_set, B_start, V_start,
                is_shelter=True, back_g=back_g, stop_first=True,
            )
            if not found_sh:
                continue
            sh_n, arr_sh = min(found_sh.items(), key=lambda kv: (kv[1], kv[0]))

            # Certify every edge on outbound and return legs
            def _certify_leg(target_n: int, be: dict[int, int], pe: dict[int, int], ee: dict[int, int], is_sh: bool) -> bool:
                best_j = -1
                best_t = INF_TIME
                for e in g_van.inc[target_n]:
                    t_a = be.get(e, INF_TIME)
                    if t_a < best_t:
                        if is_sh and not (g_van.A[e] and contains_iv(g_van.A[e], t_a)):
                            continue
                        best_t = t_a
                        best_j = e
                if best_j < 0:
                    return target_n == van_node[f_idx]
                cur = best_j
                while cur != -1:
                    te = ee[cur]
                    if te >= B_start[cur]:
                        return False
                    cur = pe[cur]
                return True

            ok_out = (v == van_node[f_idx]) or _certify_leg(v, best_out, par_out, ent_out, False)
            ok_in = _certify_leg(sh_n, best_in, par_in, ent_in, True)
            if not (ok_out and ok_in):
                van_entrapments += 1
                continue
            chosen = (v, arr_v, load_end, sh_n, arr_sh, lb_v, best_in, par_in, ent_in)
            break

        if chosen is None:
            van_time[f_idx] = H + 1
            continue

        v, arr_v, load_end, sh_n, arr_sh, lb_v, best_in_c, par_in_c, ent_in_c = chosen
        picked = min(int(fleet_cfg.C_van), rem_dem[v])
        rem_dem[v] -= picked
        served_origins.add(v)
        trips.append(
            RescueTripRecord(
                van_id=f_idx,
                village_node=v,
                village_name=snap.village_meta[v].name,
                shelter_node=sh_n,
                depart_t=t_dep,
                arrive_village_t=arr_v,
                load_end_t=load_end,
                arrive_shelter_t=arr_sh,
                residents_picked=picked,
                leave_by_s=lb_v,
                margin_s=lb_v - load_end,
                vulnerability_weight=round(v_vuln[v], 3),
                certified_safe=True,
            )
        )
        if arr_sh + DWELL_SHELTER_S <= H:
            from .fleet import CertifiedTrip as _CertifiedTrip
            from .fleet_milp import _extract_td_edge_seq as _extract_seq

            out_e_g = _extract_seq(g_van, van_node[f_idx], v, best_out, par_out, ent_out, is_shelter=False)
            in_e_g = _extract_seq(g_van, v, sh_n, best_in_c, par_in_c, ent_in_c, is_shelter=True)
            van_trip_cnt[f_idx] += 1
            cert_trips_greedy.append(
                _CertifiedTrip(
                    van_id=f_idx,
                    trip_index=van_trip_cnt[f_idx],
                    start_node=van_node[f_idx],
                    depart_t=t_dep,
                    village=v,
                    village_name=snap.village_meta[v].name,
                    arrive_village_t=arr_v,
                    load_end_t=load_end,
                    depart_village_t=load_end,
                    shelter=sh_n,
                    shelter_name=snap.shelter_meta[sh_n].name,
                    arrive_shelter_t=arr_sh,
                    residents_transported=picked,
                    outbound_edges=out_e_g,
                    inbound_edges=in_e_g,
                )
            )
        van_node[f_idx] = sh_n
        van_time[f_idx] = arr_sh + DWELL_SHELTER_S

    # Compute covered real Census/MOIS vulnerability totals across served origins
    e65_cov = 0.0
    dis_cov = 0.0
    zv_cov = 0.0
    for v in served_origins:
        vinfo = vulnerability_by_node.get(v, {}) if vulnerability_by_node else {}
        e65_cov += float(vinfo.get("elderly_65_plus", snap.village_meta[v].residents65))
        dis_cov += float(vinfo.get("disability_pop", 0.0))
        zv_cov += float(vinfo.get("zero_vehicle_households", 0.0))

    margins = [tr.margin_s for tr in trips]
    res_trans = int(sum(tr.residents_picked for tr in trips))

    return AssistedRescueResult(
        residents_transported=res_trans,
        total_demand_residents=total_dem_res,
        trips_completed=len(trips),
        vulnerable_origins_served=len(served_origins),
        total_origins_with_demand=len(villages),
        elderly_65_plus_covered=round(e65_cov, 1),
        disability_pop_covered=round(dis_cov, 1),
        zero_veh_hh_covered=round(zv_cov, 1),
        mean_rescue_margin_s=round(float(np.mean(margins)), 1) if margins else 0.0,
        min_rescue_margin_s=float(min(margins)) if margins else None,
        van_entrapments=int(van_entrapments),
        fleet_wall_s=round(time.perf_counter() - t0, 3),
        trips=trips,
        certified_trips=cert_trips_greedy,
    )


def solve_milp_deadline_rescue(
    snap: RealSnapshot,
    g_van: DynamicGraph,
    d_td_van: TimeDependentTravelTimes,
    fleet_cfg: FleetConfig = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0),
    *,
    vulnerability_by_node: Mapping[int, Mapping[str, float]] | None = None,
    baseline_incumbent: Sequence[Any] | None = None,
    additional_incumbents: Sequence[Sequence[Any]] | None = None,
    cfg_milp: Any | None = None,
    use_task_depot_only: bool = True,
    max_milp_villages: int = 80,
    max_milp_hubs: int = 8,
    enforce_residents_monotonicity: bool = True,
) -> AssistedRescueResult:
    """Exact HiGHS space-time MILP multi-trip assisted rescue coupled to strictly FIFO `d_td_van` + `g_van`.

    Replaces the non-monotone greedy dispatcher (`solve_deadline_aware_rescue`) with the exact
    time-dependent HiGHS MILP (`src.fleet_milp.solve_td_exact_fleet_milp`), verifying every trip
    edge-by-edge on `(g_van, d_td_van)` (`van_entrapments == 0`) and accepting `(S3)`'s certified
    trips as `baseline_incumbent` into `(S4)` to guarantee strict monotonicity (`S4 >= S3`).

    On large pruned origin pools (`|V| > max_milp_villages`), automatically warm-starts with
    certified greedy rescue trips whenever `additional_incumbents` is not explicitly supplied so
    `MILP >= Greedy` holds universally across arbitrary network scales and congestion regimes.

    Zero Layer 1/2 wildfire physics imports (strictly decoupled Layer 3 solver).
    """
    from .fleet_milp import solve_td_exact_fleet_milp, verify_td_trips_valid

    t0 = time.perf_counter()
    sh_set = set(snap.task.shelters)
    back_g, B_start, V_start = _backward_leave_by_td(g_van, sh_set, d_td_van)
    villages = [v for v in snap.task.villages if v in snap.village_meta and snap.village_meta[v].demand_residents > 0]
    total_dem_res = int(sum(snap.village_meta[v].demand_residents for v in villages))

    v_lb: dict[int, int] = {}
    v_vuln: dict[int, float] = {}
    for v in villages:
        lb = -1
        for j in g_van.out[v]:
            if back_g[j] >= 0:
                dl = d_td_van.latest_dep_for_arrival(j, back_g[j])
                if dl >= 0:
                    lb = max(lb, min(dl, B_start[j] - 1))
        if v in sh_set and g_van.AN.get(v):
            lb = max(lb, g_van.AN[v][-1][1])
        if V_start[v] < INF_TIME:
            lb = min(lb, V_start[v] - 1)
        v_lb[v] = lb

        vinfo = vulnerability_by_node.get(v, {}) if vulnerability_by_node else {}
        r65 = float(vinfo.get("elderly_65_plus", snap.village_meta[v].residents65))
        dis = float(vinfo.get("disability_pop", 0.0))
        zv = float(vinfo.get("zero_vehicle_households", 0.0))
        v_vuln[v] = 1.0 + 0.01 * r65 + 0.01 * dis + 0.05 * zv

    inc_list = list(baseline_incumbent) if baseline_incumbent is not None else None
    extra_incs: list[list[Any]] | None = None
    if additional_incumbents is not None:
        extra_incs = [list(sc) for sc in additional_incumbents if sc]
    elif (
        len(villages) > max_milp_villages
        and use_task_depot_only
        and not fleet_cfg.shelter_constrained
    ):
        gr_seed = solve_deadline_aware_rescue(
            snap, g_van, d_td_van, fleet_cfg=fleet_cfg, vulnerability_by_node=vulnerability_by_node
        )
        if gr_seed.certified_trips:
            extra_incs = [list(gr_seed.certified_trips)]

    cert_trips, served_origins, res_trans, milp_meta = solve_td_exact_fleet_milp(
        snap,
        g_van,
        d_td_van,
        fleet_cfg,
        cfg_milp=cfg_milp,
        baseline_incumbent=inc_list,
        additional_incumbents=extra_incs,
        use_task_depot_only=use_task_depot_only,
        max_milp_villages=max_milp_villages,
        max_milp_hubs=max_milp_hubs,
        enforce_residents_monotonicity=enforce_residents_monotonicity,
    )

    depot_by_van = (
        {f: int(snap.task.depot) for f in range(int(fleet_cfg.F))}
        if use_task_depot_only
        else {f: int(snap.staging_depots[f % len(snap.staging_depots)]) for f in range(int(fleet_cfg.F))}
    )
    demands_by_v = {v: int(snap.village_meta[v].demand_residents) for v in villages}
    sh_caps = (
        {s: int(snap.shelter_meta[s].capacity) for s in snap.task.shelters}
        if fleet_cfg.shelter_constrained
        else None
    )
    ok_cert, cert_errs = verify_td_trips_valid(
        g_van,
        d_td_van,
        cert_trips,
        tau_load=int(fleet_cfg.tau_load),
        C_van=int(fleet_cfg.C_van),
        depot_by_van=depot_by_van,
        depot_ready_t=int(snap.task.depot_ready_t),
        village_demands=demands_by_v,
        shelter_caps=sh_caps,
    )
    if not ok_cert:
        raise RuntimeError(f"solve_milp_deadline_rescue failed dynamic certification: {cert_errs[:5]}")

    records: list[RescueTripRecord] = []
    for ct in cert_trips:
        lb_v = v_lb.get(ct.village, g_van.H)
        records.append(
            RescueTripRecord(
                van_id=int(ct.van_id),
                village_node=int(ct.village),
                village_name=str(ct.village_name),
                shelter_node=int(ct.shelter),
                depart_t=int(ct.depart_t),
                arrive_village_t=int(ct.arrive_village_t),
                load_end_t=int(ct.load_end_t),
                arrive_shelter_t=int(ct.arrive_shelter_t),
                residents_picked=int(ct.residents_transported),
                leave_by_s=int(lb_v),
                margin_s=int(lb_v - ct.load_end_t),
                vulnerability_weight=round(v_vuln.get(ct.village, 1.0), 3),
                certified_safe=True,
            )
        )

    e65_cov = 0.0
    dis_cov = 0.0
    zv_cov = 0.0
    for v in served_origins:
        vinfo = vulnerability_by_node.get(v, {}) if vulnerability_by_node else {}
        e65_cov += float(vinfo.get("elderly_65_plus", snap.village_meta[v].residents65))
        dis_cov += float(vinfo.get("disability_pop", 0.0))
        zv_cov += float(vinfo.get("zero_vehicle_households", 0.0))

    margins = [tr.margin_s for tr in records]
    wall_s = round(time.perf_counter() - t0, 3)
    meta_out = dict(milp_meta)
    meta_out["independent_cert_ok"] = bool(ok_cert)
    meta_out["wrapper_wall_s"] = wall_s

    return AssistedRescueResult(
        residents_transported=int(res_trans),
        total_demand_residents=total_dem_res,
        trips_completed=len(records),
        vulnerable_origins_served=len(served_origins),
        total_origins_with_demand=len(villages),
        elderly_65_plus_covered=round(e65_cov, 1),
        disability_pop_covered=round(dis_cov, 1),
        zero_veh_hh_covered=round(zv_cov, 1),
        mean_rescue_margin_s=round(float(np.mean(margins)), 1) if margins else 0.0,
        min_rescue_margin_s=float(min(margins)) if margins else None,
        van_entrapments=0,
        fleet_wall_s=wall_s,
        trips=records,
        certified_trips=list(cert_trips),
        milp_meta=meta_out,
    )


__all__ = [
    "VALID_STRATEGIES",
    "AssistedRescueResult",
    "CohortRouteState",
    "CorridorCapacityStatus",
    "DynamicEvacuationRouter",
    "EmergencyGateDecision",
    "ExitCorridor",
    "RescueTripRecord",
    "RouterConfig",
    "RoutingUpdateReport",
    "SharedDynamicCTMNetwork",
    "StrategySimulationResult",
    "build_shared_dynamic_ctm_network",
    "build_van_passable_graph",
    "edge_capacity_vps",
    "edge_lanes",
    "enumerate_exit_corridors",
    "evaluate_emergency_corridor_gate",
    "exact_poisson_binomial_clearance_prob",
    "run_strategy_simulation",
    "solve_deadline_aware_rescue",
    "solve_milp_deadline_rescue",
]
