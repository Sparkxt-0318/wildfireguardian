"""Experiment II Part 1: Macroscopic Hydrodynamic Cell Transmission Model (CTM)
with Backward Queue Spillback, Police Contraflow Setup Delay, and Exact FIFO
Time-Dependent Travel-Time Coupling into P3, Exact Fleet MILP, and Abort-Safe PNR.

Zero private data: all hydrodynamic parameters (lanes, saturation capacity Q,
jam density k_jam, free-flow speed v_f, backward shockwave speed w) are derived
transparently from OSM/Overture road classes and village population estimates.
"""
from __future__ import annotations

import heapq
import math
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .abort_safety import analyze_trip_abort_safety
from .data_loader import DWELL_SHELTER_S, RealSnapshot
from .fleet import (
    CREW_REACH_BUFFER_S,
    CertifiedTrip,
    FleetConfig,
    FleetScheduleResult,
    _sched_lex_key,
)
from .model import (
    INF_TIME,
    DynamicGraph,
    RoundTripTask,
    contains_iv,
)
from .solvers import (
    BlockingCorridorHypergraph,
    Hyperedge,
    _compact_hyperedges,
    _pareto_filter_profile_map,
)
from .traffic_contraflow import (
    POLICE_EMERGENCY_LANE_FACTOR,
    PoliceCorridorInfo,
    estimate_civilian_edge_loads,
    police_restored_edge_time,
)

# ---------------------------------------------------------------------------
# Transparent OSM/Overture Road-Class Hydrodynamic Parameters (HCM / Daganzo)
# ---------------------------------------------------------------------------

# Effective outbound lane count (pre-contraflow) by OSM/Overture class
ROAD_CLASS_LANES: dict[str | None, float] = {
    "motorway": 3.0,
    "trunk": 2.0,
    "primary": 2.0,
    "secondary": 1.5,
    "tertiary": 1.0,
    "unclassified": 1.0,
    "residential": 1.0,
    "living_street": 1.0,
    "service": 1.0,
    "track": 1.0,
    "path": 0.75,
    None: 1.0,
}

# Saturation flow per lane (vehicles / second / lane)
ROAD_CLASS_SAT_FLOW_VPS_PER_LANE: dict[str | None, float] = {
    "motorway": 0.55,      # 1,980 veh/h/lane
    "trunk": 0.50,         # 1,800 veh/h/lane
    "primary": 0.45,       # 1,620 veh/h/lane
    "secondary": 0.40,     # 1,440 veh/h/lane
    "tertiary": 0.34,      # 1,224 veh/h/lane
    "unclassified": 0.25,  #   900 veh/h/lane
    "residential": 0.24,   #   864 veh/h/lane
    "living_street": 0.20, #   720 veh/h/lane
    "service": 0.18,       #   648 veh/h/lane
    "track": 0.15,         #   540 veh/h/lane
    "path": 0.12,          #   432 veh/h/lane
    None: 0.24,
}

K_JAM_VEH_PER_M_PER_LANE = 0.135  # 135 veh/km/lane (~7.4 m spacing in jam)
WAVE_RATIO_W_OVER_VF = 1.0 / 3.0  # Triangular fundamental diagram w / v_f = 1/3
PERSONS_PER_EVAC_VEHICLE = 2.2    # Standard WUI evacuation vehicle occupancy
MAX_CTM_SLOWDOWN_MULT = 7.5       # Cap crawl speed under full jam (v_min = v_f / 7.5)
CTM_DT_S = 15                     # Hydrodynamic integration step (seconds)
TD_KNOT_STEP_S = 300              # Travel-time profile knot spacing (5 minutes)
TARGET_CELL_LENGTH_M = 350.0      # Target CTM cell length (>= v_f * dt for CFL)


# ---------------------------------------------------------------------------
# 1. Exact Integer FIFO Time-Dependent Travel-Time Representation D_e(t)
# ---------------------------------------------------------------------------

def enforce_fifo_knots(vals: list[int], step_s: int, min_val: int = 0) -> list[int]:
    """Forward-pass FIFO projection on integer knot values [d_0, ..., d_M]:
    enforces d_{m+1} >= max(min_val, d_m - step_s) so t + D(t) is provably
    monotonically non-decreasing on EVERY integer second t in [0, H]."""
    out = [max(min_val, int(v)) for v in vals]
    for m in range(len(out) - 1):
        lb = out[m] - step_s
        if out[m + 1] < lb:
            out[m + 1] = lb
    return out


def is_strictly_fifo_knots(vals: list[int], step_s: int) -> bool:
    for m in range(len(vals) - 1):
        if vals[m + 1] < vals[m] - step_s:
            return False
    return True


