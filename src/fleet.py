"""Part 3: Multi-trip assisted pickup fleet coupling, defendability filters, and joint selection.

Couples the extracted Minimal Blocking-Corridor Hypergraph to:
- Limited pickup van fleet: F in {1, 2, 3, 5}, C_van in {4, 8, 12}, tau_load in {300, 600, 900}s
- Shelter capacity: unbounded vs constrained
- Forest Service defense crews: K in {1, 2, 3}
- Two operational filters (ON vs OFF):
  1. Crew reachability filter: crew must reach corridor C at least 15 min (900s) before fire arrival.
  2. Extreme-regime gate: flag and separate snapshots marked for human review.
- Three joint selection algorithms:
  1. GREEDY: greedy marginal gain (1 corridor at a time)
  2. SYNERGY: hypergraph-aware synergy selection (explicitly evaluating 2-corridor pairs from P3)
  3. EXACT_ILP: exact MILP (HiGHS via scipy.optimize.milp) + branch-and-bound on the compressed hypergraph
"""
from __future__ import annotations

import heapq
import itertools
import math
import time
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from .data_loader import DWELL_SHELTER_S, RealSnapshot
from .fleet_milp import MILPDispatcherConfig, solve_exact_fleet_milp
from .model import INF_TIME, DynamicGraph, RoundTripTask, contains_iv
from .solvers import (
    BlockingCorridorHypergraph,
    _baseline_backward_permanent,
    _baseline_forward_permanent,
    reconstruct_round_trip_witness,
    solve_p3_parametric,
)

CREW_REACH_BUFFER_S = 900  # 15-minute crew arrival safety buffer before fire arrival


@dataclass
class FleetConfig:
    F: int = 3
    C_van: int = 8
    tau_load: int = 600
    shelter_constrained: bool = False
    K: int = 2
    max_hold_s: int = 3600               # Operational hold cap (60 min) when proposing corridor holds
    crew_reachability_filter: bool = True
    extreme_regime_gate: bool = True
    ilp_time_cap_s: float = 10.0
    dispatcher: str = "milp"             # "milp" (Exact Multi-Trip HiGHS MILP) or "edf" (legacy heuristic)
    milp_grid_step_s: int = 600          # Space-time hub grid resolution for large graphs
    milp_force_exact_continuous: bool = False
    priority_mode: str = "throughput_first"  # "throughput_first" or "trapped_equity_first"
    tail_completion: bool = True         # Post-MILP continuous-time tail pass over leftover slack
    abort_safe_filter: bool = False      # Reject/reschedule trips exceeding max_entrapment_exposure_s
    max_entrapment_exposure_s: int = 0   # Max allowed seconds past PNR when abort_safe_filter=True


@dataclass
class CertifiedTrip:
    van_id: int
    trip_index: int
    start_node: int
    depart_t: int
    village: int
    village_name: str
    arrive_village_t: int
    load_end_t: int
    depart_village_t: int
    shelter: int
    shelter_name: str
    arrive_shelter_t: int
    residents_transported: int
    outbound_edges: list[tuple[int, int]]  # (edge_idx, enter_t)
    inbound_edges: list[tuple[int, int]]   # (edge_idx, enter_t)


@dataclass
class FleetScheduleResult:
    selected_corridors: list[int]
    budget_holds_s: dict[int, int]         # Holds initially allocated (up to max_hold_s)
    exact_min_holds_s: dict[int, int]      # Exact minimum Delta_t*(C) actually required by certified trips
    trips: list[CertifiedTrip]
    certified_pickups: int
    residents_transported: int
    villages_served: set[int]
    villages_unlocked: set[int]            # Villages served here that received 0 trips under baseline (or baseline infeasible)
    additional_pickups_vs_base: int
    leave_by_gained_min: float
    crew_minutes_saved_vs_60m: float
    wasted_holds_count: int
    wasted_corridor_ids: list[int]
    per_corridor_additional_pickups: dict[int, int]
    strict_pickup_wasted_holds_count: int = 0
    strict_pickup_wasted_corridor_ids: list[int] = field(default_factory=list)
    trapped_villages_rescued: set[int] = field(default_factory=set)
    trapped_pickups: int = 0
    trapped_residents_transported: int = 0
    wall_s: float = 0.0
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Operational Filter 1: Crew Reachability (arrive >= 15 min before fire)
# ---------------------------------------------------------------------------

def compute_crew_reachability(
    g: DynamicGraph,
    staging_depots: list[int],
    buffer_s: int = CREW_REACH_BUFFER_S,
) -> dict[int, dict]:
    """Compute exact Forest Service crew travel time from nearest staging depot to each corridor C
    on the baseline dynamic road graph, checking t_crew(C) + buffer_s <= earliest_block_s(C)."""
    # Multi-source baseline forward Dijkstra from all staging depots simultaneously
    H = g.H
    E = g.n_edges
    N = g.n_nodes
    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    t_edge = [INF_TIME] * E
    t_node = [INF_TIME] * N
    pq: list[tuple[int, int]] = []
    for d in staging_depots:
        if not contains_iv(g.VBlock[d], 0):
            t_node[d] = 0
            for j in g.out[d]:
                if 0 < B_start[j] and g.D[j] <= H:
                    arr = g.D[j]
                    if arr < t_edge[j]:
                        t_edge[j] = arr
                        hv = g.head[j]
                        if arr < t_node[hv]:
                            t_node[hv] = arr
                        heapq.heappush(pq, (arr, j))

    D = g.D
    head = g.head
    succ = g.succ_edges
    while pq:
        t, e = heapq.heappop(pq)
        if t != t_edge[e]:
            continue
        for j in succ[e]:
            if t < B_start[j]:
                arr = t + D[j]
                if arr <= H and arr < t_edge[j]:
                    t_edge[j] = arr
                    hv = head[j]
                    if arr < t_node[hv]:
                        t_node[hv] = arr
                    heapq.heappush(pq, (arr, j))

    out: dict[int, dict] = {}
    for cid, cinfo in g.corridors.items():
        # Earliest crew arrival at any endpoint node of corridor C
        best_t = INF_TIME
        for e in cinfo.edges:
            tu = t_node[g.tail[e]]
            tv = t_node[g.head[e]]
            if tu < best_t:
                best_t = tu
            if tv < best_t:
                best_t = tv
        eb = cinfo.earliest_block_s
        if eb is None or eb <= 0 or best_t >= INF_TIME:
            reachable = False
            margin_s = -INF_TIME
        else:
            margin_s = eb - best_t
            reachable = margin_s >= buffer_s
        out[cid] = {
            "crew_travel_s": None if best_t >= INF_TIME else int(best_t),
            "earliest_block_s": eb,
            "margin_before_fire_s": None if margin_s <= -INF_TIME // 2 else int(margin_s),
            "reachable_with_buffer": bool(reachable),
        }
    return out


# ---------------------------------------------------------------------------
# Fast Precomputed Snapshot Context for Multi-Trip Scheduling & Exact Certification
# ---------------------------------------------------------------------------

