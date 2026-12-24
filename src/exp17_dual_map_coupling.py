"""Experiment 17: Dual-Map Multi-Resolution Evacuation Architecture.

Decouples wildfire evacuation spatial representation into two bidirectionally coupled maps:
  1. Fine Routing & Rescue Map (`G_detail`): 100% of directed OSM edges, turn restrictions
     (`forbidden`), local fire-blocking time intervals (`B`, `VBlock`), shelter admission
     time intervals (`A`, `AN`), and door-to-door assisted-rescue pickup nodes.
  2. Macroscopic Traffic Skeleton (`G_traffic`): ultra-compact contracted skeleton linked to
     `G_detail` through Neighborhood Gateway Portals `{p}` where congestion, hydrodynamic CTM
     queue spillback, dispersed routing, and joint multi-shelter time-expanded flows are solved.

Implements four head-to-head `G_traffic` variants compared against uncontracted `Ref_Full`:
  - `Arm_0_OSM_Tag`: naive GIS filter (`motorway`, `trunk`, `primary`, `secondary`).
  - `Arm_A_Pure_Trunk`: topological multi-origin shared escape skeleton with zero residential
    cut-throughs (neighborhood interiors attach strictly as one-way portal injectors).
  - `Arm_B_Macro_Shortcuts`: `Arm_A` trunk + precomputed multi-portal residential Macro-Shortcut
    super-arcs `(p_i -> p_j)` strictly capped by exact Dinic internal street min-cut capacity
    `q_ij` and conservative chain-shifted fire-blocking onset.
  - `Arm_C_Conditional_Hybrid`: identical topology to `Arm_B`, dynamically unlocking a pocket's
    Macro-Shortcut `(p_i -> p_j)` if and only if its bridged main trunk path becomes fire-blocked
    or portal `p_i` loses trunk shelter reachability.

Strictly decoupled from Layer 1 (sensors/fire models) and Layer 2 physics internals: consumes
only `DynamicGraph`, `EdgeHazardState` streams, and frozen Layer 3 / CTM constants. Zero frozen
files are modified.

All outputs are strictly model outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import heapq
import math
import time
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

import numpy as np

from .ctm_traffic import (
    CTM_DT_S,
    K_JAM_VEH_PER_M_PER_LANE,
    MAX_CTM_SLOWDOWN_MULT,
    ROAD_CLASS_LANES,
    ROAD_CLASS_SAT_FLOW_VPS_PER_LANE,
    TARGET_CELL_LENGTH_M,
    TD_KNOT_STEP_S,
    WAVE_RATIO_W_OVER_VF,
    CTMCell,
    TimeDependentTravelTimes,
    _scurve_departure_weights,
    enforce_fifo_knots,
)
from .dynamic_router import (
    VALID_STRATEGIES,
    AssistedRescueResult,
    CohortRouteState,
    EmergencyGateDecision,
    ExitCorridor,
    RouterConfig,
    SharedDynamicCTMNetwork,
    StrategySimulationResult,
    _reachable_from_shelters,
    _reverse_multi_source_dijkstra,
    _trace_path,
    _verify_all_origins_connected,
    _verify_fifo_strict,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    edge_capacity_vps,
    edge_lanes,
    enumerate_exit_corridors,
    evaluate_emergency_corridor_gate,
    solve_milp_deadline_rescue,
)
from .fleet import FleetConfig
from .hazard_interface import EdgeHazardState, count_monotonicity_violations
from .model import INF_TIME, DynamicGraph, contains_iv
from .traffic_contraflow import POLICE_EMERGENCY_LANE_FACTOR

ARMS: tuple[str, ...] = (
    "Arm_0_OSM_Tag",
    "Arm_A_Pure_Trunk",
    "Arm_B_Macro_Shortcuts",
    "Arm_C_Conditional_Hybrid",
)
ALL_COMPARATORS: tuple[str, ...] = ("Ref_Full",) + ARMS

MAJOR_OSM_CLASSES: frozenset[str] = frozenset({"motorway", "trunk", "primary", "secondary"})
RESIDENTIAL_CLASSES: frozenset[str | None] = frozenset(
    {"residential", "living_street", "service", "track", "path", None}
)
MIN_CUT_CAP_SCALE = 10_000  # Exact integer flow scaling (1e-4 veh/s precision)
FLOW_UNIT_SCALE = 10        # 0.1-vehicle discrete units for joint TE max-flow


# ---------------------------------------------------------------------------
# 1. Core Data Structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MacroShortcut:
    """Min-cut-capacitated residential bypass super-arc `(p_from -> p_to)` across a pocket."""

    shortcut_id: int
    pocket_id: int
    p_from: int                      # detail node ID
    p_to: int                        # detail node ID
    traffic_edge_id: int             # edge index in G_traffic
    orig_edges: tuple[int, ...]      # exact shortest internal path in G_detail
    free_flow_s: int                 # exact sum of D[e] along orig_edges
    length_m: float                  # exact sum of length_m[e] along orig_edges
    min_cut_cap_vps: float           # exact Dinic internal street min-cut capacity (veh/s)
    static_block_s: int              # exact chain-shifted earliest block (INF_TIME if unblocked)
    bridged_trunk_edges: tuple[int, ...] = ()  # trunk super-edges on Arm_A from p_from to p_to
    bridged_trunk_detail_edges: tuple[int, ...] = ()  # underlying G_detail trunk edges bridged


@dataclass(frozen=True)
class ResidentialPocket:
    """Edge-connected residential interior component bounded by trunk Gateway Portals."""

    pocket_id: int
    interior_nodes: tuple[int, ...]
    portals: tuple[int, ...]
    edges: tuple[int, ...]
    origin_nodes: tuple[int, ...]
    portal_metering_cap_vps: dict[int, float]


@dataclass
class DualMapTrafficSkeleton:
    """Complete dual-map representation coupling `G_detail` to a contracted `G_traffic` arm."""

    arm: str
    g_detail: DynamicGraph
    g_traffic: DynamicGraph
    traffic_edge_cap_vps: np.ndarray
    traffic_edge_is_shortcut: np.ndarray
    traffic_edge_orig_edges: list[tuple[int, ...]]
    detail_to_traffic_node: dict[int, int]
    traffic_to_detail_node: list[int]
    trunk_detail_edges: frozenset[int]
    trunk_detail_nodes: frozenset[int]
    detail_edge_to_traffic_edge: dict[int, int]
    pockets: list[ResidentialPocket]
    node_to_pocket: dict[int, int]
    shortcuts: list[MacroShortcut]
    shortcut_by_traffic_edge: dict[int, MacroShortcut]
    origin_portal_links: dict[int, list[tuple[int, tuple[int, ...], int, float]]]
    portal_metering_cap_vps: dict[int, float]
    shelters_detail: tuple[int, ...]
    shelters_traffic: tuple[int, ...]
    live_trunk_detail_nodes: frozenset[int]
    severed_origins_static: tuple[int, ...]
    nearest_portal_severed_origins: tuple[int, ...]
    compression_stats: dict[str, Any]
    build_wall_s: float
    # Precomputed fast flat structures for sub-50 ms single-core live coupled ticks
    _detail_B_base: list[int] = field(default_factory=list, repr=False)
    _detail_V_base: list[int] = field(default_factory=list, repr=False)
    _detail_A_max: list[int] = field(default_factory=list, repr=False)
    _detail_pocket_inc: list[list[int]] = field(default_factory=list, repr=False)
    _detail_trunk_edge_mask: bytearray = field(default_factory=bytearray, repr=False)
    _detail_trunk_node_mask: bytearray = field(default_factory=bytearray, repr=False)
    _traffic_B_base: list[int] = field(default_factory=list, repr=False)
    _traffic_V_base: list[int] = field(default_factory=list, repr=False)
    _traffic_A_max: list[int] = field(default_factory=list, repr=False)
    _traffic_trunk_only_mask: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool), repr=False)


@dataclass
class DualMapLeaveByResult:
    """Result of the 3-step bidirectional leave-by solve (`Upward -> G_traffic -> Downward`)."""

    arm: str
    node_leave_by: list[int]
    portal_deadlines_detail: dict[int, int]
    origin_leave_by: dict[int, int]
    origin_optimal_portal: dict[int, int | None]
    unlocked_shortcut_ids: tuple[int, ...]
    upward_wall_s: float
    traffic_solve_wall_s: float
    downward_wall_s: float
    total_wall_s: float


@dataclass
class JointFlowTimingResult:
    """Joint all-shelters time-expanded Dinic max-flow timing and clearance summary."""

    label: str
    dt_s: int
    H_flow_s: int
    n_graph_nodes: int
    n_graph_edges: int
    n_te_nodes: int
    n_te_arcs: int
    total_demand_veh: float
    max_clearable_veh: float
    clearance_frac: float
    build_wall_s: float
    solve_wall_s: float
    total_wall_s: float


@dataclass
class DualMapReplayResult:
    """Identical-physics `Ref_Full` CTM replay result for any arm (`Ref_Full`, `Arm_0`..`Arm_C`)."""

    arm: str
    strategy: str
    adapter_name: str
    sim: StrategySimulationResult
    # Axis 3 rat-running & cut-resilience metrics (measured strictly on Ref_Full!)
    residential_shortcut_cell_veh_h: float
    residential_shortcut_cell_hazard_veh_h: float
    residential_shortcut_cell_high_risk_veh_h: float
    residential_shortcut_cell_stranded_veh: float
    shortcut_assigned_veh_h: float
    cohorts_using_shortcut_ticks: int
    shortcut_unlock_ticks_total: int
    unrouted_severed_origins_t0: int
    unrouted_severed_origins_peak: int
    unrouted_severed_veh: float
    # Axis 1 coupled live tick timings (1-core measured inside replay)
    coupled_tick_median_ms: float
    coupled_tick_p95_ms: float
    coupled_tick_max_ms: float
    # Door-to-door assisted rescue on full G_detail (S4 / S3)
    rescue_milp: AssistedRescueResult | None = None
    rescue_dual_projected_milp: AssistedRescueResult | None = None
    rescue_dual_projected_cert_ok: bool | None = None


# ---------------------------------------------------------------------------
# 2. Exact Dinic Max-Flow Helpers (Pocket Min-Cut & Joint Time-Expanded Flow)
# ---------------------------------------------------------------------------

class _Dinic:
    """Compact array-backed Dinic max-flow for exact min-cut and time-expanded flows."""

    __slots__ = ("n", "adj")

    def __init__(self, n: int) -> None:
        self.n = int(n)
        self.adj: list[list[list[int]]] = [[] for _ in range(self.n)]

    def add_edge(self, u: int, v: int, cap: int) -> None:
        if cap <= 0:
            return
        fwd = [v, int(cap), len(self.adj[v])]
        bwd = [u, 0, len(self.adj[u])]
        self.adj[u].append(fwd)
        self.adj[v].append(bwd)

    def max_flow(self, s: int, t: int, limit: int | None = None) -> int:
        if s == t:
            return 0
        n = self.n
        adj = self.adj
        total = 0
        inf_cap = 1 << 60
        while True:
            if limit is not None and total >= limit:
                break
            level = [-1] * n
            level[s] = 0
            q = deque([s])
            while q:
                u = q.popleft()
                lu1 = level[u] + 1
                for e in adj[u]:
                    if e[1] > 0:
                        v = e[0]
                        if level[v] < 0:
                            level[v] = lu1
                            if v == t:
                                q.clear()
                                break
                            q.append(v)
            if level[t] < 0:
                break
            it = [0] * n

            def _dfs(u: int, pushed: int) -> int:
                if u == t or pushed == 0:
                    return pushed
                adj_u = adj[u]
                lu1 = level[u] + 1
                while it[u] < len(adj_u):
                    e = adj_u[it[u]]
                    v = e[0]
                    cap = e[1]
                    if cap > 0 and level[v] == lu1:
                        tr = _dfs(v, pushed if pushed < cap else cap)
                        if tr > 0:
                            e[1] -= tr
                            adj[v][e[2]][1] += tr
                            return tr
                    it[u] += 1
                return 0

            while True:
                rem = (limit - total) if limit is not None else inf_cap
                if rem <= 0:
                    break
                pushed = _dfs(s, rem)
                if pushed == 0:
                    break
                total += pushed
        return total


def compute_pocket_min_cut_vps(
    g_detail: DynamicGraph,
    pocket_edges: Sequence[int],
    p_from: int,
    p_to: int,
    trunk_nodes: frozenset[int] | set[int],
    *,
    edge_caps: Sequence[float] | None = None,
) -> float:
    """Compute the exact directed `p_from -> p_to` internal street min-cut capacity (veh/s)
    strictly within `pocket_edges` (never routing out of any other trunk node `p' != p_from`).
    """
    if p_from == p_to or not pocket_edges:
        return 0.0
    # Index local nodes touching valid pocket edges
    local_id: dict[int, int] = {p_from: 0, p_to: 1}
    valid_e: list[tuple[int, int, int]] = []
    tail = g_detail.tail
    head = g_detail.head
    for e in pocket_edges:
        u = tail[e]
        v = head[e]
        # Never exit through another trunk portal or re-enter p_from or leave p_to
        if u != p_from and u in trunk_nodes:
            continue
        if v != p_to and v in trunk_nodes:
            continue
        if u == p_to or v == p_from:
            continue
        cap_f = float(edge_caps[e]) if edge_caps is not None else edge_capacity_vps(g_detail, e)
        cap_i = max(1, int(round(cap_f * MIN_CUT_CAP_SCALE)))
        iu = local_id.get(u)
        if iu is None:
            iu = len(local_id)
            local_id[u] = iu
        iv = local_id.get(v)
        if iv is None:
            iv = len(local_id)
            local_id[v] = iv
        valid_e.append((iu, iv, cap_i))

    if not valid_e:
        return 0.0
    dinic = _Dinic(len(local_id))
    for iu, iv, ci in valid_e:
        dinic.add_edge(iu, iv, ci)
    mf = dinic.max_flow(0, 1)
    return float(mf) / float(MIN_CUT_CAP_SCALE)


# ---------------------------------------------------------------------------
# 3. Exact Chain-Shifted Blocking & Homogeneous Degree-2 Contraction
# ---------------------------------------------------------------------------

def _is_uturn(g: DynamicGraph, e1: int, e2: int) -> bool:
    rv = g.reverse_edge[e1]
    if rv is not None and rv == e2:
        return True
    return g.tail[e1] == g.head[e2] and g.head[e1] == g.tail[e2]


def compute_exact_chain_block_s(
    g: DynamicGraph,
    orig_edges: Sequence[int],
    B_start: Sequence[int],
    V_start: Sequence[int],
) -> int:
    """Exact earliest safe-departure cutoff `B_chain` along a directed path `orig_edges`
    under constant integer travel times `g.D`:

        depart at t safely traverses `orig_edges`  <=>  t < B_chain.

    Strictly conservative (`B_chain <= min_{e in orig_edges} B_start[e]`) and exact (0 s error).
    """
    if not orig_edges:
        return INF_TIME
    b_lim = INF_TIME
    cum_d = 0
    head = g.head
    D = g.D
    for idx, e in enumerate(orig_edges):
        be = B_start[e]
        if be < INF_TIME:
            cand = be - cum_d
            if cand < b_lim:
                b_lim = cand
        cum_d += int(D[e])
        # Intermediate nodes (not the final endpoint, which is checked at the junction itself)
        if idx < len(orig_edges) - 1:
            vh = V_start[head[e]]
            if vh < INF_TIME:
                cand_v = vh - cum_d
                if cand_v < b_lim:
                    b_lim = cand_v
    if b_lim < 0:
        return 0
    return int(b_lim)


def _build_dynamic_graph_from_arrays(
    *,
    H: int,
    n_nodes: int,
    tail: list[int],
    head: list[int],
    D: list[int],
    length_m: list[float],
    B_start: list[int],
    V_start: list[int],
    A: list[list[tuple[int, int]]],
    AN: dict[int, list[tuple[int, int]]],
    waitable: list[bool],
    W: list[list[tuple[int, int]]],
    forbidden: set[tuple[int, int]],
    reverse_edge: list[int | None],
    edge_classes: list[str | None],
    edge_names: list[str | None],
    node_xy: list[tuple[float, float]] | None,
) -> DynamicGraph:
    E = len(tail)
    B_ivs: list[list[tuple[int, int]]] = [
        [(b, H)] if (b < INF_TIME and b <= H) else [] for b in B_start
    ]
    V_ivs: list[list[tuple[int, int]]] = [
        [(v, H)] if (v < INF_TIME and v <= H) else [] for v in V_start
    ]
    out_adj: list[list[int]] = [[] for _ in range(n_nodes)]
    inc_adj: list[list[int]] = [[] for _ in range(n_nodes)]
    for e in range(E):
        out_adj[tail[e]].append(e)
        inc_adj[head[e]].append(e)

    pred_edges: list[list[int]] = [[] for _ in range(E)]
    succ_edges: list[list[int]] = [[] for _ in range(E)]
    for e in range(E):
        u = tail[e]
        for p in inc_adj[u]:
            if (p, e) not in forbidden:
                pred_edges[e].append(p)
        v = head[e]
        for s in out_adj[v]:
            if (e, s) not in forbidden:
                succ_edges[e].append(s)

    g_new = DynamicGraph.__new__(DynamicGraph)
    g_new.H = int(H)
    g_new.n_nodes = int(n_nodes)
    g_new.tail = tail
    g_new.head = head
    g_new.D = D
    g_new.waitable = waitable
    g_new.forbidden = forbidden
    g_new.B = B_ivs
    g_new.W = W
    g_new.VBlock = V_ivs
    g_new.A = A
    g_new.AN = AN
    g_new.length_m = length_m
    g_new.reverse_edge = reverse_edge
    g_new.corridor_of_edge = [-1] * E
    g_new.corridors = {}
    g_new.node_xy = node_xy
    g_new.edge_names = edge_names
    g_new.edge_classes = edge_classes
    g_new.source_ways = [None] * E
    g_new.out = out_adj
    g_new.inc = inc_adj
    g_new.pred_edges = pred_edges
    g_new.succ_edges = succ_edges
    return g_new


def _contract_subgraph_homogeneous_deg2(
    g_detail: DynamicGraph,
    selected_edges: set[int],
    protected_nodes: set[int],
    shelters: Sequence[int],
    *,
    edge_caps: Sequence[float],
) -> tuple[
    list[int],                   # traffic_to_detail_node
    dict[int, int],              # detail_to_traffic_node
    list[int],                   # t_tail (traffic node IDs)
    list[int],                   # t_head (traffic node IDs)
    list[int],                   # t_D
    list[float],                 # t_len
    list[int],                   # t_B
    list[float],                 # t_cap
    list[str | None],            # t_cls
    list[str | None],            # t_name
    list[tuple[int, ...]],       # t_orig_edges
    list[list[tuple[int, int]]], # t_A
    dict[int, int],              # detail_edge_to_traffic_edge
]:
    """Losslessly contract maximal homogeneous degree-2 chains inside `selected_edges`.

    Never contracts nodes in `protected_nodes`, waitable nodes, junctions with non-U-turn
    forbidden turns, or capacity/road-class boundaries. Preserves exact `D`, exact chain-shifted
    `B`, exact `length_m`, and exact `orig_edges` mapping back to `g_detail`.
    """
    N = g_detail.n_nodes
    E = g_detail.n_edges
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}
    B_base = [g_detail.B[e][0][0] if g_detail.B[e] else INF_TIME for e in range(E)]
    V_base = [g_detail.VBlock[u][0][0] if g_detail.VBlock[u] else INF_TIME for u in range(N)]

    prot = set(protected_nodes) | sh_set
    for u in range(N):
        if g_detail.waitable[u]:
            prot.add(u)
    for e1, e2 in g_detail.forbidden:
        if e1 in selected_edges and e2 in selected_edges and not _is_uturn(g_detail, e1, e2):
            prot.add(g_detail.head[e1])

    # Build local mutable edge table over selected_edges
    sel_list = sorted(selected_edges)
    sub_out: dict[int, list[int]] = defaultdict(list)
    sub_in: dict[int, list[int]] = defaultdict(list)
    sub_nodes: set[int] = set()

    e_tail: list[int] = []
    e_head: list[int] = []
    e_D: list[int] = []
    e_len: list[float] = []
    e_B: list[int] = []
    e_cap: list[float] = []
    e_cls: list[str | None] = []
    e_name: list[str | None] = []
    e_orig: list[tuple[int, ...]] = []
    e_A: list[list[tuple[int, int]]] = []
    e_alive: list[bool] = []

    cls_arr = g_detail.edge_classes or [None] * E
    nm_arr = g_detail.edge_names or [None] * E
    for e in sel_list:
        idx = len(e_tail)
        u = g_detail.tail[e]
        v = g_detail.head[e]
        e_tail.append(u)
        e_head.append(v)
        e_D.append(int(g_detail.D[e]))
        e_len.append(float(g_detail.length_m[e]))
        e_B.append(B_base[e])
        e_cap.append(float(edge_caps[e]))
        e_cls.append(cls_arr[e])
        e_name.append(nm_arr[e])
        e_orig.append((e,))
        e_A.append(list(g_detail.A[e]) if v in sh_set else [])
        e_alive.append(True)
        sub_out[u].append(idx)
        sub_in[v].append(idx)
        sub_nodes.add(u)
        sub_nodes.add(v)

    def _is_contractable(w: int) -> bool:
        if w in prot:
            return False
        outs = [ei for ei in sub_out[w] if e_alive[ei]]
        ins = [ei for ei in sub_in[w] if e_alive[ei]]
        if not outs or not ins:
            return False
        # Require strictly 2 distinct undirected neighbors (no self-loops, no multi-edges)
        nbrs = {e_head[ei] for ei in outs} | {e_tail[ei] for ei in ins}
        nbrs.discard(w)
        if len(nbrs) != 2:
            return False
        # At most 1 edge in each direction to each of the 2 neighbors
        if len(outs) > 2 or len(ins) > 2:
            return False
        if len({e_head[ei] for ei in outs}) != len(outs) or len({e_tail[ei] for ei in ins}) != len(ins):
            return False
        # Homogeneous road class / saturation capacity
        caps = {round(e_cap[ei], 4) for ei in outs + ins}
        if len(caps) != 1:
            return False
        classes = {e_cls[ei] for ei in outs + ins}
        if len(classes) != 1:
            return False
        # Must form valid pass-through chain(s) without creating a self-loop
        # Check every valid non-U-turn (in, out) pair has distinct endpoints
        for ein in ins:
            for eout in outs:
                if e_tail[ein] != e_head[eout]:
                    # Check no forbidden turn at w
                    if (e_orig[ein][-1], e_orig[eout][0]) in g_detail.forbidden:
                        return False
        return True

    q = deque(sorted(w for w in sub_nodes if _is_contractable(w)))
    in_q = set(q)

    while q:
        w = q.popleft()
        in_q.discard(w)
        if not _is_contractable(w):
            continue
        outs = [ei for ei in sub_out[w] if e_alive[ei]]
        ins = [ei for ei in sub_in[w] if e_alive[ei]]
        nbrs = list({e_head[ei] for ei in outs} | {e_tail[ei] for ei in ins})
        # Merge every non-U-turn (ein, eout) pair: u -> w -> v (u != v)
        new_edges: list[tuple[int, int, int, float, int, float, str | None, str | None, tuple[int, ...], list[tuple[int, int]]]] = []
        valid_merge = True
        for ein in ins:
            u = e_tail[ein]
            matched_out = [eout for eout in outs if e_head[eout] != u]
            if len(matched_out) != 1:
                valid_merge = False
                break
            eout = matched_out[0]
            v = e_head[eout]
            d_new = e_D[ein] + e_D[eout]
            len_new = e_len[ein] + e_len[eout]
            b_new = e_B[ein]
            vw = V_base[w]
            if vw < INF_TIME:
                c_v = vw - e_D[ein]
                if c_v < b_new:
                    b_new = c_v
            if e_B[eout] < INF_TIME:
                c_b = e_B[eout] - e_D[ein]
                if c_b < b_new:
                    b_new = c_b
            if b_new < 0:
                b_new = 0
            orig_new = e_orig[ein] + e_orig[eout]
            new_edges.append(
                (u, v, d_new, len_new, b_new, min(e_cap[ein], e_cap[eout]), e_cls[ein], e_name[ein] or e_name[eout], orig_new, list(e_A[eout]))
            )
        if not valid_merge:
            continue
        # Check every outgoing edge was consumed (otherwise w has an extra dead-end/entry)
        used_outs = {
            eout
            for ein in ins
            for eout in outs
            if e_head[eout] != e_tail[ein]
        }
        if len(used_outs) != len(outs):
            continue

        # Kill old edges incident to w and insert merged edges
        for ei in ins + outs:
            e_alive[ei] = False
        sub_out[w] = []
        sub_in[w] = []
        sub_nodes.discard(w)

        for (u, v, d_new, len_new, b_new, cap_new, cls_new, nm_new, orig_new, a_new) in new_edges:
            idx = len(e_tail)
            e_tail.append(u)
            e_head.append(v)
            e_D.append(d_new)
            e_len.append(len_new)
            e_B.append(b_new)
            e_cap.append(cap_new)
            e_cls.append(cls_new)
            e_name.append(nm_new)
            e_orig.append(orig_new)
            e_A.append(a_new)
            e_alive.append(True)
            sub_out[u].append(idx)
            sub_in[v].append(idx)

        for nb in nbrs:
            if nb not in in_q and _is_contractable(nb):
                q.append(nb)
                in_q.add(nb)

    # Compact surviving nodes and edges
    alive_e = [i for i, al in enumerate(e_alive) if al]
    used_detail_nodes: set[int] = set()
    for i in alive_e:
        used_detail_nodes.add(e_tail[i])
        used_detail_nodes.add(e_head[i])
    traffic_to_detail = sorted(used_detail_nodes)
    detail_to_traffic = {u: idx for idx, u in enumerate(traffic_to_detail)}

    t_tail: list[int] = []
    t_head: list[int] = []
    t_D: list[int] = []
    t_len: list[float] = []
    t_B: list[int] = []
    t_cap: list[float] = []
    t_cls: list[str | None] = []
    t_name: list[str | None] = []
    t_orig: list[tuple[int, ...]] = []
    t_A: list[list[tuple[int, int]]] = []
    detail_e_to_traffic_e: dict[int, int] = {}

    for new_ei, old_i in enumerate(alive_e):
        t_tail.append(detail_to_traffic[e_tail[old_i]])
        t_head.append(detail_to_traffic[e_head[old_i]])
        t_D.append(e_D[old_i])
        t_len.append(e_len[old_i])
        t_B.append(e_B[old_i])
        t_cap.append(e_cap[old_i])
        t_cls.append(e_cls[old_i])
        t_name.append(e_name[old_i])
        t_orig.append(e_orig[old_i])
        t_A.append(e_A[old_i])
        for de in e_orig[old_i]:
            detail_e_to_traffic_e[de] = new_ei

    return (
        traffic_to_detail,
        detail_to_traffic,
        t_tail,
        t_head,
        t_D,
        t_len,
        t_B,
        t_cap,
        t_cls,
        t_name,
        t_orig,
        t_A,
        detail_e_to_traffic_e,
    )


# ---------------------------------------------------------------------------
# 4. Shared Trunk Discovery, Pocket Partitioning, & All 4 Arm Constructors
# ---------------------------------------------------------------------------

def _discover_topological_shared_trunk(
    g_detail: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    corridors: Sequence[ExitCorridor] | None = None,
    extra_monitor_edges: Sequence[int] | None = None,
    background_corridor_paths: Mapping[int, Sequence[int]] | None = None,
) -> set[int]:
    """Extract `E_trunk` for `Arm_A` / `Arm_B` / `Arm_C`:

    Retains non-residential edges carrying flow from >= 2 distinct origins across free-flow,
    spatial shelter-sector, and arterial-preferring dispersed escape trees (plus enumerated
    exit corridors and monitored/background freeway corridors), bidirectional trunk counterparts,
    and minimal cut-edges/bridges so 100% of shelter-reachable origins connect to a shelter-
    connected trunk portal.
    """
    N = g_detail.n_nodes
    E = g_detail.n_edges
    sh_list = sorted({int(s) for s in shelters if 0 <= int(s) < N})
    sh_set = set(sh_list)
    origins = sorted(int(o) for o, d in origin_veh.items() if float(d) > 0.0 and 0 <= int(o) < N and int(o) not in sh_set)
    if not origins or not sh_list or E == 0:
        return set()

    D_free = np.maximum(1.0, np.asarray(g_detail.D, dtype=float))
    no_blk = np.zeros(E, dtype=bool)
    cls = g_detail.edge_classes or [None] * E
    has_nonres = any(cls[e] not in RESIDENTIAL_CLASSES for e in range(E))
    art_w = np.array([1.0 if (not has_nonres or cls[e] not in RESIDENTIAL_CLASSES) else 2.5 for e in range(E)], dtype=float)

    orig_cnt: dict[int, set[int]] = defaultdict(set)

    # (a) Free-flow primary tree T_0
    dist_full, nxt0 = _reverse_multi_source_dijkstra(g_detail, sh_list, D_free, no_blk)
    for o in origins:
        for e in _trace_path(g_detail, o, nxt0, sh_set):
            orig_cnt[e].add(o)

    # (b) Spatial shelter-sector escape trees (4 quadrants if node_xy else 2 halves)
    if len(sh_list) >= 2:
        if g_detail.node_xy is not None:
            xs = [g_detail.node_xy[s][0] for s in sh_list]
            ys = [g_detail.node_xy[s][1] for s in sh_list]
            mx, my = float(np.median(xs)), float(np.median(ys))
            sectors = [
                [s for s in sh_list if g_detail.node_xy[s][0] <= mx and g_detail.node_xy[s][1] <= my],
                [s for s in sh_list if g_detail.node_xy[s][0] <= mx and g_detail.node_xy[s][1] > my],
                [s for s in sh_list if g_detail.node_xy[s][0] > mx and g_detail.node_xy[s][1] <= my],
                [s for s in sh_list if g_detail.node_xy[s][0] > mx and g_detail.node_xy[s][1] > my],
            ]
            sectors = [sec for sec in sectors if sec]
        else:
            mid = len(sh_list) // 2
            sectors = [sh_list[:mid], sh_list[mid:]]
        for sec in sectors:
            _, nxts = _reverse_multi_source_dijkstra(g_detail, sec, D_free * art_w, no_blk)
            for o in origins:
                for e in _trace_path(g_detail, o, nxts, sh_set):
                    orig_cnt[e].add(o)

    # (c) 6 incremental load-dispersed arterial-preferring trees
    cap_mob = np.maximum(1.0, np.array([edge_capacity_vps(g_detail, e) * 3600.0 for e in range(E)], dtype=float))
    load = np.zeros(E, dtype=float)
    for _ in range(6):
        c_disp = D_free * art_w * (1.0 + 3.0 * np.power(load / cap_mob, 2.0))
        _, nxtd = _reverse_multi_source_dijkstra(g_detail, sh_list, c_disp, no_blk)
        for o in origins:
            p = _trace_path(g_detail, o, nxtd, sh_set)
            w = float(origin_veh[o]) / 6.0
            for e in p:
                orig_cnt[e].add(o)
                load[e] += w

    # Select shared trunk edges (|origins| >= 2, non-residential when hierarchy exists)
    e_trunk: set[int] = set()
    for e, os_ in orig_cnt.items():
        if len(os_) >= 2 and ((not has_nonres) or (cls[e] not in RESIDENTIAL_CLASSES)):
            e_trunk.add(e)

    # Include enumerated exit corridors (preferring non-residential backbone so residential feeders stay in pockets)
    if corridors is None:
        corridors = enumerate_exit_corridors(g_detail, origins, sh_list, max_corridors=12)
    for c in corridors:
        for e in c.edges:
            if 0 <= e < E and ((not has_nonres) or (cls[e] not in RESIDENTIAL_CLASSES)):
                e_trunk.add(e)

    # Include optional monitored PeMS sensor edges and regional background freeway corridors
    if extra_monitor_edges:
        for e_raw in extra_monitor_edges:
            ei = int(e_raw)
            if 0 <= ei < E:
                e_trunk.add(ei)
                tail_p = _trace_path(g_detail, g_detail.head[ei], nxt0, sh_set)
                e_trunk.update(tail_p)
    if background_corridor_paths:
        for bg_edges in background_corridor_paths.values():
            for e_raw in bg_edges:
                ei = int(e_raw)
                if 0 <= ei < E:
                    e_trunk.add(ei)

    # Add reverse edge of trunk edges (preserving bidirectional arterial geometry / contraflow)
    for e in list(e_trunk):
        rv = g_detail.reverse_edge[e]
        if rv is not None and 0 <= rv < E:
            if (not has_nonres) or (cls[rv] not in RESIDENTIAL_CLASSES):
                e_trunk.add(rv)

    # Cut-edge / connectivity guarantee:
    # 1. Ensure every shelter reachable from the trunk via a short driveway/access spur connects cleanly
    # 2. Ensure every shelter-reachable origin in G_detail can reach a shelter-connected trunk portal
    blk_t = np.ones(E, dtype=bool)
    for e in e_trunk:
        blk_t[e] = False
    dist_t, _ = _reverse_multi_source_dijkstra(g_detail, sh_list, D_free, blk_t)
    v_live = {
        u
        for u in range(N)
        if math.isfinite(dist_t[u]) and any(e in e_trunk for e in g_detail.out[u] + g_detail.inc[u])
    }
    v_live |= {s for s in sh_list if any(e in e_trunk for e in g_detail.inc[s])}

    # Block non-live shelters so origins cannot bypass G_traffic directly to an unlinked shelter
    blk_int = np.array([g_detail.head[e] in sh_set and g_detail.head[e] not in v_live for e in range(E)], dtype=bool)
    if v_live:
        dist_p, _ = _reverse_multi_source_dijkstra(g_detail, list(v_live), D_free, blk_int)
    else:
        dist_p = np.full(N, math.inf, dtype=float)

    added_any = False
    for o in origins:
        if not math.isfinite(dist_full[o]):
            continue
        if not math.isfinite(dist_p[o]):
            # Isolated single-origin valley or unlinked shelter: add its primary escape path bridge
            p0 = _trace_path(g_detail, o, nxt0, sh_set)
            for e in p0:
                if e not in e_trunk:
                    e_trunk.add(e)
                    added_any = True
                rv = g_detail.reverse_edge[e]
                if rv is not None and 0 <= rv < E and ((not has_nonres) or (cls[rv] not in RESIDENTIAL_CLASSES)):
                    e_trunk.add(rv)
    if added_any:
        # Also ensure any remaining shelter on the primary paths is properly linked
        pass

    return e_trunk


def _partition_residential_pockets(
    g_detail: DynamicGraph,
    trunk_edges: set[int],
    trunk_nodes: set[int],
    origins_set: set[int],
    edge_caps: Sequence[float],
) -> tuple[list[ResidentialPocket], dict[int, int], dict[int, float]]:
    """Partition `G_detail \\ E_trunk` into edge-connected residential pockets bounded by `V_trunk`."""
    N = g_detail.n_nodes
    E = g_detail.n_edges

    adj_u: list[list[int]] = [[] for _ in range(N)]
    for e in range(E):
        if e in trunk_edges:
            continue
        u = g_detail.tail[e]
        v = g_detail.head[e]
        adj_u[u].append(v)
        adj_u[v].append(u)

    vis = bytearray(N)
    pockets: list[ResidentialPocket] = []
    node_to_pocket: dict[int, int] = {}
    portal_cap_acc: dict[int, float] = defaultdict(float)

    for u in range(N):
        if u in trunk_nodes or vis[u]:
            continue
        q = [u]
        vis[u] = 1
        comp: list[int] = []
        portals_set: set[int] = set()
        while q:
            x = q.pop()
            comp.append(x)
            for y in adj_u[x]:
                if y in trunk_nodes:
                    portals_set.add(y)
                elif not vis[y]:
                    vis[y] = 1
                    q.append(y)
        comp.sort()
        comp_set = set(comp)
        pid = len(pockets)
        for x in comp:
            node_to_pocket[x] = pid

        # Collect directed non-trunk edges touching this interior component
        pkt_edges: list[int] = []
        pkt_portal_cap: dict[int, float] = defaultdict(float)
        for x in comp:
            for e in g_detail.out[x]:
                if e not in trunk_edges:
                    hv = g_detail.head[e]
                    if hv in comp_set or hv in portals_set:
                        pkt_edges.append(e)
                        if hv in portals_set:
                            cap_e = float(edge_caps[e])
                            pkt_portal_cap[hv] += cap_e
                            portal_cap_acc[hv] += cap_e
            for e in g_detail.inc[x]:
                if e not in trunk_edges:
                    tu = g_detail.tail[e]
                    if tu in portals_set:
                        pkt_edges.append(e)
        pkt_edges = sorted(set(pkt_edges))
        pkt_origs = tuple(sorted(x for x in comp if x in origins_set))
        pockets.append(
            ResidentialPocket(
                pocket_id=pid,
                interior_nodes=tuple(comp),
                portals=tuple(sorted(portals_set)),
                edges=tuple(pkt_edges),
                origin_nodes=pkt_origs,
                portal_metering_cap_vps=dict(pkt_portal_cap),
            )
        )

    # Cap each portal's metering capacity by downstream trunk outgoing capacity at that portal
    portal_metering: dict[int, float] = {}
    for p in trunk_nodes:
        in_cap = portal_cap_acc.get(p, 0.0)
        trunk_out_cap = sum(float(edge_caps[e]) for e in g_detail.out[p] if e in trunk_edges)
        if in_cap > 0.0 and trunk_out_cap > 0.0:
            portal_metering[p] = min(in_cap, trunk_out_cap)
        elif trunk_out_cap > 0.0:
            portal_metering[p] = trunk_out_cap
        else:
            portal_metering[p] = in_cap

    return pockets, node_to_pocket, portal_metering


def _discover_pocket_macro_shortcuts(
    g_detail: DynamicGraph,
    pockets: Sequence[ResidentialPocket],
    trunk_edges: set[int],
    trunk_nodes: set[int],
    detail_edge_to_base_te: Mapping[int, int],
    g_base_trunk: DynamicGraph,
    detail_to_base_t: Mapping[int, int],
    base_orig_edges: Sequence[tuple[int, ...]],
    edge_caps: Sequence[float],
    *,
    max_rep_portals_per_pocket: int = 16,
    k_nearest_per_portal: int = 3,
    max_shortcut_free_flow_s: int = 1200,
) -> list[dict[str, Any]]:
    """Precompute Macro-Shortcut candidates `(p_from -> p_to)` across multi-portal pockets.

    Guarantees:
      1. Captures all direct 1-edge non-trunk residential connectors between distinct trunk nodes
         (when bridging different trunk branches or bypassing a trunk chain).
      2. For every multi-portal pocket `K_m` (`|P(K_m)| >= 2`), selects representative boundary
         portals covering distinct incident trunk segments (up to `max_rep_portals_per_pocket`)
         and computes shortest internal directed paths inside `E(K_m)` to up to `k_nearest_per_portal`
         distinct cross-segment portals (plus explicit straddle pairs across any single contracted
         trunk super-edge touching `K_m`).
      3. Computes EXACT directed internal street min-cut capacity `q_ij` (Dinic max-flow on `E(K_m)`)
         and EXACT chain-shifted conservative fire-blocking onset `B_sc`.
    """
    N = g_detail.n_nodes
    E = g_detail.n_edges
    B_base = [g_detail.B[e][0][0] if g_detail.B[e] else INF_TIME for e in range(E)]
    V_base = [g_detail.VBlock[u][0][0] if g_detail.VBlock[u] else INF_TIME for u in range(N)]
    D_arr = g_detail.D
    head = g_detail.head
    tail = g_detail.tail

    # Map each detail trunk node to the set of base trunk super-edge IDs touching it
    node_trunk_segs: dict[int, frozenset[int]] = {}
    for u in trunk_nodes:
        segs = {detail_edge_to_base_te[e] for e in g_detail.out[u] + g_detail.inc[u] if e in detail_edge_to_base_te}
        node_trunk_segs[u] = frozenset(segs)

    # Helper: shortest bridged trunk path on g_base_trunk between two detail trunk nodes
    # (for Arm_C fire-gated unlocking predicate)
    def _bridged_trunk_path(u_det: int, v_det: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
        # Map u_det, v_det to their nearest retained base trunk nodes (or containing super-edge)
        # If both sit on the SAME contracted base trunk super-edge `te`, the bridged trunk IS `te`!
        segs_u = node_trunk_segs.get(u_det, frozenset())
        segs_v = node_trunk_segs.get(v_det, frozenset())
        shared = segs_u & segs_v
        if shared:
            # Find the sub-segment of the shared trunk super-edge(s) between u_det and v_det
            best_det: list[int] = []
            best_te: list[int] = []
            for te in sorted(shared):
                oes = base_orig_edges[te]
                pos_u = next((i for i, e in enumerate(oes) if tail[e] == u_det), None)
                pos_v = next((i for i, e in enumerate(oes) if head[e] == v_det), None)
                if pos_u is not None and pos_v is not None and pos_u <= pos_v:
                    best_te.append(te)
                    best_det.extend(oes[pos_u : pos_v + 1])
                    break
            if best_det:
                return tuple(best_te), tuple(best_det)
            # Otherwise return all shared super-edges
            te0 = min(shared)
            return (te0,), tuple(base_orig_edges[te0])

        # General case: shortest path on g_base_trunk between contracted endpoints
        su = detail_to_base_t.get(u_det)
        tv = detail_to_base_t.get(v_det)
        if su is None and segs_u:
            te_u = min(segs_u)
            su = g_base_trunk.tail[te_u]
        if tv is None and segs_v:
            te_v = min(segs_v)
            tv = g_base_trunk.head[te_v]
        if su is None or tv is None or su == tv:
            # Fallback: union of incident trunk super-edges of u_det
            tes = tuple(sorted(segs_u))
            des = tuple(e for te in tes for e in base_orig_edges[te])
            return tes, des

        dist_b: dict[int, int] = {su: 0}
        par_b: dict[int, int] = {}
        pq_b: list[tuple[int, int]] = [(0, su)]
        while pq_b:
            d, cur = heapq.heappop(pq_b)
            if cur == tv:
                break
            if d > dist_b.get(cur, INF_TIME):
                continue
            for te in g_base_trunk.out[cur]:
                nx = g_base_trunk.head[te]
                nd = d + int(g_base_trunk.D[te])
                if nd < dist_b.get(nx, INF_TIME):
                    dist_b[nx] = nd
                    par_b[nx] = te
                    heapq.heappush(pq_b, (nd, nx))
        if tv not in par_b:
            tes = tuple(sorted(segs_u))
            des = tuple(e for te in tes for e in base_orig_edges[te])
            return tes, des
        path_te: list[int] = []
        cur = tv
        seen_c: set[int] = set()
        while cur != su and cur in par_b and cur not in seen_c:
            seen_c.add(cur)
            te = par_b[cur]
            path_te.append(te)
            cur = g_base_trunk.tail[te]
        path_te.reverse()
        path_det = tuple(e for te in path_te for e in base_orig_edges[te])
        return tuple(path_te), path_det

    candidates: list[dict[str, Any]] = []
    seen_pairs: set[tuple[int, int]] = set()

    # 1. Multi-portal residential pockets
    for pkt in pockets:
        if len(pkt.portals) < 2 or not pkt.edges:
            continue
        # Select representative portals covering distinct incident trunk segments
        # Always prefer portals already retained in detail_to_base_t or with highest metering cap
        seg_best: dict[frozenset[int], list[int]] = defaultdict(list)
        for p in pkt.portals:
            seg_best[node_trunk_segs.get(p, frozenset())].append(p)
        rep_portals: list[int] = []
        for seg_key in sorted(seg_best.keys(), key=lambda s: (len(s), sorted(s))):
            plist = sorted(
                seg_best[seg_key],
                key=lambda p: (
                    0 if p in detail_to_base_t else 1,
                    -pkt.portal_metering_cap_vps.get(p, 0.0),
                    p,
                ),
            )
            # Keep first and last along long trunk segment so straddling cuts have 2 anchors
            rep_portals.append(plist[0])
            if len(plist) >= 2 and len(rep_portals) < max_rep_portals_per_pocket:
                rep_portals.append(plist[-1])
        # Deduplicate and cap cleanly
        rep_portals = list(dict.fromkeys(rep_portals))
        if len(rep_portals) > max_rep_portals_per_pocket:
            rep_portals.sort(
                key=lambda p: (
                    0 if p in detail_to_base_t else 1,
                    -pkt.portal_metering_cap_vps.get(p, 0.0),
                    p,
                )
            )
            rep_portals = rep_portals[:max_rep_portals_per_pocket]
        rep_set = set(rep_portals)

        # Build fast pocket-local directed adjacency (only leaving p_from into interior -> entering p_to)
        pkt_out: dict[int, list[int]] = defaultdict(list)
        for e in pkt.edges:
            pkt_out[tail[e]].append(e)

        for p_src in rep_portals:
            # Dijkstra inside pocket strictly through interior nodes from p_src to other rep_portals
            dist_l: dict[int, int] = {p_src: 0}
            par_e: dict[int, int] = {}
            pq: list[tuple[int, int]] = [(0, p_src)]
            reached: list[tuple[int, int]] = []
            while pq:
                d, u = heapq.heappop(pq)
                if d > dist_l.get(u, INF_TIME) or d > max_shortcut_free_flow_s:
                    continue
                if u != p_src and u in trunk_nodes:
                    if u in rep_set:
                        reached.append((d, u))
                        if len(reached) >= k_nearest_per_portal * 2:
                            break
                    continue
                for e in pkt_out.get(u, ()):
                    v = head[e]
                    if v == p_src:
                        continue
                    if u != p_src and (par_e.get(u, -1), e) in g_detail.forbidden:
                        continue
                    nd = d + int(D_arr[e])
                    if nd < dist_l.get(v, INF_TIME) and nd <= max_shortcut_free_flow_s:
                        dist_l[v] = nd
                        par_e[v] = e
                        heapq.heappush(pq, (nd, v))

            # Prefer cross-segment bypasses first, then nearest straddle portals
            reached.sort(
                key=lambda x: (
                    0 if not (node_trunk_segs.get(p_src, frozenset()) & node_trunk_segs.get(x[1], frozenset())) else 1,
                    x[0],
                    x[1],
                )
            )
            kept = 0
            for d_sc, p_dst in reached:
                if kept >= k_nearest_per_portal:
                    break
                if (p_src, p_dst) in seen_pairs:
                    continue
                # Reconstruct exact internal G_detail edge path
                path_rev: list[int] = []
                cur = p_dst
                ok = True
                seen_c: set[int] = set()
                while cur != p_src:
                    if cur in seen_c or cur not in par_e:
                        ok = False
                        break
                    seen_c.add(cur)
                    e_p = par_e[cur]
                    path_rev.append(e_p)
                    cur = tail[e_p]
                if not ok or not path_rev:
                    continue
                path_rev.reverse()
                orig_seq = tuple(path_rev)
                # Compute EXACT directed internal street min-cut capacity via Dinic
                q_ij = compute_pocket_min_cut_vps(
                    g_detail, pkt.edges, p_src, p_dst, trunk_nodes, edge_caps=edge_caps
                )
                if q_ij <= 0.0:
                    continue
                b_sc = compute_exact_chain_block_s(g_detail, orig_seq, B_base, V_base)
                len_sc = float(sum(max(1.0, float(g_detail.length_m[e])) for e in orig_seq))
                br_te, br_det = _bridged_trunk_path(p_src, p_dst)
                seen_pairs.add((p_src, p_dst))
                candidates.append(
                    {
                        "pocket_id": pkt.pocket_id,
                        "p_from": p_src,
                        "p_to": p_dst,
                        "orig_edges": orig_seq,
                        "free_flow_s": int(d_sc),
                        "length_m": len_sc,
                        "min_cut_cap_vps": float(q_ij),
                        "static_block_s": int(b_sc),
                        "bridged_trunk_edges": br_te,
                        "bridged_trunk_detail_edges": br_det,
                    }
                )
                kept += 1

    # 2. Direct 1-edge non-trunk residential connectors between two trunk nodes (e.g. residential alley)
    direct_pairs: dict[tuple[int, int], list[int]] = defaultdict(list)
    for e in range(E):
        if e in trunk_edges:
            continue
        u = tail[e]
        v = head[e]
        if u != v and u in trunk_nodes and v in trunk_nodes:
            direct_pairs[(u, v)].append(e)
    for (u, v), elist in sorted(direct_pairs.items()):
        if (u, v) in seen_pairs:
            continue
        # Only keep if u and v sit on distinct trunk segments or bypass >= 2 hops
        if u not in detail_to_base_t and v not in detail_to_base_t:
            if node_trunk_segs.get(u, frozenset()) == node_trunk_segs.get(v, frozenset()):
                continue
        best_e = min(elist, key=lambda e: (int(D_arr[e]), e))
        q_ij = float(sum(edge_caps[e] for e in elist))
        b_sc = compute_exact_chain_block_s(g_detail, (best_e,), B_base, V_base)
        br_te, br_det = _bridged_trunk_path(u, v)
        seen_pairs.add((u, v))
        candidates.append(
            {
                "pocket_id": -1,
                "p_from": u,
                "p_to": v,
                "orig_edges": (best_e,),
                "free_flow_s": int(D_arr[best_e]),
                "length_m": float(max(1.0, g_detail.length_m[best_e])),
                "min_cut_cap_vps": float(q_ij),
                "static_block_s": int(b_sc),
                "bridged_trunk_edges": br_te,
                "bridged_trunk_detail_edges": br_det,
            }
        )

    return candidates


def _compute_origin_portal_links(
    g_detail: DynamicGraph,
    origins: Sequence[int],
    trunk_edges: set[int],
    trunk_nodes: set[int],
    live_trunk_nodes: set[int],
    shelters_set: set[int],
    edge_caps: Sequence[float],
    *,
    k_portals_per_origin: int = 3,
) -> tuple[
    dict[int, list[tuple[int, tuple[int, ...], int, float]]],
    tuple[int, ...],
    tuple[int, ...],
]:
    """Compute Upward Aggregation links from every origin `o` to its reachable Gateway Portals.

    Returns:
      - `origin_portal_links[o]`: list of `(portal_detail_node, path_detail_edges, ff_s, bottleneck_cap_vps)`
        strictly targeting `live_trunk_nodes` (portals that can reach a shelter on `G_traffic`).
      - `severed_origins_static`: origins with ZERO reachable `live_trunk_nodes`.
      - `nearest_portal_severed_origins`: origins whose nearest portal on ANY `trunk_nodes`
        belongs to a severed fragment NOT in `live_trunk_nodes`.
    """
    N = g_detail.n_nodes
    E = g_detail.n_edges
    D_arr = g_detail.D
    head = g_detail.head
    tail = g_detail.tail

    # Check nearest-portal severance on ALL trunk_nodes (detects Arm_0 broken OSM fragments)
    nearest_severed: list[int] = []
    if trunk_nodes:
        no_blk = np.zeros(E, dtype=bool)
        D_f = np.maximum(1.0, np.asarray(D_arr, dtype=float))
        dist_any, nxt_any = _reverse_multi_source_dijkstra(g_detail, sorted(trunk_nodes), D_f, no_blk)
        for o in origins:
            if not math.isfinite(dist_any[o]):
                nearest_severed.append(o)
                continue
            cur = o
            seen_c: set[int] = set()
            while cur not in trunk_nodes and cur not in seen_c and nxt_any[cur] >= 0:
                seen_c.add(cur)
                cur = head[int(nxt_any[cur])]
            if cur not in live_trunk_nodes:
                nearest_severed.append(o)
    else:
        nearest_severed = list(origins)

    links: dict[int, list[tuple[int, tuple[int, ...], int, float]]] = {}
    severed_static: list[int] = []

    for o in origins:
        if o in live_trunk_nodes:
            cap_o = sum(float(edge_caps[e]) for e in g_detail.out[o] if e in trunk_edges)
            links[o] = [(o, (), 0, max(0.1, cap_o))]
            continue
        if not live_trunk_nodes:
            links[o] = []
            severed_static.append(o)
            continue

        # Local forward Dijkstra inside non-trunk edges stopping upon hitting live_trunk_nodes
        # (and never crossing non-live shelters so G_detail cannot bypass G_traffic)
        dist_l: dict[int, int] = {o: 0}
        par_e: dict[int, int] = {}
        pq: list[tuple[int, int]] = [(0, o)]
        found_p: list[tuple[int, int]] = []
        while pq and len(found_p) < k_portals_per_origin:
            d, u = heapq.heappop(pq)
            if d > dist_l.get(u, INF_TIME):
                continue
            if u in live_trunk_nodes:
                found_p.append((d, u))
                continue
            if u != o and u in trunk_nodes:
                # Hit a dead trunk fragment — allow crossing non-trunk streets around it, not trunk edges
                pass
            for e in g_detail.out[u]:
                if e in trunk_edges:
                    continue
                v = head[e]
                if v in shelters_set and v not in live_trunk_nodes:
                    continue
                if u != o and (par_e.get(u, -1), e) in g_detail.forbidden:
                    continue
                nd = d + int(D_arr[e])
                if nd < dist_l.get(v, INF_TIME):
                    dist_l[v] = nd
                    par_e[v] = e
                    heapq.heappush(pq, (nd, v))

        if not found_p:
            links[o] = []
            severed_static.append(o)
            continue

        olinks: list[tuple[int, tuple[int, ...], int, float]] = []
        for d_p, p in found_p:
            rev_p: list[int] = []
            cur = p
            seen_c = set()
            while cur != o and cur in par_e and cur not in seen_c:
                seen_c.add(cur)
                ep = par_e[cur]
                rev_p.append(ep)
                cur = tail[ep]
            if cur != o:
                continue
            rev_p.reverse()
            bcap = min((float(edge_caps[e]) for e in rev_p), default=1.0)
            olinks.append((p, tuple(rev_p), int(d_p), bcap))
        if not olinks:
            severed_static.append(o)
        links[o] = olinks

    return links, tuple(sorted(severed_static)), tuple(sorted(nearest_severed))


def build_dual_map_skeleton(
    g_detail: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    arm: str,
    *,
    depots: Sequence[int] = (),
    corridors: Sequence[ExitCorridor] | None = None,
    extra_monitor_edges: Sequence[int] | None = None,
    background_corridor_paths: Mapping[int, Sequence[int]] | None = None,
    trunk_edges_override: set[int] | None = None,
    max_rep_portals_per_pocket: int = 16,
    k_nearest_shortcuts: int = 3,
) -> DualMapTrafficSkeleton:
    """Build a complete `DualMapTrafficSkeleton` for `arm in ARMS`."""
    t0 = time.perf_counter()
    if arm not in ARMS:
        raise ValueError(f"Unknown arm={arm!r}; expected one of {ARMS}")

    N = g_detail.n_nodes
    E = g_detail.n_edges
    H = g_detail.H
    sh_list = sorted({int(s) for s in shelters if 0 <= int(s) < N})
    sh_set = set(sh_list)
    origins = sorted(int(o) for o, d in origin_veh.items() if float(d) > 0.0 and 0 <= int(o) < N and int(o) not in sh_set)
    origins_set = set(origins)
    depots_set = {int(d) for d in depots if 0 <= int(d) < N}
    edge_caps = [float(edge_capacity_vps(g_detail, e)) for e in range(E)]
    cls_arr = g_detail.edge_classes or [None] * E
    D_f = np.maximum(1.0, np.asarray(g_detail.D, dtype=float))

    # 1. Select raw skeleton edges according to Arm definition
    if trunk_edges_override is not None:
        raw_trunk_edges = set(trunk_edges_override)
    elif arm == "Arm_0_OSM_Tag":
        raw_trunk_edges = {e for e in range(E) if cls_arr[e] in MAJOR_OSM_CLASSES}
    else:
        raw_trunk_edges = _discover_topological_shared_trunk(
            g_detail,
            origin_veh,
            sh_list,
            corridors=corridors,
            extra_monitor_edges=extra_monitor_edges,
            background_corridor_paths=background_corridor_paths,
        )

    trunk_nodes: set[int] = set()
    for e in raw_trunk_edges:
        trunk_nodes.add(g_detail.tail[e])
        trunk_nodes.add(g_detail.head[e])

    # Identify live (shelter-reachable on raw_trunk_edges) nodes & shelters on skeleton
    sh_on_skel = [s for s in sh_list if s in trunk_nodes]
    blk_t = np.ones(E, dtype=bool)
    for e in raw_trunk_edges:
        blk_t[e] = False
    if sh_on_skel:
        dist_t, _ = _reverse_multi_source_dijkstra(g_detail, sh_on_skel, D_f, blk_t)
        live_trunk_nodes = {u for u in trunk_nodes if math.isfinite(dist_t[u])}
    else:
        live_trunk_nodes = set()

    # 2. Partition residential pockets and upward origin-to-portal links
    pockets, node_to_pocket, portal_metering = _partition_residential_pockets(
        g_detail, raw_trunk_edges, trunk_nodes, origins_set, edge_caps
    )
    origin_portal_links, severed_static, nearest_severed = _compute_origin_portal_links(
        g_detail, origins, raw_trunk_edges, trunk_nodes, live_trunk_nodes, sh_set, edge_caps
    )

    # Protected nodes during degree-2 contraction on trunk
    protected: set[int] = set(sh_on_skel) | (origins_set & trunk_nodes) | (depots_set & trunk_nodes)
    for olinks in origin_portal_links.values():
        for p_node, _, _, _ in olinks:
            protected.add(p_node)
    if extra_monitor_edges:
        for e_raw in extra_monitor_edges:
            ei = int(e_raw)
            if 0 <= ei < E and ei in raw_trunk_edges:
                protected.add(g_detail.tail[ei])
                protected.add(g_detail.head[ei])
    if background_corridor_paths:
        for e_entry in background_corridor_paths.keys():
            ei = int(e_entry)
            if 0 <= ei < E and ei in raw_trunk_edges:
                protected.add(g_detail.tail[ei])
                protected.add(g_detail.head[ei])

    # 3. First homogeneous degree-2 contraction of base trunk
    (
        t2d,
        d2t,
        t_tail,
        t_head,
        t_D,
        t_len,
        t_B,
        t_cap,
        t_cls,
        t_name,
        t_orig,
        t_A,
        detail_e_to_te,
    ) = _contract_subgraph_homogeneous_deg2(
        g_detail, raw_trunk_edges, protected, sh_on_skel, edge_caps=edge_caps
    )

    # 4. For Arm_B & Arm_C: discover Macro-Shortcuts, protect their portal endpoints, re-contract cleanly
    shortcuts_out: list[MacroShortcut] = []
    shortcut_by_te: dict[int, MacroShortcut] = {}
    is_shortcut_list: list[bool] = [False] * len(t_tail)

    if arm in ("Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid") and len(t_tail) > 0:
        # Build temporary base trunk graph for bridged-trunk path lookup
        V_base_det = [g_detail.VBlock[u][0][0] if g_detail.VBlock[u] else INF_TIME for u in range(N)]
        g_base_tmp = _build_dynamic_graph_from_arrays(
            H=H,
            n_nodes=len(t2d),
            tail=t_tail,
            head=t_head,
            D=t_D,
            length_m=t_len,
            B_start=t_B,
            V_start=[V_base_det[u] for u in t2d],
            A=t_A,
            AN={d2t[s]: list(g_detail.AN[s]) for s in sh_on_skel if s in d2t and s in g_detail.AN},
            waitable=[g_detail.waitable[u] for u in t2d],
            W=[list(g_detail.W[u]) for u in t2d],
            forbidden=set(),
            reverse_edge=[None] * len(t_tail),
            edge_classes=t_cls,
            edge_names=t_name,
            node_xy=[g_detail.node_xy[u] for u in t2d] if g_detail.node_xy is not None else None,
        )
        sc_cands = _discover_pocket_macro_shortcuts(
            g_detail,
            pockets,
            raw_trunk_edges,
            trunk_nodes,
            detail_e_to_te,
            g_base_tmp,
            d2t,
            t_orig,
            edge_caps,
            max_rep_portals_per_pocket=max_rep_portals_per_pocket,
            k_nearest_per_portal=k_nearest_shortcuts,
        )
        # Protect all Macro-Shortcut endpoints so super-arcs attach cleanly to contracted nodes
        sc_endpoints = {c["p_from"] for c in sc_cands} | {c["p_to"] for c in sc_cands}
        if not sc_endpoints.issubset(d2t.keys()):
            protected_sc = protected | sc_endpoints
            (
                t2d,
                d2t,
                t_tail,
                t_head,
                t_D,
                t_len,
                t_B,
                t_cap,
                t_cls,
                t_name,
                t_orig,
                t_A,
                detail_e_to_te,
            ) = _contract_subgraph_homogeneous_deg2(
                g_detail, raw_trunk_edges, protected_sc, sh_on_skel, edge_caps=edge_caps
            )
            is_shortcut_list = [False] * len(t_tail)

        # Re-map bridged trunk super-edge IDs to final contracted trunk edges
        for sc_idx, c in enumerate(sc_cands):
            u_d = c["p_from"]
            v_d = c["p_to"]
            if u_d not in d2t or v_d not in d2t:
                continue
            te_id = len(t_tail)
            t_tail.append(d2t[u_d])
            t_head.append(d2t[v_d])
            t_D.append(int(c["free_flow_s"]))
            t_len.append(float(c["length_m"]))
            t_B.append(int(c["static_block_s"]))
            t_cap.append(float(c["min_cut_cap_vps"]))
            t_cls.append("residential")
            t_name.append(f"MacroShortcut_P{c['pocket_id']}_{sc_idx}")
            t_orig.append(c["orig_edges"])
            # If p_to is a shelter on G_traffic, preserve shelter admission of last orig edge
            last_e = c["orig_edges"][-1]
            t_A.append(list(g_detail.A[last_e]) if v_d in sh_set else [])
            is_shortcut_list.append(True)

            br_det = c["bridged_trunk_detail_edges"]
            br_te_final = tuple(dict.fromkeys(detail_e_to_te[de] for de in br_det if de in detail_e_to_te))
            ms = MacroShortcut(
                shortcut_id=sc_idx,
                pocket_id=int(c["pocket_id"]),
                p_from=u_d,
                p_to=v_d,
                traffic_edge_id=te_id,
                orig_edges=c["orig_edges"],
                free_flow_s=int(c["free_flow_s"]),
                length_m=float(c["length_m"]),
                min_cut_cap_vps=float(c["min_cut_cap_vps"]),
                static_block_s=int(c["static_block_s"]),
                bridged_trunk_edges=br_te_final,
                bridged_trunk_detail_edges=br_det,
            )
            shortcuts_out.append(ms)
            shortcut_by_te[te_id] = ms

    # 5. Build exact G_traffic DynamicGraph preserving 100% of boundary forbidden turns & reverse pairs
    n_t = len(t2d)
    e_t = len(t_tail)
    V_base_det = [g_detail.VBlock[u][0][0] if g_detail.VBlock[u] else INF_TIME for u in range(N)]
    t_V = [V_base_det[u] for u in t2d]
    t_wait = [g_detail.waitable[u] for u in t2d]
    t_W = [list(g_detail.W[u]) for u in t2d]
    t_AN = {d2t[s]: list(g_detail.AN[s]) for s in sh_on_skel if s in d2t and s in g_detail.AN}
    t_xy = [g_detail.node_xy[u] for u in t2d] if g_detail.node_xy is not None else None

    # Pair reverse super-edges and preserve exact G_detail forbidden turns across super-edge boundaries
    out_by_node: list[list[int]] = [[] for _ in range(n_t)]
    in_by_node: list[list[int]] = [[] for _ in range(n_t)]
    for ei in range(e_t):
        out_by_node[t_tail[ei]].append(ei)
        in_by_node[t_head[ei]].append(ei)

    t_rev: list[int | None] = [None] * e_t
    pair_map: dict[tuple[int, int, bool], list[int]] = defaultdict(list)
    for ei in range(e_t):
        pair_map[(t_tail[ei], t_head[ei], is_shortcut_list[ei])].append(ei)
    for ei in range(e_t):
        if t_rev[ei] is not None:
            continue
        opp = pair_map.get((t_head[ei], t_tail[ei], is_shortcut_list[ei]))
        if opp:
            # Prefer exact reverse orig_edges match if multiple parallel edges exist
            best_o = opp[0]
            rv_first = g_detail.reverse_edge[t_orig[ei][0]]
            for cand_o in opp:
                if rv_first is not None and t_orig[cand_o][-1] == rv_first:
                    best_o = cand_o
                    break
            t_rev[ei] = best_o
            if t_rev[best_o] is None:
                t_rev[best_o] = ei

    t_forbidden: set[tuple[int, int]] = set()
    for w in range(n_t):
        for e_in in in_by_node[w]:
            last_det = t_orig[e_in][-1]
            for e_out in out_by_node[w]:
                first_det = t_orig[e_out][0]
                if (last_det, first_det) in g_detail.forbidden:
                    t_forbidden.add((e_in, e_out))

    g_traffic = _build_dynamic_graph_from_arrays(
        H=H,
        n_nodes=n_t,
        tail=t_tail,
        head=t_head,
        D=t_D,
        length_m=t_len,
        B_start=t_B,
        V_start=t_V,
        A=t_A,
        AN=t_AN,
        waitable=t_wait,
        W=t_W,
        forbidden=t_forbidden,
        reverse_edge=t_rev,
        edge_classes=t_cls,
        edge_names=t_name,
        node_xy=t_xy,
    )

    shelters_traffic = tuple(sorted(d2t[s] for s in sh_on_skel if s in d2t))

    # Precompute fast flat arrays for sub-50 ms live coupled reachability ticks
    detail_B_base = [g_detail.B[e][0][0] if g_detail.B[e] else INF_TIME for e in range(E)]
    detail_A_max = [min(g_detail.A[e][-1][1], H) if g_detail.A[e] else -1 for e in range(E)]
    detail_trunk_edge_mask = bytearray(E)
    for e in raw_trunk_edges:
        detail_trunk_edge_mask[e] = 1
    detail_trunk_node_mask = bytearray(N)
    for u in trunk_nodes:
        detail_trunk_node_mask[u] = 1
    detail_pocket_inc: list[list[int]] = [[] for _ in range(N)]
    for e in range(E):
        if not detail_trunk_edge_mask[e]:
            detail_pocket_inc[g_detail.head[e]].append(e)

    traffic_A_max = [min(g_traffic.A[e][-1][1], H) if g_traffic.A[e] else -1 for e in range(e_t)]
    is_sc_arr = np.asarray(is_shortcut_list, dtype=bool)

    stats = {
        "arm": arm,
        "detail_nodes": N,
        "detail_edges": E,
        "raw_trunk_nodes": len(trunk_nodes),
        "raw_trunk_edges": len(raw_trunk_edges),
        "traffic_nodes": n_t,
        "traffic_edges": e_t,
        "traffic_trunk_edges": int((~is_sc_arr).sum()),
        "traffic_shortcut_edges": int(is_sc_arr.sum()),
        "node_ratio": round(n_t / max(1, N), 5),
        "edge_ratio": round(e_t / max(1, E), 5),
        "node_reduction_pct": round(100.0 * (1.0 - n_t / max(1, N)), 2),
        "edge_reduction_pct": round(100.0 * (1.0 - e_t / max(1, E)), 2),
        "n_pockets": len(pockets),
        "n_multi_portal_pockets": sum(1 for p in pockets if len(p.portals) >= 2),
        "n_shelters_detail": len(sh_list),
        "n_shelters_traffic": len(shelters_traffic),
        "n_origins_total": len(origins),
        "n_origins_in_pockets": sum(1 for o in origins if o not in trunk_nodes),
        "n_severed_origins_static": len(severed_static),
        "n_nearest_portal_severed": len(nearest_severed),
    }

    return DualMapTrafficSkeleton(
        arm=arm,
        g_detail=g_detail,
        g_traffic=g_traffic,
        traffic_edge_cap_vps=np.asarray(t_cap, dtype=float),
        traffic_edge_is_shortcut=is_sc_arr,
        traffic_edge_orig_edges=t_orig,
        detail_to_traffic_node=d2t,
        traffic_to_detail_node=t2d,
        trunk_detail_edges=frozenset(raw_trunk_edges),
        trunk_detail_nodes=frozenset(trunk_nodes),
        detail_edge_to_traffic_edge=detail_e_to_te,
        pockets=pockets,
        node_to_pocket=node_to_pocket,
        shortcuts=shortcuts_out,
        shortcut_by_traffic_edge=shortcut_by_te,
        origin_portal_links=origin_portal_links,
        portal_metering_cap_vps=portal_metering,
        shelters_detail=tuple(sh_list),
        shelters_traffic=shelters_traffic,
        live_trunk_detail_nodes=frozenset(live_trunk_nodes),
        severed_origins_static=severed_static,
        nearest_portal_severed_origins=nearest_severed,
        compression_stats=stats,
        build_wall_s=round(time.perf_counter() - t0, 4),
        _detail_B_base=detail_B_base,
        _detail_V_base=V_base_det,
        _detail_A_max=detail_A_max,
        _detail_pocket_inc=detail_pocket_inc,
        _detail_trunk_edge_mask=detail_trunk_edge_mask,
        _detail_trunk_node_mask=detail_trunk_node_mask,
        _traffic_B_base=t_B,
        _traffic_V_base=t_V,
        _traffic_A_max=traffic_A_max,
        _traffic_trunk_only_mask=~is_sc_arr,
    )


def build_all_four_arms(
    g_detail: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    depots: Sequence[int] = (),
    corridors: Sequence[ExitCorridor] | None = None,
    extra_monitor_edges: Sequence[int] | None = None,
    background_corridor_paths: Mapping[int, Sequence[int]] | None = None,
) -> dict[str, DualMapTrafficSkeleton]:
    """Build all 4 head-to-head `G_traffic` arms sharing exact `Arm_A` trunk discovery."""
    shared_trunk = _discover_topological_shared_trunk(
        g_detail,
        origin_veh,
        shelters,
        corridors=corridors,
        extra_monitor_edges=extra_monitor_edges,
        background_corridor_paths=background_corridor_paths,
    )
    out: dict[str, DualMapTrafficSkeleton] = {}
    out["Arm_0_OSM_Tag"] = build_dual_map_skeleton(
        g_detail,
        origin_veh,
        shelters,
        "Arm_0_OSM_Tag",
        depots=depots,
        corridors=corridors,
        extra_monitor_edges=extra_monitor_edges,
        background_corridor_paths=background_corridor_paths,
    )
    for arm in ("Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid"):
        out[arm] = build_dual_map_skeleton(
            g_detail,
            origin_veh,
            shelters,
            arm,
            depots=depots,
            corridors=corridors,
            extra_monitor_edges=extra_monitor_edges,
            background_corridor_paths=background_corridor_paths,
            trunk_edges_override=shared_trunk,
        )
    return out


# ---------------------------------------------------------------------------
# 5. Exact Full-Graph & Dual-Map 3-Step Coupled Backward Leave-By Solvers
# ---------------------------------------------------------------------------

def solve_exact_full_leave_by(
    g_detail: DynamicGraph,
    shelters: Sequence[int],
    *,
    d_td: TimeDependentTravelTimes | None = None,
    B_override: Sequence[int] | None = None,
    V_override: Sequence[int] | None = None,
) -> tuple[list[int], list[int], float]:
    """Exact implicit backward reachability on full `G_detail` (Reference `Ref_Full`).

    Supports both constant free-flow `g_detail.D` and fixed FIFO `TimeDependentTravelTimes`,
    respecting exact `B`, `VBlock`, `A`, `AN`, and `forbidden` turns.
    Returns `(node_leave_by, edge_best_g, wall_s)`.
    """
    t0 = time.perf_counter()
    H = g_detail.H
    N = g_detail.n_nodes
    E = g_detail.n_edges
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}
    B_use = (
        [g_detail.B[e][0][0] if g_detail.B[e] else INF_TIME for e in range(E)]
        if B_override is None
        else list(B_override)
    )
    V_use = (
        [g_detail.VBlock[u][0][0] if g_detail.VBlock[u] else INF_TIME for u in range(N)]
        if V_override is None
        else list(V_override)
    )
    has_any_A = any(bool(g_detail.A[e]) for e in range(E))

    best_g = [-1] * E
    pq: list[tuple[int, int]] = []
    head = g_detail.head
    tail = g_detail.tail
    A = g_detail.A
    for e in range(E):
        hv = head[e]
        if hv in sh_set:
            if has_any_A:
                if not A[e]:
                    continue
                hi = min(A[e][-1][1], H)
            else:
                hi = H
            if V_use[hv] < INF_TIME:
                hi = min(hi, V_use[hv] - 1)
            if hi >= 0:
                best_g[e] = hi
                heapq.heappush(pq, (-hi, e))

    pred = g_detail.pred_edges
    D = g_detail.D
    heappop = heapq.heappop
    heappush = heapq.heappush
    latest_dep = d_td.latest_dep_for_arrival if d_td is not None else None

    if latest_dep is None:
        while pq:
            neg_g, e = heappop(pq)
            ge = -neg_g
            if ge < best_g[e]:
                continue
            dep = ge - D[e]
            be = B_use[e] - 1
            if be < dep:
                dep = be
            if dep < 0:
                continue
            tu = tail[e]
            vu = V_use[tu]
            if vu < INF_TIME and vu - 1 < dep:
                dep = vu - 1
            if dep < 0:
                continue
            for p in pred[e]:
                if dep > best_g[p]:
                    best_g[p] = dep
                    heappush(pq, (-dep, p))
    else:
        while pq:
            neg_g, e = heappop(pq)
            ge = -neg_g
            if ge < best_g[e]:
                continue
            dep = latest_dep(e, ge)
            if dep < 0:
                continue
            be = B_use[e] - 1
            if be < dep:
                dep = be
            if dep < 0:
                continue
            tu = tail[e]
            vu = V_use[tu]
            if vu < INF_TIME and vu - 1 < dep:
                dep = vu - 1
            if dep < 0:
                continue
            for p in pred[e]:
                if dep > best_g[p]:
                    best_g[p] = dep
                    heappush(pq, (-dep, p))

    node_lb = [-1] * N
    out_adj = g_detail.out
    for u in range(N):
        lb = -1
        for j in out_adj[u]:
            gj = best_g[j]
            if gj >= 0:
                dl = (gj - D[j]) if latest_dep is None else latest_dep(j, gj)
                if dl >= 0:
                    be = B_use[j] - 1
                    cand = dl if dl <= be else be
                    if cand > lb:
                        lb = cand
        if u in sh_set:
            if g_detail.AN.get(u):
                lb = max(lb, min(g_detail.AN[u][-1][1], H))
            elif not has_any_A:
                lb = max(lb, H)
        if V_use[u] < INF_TIME and lb >= 0:
            lb = min(lb, V_use[u] - 1)
        node_lb[u] = lb

    return node_lb, best_g, round(time.perf_counter() - t0, 6)


def _arm_c_unlocked_shortcuts(
    skel: DualMapTrafficSkeleton,
    B_traffic: Sequence[int],
    *,
    hazard_states: Mapping[int, EdgeHazardState] | None = None,
    t_eval_s: float | None = None,
    block_threshold: float = 0.50,
    static_fire_horizon_mode: bool = False,
) -> set[int]:
    """Determine which Macro-Shortcut traffic_edge_ids are unlocked in `Arm_C_Conditional_Hybrid`.

    Unlocked IF AND ONLY IF:
      1. At least one edge on the bridged main trunk path `bridged_trunk_edges` is fire-blocked
         (at `t_eval_s` in live mode, or within the fire horizon `B < INF_TIME` in static mode), OR
         `p_from` is severed from shelters on the trunk while `p_to` remains shelter-reachable, AND
      2. The shortcut itself is NOT fire-blocked (`B_sc > 0` / passable at `t_eval_s`).
    """
    if skel.arm == "Arm_B_Macro_Shortcuts":
        return {sc.traffic_edge_id for sc in skel.shortcuts}
    if skel.arm != "Arm_C_Conditional_Hybrid" or not skel.shortcuts:
        return set()

    gt = skel.g_traffic
    Et = gt.n_edges
    # Identify currently blocked trunk super-edges
    trunk_blk = np.zeros(Et, dtype=bool)
    for te in range(Et):
        if skel.traffic_edge_is_shortcut[te]:
            trunk_blk[te] = True
            continue
        if t_eval_s is not None:
            if B_traffic[te] <= t_eval_s:
                trunk_blk[te] = True
            elif hazard_states is not None:
                for de in skel.traffic_edge_orig_edges[te]:
                    st = hazard_states.get(de)
                    if st is not None and (
                        st.hard_fire_overlap
                        or (st.p_passable_civ < block_threshold and st.telemetry_observed and not st.coarse_uncertainty_only)
                    ):
                        trunk_blk[te] = True
                        break
        elif static_fire_horizon_mode:
            if B_traffic[te] < INF_TIME and B_traffic[te] <= gt.H:
                trunk_blk[te] = True
        else:
            if B_traffic[te] <= 0:
                trunk_blk[te] = True

    # Check trunk-only shelter connectivity at current fire state
    trunk_reach = _reachable_from_shelters(gt, skel.shelters_traffic, trunk_blk)

    unlocked: set[int] = set()
    for sc in skel.shortcuts:
        te_sc = sc.traffic_edge_id
        # Shortcut itself must not be blocked
        if t_eval_s is not None:
            if B_traffic[te_sc] <= t_eval_s:
                continue
            if hazard_states is not None:
                sc_blk = False
                for de in sc.orig_edges:
                    st = hazard_states.get(de)
                    if st is not None and (
                        st.hard_fire_overlap
                        or (st.p_passable_civ < block_threshold and st.telemetry_observed and not st.coarse_uncertainty_only)
                    ):
                        sc_blk = True
                        break
                if sc_blk:
                    continue
        elif B_traffic[te_sc] <= 0:
            continue

        # Condition 1: Bridged main trunk segment is fire-blocked
        bridge_blocked = any(trunk_blk[te_b] for te_b in sc.bridged_trunk_edges)
        # Condition 2: p_from severed on trunk while p_to remains reachable
        u_t = gt.tail[te_sc]
        v_t = gt.head[te_sc]
        severed_recovery = (not bool(trunk_reach[u_t])) and bool(trunk_reach[v_t])

        if bridge_blocked or severed_recovery:
            unlocked.add(te_sc)
    return unlocked


def _chain_latest_dep_fifo(
    g_detail: DynamicGraph,
    orig_edges: Sequence[int],
    ge: int,
    d_td_detail: TimeDependentTravelTimes,
    B_detail: Sequence[int],
    V_detail: Sequence[int],
) -> int:
    """Exact backward FIFO latest departure time through `orig_edges` to arrive at `<= ge`."""
    t = int(ge)
    tail = g_detail.tail
    latest_dep = d_td_detail.latest_dep_for_arrival
    last_i = len(orig_edges) - 1
    for i in range(last_i, -1, -1):
        e = orig_edges[i]
        t = latest_dep(e, t)
        if t < 0:
            return -1
        be = B_detail[e] - 1
        if be < t:
            t = be
        if t < 0:
            return -1
        if i > 0:
            vu = V_detail[tail[e]]
            if vu < INF_TIME and vu - 1 < t:
                t = vu - 1
                if t < 0:
                    return -1
    return t


def solve_dual_map_leave_by(
    skel: DualMapTrafficSkeleton,
    origins: Sequence[int],
    *,
    d_td_detail: TimeDependentTravelTimes | None = None,
    B_detail_override: Sequence[int] | None = None,
    V_detail_override: Sequence[int] | None = None,
    hazard_states: Mapping[int, EdgeHazardState] | None = None,
    t_eval_s: float | None = None,
    conservative_portal_margin_s: int = 0,
    arm_c_static_horizon_unlock: bool = True,
) -> DualMapLeaveByResult:
    """Execute the 3-step bidirectional Dual-Map leave-by solve:

      Step 1 (Upward Aggregation): map active blocking/hazard updates to `G_traffic` super-edges.
      Step 2 (Traffic Solve on `G_traffic`): exact implicit backward reachability on compact
             `G_traffic` (respecting `Arm_C` fire-gated shortcut unlocking & exact forbidden turns)
             + lossless O(|E_trunk|) interpolation to all trunk nodes `V_trunk`.
      Step 3 (Downward Virtual-Shelter Projection on `G_detail`): exact implicit backward
             reachability over residential pocket edges `E \\ E_trunk` treating Gateway Portals
             `{p}` as virtual shelters with turn-legal closing deadlines `A_virt(e_in) <= T_portal*(p)`.

    Mathematical Guarantee (Theorem): `node_leave_by[v] <= L_full(v)` for EVERY node `v` on
    free-flow AND fixed FIFO `d_td_detail` profiles across ALL 4 arms (`0.0%` unsafe overestimates).
    """
    t0_all = time.perf_counter()
    gd = skel.g_detail
    gt = skel.g_traffic
    H = gd.H
    Nd = gd.n_nodes
    Ed = gd.n_edges
    Nt = gt.n_nodes
    Et = gt.n_edges

    # --- STEP 1: Upward Aggregation (G_detail -> G_traffic) ---
    t0_up = time.perf_counter()
    B_det = skel._detail_B_base if B_detail_override is None else list(B_detail_override)
    V_det = skel._detail_V_base if V_detail_override is None else list(V_detail_override)

    if B_detail_override is None and V_detail_override is None:
        B_traf = list(skel._traffic_B_base)
        V_traf = list(skel._traffic_V_base)
    else:
        B_traf = [
            compute_exact_chain_block_s(gd, orig_seq, B_det, V_det)
            for orig_seq in skel.traffic_edge_orig_edges
        ]
        V_traf = [V_det[u] for u in skel.traffic_to_detail_node]

    # Arm_C fire-gated unlocking predicate (Arm_A has 0 shortcuts; Arm_B unlocks all shortcuts)
    unlocked_te = _arm_c_unlocked_shortcuts(
        skel,
        B_traf,
        hazard_states=hazard_states,
        t_eval_s=t_eval_s,
        static_fire_horizon_mode=(t_eval_s is None and arm_c_static_horizon_unlock),
    )
    upward_s = time.perf_counter() - t0_up

    # --- STEP 2: Exact Implicit Backward Reachability on compact G_traffic ---
    t0_tr = time.perf_counter()
    sh_t_set = set(skel.shelters_traffic)
    has_any_A_det = any(x >= 0 for x in skel._detail_A_max)

    best_g_t = [-1] * Et
    dep_lim_t = [-1] * Et
    pq_t: list[tuple[int, int]] = []
    gt_head = gt.head
    gt_tail = gt.tail
    gt_D = gt.D
    gt_pred = gt.pred_edges
    is_sc = skel.traffic_edge_is_shortcut
    t_orig = skel.traffic_edge_orig_edges

    for te in range(Et):
        if is_sc[te] and te not in unlocked_te:
            continue
        hv = gt_head[te]
        if hv in sh_t_set:
            if has_any_A_det:
                hi = skel._traffic_A_max[te]
                if hi < 0:
                    continue
            else:
                hi = H
            if V_traf[hv] < INF_TIME:
                hi = min(hi, V_traf[hv] - 1)
            if hi >= 0:
                best_g_t[te] = hi
                heapq.heappush(pq_t, (-hi, te))

    heappop = heapq.heappop
    heappush = heapq.heappush
    if d_td_detail is None:
        while pq_t:
            neg_g, te = heappop(pq_t)
            ge = -neg_g
            if ge < best_g_t[te]:
                continue
            dep = ge - gt_D[te]
            be = B_traf[te] - 1
            if be < dep:
                dep = be
            if dep < 0:
                continue
            tu = gt_tail[te]
            vu = V_traf[tu]
            if vu < INF_TIME and vu - 1 < dep:
                dep = vu - 1
            if dep < 0:
                continue
            if dep > dep_lim_t[te]:
                dep_lim_t[te] = dep
            for p_te in gt_pred[te]:
                if is_sc[p_te] and p_te not in unlocked_te:
                    continue
                if dep > best_g_t[p_te]:
                    best_g_t[p_te] = dep
                    heappush(pq_t, (-dep, p_te))
    else:
        while pq_t:
            neg_g, te = heappop(pq_t)
            ge = -neg_g
            if ge < best_g_t[te]:
                continue
            dep = _chain_latest_dep_fifo(gd, t_orig[te], ge, d_td_detail, B_det, V_det)
            if dep < 0:
                continue
            tu = gt_tail[te]
            vu = V_traf[tu]
            if vu < INF_TIME and vu - 1 < dep:
                dep = vu - 1
            if dep < 0:
                continue
            if dep > dep_lim_t[te]:
                dep_lim_t[te] = dep
            for p_te in gt_pred[te]:
                if is_sc[p_te] and p_te not in unlocked_te:
                    continue
                if dep > best_g_t[p_te]:
                    best_g_t[p_te] = dep
                    heappush(pq_t, (-dep, p_te))

    # Lossless O(|E_trunk|) interpolation from G_traffic super-edges to EVERY trunk detail node u in V_trunk
    # Stores per trunk node u: list of (first_detail_out_edge, dep_limit) so Step 3 honors forbidden turns!
    portal_out_opts: dict[int, list[tuple[int, int]]] = defaultdict(list)
    portal_deadlines: dict[int, int] = {}
    t2d = skel.traffic_to_detail_node
    gd_tail = gd.tail
    gd_D = gd.D

    for te in range(Et):
        ge = best_g_t[te]
        if ge < 0:
            continue
        oes = t_orig[te]
        if is_sc[te]:
            # Macro-shortcut: only exposes departure at its start portal p_from (not interior nodes!)
            dep_sc = dep_lim_t[te]
            if dep_sc >= 0:
                u_det = t2d[gt_tail[te]]
                portal_out_opts[u_det].append((oes[0], dep_sc))
                if dep_sc > portal_deadlines.get(u_det, -1):
                    portal_deadlines[u_det] = dep_sc
        else:
            # Contracted trunk chain: interpolate exact dep_limit at every intermediate trunk node
            cur_g = ge
            for i in range(len(oes) - 1, -1, -1):
                de = oes[i]
                if d_td_detail is None:
                    dl = cur_g - gd_D[de]
                else:
                    dl = d_td_detail.latest_dep_for_arrival(de, cur_g)
                if dl < 0:
                    break
                be = B_det[de] - 1
                if be < dl:
                    dl = be
                if dl < 0:
                    break
                u_det = gd_tail[de]
                vu = V_det[u_det]
                if vu < INF_TIME and vu - 1 < dl:
                    dl = vu - 1
                if dl < 0:
                    break
                portal_out_opts[u_det].append((de, dl))
                if dl > portal_deadlines.get(u_det, -1):
                    portal_deadlines[u_det] = dl
                cur_g = dl

    # Also seed traffic shelters directly (if an origin or portal IS a shelter on G_traffic)
    for st_idx in skel.shelters_traffic:
        s_det = t2d[st_idx]
        if gd.AN.get(s_det):
            hi_s = min(gd.AN[s_det][-1][1], H)
        elif not has_any_A_det:
            hi_s = H
        else:
            hi_s = -1
        if V_det[s_det] < INF_TIME and hi_s >= 0:
            hi_s = min(hi_s, V_det[s_det] - 1)
        if hi_s >= 0 and hi_s > portal_deadlines.get(s_det, -1):
            portal_deadlines[s_det] = hi_s

    traffic_s = time.perf_counter() - t0_tr

    # --- STEP 3: Downward Virtual-Shelter Projection on G_detail (pocket edges only!) ---
    t0_dn = time.perf_counter()
    margin = max(0, int(conservative_portal_margin_s))
    best_g_pkt: dict[int, int] = {}
    pq_d: list[tuple[int, int]] = []
    forb_det = gd.forbidden
    pkt_inc = skel._detail_pocket_inc
    trunk_e_mask = skel._detail_trunk_edge_mask
    trunk_n_mask = skel._detail_trunk_node_mask
    gd_pred = gd.pred_edges

    # Seed incoming pocket edges e_in ending at any live portal p in portal_deadlines
    sh_det_on_traf = {t2d[s] for s in skel.shelters_traffic}
    for p_det, p_max_dl in portal_deadlines.items():
        if p_max_dl < 0:
            continue
        opts = portal_out_opts.get(p_det)
        is_sh_p = p_det in sh_det_on_traf
        for e_in in pkt_inc[p_det]:
            # Compute exact turn-legal virtual shelter deadline A_virt(e_in)
            hi = -1
            if is_sh_p:
                if has_any_A_det:
                    hi = skel._detail_A_max[e_in]
                else:
                    hi = H
            if opts:
                for e_out, dl_out in opts:
                    if dl_out > hi and (e_in, e_out) not in forb_det:
                        hi = dl_out
            if hi >= 0 and V_det[p_det] < INF_TIME:
                hi = min(hi, V_det[p_det] - 1)
            if hi >= 0 and margin > 0:
                hi -= margin
            if hi >= 0 and hi > best_g_pkt.get(e_in, -1):
                best_g_pkt[e_in] = hi
                heappush(pq_d, (-hi, e_in))

    # Propagate strictly backward inside pocket edges (never crossing back through trunk nodes!)
    latest_dep_d = d_td_detail.latest_dep_for_arrival if d_td_detail is not None else None
    while pq_d:
        neg_g, e = heappop(pq_d)
        ge = -neg_g
        if ge < best_g_pkt.get(e, -1):
            continue
        tu = gd_tail[e]
        # Strict Dual-Map boundary discipline: never propagate back OUT of a trunk node into another pocket
        if trunk_n_mask[tu]:
            continue
        dep = (ge - gd_D[e]) if latest_dep_d is None else latest_dep_d(e, ge)
        if dep < 0:
            continue
        be = B_det[e] - 1
        if be < dep:
            dep = be
        if dep < 0:
            continue
        vu = V_det[tu]
        if vu < INF_TIME and vu - 1 < dep:
            dep = vu - 1
        if dep < 0:
            continue
        for p_e in gd_pred[e]:
            if trunk_e_mask[p_e]:
                continue
            if dep > best_g_pkt.get(p_e, -1):
                best_g_pkt[p_e] = dep
                heappush(pq_d, (-dep, p_e))

    # Assemble street-level leave-by for every node in G_detail + optimal portal per origin
    node_lb = [-1] * Nd
    for p_det, dl in portal_deadlines.items():
        node_lb[p_det] = dl
    gd_out = gd.out
    for e, ge in best_g_pkt.items():
        u = gd_tail[e]
        if trunk_n_mask[u]:
            continue
        dep = (ge - gd_D[e]) if latest_dep_d is None else latest_dep_d(e, ge)
        if dep < 0:
            continue
        be = B_det[e] - 1
        if be < dep:
            dep = be
        if V_det[u] < INF_TIME and V_det[u] - 1 < dep:
            dep = V_det[u] - 1
        if dep > node_lb[u]:
            node_lb[u] = dep

    origin_lb: dict[int, int] = {}
    origin_portal: dict[int, int | None] = {}
    for o in origins:
        oi = int(o)
        lb_o = node_lb[oi]
        origin_lb[oi] = lb_o
        if lb_o < 0:
            origin_portal[oi] = None
        elif trunk_n_mask[oi]:
            origin_portal[oi] = oi
        else:
            # Identify optimal portal among precomputed upward portal links (or nearest live portal)
            best_p = None
            best_sc = -1
            for p_n, _, ff_p, _ in skel.origin_portal_links.get(oi, ()):
                dl_p = portal_deadlines.get(p_n, -1)
                if dl_p >= 0 and dl_p - ff_p > best_sc:
                    best_sc = dl_p - ff_p
                    best_p = p_n
            origin_portal[oi] = best_p

    downward_s = time.perf_counter() - t0_dn
    tot_s = time.perf_counter() - t0_all

    unlocked_ids = tuple(
        sorted(skel.shortcut_by_traffic_edge[te].shortcut_id for te in unlocked_te if te in skel.shortcut_by_traffic_edge)
    )
    return DualMapLeaveByResult(
        arm=skel.arm,
        node_leave_by=node_lb,
        portal_deadlines_detail=portal_deadlines,
        origin_leave_by=origin_lb,
        origin_optimal_portal=origin_portal,
        unlocked_shortcut_ids=unlocked_ids,
        upward_wall_s=round(upward_s, 6),
        traffic_solve_wall_s=round(traffic_s, 6),
        downward_wall_s=round(downward_s, 6),
        total_wall_s=round(tot_s, 6),
    )


# ---------------------------------------------------------------------------
# 6. Joint All-Shelters Time-Expanded Max-Flow Benchmark (G_traffic vs G_detail)
# ---------------------------------------------------------------------------

def solve_joint_te_max_flow(
    g: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    label: str,
    edge_cap_vps: Sequence[float] | None = None,
    dt_s: int = 60,
    H_flow_s: int = 7200,
    cap_scale: float = 1.0,
    flow_scale: int = FLOW_UNIT_SCALE,
    origin_release_offset_s: Mapping[int, int] | None = None,
    disabled_edges: frozenset[int] | None = None,
) -> JointFlowTimingResult:
    """Solve joint all-shelters time-expanded Dinic max-flow with exact reachability-cone pruning."""
    t0_build = time.perf_counter()
    N = g.n_nodes
    E = g.n_edges
    H_use = min(int(g.H), int(H_flow_s))
    T_steps = H_use // dt_s + 1
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}
    dis_e = disabled_edges or frozenset()

    caps_raw = (
        [float(edge_cap_vps[e]) for e in range(E)]
        if edge_cap_vps is not None
        else [float(edge_capacity_vps(g, e)) for e in range(E)]
    )

    # Discretize travel times, blocking steps, and capacities (conservative ceil(D/dt))
    d_step = [max(1, (int(g.D[e]) + dt_s - 1) // dt_s) if g.D[e] > 0 else 0 for e in range(E)]
    b_step = [
        min(T_steps, max(0, int(g.B[e][0][0]) // dt_s)) if (g.B[e] and g.B[e][0][0] <= H_use) else T_steps
        for e in range(E)
    ]
    v_step = [
        min(T_steps, max(0, int(g.VBlock[u][0][0]) // dt_s)) if (g.VBlock[u] and g.VBlock[u][0][0] <= H_use) else T_steps
        for u in range(N)
    ]
    cap_int = [max(1, int(round(caps_raw[e] * cap_scale * dt_s * flow_scale))) for e in range(E)]

    # Forward earliest arrival & backward latest safe departure cone pruning (exact!)
    o_rel_step: dict[int, int] = {}
    for o, veh in origin_veh.items():
        oi = int(o)
        if float(veh) > 0.0 and 0 <= oi < N and oi not in sh_set:
            off_s = int(origin_release_offset_s.get(oi, 0)) if origin_release_offset_s else 0
            o_rel_step[oi] = min(T_steps, max(0, (off_s + dt_s - 1) // dt_s))

    ear = [T_steps] * N
    pq_f: list[tuple[int, int]] = []
    for o, r0 in o_rel_step.items():
        if r0 < v_step[o] and r0 < ear[o]:
            ear[o] = r0
            heapq.heappush(pq_f, (r0, o))
    while pq_f:
        t, u = heapq.heappop(pq_f)
        if t > ear[u]:
            continue
        for e in g.out[u]:
            if e in dis_e or t >= b_step[e]:
                continue
            arr = t + d_step[e]
            v = g.head[e]
            if arr < T_steps and arr < v_step[v] and arr < ear[v]:
                ear[v] = arr
                heapq.heappush(pq_f, (arr, v))

    lat = [-1] * N
    pq_b: list[tuple[int, int]] = []
    for s in sh_set:
        hi = min(T_steps - 1, v_step[s] - 1)
        if g.AN.get(s):
            hi = min(hi, int(g.AN[s][-1][1]) // dt_s)
        if hi >= 0:
            lat[s] = hi
            heapq.heappush(pq_b, (-hi, s))
    while pq_b:
        neg_t, v = heapq.heappop(pq_b)
        t = -neg_t
        if t < lat[v]:
            continue
        for e in g.inc[v]:
            if e in dis_e:
                continue
            dep = min(t - d_step[e], b_step[e] - 1)
            u = g.tail[e]
            if dep >= 0:
                dep = min(dep, v_step[u] - 1)
            if dep >= 0 and dep > lat[u]:
                lat[u] = dep
                heapq.heappush(pq_b, (-dep, u))

    # Materialize ONLY active (node, step) copies inside the exact reachability cone [ear[u], lat[u]]
    SRC = 0
    SNK = 1
    nid_map: dict[tuple[int, int], int] = {}
    cur_nid = 2
    active_nodes: list[int] = []
    for u in range(N):
        lo = ear[u]
        hi = lat[u]
        if lo <= hi:
            active_nodes.append(u)
            for t in range(lo, hi + 1):
                nid_map[(u, t)] = cur_nid
                cur_nid += 1

    dinic = _Dinic(cur_nid)
    n_arcs = 0
    tot_dem_veh = float(sum(float(v) for o, v in origin_veh.items() if float(v) > 0.0 and int(o) not in sh_set))
    tot_dem_units = 0

    for o, veh in origin_veh.items():
        oi = int(o)
        if float(veh) <= 0.0 or oi in sh_set or oi not in o_rel_step:
            continue
        units = max(1, int(round(float(veh) * flow_scale)))
        tot_dem_units += units
        r0 = o_rel_step[oi]
        key = (oi, r0)
        if key in nid_map:
            dinic.add_edge(SRC, nid_map[key], units)
            n_arcs += 1

    inf_hold = max(1, tot_dem_units + 10)
    for u in active_nodes:
        lo = ear[u]
        hi = lat[u]
        if u in sh_set:
            for t in range(lo, hi + 1):
                dinic.add_edge(nid_map[(u, t)], SNK, inf_hold)
                n_arcs += 1
        else:
            # Holdover arcs (t -> t+1) at non-shelter junctions / origin queues
            for t in range(lo, hi):
                dinic.add_edge(nid_map[(u, t)], nid_map[(u, t + 1)], inf_hold)
                n_arcs += 1
            for e in g.out[u]:
                if e in dis_e:
                    continue
                v = g.head[e]
                if ear[v] > lat[v]:
                    continue
                ds = d_step[e]
                t_max = min(hi, b_step[e] - 1, lat[v] - ds)
                t_min = max(lo, ear[v] - ds)
                if t_min <= t_max:
                    ci = cap_int[e]
                    for t in range(t_min, t_max + 1):
                        dinic.add_edge(nid_map[(u, t)], nid_map[(v, t + ds)], ci)
                        n_arcs += 1

    build_s = time.perf_counter() - t0_build
    t0_solve = time.perf_counter()
    mf_units = dinic.max_flow(SRC, SNK, limit=tot_dem_units if tot_dem_units > 0 else None)
    solve_s = time.perf_counter() - t0_solve

    clear_veh = float(mf_units) / float(flow_scale)
    clear_frac = min(1.0, clear_veh / max(1.0e-9, tot_dem_veh)) if tot_dem_veh > 0.0 else 1.0
    return JointFlowTimingResult(
        label=label,
        dt_s=int(dt_s),
        H_flow_s=int(H_use),
        n_graph_nodes=N,
        n_graph_edges=E,
        n_te_nodes=cur_nid,
        n_te_arcs=n_arcs,
        total_demand_veh=round(tot_dem_veh, 2),
        max_clearable_veh=round(clear_veh, 2),
        clearance_frac=round(clear_frac, 4),
        build_wall_s=round(build_s, 5),
        solve_wall_s=round(solve_s, 5),
        total_wall_s=round(build_s + solve_s, 5),
    )


def solve_dual_map_joint_flow(
    skel: DualMapTrafficSkeleton,
    origin_veh: Mapping[int, float],
    *,
    dt_s: int = 60,
    H_flow_s: int = 7200,
    cap_scale: float = 1.0,
) -> JointFlowTimingResult:
    """Upward-aggregate origin demand to Gateway Portals and solve joint TE max-flow on `G_traffic`."""
    portal_dem: dict[int, float] = defaultdict(float)
    portal_rel_num: dict[int, float] = defaultdict(float)
    d2t = skel.detail_to_traffic_node
    sh_set = set(skel.shelters_detail)

    for o, veh in origin_veh.items():
        oi = int(o)
        if float(veh) <= 0.0 or oi in sh_set:
            continue
        olinks = skel.origin_portal_links.get(oi, [])
        if not olinks:
            continue
        # Map origin demand to its best reachable contracted portal (conservative internal egress offset)
        best_t_node = None
        best_off = 0
        for p_det, _, ff_p, _ in olinks:
            if p_det in d2t:
                best_t_node = d2t[p_det]
                best_off = ff_p
                break
        if best_t_node is None:
            # Find endpoint of super-edge containing p_det
            p_det, _, ff_p, _ = olinks[0]
            for e_out in skel.g_detail.out[p_det]:
                te = skel.detail_edge_to_traffic_edge.get(e_out)
                if te is not None:
                    best_t_node = skel.g_traffic.head[te]
                    best_off = ff_p + int(skel.g_traffic.D[te])
                    break
        if best_t_node is not None:
            portal_dem[best_t_node] += float(veh)
            portal_rel_num[best_t_node] += float(veh) * float(best_off)

    portal_rel = {
        u: int(math.ceil(portal_rel_num[u] / max(1.0e-9, portal_dem[u])))
        for u in portal_dem
    }
    # For Arm_C, disable locked shortcuts
    dis_e: frozenset[int] = frozenset()
    if skel.arm == "Arm_C_Conditional_Hybrid":
        unlocked = _arm_c_unlocked_shortcuts(skel, skel._traffic_B_base, static_fire_horizon_mode=True)
        dis_e = frozenset(sc.traffic_edge_id for sc in skel.shortcuts if sc.traffic_edge_id not in unlocked)

    res = solve_joint_te_max_flow(
        skel.g_traffic,
        portal_dem,
        skel.shelters_traffic,
        label=skel.arm,
        edge_cap_vps=skel.traffic_edge_cap_vps,
        dt_s=dt_s,
        H_flow_s=H_flow_s,
        cap_scale=cap_scale,
        origin_release_offset_s=portal_rel,
        disabled_edges=dis_e,
    )
    # Report clearance_frac against FULL origin demand (honest penalization of severed origins in Arm_0!)
    tot_full = float(sum(float(v) for o, v in origin_veh.items() if float(v) > 0.0 and int(o) not in sh_set))
    res.total_demand_veh = round(tot_full, 2)
    res.clearance_frac = round(min(1.0, res.max_clearable_veh / max(1.0e-9, tot_full)), 4) if tot_full > 0 else 1.0
    return res


# ---------------------------------------------------------------------------
# 7. Dual-Map Dynamic Router & Identical-Physics `Ref_Full` CTM Replay Engine
# ---------------------------------------------------------------------------

def build_master_ref_full_ctm_network(
    g_detail: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    corridors: Sequence[ExitCorridor],
    arms: Mapping[str, DualMapTrafficSkeleton],
    *,
    dt_s: int = CTM_DT_S,
    target_cell_len_m: float = TARGET_CELL_LENGTH_M,
    extra_monitor_edges: Sequence[int] | None = None,
    background_corridor_paths: Mapping[int, Sequence[int]] | None = None,
) -> tuple[SharedDynamicCTMNetwork, frozenset[int]]:
    """Build ONE shared uncontracted physical reference CTM network (`Ref_Full`) spanning
    every edge used by `Ref_Full` AND all 4 dual-map arms (`Arm_0..Arm_C`, including all
    origin-to-portal paths and all Macro-Shortcut internal residential street edges).

    Returns `(ref_ctm, shortcut_detail_edges)`.
    """
    extra_edges: set[int] = set(int(e) for e in (extra_monitor_edges or ()))
    shortcut_detail_edges: set[int] = set()
    for skel in arms.values():
        extra_edges.update(skel.trunk_detail_edges)
        for olinks in skel.origin_portal_links.values():
            for _, p_edges, _, _ in olinks:
                extra_edges.update(p_edges)
        for sc in skel.shortcuts:
            extra_edges.update(sc.orig_edges)
            shortcut_detail_edges.update(sc.orig_edges)

    ref_ctm = build_shared_dynamic_ctm_network(
        g_detail,
        origin_veh,
        shelters,
        corridors,
        dt_s=dt_s,
        target_cell_len_m=target_cell_len_m,
        extra_monitor_edges=sorted(extra_edges),
        background_corridor_paths=background_corridor_paths,
    )
    return ref_ctm, frozenset(shortcut_detail_edges)


def _project_hazard_arrays_to_traffic(
    skel: DualMapTrafficSkeleton,
    hz_detail: Mapping[int, EdgeHazardState],
    *,
    build_state_dict_for: set[int] | None = None,
) -> tuple[
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    bool,
    dict[int, EdgeHazardState],
]:
    """Fast array-first conservative aggregation of `G_detail` `EdgeHazardState` onto `G_traffic`.

    Avoids allocating thousands of Python dataclasses on unaffected edges while preserving
    bit-exact `min` passability, chain-shifted `t_block_est_s`, and `CIV <= VAN <= ENG`
    monotonicity. Populates `hz_t` dict for `build_state_dict_for` (or any degraded edge).
    """
    gt = skel.g_traffic
    Et = gt.n_edges
    t_orig = skel.traffic_edge_orig_edges
    gd_D = skel.g_detail.D

    p_civ = np.ones(Et, dtype=float)
    p_spot = np.zeros(Et, dtype=float)
    spd_civ = np.ones(Et, dtype=float)
    avoid_civ = np.zeros(Et, dtype=bool)
    hard_overlap = np.zeros(Et, dtype=bool)
    coarse_unc = np.zeros(Et, dtype=bool)
    tel_obs = np.ones(Et, dtype=bool)
    t_blk_est = np.full(Et, math.inf, dtype=float)
    any_hr = False
    hz_t: dict[int, EdgeHazardState] = {}
    need_dict = build_state_dict_for is not None
    get_hz = hz_detail.get

    for te in range(Et):
        oes = t_orig[te]
        if len(oes) == 1:
            s0 = get_hz(oes[0])
            if s0 is None:
                continue
            p_civ[te] = s0.p_passable_civ
            p_spot[te] = s0.p_spot
            spd_civ[te] = s0.speed_factor
            avoid_civ[te] = s0.avoid_band_civ
            hard_overlap[te] = s0.hard_fire_overlap
            coarse_unc[te] = s0.coarse_uncertainty_only
            tel_obs[te] = s0.telemetry_observed
            if s0.t_block_est_s is not None:
                t_blk_est[te] = float(s0.t_block_est_s)
            if s0.requires_human_review:
                any_hr = True
            if need_dict and (
                te in build_state_dict_for  # type: ignore[operator]
                or s0.p_passable_civ < 0.9999
                or s0.t_block_est_s is not None
                or s0.hard_fire_overlap
                or not s0.telemetry_observed
            ):
                hz_t[te] = EdgeHazardState(
                    edge_id=te,
                    t_eval_s=s0.t_eval_s,
                    p_passable_civ=s0.p_passable_civ,
                    p_passable_van=s0.p_passable_van,
                    p_passable_eng=s0.p_passable_eng,
                    p_spot=s0.p_spot,
                    dominant_mechanism=s0.dominant_mechanism,
                    speed_factor=s0.speed_factor,
                    t_block_est_s=s0.t_block_est_s,
                    telemetry_observed=s0.telemetry_observed,
                    requires_human_review=s0.requires_human_review,
                    avoid_band_civ=s0.avoid_band_civ,
                    q_rad_kw_m2=s0.q_rad_kw_m2,
                    hard_fire_overlap=s0.hard_fire_overlap,
                    coarse_uncertainty_only=s0.coarse_uncertainty_only,
                    speed_factor_van=s0.speed_factor_van,
                    speed_factor_eng=s0.speed_factor_eng,
                )
            continue

        # Multi-edge super-edge (contracted trunk chain or Macro-Shortcut)
        min_pc = 1.0
        min_pv = 1.0
        min_pe = 1.0
        max_ps = 0.0
        min_spd = 1.0
        min_spd_v = 1.0
        min_spd_e = 1.0
        max_q = 0.0
        min_tb: float | None = None
        any_hard = False
        all_obs = True
        any_edge_hr = False
        any_avoid = False
        any_coarse = False
        all_blk_coarse = True
        has_any_state = False
        worst_mech = "CLEAR"
        t_eval_rep = 0.0
        cum_d = 0.0

        for de in oes:
            s_de = get_hz(de)
            if s_de is not None:
                if not has_any_state:
                    has_any_state = True
                    t_eval_rep = s_de.t_eval_s
                pc = s_de.p_passable_civ
                if pc < min_pc:
                    min_pc = pc
                    worst_mech = s_de.dominant_mechanism
                if s_de.p_passable_van < min_pv:
                    min_pv = s_de.p_passable_van
                if s_de.p_passable_eng < min_pe:
                    min_pe = s_de.p_passable_eng
                if s_de.p_spot > max_ps:
                    max_ps = s_de.p_spot
                if s_de.speed_factor < min_spd:
                    min_spd = s_de.speed_factor
                if s_de.speed_factor_van < min_spd_v:
                    min_spd_v = s_de.speed_factor_van
                if s_de.speed_factor_eng < min_spd_e:
                    min_spd_e = s_de.speed_factor_eng
                if s_de.q_rad_kw_m2 > max_q:
                    max_q = s_de.q_rad_kw_m2
                if s_de.t_block_est_s is not None:
                    tb_s = max(0.0, float(s_de.t_block_est_s) - cum_d)
                    if min_tb is None or tb_s < min_tb:
                        min_tb = tb_s
                if s_de.hard_fire_overlap:
                    any_hard = True
                if not s_de.telemetry_observed:
                    all_obs = False
                if s_de.requires_human_review:
                    any_edge_hr = True
                if s_de.avoid_band_civ:
                    any_avoid = True
                if s_de.coarse_uncertainty_only:
                    any_coarse = True
                elif pc < 0.50:
                    all_blk_coarse = False
            cum_d += float(gd_D[de])

        if not has_any_state:
            continue
        if min_pv < min_pc:
            min_pv = min_pc
        if min_pe < min_pv:
            min_pe = min_pv
        c_unc = all_blk_coarse if min_pc < 0.50 else any_coarse
        av_c = any_avoid or (0.50 <= min_pc < 0.70)

        p_civ[te] = min_pc
        p_spot[te] = max_ps
        spd_civ[te] = min_spd
        avoid_civ[te] = av_c
        hard_overlap[te] = any_hard
        coarse_unc[te] = c_unc
        tel_obs[te] = all_obs
        if min_tb is not None:
            t_blk_est[te] = min_tb
        if any_edge_hr:
            any_hr = True

        if need_dict and (
            te in build_state_dict_for  # type: ignore[operator]
            or min_pc < 0.9999
            or min_tb is not None
            or any_hard
            or not all_obs
        ):
            hz_t[te] = EdgeHazardState(
                edge_id=te,
                t_eval_s=t_eval_rep,
                p_passable_civ=min_pc,
                p_passable_van=min_pv,
                p_passable_eng=min_pe,
                p_spot=max_ps,
                dominant_mechanism=worst_mech,
                speed_factor=min_spd,
                t_block_est_s=min_tb,
                telemetry_observed=all_obs,
                requires_human_review=any_edge_hr,
                avoid_band_civ=av_c,
                q_rad_kw_m2=max_q,
                hard_fire_overlap=any_hard,
                coarse_uncertainty_only=c_unc,
                speed_factor_van=min_spd_v,
                speed_factor_eng=min_spd_e,
            )

    return p_civ, p_spot, spd_civ, avoid_civ, hard_overlap, coarse_unc, tel_obs, t_blk_est, any_hr, hz_t


class DualMapDynamicRouter:
    """Coupled `G_detail <-> G_traffic` dynamic router for `Arm_0`, `Arm_A`, `Arm_B`, and `Arm_C`.

    Executes the exact same `S1`, `S2`, `S3`, `S4` routing logic and locked `RouterConfig` on
    compact `G_traffic`, dynamically enforces `Arm_C`'s fire-gated Macro-Shortcut unlocking, and
    projects every cohort route downward to concrete `G_detail` edge sequences for zero-self-scoring
    physical replay on `Ref_Full`.
    """

    def __init__(
        self,
        skel: DualMapTrafficSkeleton,
        origin_demand_veh: Mapping[int, float],
        *,
        strategy: str = "S3",
        detail_corridors: Sequence[ExitCorridor] | None = None,
        cfg: RouterConfig = RouterConfig(),
        capacity_scale: float = 1.0,
        free_flow_speed_scale: float = 1.0,
    ) -> None:
        if strategy not in VALID_STRATEGIES:
            raise ValueError(f"Unknown strategy={strategy!r}")
        self.skel = skel
        self.g_detail = skel.g_detail
        self.g_traffic = skel.g_traffic
        self.strategy = strategy
        self.cfg = cfg
        self.capacity_scale = float(capacity_scale)
        self.free_flow_speed_scale = float(free_flow_speed_scale)
        self.shelters_detail = list(skel.shelters_detail)
        self.shelter_detail_set = set(self.shelters_detail)
        self.shelters_traffic = list(skel.shelters_traffic)
        self.shelter_traffic_set = set(self.shelters_traffic)

        self.origin_demand_veh: dict[int, float] = {
            int(o): float(d)
            for o, d in origin_demand_veh.items()
            if float(d) > 0.0 and 0 <= int(o) < self.g_detail.n_nodes and int(o) not in self.shelter_detail_set
        }
        self.origins = sorted(self.origin_demand_veh.keys())
        self.total_initial_demand_veh = float(sum(self.origin_demand_veh.values()))

        # Map detail corridors onto G_traffic super-edges for Stage A/B emergency gate & entropy
        self.detail_corridors = list(detail_corridors or ())
        self.edge_to_detail_corridor: dict[int, int] = {}
        for c in self.detail_corridors:
            for de in c.edges:
                self.edge_to_detail_corridor[de] = c.corridor_id

        self.traffic_corridors: list[ExitCorridor] = []
        if self.g_traffic.n_edges > 0 and self.shelters_traffic:
            # Project detail corridors cleanly onto G_traffic super-edges
            for c in self.detail_corridors:
                te_seq: list[int] = []
                rev_seq: list[int] = []
                for de in c.edges:
                    te = skel.detail_edge_to_traffic_edge.get(de)
                    if te is not None and (not te_seq or te_seq[-1] != te):
                        te_seq.append(te)
                        rv = self.g_traffic.reverse_edge[te]
                        if rv is not None:
                            rev_seq.append(int(rv))
                if te_seq:
                    cap_c = min(float(skel.traffic_edge_cap_vps[te]) for te in te_seq)
                    len_c = float(sum(self.g_traffic.length_m[te] for te in te_seq))
                    ff_c = int(sum(self.g_traffic.D[te] for te in te_seq))
                    self.traffic_corridors.append(
                        ExitCorridor(
                            corridor_id=c.corridor_id,
                            name=c.name,
                            edges=tuple(te_seq),
                            reverse_edges=tuple(reversed(rev_seq)),
                            origin_node=self.g_traffic.tail[te_seq[0]],
                            shelter_node=self.g_traffic.head[te_seq[-1]],
                            length_m=round(len_c, 1),
                            free_flow_s=ff_c,
                            bottleneck_cap_vps=round(cap_c, 4),
                            centroid_xy=c.centroid_xy,
                        )
                    )

        # Static arrays on compact G_traffic
        Et = self.g_traffic.n_edges
        self.D_free_t = np.maximum(1.0, np.asarray(self.g_traffic.D, dtype=float))
        if self.free_flow_speed_scale != 1.0:
            self.D_free_t = self.D_free_t / self.free_flow_speed_scale
        self.length_m_t = np.maximum(1.0, np.asarray(self.g_traffic.length_m, dtype=float))
        self.norm_len_t = np.maximum(0.25, self.length_m_t / 350.0)
        self.cap_vps_t = skel.traffic_edge_cap_vps.copy()
        if self.capacity_scale != 1.0:
            self.cap_vps_t = self.cap_vps_t * self.capacity_scale
        self.cap_mob_t = np.maximum(1.0, self.cap_vps_t * float(cfg.mobilization_horizon_s))

        # Pre-index each origin's (portal_traffic_node, detail_prefix_edges, ff_prefix_s)
        d2t = skel.detail_to_traffic_node
        self.origin_t_portals: dict[int, list[tuple[int, tuple[int, ...], int]]] = {}
        for o in self.origins:
            opts: list[tuple[int, tuple[int, ...], int]] = []
            seen_tn: set[int] = set()
            for p_det, p_edges, ff_p, _ in skel.origin_portal_links.get(o, ()):
                tn = d2t.get(p_det)
                if tn is not None and tn not in seen_tn:
                    seen_tn.add(tn)
                    opts.append((tn, p_edges, ff_p))
            self.origin_t_portals[o] = opts

        # Cohort partitioning identical to DynamicEvacuationRouter
        n_batches = cfg.n_dispersion_batches if strategy in ("S3", "S4") else 1
        self.n_batches = max(1, int(n_batches))
        self.cohorts: dict[tuple[int, int], CohortRouteState] = {}
        self.cohort_traffic_edges: dict[tuple[int, int], tuple[int, ...]] = {}
        self.cohort_uses_shortcut: dict[tuple[int, int], bool] = {}
        self.cohort_shortcut_ff_s: dict[tuple[int, int], int] = {}
        self.batch_cohorts: list[list[tuple[int, int]]] = [[] for _ in range(self.n_batches)]

        for o in self.origins:
            dem = self.origin_demand_veh[o]
            if self.n_batches == 1:
                k_cnt = 1
            else:
                k_cnt = self.n_batches if len(self.origins) <= 20 else min(self.n_batches, max(2, int(round(dem / 80.0))))
                k_cnt = max(1, min(self.n_batches, k_cnt))
            share = 1.0 / float(k_cnt)
            for k in range(k_cnt):
                ckey = (o, k)
                self.cohorts[ckey] = CohortRouteState(origin_node=o, cohort_idx=k, demand_share=share)
                self.cohort_traffic_edges[ckey] = ()
                self.cohort_uses_shortcut[ckey] = False
                self.cohort_shortcut_ff_s[ckey] = 0
                b_idx = (k + (o % self.n_batches)) % self.n_batches
                self.batch_cohorts[b_idx].append(ckey)

        self._prev_reserved_cid: int | None = None
        self._prev_viable_cids: frozenset[int] | None = None
        self._corridor_last_blocked_t: dict[int, float] = {}
        self._edge_last_blocked_t: dict[int, float] = {}
        self._edge_last_emg_blocked_t: dict[int, float] = {}
        self._static_initialized = False
        self._corridor_te_set: set[int] = {
            te for c in self.traffic_corridors for te in (*c.edges, *c.reverse_edges)
        }

    def _corridor_for_detail_path(self, edges: Sequence[int]) -> int | None:
        if not edges or not self.edge_to_detail_corridor:
            return None
        cnt = Counter(self.edge_to_detail_corridor[e] for e in edges if e in self.edge_to_detail_corridor)
        return cnt.most_common(1)[0][0] if cnt else None

    def _expand_traffic_path(self, prefix_det: tuple[int, ...], te_path: tuple[int, ...]) -> tuple[tuple[int, ...], bool, int]:
        out: list[int] = list(prefix_det)
        used_sc = False
        sc_ff = 0
        is_sc = self.skel.traffic_edge_is_shortcut
        t_orig = self.skel.traffic_edge_orig_edges
        for te in te_path:
            if is_sc[te]:
                used_sc = True
                sc_ff += int(self.g_traffic.D[te])
            out.extend(t_orig[te])
        return tuple(out), used_sc, sc_ff

    def _pick_best_portal_route(
        self,
        o: int,
        dist_t: np.ndarray,
        nxt_t: np.ndarray,
        hz_detail: Mapping[int, EdgeHazardState] | None,
        *,
        hard_blk_only: bool = False,
    ) -> tuple[tuple[int, ...], tuple[int, ...], float]:
        """Choose optimal Gateway Portal `p*` for origin `o` minimizing `prefix_cost + dist_t[p]`."""
        opts = self.origin_t_portals.get(o, ())
        if not opts:
            return (), (), math.inf
        best_cost = math.inf
        best_prefix: tuple[int, ...] = ()
        best_tn: int = -1
        blk_thr = self.cfg.block_threshold
        for tn, pref_e, ff_p in opts:
            dt_val = float(dist_t[tn])
            if not math.isfinite(dt_val):
                continue
            # Check prefix passability on G_detail
            p_cost = float(ff_p)
            blocked_pref = False
            if hz_detail is not None and pref_e:
                for de in pref_e:
                    st = hz_detail.get(de)
                    if st is None:
                        continue
                    if hard_blk_only:
                        if st.hard_fire_overlap:
                            blocked_pref = True
                            break
                    else:
                        if st.hard_fire_overlap or (st.p_passable_civ < blk_thr and st.telemetry_observed and not st.coarse_uncertainty_only):
                            blocked_pref = True
                            break
                        if st.speed_factor < 1.0:
                            p_cost += float(self.g_detail.D[de]) * (1.0 / max(0.20, st.speed_factor) - 1.0)
            if blocked_pref:
                continue
            tot = p_cost + dt_val
            if tot < best_cost:
                best_cost = tot
                best_prefix = pref_e
                best_tn = tn
        if best_tn < 0:
            # Fallback ignoring prefix soft block if any portal has finite trunk route
            for tn, pref_e, ff_p in opts:
                dt_val = float(dist_t[tn])
                if math.isfinite(dt_val) and float(ff_p) + dt_val < best_cost:
                    best_cost = float(ff_p) + dt_val
                    best_prefix = pref_e
                    best_tn = tn
        if best_tn < 0:
            return (), (), math.inf
        te_path = _trace_path(self.g_traffic, best_tn, nxt_t, self.shelter_traffic_set)
        if not te_path and best_tn not in self.shelter_traffic_set:
            return (), (), math.inf
        return best_prefix, te_path, best_cost

    def compute_routing_update(
        self,
        t_eval_s: float,
        hz_detail: Mapping[int, EdgeHazardState],
        *,
        live_traffic_mult: np.ndarray | None = None,
        remaining_origin_demand_veh: Mapping[int, float] | None = None,
        rem_evac_interval_s: float | None = None,
        extra_in_network_demand_veh: float = 0.0,
    ) -> dict[str, Any]:
        """Compute one coupled `G_detail <-> G_traffic` routing tick (single-core timed)."""
        t0 = time.perf_counter()
        Et = self.g_traffic.n_edges
        cfg = self.cfg
        t_eval = float(t_eval_s)
        mono_viol = count_monotonicity_violations(hz_detail)

        if Et == 0 or not self.shelters_traffic:
            return {
                "t_eval_s": t_eval,
                "wall_s": time.perf_counter() - t0,
                "switches": 0,
                "last_exit_count": 0,
                "false_lockouts": 0,
                "requires_human_review": False,
                "monotonicity_violations": mono_viol,
                "gate_decision": None,
                "cohort_routes": {ck: () for ck in self.cohorts},
                "unlocked_shortcuts": 0,
                "cohorts_using_shortcut": 0,
                "unrouted_origins": len(self.origins),
            }

        rem_dem_map = (
            {o: float(remaining_origin_demand_veh.get(o, 0.0)) for o in self.origins}
            if remaining_origin_demand_veh is not None
            else dict(self.origin_demand_veh)
        )
        active_origins = [o for o in self.origins if rem_dem_map.get(o, 0.0) > 1.0e-6]
        total_rem_dem = float(sum(rem_dem_map.get(o, 0.0) for o in active_origins)) + max(0.0, float(extra_in_network_demand_veh))

        # Project hazard arrays onto compact G_traffic & determine Arm_C unlocked shortcuts
        need_s4_dict = (self.strategy == "S4" and bool(self.traffic_corridors))
        (
            p_civ,
            p_spot,
            spd_civ,
            avoid_civ,
            hard_overlap,
            coarse_unc,
            tel_obs,
            t_blk_est,
            any_hr,
            hz_t,
        ) = _project_hazard_arrays_to_traffic(
            self.skel,
            hz_detail,
            build_state_dict_for=self._corridor_te_set if need_s4_dict else None,
        )
        unlocked_te = _arm_c_unlocked_shortcuts(
            self.skel,
            self.skel._traffic_B_base,
            hazard_states=hz_detail,
            t_eval_s=t_eval,
            block_threshold=cfg.block_threshold,
        )
        locked_sc_mask = np.zeros(Et, dtype=bool)
        if self.skel.arm == "Arm_C_Conditional_Hybrid":
            for sc in self.skel.shortcuts:
                if sc.traffic_edge_id not in unlocked_te:
                    locked_sc_mask[sc.traffic_edge_id] = True

        # S1: Static shortest-path on G_traffic (computed once at t = 0)
        if self.strategy == "S1":
            if not self._static_initialized:
                dist0, nxt0 = _reverse_multi_source_dijkstra(
                    self.g_traffic, self.shelters_traffic, self.D_free_t, locked_sc_mask
                )
                for ckey, cst in self.cohorts.items():
                    pref, te_p, _ = self._pick_best_portal_route(cst.origin_node, dist0, nxt0, None)
                    det_p, u_sc, sc_ff = self._expand_traffic_path(pref, te_p)
                    cst.edges = det_p
                    cst.corridor_id = self._corridor_for_detail_path(det_p)
                    cst.last_switch_t = t_eval
                    self.cohort_traffic_edges[ckey] = te_p
                    self.cohort_uses_shortcut[ckey] = u_sc
                    self.cohort_shortcut_ff_s[ckey] = sc_ff
                self._static_initialized = True
            routes_out = {ck: cst.edges for ck, cst in self.cohorts.items()}
            unrouted = len({ck[0] for ck, p in routes_out.items() if not p and ck[0] not in self.shelter_detail_set})
            return {
                "t_eval_s": t_eval,
                "wall_s": time.perf_counter() - t0,
                "switches": 0,
                "last_exit_count": 0,
                "false_lockouts": 0,
                "requires_human_review": False,
                "monotonicity_violations": mono_viol,
                "gate_decision": None,
                "cohort_routes": routes_out,
                "unlocked_shortcuts": len(unlocked_te),
                "cohorts_using_shortcut": sum(1 for v in self.cohort_uses_shortcut.values() if v),
                "unrouted_origins": unrouted,
            }

        ctm_m = np.ones(Et, dtype=float) if live_traffic_mult is None else np.maximum(1.0, np.asarray(live_traffic_mult, dtype=float))

        # S2: Congestion-only Waze-style dynamic routing on G_traffic
        if self.strategy == "S2":
            blk_s2 = locked_sc_mask | hard_overlap
            cost_s2 = self.D_free_t * ctm_m
            dist_s2, nxt_s2 = _reverse_multi_source_dijkstra(
                self.g_traffic, self.shelters_traffic, cost_s2, blk_s2
            )
            fb_dist_s2: np.ndarray | None = None
            fb_nxt_s2: np.ndarray | None = None
            switches = 0
            routes_out: dict[tuple[int, int], tuple[int, ...]] = {}
            for ckey, cst in self.cohorts.items():
                pref, te_p, _ = self._pick_best_portal_route(
                    cst.origin_node, dist_s2, nxt_s2, hz_detail, hard_blk_only=True
                )
                det_p, u_sc, sc_ff = self._expand_traffic_path(pref, te_p)
                if not det_p:
                    if cst.edges:
                        det_p = cst.edges
                        u_sc = self.cohort_uses_shortcut[ckey]
                        sc_ff = self.cohort_shortcut_ff_s[ckey]
                        te_p = self.cohort_traffic_edges[ckey]
                    elif self.origin_t_portals.get(cst.origin_node):
                        if fb_nxt_s2 is None:
                            fb_dist_s2, fb_nxt_s2 = _reverse_multi_source_dijkstra(
                                self.g_traffic, self.shelters_traffic, cost_s2, locked_sc_mask
                            )
                        pref, te_p, _ = self._pick_best_portal_route(
                            cst.origin_node, fb_dist_s2, fb_nxt_s2, None
                        )
                        det_p, u_sc, sc_ff = self._expand_traffic_path(pref, te_p)
                if det_p != cst.edges:
                    if cst.edges:
                        switches += 1
                        cst.switches_count += 1
                    cst.edges = det_p
                    cst.corridor_id = self._corridor_for_detail_path(det_p)
                    cst.last_switch_t = t_eval
                    self.cohort_traffic_edges[ckey] = te_p
                    self.cohort_uses_shortcut[ckey] = u_sc
                    self.cohort_shortcut_ff_s[ckey] = sc_ff
                routes_out[ckey] = cst.edges
            unrouted = len({ck[0] for ck, p in routes_out.items() if not p and ck[0] not in self.shelter_detail_set})
            return {
                "t_eval_s": t_eval,
                "wall_s": time.perf_counter() - t0,
                "switches": switches,
                "last_exit_count": 0,
                "false_lockouts": 0,
                "requires_human_review": False,
                "monotonicity_violations": mono_viol,
                "gate_decision": None,
                "cohort_routes": routes_out,
                "unlocked_shortcuts": len(unlocked_te),
                "cohorts_using_shortcut": sum(1 for v in self.cohort_uses_shortcut.values() if v),
                "unrouted_origins": unrouted,
            }

        # S3 & S4: Dispersed hazard-aware dynamic routing on G_traffic (+ 2-stage gate for S4)
        blk_confirmed = locked_sc_mask | ((p_civ < cfg.block_threshold) & tel_obs & (~coarse_unc))
        blk_coarse = (p_civ < cfg.block_threshold) & ((~tel_obs) | coarse_unc)
        blk_strict = blk_confirmed | blk_coarse

        gate_dec: EmergencyGateDecision | None = None
        reserved_mask = np.zeros(Et, dtype=bool)
        if self.strategy == "S4" and self.traffic_corridors:
            active_portals_t = sorted({
                opts[0][0]
                for o in active_origins
                if (opts := self.origin_t_portals.get(o))
            })
            loaded_te = {te for tes in self.cohort_traffic_edges.values() for te in tes}
            rem_evac = (
                float(rem_evac_interval_s)
                if rem_evac_interval_s is not None
                else max(600.0, float(cfg.evac_clearance_horizon_s) - t_eval)
            )
            for te_hz, st_hz in hz_t.items():
                if st_hz.p_passable_civ < cfg.block_threshold:
                    self._edge_last_blocked_t[te_hz] = t_eval
                if st_hz.p_passable_van < cfg.block_threshold and st_hz.p_passable_eng < cfg.block_threshold:
                    self._edge_last_emg_blocked_t[te_hz] = t_eval
            for c_obj in self.traffic_corridors:
                if any((te in hz_t) and (hz_t[te].p_passable_civ < cfg.block_threshold) for te in c_obj.edges):
                    self._corridor_last_blocked_t[c_obj.corridor_id] = t_eval

            gate_dec = evaluate_emergency_corridor_gate(
                self.g_traffic,
                self.traffic_corridors,
                hz_t,
                active_portals_t,
                self.shelters_traffic,
                total_rem_dem,
                t_eval,
                rem_evac,
                gate_threshold=cfg.gate_prob_threshold,
                block_threshold=cfg.block_threshold,
                prev_reserved_corridor_id=self._prev_reserved_cid,
                prev_viable_corridor_ids=self._prev_viable_cids,
                base_blocked_mask=blk_strict,
                loaded_outbound_edges=loaded_te,
                lag_safety_buffer_s=cfg.lag_safety_buffer_s,
                survival_margin_discount=cfg.survival_margin_discount,
                corridor_last_blocked_t=self._corridor_last_blocked_t if cfg.lag_safety_buffer_s > 0.0 else None,
                edge_last_blocked_t=self._edge_last_blocked_t if cfg.lag_safety_buffer_s > 0.0 else None,
                edge_last_emg_blocked_t=self._edge_last_emg_blocked_t if cfg.lag_safety_buffer_s > 0.0 else None,
                hold_horizon_s=cfg.gate_hold_horizon_s,
                capacity_scale=self.capacity_scale,
            )
            self._prev_reserved_cid = gate_dec.reserved_corridor_id
            self._prev_viable_cids = frozenset(cs.corridor_id for cs in gate_dec.corridor_statuses if cs.viable_civ)
            if gate_dec.gate_passed and gate_dec.reserved_corridor_id is not None:
                for c in self.traffic_corridors:
                    if c.corridor_id == gate_dec.reserved_corridor_id:
                        for te in c.edges:
                            reserved_mask[te] = True
                        break

        blk_routing = blk_strict | reserved_mask
        eff_spd = np.where(spd_civ > 0.15, spd_civ, 0.15)
        tau_live = self.D_free_t * ctm_m / eff_spd
        risk_term = cfg.lambda_risk_s * self.norm_len_t * (-np.log(np.maximum(cfg.eps_prob, p_civ)))
        avoid_intensity = np.where(
            avoid_civ,
            np.clip((cfg.avoid_threshold - p_civ) / max(1.0e-6, cfg.avoid_threshold - cfg.block_threshold), 0.0, 1.0),
            0.0,
        )
        avoid_term = cfg.lambda_avoid_s * self.norm_len_t * avoid_intensity
        eta_rem = np.maximum(0.0, t_blk_est - t_eval)
        eta_urg = np.where(
            np.isfinite(t_blk_est) & (eta_rem < cfg.eta_lookahead_s),
            1.0 - eta_rem / max(1.0, cfg.eta_lookahead_s),
            0.0,
        )
        eta_term = cfg.lambda_eta_s * self.norm_len_t * eta_urg
        base_edge_cost = tau_live + risk_term + avoid_term + eta_term
        hazard_exposed = (p_civ < 0.95) | (p_spot > 0.01)

        load_veh = np.zeros(Et, dtype=float)
        switches = 0
        last_exit_cnt = 0
        false_lockouts = 0
        req_hr = False
        denom_tot_dem = max(1.0, total_rem_dem)

        recovery_dist: np.ndarray | None = None
        recovery_nxt: np.ndarray | None = None
        rec2_dist: np.ndarray | None = None
        rec2_nxt: np.ndarray | None = None
        recovery_blk = blk_confirmed | reserved_mask
        recovery_cost = 1000.0 * self.norm_len_t * (-np.log(np.maximum(cfg.eps_prob, p_civ))) + 0.01 * tau_live

        locked_cohorts: set[tuple[int, int]] = set()
        for ckey, cst in self.cohorts.items():
            tes = self.cohort_traffic_edges[ckey]
            if not cst.edges or not tes:
                continue
            cur_valid = all(not blk_routing[te] for te in tes)
            if cur_valid and (t_eval - cst.last_switch_t) < cfg.min_dwell_s - 1.0e-9:
                locked_cohorts.add(ckey)
                d_c = rem_dem_map.get(cst.origin_node, 0.0) * cst.demand_share
                if d_c > 0.0:
                    for te in tes:
                        load_veh[te] += d_c

        for b_idx in range(self.n_batches):
            batch = self.batch_cohorts[b_idx]
            if not batch:
                continue
            load_ratio = load_veh / self.cap_mob_t
            disp_mult = 1.0 + cfg.alpha_disp * np.power(load_ratio, cfg.gamma_disp)
            corr_pen = np.where(hazard_exposed, cfg.beta_corr * self.D_free_t * (load_veh / denom_tot_dem), 0.0)
            step_cost = base_edge_cost + tau_live * (disp_mult - 1.0) + corr_pen

            dist_s, nxt_s = _reverse_multi_source_dijkstra(
                self.g_traffic, self.shelters_traffic, step_cost, blk_routing
            )

            for ckey in batch:
                cst = self.cohorts[ckey]
                d_c = rem_dem_map.get(cst.origin_node, 0.0) * cst.demand_share
                if ckey in locked_cohorts:
                    continue

                pref, te_p, j_cand = self._pick_best_portal_route(cst.origin_node, dist_s, nxt_s, hz_detail)
                used_last_exit = False
                if not te_p and self.origin_t_portals.get(cst.origin_node):
                    if recovery_nxt is None:
                        recovery_dist, recovery_nxt = _reverse_multi_source_dijkstra(
                            self.g_traffic, self.shelters_traffic, recovery_cost, recovery_blk
                        )
                    pref, te_p, j_cand = self._pick_best_portal_route(
                        cst.origin_node, recovery_dist, recovery_nxt, hz_detail, hard_blk_only=True
                    )
                    if te_p:
                        used_last_exit = True
                        last_exit_cnt += 1
                        req_hr = True
                    else:
                        # Emergency fallback releasing reservation if confirmed-open route exists (cached once per tick!)
                        if rec2_nxt is None:
                            rec2_dist, rec2_nxt = _reverse_multi_source_dijkstra(
                                self.g_traffic, self.shelters_traffic, recovery_cost, blk_confirmed
                            )
                        pref, te_p, j_cand = self._pick_best_portal_route(
                            cst.origin_node, rec2_dist, rec2_nxt, hz_detail, hard_blk_only=True
                        )
                        if te_p:
                            used_last_exit = True
                            last_exit_cnt += 1
                            req_hr = True

                det_p, u_sc, sc_ff = self._expand_traffic_path(pref, te_p)
                if not det_p:
                    continue

                cst.protected_last_exit = used_last_exit
                old_tes = self.cohort_traffic_edges[ckey]
                if not cst.edges:
                    cst.edges = det_p
                    cst.corridor_id = self._corridor_for_detail_path(det_p)
                    cst.last_switch_t = t_eval
                    self.cohort_traffic_edges[ckey] = te_p
                    self.cohort_uses_shortcut[ckey] = u_sc
                    self.cohort_shortcut_ff_s[ckey] = sc_ff
                else:
                    cur_blk = any((blk_confirmed[te] if used_last_exit else blk_routing[te]) for te in old_tes)
                    if cur_blk:
                        if det_p != cst.edges:
                            switches += 1
                            cst.switches_count += 1
                            cst.edges = det_p
                            cst.corridor_id = self._corridor_for_detail_path(det_p)
                            cst.last_switch_t = t_eval
                            self.cohort_traffic_edges[ckey] = te_p
                            self.cohort_uses_shortcut[ckey] = u_sc
                            self.cohort_shortcut_ff_s[ckey] = sc_ff
                    elif det_p != cst.edges:
                        dwell_ok = (t_eval - cst.last_switch_t) >= cfg.min_dwell_s - 1.0e-9
                        active_cost = recovery_cost if used_last_exit else step_cost
                        j_cur = float(sum(active_cost[te] for te in old_tes)) if old_tes else math.inf
                        if dwell_ok and j_cand <= (1.0 - cfg.switch_threshold_frac) * j_cur:
                            switches += 1
                            cst.switches_count += 1
                            cst.edges = det_p
                            cst.corridor_id = self._corridor_for_detail_path(det_p)
                            cst.last_switch_t = t_eval
                            self.cohort_traffic_edges[ckey] = te_p
                            self.cohort_uses_shortcut[ckey] = u_sc
                            self.cohort_shortcut_ff_s[ckey] = sc_ff

                if d_c > 0.0:
                    for te in self.cohort_traffic_edges[ckey]:
                        load_veh[te] += d_c

        routes_out = {ck: cst.edges for ck, cst in self.cohorts.items()}
        if any_hr and last_exit_cnt > 0:
            req_hr = True
        unrouted = len({ck[0] for ck, p in routes_out.items() if not p and ck[0] not in self.shelter_detail_set})

        # Map traffic gate decision edge sets back to G_detail edges for S4 van priority
        gate_dec_detail = gate_dec
        if gate_dec is not None:
            res_det = {de for te in gate_dec.reserved_edges for de in self.skel.traffic_edge_orig_edges[te]}
            cf_det = {de for te in gate_dec.contraflow_inbound_edges for de in self.skel.traffic_edge_orig_edges[te]}
            th_det = {de for de in hz_detail if hz_detail[de].is_thermally_passable_for_emergency(cfg.block_threshold)}
            gate_dec_detail = EmergencyGateDecision(
                t_eval_s=gate_dec.t_eval_s,
                gate_passed=gate_dec.gate_passed,
                reserved_corridor_id=gate_dec.reserved_corridor_id,
                reserved_corridor_name=gate_dec.reserved_corridor_name,
                remaining_civ_clearance_prob=gate_dec.remaining_civ_clearance_prob,
                gate_threshold=gate_dec.gate_threshold,
                remaining_demand_veh=gate_dec.remaining_demand_veh,
                viable_civ_corridors_count=gate_dec.viable_civ_corridors_count,
                total_enumerated_corridors=gate_dec.total_enumerated_corridors,
                released_previous_reservation=gate_dec.released_previous_reservation,
                release_reason=gate_dec.release_reason,
                reserved_edges=frozenset(res_det),
                contraflow_inbound_edges=frozenset(cf_det),
                thermal_emergency_only_edges=frozenset(th_det),
                corridor_statuses=gate_dec.corridor_statuses,
            )

        return {
            "t_eval_s": t_eval,
            "wall_s": time.perf_counter() - t0,
            "switches": switches,
            "last_exit_count": last_exit_cnt,
            "false_lockouts": false_lockouts,
            "requires_human_review": req_hr,
            "monotonicity_violations": mono_viol,
            "gate_decision": gate_dec_detail,
            "cohort_routes": routes_out,
            "unlocked_shortcuts": len(unlocked_te),
            "cohorts_using_shortcut": sum(1 for v in self.cohort_uses_shortcut.values() if v),
            "unrouted_origins": unrouted,
        }


def run_dual_map_ref_full_replay(
    skel: DualMapTrafficSkeleton | None,
    arm_label: str,
    graph: DynamicGraph,
    origin_pop: Mapping[int, float],
    shelters: Sequence[int],
    hazard_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    ref_ctm: SharedDynamicCTMNetwork,
    shortcut_detail_edges: frozenset[int],
    *,
    strategy: str,
    adapter_name: str = "fixed_stream",
    corridors: Sequence[ExitCorridor] | None = None,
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
) -> DualMapReplayResult:
    """Zero-self-scoring identical-physics `Ref_Full` CTM replay for `Ref_Full` or any `Arm_X`.

    When `skel is None` (`arm_label == 'Ref_Full'`), runs the exact full-graph `DynamicEvacuationRouter`.
    When `skel is not None`, runs `DualMapDynamicRouter(skel)` on compact `G_traffic` and replays
    the projected physical `G_detail` edge sequences on the EXACT SAME `ref_ctm` cell mesh!

    Honest Severance Accounting: If an arm (e.g., `Arm_0_OSM_Tag`) cannot route a cohort because
    `G_traffic` severed its portal, that cohort's vehicles remain strictly conserved in its origin
    buffer (`unrouted_severed_veh`) rather than escaping via hidden `fallback_adj_out`.
    """
    from .dynamic_router import DynamicEvacuationRouter

    t0_sim = time.perf_counter()
    H = graph.H
    dt = cfg.dt_s
    knot_step = cfg.knot_step_s
    upd_step = cfg.update_interval_s
    n_steps = max(1, H // dt)
    n_knots = (H + knot_step - 1) // knot_step + 1
    cap_scale = float(capacity_scale)
    spd_scale = float(free_flow_speed_scale)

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

    n_cells = len(ref_ctm.cells)
    edge_to_cell = ref_ctm.edge_to_cell
    cells = ref_ctm.cells

    # Identify residential Macro-Shortcut CTM cells in Ref_Full (excluding direct origin-entry cells)
    origin_entry_cell_set: set[int] = set()
    _, _nxt_seed_o = _reverse_multi_source_dijkstra(
        graph, sh_list, np.maximum(1.0, np.asarray(graph.D, dtype=float)), np.zeros(graph.n_edges, dtype=bool)
    )
    for o in origin_veh:
        p0 = _trace_path(graph, o, _nxt_seed_o, sh_set)
        if p0 and p0[0] in edge_to_cell:
            origin_entry_cell_set.add(int(edge_to_cell[p0[0]]))
    res_sc_cell_mask = np.zeros(n_cells, dtype=bool)
    for cid_c, c_obj in enumerate(cells):
        if cid_c in origin_entry_cell_set:
            continue
        if any(e in shortcut_detail_edges for e in c_obj.edges):
            res_sc_cell_mask[cid_c] = True

    is_dual = skel is not None
    if is_dual:
        assert skel is not None
        dual_router: DualMapDynamicRouter | None = DualMapDynamicRouter(
            skel,
            origin_veh,
            strategy=strategy,
            detail_corridors=corridors,
            cfg=cfg,
            capacity_scale=cap_scale,
            free_flow_speed_scale=spd_scale,
        )
        full_router: DynamicEvacuationRouter | None = None
        cohort_keys = sorted(dual_router.cohorts.keys())
        cohort_dem_shares = {ck: dual_router.cohorts[ck].demand_share for ck in cohort_keys}
        # Pre-map each G_traffic super-edge to its underlying Ref_Full cell indices for fast live mult aggregation
        te_to_ref_cells: list[list[int]] = [
            list(dict.fromkeys(edge_to_cell[de] for de in oes if de in edge_to_cell))
            for oes in skel.traffic_edge_orig_edges
        ]
    else:
        dual_router = None
        full_router = DynamicEvacuationRouter(
            graph,
            origin_veh,
            sh_list,
            strategy=strategy,
            corridors=corridors,
            cfg=cfg,
            allowed_edges=ref_ctm.allowed_edges,
            core_origins=core_origins,
            capacity_scale=cap_scale,
            free_flow_speed_scale=spd_scale,
        )
        cohort_keys = sorted(full_router.cohorts.keys())
        cohort_dem_shares = {ck: full_router.cohorts[ck].demand_share for ck in cohort_keys}
        te_to_ref_cells = []

    stream_ts = sorted(float(t) for t in hazard_stream.keys())

    def _hazard_at(t_s: float) -> Mapping[int, EdgeHazardState]:
        best_t = stream_ts[0]
        for ts in stream_ts:
            if ts <= t_s + 1.0e-6:
                best_t = ts
            else:
                break
        return hazard_stream[best_t]

    # Exact Daganzo hydrodynamic arrays (identical to src/dynamic_router.py)
    L_eff = np.array([c.eff_length_m for c in cells], dtype=float)
    vf = np.array([c.v_free_ms for c in cells], dtype=float)
    wb = np.array([c.w_back_ms for c in cells], dtype=float)
    q_base = np.array([c.q_cap_vps * dt for c in cells], dtype=float)
    if spd_scale != 1.0:
        vf = vf * spd_scale
        wb = wb * spd_scale
    if cap_scale != 1.0:
        q_base = q_base * cap_scale
    n_jam_phys = np.array([c.n_jam for c in cells], dtype=float)
    alpha_send = np.minimum(1.0, vf * float(dt) / L_eff)
    wave_recv = np.minimum(1.0, wb * float(dt) / L_eff)
    fire_block = np.array([c.fire_block_s for c in cells], dtype=np.int64)
    is_sink = np.array([c.is_sink for c in cells], dtype=bool)
    sink_idx = np.where(is_sink)[0]
    rho_c = WAVE_RATIO_W_OVER_VF / (1.0 + WAVE_RATIO_W_OVER_VF)

    n_cohorts = len(cohort_keys)
    cohort_idx_map = {ck: i for i, ck in enumerate(cohort_keys)}
    cohort_origin = np.array([ck[0] for ck in cohort_keys], dtype=np.int64)
    cohort_total_dem = np.array([origin_veh[ck[0]] * cohort_dem_shares[ck] for ck in cohort_keys], dtype=float)
    cohort_fire = np.array(
        [
            int(origin_fire_s[ck[0]])
            if (origin_fire_s is not None and ck[0] in origin_fire_s and origin_fire_s[ck[0]] is not None)
            else (graph.VBlock[ck[0]][0][0] if graph.VBlock[ck[0]] else INF_TIME)
            for ck in cohort_keys
        ],
        dtype=np.int64,
    )
    # Note: for Dual-Map arms, DO NOT silently seed severed origins into fallback cells!
    cohort_entry_cell = np.full(n_cohorts, -1, dtype=np.int64)
    if not is_dual:
        for ci_s, ck_s in enumerate(cohort_keys):
            p_s = _trace_path(graph, ck_s[0], _nxt_seed_o, sh_set)
            if p_s and p_s[0] in edge_to_cell:
                cohort_entry_cell[ci_s] = int(edge_to_cell[p_s[0]])
    cohort_buf = np.zeros(n_cohorts, dtype=float)

    if departure_weights_override is not None:
        dep_w = np.asarray(departure_weights_override, dtype=float)
        dep_w = dep_w / max(1.0e-12, float(dep_w.sum()))
    else:
        dep_w = _scurve_departure_weights(n_steps, dt, t_mob_s=cfg.mobilization_horizon_s)
    cum_w_remaining = np.ones(n_steps + 1, dtype=float)
    if n_steps > 0:
        cum_w_remaining[:-1] = np.maximum(0.0, 1.0 - np.cumsum(np.concatenate([[0.0], dep_w[:-1]])))
        cum_w_remaining[-1] = 0.0

    cohort_dep_w: np.ndarray | None = None
    cohort_cum_w_rem: np.ndarray | None = None
    if per_origin_departure_weights is not None and n_cohorts > 0:
        norm_by_orig = {}
        for o_raw, seq_w in per_origin_departure_weights.items():
            arr_w = np.asarray(seq_w, dtype=float)
            norm_by_orig[int(o_raw)] = arr_w / max(1.0e-12, float(arr_w.sum()))
        cohort_dep_w = np.empty((n_cohorts, n_steps), dtype=float)
        cohort_cum_w_rem = np.ones((n_cohorts, n_steps + 1), dtype=float)
        for i_c in range(n_cohorts):
            w_row = norm_by_orig.get(int(cohort_origin[i_c]), dep_w)
            cohort_dep_w[i_c, :] = w_row
            cohort_cum_w_rem[i_c, :-1] = np.maximum(0.0, 1.0 - np.cumsum(np.concatenate([[0.0], w_row[:-1]])))
            cohort_cum_w_rem[i_c, -1] = 0.0

    # Two-species background traffic setup (identical to Exp 15 in src/dynamic_router.py)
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
            cid_entry = edge_to_cell.get(e_bg)
            if cid_entry is None:
                continue
            vph_arr = np.asarray(vph_seq, dtype=float)
            if len(vph_arr) == n_steps:
                vph_steps = vph_arr
            else:
                vph_steps = np.repeat(vph_arr, max(1, knot_step // dt))[:n_steps]
                if len(vph_steps) < n_steps:
                    vph_steps = np.pad(vph_steps, (0, n_steps - len(vph_steps)), mode="edge")
            bg_entry_cells.append(int(cid_entry))
            bg_inflow_veh_step.append(vph_steps * (float(dt) / 3600.0))
            bg_path_edges = background_corridor_paths.get(e_bg) if background_corridor_paths else None
            if bg_path_edges:
                c_seq: list[int] = []
                for ep in bg_path_edges:
                    cc = edge_to_cell.get(int(ep))
                    if cc is not None and (not c_seq or c_seq[-1] != cc):
                        c_seq.append(cc)
                if c_seq:
                    for j in range(len(c_seq) - 1):
                        bg_turns[c_seq[j]][c_seq[j + 1]] = bg_turns[c_seq[j]].get(c_seq[j + 1], 0.0) + 1.0
                    bg_is_sink[c_seq[-1]] = True
        for c_u in range(n_cells):
            if bg_is_sink[c_u]:
                bg_adj_out[c_u] = []
            elif bg_turns[c_u]:
                tot_bw = sum(bg_turns[c_u].values())
                bg_adj_out[c_u] = [(c_v, w / tot_bw) for c_v, w in sorted(bg_turns[c_u].items())]
        bg_buf = np.zeros(len(bg_entry_cells), dtype=float)
        bg_sink_idx = np.where(bg_is_sink)[0]
        if not bg_entry_cells:
            has_bg = False
            n_evac = n

    cur_adj_out: list[list[tuple[int, float]]] = [list(x) for x in ref_ctm.fallback_adj_out]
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

    # Monitored sensor telemetry (PeMS)
    mon_pairs: list[tuple[int, int]] = []
    if monitor_edges:
        seen_m: set[int] = set()
        for e_raw in monitor_edges:
            ei = int(e_raw)
            if ei not in seen_m and ei in edge_to_cell:
                seen_m.add(ei)
                mon_pairs.append((ei, int(edge_to_cell[ei])))
    mon_lanes = (
        np.array([max(1.0, min(edge_lanes(graph, ec) for ec in c.edges)) if c.edges else 1.0 for c in cells], dtype=float)
        if mon_pairs
        else np.empty(0, dtype=float)
    )
    mon_acc_out = {ei: 0.0 for ei, _ in mon_pairs}
    mon_acc_n = {ei: 0.0 for ei, _ in mon_pairs}
    mon_acc_spd = {ei: 0.0 for ei, _ in mon_pairs}
    mon_acc_open = {ei: 0.0 for ei, _ in mon_pairs}
    mon_acc_cnt = 0
    mon_series: dict[int, list[dict[str, float]]] = {ei: [] for ei, _ in mon_pairs}

    # Counters
    cum_injected = 0.0
    cum_arrived = 0.0
    uninjected_burned = 0.0
    max_mass_err = 0.0
    spillback_junc_steps = 0
    peak_net_q = 0.0
    peak_q_t = 0
    hazard_exposure_veh_s = 0.0
    high_risk_exposure_veh_s = 0.0
    res_sc_veh_s = 0.0
    res_sc_haz_veh_s = 0.0
    res_sc_hr_veh_s = 0.0
    shortcut_assigned_veh_s = 0.0
    cohorts_using_sc_total = 0
    sc_unlock_ticks_total = 0
    unrouted_t0 = 0
    unrouted_peak = 0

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
    cur_gate_dec: EmergencyGateDecision | None = None

    # Cached junction tables
    simple_u_arr = np.zeros(0, dtype=np.int64)
    simple_v_arr = np.zeros(0, dtype=np.int64)
    diverge_list: list[int] = []
    merge_list: list[int] = []
    merge_in_pairs: dict[int, list[tuple[int, float]]] = {}
    simple_2_u = np.zeros(0, dtype=np.int64)
    simple_2_v = np.zeros(0, dtype=np.int64)
    simple_2_fev = np.zeros(0, dtype=float)
    simple_2_fbg = np.zeros(0, dtype=float)
    diverge_2_list: list[int] = []
    merge_2_list: list[int] = []
    comb_out_2: list[list[tuple[int, float, float]]] = []
    merge_2_in_triples: dict[int, list[tuple[int, float, float]]] = {}

    def _rebuild_junctions() -> None:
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
            su_l, sv_l = [], []
            comp_t, div_s = set(), set()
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
            merge_in_pairs = {
                v: [(u, next(f for nx, f in cur_adj_out[u] if nx == v)) for u in adj_in_c[v]]
                for v in merge_list
            }
            return

        c_out: list[list[tuple[int, float, float]]] = [[] for _ in range(n_cells)]
        c_in: list[list[tuple[int, float, float]]] = [[] for _ in range(n_cells)]
        for u in range(n_cells):
            ev_map = {} if is_sink[u] else {v: f for v, f in cur_adj_out[u] if f > 0.0}
            bg_map = {} if bg_is_sink[u] else {v: f for v, f in bg_adj_out[u] if f > 0.0}
            if not ev_map and not bg_map:
                continue
            row_u: list[tuple[int, float, float]] = []
            for v in sorted(set(ev_map.keys()) | set(bg_map.keys())):
                fe = float(ev_map.get(v, 0.0))
                fb = float(bg_map.get(v, 0.0))
                row_u.append((v, fe, fb))
                c_in[v].append((u, fe, fb))
            c_out[u] = row_u
        su2, sv2, sfe2, sfb2 = [], [], [], []
        div2, mer2 = set(), set()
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

    def _compute_cell_mults() -> np.ndarray:
        rho = np.clip(n / np.maximum(n_jam_phys, 1.0e-9), 0.0, 1.0)
        mult_arr = np.ones(n_cells, dtype=float)
        cong = rho > rho_c
        if np.any(cong):
            denom = np.maximum(WAVE_RATIO_W_OVER_VF * (1.0 - rho[cong]), 1.0e-6)
            mult_arr[cong] = np.clip(rho[cong] / denom, 1.0, MAX_CTM_SLOWDOWN_MULT)
        if cap_scale != 1.0:
            ff_send = alpha_send * n
            cap_sat = ff_send > q_base
            if np.any(cap_sat):
                mult_cap = ff_send[cap_sat] / np.maximum(q_base[cap_sat], 1.0e-9)
                mult_arr[cap_sat] = np.clip(np.maximum(mult_arr[cap_sat], mult_cap), 1.0, MAX_CTM_SLOWDOWN_MULT)
        return mult_arr

    # Track whether cohort uses a shortcut at current tick (for route-assigned rat-running telemetry)
    cohort_sc_ff_cur = np.zeros(n_cohorts, dtype=float)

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

            in_net_active_veh = float(n_evac[open_now].sum()) if has_bg else float(n[open_now].sum())
            extra_in_net_dem = 0.0
            if in_net_active_veh > 0.0 and rem_orig_dem:
                tot_o = sum(rem_orig_dem.values())
                if tot_o > 0.0:
                    scale_in = (tot_o + in_net_active_veh) / tot_o
                    for o_n in list(rem_orig_dem.keys()):
                        rem_orig_dem[o_n] *= scale_in
                elif cfg.effective_strict_in_network_demand:
                    extra_in_net_dem = in_net_active_veh
            elif in_net_active_veh > 0.0 and not rem_orig_dem:
                extra_in_net_dem = in_net_active_veh

            if is_dual:
                assert dual_router is not None and skel is not None
                live_t_mult = np.ones(skel.g_traffic.n_edges, dtype=float)
                for te_i, cids in enumerate(te_to_ref_cells):
                    if cids:
                        live_t_mult[te_i] = float(np.mean(cur_mults[cids]))
                rep = dual_router.compute_routing_update(
                    t_eval_s=float(t_cur),
                    hz_detail=hz,
                    live_traffic_mult=live_t_mult,
                    remaining_origin_demand_veh=rem_orig_dem,
                    rem_evac_interval_s=max(600.0, float(cfg.evac_clearance_horizon_s - t_cur)),
                    extra_in_network_demand_veh=extra_in_net_dem,
                )
                upd_walls.append(rep["wall_s"])
                switches_total += rep["switches"]
                last_exit_activations += rep["last_exit_count"]
                false_lockouts_total += rep["false_lockouts"]
                mono_viol_total += rep["monotonicity_violations"]
                if rep["requires_human_review"]:
                    human_review_ticks += 1
                cur_gate_dec = rep["gate_decision"]
                cohort_routes = rep["cohort_routes"]
                cohorts_using_sc_total += rep["cohorts_using_shortcut"]
                sc_unlock_ticks_total += rep["unlocked_shortcuts"]
                if step_idx == 0:
                    unrouted_t0 = rep["unrouted_origins"]
                if rep["unrouted_origins"] > unrouted_peak:
                    unrouted_peak = rep["unrouted_origins"]
                for i_c, ck in enumerate(cohort_keys):
                    cohort_sc_ff_cur[i_c] = float(dual_router.cohort_shortcut_ff_s.get(ck, 0))
            else:
                assert full_router is not None
                edge_mult_live.fill(1.0)
                for e, cid_c in edge_to_cell.items():
                    edge_mult_live[e] = float(cur_mults[cid_c])
                upd = full_router.compute_routing_update(
                    t_eval_s=float(t_cur),
                    hazard_states=hz,
                    live_ctm_mult=edge_mult_live,
                    remaining_origin_demand_veh=rem_orig_dem,
                    rem_evac_interval_s=max(600.0, float(cfg.evac_clearance_horizon_s - t_cur)),
                    extra_in_network_demand_veh=extra_in_net_dem,
                )
                upd_walls.append(upd.wall_s)
                switches_total += upd.switches_this_tick
                last_exit_activations += upd.last_exit_protection_count
                false_lockouts_total += upd.false_last_exit_lockouts
                mono_viol_total += upd.monotonicity_violations
                if upd.requires_human_review:
                    human_review_ticks += 1
                cur_gate_dec = upd.gate_decision
                cohort_routes = upd.cohort_routes
                for i_c, ck in enumerate(cohort_keys):
                    pe = cohort_routes.get(ck, ())
                    # Measure shortcut edge ff time for Ref_Full comparison too
                    cohort_sc_ff_cur[i_c] = float(sum(graph.D[e] for e in pe[1:] if e in shortcut_detail_edges)) if len(pe) > 1 else 0.0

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

            turn_w: list[dict[int, float]] = [{} for _ in range(n_cells)]
            for ck, path_e in cohort_routes.items():
                ci = cohort_idx_map[ck]
                if not path_e:
                    if is_dual:
                        cohort_entry_cell[ci] = -1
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
                elif strategy != "S1":
                    open_old = [(c_b, f) for c_b, f in cur_adj_out[c_a] if t_cur < fire_block[c_b]]
                    if open_old:
                        s_f = sum(f for _, f in open_old)
                        cur_adj_out[c_a] = [(c_b, f / s_f) for c_b, f in open_old]
                    else:
                        open_nbrs = [c_b for c_b in ref_ctm.static_out_neighbors[c_a] if t_cur < fire_block[c_b]]
                        if open_nbrs:
                            u_f = 1.0 / float(len(open_nbrs))
                            cur_adj_out[c_a] = [(c_b, u_f) for c_b in open_nbrs]
            _rebuild_junctions()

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

        # 1. Inject civilian departure wave into cohort buffers (strictly conserved even when severed!)
        if cohort_dep_w is not None:
            w_vec = cohort_dep_w[:, step_idx]
            has_dep = bool(np.any(w_vec > 0.0)) and n_cohorts > 0
            step_dem = cohort_total_dem * w_vec if has_dep else None
        else:
            w_step = float(dep_w[step_idx])
            has_dep = (w_step > 0.0) and n_cohorts > 0
            step_dem = cohort_total_dem * w_step if has_dep else None

        if has_dep and step_dem is not None:
            can_mob = t_cur < cohort_fire
            new_veh = np.where(can_mob, step_dem, 0.0)
            uninj_step = np.where(~can_mob, step_dem, 0.0)
            cohort_buf += new_veh
            cum_injected += float(new_veh.sum())
            uninjected_burned += float(uninj_step.sum())
            # Accumulate route-assigned shortcut veh-seconds for vehicles mobilized onto a Macro-Shortcut
            if np.any(cohort_sc_ff_cur > 0.0):
                shortcut_assigned_veh_s += float(np.sum(new_veh * cohort_sc_ff_cur))
            for i_c in range(n_cohorts):
                nv = float(new_veh[i_c])
                if nv > 0.0:
                    cid_r = (
                        dual_router.cohorts[cohort_keys[i_c]].corridor_id
                        if dual_router is not None
                        else full_router.cohorts[cohort_keys[i_c]].corridor_id  # type: ignore[union-attr]
                    )
                    if cid_r is not None:
                        corridor_cum_injected_veh[cid_r] += nv

        # Release waiting cohort buffers into assigned entry cells (severed cohorts have ec == -1 and stay in buf)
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

        # 1b. Optional routine regional background inflow
        if has_bg:
            for bi, c_bg in enumerate(bg_entry_cells):
                if open_mask[c_bg]:
                    inj_bg = float(bg_inflow_veh_step[bi][step_idx])
                    if inj_bg > 0.0:
                        bg_buf[bi] += inj_bg
                        cum_bg_injected += inj_bg
                    if bg_buf[bi] > 1.0e-12:
                        avail_bg = max(0.0, float(n_jam_phys[c_bg] - n[c_bg]))
                        cap_bg = min(avail_bg, float(q_t[c_bg]))
                        if cap_bg > 1.0e-12:
                            ent_bg = min(float(bg_buf[bi]), cap_bg)
                            n_bg[c_bg] += ent_bg
                            n[c_bg] += ent_bg
                            bg_buf[bi] -= ent_bg

        # 2. Daganzo CTM Sending & Receiving Flows
        S = np.where(open_mask, np.minimum(alpha_t * n, q_t), 0.0)
        R = np.where(open_mask, np.minimum(q_t, wave_recv * np.maximum(0.0, n_jam_phys - n)), 0.0)

        if not has_bg:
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

            if len(sink_idx) > 0:
                sink_fl = S[sink_idx]
                outflow[sink_idx] += sink_fl
                cum_arrived += float(sink_fl.sum())

            n = n + inflow - outflow
            n = np.where(n < 0.0, 0.0, n)
        else:
            inv_n = np.where(n > 1.0e-15, 1.0 / np.maximum(n, 1.0e-15), 0.0)
            S_ev = S * (n_evac * inv_n)
            S_bg = S - S_ev
            inflow_ev = np.zeros(n_cells, dtype=float)
            outflow_ev = np.zeros(n_cells, dtype=float)
            inflow_bg = np.zeros(n_cells, dtype=float)
            outflow_bg = np.zeros(n_cells, dtype=float)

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

            for v in merge_2_list:
                rv = float(R[v])
                triples = merge_2_in_triples[v]
                demands_2 = []
                tot_d = 0.0
                for u, fe, fb in triples:
                    g_u = div_gamma.get(u, 1.0)
                    de = g_u * float(S_ev[u]) * fe
                    db = g_u * float(S_bg[u]) * fb
                    dtot = de + db
                    demands_2.append((u, de, db, dtot, float(q_t[u]) + 1.0e-9))
                    tot_d += dtot
                if tot_d <= 1.0e-12:
                    continue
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

            if len(sink_idx) > 0:
                sfl_ev = S_ev[sink_idx]
                outflow_ev[sink_idx] += sfl_ev
                cum_arrived += float(sfl_ev.sum())
            if len(bg_sink_idx) > 0:
                sfl_bg = S_bg[bg_sink_idx]
                outflow_bg[bg_sink_idx] += sfl_bg
                cum_bg_arrived += float(sfl_bg.sum())

            n_evac = np.where(n_evac + inflow_ev - outflow_ev < 0.0, 0.0, n_evac + inflow_ev - outflow_ev)
            n_bg = np.where(n_bg + inflow_bg - outflow_bg < 0.0, 0.0, n_bg + inflow_bg - outflow_bg)
            n = n_evac + n_bg
            outflow = outflow_ev + outflow_bg

        # Monitored sensor telemetry (PeMS)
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

        # Accumulate global & residential-shortcut-specific exposure (on Ref_Full!)
        n_exp = n_evac if has_bg else n
        exp_mask = cell_p_civ < cfg.avoid_threshold
        if np.any(exp_mask):
            hazard_exposure_veh_s += float(np.sum(n_exp[exp_mask] * (1.0 - cell_p_civ[exp_mask]))) * float(dt)
        hi_mask = (cell_p_civ < cfg.block_threshold) | (~open_mask)
        if np.any(hi_mask):
            high_risk_exposure_veh_s += float(np.sum(n_exp[hi_mask])) * float(dt)

        if np.any(res_sc_cell_mask):
            res_sc_veh_s += float(np.sum(n_exp[res_sc_cell_mask])) * float(dt)
            rm_exp = res_sc_cell_mask & exp_mask
            if np.any(rm_exp):
                res_sc_haz_veh_s += float(np.sum(n_exp[rm_exp] * (1.0 - cell_p_civ[rm_exp]))) * float(dt)
            rm_hi = res_sc_cell_mask & hi_mask
            if np.any(rm_hi):
                res_sc_hr_veh_s += float(np.sum(n_exp[rm_hi])) * float(dt)

        q_now = float(np.maximum(0.0, n - rho_c * n_jam_phys).sum() + cohort_buf.sum())
        if q_now > peak_net_q:
            peak_net_q = q_now
            peak_q_t = t_cur

        if step_idx % 60 == 0 or step_idx == n_steps - 1:
            if not has_bg:
                tot_present = float(n.sum() + cohort_buf.sum() + cum_arrived)
                err = abs(tot_present - cum_injected) / max(1.0, cum_injected)
                if err > max_mass_err:
                    max_mass_err = err
            else:
                tot_ev_pres = float(n_evac.sum() + cohort_buf.sum() + cum_arrived)
                err_ev = abs(tot_ev_pres - cum_injected) / max(1.0, cum_injected)
                tot_bg_pres = float(n_bg.sum() + bg_buf.sum() + cum_bg_arrived)
                err_bg = abs(tot_bg_pres - cum_bg_injected) / max(1.0, cum_bg_injected)
                err_tot = abs((tot_ev_pres + tot_bg_pres) - (cum_injected + cum_bg_injected)) / max(1.0, cum_injected + cum_bg_injected)
                if err_bg > max_bg_mass_err:
                    max_bg_mass_err = err_bg
                err_all = max(err_ev, err_bg, err_tot)
                if err_all > max_mass_err:
                    max_mass_err = err_all

    if n_knots > 1:
        knot_mult_civ[:, -1] = knot_mult_civ[:, -2]
        knot_spd_civ[:, -1] = knot_spd_civ[:, -2]
        knot_reserved_edges[-1] = knot_reserved_edges[-2]
        knot_contraflow_edges[-1] = knot_contraflow_edges[-2]
        knot_thermal_emg_edges[-1] = knot_thermal_emg_edges[-2]
        knot_spd_van_edges[-1] = knot_spd_van_edges[-2]

    n_final_ev = n_evac if has_bg else n
    fire_stranded_cells = float(n_final_ev[fire_block < H].sum())
    res_sc_stranded = float(n_final_ev[(fire_block < H) & res_sc_cell_mask].sum()) if np.any(res_sc_cell_mask) else 0.0
    orig_buf_stranded = 0.0
    unrouted_severed_veh = 0.0
    for i_c in range(n_cohorts):
        if cohort_buf[i_c] > 0.0:
            ec = int(cohort_entry_cell[i_c])
            if ec < 0:
                unrouted_severed_veh += float(cohort_buf[i_c])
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

    # Build strictly FIFO TimeDependentTravelTimes for CIV & VAN on full G_detail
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
        cls_e = classes[e] if classes else None
        opp_spill = 0.40 if cls_e in ("motorway", "trunk") else 0.85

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

            if strategy == "S4":
                spd_v = float(knot_spd_van_edges[k].get(e, 1.0))
                if e in knot_reserved_edges[k] or e in knot_thermal_emg_edges[k]:
                    mv = min(m_c, 1.0 / max(0.25, spd_v))
                elif e in knot_contraflow_edges[k]:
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

    tot_corr_flow = sum(corridor_cum_injected_veh.values())
    corr_name_by_id = {c.corridor_id: c.name for c in corridors}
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

    sim_res = StrategySimulationResult(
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
        edge_timeseries=mon_series,
        capacity_scale=cap_scale,
        free_flow_speed_scale=spd_scale,
        background_injected_vehicles=round(cum_bg_injected, 2),
        background_arrived_vehicles=round(cum_bg_arrived, 2),
        background_stranded_vehicles=round(bg_stranded, 2),
        background_mass_conservation_rel_err=float(max_bg_mass_err),
    )

    return DualMapReplayResult(
        arm=arm_label,
        strategy=strategy,
        adapter_name=adapter_name,
        sim=sim_res,
        residential_shortcut_cell_veh_h=round(res_sc_veh_s / 3600.0, 2),
        residential_shortcut_cell_hazard_veh_h=round(res_sc_haz_veh_s / 3600.0, 2),
        residential_shortcut_cell_high_risk_veh_h=round(res_sc_hr_veh_s / 3600.0, 2),
        residential_shortcut_cell_stranded_veh=round(res_sc_stranded, 2),
        shortcut_assigned_veh_h=round(shortcut_assigned_veh_s / 3600.0, 2),
        cohorts_using_shortcut_ticks=int(cohorts_using_sc_total),
        shortcut_unlock_ticks_total=int(sc_unlock_ticks_total),
        unrouted_severed_origins_t0=int(unrouted_t0),
        unrouted_severed_origins_peak=int(unrouted_peak),
        unrouted_severed_veh=round(unrouted_severed_veh, 2),
        coupled_tick_median_ms=round(float(np.median(upd_arr)) * 1000.0, 3),
        coupled_tick_p95_ms=round(float(np.percentile(upd_arr, 95)) * 1000.0, 3),
        coupled_tick_max_ms=round(float(np.max(upd_arr)) * 1000.0, 3),
    )


def build_dual_projected_van_td(
    skel: DualMapTrafficSkeleton,
    d_td_van_ref: TimeDependentTravelTimes,
) -> TimeDependentTravelTimes:
    """Construct `d_td_van` on full `G_detail` using congested `G_traffic` trunk profiles
    projected down onto trunk edges while keeping residential pickup streets at free-flow
    (for verifying door-to-door `G_detail` rescue routed with `G_traffic` trunk times).
    """
    trunk_profs: dict[int, list[int]] = {}
    for de in skel.trunk_detail_edges:
        if de in d_td_van_ref.profiles:
            trunk_profs[de] = list(d_td_van_ref.profiles[de])
        rv = skel.g_detail.reverse_edge[de]
        if rv is not None and rv in d_td_van_ref.profiles:
            trunk_profs[rv] = list(d_td_van_ref.profiles[rv])
    return TimeDependentTravelTimes(
        D_base=list(skel.g_detail.D),
        H=d_td_van_ref.H,
        step_s=d_td_van_ref.step_s,
        profiles=trunk_profs,
    )


# ---------------------------------------------------------------------------
# 8. Axis 3: Controlled Mid-Corridor Fire-Cut Resilience Audit
# ---------------------------------------------------------------------------

def run_midtown_corridor_cut_audit(
    g_detail: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    arms: Mapping[str, DualMapTrafficSkeleton],
    *,
    max_cuts: int = 25,
    cut_times_s: Sequence[int] = (0, 1800),
) -> dict[str, Any]:
    """Controlled mid-town arterial cut sweep across `Arm_0..Arm_C` vs. `Ref_Full`.

    Identifies the top `max_cuts` highest-evacuation-demand trunk super-edges on `Arm_A`
    that are bridged by at least one multi-portal residential pocket Macro-Shortcut in `Arm_B`.
    For each cut `(te, t_cut)`, blocks that trunk segment (and its reverse edge) at `t_cut`
    while keeping the adjacent residential pocket streets unburned, and counts exact false
    origin disconnections (`Ref_Full` reachable, `Arm_X` unreachable or blocked before `t_cut`),
    severed vehicles, and `Arm_B` / `Arm_C` recovery rates.
    """
    sh_list = sorted({int(s) for s in shelters if 0 <= int(s) < g_detail.n_nodes})
    sh_set = set(sh_list)
    origins = sorted(int(o) for o, d in origin_veh.items() if float(d) > 0.0 and int(o) not in sh_set)
    arm_a = arms["Arm_A_Pure_Trunk"]
    arm_b = arms["Arm_B_Macro_Shortcuts"]

    # Compute baseline free-flow evacuation demand per detail edge to rank high-impact trunk segments
    D_f = np.maximum(1.0, np.asarray(g_detail.D, dtype=float))
    _, nxt0 = _reverse_multi_source_dijkstra(g_detail, sh_list, D_f, np.zeros(g_detail.n_edges, dtype=bool))
    edge_dem: dict[int, float] = defaultdict(float)
    for o in origins:
        for e in _trace_path(g_detail, o, nxt0, sh_set):
            edge_dem[e] += float(origin_veh[o])

    # Collect individual contracted trunk super-edges on Arm_A that are bridged by >= 1 Macro-Shortcut in Arm_B
    # (blocking ONE trunk arterial carriageway segment per cut, NOT the entire bypass loop!)
    arm_a_gt = arm_a.g_traffic
    bridged_te_to_scs: dict[int, list[MacroShortcut]] = defaultdict(list)
    for sc in arm_b.shortcuts:
        for de in sc.bridged_trunk_detail_edges:
            te_a = arm_a.detail_edge_to_traffic_edge.get(de)
            if te_a is not None:
                bridged_te_to_scs[te_a].append(sc)

    # Deduplicate paired forward/reverse trunk super-edges into single undirected arterial carriageway cuts
    scored_cuts: list[tuple[float, tuple[int, ...], int, int]] = []
    seen_te_a: set[int] = set()
    for te_a, sc_list in bridged_te_to_scs.items():
        if te_a in seen_te_a:
            continue
        rv_a = arm_a_gt.reverse_edge[te_a]
        pair_tes = [te_a]
        seen_te_a.add(te_a)
        if rv_a is not None and rv_a != te_a:
            pair_tes.append(int(rv_a))
            seen_te_a.add(int(rv_a))
        full_cut_edges: set[int] = set()
        for t_i in pair_tes:
            full_cut_edges.update(arm_a.traffic_edge_orig_edges[t_i])
        # Also include reverse detail edges of any cut trunk detail edge
        for de in list(full_cut_edges):
            rv_d = g_detail.reverse_edge[de]
            if rv_d is not None and rv_d in arm_a.trunk_detail_edges:
                full_cut_edges.add(int(rv_d))
        dem_seg = max((edge_dem.get(de, 0.0) for de in full_cut_edges), default=0.0)
        uniq_scs = len({sc.shortcut_id for sc in sc_list})
        scored_cuts.append((dem_seg, tuple(sorted(full_cut_edges)), uniq_scs, te_a))

    # Rank by baseline evacuation demand carried (plus number of bridging shortcuts as tie-break)
    scored_cuts.sort(key=lambda x: (-x[0], -x[2], x[3]))
    chosen_cuts: list[tuple[float, tuple[int, ...], int]] = []
    used_edge_sets: list[set[int]] = []
    for dem_seg, cut_es, uniq_scs, _ in scored_cuts:
        es_set = set(cut_es)
        if any(es_set == prev for prev in used_edge_sets):
            continue
        chosen_cuts.append((dem_seg, cut_es, uniq_scs))
        used_edge_sets.append(es_set)
        if len(chosen_cuts) >= max_cuts:
            break

    # Baseline clean graph (unblocked except cut edges) so mid-corridor cut effects are cleanly isolated!
    E = g_detail.n_edges
    N = g_detail.n_nodes
    B_clean = [INF_TIME] * E
    V_clean = [INF_TIME] * N

    per_t_cut: dict[str, Any] = {}
    for t_cut in cut_times_s:
        arm_totals = {
            arm: {
                "cuts_evaluated": len(chosen_cuts),
                "cuts_with_false_disconnection": 0,
                "total_ref_reachable_origins": 0,
                "total_false_disconnected_origins": 0,
                "total_false_severed_veh": 0.0,
                "total_unsafe_overestimates": 0,
                "unlocked_shortcuts_sum": 0,
                "leave_by_loss_min_vals": [],
            }
            for arm in ARMS
        }
        cut_records: list[dict[str, Any]] = []

        for c_idx, (dem_seg, cut_es, uniq_scs) in enumerate(chosen_cuts):
            B_cut = list(B_clean)
            for de in cut_es:
                B_cut[de] = int(t_cut)

            lb_ref, _, _ = solve_exact_full_leave_by(
                g_detail, sh_list, B_override=B_cut, V_override=V_clean
            )
            # An origin is "reachable past the cut" if its safe leave-by >= t_cut
            ref_ok = [o for o in origins if lb_ref[o] >= int(t_cut)]
            cut_rec: dict[str, Any] = {
                "cut_idx": c_idx,
                "n_cut_edges": len(cut_es),
                "baseline_demand_veh": round(dem_seg, 1),
                "n_bridging_shortcuts": uniq_scs,
                "ref_reachable_past_cut": len(ref_ok),
                "arms": {},
            }

            for arm in ARMS:
                skel = arms[arm]
                res = solve_dual_map_leave_by(
                    skel,
                    origins,
                    B_detail_override=B_cut,
                    V_detail_override=V_clean,
                    arm_c_static_horizon_unlock=True,
                )
                false_disc = [o for o in ref_ok if res.origin_leave_by[o] < int(t_cut)]
                severed_veh = float(sum(origin_veh[o] for o in false_disc))
                overest = sum(1 for o in origins if res.origin_leave_by[o] > lb_ref[o])
                losses_min = [
                    (lb_ref[o] - res.origin_leave_by[o]) / 60.0
                    for o in ref_ok
                    if res.origin_leave_by[o] >= int(t_cut) and lb_ref[o] > res.origin_leave_by[o]
                ]

                st = arm_totals[arm]
                st["total_ref_reachable_origins"] += len(ref_ok)
                st["total_false_disconnected_origins"] += len(false_disc)
                st["total_false_severed_veh"] += severed_veh
                st["total_unsafe_overestimates"] += overest
                st["unlocked_shortcuts_sum"] += len(res.unlocked_shortcut_ids)
                if false_disc:
                    st["cuts_with_false_disconnection"] += 1
                st["leave_by_loss_min_vals"].extend(losses_min)

                cut_rec["arms"][arm] = {
                    "false_disconnected_origins": len(false_disc),
                    "false_severed_veh": round(severed_veh, 1),
                    "unsafe_overestimates": overest,
                    "unlocked_shortcuts": len(res.unlocked_shortcut_ids),
                }
            cut_records.append(cut_rec)

        # Summarize recovery rates of Arm_B and Arm_C relative to Arm_A
        a_disc = arm_totals["Arm_A_Pure_Trunk"]["total_false_disconnected_origins"]
        a_veh = arm_totals["Arm_A_Pure_Trunk"]["total_false_severed_veh"]
        summary_t: dict[str, Any] = {}
        for arm in ARMS:
            st = arm_totals[arm]
            vals = st["leave_by_loss_min_vals"]
            rec_orig_pct = (
                round(100.0 * (a_disc - st["total_false_disconnected_origins"]) / float(a_disc), 2)
                if a_disc > 0
                else None
            )
            rec_veh_pct = (
                round(100.0 * (a_veh - st["total_false_severed_veh"]) / float(a_veh), 2)
                if a_veh > 0.0
                else None
            )
            summary_t[arm] = {
                "cuts_evaluated": st["cuts_evaluated"],
                "cuts_with_false_disconnection": st["cuts_with_false_disconnection"],
                "total_ref_reachable_origins": st["total_ref_reachable_origins"],
                "total_false_disconnected_origins": st["total_false_disconnected_origins"],
                "false_disconnection_rate_pct": round(
                    100.0 * st["total_false_disconnected_origins"] / max(1, st["total_ref_reachable_origins"]), 3
                ),
                "total_false_severed_veh": round(st["total_false_severed_veh"], 1),
                "recovery_vs_arm_a_origins_pct": rec_orig_pct,
                "recovery_vs_arm_a_veh_pct": rec_veh_pct,
                "total_unsafe_overestimates": st["total_unsafe_overestimates"],
                "mean_unlocked_shortcuts_per_cut": round(
                    st["unlocked_shortcuts_sum"] / max(1, st["cuts_evaluated"]), 2
                ),
                "median_nonzero_loss_min": round(float(np.median(vals)), 2) if vals else 0.0,
            }
        per_t_cut[f"t_cut_{int(t_cut)}s"] = {
            "t_cut_s": int(t_cut),
            "n_cuts": len(chosen_cuts),
            "summary_by_arm": summary_t,
            "cuts_sample": cut_records[:10],
        }

    return {
        "n_bridged_trunk_candidates": len(bridged_te_to_scs),
        "n_cuts_selected": len(chosen_cuts),
        "by_cut_time": per_t_cut,
    }


# ---------------------------------------------------------------------------
# 9. Single-Core Contention-Free Coupled Latency Audit (Gate G2)
# ---------------------------------------------------------------------------

def benchmark_single_core_coupled_latency(
    skel: DualMapTrafficSkeleton,
    origin_veh: Mapping[int, float],
    hz_sample: Mapping[int, EdgeHazardState],
    *,
    corridors: Sequence[ExitCorridor] | None = None,
    cfg: RouterConfig = RouterConfig(),
    n_repeats: int = 5,
    t_eval_s: float = 1800.0,
) -> dict[str, Any]:
    """Contention-free 1-core benchmark of one full coupled `G_traffic <-> G_detail` tick:
      Upward Aggregation + `G_traffic` Dispersed Routing (`S4`) + `G_traffic` Backward Reachability
      + Downward `G_detail` Virtual-Shelter Projection.
    """
    origins = sorted(int(o) for o, d in origin_veh.items() if float(d) > 0.0 and int(o) not in set(skel.shelters_detail))
    router = DualMapDynamicRouter(
        skel,
        origin_veh,
        strategy="S4",
        detail_corridors=corridors,
        cfg=cfg,
    )
    # Warm-up 1 tick
    router.compute_routing_update(0.0, hz_sample)
    solve_dual_map_leave_by(skel, origins, hazard_states=hz_sample, t_eval_s=t_eval_s)

    route_ms: list[float] = []
    lb_up_ms: list[float] = []
    lb_tr_ms: list[float] = []
    lb_dn_ms: list[float] = []
    total_ms: list[float] = []

    for r in range(max(1, int(n_repeats))):
        t0 = time.perf_counter()
        rep = router.compute_routing_update(t_eval_s + r * 300.0, hz_sample)
        lb = solve_dual_map_leave_by(skel, origins, hazard_states=hz_sample, t_eval_s=t_eval_s + r * 300.0)
        tot = (time.perf_counter() - t0) * 1000.0
        route_ms.append(rep["wall_s"] * 1000.0)
        lb_up_ms.append(lb.upward_wall_s * 1000.0)
        lb_tr_ms.append(lb.traffic_solve_wall_s * 1000.0)
        lb_dn_ms.append(lb.downward_wall_s * 1000.0)
        total_ms.append(tot)

    return {
        "arm": skel.arm,
        "n_repeats": int(n_repeats),
        "routing_tick_median_ms": round(float(np.median(route_ms)), 3),
        "leave_by_upward_median_ms": round(float(np.median(lb_up_ms)), 3),
        "leave_by_traffic_median_ms": round(float(np.median(lb_tr_ms)), 3),
        "leave_by_downward_median_ms": round(float(np.median(lb_dn_ms)), 3),
        "coupled_total_median_ms": round(float(np.median(total_ms)), 3),
        "coupled_total_p95_ms": round(float(np.percentile(total_ms, 95)), 3),
        "coupled_total_max_ms": round(float(np.max(total_ms)), 3),
        "leave_by_only_median_ms": round(
            float(np.median([u + t + d for u, t, d in zip(lb_up_ms, lb_tr_ms, lb_dn_ms)])), 3
        ),
        "gate_g2_pass_under_100ms": bool(float(np.median(total_ms)) < 100.0),
        "target_under_50ms": bool(float(np.median(total_ms)) < 50.0),
    }


__all__ = [
    "ALL_COMPARATORS",
    "ARMS",
    "MAJOR_OSM_CLASSES",
    "RESIDENTIAL_CLASSES",
    "DualMapDynamicRouter",
    "DualMapLeaveByResult",
    "DualMapReplayResult",
    "DualMapTrafficSkeleton",
    "JointFlowTimingResult",
    "MacroShortcut",
    "ResidentialPocket",
    "benchmark_single_core_coupled_latency",
    "build_all_four_arms",
    "build_dual_map_skeleton",
    "build_dual_projected_van_td",
    "build_master_ref_full_ctm_network",
    "compute_exact_chain_block_s",
    "compute_pocket_min_cut_vps",
    "run_dual_map_ref_full_replay",
    "run_midtown_corridor_cut_audit",
    "solve_dual_map_joint_flow",
    "solve_dual_map_leave_by",
    "solve_exact_full_leave_by",
    "solve_joint_te_max_flow",
]