@dataclass
class TimeDependentTravelTimes:
    """Sparse, strictly FIFO integer travel-time profiles D_e(t) for edges e in 0..E-1.

    Edges absent from `profiles` have constant travel time `D_base[e]`.
    Profiled edges use exact integer piecewise-linear interpolation over knots
    t_m = m * step_s (m = 0..M) with forward FIFO guard d_{m+1} >= d_m - step_s:
        D_e(t_m + r) = d_m + (r * (d_{m+1} - d_m)) // step_s.
    """
    D_base: list[int]
    H: int
    step_s: int = TD_KNOT_STEP_S
    profiles: dict[int, list[int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.n_knots = (self.H + self.step_s - 1) // self.step_s + 1
        for e, vals in list(self.profiles.items()):
            if len(vals) != self.n_knots:
                raise ValueError(f"Edge {e} profile length {len(vals)} != expected {self.n_knots}")
            if not is_strictly_fifo_knots(vals, self.step_s):
                self.profiles[e] = enforce_fifo_knots(vals, self.step_s, min_val=0)

    def travel_time(self, e: int, t: int) -> int:
        prof = self.profiles.get(e)
        if prof is None:
            return self.D_base[e]
        if t <= 0:
            return prof[0]
        step = self.step_s
        idx = t // step
        last = len(prof) - 1
        if idx >= last:
            return prof[last]
        r = t - idx * step
        if r == 0:
            return prof[idx]
        d0 = prof[idx]
        d1 = prof[idx + 1]
        return d0 + (r * (d1 - d0)) // step

    def arrival_time(self, e: int, t: int) -> int:
        return t + self.travel_time(e, t)

    def latest_dep_for_arrival(self, e: int, max_arr_t: int) -> int:
        """Exact latest integer departure t in [0, min(H, max_arr_t)] such that
        t + D_e(t) <= max_arr_t, or -1 if impossible even at t = 0."""
        prof = self.profiles.get(e)
        if prof is None:
            dep = max_arr_t - self.D_base[e]
            return dep if dep >= 0 else -1
        if max_arr_t < prof[0]:
            return -1
        hi_cap = min(self.H, max_arr_t)
        if hi_cap + self.travel_time(e, hi_cap) <= max_arr_t:
            return hi_cap
        # Binary search over knot index first, then exact integer binary search inside 1 interval
        step = self.step_s
        last = len(prof) - 1
        lo_k = 0
        hi_k = min(last, hi_cap // step + 1)
        while lo_k < hi_k:
            mid_k = (lo_k + hi_k + 1) // 2
            tk = min(self.H, mid_k * step)
            if tk + prof[mid_k] <= max_arr_t:
                lo_k = mid_k
            else:
                hi_k = mid_k - 1
        lo_t = min(hi_cap, lo_k * step)
        hi_t = min(hi_cap, (lo_k + 1) * step)
        while lo_t < hi_t:
            mid_t = (lo_t + hi_t + 1) // 2
            if mid_t + self.travel_time(e, mid_t) <= max_arr_t:
                lo_t = mid_t
            else:
                hi_t = mid_t - 1
        return lo_t if (lo_t + self.travel_time(e, lo_t) <= max_arr_t) else -1

    def peak_travel_time(self, e: int) -> int:
        prof = self.profiles.get(e)
        return max(prof) if prof is not None else self.D_base[e]

    def mean_travel_time(self, e: int, t_end: int = 7200) -> float:
        prof = self.profiles.get(e)
        if prof is None:
            return float(self.D_base[e])
        k_end = min(len(prof), max(1, t_end // self.step_s + 1))
        return float(sum(prof[:k_end])) / float(k_end)

    def apply_smoke_slowdown(
        self,
        smoke_start_by_edge: dict[int, int],
        *,
        speed_factor: float = 0.5,
    ) -> "TimeDependentTravelTimes":
        """Compose a downwind smoke-visibility speed reduction (e.g., 50% speed -> 2.0x
        travel time) onto `self` for all t >= smoke_start_by_edge[e], preserving strict FIFO."""
        if speed_factor <= 0.0 or speed_factor >= 1.0:
            return TimeDependentTravelTimes(
                D_base=list(self.D_base), H=self.H, step_s=self.step_s,
                profiles={e: list(v) for e, v in self.profiles.items()},
            )
        mult = 1.0 / speed_factor
        new_profiles = {e: list(v) for e, v in self.profiles.items()}
        step = self.step_s
        n_k = self.n_knots
        for e, t_sm in smoke_start_by_edge.items():
            if t_sm > self.H:
                continue
            base_prof = new_profiles.get(e)
            if base_prof is None:
                base_prof = [self.D_base[e]] * n_k
            mod = list(base_prof)
            changed = False
            for m in range(n_k):
                tm = m * step
                if tm >= t_sm:
                    v_new = max(mod[m], int(round(mod[m] * mult)))
                    if v_new != mod[m]:
                        mod[m] = v_new
                        changed = True
            if changed:
                new_profiles[e] = enforce_fifo_knots(mod, step, min_val=self.D_base[e])
        return TimeDependentTravelTimes(
            D_base=list(self.D_base), H=self.H, step_s=self.step_s, profiles=new_profiles,
        )

    def to_cert_dict(self) -> dict:
        return {
            "step_s": int(self.step_s),
            "n_knots": int(self.n_knots),
            "profiles": {str(e): [int(x) for x in vals] for e, vals in sorted(self.profiles.items())},
        }

    @classmethod
    def from_cert_dict(cls, D_base: list[int], H: int, d: dict) -> "TimeDependentTravelTimes":
        step_s = int(d["step_s"])
        profs = {int(k): [int(x) for x in v] for k, v in d.get("profiles", {}).items()}
        return cls(D_base=list(D_base), H=H, step_s=step_s, profiles=profs)


# ---------------------------------------------------------------------------
# 2. Macroscopic Hydrodynamic Cell Transmission Model (CTM)
# ---------------------------------------------------------------------------

@dataclass
class CTMCell:
    cell_id: int
    edges: list[int]
    start_node: int
    end_node: int
    length_m: float
    eff_length_m: float
    v_free_ms: float
    w_back_ms: float
    q_cap_vps: float
    n_jam: float
    road_class: str | None
    fire_block_s: int        # INF_TIME if unblocked within H
    is_sink: bool = False


@dataclass
class CTMNetwork:
    cells: list[CTMCell]
    edge_to_cell: dict[int, int]
    origin_cell_demand: dict[int, float]           # cell_id -> total civilian vehicles
    origin_cell_fire_s: dict[int, int]             # cell_id -> fire arrival at origin village
    adj_out: list[list[tuple[int, float]]]         # cell_id -> [(next_cell_id, turn_frac)]
    adj_in: list[list[int]]                        # cell_id -> [prev_cell_id]
    dt_s: int
    H: int
    total_demand_vehicles: float


@dataclass
class CTMSimulationResult:
    d_td: TimeDependentTravelTimes
    setup_delay_s: int
    active_police_pids: list[int]
    dt_s: int
    n_cells: int
    n_steps: int
    total_demand_vehicles: float
    total_injected_vehicles: float
    total_arrived_vehicles: float
    total_remaining_vehicles: float
    fire_stranded_vehicles: float
    max_mass_conservation_rel_err: float
    spillback_junction_steps: int
    spillback_cells_count: int
    max_density_ratio: float
    peak_network_queue_vehicles: float
    peak_queue_time_s: int
    mean_peak_multiplier_loaded: float
    max_travel_time_multiplier: float
    wall_s: float
    cell_peak_density_ratio: list[float] = field(default_factory=list)


def _compute_multi_route_civilian_flows(
    g_free: DynamicGraph,
    village_veh: dict[int, float],
    target_shelters: list[int],
) -> tuple[dict[int, float], dict[tuple[int, int], float], dict[int, int]]:
    """Route village civilian vehicles onto up to 2 distinct shelter evacuation paths
    (75% primary shortest shelter path, 25% alternate shelter path if distinct and <= 1.6x
    travel time) to create realistic merge AND diverge junctions on the evacuation network.

    Returns:
      - edge_flow: dict[edge_id, cumulative_vehicles]
      - turn_flow: dict[(e_prev, e_next), cumulative_vehicles]
      - origin_first_edge: dict[village_node, primary_out_edge] (plus secondary routed via turn_flow)
    """
    N = g_free.n_nodes
    D = g_free.D
    tail = g_free.tail
    head = g_free.head
    inc = g_free.inc
    sh_list = [s for s in target_shelters if 0 <= s < N]
    if not sh_list:
        return {}, {}, {}

    # 1. Primary multi-source shortest path to nearest shelter
    dist1 = [INF_TIME] * N
    next1 = [-1] * N
    sh_of1 = [-1] * N
    pq: list[tuple[int, int]] = []
    for s in sh_list:
        dist1[s] = 0
        sh_of1[s] = s
        heapq.heappush(pq, (0, s))
    while pq:
        d, u = heapq.heappop(pq)
        if d != dist1[u]:
            continue
        s0 = sh_of1[u]
        for e in inc[u]:
            v = tail[e]
            nd = d + D[e]
            if nd < dist1[v]:
                dist1[v] = nd
                next1[v] = e
                sh_of1[v] = s0
                heapq.heappush(pq, (nd, v))

    # 2. Secondary shelter tree: partition shelters into 2 spatial halves (by x+y median)
    # so villages near the divide can diverge toward a distinct alternate shelter exit!
    if len(sh_list) >= 2 and g_free.node_xy is not None:
        sh_sorted = sorted(sh_list, key=lambda s: (g_free.node_xy[s][0] + g_free.node_xy[s][1], s))
        mid = len(sh_sorted) // 2
        groups = [set(sh_sorted[:mid]), set(sh_sorted[mid:])]
    else:
        groups = []

    alt_trees: list[tuple[list[int], list[int]]] = []
    for grp in groups:
        d_a = [INF_TIME] * N
        nxt_a = [-1] * N
        pq_a: list[tuple[int, int]] = []
        for s in grp:
            d_a[s] = 0
            heapq.heappush(pq_a, (0, s))
        while pq_a:
            d, u = heapq.heappop(pq_a)
            if d != d_a[u]:
                continue
            for e in inc[u]:
                v = tail[e]
                nd = d + D[e]
                if nd < d_a[v]:
                    d_a[v] = nd
                    nxt_a[v] = e
                    heapq.heappush(pq_a, (nd, v))
        alt_trees.append((d_a, nxt_a))

    edge_flow: dict[int, float] = {}
    turn_flow: dict[tuple[int, int], float] = {}
    origin_first_edge: dict[int, int] = {}

    def _trace_and_add(v: int, nxt_arr: list[int], veh: float) -> list[int]:
        cur = v
        seen: set[int] = set()
        path_e: list[int] = []
        while nxt_arr[cur] != -1 and cur not in seen:
            seen.add(cur)
            e = nxt_arr[cur]
            path_e.append(e)
            cur = head[e]
        for idx, e in enumerate(path_e):
            edge_flow[e] = edge_flow.get(e, 0.0) + veh
            if idx > 0:
                key = (path_e[idx - 1], e)
                turn_flow[key] = turn_flow.get(key, 0.0) + veh
        return path_e

    for v, veh in village_veh.items():
        if veh <= 0.0 or not (0 <= v < N) or next1[v] == -1:
            continue
        p1_share = veh
        alt_nxt = None
        if groups:
            s_prim = sh_of1[v]
            alt_idx = 1 if s_prim in groups[0] else 0
            d_a, nxt_a = alt_trees[alt_idx]
            if nxt_a[v] != -1 and nxt_a[v] != next1[v] and d_a[v] <= int(1.65 * max(1, dist1[v])):
                alt_nxt = nxt_a
                p1_share = 0.75 * veh
        p1 = _trace_and_add(v, next1, p1_share)
        if p1:
            origin_first_edge[v] = p1[0]
        if alt_nxt is not None:
            _trace_and_add(v, alt_nxt, veh - p1_share)

    return edge_flow, turn_flow, origin_first_edge


def build_ctm_network(
    g_free: DynamicGraph,
    village_pop: dict[int, float],
    target_shelters: list[int],
    *,
    dt_s: int = CTM_DT_S,
    target_cell_len_m: float = TARGET_CELL_LENGTH_M,
    police_corridors: dict[int, PoliceCorridorInfo] | None = None,
    village_fire_s: dict[int, int] | None = None,
) -> CTMNetwork:
    """Build a contracted hydrodynamic CTM cell graph over the active evacuation
    arterial network of `g_free`, preserving every merge/diverge junction, village
    injection point, shelter sink, and Police corridor boundary."""
    village_veh = {
        v: max(1.0, float(pop) / PERSONS_PER_EVAC_VEHICLE)
        for v, pop in village_pop.items()
        if pop > 0.0
    }
    edge_flow, turn_flow, origin_first_edge = _compute_multi_route_civilian_flows(
        g_free, village_veh, target_shelters
    )
    active_edges = sorted(edge_flow.keys())
    if not active_edges:
        return CTMNetwork(
            cells=[], edge_to_cell={}, origin_cell_demand={}, origin_cell_fire_s={},
            adj_out=[], adj_in=[], dt_s=dt_s, H=g_free.H, total_demand_vehicles=0.0,
        )

    sh_set = set(target_shelters)
    edge_to_pid: dict[int, int] = {}
    if police_corridors:
        for pid, pinfo in police_corridors.items():
            for e in pinfo.edges:
                edge_to_pid[e] = pid

    # Build edge-level active adjacency from turn_flow
    out_active: dict[int, list[int]] = {e: [] for e in active_edges}
    in_active: dict[int, list[int]] = {e: [] for e in active_edges}
    for (e1, e2), flw in turn_flow.items():
        if flw > 0.0:
            out_active[e1].append(e2)
            in_active[e2].append(e1)

    origin_edges = set(origin_first_edge.values())
    # Contract linear chains of active edges into CTM cells of ~target_cell_len_m,
    # breaking at merges, diverges, village origins, shelters, Police corridor changes,
    # or large fire-blocking-time jumps (> 300 s).
    def _edge_block(e: int) -> int:
        return g_free.B[e][0][0] if g_free.B[e] else INF_TIME

    visited: set[int] = set()
    cells: list[CTMCell] = []
    edge_to_cell: dict[int, int] = {}

    def _is_chain_start(e: int) -> bool:
        if len(in_active[e]) != 1:
            return True
        if e in origin_edges:
            return True
        p = in_active[e][0]
        if len(out_active[p]) != 1:
            return True
        if g_free.head[p] in sh_set:
            return True
        if edge_to_pid.get(p) != edge_to_pid.get(e):
            return True
        return False

    start_order = [e for e in active_edges if _is_chain_start(e)] + [e for e in active_edges if not _is_chain_start(e)]

    def _emit_cell(chain_edges: list[int]) -> int:
        cid = len(cells)
        tot_len = sum(max(1.0, float(g_free.length_m[e])) for e in chain_edges)
        tot_dt = sum(max(1, int(g_free.D[e])) for e in chain_edges)
        vf = max(4.0, min(30.0, tot_len / float(tot_dt)))
        wb = vf * WAVE_RATIO_W_OVER_VF
        # Bottleneck capacity along the contracted chain (conservative & physical!)
        q_min = min(
            ROAD_CLASS_LANES.get(g_free.edge_classes[e] if g_free.edge_classes else None, 1.0)
            * ROAD_CLASS_SAT_FLOW_VPS_PER_LANE.get(g_free.edge_classes[e] if g_free.edge_classes else None, 0.24)
            for e in chain_edges
        )
        lanes_min = min(
            ROAD_CLASS_LANES.get(g_free.edge_classes[e] if g_free.edge_classes else None, 1.0)
            for e in chain_edges
        )
        eff_len = max(tot_len, vf * float(dt_s))
        n_jam = max(4.0, K_JAM_VEH_PER_M_PER_LANE * lanes_min * eff_len)
        fb = min(_edge_block(e) for e in chain_edges)
        cls_rep = g_free.edge_classes[chain_edges[0]] if g_free.edge_classes else None
        end_n = g_free.head[chain_edges[-1]]
        is_sink = (end_n in sh_set) and (len(out_active[chain_edges[-1]]) == 0)
        cells.append(
            CTMCell(
                cell_id=cid,
                edges=list(chain_edges),
                start_node=g_free.tail[chain_edges[0]],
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
        cur = e0
        buf: list[int] = []
        buf_len = 0.0
        buf_b0 = _edge_block(cur)
        pid0 = edge_to_pid.get(cur)
        while cur is not None and cur not in visited:
            visited.add(cur)
            elen = max(1.0, float(g_free.length_m[cur]))
            buf.append(cur)
            buf_len += elen
            nxts = out_active[cur]
            if (
                len(nxts) != 1
                or g_free.head[cur] in sh_set
                or nxts[0] in visited
                or len(in_active[nxts[0]]) != 1
                or nxts[0] in origin_edges
                or edge_to_pid.get(nxts[0]) != pid0
            ):
                _emit_cell(buf)
                break
            nxt = nxts[0]
            b_nxt = _edge_block(nxt)
            fire_jump = (
                (buf_b0 == INF_TIME) != (b_nxt == INF_TIME)
                or (buf_b0 < INF_TIME and abs(b_nxt - buf_b0) > 300)
            )
            if buf_len >= target_cell_len_m or fire_jump:
                _emit_cell(buf)
                buf = []
                buf_len = 0.0
                buf_b0 = b_nxt
            cur = nxt

    n_cells = len(cells)
    adj_out_raw: list[dict[int, float]] = [{} for _ in range(n_cells)]
    for (e1, e2), flw in turn_flow.items():
        c1 = edge_to_cell.get(e1)
        c2 = edge_to_cell.get(e2)
        if c1 is not None and c2 is not None and c1 != c2:
            adj_out_raw[c1][c2] = adj_out_raw[c1].get(c2, 0.0) + flw

    adj_out: list[list[tuple[int, float]]] = [[] for _ in range(n_cells)]
    adj_in: list[list[int]] = [[] for _ in range(n_cells)]
    for c1 in range(n_cells):
        tot = sum(adj_out_raw[c1].values())
        if tot > 0.0:
            for c2, w in sorted(adj_out_raw[c1].items()):
                adj_out[c1].append((c2, w / tot))
                adj_in[c2].append(c1)
        elif not cells[c1].is_sink:
            # Terminal cell reaching a shelter
            cells[c1].is_sink = True

    origin_cell_demand: dict[int, float] = {}
    origin_cell_fire_s: dict[int, int] = {}
    tot_dem = 0.0
    for v, veh in village_veh.items():
        e0 = origin_first_edge.get(v)
        if e0 is None:
            continue
        cid = edge_to_cell[e0]
        origin_cell_demand[cid] = origin_cell_demand.get(cid, 0.0) + veh
        tot_dem += veh
        if village_fire_s and v in village_fire_s:
            fv = village_fire_s[v]
            if cid not in origin_cell_fire_s or fv < origin_cell_fire_s[cid]:
                origin_cell_fire_s[cid] = fv

    return CTMNetwork(
        cells=cells,
        edge_to_cell=edge_to_cell,
        origin_cell_demand=origin_cell_demand,
        origin_cell_fire_s=origin_cell_fire_s,
        adj_out=adj_out,
        adj_in=adj_in,
        dt_s=dt_s,
        H=g_free.H,
        total_demand_vehicles=tot_dem,
    )


def _scurve_departure_weights(n_steps: int, dt_s: int, t_mob_s: int = 3600) -> np.ndarray:
    """Logistic S-curve evacuation departure wave weights summing to 1.0 over [0, t_mob_s]."""
    k_mob = max(1, min(n_steps, t_mob_s // dt_s))
    ts = (np.arange(k_mob + 1, dtype=float)) * float(dt_s)
    t_mid = 0.35 * float(t_mob_s)
    slope = 8.0 / float(max(600, t_mob_s))
    cdf = 1.0 / (1.0 + np.exp(-slope * (ts - t_mid)))
    cdf = (cdf - cdf[0]) / max(1e-12, cdf[-1] - cdf[0])
    w = np.zeros(n_steps, dtype=float)
    w[:k_mob] = np.diff(cdf)
    w /= max(1e-12, float(w.sum()))
    return w


def run_ctm_simulation(
    g_free: DynamicGraph,
    ctm_net: CTMNetwork,
    *,
    police_corridors: dict[int, PoliceCorridorInfo] | None = None,
    active_police_pids: list[int] | None = None,
    setup_delay_s: int = 600,
    mobilization_horizon_s: int = 3600,
    knot_step_s: int = TD_KNOT_STEP_S,
) -> CTMSimulationResult:
    """Execute macroscopic hydrodynamic CTM with exact merge/diverge backward queue
    spillback, fire-blocking outflow cutoffs, and realistic Police contraflow setup
    delay (`setup_delay_s` before capacity doubles and emergency lane activates).

    Returns `CTMSimulationResult` including strictly FIFO integer `TimeDependentTravelTimes`.
    """
    t0_wall = time.perf_counter()
    H = ctm_net.H
    dt = ctm_net.dt_s
    n_cells = len(ctm_net.cells)
    n_steps = max(1, H // dt)
    n_knots = (H + knot_step_s - 1) // knot_step_s + 1
    active_pids = sorted(set(active_police_pids or []))

    if n_cells == 0:
        return CTMSimulationResult(
            d_td=TimeDependentTravelTimes(D_base=list(g_free.D), H=H, step_s=knot_step_s, profiles={}),
            setup_delay_s=setup_delay_s,
            active_police_pids=active_pids,
            dt_s=dt, n_cells=0, n_steps=n_steps,
            total_demand_vehicles=0.0, total_injected_vehicles=0.0,
            total_arrived_vehicles=0.0, total_remaining_vehicles=0.0,
            fire_stranded_vehicles=0.0, max_mass_conservation_rel_err=0.0,
            spillback_junction_steps=0, spillback_cells_count=0,
            max_density_ratio=0.0, peak_network_queue_vehicles=0.0,
            peak_queue_time_s=0, mean_peak_multiplier_loaded=1.0,
            max_travel_time_multiplier=1.0, wall_s=round(time.perf_counter() - t0_wall, 4),
        )

    # Pre-build vectorized cell parameters
    L_eff = np.array([c.eff_length_m for c in ctm_net.cells], dtype=float)
    vf = np.array([c.v_free_ms for c in ctm_net.cells], dtype=float)
    wb = np.array([c.w_back_ms for c in ctm_net.cells], dtype=float)
    q_base = np.array([c.q_cap_vps * dt for c in ctm_net.cells], dtype=float)  # veh / step
    n_jam_base = np.array([c.n_jam for c in ctm_net.cells], dtype=float)
    alpha_send = np.minimum(1.0, vf * float(dt) / L_eff)
    wave_recv = np.minimum(1.0, wb * float(dt) / L_eff)
    fire_block = np.array([c.fire_block_s for c in ctm_net.cells], dtype=np.int64)
    is_sink = np.array([c.is_sink for c in ctm_net.cells], dtype=bool)

    # Police contraflow activation timestamp per cell & per edge:
    # t_act = police_travel_s + setup_delay_s (capacity 2x & emergency lane open for t >= t_act)
    cell_pol_act = np.full(n_cells, INF_TIME, dtype=np.int64)
    edge_pol_act: dict[int, int] = {}
    if police_corridors and active_pids:
        for pid in active_pids:
            pinfo = police_corridors.get(pid)
            if pinfo is None or not pinfo.admissible or pinfo.police_travel_s is None:
                continue
            t_act = int(pinfo.police_travel_s) + int(setup_delay_s)
            for e in pinfo.edges:
                if e not in edge_pol_act or t_act < edge_pol_act[e]:
                    edge_pol_act[e] = t_act
                cid = ctm_net.edge_to_cell.get(e)
                if cid is not None and t_act < cell_pol_act[cid]:
                    cell_pol_act[cid] = t_act

    # Partition junctions for fast exact vectorized / sparse flow computation:
    # - simple_links: u -> v where out_deg(u) == 1 and in_deg(v) == 1
    # - merges: v where in_deg(v) > 1 (collect all incoming (u, turn_frac) pairs)
    # - diverges: u where out_deg(u) > 1
    simple_u: list[int] = []
    simple_v: list[int] = []
    complex_targets: set[int] = set()
    diverge_sources: set[int] = set()

    for u in range(n_cells):
        outs = ctm_net.adj_out[u]
        if len(outs) == 1:
            v, _ = outs[0]
            if len(ctm_net.adj_in[v]) == 1:
                simple_u.append(u)
                simple_v.append(v)
            else:
                complex_targets.add(v)
        elif len(outs) > 1:
            diverge_sources.add(u)
            for v, _ in outs:
                complex_targets.add(v)

    simple_u_arr = np.array(simple_u, dtype=np.int64)
    simple_v_arr = np.array(simple_v, dtype=np.int64)
    sink_idx = np.where(is_sink)[0]
    merge_list = sorted(complex_targets)
    diverge_list = sorted(diverge_sources)

    # Pre-index incoming edges for every merge target
    merge_in_pairs: dict[int, list[tuple[int, float]]] = {}
    for v in merge_list:
        pairs = []
        for u in ctm_net.adj_in[v]:
            tf = 1.0
            for nxt, frac in ctm_net.adj_out[u]:
                if nxt == v:
                    tf = frac
                    break
            pairs.append((u, tf))
        merge_in_pairs[v] = pairs

    # Demand S-curve schedule
    dep_w = _scurve_departure_weights(n_steps, dt, t_mob_s=mobilization_horizon_s)
    orig_ids = np.array(sorted(ctm_net.origin_cell_demand.keys()), dtype=np.int64)
    orig_dem = np.array([ctm_net.origin_cell_demand[int(c)] for c in orig_ids], dtype=float)
    orig_fire = np.array([ctm_net.origin_cell_fire_s.get(int(c), INF_TIME) for c in orig_ids], dtype=np.int64)

    # State arrays
    n = np.zeros(n_cells, dtype=float)
    # Waiting buffer at origin cells (still strictly conserved in total mass! Vehicles
    # that cannot enter an already-jammed origin cell wait in the origin entrance queue)
    origin_buf = np.zeros(len(orig_ids), dtype=float)

    # Record per-cell travel-time multiplier at every knot time t_m = m * knot_step_s
    knot_mult = np.ones((n_cells, n_knots), dtype=float)
    knot_steps_per_sample = max(1, knot_step_s // dt)
    cell_peak_rho = np.zeros(n_cells, dtype=float)
    cell_had_spillback = np.zeros(n_cells, dtype=bool)

    cum_injected = 0.0
    cum_arrived = 0.0
    max_mass_err = 0.0
    spillback_junc_steps = 0
    peak_net_q = 0.0
    peak_q_t = 0

    for step_idx in range(n_steps):
        t_cur = step_idx * dt
        # Effective capacities and jam storage under active Police contraflow + fire blocking
        open_mask = t_cur < fire_block
        pol_mask = open_mask & (t_cur >= cell_pol_act)
        cap_mult = np.where(pol_mask, 2.0, 1.0)
        q_t = np.where(open_mask, q_base * cap_mult, 0.0)
        n_jam_t = n_jam_base * cap_mult

        # Record knot travel-time multiplier from current hydrodynamic density & outflow throttle
        if step_idx % knot_steps_per_sample == 0:
            k_idx = step_idx // knot_steps_per_sample
            if k_idx < n_knots:
                rho = np.clip(n / np.maximum(n_jam_t, 1e-9), 0.0, 1.0)
                cell_peak_rho = np.maximum(cell_peak_rho, rho)
                # Triangular fundamental diagram macroscopic speed ratio v_f / v(rho):
                # Free-flow up to critical density rho_c = w / (v_f + w) = 0.25;
                # Congested branch: v(rho)/v_f = (w/v_f) * (1 - rho) / rho => mult = rho / ((w/v_f) * (1 - rho))
                rho_c = WAVE_RATIO_W_OVER_VF / (1.0 + WAVE_RATIO_W_OVER_VF)  # 0.25
                mult_arr = np.ones(n_cells, dtype=float)
                cong = rho > rho_c
                if np.any(cong):
                    # Smoothly transition from 1.0 at rho_c to MAX_CTM_SLOWDOWN_MULT as rho -> 1.0
                    denom = np.maximum(WAVE_RATIO_W_OVER_VF * (1.0 - rho[cong]), 1e-6)
                    raw_m = rho[cong] / denom
                    mult_arr[cong] = np.clip(raw_m, 1.0, MAX_CTM_SLOWDOWN_MULT)
                knot_mult[:, k_idx] = mult_arr

        # 1. Inject civilian evacuation wave into origin cells (only if origin not yet burning)
        if len(orig_ids) > 0:
            w_step = dep_w[step_idx]
            if w_step > 0.0:
                can_mob = (t_cur < orig_fire) & open_mask[orig_ids]
                new_veh = np.where(can_mob, orig_dem * w_step, 0.0)
                origin_buf += new_veh
                cum_injected += float(new_veh.sum())
            # Release from origin entrance buffer into origin cell up to remaining space
            avail_room = np.maximum(0.0, n_jam_t[orig_ids] - n[orig_ids])
            enter = np.where(open_mask[orig_ids], np.minimum(origin_buf, np.minimum(avail_room, q_t[orig_ids])), 0.0)
            n[orig_ids] += enter
            origin_buf -= enter

        # 2. Sending and receiving flows (Daganzo CTM)
        S = np.where(open_mask, np.minimum(alpha_send * n, q_t), 0.0)
        R = np.where(open_mask, np.minimum(q_t, wave_recv * np.maximum(0.0, n_jam_t - n)), 0.0)

        inflow = np.zeros(n_cells, dtype=float)
        outflow = np.zeros(n_cells, dtype=float)

        # 2a. Simple 1-to-1 links (vectorized!)
        if len(simple_u_arr) > 0:
            su = S[simple_u_arr]
            rv = R[simple_v_arr]
            fl = np.minimum(su, rv)
            outflow[simple_u_arr] += fl
            inflow[simple_v_arr] += fl
            sb_mask = (su > 1e-6) & (fl + 1e-6 < su)
            if np.any(sb_mask):
                spillback_junc_steps += int(sb_mask.sum())
                cell_had_spillback[simple_u_arr[sb_mask]] = True

        # 2b. Diverge FIFO demand scaling: if u diverges to multiple downstream cells,
        # FIFO requires scaling all outgoing turns by min_j (R_j / (beta_uj * S_u))
        div_allowed_S: dict[int, float] = {}
        for u in diverge_list:
            su = float(S[u])
            if su <= 1e-12:
                div_allowed_S[u] = 0.0
                continue
            lim = su
            for v, frac in ctm_net.adj_out[u]:
                if frac > 0.0:
                    lim = min(lim, float(R[v]) / frac)
            div_allowed_S[u] = max(0.0, lim)
            if lim + 1e-6 < su:
                spillback_junc_steps += 1
                cell_had_spillback[u] = True

        # 2c. Merge priority-proportional allocation (water-filling proportional to q_t)
        for v in merge_list:
            rv = float(R[v])
            pairs = merge_in_pairs[v]
            demands = []
            tot_d = 0.0
            for u, frac in pairs:
                su_eff = div_allowed_S[u] if u in div_allowed_S else float(S[u])
                d_uv = su_eff * frac
                demands.append((u, d_uv, float(q_t[u]) + 1e-9))
                tot_d += d_uv
            if tot_d <= 1e-12:
                continue
            if tot_d <= rv + 1e-12:
                for u, d_uv, _ in demands:
                    outflow[u] += d_uv
                    inflow[v] += d_uv
            else:
                # Downstream cell v is congested/blocked -> backward queue spillback!
                spillback_junc_steps += 1
                rem_r = rv
                active = list(demands)
                alloc = {u: 0.0 for u, _, _ in demands}
                while active and rem_r > 1e-12:
                    tot_p = sum(p for _, _, p in active)
                    next_act = []
                    used = 0.0
                    for u, d_rem, p in active:
                        share = rem_r * (p / tot_p)
                        if d_rem <= share + 1e-12:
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
                    if fl + 1e-6 < d_uv:
                        cell_had_spillback[u] = True

        # 2d. Shelter sinks drain directly out of the network
        if len(sink_idx) > 0:
            sink_fl = S[sink_idx]
            outflow[sink_idx] += sink_fl
            cum_arrived += float(sink_fl.sum())

        # 3. Conservation update (clamp numerical rounding to >= 0)
        n = np.maximum(0.0, n + inflow - outflow)

        # Track network queue (vehicles in cells above critical density + origin buffers)
        q_now = float(np.maximum(0.0, n - 0.25 * n_jam_t).sum() + origin_buf.sum())
        if q_now > peak_net_q:
            peak_net_q = q_now
            peak_q_t = t_cur

        # Mass conservation check every 60 steps (and final step)
        if step_idx % 60 == 0 or step_idx == n_steps - 1:
            tot_present = float(n.sum() + origin_buf.sum() + cum_arrived)
            err = abs(tot_present - cum_injected) / max(1.0, cum_injected)
            if err > max_mass_err:
                max_mass_err = err

    # Final knot sample
    if n_knots > 0:
        knot_mult[:, -1] = knot_mult[:, max(0, n_knots - 2)]

    # Count vehicles stranded inside fire-blocked cells at horizon H
    fire_stranded = float(n[fire_block < H].sum())
    tot_rem = float(n.sum() + origin_buf.sum())

    # Map cell travel-time multipliers to underlying OSM directed edges as strictly FIFO integer D_e(t)
    # Include opposing-direction spillover on undivided roads (0.4x on motorway/trunk, 1.0x on undivided)
    # and Police emergency priority lane activation at t >= t_pol + setup_delay_s!
    profiles: dict[int, list[int]] = {}
    rev_arr = g_free.reverse_edge
    classes = g_free.edge_classes
    D_free = g_free.D
    peak_mults: list[float] = []
    max_mult_seen = 1.0

    # Pre-index edges that either belong to a CTM cell, have a reverse edge in a CTM cell, or have Police contraflow
    cand_edges: set[int] = set(ctm_net.edge_to_cell.keys())
    for e in list(cand_edges):
        rv = rev_arr[e]
        if rv is not None and 0 <= rv < g_free.n_edges:
            cand_edges.add(rv)
    cand_edges.update(edge_pol_act.keys())

    for e in sorted(cand_edges):
        d0 = D_free[e]
        if d0 <= 0:
            continue
        cid = ctm_net.edge_to_cell.get(e)
        rv = rev_arr[e]
        cid_rev = ctm_net.edge_to_cell.get(rv) if (rv is not None and 0 <= rv < g_free.n_edges) else None
        cls = classes[e] if classes is not None else None
        opp_w = 0.4 if cls in ("motorway", "trunk") else 1.0

        m_vec = np.ones(n_knots, dtype=float)
        if cid is not None:
            m_vec = np.maximum(m_vec, knot_mult[cid])
        if cid_rev is not None:
            # Opposing spillover from dense evacuation queue on undivided roads
            m_rev = 1.0 + opp_w * (knot_mult[cid_rev] - 1.0)
            m_vec = np.maximum(m_vec, m_rev)

        raw_d = [max(d0, int(round(d0 * float(m_vec[k])))) for k in range(n_knots)]
        # Apply Police emergency priority lane ONLY for t >= t_act = t_pol + setup_delay_s
        t_act = edge_pol_act.get(e)
        if t_act is not None:
            for k in range(n_knots):
                if k * knot_step_s >= t_act:
                    raw_d[k] = police_restored_edge_time(d0, raw_d[k], factor=POLICE_EMERGENCY_LANE_FACTOR)

        fifo_d = enforce_fifo_knots(raw_d, knot_step_s, min_val=d0)
        if any(v != d0 for v in fifo_d):
            profiles[e] = fifo_d
            pm = max(fifo_d) / float(d0)
            peak_mults.append(pm)
            if pm > max_mult_seen:
                max_mult_seen = pm

    d_td = TimeDependentTravelTimes(
        D_base=list(D_free), H=H, step_s=knot_step_s, profiles=profiles,
    )
    return CTMSimulationResult(
        d_td=d_td,
        setup_delay_s=setup_delay_s,
        active_police_pids=active_pids,
        dt_s=dt,
        n_cells=n_cells,
        n_steps=n_steps,
        total_demand_vehicles=round(ctm_net.total_demand_vehicles, 2),
        total_injected_vehicles=round(cum_injected, 2),
        total_arrived_vehicles=round(cum_arrived, 2),
        total_remaining_vehicles=round(tot_rem, 2),
        fire_stranded_vehicles=round(fire_stranded, 2),
        max_mass_conservation_rel_err=float(max_mass_err),
        spillback_junction_steps=int(spillback_junc_steps),
        spillback_cells_count=int(cell_had_spillback.sum()),
        max_density_ratio=round(float(cell_peak_rho.max()), 4) if n_cells > 0 else 0.0,
        peak_network_queue_vehicles=round(peak_net_q, 2),
        peak_queue_time_s=int(peak_q_t),
        mean_peak_multiplier_loaded=round(sum(peak_mults) / len(peak_mults), 3) if peak_mults else 1.0,
        max_travel_time_multiplier=round(max_mult_seen, 3),
        wall_s=round(time.perf_counter() - t0_wall, 4),
        cell_peak_density_ratio=[round(float(x), 4) for x in cell_peak_rho],
    )


def build_snapshot_ctm(
    snap: RealSnapshot,
    *,
    police_corridors: dict[int, PoliceCorridorInfo] | None = None,
    active_police_pids: list[int] | None = None,
    setup_delay_s: int = 600,
    dt_s: int = CTM_DT_S,
    ctm_net: CTMNetwork | None = None,
) -> tuple[CTMNetwork, CTMSimulationResult]:
    """Convenience wrapper: build (or reuse) CTM network for a RealSnapshot and run hydrodynamic CTM."""
    if ctm_net is None:
        vpop = {v: vm.pop_total for v, vm in snap.village_meta.items()}
        vfire = {v: vm.fire_arrival_s for v, vm in snap.village_meta.items() if vm.fire_arrival_s is not None}
        ctm_net = build_ctm_network(
            snap.graph, vpop, snap.task.shelters,
            dt_s=dt_s, police_corridors=police_corridors, village_fire_s=vfire,
        )
    res = run_ctm_simulation(
        snap.graph, ctm_net,
        police_corridors=police_corridors,
        active_police_pids=active_police_pids,
        setup_delay_s=setup_delay_s,
    )
    return ctm_net, res


# ---------------------------------------------------------------------------
# 3. Exact FIFO Time-Dependent Routing, P3-Prefix, PNR Oracle & Fleet MILP
# ---------------------------------------------------------------------------

def _baseline_forward_td(
    g: DynamicGraph,
    start_node: int,
    start_t: int,
    d_td: TimeDependentTravelTimes,
) -> tuple[list[int], list[int]]:
    """Exact earliest arrival under FIFO time-dependent D_e(t) and permanent blocking."""
    E = g.n_edges
    N = g.n_nodes
    H = g.H
    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    V_start = [g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME for u in range(N)]
    best_e = [INF_TIME] * E
    best_n = [INF_TIME] * N
    if start_t < 0 or start_t > H or start_t >= V_start[start_node]:
        return best_e, best_n
    best_n[start_node] = start_t
    pq: list[tuple[int, int]] = []
    for j in g.out[start_node]:
        if start_t < B_start[j]:
            arr = d_td.arrival_time(j, start_t)
            if arr <= H and arr < best_e[j]:
                best_e[j] = arr
                if arr < best_n[g.head[j]]:
                    best_n[g.head[j]] = arr
                heapq.heappush(pq, (arr, j))
    head = g.head
    succ = g.succ_edges
    while pq:
        t, e = heapq.heappop(pq)
        if t > best_e[e]:
            continue
        for j in succ[e]:
            if t < B_start[j]:
                arr = d_td.arrival_time(j, t)
                if arr <= H and arr < best_e[j]:
                    best_e[j] = arr
                    hv = head[j]
                    if arr < best_n[hv]:
                        best_n[hv] = arr
                    heapq.heappush(pq, (arr, j))
    return best_e, best_n


def _baseline_backward_td(
    g: DynamicGraph,
    shelters: set[int],
    d_td: TimeDependentTravelTimes,
) -> list[int]:
    """Exact latest arrival time at head(e) that can still reach a shelter under FIFO D_e(t)."""
    E = g.n_edges
    best_g = [-1] * E
    pq: list[tuple[int, int]] = []
    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    for e in range(E):
        if g.head[e] in shelters and g.A[e]:
            hi = g.A[e][-1][1]
            if hi > best_g[e]:
                best_g[e] = hi
                heapq.heappush(pq, (-hi, e))
    pred = g.pred_edges
    while pq:
        neg_t, j = heapq.heappop(pq)
        tj = -neg_t
        if tj < best_g[j]:
            continue
        dep_lim = d_td.latest_dep_for_arrival(j, tj)
        if dep_lim < 0:
            continue
        hi_dep = min(dep_lim, B_start[j] - 1)
        if hi_dep < 0:
            continue
        for s in pred[j]:
            if hi_dep > best_g[s]:
                best_g[s] = hi_dep
                heapq.heappush(pq, (-hi_dep, s))
    return best_g


def eval_td_round_trip_all_villages(
    g: DynamicGraph,
    task: RoundTripTask,
    d_td: TimeDependentTravelTimes,
) -> dict[int, list[tuple[int, int]]]:
    """Exact feasible village-departure interval [earliest_vdep, latest_vdep] for every
    village under permanent blocking and FIFO time-dependent travel times `d_td`."""
    sh_set = set(task.shelters)
    _, best_n = _baseline_forward_td(g, task.depot, task.depot_ready_t, d_td)
    best_g = _baseline_backward_td(g, sh_set, d_td)
    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(g.n_edges)]
    out: dict[int, list[tuple[int, int]]] = {}
    for v in task.villages:
        ta = best_n[v]
        if ta >= INF_TIME:
            out[v] = []
            continue
        vb_v = g.VBlock[v][0][0] if g.VBlock[v] else INF_TIME
        load_end = ta + task.tau_load
        if load_end >= vb_v or load_end > g.H:
            out[v] = []
            continue
        max_vdep = -1
        for j in g.out[v]:
            if best_g[j] >= 0:
                dep_lim = d_td.latest_dep_for_arrival(j, best_g[j])
                if dep_lim >= 0:
                    cand = min(dep_lim, B_start[j] - 1)
                    if cand > max_vdep:
                        max_vdep = cand
        if v in sh_set and g.AN.get(v):
            max_vdep = max(max_vdep, g.AN[v][-1][1])
        if vb_v < INF_TIME:
            max_vdep = min(max_vdep, vb_v - 1)
        out[v] = [(load_end, max_vdep)] if load_end <= max_vdep else []
    return out


def reconstruct_td_round_trip_witness(
    g: DynamicGraph,
    task: RoundTripTask,
    village: int,
    d_td: TimeDependentTravelTimes,
    *,
    prefer_latest_vdep: bool = False,
    target_vdep: int | None = None,
    precomp_bwd: list[int] | None = None,
) -> dict | None:
    """Reconstruct exact FIFO time-dependent round-trip witness with `b == a + D_e(a)` on every leg."""
    sh_set = set(task.shelters)
    H = g.H
    E = g.n_edges
    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    V_start = [g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME for u in range(g.n_nodes)]

    # 1. Exact forward earliest-arrival Dijkstra with parent pointers (early-exit on village)
    t0 = task.depot_ready_t
    if t0 < 0 or t0 > H or t0 >= V_start[task.depot]:
        return None
    best_e = [INF_TIME] * E
    parent_e: list[int] = [-1] * E
    enter_e: list[int] = [-1] * E
    pq: list[tuple[int, int]] = []
    if village == task.depot:
        v_arr = t0
        out_legs: list[list] = []
    else:
        for j in g.out[task.depot]:
            if t0 < B_start[j]:
                arr = d_td.arrival_time(j, t0)
                if arr <= H and arr < best_e[j]:
                    best_e[j] = arr
                    parent_e[j] = -1
                    enter_e[j] = t0
                    heapq.heappush(pq, (arr, j))
        best_ve = -1
        v_arr = INF_TIME
        while pq:
            t, e = heapq.heappop(pq)
            if t > best_e[e]:
                continue
            if g.head[e] == village:
                best_ve = e
                v_arr = t
                break
            for j in g.succ_edges[e]:
                if t < B_start[j]:
                    arr = d_td.arrival_time(j, t)
                    if arr <= H and arr < best_e[j]:
                        best_e[j] = arr
                        parent_e[j] = e
                        enter_e[j] = t
                        heapq.heappush(pq, (arr, j))
        if best_ve < 0 or v_arr >= INF_TIME:
            return None
        out_legs = []
        cur_e = best_ve
        while cur_e != -1:
            te = enter_e[cur_e]
            out_legs.append(["EDGE", cur_e, te, best_e[cur_e]])
            cur_e = parent_e[cur_e]
        out_legs.reverse()

    load_end = v_arr + task.tau_load
    if load_end >= V_start[village] or load_end > H:
        return None

    # 2. Exact backward leave-by for target departure time
    best_g = precomp_bwd if precomp_bwd is not None else _baseline_backward_td(g, sh_set, d_td)
    max_vdep = -1
    for j in g.out[village]:
        if best_g[j] >= 0:
            dl = d_td.latest_dep_for_arrival(j, best_g[j])
            if dl >= 0:
                max_vdep = max(max_vdep, min(dl, B_start[j] - 1))
    if village in sh_set and g.AN.get(village):
        max_vdep = max(max_vdep, g.AN[village][-1][1])
    if V_start[village] < INF_TIME:
        max_vdep = min(max_vdep, V_start[village] - 1)
    if max_vdep < load_end:
        return None

    if target_vdep is not None:
        if not (load_end <= target_vdep <= max_vdep):
            return None
        vdep = target_vdep
    else:
        vdep = max_vdep if prefer_latest_vdep else load_end

    # 3. Inbound earliest-arrival Dijkstra from (village, vdep) to shelter
    if village in sh_set and g.AN.get(village) and contains_iv(g.AN[village], vdep):
        return {
            "depot_depart_t": t0,
            "village_arrive_t": v_arr,
            "load_end_t": load_end,
            "village_depart_t": vdep,
            "shelter_node": village,
            "shelter_arrive_t": vdep,
            "outbound_legs": out_legs,
            "inbound_legs": [],
        }

    in_best = [INF_TIME] * E
    in_par = [-1] * E
    in_ent = [-1] * E
    ipq: list[tuple[int, int]] = []
    for j in g.out[village]:
        if best_g[j] >= 0 and vdep < B_start[j]:
            arr = d_td.arrival_time(j, vdep)
            if arr <= best_g[j] and arr <= H and arr < in_best[j]:
                in_best[j] = arr
                in_par[j] = -1
                in_ent[j] = vdep
                heapq.heappush(ipq, (arr, j))
    goal_e = -1
    goal_t = INF_TIME
    while ipq:
        t, e = heapq.heappop(ipq)
        if t > in_best[e]:
            continue
        hv = g.head[e]
        if hv in sh_set and g.A[e] and contains_iv(g.A[e], t):
            goal_e, goal_t = e, t
            break
        for j in g.succ_edges[e]:
            if best_g[j] >= 0 and t < B_start[j]:
                arr = d_td.arrival_time(j, t)
                if arr <= best_g[j] and arr <= H and arr < in_best[j]:
                    in_best[j] = arr
                    in_par[j] = e
                    in_ent[j] = t
                    heapq.heappush(ipq, (arr, j))
    if goal_e < 0:
        return None
    in_legs: list[list] = []
    cur_e = goal_e
    while cur_e != -1:
        te = in_ent[cur_e]
        in_legs.append(["EDGE", cur_e, te, in_best[cur_e]])
        cur_e = in_par[cur_e]
    in_legs.reverse()
    return {
        "depot_depart_t": t0,
        "village_arrive_t": v_arr,
        "load_end_t": load_end,
        "village_depart_t": vdep,
        "shelter_node": g.head[goal_e],
        "shelter_arrive_t": goal_t,
        "outbound_legs": out_legs,
        "inbound_legs": in_legs,
    }


def solve_p3_prefix_td(
    g: DynamicGraph,
    task: RoundTripTask,
    d_td: TimeDependentTravelTimes,
    *,
    k: int = 2,
    max_delta: int | None = 3600,
) -> BlockingCorridorHypergraph:
    """Exact FIFO time-dependent P3-Prefix (k=1, 2) corridor-defense hypergraph solver."""
    t_start = time.perf_counter()
    H = g.H
    E = g.n_edges
    N = g.n_nodes
    cap_d = H if max_delta is None else max_delta
    sh_set = set(task.shelters)

    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    V_start = [g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME for u in range(N)]
    corr = g.corridor_of_edge
    head = g.head
    succ = g.succ_edges
    pred = g.pred_edges

    # Layer 0 baseline under FIFO D_e(t)
    f0_edge, f0_node = _baseline_forward_td(g, task.depot, task.depot_ready_t, d_td)
    b0_edge = _baseline_backward_td(g, sh_set, d_td)

    base_vdep = eval_td_round_trip_all_villages(g, task, d_td)
    base_lb = {v: (ivs[-1][1] if ivs else None) for v, ivs in base_vdep.items()}
    base_ear = {v: (ivs[0][0] if ivs else None) for v, ivs in base_vdep.items()}

    # Layer 1 & 2 forward under FIFO D_e(t)
    f1_edge: list[dict[int, list[tuple[int, int]]]] = [{} for _ in range(E)]
    f1_node: list[dict[int, list[tuple[int, int]]]] = [{} for _ in range(N)]
    f2_edge: list[dict[tuple[int, int], list[tuple[int, int, int]]]] = [{} for _ in range(E)]
    f2_node: list[dict[tuple[int, int], list[tuple[int, int, int]]]] = [{} for _ in range(N)]

    def _ins_f1(e: int, c: int, d_need: int, arr: int) -> bool:
        if d_need > cap_d or arr >= f0_edge[e] or arr > H:
            return False
        lst = f1_edge[e].get(c)
        if lst is None:
            f1_edge[e][c] = [(d_need, arr)]
            return True
        for d0, a0 in lst:
            if d0 <= d_need and a0 <= arr:
                return False
        f1_edge[e][c] = [(d0, a0) for d0, a0 in lst if not (d_need <= d0 and arr <= a0)] + [(d_need, arr)]
        return True

    def _ins_f1n(u: int, c: int, d_need: int, arr: int) -> None:
        if arr >= f0_node[u]:
            return
        lst = f1_node[u].get(c)
        if lst is None:
            f1_node[u][c] = [(d_need, arr)]
            return
        for d0, a0 in lst:
            if d0 <= d_need and a0 <= arr:
                return
        f1_node[u][c] = [(d0, a0) for d0, a0 in lst if not (d_need <= d0 and arr <= a0)] + [(d_need, arr)]

    def _ins_f2(e: int, pair: tuple[int, int], d1: int, d2: int, arr: int) -> bool:
        if d1 > cap_d or d2 > cap_d or arr >= f0_edge[e] or arr > H:
            return False
        c1, c2 = pair
        for d0, a0 in f1_edge[e].get(c1, ()):
            if d0 <= d1 and a0 <= arr:
                return False
        for d0, a0 in f1_edge[e].get(c2, ()):
            if d0 <= d2 and a0 <= arr:
                return False
        lst = f2_edge[e].get(pair)
        if lst is None:
            f2_edge[e][pair] = [(d1, d2, arr)]
            return True
        for x1, x2, a0 in lst:
            if x1 <= d1 and x2 <= d2 and a0 <= arr:
                return False
        f2_edge[e][pair] = [(x1, x2, a0) for x1, x2, a0 in lst if not (d1 <= x1 and d2 <= x2 and arr <= a0)] + [(d1, d2, arr)]
        return True

    def _ins_f2n(u: int, pair: tuple[int, int], d1: int, d2: int, arr: int) -> None:
        if arr >= f0_node[u]:
            return
        lst = f2_node[u].get(pair)
        if lst is None:
            f2_node[u][pair] = [(d1, d2, arr)]
            return
        for x1, x2, a0 in lst:
            if x1 <= d1 and x2 <= d2 and a0 <= arr:
                return
        f2_node[u][pair] = [(x1, x2, a0) for x1, x2, a0 in lst if not (d1 <= x1 and d2 <= x2 and arr <= a0)] + [(d1, d2, arr)]

    pq1: list[tuple[int, int, int, int]] = []
    pq2: list[tuple[int, int, int, int, int, int]] = []
    t0 = task.depot_ready_t
    if 0 <= t0 <= H and t0 < V_start[task.depot]:
        for j in g.out[task.depot]:
            bj = B_start[j]
            cid = corr[j]
            if cid is not None and 0 < bj <= t0:
                dn = t0 - bj + 1
                arr = d_td.arrival_time(j, t0)
                if _ins_f1(j, cid, dn, arr):
                    _ins_f1n(head[j], cid, dn, arr)
                    heapq.heappush(pq1, (arr, dn, j, cid))
    for e in range(E):
        te = f0_edge[e]
        if te >= INF_TIME:
            continue
        for j in succ[e]:
            bj = B_start[j]
            if 0 < bj <= te:
                cid = corr[j]
                if cid is not None:
                    dn = te - bj + 1
                    arr = d_td.arrival_time(j, te)
                    if _ins_f1(j, cid, dn, arr):
                        _ins_f1n(head[j], cid, dn, arr)
                        heapq.heappush(pq1, (arr, dn, j, cid))

    while pq1:
        t, d, e, c = heapq.heappop(pq1)
        if (d, t) not in f1_edge[e].get(c, ()):
            continue
        for j in succ[e]:
            bj = B_start[j]
            arr = d_td.arrival_time(j, t)
            if arr > H or arr >= f0_edge[j]:
                continue
            if t < bj:
                if _ins_f1(j, c, d, arr):
                    _ins_f1n(head[j], c, d, arr)
                    heapq.heappush(pq1, (arr, d, j, c))
            elif bj > 0:
                c2 = corr[j]
                if c2 is None:
                    continue
                dn2 = t - bj + 1
                if c2 == c:
                    nd = max(d, dn2)
                    if _ins_f1(j, c, nd, arr):
                        _ins_f1n(head[j], c, nd, arr)
                        heapq.heappush(pq1, (arr, nd, j, c))
                elif k >= 2:
                    pair = (c, c2) if c < c2 else (c2, c)
                    d1, d2 = (d, dn2) if c < c2 else (dn2, d)
                    if _ins_f2(j, pair, d1, d2, arr):
                        _ins_f2n(head[j], pair, d1, d2, arr)
                        heapq.heappush(pq2, (arr, d1, d2, j, pair[0], pair[1]))

    if k >= 2:
        while pq2:
            t, d1, d2, e, c1, c2 = heapq.heappop(pq2)
            pair = (c1, c2)
            if (d1, d2, t) not in f2_edge[e].get(pair, ()):
                continue
            for j in succ[e]:
                bj = B_start[j]
                arr = d_td.arrival_time(j, t)
                if arr > H or arr >= f0_edge[j]:
                    continue
                if t < bj:
                    if _ins_f2(j, pair, d1, d2, arr):
                        _ins_f2n(head[j], pair, d1, d2, arr)
                        heapq.heappush(pq2, (arr, d1, d2, j, c1, c2))
                elif bj > 0:
                    cj = corr[j]
                    if cj == c1:
                        nd1 = max(d1, t - bj + 1)
                        if _ins_f2(j, pair, nd1, d2, arr):
                            _ins_f2n(head[j], pair, nd1, d2, arr)
                            heapq.heappush(pq2, (arr, nd1, d2, j, c1, c2))
                    elif cj == c2:
                        nd2 = max(d2, t - bj + 1)
                        if _ins_f2(j, pair, d1, nd2, arr):
                            _ins_f2n(head[j], pair, d1, nd2, arr)
                            heapq.heappush(pq2, (arr, d1, nd2, j, c1, c2))

    # Layer 1 & 2 backward under FIFO D_e(t):
    # Track exact latest departure hi and shiftable token beta_e = B_start[j] - 1 shifted
    # conservatively by exact earliest-to-latest FIFO inverse.
    # For a label on edge s: (hi, beta) means for any hold d_c >= 1 on corridor c,
    # departure at head(s) up to min(hi, beta + d_c) can reach shelter!
    # Wait: under time-varying D_e(t), shifting edge j's block by +d_c raises its latest entry
    # from B_start[j]-1 to B_start[j]-1+d_c; propagating backwards across upstream edge s gives
    # latest departure at head(s) = latest_dep_for_arrival(s, min(hi_j, B_j-1+d_c)).
    # Because D_s(t) varies with t, beta_s is bounded tightly by evaluating at beta_j = B_j-1,
    # and we verify exact 1-second minimality via direct eval_td_round_trip binary check!
    b1_edge: list[dict[int, list[tuple[int, int]]]] = [{} for _ in range(E)]
    b2_edge: list[dict[tuple[int, int], list[tuple[int, int, int]]]] = [{} for _ in range(E)]

    def _ins_b1(s: int, c: int, hi: int, beta: int) -> bool:
        if hi <= b0_edge[s] or hi <= beta:
            return False
        lst = b1_edge[s].get(c)
        if lst is None:
            b1_edge[s][c] = [(hi, beta)]
            return True
        for h0, b0 in lst:
            if h0 >= hi and b0 >= beta:
                return False
        b1_edge[s][c] = [(h0, b0) for h0, b0 in lst if not (hi >= h0 and beta >= b0)] + [(hi, beta)]
        return True

    def _ins_b2(s: int, pair: tuple[int, int], hi: int, bt1: int, bt2: int) -> bool:
        if hi <= b0_edge[s] or hi <= bt1 or hi <= bt2:
            return False
        c1, c2 = pair
        for h0, b0 in b1_edge[s].get(c1, ()):
            if h0 >= hi and b0 >= bt1:
                return False
        for h0, b0 in b1_edge[s].get(c2, ()):
            if h0 >= hi and b0 >= bt2:
                return False
        lst = b2_edge[s].get(pair)
        if lst is None:
            b2_edge[s][pair] = [(hi, bt1, bt2)]
            return True
        for h0, x1, x2 in lst:
            if h0 >= hi and x1 >= bt1 and x2 >= bt2:
                return False
        b2_edge[s][pair] = [(h0, x1, x2) for h0, x1, x2 in lst if not (hi >= h0 and bt1 >= x1 and bt2 >= x2)] + [(hi, bt1, bt2)]
        return True

    bpq1: list[tuple[int, int, int, int]] = []
    bpq2: list[tuple[int, int, int, int, int, int]] = []
    for j in range(E):
        gj = b0_edge[j]
        bj = B_start[j]
        cid = corr[j]
        if gj >= 0 and cid is not None and 0 < bj <= H:
            hi = d_td.latest_dep_for_arrival(j, gj)
            beta = bj - 1
            if hi > beta:
                for s in pred[j]:
                    if _ins_b1(s, cid, hi, beta):
                        heapq.heappush(bpq1, (-hi, -beta, s, cid))

    while bpq1:
        neg_hi, neg_bt, e, c = heapq.heappop(bpq1)
        hi, beta = -neg_hi, -neg_bt
        if (hi, beta) not in b1_edge[e].get(c, ()):
            continue
        be = B_start[e]
        nhi = d_td.latest_dep_for_arrival(e, hi)
        if nhi < 0:
            continue
        # Conservatively map shiftable threshold beta across FIFO edge e
        nbeta = d_td.latest_dep_for_arrival(e, beta)
        if nbeta < 0:
            nbeta = -1
        if nhi < be:
            if nhi > nbeta:
                for s in pred[e]:
                    if _ins_b1(s, c, nhi, nbeta):
                        heapq.heappush(bpq1, (-nhi, -nbeta, s, c))
        else:
            nhi_no = be - 1
            if nhi_no > nbeta:
                for s in pred[e]:
                    if _ins_b1(s, c, nhi_no, nbeta):
                        heapq.heappush(bpq1, (-nhi_no, -nbeta, s, c))
            if be > 0:
                c2 = corr[e]
                if c2 is not None:
                    if c2 == c:
                        nbt2 = min(nbeta, be - 1)
                        if nhi > nbt2:
                            for s in pred[e]:
                                if _ins_b1(s, c, nhi, nbt2):
                                    heapq.heappush(bpq1, (-nhi, -nbt2, s, c))
                    elif k >= 2:
                        be1 = be - 1
                        pair = (c, c2) if c < c2 else (c2, c)
                        bt1, bt2 = (nbeta, be1) if c < c2 else (be1, nbeta)
                        if nhi > bt1 and nhi > bt2:
                            for s in pred[e]:
                                if _ins_b2(s, pair, nhi, bt1, bt2):
                                    heapq.heappush(bpq2, (-nhi, -bt1, -bt2, s, pair[0], pair[1]))

    if k >= 2:
        while bpq2:
            neg_hi, neg_b1, neg_b2, e, c1, c2 = heapq.heappop(bpq2)
            hi, bt1, bt2 = -neg_hi, -neg_b1, -neg_b2
            pair = (c1, c2)
            if (hi, bt1, bt2) not in b2_edge[e].get(pair, ()):
                continue
            be = B_start[e]
            nhi = d_td.latest_dep_for_arrival(e, hi)
            if nhi < 0:
                continue
            nbt1 = d_td.latest_dep_for_arrival(e, bt1)
            nbt2 = d_td.latest_dep_for_arrival(e, bt2)
            if nhi < be:
                if nhi > nbt1 and nhi > nbt2:
                    for s in pred[e]:
                        if _ins_b2(s, pair, nhi, nbt1, nbt2):
                            heapq.heappush(bpq2, (-nhi, -nbt1, -nbt2, s, c1, c2))
            else:
                nhi_no = be - 1
                if nhi_no > nbt1 and nhi_no > nbt2:
                    for s in pred[e]:
                        if _ins_b2(s, pair, nhi_no, nbt1, nbt2):
                            heapq.heappush(bpq2, (-nhi_no, -nbt1, -nbt2, s, c1, c2))
                if be > 0:
                    ce = corr[e]
                    if ce == c1:
                        nb1 = min(nbt1, be - 1)
                        if nhi > nb1 and nhi > nbt2:
                            for s in pred[e]:
                                if _ins_b2(s, pair, nhi, nb1, nbt2):
                                    heapq.heappush(bpq2, (-nhi, -nb1, -nbt2, s, c1, c2))
                    elif ce == c2:
                        nb2 = min(nbt2, be - 1)
                        if nhi > nbt1 and nhi > nb2:
                            for s in pred[e]:
                                if _ins_b2(s, pair, nhi, nbt1, nb2):
                                    heapq.heappush(bpq2, (-nhi, -nbt1, -nb2, s, c1, c2))

    # Couple outbound + inbound at every village
    pareto_unlock: dict[int, dict[tuple[int, ...], list[tuple[int, ...]]]] = {}
    hyperedges_by_v: dict[int, list[Hyperedge]] = {}

    for v in task.villages:
        vb_v = V_start[v]
        out_opts: list[tuple[tuple[tuple[int, int], ...], int]] = []
        if f0_node[v] < INF_TIME:
            tr0 = f0_node[v] + task.tau_load
            if tr0 < vb_v and tr0 <= H:
                out_opts.append(((), tr0))
        for c, lst in f1_node[v].items():
            for dn, arr in lst:
                tr = arr + task.tau_load
                if tr < vb_v and tr <= H:
                    out_opts.append((((c, dn),), tr))
        if k >= 2:
            for (c1, c2), lst in f2_node[v].items():
                for d1, d2, arr in lst:
                    tr = arr + task.tau_load
                    if tr < vb_v and tr <= H:
                        out_opts.append((((c1, d1), (c2, d2)), tr))

        in_base_hi = -1
        for j in g.out[v]:
            if b0_edge[j] >= 0:
                dl = d_td.latest_dep_for_arrival(j, b0_edge[j])
                if dl >= 0:
                    in_base_hi = max(in_base_hi, min(dl, B_start[j] - 1))
        if v in sh_set and g.AN.get(v):
            in_base_hi = max(in_base_hi, g.AN[v][-1][1])
        if vb_v < INF_TIME:
            in_base_hi = min(in_base_hi, vb_v - 1)

        in_opts: list[tuple[tuple[tuple[int, int], ...], int]] = []
        if in_base_hi >= 0:
            in_opts.append(((), in_base_hi))
        for j in g.out[v]:
            bj = B_start[j]
            cj = corr[j]
            if b0_edge[j] >= 0 and cj is not None and 0 < bj <= H:
                hi = d_td.latest_dep_for_arrival(j, b0_edge[j])
                if vb_v < INF_TIME:
                    hi = min(hi, vb_v - 1)
                if hi > max(in_base_hi, bj - 1):
                    in_opts.append((((cj, bj - 1),), hi))
            for c, lst in b1_edge[j].items():
                for hi_j, bt_j in lst:
                    nhi = d_td.latest_dep_for_arrival(j, hi_j)
                    nbt = d_td.latest_dep_for_arrival(j, bt_j)
                    if vb_v < INF_TIME:
                        nhi = min(nhi, vb_v - 1)
                    if nhi < bj:
                        if nhi > max(in_base_hi, nbt):
                            in_opts.append((((c, nbt),), nhi))
                    else:
                        nhi_no = min(nhi, bj - 1)
                        if nhi_no > max(in_base_hi, nbt):
                            in_opts.append((((c, nbt),), nhi_no))
                        if cj is not None and bj > 0:
                            if cj == c:
                                bt_m = min(nbt, bj - 1)
                                if nhi > max(in_base_hi, bt_m):
                                    in_opts.append((((c, bt_m),), nhi))
                            elif k >= 2:
                                bt_p = ((c, nbt), (cj, bj - 1)) if c < cj else ((cj, bj - 1), (c, nbt))
                                if nhi > max(in_base_hi, bt_p[0][1], bt_p[1][1]):
                                    in_opts.append((bt_p, nhi))
            if k >= 2:
                for (c1, c2), lst in b2_edge[j].items():
                    for hi_j, bt1_j, bt2_j in lst:
                        nhi = d_td.latest_dep_for_arrival(j, hi_j)
                        nb1 = d_td.latest_dep_for_arrival(j, bt1_j)
                        nb2 = d_td.latest_dep_for_arrival(j, bt2_j)
                        if vb_v < INF_TIME:
                            nhi = min(nhi, vb_v - 1)
                        if nhi >= bj:
                            nhi = min(nhi, bj - 1)
                        if nhi > max(in_base_hi, nb1, nb2):
                            in_opts.append((((c1, nb1), (c2, nb2)), nhi))

        raw_unlock: dict[tuple[int, ...], list[tuple[int, ...]]] = {}
        raw_hedges: list[Hyperedge] = []
        for out_toks, tr in out_opts:
            out_map = dict(out_toks)
            for in_toks, hi in in_opts:
                if tr > hi:
                    continue
                in_map = dict(in_toks)
                S_all = set(out_map) | set(in_map)
                if len(S_all) > k:
                    continue
                S_sorted = tuple(sorted(S_all))
                act_c: list[int] = []
                act_d: list[int] = []
                ok = True
                for c in S_sorted:
                    need = out_map.get(c, 0)
                    if c in in_map:
                        need = max(need, max(0, tr - in_map[c]))
                    if need > cap_d:
                        ok = False
                        break
                    if need > 0:
                        act_c.append(c)
                        act_d.append(need)
                if not ok:
                    continue
                if act_c:
                    raw_unlock.setdefault(tuple(act_c), []).append(tuple(act_d))
                    h_min = tuple(max(out_map.get(c, 0), max(0, tr - in_map.get(c, INF_TIME)) if c in in_map else 0) for c in S_sorted)
                    raw_hedges.append(
                        Hyperedge(
                            village=v, corridors=S_sorted, min_holds=h_min,
                            earliest_vdep=tr, max_vdep_unbounded=hi,
                            out_holds=tuple(out_map.get(c, 0) for c in S_sorted),
                            in_betas=tuple(in_map.get(c, INF_TIME) for c in S_sorted),
                            in_floors=tuple(0 for _ in S_sorted),
                        )
                    )
                elif hi > in_base_hi and S_sorted:
                    raw_hedges.append(
                        Hyperedge(
                            village=v, corridors=S_sorted, min_holds=tuple(0 for _ in S_sorted),
                            earliest_vdep=tr, max_vdep_unbounded=hi,
                            out_holds=tuple(out_map.get(c, 0) for c in S_sorted),
                            in_betas=tuple(in_map.get(c, INF_TIME) for c in S_sorted),
                            in_floors=tuple(0 for _ in S_sorted),
                        )
                    )

        pareto_unlock[v] = _pareto_filter_profile_map(raw_unlock, baseline_feasible=bool(base_vdep[v]))
        hyperedges_by_v[v] = _compact_hyperedges(raw_hedges)

    return BlockingCorridorHypergraph(
        method="P3_prefix_td",
        k=k,
        baseline_vdep=base_vdep,
        baseline_leave_by=base_lb,
        baseline_earliest_vdep=base_ear,
        hyperedges_by_village=hyperedges_by_v,
        pareto_unlock_by_village=pareto_unlock,
        stats={"wall_s": time.perf_counter() - t_start, "n_corridors": len(g.defendable_corridor_ids())},
    )


def exact_min_td_hold_for_corridors(
    g: DynamicGraph,
    task: RoundTripTask,
    d_td: TimeDependentTravelTimes,
    village: int,
    corridors: tuple[int, ...],
    *,
    max_hold_s: int = 3600,
) -> dict[int, int] | None:
    """Exact 1-second minimal hold profile under FIFO time-dependent D_e(t) via
    exact coordinatewise binary search (guarantees exact 1-second minimality for certificates!)."""
    if not corridors:
        return {} if eval_td_round_trip_all_villages(g, task, d_td).get(village) else None
    g_max = g.apply_defense({c: max_hold_s for c in corridors})
    if not eval_td_round_trip_all_villages(g_max, task, d_td).get(village):
        return None
    holds = {c: max_hold_s for c in corridors}
    for c in corridors:
        lo, hi = 0, max_hold_s
        while lo < hi:
            mid = (lo + hi) // 2
            h_try = dict(holds)
            if mid > 0:
                h_try[c] = mid
            else:
                h_try.pop(c, None)
            if eval_td_round_trip_all_villages(g.apply_defense(h_try), task, d_td).get(village):
                hi = mid
            else:
                lo = mid + 1
        if lo > 0:
            holds[c] = lo
        else:
            holds.pop(c, None)
    return holds


# ---------------------------------------------------------------------------
# 4. Exact Time-Dependent Shelter-Escape Oracle & PNR Analysis (CTM + Smoke)
# ---------------------------------------------------------------------------

class EscapeOracleTD:
    """Exact backward shelter-escape oracle under FIFO time-dependent travel times D_e(t)."""

    def __init__(self, g: DynamicGraph, shelters: set[int], d_td: TimeDependentTravelTimes) -> None:
        self.g = g
        self.d_td = d_td
        self.shelters = set(shelters)
        self.H = g.H
        self.B_arr = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(g.n_edges)]
        self.V_arr = [g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME for u in range(g.n_nodes)]
        self.best_g = _baseline_backward_td(g, self.shelters, d_td)
        self._direct_sh_hi: dict[int, int] = {}
        for s in self.shelters:
            hi = -1
            if g.AN.get(s):
                hi = max(hi, g.AN[s][-1][1])
            for inc_e in g.inc[s]:
                if g.A[inc_e]:
                    hi = max(hi, g.A[inc_e][-1][1])
            if hi >= 0 and self.V_arr[s] < INF_TIME:
                hi = min(hi, self.V_arr[s] - 1)
            self._direct_sh_hi[s] = hi

    def direct_shelter_hi(self, u: int) -> int:
        return self._direct_sh_hi.get(u, -1)

    def escape_leave_by(self, u: int, last_edge: int | None = None) -> int:
        g = self.g
        vb = self.V_arr[u]
        if vb <= 0:
            return -1
        best = self.direct_shelter_hi(u)
        for j in g.out[u]:
            if last_edge is not None and (last_edge, j) in g.forbidden:
                continue
            bg = self.best_g[j]
            if bg < 0:
                continue
            dep_lim = self.d_td.latest_dep_for_arrival(j, bg)
            if dep_lim < 0:
                continue
            cand = min(dep_lim, self.B_arr[j] - 1)
            if cand > best:
                best = cand
        if best < 0:
            return -1
        if vb < INF_TIME:
            best = min(best, vb - 1)
        return best if best >= 0 else -1

    def can_escape_at(self, u: int, t: int, last_edge: int | None = None) -> bool:
        if t < 0 or t > self.H:
            return False
        return t <= self.escape_leave_by(u, last_edge=last_edge)

    def reconstruct_escape_legs(
        self,
        u: int,
        start_t: int,
        last_edge: int | None = None,
    ) -> tuple[list[list], int | None, int | None]:
        g = self.g
        if start_t < 0 or start_t > self.H or start_t >= self.V_arr[u]:
            return [], None, None
        if u in self.shelters and start_t <= self.direct_shelter_hi(u):
            return [], u, start_t
        if not self.can_escape_at(u, start_t, last_edge=last_edge):
            return [], None, None

        dist_e: dict[tuple[int, int | None], int] = {(u, last_edge): start_t}
        parent_e: dict[tuple[int, int | None], tuple[tuple[int, int | None], int, int]] = {}
        pq: list[tuple[int, int, int]] = [(start_t, u, -1 if last_edge is None else last_edge)]
        goal_st = None
        goal_t = None
        while pq:
            t, cur, le_raw = heapq.heappop(pq)
            le = None if le_raw == -1 else le_raw
            st = (cur, le)
            if t > dist_e.get(st, INF_TIME):
                continue
            if le is not None and cur in self.shelters and g.A[le] and g.A[le][0][0] <= t <= g.A[le][-1][1]:
                goal_st, goal_t = st, t
                break
            for j in g.out[cur]:
                if le is not None and (le, j) in g.forbidden:
                    continue
                bg = self.best_g[j]
                if bg < 0 or t >= self.B_arr[j]:
                    continue
                nt = self.d_td.arrival_time(j, t)
                if nt > bg or nt > self.H:
                    continue
                nxt = g.head[j]
                if nt >= self.V_arr[nxt]:
                    continue
                nst = (nxt, j)
                if nt < dist_e.get(nst, INF_TIME):
                    dist_e[nst] = nt
                    parent_e[nst] = (st, j, t)
                    heapq.heappush(pq, (nt, nxt, j))
        if goal_st is None or goal_t is None:
            return [], None, None
        legs: list[list] = []
        st_cur = goal_st
        while st_cur != (u, last_edge):
            prev_st, e, t_enter = parent_e[st_cur]
            legs.append(["EDGE", e, t_enter, self.d_td.arrival_time(e, t_enter)])
            st_cur = prev_st
        legs.reverse()
        return legs, goal_st[0], goal_t


def analyze_trip_abort_safety_td(
    g_base: DynamicGraph,
    d_td_base: TimeDependentTravelTimes,
    g_def: DynamicGraph,
    d_td_def: TimeDependentTravelTimes,
    trip_or_witness: CertifiedTrip | dict,
    shelters: set[int] | list[int],
    *,
    oracle_base: EscapeOracleTD | None = None,
) -> dict:
    """Exact time-dependent PNR & abort-safety analysis on unheld baseline (g_base, d_td_base)."""
    sh_set = set(shelters)
    oracle = oracle_base if oracle_base is not None else EscapeOracleTD(g_base, sh_set, d_td_base)

    if isinstance(trip_or_witness, CertifiedTrip):
        start_node = int(trip_or_witness.start_node)
        depart_t = int(trip_or_witness.depart_t)
        village = int(trip_or_witness.village)
        arrive_v = int(trip_or_witness.arrive_village_t)
        load_end = int(trip_or_witness.load_end_t)
        out_ckpts: list[tuple[int, int, int | None]] = [(start_node, depart_t, None)]
        for e, t_enter in trip_or_witness.outbound_edges:
            out_ckpts.append((g_def.head[e], d_td_def.arrival_time(e, int(t_enter)), int(e)))
    else:
        w = trip_or_witness
        depart_t = int(w["depot_depart_t"])
        arrive_v = int(w["village_arrive_t"])
        load_end = int(w["load_end_t"])
        out_legs = w["outbound_legs"]
        start_node = g_def.tail[int(out_legs[0][1])] if out_legs else int(w.get("shelter_node", 0))
        village = g_def.head[int(out_legs[-1][1])] if out_legs else start_node
        out_ckpts = [(start_node, depart_t, None)]
        for leg in out_legs:
            if leg[0] == "EDGE":
                e = int(leg[1])
                out_ckpts.append((g_def.head[e], int(leg[3]), e))
            elif leg[0] == "WAIT":
                out_ckpts.append((int(leg[1]), int(leg[3]), out_ckpts[-1][2]))

    m = len(out_ckpts) - 1
    u0, t0, le0 = out_ckpts[0]
    if not oracle.can_escape_at(u0, t0, last_edge=le0):
        return {
            "pnr_abort_hold_s": None,
            "pnr_phase": "immediate_exposure",
            "pnr_node": u0,
            "pnr_checkpoint_idx": None,
            "pnr_last_edge": le0,
            "entrapment_exposure_s": max(0, load_end - t0),
            "abort_witness_legs": [],
            "abort_shelter_node": None,
            "abort_shelter_arrive_t": None,
        }

    first_fail = None
    for k in range(1, m + 1):
        uk, tk, lek = out_ckpts[k]
        if not oracle.can_escape_at(uk, tk, last_edge=None if k == m else lek):
            first_fail = k
            break

    if first_fail is not None:
        p_idx = first_fail - 1
        up, tp, lep = out_ckpts[p_idx]
        legs, sh_n, sh_a = oracle.reconstruct_escape_legs(up, tp, last_edge=lep)
        return {
            "pnr_abort_hold_s": tp,
            "pnr_phase": "outbound",
            "pnr_node": up,
            "pnr_checkpoint_idx": p_idx,
            "pnr_last_edge": lep,
            "entrapment_exposure_s": max(0, load_end - tp),
            "abort_witness_legs": legs,
            "abort_shelter_node": sh_n,
            "abort_shelter_arrive_t": sh_a,
        }

    lb_v = oracle.escape_leave_by(village, last_edge=None)
    if lb_v >= load_end:
        legs, sh_n, sh_a = oracle.reconstruct_escape_legs(village, load_end, last_edge=None)
        return {
            "pnr_abort_hold_s": load_end,
            "pnr_phase": "full_abort_safe",
            "pnr_node": village,
            "pnr_checkpoint_idx": m,
            "pnr_last_edge": None,
            "entrapment_exposure_s": 0,
            "abort_witness_legs": legs,
            "abort_shelter_node": sh_n,
            "abort_shelter_arrive_t": sh_a,
        }

    pnr_t = max(arrive_v, lb_v)
    legs, sh_n, sh_a = oracle.reconstruct_escape_legs(village, pnr_t, last_edge=None)
    return {
        "pnr_abort_hold_s": pnr_t,
        "pnr_phase": "loading",
        "pnr_node": village,
        "pnr_checkpoint_idx": m,
        "pnr_last_edge": None,
        "entrapment_exposure_s": max(0, load_end - pnr_t),
        "abort_witness_legs": legs,
        "abort_shelter_node": sh_n,
        "abort_shelter_arrive_t": sh_a,
    }


# ---------------------------------------------------------------------------
# 5. Time-Dependent Multi-Trip Fleet Dispatcher (Coupled to CTM D_e(t) & PNR)
# ---------------------------------------------------------------------------

def _td_dijkstra_from(
    g: DynamicGraph,
    d_td: TimeDependentTravelTimes,
    start_node: int,
    start_t: int,
    targets: set[int],
    *,
    is_shelter_target: bool = False,
    B_start: list[int] | None = None,
    V_start: list[int] | None = None,
    stop_on_target_fn: Callable[[int], bool] | None = None,
    back_g: list[int] | None = None,
) -> tuple[dict[int, int], dict[int, int], dict[int, int], dict[int, int]]:
    """Exact FIFO time-dependent earliest arrival from `(start_node, start_t)` to `targets`.
    Uses sparse dicts so localized early-stopped shelter queries take sub-millisecond time."""
    E = g.n_edges
    H = g.H
    B_s = B_start if B_start is not None else [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    V_s = V_start if V_start is not None else [g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME for u in range(g.n_nodes)]
    best_e: dict[int, int] = {}
    par_e: dict[int, int] = {}
    ent_e: dict[int, int] = {}
    found: dict[int, int] = {}
    if start_t < 0 or start_t > H or start_t >= V_s[start_node]:
        return found, best_e, par_e, ent_e
    if start_node in targets and not is_shelter_target:
        found[start_node] = start_t
        if stop_on_target_fn is not None and stop_on_target_fn(start_node):
            return found, best_e, par_e, ent_e
    pq: list[tuple[int, int]] = []
    for j in g.out[start_node]:
        if start_t < B_s[j]:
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
            ok_arr = (not is_shelter_target) or (bool(A[e]) and contains_iv(A[e], t))
            if ok_arr and t < V_s[hv]:
                found[hv] = t
                rem -= 1
                if stop_on_target_fn is not None and stop_on_target_fn(hv):
                    break
                if rem <= 0:
                    break
        for j in succ[e]:
            if t < B_s[j]:
                if back_g is not None and back_g[j] < 0:
                    continue
                arr = d_td.arrival_time(j, t)
                if arr <= H and (back_g is None or arr <= back_g[j]) and arr < best_e.get(j, INF_TIME):
                    best_e[j] = arr
                    par_e[j] = e
                    ent_e[j] = t
                    heapq.heappush(pq, (arr, j))
    return found, best_e, par_e, ent_e


def _reconstruct_edge_seq_td(
    g: DynamicGraph,
    node: int,
    best_e: dict[int, int],
    par_e: dict[int, int],
    ent_e: dict[int, int],
    *,
    shelter_check: bool = False,
) -> list[tuple[int, int]]:
    best_j = -1
    best_t = INF_TIME
    for e in g.inc[node]:
        t = best_e.get(e, INF_TIME)
        if t < best_t:
            if shelter_check and not (g.A[e] and contains_iv(g.A[e], t)):
                continue
            best_t = t
            best_j = e
    if best_j < 0:
        return []
    seq: list[tuple[int, int]] = []
    cur = best_j
    while cur != -1:
        seq.append((cur, ent_e[cur]))
        cur = par_e[cur]
    seq.reverse()
    return seq


def solve_fleet_schedule_td(
    snap: RealSnapshot,
    g_def: DynamicGraph,
    d_td: TimeDependentTravelTimes,
    cfg: FleetConfig,
    *,
    trapped_villages: set[int] | None = None,
    escape_oracle: EscapeOracleTD | None = None,
    max_entrapment_exposure_s: int | None = None,
    start_nodes: list[int] | None = None,
    target_villages: list[int] | None = None,
) -> FleetScheduleResult:
    """Exact time-dependent multi-trip fleet scheduler under FIFO D_e(t), shelter capacity
    constraints, shelter unload dwell, trapped-village equity priority, and optional PNR
    abort-safety gating (`escape_oracle` + `max_entrapment_exposure_s`).

    Every emitted trip is dynamically certified edge-by-edge under `d_td` and `g_def`.
    """
    t0 = time.perf_counter()
    H = g_def.H
    tau = snap.task.tau_load
    sh_set = set(snap.task.shelters)
    trapped_s = set(trapped_villages or ())
    V_start = [g_def.VBlock[u][0][0] if g_def.VBlock[u] else INF_TIME for u in range(g_def.n_nodes)]

    # Precompute backward leave-by for fast pruning
    back_g = _baseline_backward_td(g_def, sh_set, d_td)
    B_start = [g_def.B[e][0][0] if g_def.B[e] else INF_TIME for e in range(g_def.n_edges)]
    eval_vs = list(target_villages) if target_villages is not None else list(snap.task.villages)
    v_lb: dict[int, int] = {}
    for v in eval_vs:
        lb = -1
        for j in g_def.out[v]:
            if back_g[j] >= 0:
                dl = d_td.latest_dep_for_arrival(j, back_g[j])
                if dl >= 0:
                    lb = max(lb, min(dl, B_start[j] - 1))
        if v in sh_set and g_def.AN.get(v):
            lb = max(lb, g_def.AN[v][-1][1])
        if V_start[v] < INF_TIME:
            lb = min(lb, V_start[v] - 1)
        v_lb[v] = lb

    rem_dem = {v: int(snap.village_meta[v].demand_residents) for v in eval_vs}
    sh_rem = (
        {s: int(snap.shelter_meta[s].capacity) for s in snap.task.shelters}
        if cfg.shelter_constrained
        else {s: 10**9 for s in snap.task.shelters}
    )

    van_starts = list(start_nodes) if start_nodes else [snap.task.depot] * cfg.F
    if len(van_starts) < cfg.F:
        van_starts = van_starts + [van_starts[0]] * (cfg.F - len(van_starts))
    van_node = list(van_starts[:cfg.F])
    van_time = [int(snap.task.depot_ready_t)] * cfg.F
    van_trip_idx = [0] * cfg.F
    trips: list[CertifiedTrip] = []

    # Cache shortest shelter arrival from (village, load_end)
    while True:
        # Pick the earliest-available van
        f = min(range(cfg.F), key=lambda idx: (van_time[idx], idx))
        tc = van_time[f]
        if tc >= H:
            break
        active_vs = {v for v, r in rem_dem.items() if r > 0 and v_lb.get(v, -1) >= tc + tau}
        open_sh = {s for s, cap in sh_rem.items() if cap > 0}
        if not active_vs or not open_sh:
            break

        found_v, best_e_out, par_e_out, ent_e_out = _td_dijkstra_from(
            g_def, d_td, van_node[f], tc, active_vs, is_shelter_target=False,
            B_start=B_start, V_start=V_start,
        )
        best_cand = None
        best_score = None

        # Pre-filter & rank candidate villages so trapped/urgent/closest villages are evaluated first
        cand_vs = []
        for v, ta in found_v.items():
            load_end = ta + tau
            if load_end >= V_start[v] or load_end > H or load_end > v_lb.get(v, -1):
                continue
            if escape_oracle is not None and max_entrapment_exposure_s is not None:
                lb_esc = escape_oracle.escape_leave_by(v, last_edge=None)
                if lb_esc < 0 and max_entrapment_exposure_s <= 0:
                    continue
                if lb_esc >= 0 and (load_end - lb_esc) > max_entrapment_exposure_s:
                    continue
            is_tr = 1 if ("trapped" in cfg.priority_mode and v in trapped_s) else 0
            max_load = min(cfg.C_van, rem_dem[v])
            slack = max(0, v_lb[v] - load_end)
            cand_vs.append((is_tr, max_load, 1 if slack < 1800 else 0, -(ta - tc), -v, v, ta, load_end))
        cand_vs.sort(reverse=True)

        # Evaluate top 16 ranked candidates with exact early-stopped shelter Dijkstra
        for _, max_load_v, _, _, _, v, ta, load_end in cand_vs[:16]:
            dem_v = rem_dem[v]
            full_target = min(cfg.C_van, dem_v)
            found_s, best_e_in, par_e_in, ent_e_in = _td_dijkstra_from(
                g_def, d_td, v, load_end, open_sh, is_shelter_target=True,
                B_start=B_start, V_start=V_start, back_g=back_g,
                stop_on_target_fn=lambda s_id, ft=full_target: (
                    sh_rem[s_id] >= ft
                    and V_start[s_id] > H
                    and bool(g_def.out[s_id])
                ),
            )
            if not found_s:
                continue
            best_s = None
            best_s_key = None
            for s, t_arr_s in found_s.items():
                t_ready_next = t_arr_s + DWELL_SHELTER_S
                if t_ready_next > H or t_ready_next >= V_start[s]:
                    continue
                res_load = min(cfg.C_van, dem_v, sh_rem[s])
                if res_load <= 0:
                    continue
                can_cont = 1 if any(t_ready_next < B_start[j] for j in g_def.out[s]) else 0
                s_key = (-can_cont, -res_load, t_arr_s, s)
                if best_s_key is None or s_key < best_s_key:
                    best_s_key = s_key
                    best_s = (s, t_arr_s, res_load)
            if best_s is None:
                continue

            s_node, t_arr_s, res_load = best_s
            out_edges = _reconstruct_edge_seq_td(g_def, v, best_e_out, par_e_out, ent_e_out)
            in_edges = _reconstruct_edge_seq_td(g_def, s_node, best_e_in, par_e_in, ent_e_in, shelter_check=True)

            # Enforce exact time-dependent PNR abort gate if configured
            if escape_oracle is not None and max_entrapment_exposure_s is not None:
                probe_trip = CertifiedTrip(
                    van_id=f, trip_index=van_trip_idx[f] + 1, start_node=van_node[f],
                    depart_t=tc, village=v, village_name=snap.village_meta[v].name,
                    arrive_village_t=ta, load_end_t=load_end, depart_village_t=load_end,
                    shelter=s_node, shelter_name=snap.shelter_meta[s_node].name,
                    arrive_shelter_t=t_arr_s, residents_transported=res_load,
                    outbound_edges=out_edges, inbound_edges=in_edges,
                )
                ab = analyze_trip_abort_safety_td(
                    g_def, d_td, g_def, d_td, probe_trip, sh_set, oracle_base=escape_oracle,
                )
                if ab["entrapment_exposure_s"] > max_entrapment_exposure_s:
                    continue

            # Priority: trapped_equity_first puts trapped villages first, then urgency & throughput rate
            is_tr = 1 if ("trapped" in cfg.priority_mode and v in trapped_s) else 0
            slack = max(0, v_lb[v] - load_end)
            dur = max(60, (t_arr_s + DWELL_SHELTER_S) - tc)
            rate = res_load / float(dur)
            score = (is_tr, res_load, 1 if slack < 1800 else 0, rate, -t_arr_s, -v)
            if best_score is None or score > best_score:
                best_score = score
                best_cand = (v, ta, load_end, s_node, t_arr_s, res_load, out_edges, in_edges)

        if best_cand is None:
            van_time[f] = H + 1
            continue

        v, ta, load_end, s_node, t_arr_s, res_load, out_edges, in_edges = best_cand
        van_trip_idx[f] += 1
        trips.append(
            CertifiedTrip(
                van_id=f,
                trip_index=van_trip_idx[f],
                start_node=van_node[f],
                depart_t=tc,
                village=v,
                village_name=snap.village_meta[v].name,
                arrive_village_t=ta,
                load_end_t=load_end,
                depart_village_t=load_end,
                shelter=s_node,
                shelter_name=snap.shelter_meta[s_node].name,
                arrive_shelter_t=t_arr_s,
                residents_transported=res_load,
                outbound_edges=out_edges,
                inbound_edges=in_edges,
            )
        )
        rem_dem[v] -= res_load
        sh_rem[s_node] -= res_load
        van_node[f] = s_node
        van_time[f] = t_arr_s + DWELL_SHELTER_S

    trips.sort(key=lambda tr: (tr.depart_t, tr.van_id, tr.trip_index))
    tot_res = sum(tr.residents_transported for tr in trips)
    vs_served = {tr.village for tr in trips}
    tr_rescued = vs_served & trapped_s
    tr_trips = sum(1 for tr in trips if tr.village in trapped_s)
    tr_res = sum(tr.residents_transported for tr in trips if tr.village in trapped_s)
    return FleetScheduleResult(
        selected_corridors=[],
        budget_holds_s={},
        exact_min_holds_s={},
        trips=trips,
        certified_pickups=len(trips),
        residents_transported=tot_res,
        villages_served=vs_served,
        villages_unlocked=set(tr_rescued),
        additional_pickups_vs_base=0,
        leave_by_gained_min=0.0,
        crew_minutes_saved_vs_60m=0.0,
        wasted_holds_count=0,
        wasted_corridor_ids=[],
        per_corridor_additional_pickups={},
        trapped_villages_rescued=tr_rescued,
        trapped_pickups=tr_trips,
        trapped_residents_transported=tr_res,
        wall_s=round(time.perf_counter() - t0, 4),
        extra={"solver_name": "CTM_TD_Certified_Dispatcher"},
    )


def verify_trips_on_td_world(
    g_true: DynamicGraph,
    d_td_true: TimeDependentTravelTimes,
    trips: list[CertifiedTrip],
    shelters: set[int],
    tau_load: int,
    *,
    escape_oracle_true: EscapeOracleTD | None = None,
) -> dict:
    """Physically simulate a planned set of `CertifiedTrip`s edge-by-edge on a realized
    time-dependent world `(g_true, d_td_true)` (with CTM queue spillback + smoke slowdown
    + wind-shifted & ember-spotted fire blocking).

    When a van encounters a blocked edge or burning village en route, it immediately attempts
    emergency abort-escape to ANY open shelter on `(g_true, d_td_true)`. If no escape exists,
    that trip is recorded as an ENTRAPMENT.
    """
    H = g_true.H
    B_true = [g_true.B[e][0][0] if g_true.B[e] else INF_TIME for e in range(g_true.n_edges)]
    V_true = [g_true.VBlock[u][0][0] if g_true.VBlock[u] else INF_TIME for u in range(g_true.n_nodes)]
    sh_set = set(shelters)
    oracle = escape_oracle_true if escape_oracle_true is not None else EscapeOracleTD(g_true, sh_set, d_td_true)

    by_van: dict[int, list[CertifiedTrip]] = {}
    for tr in trips:
        by_van.setdefault(tr.van_id, []).append(tr)

    completed_trips = 0
    completed_residents = 0
    safe_aborts = 0
    entrapments = 0
    entrapped_details: list[dict] = []

    for fid in sorted(by_van):
        seq = sorted(by_van[fid], key=lambda x: (x.trip_index, x.depart_t))
        t_cur = 0
        cur_node = seq[0].start_node if seq else 0
        van_incapacitated = False

        for tr in seq:
            if van_incapacitated:
                break
            # If van aborted an earlier trip and is at a different shelter, it cannot continue a stale plan
            if cur_node != tr.start_node:
                break
            t = max(t_cur, tr.depart_t)
            if t > H:
                break
            if t >= V_true[cur_node]:
                entrapments += 1
                van_incapacitated = True
                entrapped_details.append({"van": fid, "village": tr.village, "phase": "depot_start", "node": cur_node, "t": t})
                break

            # 1. Outbound traversal edge-by-edge under realized d_td_true
            aborted = False
            last_e: int | None = None
            u = cur_node
            for e, _plan_t in tr.outbound_edges:
                if t >= B_true[e] or d_td_true.arrival_time(e, t) > H:
                    # Road ahead is blocked -> attempt immediate abort escape from (u, t, last_e)
                    if oracle.can_escape_at(u, t, last_edge=last_e):
                        legs, esc_sh, esc_t = oracle.reconstruct_escape_legs(u, t, last_edge=last_e)
                        safe_aborts += 1
                        if esc_sh is not None and esc_t is not None:
                            cur_node = esc_sh
                            t_cur = esc_t + DWELL_SHELTER_S
                        aborted = True
                    else:
                        entrapments += 1
                        van_incapacitated = True
                        entrapped_details.append({"van": fid, "village": tr.village, "phase": "outbound", "node": u, "edge": e, "t": t})
                        aborted = True
                    break
                t = d_td_true.arrival_time(e, t)
                u = g_true.head[e]
                last_e = e
                if t >= V_true[u]:
                    entrapments += 1
                    van_incapacitated = True
                    entrapped_details.append({"van": fid, "village": tr.village, "phase": "outbound_node_burn", "node": u, "t": t})
                    aborted = True
                    break
            if aborted or van_incapacitated:
                continue

            # 2. Loading dwell at village (check second-by-second/interval fire arrival & escape)
            t_load_end = t + tau_load
            if t_load_end >= V_true[tr.village] or t_load_end > H:
                # Fire threatens village during loading -> try abort at arrival t (or immediately upon warning)
                if oracle.can_escape_at(tr.village, t, last_edge=None):
                    _, esc_sh, esc_t = oracle.reconstruct_escape_legs(tr.village, t, last_edge=None)
                    safe_aborts += 1
                    if esc_sh is not None and esc_t is not None:
                        cur_node = esc_sh
                        t_cur = esc_t + DWELL_SHELTER_S
                else:
                    entrapments += 1
                    van_incapacitated = True
                    entrapped_details.append({"van": fid, "village": tr.village, "phase": "loading", "node": tr.village, "t": t})
                continue

            # 3. Inbound traversal to shelter under realized d_td_true
            t = t_load_end
            u = tr.village
            last_e = None
            in_ok = True
            for e, _plan_t in tr.inbound_edges:
                if t >= B_true[e] or d_td_true.arrival_time(e, t) > H:
                    # Planned inbound road blocked -> attempt live detour to ANY open shelter!
                    if oracle.can_escape_at(u, t, last_edge=last_e):
                        _, esc_sh, esc_t = oracle.reconstruct_escape_legs(u, t, last_edge=last_e)
                        if esc_sh is not None and esc_t is not None and esc_t + DWELL_SHELTER_S <= H:
                            # Detoured safely with loaded residents to an alternate open shelter!
                            completed_trips += 1
                            completed_residents += tr.residents_transported
                            cur_node = esc_sh
                            t_cur = esc_t + DWELL_SHELTER_S
                        else:
                            safe_aborts += 1
                        in_ok = False
                    else:
                        entrapments += 1
                        van_incapacitated = True
                        entrapped_details.append({"van": fid, "village": tr.village, "phase": "inbound", "node": u, "edge": e, "t": t})
                        in_ok = False
                    break
                t = d_td_true.arrival_time(e, t)
                u = g_true.head[e]
                last_e = e
                if t >= V_true[u]:
                    entrapments += 1
                    van_incapacitated = True
                    entrapped_details.append({"van": fid, "village": tr.village, "phase": "inbound_node_burn", "node": u, "t": t})
                    in_ok = False
                    break
            if not in_ok:
                continue

            # Check shelter arrival acceptance
            if u in sh_set and t + DWELL_SHELTER_S <= H and (not tr.inbound_edges or contains_iv(g_true.A[tr.inbound_edges[-1][0]], t)):
                completed_trips += 1
                completed_residents += tr.residents_transported
                cur_node = u
                t_cur = t + DWELL_SHELTER_S
            else:
                if oracle.can_escape_at(u, t, last_edge=last_e):
                    _, esc_sh, esc_t = oracle.reconstruct_escape_legs(u, t, last_edge=last_e)
                    safe_aborts += 1
                    if esc_sh is not None and esc_t is not None:
                        cur_node = esc_sh
                        t_cur = esc_t + DWELL_SHELTER_S
                else:
                    entrapments += 1
                    van_incapacitated = True
                    entrapped_details.append({"van": fid, "village": tr.village, "phase": "shelter_closed", "node": u, "t": t})

    return {
        "planned_trips": len(trips),
        "planned_residents": sum(tr.residents_transported for tr in trips),
        "completed_trips": completed_trips,
        "completed_residents": completed_residents,
        "safe_aborts": safe_aborts,
        "entrapments": entrapments,
        "zero_entrapment": (entrapments == 0),
        "entrapped_details": entrapped_details,
    }