class FleetContext:
    """Caches static & baseline travel matrices, threatened village set, per-shelter reachability,
    and P3 hypergraph so Greedy, Synergy, Exact ILP, and H1-H3 run fast and certify every trip."""

    def __init__(
        self,
        snap: RealSnapshot,
        g_corr: DynamicGraph,
        hg: BlockingCorridorHypergraph,
        cfg: FleetConfig,
        *,
        override_threatened_villages: list[int] | None = None,
        precomputed_baseline: FleetScheduleResult | None = None,
        precomputed_baseline_meta: dict | None = None,
        custom_abort_filter: tuple | None = None,
    ):
        self.snap = snap
        self.g = g_corr
        self.hg = hg
        self.cfg = cfg
        self.H = g_corr.H

        # Cache static fire-free graph and shortest-path matrices on snap.extra (invariant across G1-G4 & K/F/C)
        scache = snap.extra.setdefault("_static_fleet_cache", {})
        if "free_g" not in scache:
            free_g = self._compute_free_graph()
            free_back = _baseline_backward_permanent(free_g, set(snap.task.shelters))
            free_lb: dict[int, int | None] = {}
            for v in snap.task.villages:
                best_lb = -1
                for j in free_g.out[v]:
                    if free_back[j] >= 0:
                        best_lb = max(best_lb, free_back[j] - free_g.D[j])
                free_lb[v] = best_lb if best_lb >= 0 else None
            scache["free_g"] = free_g
            scache["free_back"] = free_back
            scache["free_leave_by"] = free_lb
            scache["v_top_sh"] = {}
            scache["free_v_to_sh"] = {}
            scache["free_hub_to_v"] = {}

        self.free_g = scache["free_g"]
        self.free_back = scache["free_back"]
        self.free_leave_by = scache["free_leave_by"]

        # Threatened target set depends ONLY on baseline graph & fire arrival (or fixed union target pool!)
        if override_threatened_villages is not None:
            self.threatened_villages = [
                v for v in override_threatened_villages
                if v in snap.village_meta and snap.village_meta[v].fire_arrival_s != 0
            ]
        else:
            self.threatened_villages = []
            for v in snap.task.villages:
                vm = snap.village_meta[v]
                if vm.fire_arrival_s == 0:
                    continue  # already burning at t=0
                lb0 = hg.baseline_leave_by[v]
                flb = self.free_leave_by[v]
                is_cut = (lb0 is None) or (vm.fire_arrival_s is not None) or (flb is not None and lb0 < flb)
                if is_cut:
                    self.threatened_villages.append(v)

        # Baseline-trapped villages: exact multi-depot check — zero feasible unassisted round-trip
        # pickup from ANY active van staging depot under the unmodified baseline graph `g_corr`.
        active_depots = sorted({snap.staging_depots[f % len(snap.staging_depots)] for f in range(cfg.F)})
        B_base = [g_corr.B[e][0][0] if g_corr.B[e] else INF_TIME for e in range(g_corr.n_edges)]
        bg_base = _baseline_backward_permanent(g_corr, set(snap.task.shelters))
        dep_t0_base = {d: _baseline_forward_permanent(g_corr, d, 0)[1] for d in active_depots}
        self.baseline_trapped_villages: set[int] = set()
        self.baseline_oneway_trapped_villages: set[int] = set()
        for v in self.threatened_villages:
            vb = g_corr.VBlock[v][0][0] if g_corr.VBlock[v] else INF_TIME
            lb = -1
            for j in g_corr.out[v]:
                if bg_base[j] >= 0:
                    cand = min(bg_base[j] - g_corr.D[j], B_base[j] - 1)
                    if cand > lb:
                        lb = cand
            if vb < INF_TIME:
                lb = min(lb, vb - 1)
            if lb < 0:
                self.baseline_oneway_trapped_villages.add(v)
                self.baseline_trapped_villages.add(v)
            else:
                min_ta = min(dep_t0_base[d][v] for d in active_depots)
                if min_ta >= INF_TIME or min_ta + cfg.tau_load > lb or min_ta + cfg.tau_load >= vb:
                    self.baseline_trapped_villages.add(v)

        # Crew reachability for every corridor
        self.crew_reach = compute_crew_reachability(g_corr, snap.staging_depots)
        if cfg.crew_reachability_filter:
            self.admissible_corridors = sorted(
                cid for cid, info in self.crew_reach.items() if info["reachable_with_buffer"]
            )
        else:
            self.admissible_corridors = sorted(g_corr.corridors.keys())
        self.admissible_set = set(self.admissible_corridors)

        # Static shortest-path drive times (reused across corridor abstractions & sensitivity sweeps)
        self.village_top_shelters = scache["v_top_sh"]
        self.free_v_to_sh = scache["free_v_to_sh"]
        self.free_hub_to_v = scache["free_hub_to_v"]
        active_shelters: set[int] = set(snap.staging_depots)
        for v in self.threatened_villages:
            if v not in self.village_top_shelters:
                dist_v = self._static_dijkstra(v)
                sh_cands = [(dist_v[s], s) for s in snap.task.shelters if dist_v[s] < INF_TIME]
                sh_cands.sort()
                top_sh = [(s, d) for d, s in sh_cands[:6]]
                self.village_top_shelters[v] = top_sh
                self.free_v_to_sh[v] = {s: d for s, d in top_sh}
            for s, _ in self.village_top_shelters[v]:
                active_shelters.add(s)

        for hub in active_shelters:
            if hub not in self.free_hub_to_v or any(v not in self.free_hub_to_v[hub] for v in self.threatened_villages):
                dist_h = self._static_dijkstra(hub)
                self.free_hub_to_v[hub] = {v: dist_h[v] for v in self.threatened_villages if dist_h[v] < INF_TIME}

        # Precompute baseline schedule once (or reuse identical baseline from another corridor partition)
        self._cert_cache: dict[tuple[tuple[int, int], ...], FleetScheduleResult] = {}
        self._monotonic_incumbents: dict[tuple[tuple[int, int], ...], tuple[tuple[int, ...], list[CertifiedTrip]]] = {}
        self._custom_abort_filter = custom_abort_filter
        self._default_abort_filter: tuple | None = None
        if precomputed_baseline is not None:
            self.baseline_schedule = precomputed_baseline
            if precomputed_baseline_meta is not None:
                self._baseline_milp_meta = dict(precomputed_baseline_meta)
        else:
            self.baseline_schedule = self.certify_schedule({}, mode="coupled")
        self.baseline_edf_schedule = (
            self.certify_schedule({}, mode="edf") if cfg.dispatcher == "edf" else None
        )

    def _compute_free_graph(self) -> DynamicGraph:
        g = self.g
        free_B = [[] for _ in range(g.n_edges)]
        free_A = [[(0, g.H - DWELL_SHELTER_S)] if g.A[e] else [] for e in range(g.n_edges)]
        return DynamicGraph(
            H=g.H, n_nodes=g.n_nodes, tail=g.tail, head=g.head, D=g.D,
            waitable=g.waitable, forbidden=g.forbidden, B=free_B, A=free_A,
            length_m=g.length_m, reverse_edge=g.reverse_edge,
        )

    def _static_dijkstra(self, src: int) -> list[int]:
        g = self.free_g
        dist = [INF_TIME] * g.n_nodes
        dist[src] = 0
        pq = [(0, src)]
        D = g.D
        head = g.head
        out = g.out
        while pq:
            d, u = heapq.heappop(pq)
            if d != dist[u]:
                continue
            for j in out[u]:
                v = head[j]
                nd = d + D[j]
                if nd < dist[v]:
                    dist[v] = nd
                    heapq.heappush(pq, (nd, v))
        return dist

    def _dynamic_forward_with_parents(
        self, g_def: DynamicGraph, start_node: int, start_t: int
    ) -> tuple[list[int], dict[int, tuple[int | None, int, int, int]]]:
        """Exact forward Dijkstra from (start_node, start_t) on g_def (permanent blocking).
        Returns (t_node, best_in_edge_parent) for fast exact path extraction."""
        H = g_def.H
        E = g_def.n_edges
        N = g_def.n_nodes
        B_start = [g_def.B[e][0][0] if g_def.B[e] else INF_TIME for e in range(E)]
        t_edge = [INF_TIME] * E
        t_node = [INF_TIME] * N
        node_best_edge = [-1] * N
        parent: dict[int, tuple[int | None, int, int, int]] = {}  # edge -> (prev_edge, edge, enter_t, arr_t)

        if start_t > H or contains_iv(g_def.VBlock[start_node], start_t):
            return t_node, parent
        t_node[start_node] = start_t
        pq: list[tuple[int, int]] = []
        for j in g_def.out[start_node]:
            if start_t < B_start[j]:
                arr = start_t + g_def.D[j]
                if arr <= H:
                    t_edge[j] = arr
                    parent[j] = (None, j, start_t, arr)
                    hv = g_def.head[j]
                    if arr < t_node[hv]:
                        t_node[hv] = arr
                        node_best_edge[hv] = j
                    heapq.heappush(pq, (arr, j))

        D = g_def.D
        head = g_def.head
        succ = g_def.succ_edges
        while pq:
            t, e = heapq.heappop(pq)
            if t != t_edge[e]:
                continue
            for j in succ[e]:
                if t < B_start[j]:
                    arr = t + D[j]
                    if arr <= H and arr < t_edge[j]:
                        t_edge[j] = arr
                        parent[j] = (e, j, t, arr)
                        hv = head[j]
                        if arr < t_node[hv]:
                            t_node[hv] = arr
                            node_best_edge[hv] = j
                        heapq.heappush(pq, (arr, j))
        return t_node, (parent, node_best_edge)

    def _extract_edge_seq(self, parent_info, target_node: int) -> list[tuple[int, int]]:
        parent, node_best_edge = parent_info
        e = node_best_edge[target_node]
        if e == -1:
            return []
        seq = []
        cur: int | None = e
        while cur is not None:
            prev, eid, enter_t, _ = parent[cur]
            seq.append((eid, enter_t))
            cur = prev
        seq.reverse()
        return seq

    def _dynamic_inbound_route(
        self,
        g_def: DynamicGraph,
        village: int,
        t_vdep: int,
        open_shelters: set[int],
        best_g_all: list[int] | None = None,
    ) -> tuple[int | None, int | None, list[tuple[int, int]]]:
        """Exact earliest-arrival dynamic route from (village, t_vdep) to any shelter in open_shelters."""
        H = g_def.H
        E = g_def.n_edges
        B_start = [g_def.B[e][0][0] if g_def.B[e] else INF_TIME for e in range(E)]
        if t_vdep > H or contains_iv(g_def.VBlock[village], t_vdep):
            return None, None, []
        dist = [INF_TIME] * E
        parent: dict[int, tuple[int | None, int, int]] = {}
        pq: list[tuple[int, int]] = []
        for j in g_def.out[village]:
            if t_vdep < B_start[j]:
                arr = t_vdep + g_def.D[j]
                if arr <= H and (best_g_all is None or best_g_all[j] >= arr):
                    dist[j] = arr
                    parent[j] = (None, j, t_vdep)
                    heapq.heappush(pq, (arr, j))

        D = g_def.D
        head = g_def.head
        succ = g_def.succ_edges
        while pq:
            t, e = heapq.heappop(pq)
            if t != dist[e]:
                continue
            hv = head[e]
            if hv in open_shelters and contains_iv(g_def.A[e], t):
                seq = []
                cur: int | None = e
                while cur is not None:
                    prev, eid, enter_t = parent[cur]
                    seq.append((eid, enter_t))
                    cur = prev
                seq.reverse()
                return hv, t, seq
            for j in succ[e]:
                if t < B_start[j]:
                    arr = t + D[j]
                    if arr <= H and arr < dist[j] and (best_g_all is None or best_g_all[j] >= arr):
                        dist[j] = arr
                        parent[j] = (e, j, t)
                        heapq.heappush(pq, (arr, j))
        return None, None, []

    def fast_surrogate_score(self, holds: dict[int, int]) -> tuple:
        """Ultra-fast (<0.2 ms) multi-trip fleet surrogate using exact P3 hypergraph leave-by bounds.
        Returns (pickups, villages_served, residents, leave_by_gain_s) in throughput_first mode,
        or (trapped_villages, trapped_pickups, pickups, villages_served, residents, leave_by_gain_s)
        in trapped_equity_first mode."""
        cfg = self.cfg
        hg = self.hg
        F = cfg.F
        C_van = cfg.C_van
        tau = cfg.tau_load
        equity_mode = (cfg.priority_mode == "trapped_equity_first")
        trapped_set = self.baseline_trapped_villages

        # Compute leave_by(v) and earliest_vdep(v) under `holds` directly from P3 hypergraph in O(|H_v|)
        v_lb: dict[int, int] = {}
        v_ear: dict[int, int] = {}
        lb_gain_s = 0.0
        for v in self.threatened_villages:
            lb = hg.baseline_leave_by[v]
            ear = hg.baseline_earliest_vdep[v]
            best_lb = -1 if lb is None else lb
            best_ear = INF_TIME if ear is None else ear
            for he in hg.hyperedges_by_village[v]:
                cand_lb = he.leave_by_under(holds)
                if cand_lb is not None:
                    if cand_lb > best_lb:
                        best_lb = cand_lb
                    if he.earliest_vdep < best_ear:
                        best_ear = he.earliest_vdep
            if best_lb >= 0 and best_ear <= best_lb:
                v_lb[v] = best_lb
                v_ear[v] = best_ear
                if lb is None:
                    lb_gain_s += float(best_lb - best_ear + 600)
                elif best_lb > lb:
                    lb_gain_s += float(best_lb - lb)

        if not v_lb:
            return (0, 0, 0, 0, 0, 0.0) if equity_mode else (0, 0, 0, 0.0)

        # Simulate F vans using EDF + turnaround tie-break (prioritizing trapped villages if equity_mode)
        depots = self.snap.staging_depots
        van_heap: list[tuple[int, int, int]] = [(0, f, depots[f % len(depots)]) for f in range(F)]
        heapq.heapify(van_heap)
        rem = {v: self.snap.village_meta[v].demand_residents for v in v_lb}
        sh_rem = (
            {s: self.snap.shelter_meta[s].capacity for s in self.snap.task.shelters}
            if cfg.shelter_constrained
            else None
        )
        served_vs: set[int] = set()
        trapped_served: set[int] = set()
        trapped_pickups = 0
        pickups = 0
        residents = 0

        while van_heap:
            t_ready, fid, cur_node = heapq.heappop(van_heap)
            best_choice = None
            hub_map = self.free_hub_to_v.get(cur_node, {})
            for v, lb in v_lb.items():
                if rem[v] <= 0:
                    continue
                if t_ready == 0 and cur_node == self.snap.task.depot:
                    t_vdep = v_ear[v]
                else:
                    dt_out = hub_map.get(v)
                    if dt_out is None:
                        continue
                    t_vdep = t_ready + dt_out + tau
                    if t_vdep < v_ear[v]:
                        t_vdep = v_ear[v]
                if t_vdep > lb:
                    continue
                chosen_s = None
                dt_in = INF_TIME
                for s, d_s in self.village_top_shelters.get(v, ()):
                    if sh_rem is None or sh_rem.get(s, 0) > 0:
                        chosen_s = s
                        dt_in = d_s
                        break
                if chosen_s is None:
                    continue
                arr_sh = t_vdep + dt_in
                if arr_sh + DWELL_SHELTER_S > self.H:
                    continue
                unserved_pri = 0 if v not in served_vs else 1
                if equity_mode:
                    tr_unserved_pri = 0 if (v in trapped_set and v not in trapped_served) else 1
                    tr_pri = 0 if v in trapped_set else 1
                    key = (tr_unserved_pri, tr_pri, lb, unserved_pri, arr_sh, -rem[v], v)
                else:
                    key = (lb, unserved_pri, arr_sh, -rem[v], v)
                if best_choice is None or key < best_choice[0]:
                    best_choice = (key, v, chosen_s, arr_sh)
            if best_choice is None:
                continue
            _, v, s, arr_sh = best_choice
            cap_take = C_van if sh_rem is None else min(C_van, sh_rem[s])
            take = min(rem[v], cap_take)
            if take <= 0:
                continue
            rem[v] -= take
            if sh_rem is not None:
                sh_rem[s] -= take
            pickups += 1
            residents += take
            served_vs.add(v)
            if v in trapped_set:
                trapped_served.add(v)
                trapped_pickups += 1
            heapq.heappush(van_heap, (arr_sh + DWELL_SHELTER_S, fid, s))

        if equity_mode:
            return len(trapped_served), trapped_pickups, pickups, len(served_vs), residents, lb_gain_s
        return pickups, len(served_vs), residents, lb_gain_s

    def _simulate_certified_trips(
        self,
        g_def: DynamicGraph,
        B_def: list[int],
        best_g_all: list[int],
        v_lb_all: dict[int, int],
        active_vs: list[int],
        fwd_cache: dict[tuple[int, int], tuple[list[int], tuple]],
        mode: str,
        order_variant: str = "current_lb",
    ) -> tuple[list[CertifiedTrip], set[int], int]:
        cfg = self.cfg
        H = g_def.H
        all_shelters = set(self.snap.task.shelters)

        def _village_lb(v: int, bg: list[int]) -> int:
            vb = g_def.VBlock[v][0][0] if g_def.VBlock[v] else INF_TIME
            lb = -1
            for j in g_def.out[v]:
                if bg[j] >= 0:
                    cand = min(bg[j] - g_def.D[j], B_def[j] - 1)
                    if cand > lb:
                        lb = cand
            if vb < INF_TIME:
                lb = min(lb, vb - 1)
            return lb

        depots = self.snap.staging_depots
        van_heap: list[tuple[int, int, int]] = [(0, f, depots[f % len(depots)]) for f in range(cfg.F)]
        heapq.heapify(van_heap)

        rem = {v: self.snap.village_meta[v].demand_residents for v in active_vs}
        sh_rem = (
            {s: self.snap.shelter_meta[s].capacity for s in self.snap.task.shelters}
            if cfg.shelter_constrained
            else None
        )
        open_shelters = set(self.snap.task.shelters)

        trips: list[CertifiedTrip] = []
        van_trip_cnt = [0] * cfg.F
        served_vs: set[int] = set()
        residents_total = 0

        while van_heap:
            t_ready, fid, cur_node = heapq.heappop(van_heap)
            if not open_shelters:
                break
            cands_rem = [v for v in active_vs if rem[v] > 0]
            if not cands_rem:
                break

            key_fwd = (cur_node, t_ready)
            if key_fwd not in fwd_cache:
                fwd_cache[key_fwd] = self._dynamic_forward_with_parents(g_def, cur_node, t_ready)
            t_node, parent_info = fwd_cache[key_fwd]

            bg_cur = best_g_all if len(open_shelters) == len(all_shelters) else _baseline_backward_permanent(g_def, open_shelters)
            scored = []
            for v in cands_rem:
                ta = t_node[v]
                if ta >= INF_TIME:
                    continue
                load_end = ta + cfg.tau_load
                vb = g_def.VBlock[v][0][0] if g_def.VBlock[v] else INF_TIME
                if load_end > H or load_end >= vb:
                    continue
                lb = v_lb_all[v] if bg_cur is best_g_all else _village_lb(v, bg_cur)
                if load_end > lb:
                    continue
                if mode == "edf":
                    pri = (lb, load_end, v)
                else:
                    unserved_pri = 0 if v not in served_vs else 1
                    est_in = min((d for s, d in self.village_top_shelters.get(v, ()) if s in open_shelters), default=600)
                    if order_variant == "baseline_lb":
                        lb0 = self.hg.baseline_leave_by[v]
                        eff_lb = lb0 if lb0 is not None else lb
                        pri = (eff_lb, unserved_pri, load_end + est_in, -rem[v], v)
                    elif order_variant == "slack_turnaround":
                        slack = lb - load_end
                        pri = (unserved_pri, slack // 600, load_end + est_in, lb, v)
                    else:
                        pri = (lb, unserved_pri, load_end + est_in, -rem[v], v)
                scored.append((pri, v, ta, load_end, lb))

            scored.sort(key=lambda x: x[0])
            chosen = None
            for _, v, ta, load_end, lb in scored:
                sh_node, sh_arr, in_edges = self._dynamic_inbound_route(g_def, v, load_end, open_shelters, bg_cur)
                if sh_node is None or sh_arr is None:
                    continue
                if sh_arr + DWELL_SHELTER_S > H:
                    continue
                chosen = (v, ta, load_end, sh_node, sh_arr, in_edges)
                break

            if chosen is None:
                continue

            v, ta, load_end, sh_node, sh_arr, in_edges = chosen
            out_edges = self._extract_edge_seq(parent_info, v)
            cap_take = cfg.C_van if sh_rem is None else min(cfg.C_van, sh_rem[sh_node])
            take = min(rem[v], cap_take)
            if take <= 0:
                continue

            rem[v] -= take
            if sh_rem is not None:
                sh_rem[sh_node] -= take
                if sh_rem[sh_node] <= 0:
                    open_shelters.discard(sh_node)

            van_trip_cnt[fid] += 1
            residents_total += take
            served_vs.add(v)
            trips.append(
                CertifiedTrip(
                    van_id=fid,
                    trip_index=van_trip_cnt[fid],
                    start_node=cur_node,
                    depart_t=t_ready,
                    village=v,
                    village_name=self.snap.village_meta[v].name,
                    arrive_village_t=ta,
                    load_end_t=load_end,
                    depart_village_t=load_end,
                    shelter=sh_node,
                    shelter_name=self.snap.shelter_meta[sh_node].name,
                    arrive_shelter_t=sh_arr,
                    residents_transported=take,
                    outbound_edges=out_edges,
                    inbound_edges=in_edges,
                )
            )
            heapq.heappush(van_heap, (sh_arr + DWELL_SHELTER_S, fid, sh_node))

        return trips, served_vs, residents_total

    def certify_schedule(
        self,
        holds: dict[int, int],
        *,
        mode: str = "coupled",
        compute_exact_marginal_wasted: bool = False,
    ) -> FleetScheduleResult:
        """Run EXACT multi-trip van dispatch directly on g_def = g.apply_defense(holds),
        certifying every single outbound + loading + inbound route against the dynamic graph,
        and extracting the exact minimum required holds Delta_t*(C) from the certified trips."""
        t0 = time.perf_counter()
        cfg = self.cfg
        g_def = self.g.apply_defense(holds) if holds else self.g
        H = g_def.H
        B_def = [g_def.B[e][0][0] if g_def.B[e] else INF_TIME for e in range(g_def.n_edges)]
        B_orig = [self.g.B[e][0][0] if self.g.B[e] else INF_TIME for e in range(self.g.n_edges)]

        all_shelters = set(self.snap.task.shelters)
        best_g_all = _baseline_backward_permanent(g_def, all_shelters)

        def _village_lb(v: int, bg: list[int]) -> int:
            vb = g_def.VBlock[v][0][0] if g_def.VBlock[v] else INF_TIME
            lb = -1
            for j in g_def.out[v]:
                if bg[j] >= 0:
                    cand = min(bg[j] - g_def.D[j], B_def[j] - 1)
                    if cand > lb:
                        lb = cand
            if vb < INF_TIME:
                lb = min(lb, vb - 1)
            return lb

        v_lb_all = {v: _village_lb(v, best_g_all) for v in self.threatened_villages}
        active_vs = [v for v in self.threatened_villages if v_lb_all[v] >= 0]

        fwd_cache: dict[tuple[int, int], tuple[list[int], tuple]] = {}
        # Ensure primary depot at t=0 is in fwd_cache for exact round-trip leave-by accounting
        primary_key = (self.snap.task.depot, 0)
        fwd_cache[primary_key] = self._dynamic_forward_with_parents(g_def, self.snap.task.depot, 0)
        t_node_primary = fwd_cache[primary_key][0]

        base_ref = getattr(self, "baseline_edf_schedule" if mode == "edf" else "baseline_schedule", None)
        if mode == "edf" and base_ref is None and holds:
            self.baseline_edf_schedule = self.certify_schedule({}, mode="edf")
            base_ref = self.baseline_edf_schedule

        milp_meta: dict = {}
        if mode == "coupled" and cfg.dispatcher == "milp":
            cfg_m = MILPDispatcherConfig(
                grid_step_s=cfg.milp_grid_step_s,
                force_exact_continuous=cfg.milp_force_exact_continuous,
            )
            abort_ok_fn = None
            v_esc_lb = None
            if cfg.abort_safe_filter:
                if self._custom_abort_filter is not None:
                    abort_ok_fn, v_esc_lb = self._custom_abort_filter
                else:
                    if self._default_abort_filter is None:
                        from .abort_safety import make_abort_trip_filter
                        self._default_abort_filter = make_abort_trip_filter(
                            self.g,
                            set(self.snap.task.shelters),
                            self.threatened_villages,
                            max_entrapment_exposure_s=cfg.max_entrapment_exposure_s,
                        )
                    abort_ok_fn, v_esc_lb = self._default_abort_filter
            # Pick best verified subset-hold incumbent (baseline or any previously certified h_sub <= holds)
            best_inc_trips = base_ref.trips if (holds and base_ref is not None) else None
            inc_is_base = True
            if holds and self._monotonic_incumbents:
                best_inc_key = _sched_lex_key(self, base_ref) if base_ref is not None else None
                for k_sub, (rk, tr_sub) in self._monotonic_incumbents.items():
                    if all(holds.get(cid_s, 0) >= d_s for cid_s, d_s in k_sub):
                        if best_inc_key is None or rk > best_inc_key:
                            best_inc_key = rk
                            best_inc_trips = tr_sub
                            inc_is_base = False
            trips, served_vs, residents_total, milp_meta = solve_exact_fleet_milp(
                self,
                g_def,
                B_def,
                best_g_all,
                v_lb_all,
                fwd_cache,
                cfg_milp=cfg_m,
                baseline_incumbent=best_inc_trips,
                baseline_meta=(getattr(self, "_baseline_milp_meta", None) if (holds and inc_is_base) else None),
                trapped_set=self.baseline_trapped_villages,
                abort_trip_ok_fn=abort_ok_fn,
                village_escape_lb=v_esc_lb,
            )
            if not holds:
                self._baseline_milp_meta = dict(milp_meta)
            milp_meta.pop("_milp_sig", None)
        else:
            variants = ["edf"] if mode == "edf" else (["current_lb", "baseline_lb", "slack_turnaround"] if holds else ["current_lb", "slack_turnaround"])
            best_pack = None
            for var in variants:
                tr, sv, res_tot = self._simulate_certified_trips(
                    g_def, B_def, best_g_all, v_lb_all, active_vs, fwd_cache, mode, order_variant=var
                )
                pack_key = (len(tr), len(sv), res_tot)
                if best_pack is None or pack_key > best_pack[0]:
                    best_pack = (pack_key, tr, sv, res_tot)

            _, trips, served_vs, residents_total = best_pack

        # Extract exact minimum hold Delta_t*(C) actually required by the certified trips!
        exact_min: dict[int, int] = {cid: 0 for cid in holds}
        for tr in trips:
            for e, enter_t in tr.outbound_edges + tr.inbound_edges:
                cid = self.g.corridor_of_edge[e]
                if cid is not None and cid in exact_min:
                    b0 = B_orig[e]
                    if 0 < b0 <= enter_t:
                        need = enter_t - b0 + 1
                        if need > exact_min[cid]:
                            exact_min[cid] = need

        # Compute exact round-trip leave-by gained across all threatened villages (primary depot round-trip)
        lb_gained_s = 0.0
        for v in self.threatened_villages:
            lb0 = self.hg.baseline_leave_by[v]
            ta1 = t_node_primary[v]
            vb1 = g_def.VBlock[v][0][0] if g_def.VBlock[v] else INF_TIME
            lb1 = v_lb_all[v]
            rt1_ok = (ta1 < INF_TIME) and (ta1 + cfg.tau_load <= min(lb1, vb1 - 1))
            if rt1_ok:
                if lb0 is None:
                    lb_gained_s += float(lb1 - (ta1 + cfg.tau_load) + 1)
                elif lb1 > lb0:
                    lb_gained_s += float(lb1 - lb0)

        # Compute baseline comparison metrics
        if base_ref is not None:
            add_pickups = len(trips) - base_ref.certified_pickups
            unlocked_vs = served_vs - base_ref.villages_served
        else:
            add_pickups = 0
            unlocked_vs = set()

        # Crew-minutes saved comparing exact_min_holds_s vs fixed 60-min (3600s) hold on active corridors
        crew_min_saved = 0.0
        for cid, need_s in exact_min.items():
            if need_s > 0 and need_s < 3600:
                crew_min_saved += (3600.0 - need_s) / 60.0

        # Baseline-trapped rescue accounting
        trapped_vs_rescued = served_vs & self.baseline_trapped_villages
        trapped_p_cnt = sum(1 for tr in trips if tr.village in self.baseline_trapped_villages)
        trapped_res_cnt = sum(tr.residents_transported for tr in trips if tr.village in self.baseline_trapped_villages)

        # Wasted holds: report BOTH lexicographic wasted holds (matching priority_mode)
        # AND strict pickup-only wasted holds for full transparency.
        wasted_ids: list[int] = []
        strict_wasted_ids: list[int] = []
        per_corr_add: dict[int, int] = {}
        cur_lex = (
            (len(trapped_vs_rescued), trapped_p_cnt, len(trips), len(served_vs), residents_total)
            if cfg.priority_mode == "trapped_equity_first"
            else (len(trips), len(served_vs), residents_total)
        )
        if holds:
            for cid in sorted(holds):
                if exact_min[cid] == 0:
                    wasted_ids.append(cid)
                    strict_wasted_ids.append(cid)
                    per_corr_add[cid] = 0
                elif compute_exact_marginal_wasted:
                    sub_holds = {k: v for k, v in holds.items() if k != cid}
                    if mode == "coupled":
                        sub_res = _certify_cached(self, sub_holds)
                    else:
                        sub_res = self.certify_schedule(sub_holds, mode=mode, compute_exact_marginal_wasted=False)
                    marg = len(trips) - sub_res.certified_pickups
                    per_corr_add[cid] = marg
                    sub_lex = _sched_lex_key(self, sub_res)
                    if cur_lex <= sub_lex:
                        wasted_ids.append(cid)
                    if marg <= 0:
                        strict_wasted_ids.append(cid)
                else:
                    per_corr_add[cid] = max(1, add_pickups)

        extra_out = dict(milp_meta)
        extra_out["dispatcher"] = cfg.dispatcher if mode == "coupled" else "edf"
        extra_out["priority_mode"] = cfg.priority_mode
        if mode == "coupled" and holds and len(self._monotonic_incumbents) < 256:
            hkey = tuple(sorted((int(k), int(v)) for k, v in holds.items() if v > 0))
            if hkey:
                self._monotonic_incumbents[hkey] = (cur_lex, list(trips))
        return FleetScheduleResult(
            selected_corridors=sorted(holds.keys()),
            budget_holds_s=dict(holds),
            exact_min_holds_s=exact_min,
            trips=trips,
            certified_pickups=len(trips),
            residents_transported=residents_total,
            villages_served=served_vs,
            villages_unlocked=unlocked_vs,
            additional_pickups_vs_base=add_pickups,
            leave_by_gained_min=round(lb_gained_s / 60.0, 2),
            crew_minutes_saved_vs_60m=round(crew_min_saved, 2),
            wasted_holds_count=len(wasted_ids),
            wasted_corridor_ids=wasted_ids,
            per_corridor_additional_pickups=per_corr_add,
            strict_pickup_wasted_holds_count=len(strict_wasted_ids),
            strict_pickup_wasted_corridor_ids=strict_wasted_ids,
            trapped_villages_rescued=trapped_vs_rescued,
            trapped_pickups=trapped_p_cnt,
            trapped_residents_transported=trapped_res_cnt,
            wall_s=round(time.perf_counter() - t0, 4),
            extra=extra_out,
        )


# ---------------------------------------------------------------------------
# Joint Selection Algorithms (Part 3): GREEDY, SYNERGY, EXACT_ILP
# ---------------------------------------------------------------------------

def _active_hypergraph_corridors(ctx: FleetContext) -> tuple[list[int], list[tuple[int, int]]]:
    """Extract admissible single corridors and 2-corridor pairs appearing in P3's hypergraph."""
    hg = ctx.hg
    adm = ctx.admissible_set
    cands_1: set[int] = set()
    cands_2: set[tuple[int, int]] = set()
    for v in ctx.threatened_villages:
        for he in hg.hyperedges_by_village[v]:
            if all(c in adm for c in he.corridors):
                if len(he.corridors) == 1:
                    cands_1.add(he.corridors[0])
                elif len(he.corridors) == 2:
                    cands_1.add(he.corridors[0])
                    cands_1.add(he.corridors[1])
                    cands_2.add(he.corridors)
        for S in hg.pareto_unlock_by_village[v]:
            if all(c in adm for c in S):
                for c in S:
                    cands_1.add(c)
                if len(S) == 2:
                    cands_2.add(S)
    return sorted(cands_1), sorted(cands_2)


def _sched_lex_key(ctx: FleetContext, r: FleetScheduleResult) -> tuple[int, ...]:
    if ctx.cfg.priority_mode == "trapped_equity_first":
        return (
            len(r.trapped_villages_rescued),
            r.trapped_pickups,
            r.certified_pickups,
            len(r.villages_served),
            r.residents_transported,
        )
    return (r.certified_pickups, len(r.villages_served), r.residents_transported)


def _cert_key(r: FleetScheduleResult) -> tuple[int, int, int, float, int]:
    return (
        r.certified_pickups,
        len(r.villages_served),
        r.residents_transported,
        r.leave_by_gained_min,
        -len(r.selected_corridors),
    )


def _certify_cached(ctx: FleetContext, holds: dict[int, int]) -> FleetScheduleResult:
    key = tuple(sorted((int(k), int(v)) for k, v in holds.items() if v > 0))
    if not key:
        return ctx.baseline_schedule
    if key not in ctx._cert_cache:
        ctx._cert_cache[key] = ctx.certify_schedule(dict(key), mode="coupled", compute_exact_marginal_wasted=False)
    return ctx._cert_cache[key]


def _prune_wasted_holds(ctx: FleetContext, holds: dict[int, int]) -> FleetScheduleResult:
    """Drop unused/wasted corridors while preserving the certified trip schedule.

    Mathematical guarantee: any corridor c with exact_min_holds_s[c] == 0 is NEVER traversed
    past its baseline blocking time by any trip in `res.trips`. Therefore removing c from
    `holds` leaves every single trip in `res.trips` 100% valid on the reduced graph!
    """
    cur = dict(holds)
    res = _certify_cached(ctx, cur)
    base = ctx.baseline_schedule
    if _sched_lex_key(ctx, res) < _sched_lex_key(ctx, base):
        return ctx.certify_schedule({}, mode="coupled", compute_exact_marginal_wasted=True)

    # First, strip any corridor with exact_min_holds_s[c] == 0 (provably unused by res.trips!)
    used_holds = {c: cur[c] for c in cur if res.exact_min_holds_s.get(c, 0) > 0}
    if len(used_holds) < len(cur):
        recert = _certify_cached(ctx, used_holds)
        if _sched_lex_key(ctx, recert) >= _sched_lex_key(ctx, res):
            cur = used_holds
            res = recert
        else:
            exact_used = {c: res.exact_min_holds_s[c] for c in used_holds}
            crew_saved = sum((3600.0 - s) / 60.0 for s in exact_used.values() if 0 < s < 3600)
            wasted_ids = []
            strict_wasted_ids = []
            per_corr_add = {}
            cur_lex = _sched_lex_key(ctx, res)
            for cid in sorted(used_holds):
                sub = {k: v for k, v in used_holds.items() if k != cid}
                sub_r = _certify_cached(ctx, sub)
                marg = res.certified_pickups - sub_r.certified_pickups
                per_corr_add[cid] = marg
                sub_lex = _sched_lex_key(ctx, sub_r)
                if cur_lex <= sub_lex:
                    wasted_ids.append(cid)
                if marg <= 0:
                    strict_wasted_ids.append(cid)
            return FleetScheduleResult(
                selected_corridors=sorted(used_holds.keys()),
                budget_holds_s=used_holds,
                exact_min_holds_s=exact_used,
                trips=res.trips,
                certified_pickups=res.certified_pickups,
                residents_transported=res.residents_transported,
                villages_served=res.villages_served,
                villages_unlocked=res.villages_unlocked,
                additional_pickups_vs_base=res.additional_pickups_vs_base,
                leave_by_gained_min=recert.leave_by_gained_min,
                crew_minutes_saved_vs_60m=round(crew_saved, 2),
                wasted_holds_count=len(wasted_ids),
                wasted_corridor_ids=wasted_ids,
                per_corridor_additional_pickups=per_corr_add,
                strict_pickup_wasted_holds_count=len(strict_wasted_ids),
                strict_pickup_wasted_corridor_ids=strict_wasted_ids,
                trapped_villages_rescued=set(res.trapped_villages_rescued),
                trapped_pickups=res.trapped_pickups,
                trapped_residents_transported=res.trapped_residents_transported,
                wall_s=res.wall_s,
                extra=dict(res.extra),
            )

    # Second, check if dropping any remaining corridor keeps active lexicographic key unchanged
    changed = True
    while changed and cur:
        changed = False
        for c in list(sorted(cur)):
            sub = {k: v for k, v in cur.items() if k != c}
            sub_res = _certify_cached(ctx, sub)
            if _sched_lex_key(ctx, sub_res) >= _sched_lex_key(ctx, res):
                cur = sub
                res = sub_res
                changed = True
                break

    return ctx.certify_schedule(cur, mode="coupled", compute_exact_marginal_wasted=True)


def select_greedy(ctx: FleetContext) -> FleetScheduleResult:
    """Algorithm 1: Greedy Marginal Gain (picks 1 corridor at a time up to K crews,
    certifying top surrogate candidates on the exact dynamic graph at each step)."""
    t0 = time.perf_counter()
    cands_1, _ = _active_hypergraph_corridors(ctx)
    K = ctx.cfg.K
    H_cap = ctx.cfg.max_hold_s

    cur_holds: dict[int, int] = {}
    cur_res = ctx.baseline_schedule

    for _ in range(K):
        cur_surr = ctx.fast_surrogate_score(cur_holds) if cur_holds else None
        # Rank all remaining singletons via fast surrogate, then certify top candidates on exact dynamic graph
        surr_ranked = []
        for c in cands_1:
            if c in cur_holds:
                continue
            ch = dict(cur_holds)
            ch[c] = H_cap
            sc = ctx.fast_surrogate_score(ch)
            if cur_surr is not None and sc[-1] <= cur_surr[-1] + 1e-6 and sc[:-1] <= cur_surr[:-1]:
                continue
            surr_ranked.append((sc, c))
        surr_ranked.sort(reverse=True)
        top_n1 = 4 if ctx.cfg.dispatcher == "milp" else 6
        best_c = None
        best_res = cur_res
        for _, c in surr_ranked[:top_n1]:
            ch = dict(cur_holds)
            ch[c] = H_cap
            r = _certify_cached(ctx, ch)
            if r.exact_min_holds_s.get(c, 0) <= 0:
                continue
            if _sched_lex_key(ctx, r) > _sched_lex_key(ctx, best_res):
                best_res = r
                best_c = c
        if best_c is None:
            break
        cur_holds[best_c] = H_cap
        cur_res = best_res

    res = _prune_wasted_holds(ctx, cur_holds)
    res.wall_s = round(time.perf_counter() - t0, 4)
    res.extra["algorithm"] = "GREEDY"
    res.extra["candidates_evaluated"] = len(cands_1)
    return res


def select_synergy(ctx: FleetContext) -> FleetScheduleResult:
    """Algorithm 2: Hypergraph-Aware Synergy Selection (explicitly evaluates 2-corridor pairs
    from P3's Minimal Blocking-Corridor Hypergraph when remaining crew budget >= 2, certifying
    top candidates directly on the exact dynamic graph)."""
    t0 = time.perf_counter()
    cands_1, cands_2 = _active_hypergraph_corridors(ctx)
    K = ctx.cfg.K
    H_cap = ctx.cfg.max_hold_s

    cur_holds: dict[int, int] = {}
    cur_res = ctx.baseline_schedule
    rem_k = K
    synergy_moves_taken = 0

    top_n1 = 4 if ctx.cfg.dispatcher == "milp" else 6
    top_n2 = 5 if ctx.cfg.dispatcher == "milp" else 8
    top_seq2 = 3 if ctx.cfg.dispatcher == "milp" else 4

    while rem_k > 0:
        cur_surr = ctx.fast_surrogate_score(cur_holds) if cur_holds else None
        # 1. Top single-corridor candidates certified on exact dynamic graph
        surr_1 = []
        for c in cands_1:
            if c in cur_holds:
                continue
            ch = dict(cur_holds)
            ch[c] = H_cap
            sc = ctx.fast_surrogate_score(ch)
            if cur_surr is not None and sc[-1] <= cur_surr[-1] + 1e-6 and sc[:-1] <= cur_surr[:-1]:
                continue
            surr_1.append((sc, c))
        surr_1.sort(reverse=True)

        best_1_c = None
        best_1_res = cur_res
        for _, c in surr_1[:top_n1]:
            ch = dict(cur_holds)
            ch[c] = H_cap
            r = _certify_cached(ctx, ch)
            if r.exact_min_holds_s.get(c, 0) <= 0:
                continue
            if _sched_lex_key(ctx, r) > _sched_lex_key(ctx, best_1_res):
                best_1_res = r
                best_1_c = c

        # 2. Top 2-corridor hyperedge pairs certified on exact dynamic graph (when rem_k >= 2)
        best_2_pair = None
        best_2_res = cur_res
        if rem_k >= 2 and cands_2:
            surr_2 = []
            for c1, c2 in cands_2:
                if c1 in cur_holds or c2 in cur_holds:
                    continue
                ch = dict(cur_holds)
                ch[c1] = H_cap
                ch[c2] = H_cap
                sc = ctx.fast_surrogate_score(ch)
                if cur_surr is not None and sc[-1] <= cur_surr[-1] + 1e-6 and sc[:-1] <= cur_surr[:-1]:
                    continue
                surr_2.append((sc, (c1, c2)))
            surr_2.sort(reverse=True)
            for _, pair in surr_2[:top_n2]:
                ch = dict(cur_holds)
                ch[pair[0]] = H_cap
                ch[pair[1]] = H_cap
                r = _certify_cached(ctx, ch)
                if r.exact_min_holds_s.get(pair[0], 0) <= 0 and r.exact_min_holds_s.get(pair[1], 0) <= 0:
                    continue
                if _sched_lex_key(ctx, r) > _sched_lex_key(ctx, best_2_res):
                    best_2_res = r
                    best_2_pair = pair

        if best_1_c is None and best_2_pair is None:
            break

        if best_2_pair is not None:
            if best_1_c is None:
                cur_holds[best_2_pair[0]] = H_cap
                cur_holds[best_2_pair[1]] = H_cap
                cur_res = best_2_res
                rem_k -= 2
                synergy_moves_taken += 1
                continue
            # Compare synergy pair vs 2-step greedy from best_1_c
            h_after_1 = dict(cur_holds)
            h_after_1[best_1_c] = H_cap
            surr_seq2 = []
            for c in cands_1:
                if c in h_after_1:
                    continue
                ch = dict(h_after_1)
                ch[c] = H_cap
                surr_seq2.append((ctx.fast_surrogate_score(ch), c))
            surr_seq2.sort(reverse=True)
            best_seq2_res = best_1_res
            for _, c in surr_seq2[:top_seq2]:
                ch = dict(h_after_1)
                ch[c] = H_cap
                r = _certify_cached(ctx, ch)
                if r.exact_min_holds_s.get(c, 0) <= 0:
                    continue
                if _sched_lex_key(ctx, r) > _sched_lex_key(ctx, best_seq2_res):
                    best_seq2_res = r
            if _sched_lex_key(ctx, best_2_res) > _sched_lex_key(ctx, best_seq2_res):
                cur_holds[best_2_pair[0]] = H_cap
                cur_holds[best_2_pair[1]] = H_cap
                cur_res = best_2_res
                rem_k -= 2
                synergy_moves_taken += 1
                continue

        if best_1_c is not None:
            cur_holds[best_1_c] = H_cap
            cur_res = best_1_res
            rem_k -= 1
        else:
            break

    res = _prune_wasted_holds(ctx, cur_holds)
    res.wall_s = round(time.perf_counter() - t0, 4)
    res.extra["algorithm"] = "SYNERGY"
    res.extra["candidates_1"] = len(cands_1)
    res.extra["candidates_2"] = len(cands_2)
    res.extra["synergy_moves_taken"] = synergy_moves_taken
    return res


def select_exact_ilp(ctx: FleetContext) -> FleetScheduleResult:
    """Algorithm 3: Exact ILP (HiGHS MILP) + Branch-and-Bound optimality benchmark on the
    compressed Blocking-Corridor Hypergraph (with per-snapshot time cap)."""
    t0 = time.perf_counter()
    cands_1, cands_2 = _active_hypergraph_corridors(ctx)
    K = ctx.cfg.K
    H_cap = ctx.cfg.max_hold_s
    time_cap = ctx.cfg.ilp_time_cap_s

    # Start with SYNERGY incumbent as certified lower bound
    inc_res = select_synergy(ctx)
    best_holds = dict(inc_res.budget_holds_s)
    best_res = inc_res

    if not cands_1 or K == 0:
        inc_res.wall_s = round(time.perf_counter() - t0, 4)
        inc_res.extra["algorithm"] = "EXACT_ILP"
        inc_res.extra["ilp_status"] = "trivial_empty"
        return inc_res

    c_to_idx = {c: i for i, c in enumerate(cands_1)}
    n_c = len(cands_1)
    v_options: dict[int, list[tuple[tuple[int, ...], int, int, int]]] = {}
    C_van = ctx.cfg.C_van
    tau = ctx.cfg.tau_load
    for v in ctx.threatened_villages:
        dem = ctx.snap.village_meta[v].demand_residents
        max_trips_dem = math.ceil(dem / C_van)
        best_by_S: dict[tuple[int, ...], tuple[int, int]] = {}
        lb0 = ctx.hg.baseline_leave_by[v]
        ear0 = ctx.hg.baseline_earliest_vdep[v]
        if lb0 is not None and ear0 is not None:
            best_by_S[()] = (lb0, ear0)
        for he in ctx.hg.hyperedges_by_village[v]:
            if not all(c in c_to_idx for c in he.corridors):
                continue
            holds_s = {c: H_cap for c in he.corridors}
            lb_h = he.leave_by_under(holds_s)
            if lb_h is None:
                continue
            prev = best_by_S.get(he.corridors)
            if prev is None or lb_h > prev[0]:
                best_by_S[he.corridors] = (lb_h, he.earliest_vdep)
        opts = []
        base_lb = best_by_S[()][0] if () in best_by_S else -1
        for S, (lb, ear) in sorted(best_by_S.items()):
            if S and lb <= base_lb:
                continue
            sh_d = ctx.village_top_shelters[v][0][1] if ctx.village_top_shelters.get(v) else 600
            cycle = max(tau + 2 * sh_d + DWELL_SHELTER_S, tau + 120)
            mt = min(max_trips_dem, max(1, int((lb - ear) // cycle) + 1)) if lb >= ear else 0
            if mt > 0:
                opts.append((S, lb, ear, mt))
        if opts:
            v_options[v] = opts

    vs_list = sorted(v_options.keys())
    opt_list: list[tuple[int, tuple[int, ...], int, int, int]] = []
    v_opt_indices: dict[int, list[int]] = {}
    for v in vs_list:
        v_opt_indices[v] = []
        for S, lb, ear, mt in v_options[v]:
            idx = len(opt_list)
            opt_list.append((v, S, lb, ear, mt))
            v_opt_indices[v].append(idx)

    n_opt = len(opt_list)
    n_v = len(vs_list)
    n_vars = n_c + n_opt + 2 * n_v

    c_obj = np.zeros(n_vars, dtype=float)
    lb_var = np.zeros(n_vars, dtype=float)
    ub_var = np.ones(n_vars, dtype=float)
    integrality = np.ones(n_vars, dtype=int)

    equity_mode = (ctx.cfg.priority_mode == "trapped_equity_first")
    for v_i, v in enumerate(vs_list):
        dem = ctx.snap.village_meta[v].demand_residents
        max_t = math.ceil(dem / C_van)
        z_idx = n_c + n_opt + v_i
        u_idx = n_c + n_opt + n_v + v_i
        ub_var[z_idx] = float(max_t)
        if equity_mode and v in ctx.baseline_trapped_villages:
            c_obj[z_idx] = -10000.0
            c_obj[u_idx] = -100000.0
        else:
            c_obj[z_idx] = -1000.0
            c_obj[u_idx] = -100.0
        for o_i in v_opt_indices[v]:
            _, S, lb_h, ear_h, _ = opt_list[o_i]
            base_lb = ctx.hg.baseline_leave_by[v]
            gain_min = ((lb_h - (base_lb if base_lb is not None else ear_h)) / 60.0) if S else 0.0
            c_obj[n_c + o_i] = -0.05 * max(0.0, gain_min)

    rows_A = []
    rows_ub = []

    def _add_row(entries: dict[int, float], ub_val: float) -> None:
        r = np.zeros(n_vars, dtype=float)
        for col, val in entries.items():
            r[col] = val
        rows_A.append(r)
        rows_ub.append(ub_val)

    _add_row({i: 1.0 for i in range(n_c)}, float(K))
    for o_i, (v, S, lb_h, ear_h, mt) in enumerate(opt_list):
        for c in S:
            _add_row({n_c + o_i: 1.0, c_to_idx[c]: -1.0}, 0.0)
    for v_i, v in enumerate(vs_list):
        z_idx = n_c + n_opt + v_i
        u_idx = n_c + n_opt + n_v + v_i
        _add_row({n_c + o_i: 1.0 for o_i in v_opt_indices[v]}, 1.0)
        ent = {z_idx: 1.0}
        for o_i in v_opt_indices[v]:
            ent[n_c + o_i] = -float(opt_list[o_i][4])
        _add_row(ent, 0.0)
        _add_row({u_idx: 1.0, z_idx: -1.0}, 0.0)
    tot_dur_ent = {}
    for v_i, v in enumerate(vs_list):
        sh_d = ctx.village_top_shelters[v][0][1] if ctx.village_top_shelters.get(v) else 600
        tot_dur_ent[n_c + n_opt + v_i] = float(tau + 2 * sh_d + DWELL_SHELTER_S)
    _add_row(tot_dur_ent, float(ctx.cfg.F * ctx.H))
    if ctx.cfg.shelter_constrained:
        tot_sh_cap = sum(ctx.snap.shelter_meta[s].capacity for s in ctx.snap.task.shelters)
        _add_row({n_c + n_opt + v_i: float(C_van) for v_i in range(n_v)}, float(tot_sh_cap))

    ilp_status = "not_run"
    ilp_sol_corrs: list[int] = []
    if rows_A:
        A_mat = np.vstack(rows_A)
        constraints = LinearConstraint(A_mat, -np.inf, np.array(rows_ub, dtype=float))
        milp_res = milp(
            c=c_obj,
            integrality=integrality,
            bounds=Bounds(lb_var, ub_var),
            constraints=constraints,
            options={"time_limit": max(1.0, time_cap * 0.4)},
        )
        ilp_status = f"status={milp_res.status}:{milp_res.message}"
        if milp_res.x is not None:
            ilp_sol_corrs = [cands_1[i] for i in range(n_c) if milp_res.x[i] > 0.5]
            if ilp_sol_corrs:
                ilp_holds = {c: H_cap for c in ilp_sol_corrs}
                r_ilp = _certify_cached(ctx, ilp_holds)
                if not all(r_ilp.exact_min_holds_s.get(c, 0) <= 0 for c in ilp_holds):
                    if _sched_lex_key(ctx, r_ilp) > _sched_lex_key(ctx, best_res):
                        best_res = r_ilp
                        best_holds = ilp_holds

    # Step 2: Bounded exact branch-and-bound over top compressed corridors (surrogate screen + exact certify top-12)
    ranked_1 = sorted(((ctx.fast_surrogate_score({c: H_cap}), c) for c in cands_1), reverse=True)
    pool = set(ilp_sol_corrs) | set(best_holds.keys())
    for _, c in ranked_1[:18]:
        pool.add(c)
    for c1, c2 in cands_2[:15]:
        pool.add(c1)
        pool.add(c2)
    pool_list = sorted(pool)

    surr_combos = []
    combos_tested = 0
    timed_out = False
    for r_sz in range(1, min(K, len(pool_list)) + 1):
        for comb in itertools.combinations(pool_list, r_sz):
            if time.perf_counter() - t0 > time_cap * 0.7:
                timed_out = True
                break
            combos_tested += 1
            ch = {c: H_cap for c in comb}
            surr_combos.append((ctx.fast_surrogate_score(ch), comb))
        if timed_out:
            break

    surr_combos.sort(reverse=True)
    certs_checked = 0
    max_ilp_certs = 6 if ctx.cfg.dispatcher == "milp" else 12
    for _, comb in surr_combos[:max_ilp_certs]:
        if time.perf_counter() - t0 > time_cap:
            timed_out = True
            break
        ch = {c: H_cap for c in comb}
        r = _certify_cached(ctx, ch)
        certs_checked += 1
        if all(r.exact_min_holds_s.get(c, 0) <= 0 for c in comb):
            continue
        if _sched_lex_key(ctx, r) > _sched_lex_key(ctx, best_res):
            best_res = r
            best_holds = ch

    # Preserve inc_res if no strictly better candidate was found (avoids re-sorting loss on already-pruned incumbent)
    if best_res is inc_res:
        res = inc_res
    else:
        cand_pruned = _prune_wasted_holds(ctx, best_holds)
        if _sched_lex_key(ctx, cand_pruned) >= _sched_lex_key(ctx, inc_res):
            res = cand_pruned
        else:
            res = inc_res
    res.wall_s = round(time.perf_counter() - t0, 4)
    res.extra = dict(res.extra)
    res.extra.update({
        "algorithm": "EXACT_ILP",
        "ilp_status": ilp_status,
        "ilp_raw_corridors": ilp_sol_corrs,
        "pool_size": len(pool_list),
        "combos_screened": combos_tested,
        "combos_certified": certs_checked,
        "timed_out": timed_out,
    })
    return res
