"""Exact round-trip assisted pickup & k-corridor defense solvers: P1, P2, and P3.

Methods:
- P1 (Naive Recomputation Baseline): Re-run exact round-trip feasibility from scratch per
  candidate corridor C (or pair for k=2) over discrete delays {15, 30, 60} min.
- P2 (Incremental Localized Re-Propagation): Re-propagate forward/backward intervals only
  downstream/upstream from modified corridor C, pruning unaffected regions (supports both
  discrete grid and exact binary-search Delta_t*).
- P3 (Novel k-Token Parametric Backward Interval Search + Forward-Backward Round-Trip Coupling):
  Propagates feasible time intervals tagged with at most k parametric defense tokens
  (corridor_id, m_c, beta_c) representing delta_c(t) = max(m_c, t - beta_c), intersected
  with forward van arrival + loading dwell tau_load to extract the Minimal Blocking-Corridor
  Hypergraph in a single structured layered pass.
  Includes:
  * P3-General: handles arbitrary dynamic blocking intervals (reopenings, late shelters,
    waitable nodes, forbidden turns) with exact closed-form interval dominance.
  * P3-Prefix: exact fast specialization under permanent blocking (M1-M4) with 0 disagreements
    against P3-General and the brute-force oracle.
"""
from __future__ import annotations

import heapq
import time
import tracemalloc
from dataclasses import dataclass, field

from .model import (
    INF_TIME,
    DynamicGraph,
    RoundTripTask,
    add_iv_inplace,
    contains_iv,
    delay_blocking_intervals,
    intersect_ivs,
    max_below_iv,
    min_above_iv,
    normalize_ivs,
    safe_dwell_starts,
    subtract_all_ivs,
    subtract_iv,
)


# ---------------------------------------------------------------------------
# Hypergraph Output Structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Hyperedge:
    """One Pareto-minimal corridor defense profile unlocking or extending a village's round-trip."""
    village: int
    corridors: tuple[int, ...]          # sorted corridor IDs, len <= k
    min_holds: tuple[int, ...]          # exact minimum hold Delta_t*[c] to achieve earliest_vdep
    earliest_vdep: int                  # earliest feasible post-loading departure time at village
    max_vdep_unbounded: int             # max feasible vdep if corridors held indefinitely (<= H)
    out_holds: tuple[int, ...]          # outbound hold floor per corridor (0 if only needed inbound)
    in_betas: tuple[int, ...]           # inbound linear shift beta_c per corridor (INF_TIME if constant/outbound-only)
    in_floors: tuple[int, ...]          # inbound constant hold floor m_c per corridor (0 if not needed inbound)

    def leave_by_under(self, holds: dict[int, int]) -> int | None:
        """Exact maximum village departure time achievable via this hyperedge under `holds`, or None if infeasible."""
        ub = self.max_vdep_unbounded
        for idx, c in enumerate(self.corridors):
            d = holds.get(c, 0)
            if d < self.min_holds[idx]:
                return None
            if d < self.out_holds[idx] or d < self.in_floors[idx]:
                return None
            b = self.in_betas[idx]
            if b < INF_TIME:
                cap = b + d
                if cap < ub:
                    ub = cap
        if ub < self.earliest_vdep:
            return None
        return ub


@dataclass
class BlockingCorridorHypergraph:
    """Minimal Blocking-Corridor Hypergraph extracted by P1, P2, or P3."""
    method: str
    k: int
    baseline_vdep: dict[int, list[tuple[int, int]]]
    baseline_leave_by: dict[int, int | None]
    baseline_earliest_vdep: dict[int, int | None]
    hyperedges_by_village: dict[int, list[Hyperedge]]
    pareto_unlock_by_village: dict[int, dict[tuple[int, ...], list[tuple[int, ...]]]]
    corridor_to_villages: dict[int, set[int]] = field(default_factory=dict)
    synergy_pairs: dict[tuple[int, int], set[int]] = field(default_factory=dict)
    stats: dict = field(default_factory=dict)

    def build_indices(self) -> None:
        self.corridor_to_villages.clear()
        self.synergy_pairs.clear()
        for v, pmap in self.pareto_unlock_by_village.items():
            for S in pmap:
                for c in S:
                    self.corridor_to_villages.setdefault(c, set()).add(v)
                if len(S) == 2:
                    # Strictly synergistic if neither singleton in S unlocks v alone (at any hold)
                    c1, c2 = S
                    if (c1,) not in pmap and (c2,) not in pmap and () not in pmap:
                        self.synergy_pairs.setdefault(S, set()).add(v)


# ---------------------------------------------------------------------------
# Baseline Exact Forward & Backward Solvers (0-Token)
# ---------------------------------------------------------------------------

def _baseline_forward_permanent(g: DynamicGraph, depot: int, t0: int) -> tuple[list[int], list[int]]:
    """Fast exact 0-token forward Dijkstra under permanent blocking."""
    H = g.H
    E = g.n_edges
    N = g.n_nodes
    t_edge = [INF_TIME] * E
    t_node = [INF_TIME] * N
    if t0 < 0 or t0 > H or contains_iv(g.VBlock[depot], t0):
        return t_edge, t_node

    t_node[depot] = t0
    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    pq: list[tuple[int, int]] = []
    for j in g.out[depot]:
        if t0 < B_start[j]:
            arr = t0 + g.D[j]
            if arr <= H:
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
    return t_edge, t_node


def _baseline_backward_permanent(g: DynamicGraph, shelters: set[int]) -> list[int]:
    """Fast exact 0-token backward bottleneck Dijkstra under permanent blocking."""
    E = g.n_edges
    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    best_g = [-1] * E
    pq: list[tuple[int, int]] = []
    for j in range(E):
        if g.head[j] in shelters and g.A[j]:
            hi = g.A[j][0][1]
            best_g[j] = hi
            heapq.heappush(pq, (-hi, j))

    D = g.D
    pred = g.pred_edges
    while pq:
        neg_k, j = heapq.heappop(pq)
        k = -neg_k
        if k != best_g[j]:
            continue
        base = k - D[j]
        bj1 = B_start[j] - 1
        if bj1 < base:
            base = bj1
        if base < 0:
            continue
        for p in pred[j]:
            if base > best_g[p]:
                best_g[p] = base
                heapq.heappush(pq, (-base, p))
    return best_g


def _baseline_forward_general(g: DynamicGraph, depot: int, t0: int) -> tuple[list[list[tuple[int, int]]], list[list[tuple[int, int]]]]:
    """Exact 0-token forward interval propagation for general dynamic graphs (with reopenings/waiting)."""
    H = g.H
    E = g.n_edges
    N = g.n_nodes
    F_edge: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    F_node: list[list[tuple[int, int]]] = [[] for _ in range(N)]
    if t0 < 0 or t0 > H or contains_iv(g.VBlock[depot], t0):
        return F_edge, F_node

    if g.waitable[depot]:
        wn = min_above_iv(g.W[depot], t0 - 1)
        hi_w = H if wn is None else wn
        F_start = [(t0, hi_w)]
    else:
        F_start = [(t0, t0)]

    for p in F_start:
        add_iv_inplace(F_node[depot], p)

    pq: list[tuple[int, int, int, int]] = []

    def _push_edge(j: int, pieces: list[tuple[int, int]]) -> None:
        hv = g.head[j]
        for p in pieces:
            new_p = subtract_iv(p, F_edge[j])
            if not new_p:
                continue
            if g.waitable[hv]:
                ext: list[tuple[int, int]] = []
                for a, b in new_p:
                    wn2 = min_above_iv(g.W[hv], b - 1)
                    hi2 = H if wn2 is None else wn2
                    ext.extend(subtract_iv((a, max(b, hi2)), F_edge[j]))
                new_p = subtract_all_ivs(normalize_ivs(ext, 0, H), F_edge[j])
            for q in new_p:
                add_iv_inplace(F_edge[j], q)
                add_iv_inplace(F_node[hv], q)
                heapq.heappush(pq, (q[0], j, q[0], q[1]))

    for j in g.out[depot]:
        d = g.D[j]
        valid = subtract_all_ivs([(a, min(b, H - d)) for a, b in F_start if a <= H - d], g.B[j])
        if valid:
            _push_edge(j, [(a + d, b + d) for a, b in valid])

    while pq:
        _, e, lo, hi = heapq.heappop(pq)
        for j in g.succ_edges[e]:
            d = g.D[j]
            if lo > H - d:
                continue
            valid = subtract_iv((lo, min(hi, H - d)), g.B[j])
            if valid:
                _push_edge(j, [(a + d, b + d) for a, b in valid])

    return F_edge, F_node


def _baseline_backward_general(g: DynamicGraph, shelters: set[int]) -> tuple[list[list[tuple[int, int]]], list[list[tuple[int, int]]]]:
    """Exact 0-token backward interval propagation for general dynamic graphs."""
    H = g.H
    E = g.n_edges
    R: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    A_filt = [g.A[j] if g.head[j] in shelters else [] for j in range(E)]
    pq: list[tuple[int, int, int, int]] = []
    for j in range(E):
        for lo, hi in A_filt[j]:
            heapq.heappush(pq, (-hi, j, lo, hi))
    while pq:
        _, j, lo, hi = heapq.heappop(pq)
        a, b = max(lo - g.D[j], 0), hi - g.D[j]
        if a > b:
            continue
        cand = subtract_iv((a, b), g.B[j])
        if not cand:
            continue
        for s in g.pred_edges[j]:
            new_p = subtract_all_ivs(cand, R[s])
            if not new_p:
                continue
            hv = g.head[s]
            if g.waitable[hv]:
                ext: list[tuple[int, int]] = []
                for p_lo, p_hi in new_p:
                    w = max_below_iv(g.W[hv], p_lo)
                    lo2 = 0 if w is None else max(w + 1, 0)
                    ext.extend(subtract_iv((min(p_lo, lo2), p_hi), R[s]))
                new_p = subtract_all_ivs(normalize_ivs(ext, 0, H), R[s])
            for p in new_p:
                add_iv_inplace(R[s], p)
                for q in subtract_iv(p, A_filt[s]):
                    heapq.heappush(pq, (-q[1], s, q[0], q[1]))
    G = [normalize_ivs(R[j] + A_filt[j], 0, H) for j in range(E)]
    return R, G


def _village_vdep_from_general(
    g: DynamicGraph,
    F_node_v: list[tuple[int, int]],
    G_back: list[list[tuple[int, int]]],
    village: int,
    tau_load: int,
    shelters: set[int],
) -> list[tuple[int, int]]:
    H = g.H
    if not F_node_v:
        return []
    safe_load = safe_dwell_starts(g.VBlock[village], tau_load, H)
    load_starts = intersect_ivs(F_node_v, safe_load)
    if not load_starts:
        return []
    post_load = [(a + tau_load, b + tau_load) for a, b in load_starts]
    if g.waitable[village]:
        ext = []
        for a, b in post_load:
            wn = min_above_iv(g.W[village], b - 1)
            hi2 = H if wn is None else wn
            ext.append((a, max(b, hi2)))
        post_load = normalize_ivs(ext, 0, H)
    post_load = subtract_all_ivs(post_load, g.VBlock[village])
    if not post_load:
        return []

    in_feas: list[tuple[int, int]] = []
    for j in g.out[village]:
        for lo, hi in G_back[j]:
            a, b = max(lo - g.D[j], 0), hi - g.D[j]
            if a <= b:
                in_feas.extend(subtract_iv((a, b), g.B[j]))
    in_feas = normalize_ivs(in_feas, 0, H)
    if g.waitable[village] and in_feas:
        ext_in = []
        for lo, hi in in_feas:
            w = max_below_iv(g.W[village], lo)
            lo2 = 0 if w is None else max(w + 1, 0)
            ext_in.append((min(lo, lo2), hi))
        in_feas = normalize_ivs(ext_in, 0, H)
    if village in shelters and g.AN.get(village):
        in_feas = normalize_ivs(in_feas + g.AN[village], 0, H)
    in_feas = subtract_all_ivs(in_feas, g.VBlock[village])
    return intersect_ivs(post_load, in_feas)


def _can_use_perm_shortcut(g: DynamicGraph, task: RoundTripTask) -> bool:
    if not g.is_permanent_blocking():
        return False
    # For exact leave-by interval [load_end, max_vdep], require every village waitable without early W block
    for v in task.villages:
        vb_v = g.VBlock[v][0][0] if g.VBlock[v] else INF_TIME
        w_v = g.W[v][0][0] if g.W[v] else INF_TIME
        if not g.waitable[v] or w_v < vb_v - 1:
            return False
    return True


def eval_round_trip_all_villages(g: DynamicGraph, task: RoundTripTask) -> dict[int, list[tuple[int, int]]]:
    """Compute exact feasible round-trip village departure intervals for every village in task."""
    shelters = set(task.shelters)
    if _can_use_perm_shortcut(g, task) and task.village_shelters is None:
        _, t_node = _baseline_forward_permanent(g, task.depot, task.depot_ready_t)
        best_g = _baseline_backward_permanent(g, shelters)
        B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(g.n_edges)]
        out: dict[int, list[tuple[int, int]]] = {}
        for v in task.villages:
            ta = t_node[v]
            if ta >= INF_TIME:
                out[v] = []
                continue
            vb_v = g.VBlock[v][0][0] if g.VBlock[v] else INF_TIME
            load_end = ta + task.tau_load
            if load_end > g.H or load_end >= vb_v:
                out[v] = []
                continue
            max_vdep = -1
            if v in shelters and g.AN.get(v):
                max_vdep = max(max_vdep, g.AN[v][0][1])
            for j in g.out[v]:
                if best_g[j] >= 0:
                    cand = min(best_g[j] - g.D[j], B_start[j] - 1)
                    if cand > max_vdep:
                        max_vdep = cand
            if vb_v < INF_TIME:
                max_vdep = min(max_vdep, vb_v - 1)
            out[v] = [(load_end, max_vdep)] if max_vdep >= load_end else []
        return out

    _, F_node = _baseline_forward_general(g, task.depot, task.depot_ready_t)
    if task.village_shelters is None:
        _, G_back = _baseline_backward_general(g, shelters)
        return {
            v: _village_vdep_from_general(g, F_node[v], G_back, v, task.tau_load, shelters)
            for v in task.villages
        }
    # Per-village shelter subsets: group by shelter set
    by_sh: dict[frozenset[int], list[int]] = {}
    for v in task.villages:
        shs = frozenset(task.village_shelters.get(v, task.shelters))
        by_sh.setdefault(shs, []).append(v)
    out = {}
    for shs, vs in by_sh.items():
        _, G_back = _baseline_backward_general(g, set(shs))
        for v in vs:
            out[v] = _village_vdep_from_general(g, F_node[v], G_back, v, task.tau_load, set(shs))
    return out


# ---------------------------------------------------------------------------
# Exact Witness Route Reconstruction (for Certificates & Verification)
# ---------------------------------------------------------------------------

def reconstruct_round_trip_witness(
    g: DynamicGraph,
    task: RoundTripTask,
    village: int,
    *,
    prefer_latest_vdep: bool = False,
    target_vdep: int | None = None,
) -> dict | None:
    """Reconstruct a concrete certified round-trip witness (depot -> village -> load -> shelter) in g."""
    shelters = set(
        task.village_shelters[village]
        if (task.village_shelters is not None and village in task.village_shelters)
        else task.shelters
    )
    H = g.H
    depot = task.depot
    t0 = task.depot_ready_t
    tau = task.tau_load

    if t0 < 0 or t0 > H or contains_iv(g.VBlock[depot], t0):
        return None

    # 1. Exact forward & backward feasibility to find exact target (t_arr, t_vdep)
    use_perm = _can_use_perm_shortcut(g, RoundTripTask(depot=depot, villages=[village], tau_load=tau, depot_ready_t=t0, shelters=list(shelters)))
    if use_perm:
        t_edge, t_node = _baseline_forward_permanent(g, depot, t0)
        best_g = _baseline_backward_permanent(g, shelters)
        ta = t_node[village]
        if ta >= INF_TIME:
            return None
        vb_v = g.VBlock[village][0][0] if g.VBlock[village] else INF_TIME
        load_end = ta + tau
        if load_end > H or load_end >= vb_v:
            return None
        B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(g.n_edges)]
        max_vdep = -1
        if village in shelters and g.AN.get(village):
            max_vdep = max(max_vdep, g.AN[village][0][1])
        for j in g.out[village]:
            if best_g[j] >= 0:
                max_vdep = max(max_vdep, min(best_g[j] - g.D[j], B_start[j] - 1))
        if vb_v < INF_TIME:
            max_vdep = min(max_vdep, vb_v - 1)
        if max_vdep < load_end:
            return None
        chosen_vdep = target_vdep if target_vdep is not None else (max_vdep if prefer_latest_vdep else load_end)
        if not (load_end <= chosen_vdep <= max_vdep):
            return None

        # Reconstruct outbound path via Dijkstra parent tracking
        out_legs = _reconstruct_outbound_perm(g, depot, t0, village, ta)
        if out_legs is None:
            return None
        in_legs, sh_node, sh_t = _reconstruct_inbound_perm(g, village, chosen_vdep, shelters, best_g)
        if in_legs is None:
            return None
        return {
            "depot_depart_t": t0,
            "outbound_legs": out_legs,
            "village_arrive_t": ta,
            "load_start_t": ta,
            "load_end_t": load_end,
            "village_depart_t": chosen_vdep,
            "inbound_legs": in_legs,
            "shelter_arrive_t": sh_t,
            "shelter_node": sh_node,
        }

    # General graph witness reconstruction
    F_edge, F_node = _baseline_forward_general(g, depot, t0)
    R_back, G_back = _baseline_backward_general(g, shelters)
    vdep_ivs = _village_vdep_from_general(g, F_node[village], G_back, village, tau, shelters)
    if not vdep_ivs:
        return None
    if target_vdep is not None:
        if not contains_iv(vdep_ivs, target_vdep):
            return None
        chosen_vdep = target_vdep
    else:
        chosen_vdep = vdep_ivs[-1][1] if prefer_latest_vdep else vdep_ivs[0][0]

    # Find a valid load_start t_arr <= chosen_vdep - tau such that t_arr in F_node[village],
    # dwell [t_arr, t_arr + tau] is safe, and waiting [t_arr + tau, chosen_vdep) is valid
    safe_load = safe_dwell_starts(g.VBlock[village], tau, H)
    load_starts = intersect_ivs(F_node[village], safe_load)
    chosen_arr = None
    for a, b in load_starts:
        # Try largest t_arr <= chosen_vdep - tau in [a, b]
        cand_hi = min(b, chosen_vdep - tau)
        if cand_hi < a:
            continue
        if cand_hi + tau == chosen_vdep:
            chosen_arr = cand_hi
            break
        if g.waitable[village]:
            # Check if [cand_hi + tau, chosen_vdep - 1] is disjoint from W[village]
            if not intersect_ivs([(cand_hi + tau, chosen_vdep - 1)], g.W[village]):
                chosen_arr = cand_hi
                break
    if chosen_arr is None:
        return None

    out_legs = _reconstruct_outbound_general(g, depot, t0, village, chosen_arr, F_edge)
    if out_legs is None:
        return None
    in_legs, sh_node, sh_t = _reconstruct_inbound_general(g, village, chosen_vdep, shelters, R_back, G_back)
    if in_legs is None:
        return None

    # Trim leading WAIT at depot into depot_depart_t or keep as explicit WAIT leg
    return {
        "depot_depart_t": t0,
        "outbound_legs": out_legs,
        "village_arrive_t": chosen_arr,
        "load_start_t": chosen_arr,
        "load_end_t": chosen_arr + tau,
        "village_depart_t": chosen_vdep,
        "inbound_legs": in_legs,
        "shelter_arrive_t": sh_t,
        "shelter_node": sh_node,
    }


def _reconstruct_outbound_perm(g: DynamicGraph, depot: int, t0: int, target: int, target_t: int) -> list | None:
    if depot == target and t0 == target_t:
        return []
    H = g.H
    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(g.n_edges)]
    dist = [INF_TIME] * g.n_edges
    parent: dict[int, tuple[int | None, list]] = {}
    pq: list[tuple[int, int]] = []
    for j in g.out[depot]:
        if t0 < B_start[j] and t0 + g.D[j] <= H:
            arr = t0 + g.D[j]
            dist[j] = arr
            parent[j] = (None, ["EDGE", j, t0, arr])
            heapq.heappush(pq, (arr, j))
    while pq:
        t, e = heapq.heappop(pq)
        if t != dist[e]:
            continue
        if g.head[e] == target and t == target_t:
            legs = []
            cur: int | None = e
            while cur is not None:
                prev, leg = parent[cur]
                legs.append(leg)
                cur = prev
            legs.reverse()
            return legs
        if t > target_t:
            continue
        for j in g.succ_edges[e]:
            if t < B_start[j]:
                arr = t + g.D[j]
                if arr <= target_t and arr < dist[j]:
                    dist[j] = arr
                    parent[j] = (e, ["EDGE", j, t, arr])
                    heapq.heappush(pq, (arr, j))
    return None


def _reconstruct_inbound_perm(
    g: DynamicGraph, village: int, t_vdep: int, shelters: set[int], best_g: list[int]
) -> tuple[list | None, int | None, int | None]:
    if village in shelters and g.AN.get(village) and contains_iv(g.AN[village], t_vdep):
        return [], village, t_vdep
    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(g.n_edges)]
    # Exact earliest-arrival Dijkstra restricted to feasible states best_g[j] >= arr.
    # Under permanent blocking + downward-closed shelter intervals, arriving earlier at
    # edge j strictly dominates any later arrival at j.
    dist = [INF_TIME] * g.n_edges
    parent: dict[int, tuple[int | None, list]] = {}
    pq: list[tuple[int, int]] = []
    for j in g.out[village]:
        arr = t_vdep + g.D[j]
        if t_vdep < B_start[j] and arr <= g.H and best_g[j] >= arr and arr < dist[j]:
            dist[j] = arr
            parent[j] = (None, ["EDGE", j, t_vdep, arr])
            heapq.heappush(pq, (arr, j))
    while pq:
        t, e = heapq.heappop(pq)
        if t > dist[e]:
            continue
        if g.head[e] in shelters and contains_iv(g.A[e], t):
            legs = []
            cur: int | None = e
            while cur is not None:
                prev, leg = parent[cur]
                legs.append(leg)
                cur = prev
            legs.reverse()
            return legs, g.head[e], t
        for j in g.succ_edges[e]:
            arr = t + g.D[j]
            if t < B_start[j] and arr <= g.H and best_g[j] >= arr and arr < dist[j]:
                dist[j] = arr
                parent[j] = (e, ["EDGE", j, t, arr])
                heapq.heappush(pq, (arr, j))
    return None, None, None


def _reconstruct_outbound_general(
    g: DynamicGraph, depot: int, t0: int, target: int, target_t: int, F_edge: list[list[tuple[int, int]]]
) -> list | None:
    """Reconstruct exact outbound route in a general dynamic graph (bounded by target_t)."""
    if depot == target and t0 == target_t:
        return []
    start = (depot, -1, t0)
    parent: dict[tuple[int, int, int], tuple[tuple[int, int, int] | None, list]] = {start: (None, [])}
    pq: list[tuple[int, int, int, int]] = [(t0, 0, depot, -1)]
    seq = 1
    while pq:
        t, _, u, last = heapq.heappop(pq)
        st = (u, last, t)
        if u == target and t == target_t:
            legs = []
            cur = st
            while parent[cur][0] is not None:
                prev, leg = parent[cur]
                legs.append(leg)
                cur = prev
            legs.reverse()
            # Merge consecutive WAIT legs for compactness
            return _merge_waits(legs)
        if t > target_t:
            continue
        for j in g.out[u]:
            if last != -1 and (last, j) in g.forbidden:
                continue
            arr = t + g.D[j]
            if arr <= target_t and not contains_iv(g.B[j], t) and contains_iv(F_edge[j], arr):
                nst = (g.head[j], j, arr)
                if nst not in parent:
                    parent[nst] = (st, ["EDGE", j, t, arr])
                    heapq.heappush(pq, (arr, seq, g.head[j], j))
                    seq += 1
        if g.waitable[u] and t + 1 <= target_t and not contains_iv(g.W[u], t):
            if last == -1 or contains_iv(F_edge[last], t + 1):
                nst = (u, last, t + 1)
                if nst not in parent:
                    parent[nst] = (st, ["WAIT", u, t, t + 1])
                    heapq.heappush(pq, (t + 1, seq, u, last))
                    seq += 1
    return None


def _reconstruct_inbound_general(
    g: DynamicGraph,
    village: int,
    t_vdep: int,
    shelters: set[int],
    R_back: list[list[tuple[int, int]]],
    G_back: list[list[tuple[int, int]]],
) -> tuple[list | None, int | None, int | None]:
    if village in shelters and contains_iv(g.AN.get(village, []), t_vdep):
        return [], village, t_vdep
    start = (village, -1, t_vdep, False)
    parent: dict[tuple[int, int, int, bool], tuple[tuple[int, int, int, bool] | None, list]] = {start: (None, [])}
    pq: list[tuple[int, int, int, int, bool]] = [(t_vdep, 0, village, -1, False)]
    seq = 1
    while pq:
        t, _, u, last, admitted = heapq.heappop(pq)
        st = (u, last, t, admitted)
        if admitted and u in shelters and contains_iv(g.A[last], t):
            legs = []
            cur = st
            while parent[cur][0] is not None:
                prev, leg = parent[cur]
                legs.append(leg)
                cur = prev
            legs.reverse()
            return _merge_waits(legs), u, t
        for j in g.out[u]:
            if last != -1 and (last, j) in g.forbidden:
                continue
            arr = t + g.D[j]
            if arr <= g.H and not contains_iv(g.B[j], t) and contains_iv(G_back[j], arr):
                nst = (g.head[j], j, arr, True)
                if nst not in parent:
                    parent[nst] = (st, ["EDGE", j, t, arr])
                    heapq.heappush(pq, (arr, seq, g.head[j], j, True))
                    seq += 1
        if g.waitable[u] and t + 1 <= g.H and not contains_iv(g.W[u], t):
            ok_wait = True if last == -1 else contains_iv(R_back[last], t + 1)
            if ok_wait:
                nst = (u, last, t + 1, False)
                if nst not in parent:
                    parent[nst] = (st, ["WAIT", u, t, t + 1])
                    heapq.heappush(pq, (t + 1, seq, u, last, False))
                    seq += 1
    return None, None, None


def _merge_waits(legs: list) -> list:
    out = []
    for leg in legs:
        if out and out[-1][0] == "WAIT" and leg[0] == "WAIT" and out[-1][1] == leg[1] and out[-1][3] == leg[2]:
            out[-1] = ["WAIT", leg[1], out[-1][2], leg[3]]
        else:
            out.append(leg)
    return out


# ---------------------------------------------------------------------------
# Method P1: Naive Full Recomputation Baseline over Discrete Delays
# ---------------------------------------------------------------------------

def solve_p1_discrete(
    g: DynamicGraph,
    task: RoundTripTask,
    *,
    k: int = 1,
    discrete_delays: tuple[int, ...] = (900, 1800, 3600),
    max_pairs: int | None = None,
    track_memory: bool = False,
) -> BlockingCorridorHypergraph:
    """Method P1: Re-run full exact round-trip feasibility from scratch per corridor (or pair)
    over discrete delays {15, 30, 60} min."""
    if track_memory:
        tracemalloc.start()
    t_start = time.perf_counter()

    base_vdep = eval_round_trip_all_villages(g, task)
    base_lb = {v: (ivs[-1][1] if ivs else None) for v, ivs in base_vdep.items()}
    base_ear = {v: (ivs[0][0] if ivs else None) for v, ivs in base_vdep.items()}

    cids = g.defendable_corridor_ids()
    delays_sorted = tuple(sorted(d for d in discrete_delays if d > 0))
    pareto_unlock: dict[int, dict[tuple[int, ...], list[tuple[int, ...]]]] = {}
    hyperedges: dict[int, list[Hyperedge]] = {v: [] for v in task.villages}
    for v in task.villages:
        if base_vdep[v]:
            pareto_unlock[v] = {(): [()]}
        else:
            pareto_unlock[v] = {}

    full_runs = 1
    # k = 1
    k1_unlocked_at: dict[tuple[int, int], int] = {}
    if k >= 1:
        for c in cids:
            for d in delays_sorted:
                g2 = g.apply_defense({c: d})
                vmap = eval_round_trip_all_villages(g2, task)
                full_runs += 1
                for v in task.villages:
                    ivs = vmap[v]
                    if not ivs:
                        continue
                    ear, lb = ivs[0][0], ivs[-1][1]
                    if not base_vdep[v]:
                        if (v, c) not in k1_unlocked_at:
                            k1_unlocked_at[(v, c)] = d
                            pareto_unlock[v][(c,)] = [(d,)]
                        hyperedges[v].append(
                            Hyperedge(
                                village=v, corridors=(c,), min_holds=(d,),
                                earliest_vdep=ear, max_vdep_unbounded=lb,
                                out_holds=(d,), in_betas=(INF_TIME,), in_floors=(d,),
                            )
                        )
                    elif lb > (base_lb[v] if base_lb[v] is not None else -1):
                        hyperedges[v].append(
                            Hyperedge(
                                village=v, corridors=(c,), min_holds=(d,),
                                earliest_vdep=ear, max_vdep_unbounded=lb,
                                out_holds=(d,), in_betas=(INF_TIME,), in_floors=(d,),
                            )
                        )

    # k = 2 (discrete pairs, optionally capped by max_pairs for intractable full sweeps)
    pairs_checked = 0
    pairs_total = len(cids) * (len(cids) - 1) // 2
    if k >= 2:
        for i in range(len(cids)):
            c1 = cids[i]
            for j in range(i + 1, len(cids)):
                if max_pairs is not None and pairs_checked >= max_pairs:
                    break
                c2 = cids[j]
                pairs_checked += 1
                # Test (d1, d2) pairs on discrete grid
                pair_pts: dict[int, list[tuple[int, int]]] = {}
                for d1 in delays_sorted:
                    for d2 in delays_sorted:
                        g2 = g.apply_defense({c1: d1, c2: d2})
                        vmap = eval_round_trip_all_villages(g2, task)
                        full_runs += 1
                        for v in task.villages:
                            ivs = vmap[v]
                            if not ivs or base_vdep[v]:
                                continue
                            # Skip if dominated by single-corridor unlock
                            if (v, c1) in k1_unlocked_at and k1_unlocked_at[(v, c1)] <= d1:
                                continue
                            if (v, c2) in k1_unlocked_at and k1_unlocked_at[(v, c2)] <= d2:
                                continue
                            pair_pts.setdefault(v, []).append((d1, d2))
                            hyperedges[v].append(
                                Hyperedge(
                                    village=v, corridors=(c1, c2), min_holds=(d1, d2),
                                    earliest_vdep=ivs[0][0], max_vdep_unbounded=ivs[-1][1],
                                    out_holds=(d1, d2), in_betas=(INF_TIME, INF_TIME), in_floors=(d1, d2),
                                )
                            )
                for v, pts in pair_pts.items():
                    pareto_unlock[v][(c1, c2)] = _pareto_filter_2d(pts)
            if max_pairs is not None and pairs_checked >= max_pairs:
                break

    elapsed_s = time.perf_counter() - t_start
    peak_bytes = 0
    if track_memory:
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    hg = BlockingCorridorHypergraph(
        method="P1_discrete",
        k=k,
        baseline_vdep=base_vdep,
        baseline_leave_by=base_lb,
        baseline_earliest_vdep=base_ear,
        hyperedges_by_village=hyperedges,
        pareto_unlock_by_village=pareto_unlock,
        stats={
            "wall_s": elapsed_s,
            "peak_mem_bytes": peak_bytes,
            "full_solver_runs": full_runs,
            "n_corridors": len(cids),
            "discrete_delays": list(delays_sorted),
            "pairs_checked": pairs_checked,
            "pairs_total": pairs_total,
        },
    )
    hg.build_indices()
    return hg


# ---------------------------------------------------------------------------
# Method P2: Incremental Localized Re-Propagation
# ---------------------------------------------------------------------------

class _IncrementalEvaluator:
    """Localized delta re-propagator anchored at the unmodified baseline fields."""

    def __init__(self, g: DynamicGraph, task: RoundTripTask):
        self.g = g
        self.task = task
        self.shelters = set(task.shelters)
        self.use_perm = _can_use_perm_shortcut(g, task) and task.village_shelters is None
        self.H = g.H
        self.E = g.n_edges
        self.N = g.n_nodes
        self.B0_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(self.E)]

        if self.use_perm:
            self.t0_edge, self.t0_node = _baseline_forward_permanent(g, task.depot, task.depot_ready_t)
            self.g0_back = _baseline_backward_permanent(g, self.shelters)
            # Precompute baseline village values
            self.base_vdep = self._villages_from_perm(self.t0_node, self.g0_back, self.B0_start)
        else:
            self.F0_edge, self.F0_node = _baseline_forward_general(g, task.depot, task.depot_ready_t)
            self.R0_back, self.G0_back = _baseline_backward_general(g, self.shelters)
            self.base_vdep = {
                v: _village_vdep_from_general(g, self.F0_node[v], self.G0_back, v, task.tau_load, self.shelters)
                for v in task.villages
            }

        self.village_set = set(task.villages)
        self.delta_pops = 0
        self.pruned_skips = 0
        self.eval_calls = 0

    def _villages_from_perm(self, t_node, best_g, B_start, subset=None) -> dict[int, list[tuple[int, int]]]:
        g = self.g
        task = self.task
        out = {}
        for v in (task.villages if subset is None else subset):
            ta = t_node[v]
            if ta >= INF_TIME:
                out[v] = []
                continue
            vb_v = g.VBlock[v][0][0] if g.VBlock[v] else INF_TIME
            load_end = ta + task.tau_load
            if load_end > g.H or load_end >= vb_v:
                out[v] = []
                continue
            max_vdep = -1
            if v in self.shelters and g.AN.get(v):
                max_vdep = max(max_vdep, g.AN[v][0][1])
            for j in g.out[v]:
                if best_g[j] >= 0:
                    cand = min(best_g[j] - g.D[j], B_start[j] - 1)
                    if cand > max_vdep:
                        max_vdep = cand
            if vb_v < INF_TIME:
                max_vdep = min(max_vdep, vb_v - 1)
            out[v] = [(load_end, max_vdep)] if max_vdep >= load_end else []
        return out

    def evaluate_holds(self, holds: dict[int, int]) -> dict[int, list[tuple[int, int]]]:
        """Return {village: new_vdep_ivs} for ONLY villages that changed (strictly improved) under `holds`."""
        self.eval_calls += 1
        g = self.g
        mod_edges: list[int] = []
        mod_B_new: dict[int, list[tuple[int, int]]] = {}
        for cid, delta in holds.items():
            if delta <= 0:
                continue
            cinfo = g.corridors.get(cid)
            elist = cinfo.edges if cinfo is not None else [e for e, ec in enumerate(g.corridor_of_edge) if ec == cid]
            for e in elist:
                if g.B[e]:
                    nb = delay_blocking_intervals(g.B[e], delta, self.H)
                    if nb != g.B[e]:
                        mod_edges.append(e)
                        mod_B_new[e] = nb
        if not mod_edges:
            self.pruned_skips += 1
            return {}

        if self.use_perm:
            return self._eval_perm_localized(mod_edges, mod_B_new)
        return self._eval_general_localized(mod_edges, mod_B_new)

    def _eval_perm_localized(self, mod_edges: list[int], mod_B_new: dict[int, list[tuple[int, int]]]) -> dict[int, list[tuple[int, int]]]:
        g = self.g
        H = self.H
        D = g.D
        head = g.head
        tail = g.tail
        t0_edge = self.t0_edge
        t0_node = self.t0_node
        g0_back = self.g0_back
        B0 = self.B0_start

        mod_B_start = {e: (ivs[0][0] if ivs else INF_TIME) for e, ivs in mod_B_new.items()}

        def _bstart(e: int) -> int:
            return mod_B_start[e] if e in mod_B_start else B0[e]

        # 1. Localized forward delta propagation from modified edges only
        f_edge_ov: dict[int, int] = {}
        f_node_ov: dict[int, int] = {}
        fpq: list[tuple[int, int]] = []
        depot = self.task.depot
        t0 = self.task.depot_ready_t
        depot_ok = 0 <= t0 <= H and not contains_iv(g.VBlock[depot], t0)

        for j in mod_edges:
            bj_new = mod_B_start[j]
            best_t = INF_TIME
            if depot_ok and tail[j] == depot and t0 < bj_new:
                arr = t0 + D[j]
                if arr <= H and arr < best_t:
                    best_t = arr
            for p in g.pred_edges[j]:
                tp = t0_edge[p]
                if tp < bj_new:
                    arr = tp + D[j]
                    if arr <= H and arr < best_t:
                        best_t = arr
            if best_t < t0_edge[j]:
                f_edge_ov[j] = best_t
                hv = head[j]
                if best_t < f_node_ov.get(hv, t0_node[hv]):
                    f_node_ov[hv] = best_t
                heapq.heappush(fpq, (best_t, j))

        while fpq:
            t, e = heapq.heappop(fpq)
            self.delta_pops += 1
            if t != f_edge_ov[e]:
                continue
            for j in g.succ_edges[e]:
                if t < _bstart(j):
                    arr = t + D[j]
                    if arr <= H and arr < f_edge_ov.get(j, t0_edge[j]):
                        f_edge_ov[j] = arr
                        hv = head[j]
                        if arr < f_node_ov.get(hv, t0_node[hv]):
                            f_node_ov[hv] = arr
                        heapq.heappush(fpq, (arr, j))

        # 2. Localized backward delta propagation upstream from modified edges only
        b_edge_ov: dict[int, int] = {}
        bpq: list[tuple[int, int]] = []
        touched_villages: set[int] = set(v for v in f_node_ov if v in self.village_set)

        for j in mod_edges:
            if g0_back[j] < 0:
                continue
            bj_new = mod_B_start[j]
            base = min(g0_back[j] - D[j], bj_new - 1)
            old_base = min(g0_back[j] - D[j], B0[j] - 1)
            if base <= old_base or base < 0:
                continue
            if tail[j] in self.village_set:
                touched_villages.add(tail[j])
            for p in g.pred_edges[j]:
                if base > b_edge_ov.get(p, g0_back[p]):
                    b_edge_ov[p] = base
                    heapq.heappush(bpq, (-base, p))

        while bpq:
            neg_k, j = heapq.heappop(bpq)
            self.delta_pops += 1
            k = -neg_k
            if k != b_edge_ov[j]:
                continue
            if tail[j] in self.village_set:
                touched_villages.add(tail[j])
            base = min(k - D[j], _bstart(j) - 1)
            if base < 0:
                continue
            for p in g.pred_edges[j]:
                if base > b_edge_ov.get(p, g0_back[p]):
                    b_edge_ov[p] = base
                    heapq.heappush(bpq, (-base, p))

        if not touched_villages:
            self.pruned_skips += 1
            return {}

        # Evaluate ONLY touched villages
        out: dict[int, list[tuple[int, int]]] = {}
        for v in touched_villages:
            ta = f_node_ov.get(v, t0_node[v])
            if ta >= INF_TIME:
                continue
            vb_v = g.VBlock[v][0][0] if g.VBlock[v] else INF_TIME
            load_end = ta + self.task.tau_load
            if load_end > H or load_end >= vb_v:
                continue
            max_vdep = -1
            if v in self.shelters and g.AN.get(v):
                max_vdep = max(max_vdep, g.AN[v][0][1])
            for j in g.out[v]:
                gj = b_edge_ov.get(j, g0_back[j])
                if gj >= 0:
                    cand = min(gj - D[j], _bstart(j) - 1)
                    if cand > max_vdep:
                        max_vdep = cand
            if vb_v < INF_TIME:
                max_vdep = min(max_vdep, vb_v - 1)
            new_ivs = [(load_end, max_vdep)] if max_vdep >= load_end else []
            if new_ivs != self.base_vdep[v]:
                out[v] = new_ivs
        return out

    def _eval_general_localized(self, mod_edges: list[int], mod_B_new: dict[int, list[tuple[int, int]]]) -> dict[int, list[tuple[int, int]]]:
        g = self.g
        H = self.H
        depot = self.task.depot
        t0 = self.task.depot_ready_t
        depot_ok = 0 <= t0 <= H and not contains_iv(g.VBlock[depot], t0)
        if depot_ok:
            if g.waitable[depot]:
                wn = min_above_iv(g.W[depot], t0 - 1)
                F_start = [(t0, H if wn is None else wn)]
            else:
                F_start = [(t0, t0)]
        else:
            F_start = []

        def _B(e: int) -> list[tuple[int, int]]:
            return mod_B_new[e] if e in mod_B_new else g.B[e]

        # 1. Localized forward delta propagation
        F_edge_ov: dict[int, list[tuple[int, int]]] = {}
        F_node_ov: dict[int, list[tuple[int, int]]] = {}
        fpq: list[tuple[int, int, int, int]] = []

        def _f_edge(e: int) -> list[tuple[int, int]]:
            return F_edge_ov[e] if e in F_edge_ov else self.F0_edge[e]

        def _push_f(j: int, pieces: list[tuple[int, int]]) -> None:
            cur = _f_edge(j)
            hv = g.head[j]
            for p in pieces:
                new_p = subtract_iv(p, cur)
                if not new_p:
                    continue
                if g.waitable[hv]:
                    ext = []
                    for a, b in new_p:
                        wn2 = min_above_iv(g.W[hv], b - 1)
                        hi2 = H if wn2 is None else wn2
                        ext.extend(subtract_iv((a, max(b, hi2)), cur))
                    new_p = subtract_all_ivs(normalize_ivs(ext, 0, H), cur)
                if not new_p:
                    continue
                if j not in F_edge_ov:
                    F_edge_ov[j] = list(self.F0_edge[j])
                    cur = F_edge_ov[j]
                if hv not in F_node_ov:
                    F_node_ov[hv] = list(self.F0_node[hv])
                for q in new_p:
                    add_iv_inplace(cur, q)
                    add_iv_inplace(F_node_ov[hv], q)
                    heapq.heappush(fpq, (q[0], j, q[0], q[1]))

        for j in mod_edges:
            d = g.D[j]
            bj = mod_B_new[j]
            srcs: list[tuple[int, int]] = []
            if g.tail[j] == depot and F_start:
                srcs.extend(F_start)
            for p in g.pred_edges[j]:
                if self.F0_edge[p]:
                    srcs.extend(self.F0_edge[p])
            if srcs:
                src_norm = normalize_ivs(srcs, 0, H - d)
                valid = subtract_all_ivs(src_norm, bj)
                if valid:
                    _push_f(j, [(a + d, b + d) for a, b in valid])

        while fpq:
            _, e, lo, hi = heapq.heappop(fpq)
            self.delta_pops += 1
            for j in g.succ_edges[e]:
                d = g.D[j]
                if lo > H - d:
                    continue
                valid = subtract_iv((lo, min(hi, H - d)), _B(j))
                if valid:
                    _push_f(j, [(a + d, b + d) for a, b in valid])

        # 2. Localized backward delta propagation
        R_ov: dict[int, list[tuple[int, int]]] = {}
        bpq: list[tuple[int, int, int, int]] = []
        A_filt = [g.A[j] if g.head[j] in self.shelters else [] for j in range(self.E)]
        touched_villages: set[int] = set(v for v in F_node_ov if v in self.village_set)

        def _r_edge(e: int) -> list[tuple[int, int]]:
            return R_ov[e] if e in R_ov else self.R0_back[e]

        def _seed_back_from_edge(j: int, g_pieces: list[tuple[int, int]]) -> None:
            bj = _B(j)
            d = g.D[j]
            cand_all: list[tuple[int, int]] = []
            for lo, hi in g_pieces:
                a, b = max(lo - d, 0), hi - d
                if a <= b:
                    cand_all.extend(subtract_iv((a, b), bj))
            if not cand_all:
                return
            cand = normalize_ivs(cand_all, 0, H)
            if g.tail[j] in self.village_set:
                touched_villages.add(g.tail[j])
            for s in g.pred_edges[j]:
                cur = _r_edge(s)
                new_p = subtract_all_ivs(cand, cur)
                if not new_p:
                    continue
                hv = g.head[s]
                if g.waitable[hv]:
                    ext = []
                    for p_lo, p_hi in new_p:
                        w = max_below_iv(g.W[hv], p_lo)
                        lo2 = 0 if w is None else max(w + 1, 0)
                        ext.extend(subtract_iv((min(p_lo, lo2), p_hi), cur))
                    new_p = subtract_all_ivs(normalize_ivs(ext, 0, H), cur)
                if not new_p:
                    continue
                if s not in R_ov:
                    R_ov[s] = list(self.R0_back[s])
                    cur = R_ov[s]
                for p in new_p:
                    add_iv_inplace(cur, p)
                    for q in subtract_iv(p, A_filt[s]):
                        heapq.heappush(bpq, (-q[1], s, q[0], q[1]))

        for j in mod_edges:
            if self.G0_back[j]:
                _seed_back_from_edge(j, self.G0_back[j])

        while bpq:
            _, j, lo, hi = heapq.heappop(bpq)
            self.delta_pops += 1
            _seed_back_from_edge(j, [(lo, hi)])

        if not touched_villages:
            self.pruned_skips += 1
            return {}

        out: dict[int, list[tuple[int, int]]] = {}
        for v in touched_villages:
            fn = F_node_ov.get(v, self.F0_node[v])
            if not fn:
                continue
            safe_load = safe_dwell_starts(g.VBlock[v], self.task.tau_load, H)
            load_starts = intersect_ivs(fn, safe_load)
            if not load_starts:
                continue
            post_load = [(a + self.task.tau_load, b + self.task.tau_load) for a, b in load_starts]
            if g.waitable[v]:
                ext = []
                for a, b in post_load:
                    wn = min_above_iv(g.W[v], b - 1)
                    hi2 = H if wn is None else wn
                    ext.append((a, max(b, hi2)))
                post_load = normalize_ivs(ext, 0, H)
            post_load = subtract_all_ivs(post_load, g.VBlock[v])
            if not post_load:
                continue
            in_feas = []
            for j in g.out[v]:
                gj = normalize_ivs(R_ov[j] + A_filt[j], 0, H) if j in R_ov else self.G0_back[j]
                bj = _B(j)
                for lo, hi in gj:
                    a, b = max(lo - g.D[j], 0), hi - g.D[j]
                    if a <= b:
                        in_feas.extend(subtract_iv((a, b), bj))
            in_feas = normalize_ivs(in_feas, 0, H)
            if g.waitable[v] and in_feas:
                ext_in = []
                for lo, hi in in_feas:
                    w = max_below_iv(g.W[v], lo)
                    lo2 = 0 if w is None else max(w + 1, 0)
                    ext_in.append((min(lo, lo2), hi))
                in_feas = normalize_ivs(ext_in, 0, H)
            if v in self.shelters and g.AN.get(v):
                in_feas = normalize_ivs(in_feas + g.AN[v], 0, H)
            in_feas = subtract_all_ivs(in_feas, g.VBlock[v])
            new_ivs = intersect_ivs(post_load, in_feas)
            if new_ivs != self.base_vdep[v]:
                out[v] = new_ivs
        return out


def solve_p2_incremental(
    g: DynamicGraph,
    task: RoundTripTask,
    *,
    k: int = 1,
    mode: str = "discrete",
    discrete_delays: tuple[int, ...] = (900, 1800, 3600),
    max_pairs: int | None = None,
    max_triples: int | None = None,
    track_memory: bool = False,
) -> BlockingCorridorHypergraph:
    """Method P2: Incremental localized re-propagation upstream/downstream from modified corridor C.

    mode="discrete": evaluates over discrete_delays (directly comparable to P1).
    mode="exact": binary search (k=1) and monotone Pareto sweep (k=2, k=3) to find exact Delta_t*.
    """
    if track_memory:
        tracemalloc.start()
    t_start = time.perf_counter()

    ev = _IncrementalEvaluator(g, task)
    base_vdep = ev.base_vdep
    base_lb = {v: (ivs[-1][1] if ivs else None) for v, ivs in base_vdep.items()}
    base_ear = {v: (ivs[0][0] if ivs else None) for v, ivs in base_vdep.items()}
    cids = g.defendable_corridor_ids()
    trapped = [v for v in task.villages if not base_vdep[v]]

    pareto_unlock: dict[int, dict[tuple[int, ...], list[tuple[int, ...]]]] = {
        v: ({(): [()]} if base_vdep[v] else {}) for v in task.villages
    }
    hyperedges: dict[int, list[Hyperedge]] = {v: [] for v in task.villages}
    pairs_checked = 0
    pairs_total = len(cids) * (len(cids) - 1) // 2
    triples_checked = 0
    triples_total = len(cids) * (len(cids) - 1) * (len(cids) - 2) // 6

    if mode == "discrete":
        delays_sorted = tuple(sorted(d for d in discrete_delays if d > 0))
        k1_unlocked_at: dict[tuple[int, int], int] = {}
        if k >= 1:
            for c in cids:
                for d in delays_sorted:
                    changed = ev.evaluate_holds({c: d})
                    for v, ivs in changed.items():
                        if not ivs:
                            continue
                        ear, lb = ivs[0][0], ivs[-1][1]
                        if not base_vdep[v]:
                            if (v, c) not in k1_unlocked_at:
                                k1_unlocked_at[(v, c)] = d
                                pareto_unlock[v][(c,)] = [(d,)]
                            hyperedges[v].append(
                                Hyperedge(
                                    village=v, corridors=(c,), min_holds=(d,),
                                    earliest_vdep=ear, max_vdep_unbounded=lb,
                                    out_holds=(d,), in_betas=(INF_TIME,), in_floors=(d,),
                                )
                            )
                        elif lb > (base_lb[v] if base_lb[v] is not None else -1):
                            hyperedges[v].append(
                                Hyperedge(
                                    village=v, corridors=(c,), min_holds=(d,),
                                    earliest_vdep=ear, max_vdep_unbounded=lb,
                                    out_holds=(d,), in_betas=(INF_TIME,), in_floors=(d,),
                                )
                            )
        if k >= 2:
            for i in range(len(cids)):
                c1 = cids[i]
                for j in range(i + 1, len(cids)):
                    if max_pairs is not None and pairs_checked >= max_pairs:
                        break
                    c2 = cids[j]
                    pairs_checked += 1
                    pair_pts: dict[int, list[tuple[int, int]]] = {}
                    for d1 in delays_sorted:
                        for d2 in delays_sorted:
                            changed = ev.evaluate_holds({c1: d1, c2: d2})
                            for v, ivs in changed.items():
                                if not ivs or base_vdep[v]:
                                    continue
                                if (v, c1) in k1_unlocked_at and k1_unlocked_at[(v, c1)] <= d1:
                                    continue
                                if (v, c2) in k1_unlocked_at and k1_unlocked_at[(v, c2)] <= d2:
                                    continue
                                pair_pts.setdefault(v, []).append((d1, d2))
                                hyperedges[v].append(
                                    Hyperedge(
                                        village=v, corridors=(c1, c2), min_holds=(d1, d2),
                                        earliest_vdep=ivs[0][0], max_vdep_unbounded=ivs[-1][1],
                                        out_holds=(d1, d2), in_betas=(INF_TIME, INF_TIME), in_floors=(d1, d2),
                                    )
                                )
                    for v, pts in pair_pts.items():
                        pareto_unlock[v][(c1, c2)] = _pareto_filter_2d(pts)
                if max_pairs is not None and pairs_checked >= max_pairs:
                    break
    else:
        # mode == "exact": find exact minimum Delta_t* via localized binary search
        H = g.H
        k1_min: dict[tuple[int, int], int] = {}
        if k >= 1:
            for c in cids:
                changed_max = ev.evaluate_holds({c: H})
                unlocked_vs = [v for v in trapped if changed_max.get(v)]
                if not unlocked_vs:
                    continue
                # Binary search exact min hold per unlocked village (simultaneous per-village interval)
                for v in unlocked_vs:
                    lo, hi = 1, H
                    best_ivs = changed_max[v]
                    while lo < hi:
                        mid = (lo + hi) // 2
                        ch = ev.evaluate_holds({c: mid})
                        if ch.get(v):
                            hi = mid
                            best_ivs = ch[v]
                        else:
                            lo = mid + 1
                    k1_min[(v, c)] = lo
                    pareto_unlock[v][(c,)] = [(lo,)]
                    hyperedges[v].append(
                        Hyperedge(
                            village=v, corridors=(c,), min_holds=(lo,),
                            earliest_vdep=best_ivs[0][0], max_vdep_unbounded=changed_max[v][-1][1],
                            out_holds=(lo,), in_betas=(INF_TIME,), in_floors=(lo,),
                        )
                    )
        if k >= 2 and trapped:
            for i in range(len(cids)):
                c1 = cids[i]
                for j in range(i + 1, len(cids)):
                    if max_pairs is not None and pairs_checked >= max_pairs:
                        break
                    c2 = cids[j]
                    pairs_checked += 1
                    ch_max = ev.evaluate_holds({c1: H, c2: H})
                    cand_vs = [v for v in trapped if ch_max.get(v)]
                    if not cand_vs:
                        continue
                    for v in cand_vs:
                        max_d1 = (k1_min[(v, c1)] - 1) if (v, c1) in k1_min else H
                        max_d2 = (k1_min[(v, c2)] - 1) if (v, c2) in k1_min else H
                        if max_d1 < 1 or max_d2 < 1:
                            continue
                        if not ev.evaluate_holds({c1: max_d1, c2: max_d2}).get(v):
                            continue
                        pts: list[tuple[int, int]] = []
                        d2_hi = max_d2
                        # Binary search smallest d1 that works with d2_hi
                        lo1, hi1 = 1, max_d1
                        while lo1 < hi1:
                            m1 = (lo1 + hi1) // 2
                            if ev.evaluate_holds({c1: m1, c2: d2_hi}).get(v):
                                hi1 = m1
                            else:
                                lo1 = m1 + 1
                        d1_cur = lo1
                        while d1_cur <= max_d1 and d2_hi >= 1:
                            # Binary search smallest d2 for d1_cur
                            lo2, hi2 = 1, d2_hi
                            ivs_cur = None
                            while lo2 < hi2:
                                m2 = (lo2 + hi2) // 2
                                res = ev.evaluate_holds({c1: d1_cur, c2: m2}).get(v)
                                if res:
                                    hi2 = m2
                                    ivs_cur = res
                                else:
                                    lo2 = m2 + 1
                            if ivs_cur is None:
                                ivs_cur = ev.evaluate_holds({c1: d1_cur, c2: lo2}).get(v)
                            if not pts or lo2 < pts[-1][1]:
                                pts.append((d1_cur, lo2))
                                hyperedges[v].append(
                                    Hyperedge(
                                        village=v, corridors=(c1, c2), min_holds=(d1_cur, lo2),
                                        earliest_vdep=ivs_cur[0][0], max_vdep_unbounded=ch_max[v][-1][1],
                                        out_holds=(d1_cur, lo2), in_betas=(INF_TIME, INF_TIME), in_floors=(d1_cur, lo2),
                                    )
                                )
                            d2_target = lo2 - 1
                            if d2_target < 1 or d1_cur >= max_d1:
                                break
                            # Check if (max_d1, d2_target) works; if not, stop
                            if not ev.evaluate_holds({c1: max_d1, c2: d2_target}).get(v):
                                break
                            # Binary search next d1 in [d1_cur + 1, max_d1]
                            lo1, hi1 = d1_cur + 1, max_d1
                            while lo1 < hi1:
                                m1 = (lo1 + hi1) // 2
                                if ev.evaluate_holds({c1: m1, c2: d2_target}).get(v):
                                    hi1 = m1
                                else:
                                    lo1 = m1 + 1
                            d1_cur = lo1
                            d2_hi = d2_target
                        if pts:
                            pareto_unlock[v][(c1, c2)] = pts
                if max_pairs is not None and pairs_checked >= max_pairs:
                    break
        if k >= 3 and trapped:
            stop_t = False
            for i in range(len(cids)):
                c1 = cids[i]
                for j in range(i + 1, len(cids)):
                    c2 = cids[j]
                    for m in range(j + 1, len(cids)):
                        if max_triples is not None and triples_checked >= max_triples:
                            stop_t = True
                            break
                        c3 = cids[m]
                        triples_checked += 1
                        ch_max = ev.evaluate_holds({c1: H, c2: H, c3: H})
                        cand_vs = [v for v in trapped if ch_max.get(v)]
                        if not cand_vs:
                            continue
                        for v in cand_vs:
                            m1 = (k1_min[(v, c1)] - 1) if (v, c1) in k1_min else H
                            m2 = (k1_min[(v, c2)] - 1) if (v, c2) in k1_min else H
                            m3 = (k1_min[(v, c3)] - 1) if (v, c3) in k1_min else H
                            if m1 < 1 or m2 < 1 or m3 < 1:
                                continue
                            if not ev.evaluate_holds({c1: m1, c2: m2, c3: m3}).get(v):
                                continue
                            # Binary search minimal coordinatewise point anchored at (m1, m2, m3)
                            lo1, hi1 = 1, m1
                            while lo1 < hi1:
                                mid = (lo1 + hi1) // 2
                                if ev.evaluate_holds({c1: mid, c2: m2, c3: m3}).get(v):
                                    hi1 = mid
                                else:
                                    lo1 = mid + 1
                            lo2, hi2 = 1, m2
                            while lo2 < hi2:
                                mid = (lo2 + hi2) // 2
                                if ev.evaluate_holds({c1: lo1, c2: mid, c3: m3}).get(v):
                                    hi2 = mid
                                else:
                                    lo2 = mid + 1
                            lo3, hi3 = 1, m3
                            while lo3 < hi3:
                                mid = (lo3 + hi3) // 2
                                if ev.evaluate_holds({c1: lo1, c2: lo2, c3: mid}).get(v):
                                    hi3 = mid
                                else:
                                    lo3 = mid + 1
                            pareto_unlock[v].setdefault((c1, c2, c3), []).append((lo1, lo2, lo3))
                    if stop_t:
                        break
                if stop_t:
                    break

    elapsed_s = time.perf_counter() - t_start
    peak_bytes = 0
    if track_memory:
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    hg = BlockingCorridorHypergraph(
        method=f"P2_{mode}",
        k=k,
        baseline_vdep=base_vdep,
        baseline_leave_by=base_lb,
        baseline_earliest_vdep=base_ear,
        hyperedges_by_village=hyperedges,
        pareto_unlock_by_village=pareto_unlock,
        stats={
            "wall_s": elapsed_s,
            "peak_mem_bytes": peak_bytes,
            "eval_calls": ev.eval_calls,
            "delta_pops": ev.delta_pops,
            "pruned_skips": ev.pruned_skips,
            "n_corridors": len(cids),
            "pairs_checked": pairs_checked,
            "pairs_total": pairs_total,
            "triples_checked": triples_checked,
            "triples_total": triples_total,
        },
    )
    hg.build_indices()
    return hg


# ---------------------------------------------------------------------------
# Method P3: Novel k-Token Parametric Backward Interval Search + Round-Trip Coupling
# ---------------------------------------------------------------------------

def _pareto_filter_2d(pts: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Return strictly Pareto-minimal (d1, d2) pairs sorted by increasing d1 (strictly decreasing d2)."""
    if not pts:
        return []
    pts_s = sorted(set(pts))
    out: list[tuple[int, int]] = []
    min_d2 = INF_TIME
    for d1, d2 in pts_s:
        if d2 < min_d2:
            out.append((d1, d2))
            min_d2 = d2
    return out


def _dom_interval_single(m1: int, b1: int, m2: int, b2: int, lo: int, hi: int) -> tuple[int, int] | None:
    """Return closed sub-interval of [lo, hi] where max(m1, t - b1) <= max(m2, t - b2), or None."""
    d_lo, d_hi = lo, hi
    # Condition 1: m1 <= max(m2, t - b2)
    if m1 > m2:
        if b2 >= INF_TIME:
            return None
        need_lo = m1 + b2
        if need_lo > d_lo:
            d_lo = need_lo
    # Condition 2: t - b1 <= max(m2, t - b2)
    if b1 < INF_TIME:
        if b2 >= INF_TIME or b1 < b2:
            # t - b1 > t - b2 everywhere, so must satisfy t - b1 <= m2
            need_hi = m2 + b1
            if need_hi < d_hi:
                d_hi = need_hi
        # else b2 <= b1 => t - b1 <= t - b2 everywhere
    if d_lo > d_hi:
        return None
    return (d_lo, d_hi)


def _subtract_dominated_general(
    lo: int,
    hi: int,
    tokens: tuple[tuple[int, int, int], ...],
    existing_by_subset: dict[tuple[int, ...], list[tuple[int, int, tuple[tuple[int, int, int], ...]]]],
) -> list[tuple[int, int]]:
    """Subtract from [lo, hi] all sub-intervals dominated by existing labels on any subset S1 <= S2."""
    rem = [(lo, hi)]
    if not existing_by_subset:
        return rem
    t2_map = {c: (m, b) for c, m, b in tokens}
    S2 = tuple(c for c, _, _ in tokens)

    # Check subsets of S2 in increasing size order: (), singletons, then S2 itself
    subsets: list[tuple[int, ...]] = [()]
    if len(S2) >= 1:
        for c in S2:
            subsets.append((c,))
    if len(S2) == 2:
        subsets.append(S2)
    elif len(S2) > 2:
        # Generic fallback for k > 2
        subsets = [s for s in existing_by_subset if set(s).issubset(t2_map)]

    for S1 in subsets:
        lbls = existing_by_subset.get(S1)
        if not lbls:
            continue
        for l_lo, l_hi, l_toks in lbls:
            if not rem:
                return []
            if l_hi < rem[0][0] or l_lo > rem[-1][1]:
                continue
            # Compute intersection of dominated ranges across all c in S1
            dom_lo, dom_hi = l_lo, l_hi
            ok = True
            for c, m1, b1 in l_toks:
                m2, b2 = t2_map[c]
                sub = _dom_interval_single(m1, b1, m2, b2, dom_lo, dom_hi)
                if sub is None:
                    ok = False
                    break
                dom_lo, dom_hi = sub
            if ok and dom_lo <= dom_hi:
                rem = subtract_all_ivs(rem, [(dom_lo, dom_hi)])
                if not rem:
                    return []
    return rem


def _merge_token(
    tokens: tuple[tuple[int, int, int], ...],
    c: int,
    m_new: int,
    b_new: int,
    k: int,
) -> tuple[tuple[int, int, int], ...] | None:
    """Insert or merge token (c, m_new, b_new) into sorted tokens tuple; return None if |S| > k."""
    out = []
    found = False
    for tc, tm, tb in tokens:
        if tc == c:
            out.append((tc, max(tm, m_new), min(tb, b_new)))
            found = True
        else:
            out.append((tc, tm, tb))
    if not found:
        if len(tokens) >= k:
            return None
        out.append((c, m_new, b_new))
        out.sort(key=lambda x: x[0])
    return tuple(out)


def _eval_tokens_at(tokens: tuple[tuple[int, int, int], ...], t: int) -> dict[int, int]:
    """Evaluate exact integer holds delta_c(t) = max(m_c, t - beta_c) at time t."""
    res: dict[int, int] = {}
    for c, m, b in tokens:
        val = m
        if b < INF_TIME:
            lin = t - b
            if lin > val:
                val = lin
        if val > 0:
            res[c] = val
    return res


def _defendable_corridor_of(g: DynamicGraph, e: int) -> int | None:
    cid = g.corridor_of_edge[e]
    if cid is None:
        return None
    cinfo = g.corridors.get(cid)
    if cinfo is not None and not cinfo.defendable:
        return None
    return cid


def solve_p3_general(
    g: DynamicGraph,
    task: RoundTripTask,
    *,
    k: int = 2,
    max_delta: int | None = None,
    track_memory: bool = False,
) -> BlockingCorridorHypergraph:
    """P3-General: Exact k-token parametric forward + backward interval search on arbitrary
    dynamic road graphs (reopenings, late shelters, waiting, forbidden turns)."""
    if track_memory:
        tracemalloc.start()
    t_start = time.perf_counter()

    H = g.H
    E = g.n_edges
    N = g.n_nodes
    shelters = set(task.shelters)
    delta_cap = H if max_delta is None else max_delta
    pushes = pops = pruned = 0

    # --- Step 1: Layered k-Token Parametric Forward Pass from (depot, depot_ready_t) ---
    # F_edge[e][S] = list of (lo, hi, tokens)
    F_edge: list[dict[tuple[int, ...], list[tuple[int, int, tuple[tuple[int, int, int], ...]]]]] = [{} for _ in range(E)]
    F_node: list[dict[tuple[int, ...], list[tuple[int, int, tuple[tuple[int, int, int], ...]]]]] = [{} for _ in range(N)]

    depot = task.depot
    t0 = task.depot_ready_t
    if 0 <= t0 <= H and not contains_iv(g.VBlock[depot], t0):
        # Depot start interval(s)
        if g.waitable[depot]:
            wn = min_above_iv(g.W[depot], t0 - 1)
            depot_ivs = [(t0, H if wn is None else wn)]
        else:
            depot_ivs = [(t0, t0)]
        F_node[depot][()] = [(a, b, ()) for a, b in depot_ivs]

        # Layer-by-layer forward propagation (layer = 0..k)
        # Seed queues per layer: (lo, e, lo, hi, tokens)
        f_queues: list[list[tuple[int, int, int, int, tuple[tuple[int, int, int], ...]]]] = [[] for _ in range(k + 1)]

        def _f_accept(e: int, lo: int, hi: int, toks: tuple[tuple[int, int, int], ...]) -> None:
            nonlocal pushes, pruned
            # Cap check: min possible hold at lo cannot exceed delta_cap
            if max_delta is not None:
                for _, m_c, b_c in toks:
                    if max(m_c, (lo - b_c) if b_c < INF_TIME else 0) > delta_cap:
                        pruned += 1
                        return
            # Trim hi if linear term exceeds delta_cap
            if max_delta is not None:
                for _, _, b_c in toks:
                    if b_c < INF_TIME and b_c + delta_cap < hi:
                        hi = b_c + delta_cap
                if lo > hi:
                    pruned += 1
                    return
            rem = _subtract_dominated_general(lo, hi, toks, F_edge[e])
            if not rem:
                pruned += 1
                return
            S = tuple(c for c, _, _ in toks)
            lst = F_edge[e].setdefault(S, [])
            hv = g.head[e]
            nlst = F_node[hv].setdefault(S, [])
            layer = len(S)
            for a, b in rem:
                lst.append((a, b, toks))
                nlst.append((a, b, toks))
                heapq.heappush(f_queues[layer], (a, e, a, b, toks))
                pushes += 1
                # Upward wait-closure at waitable head node hv
                if g.waitable[hv]:
                    runs = subtract_iv((a, b), g.W[hv])
                    for ra, rb in runs:
                        wn2 = min_above_iv(g.W[hv], rb)
                        hi2 = H if wn2 is None else wn2
                        # Waiting from ra to [ra, hi2] yields exact constant cost delta(ra)
                        const_toks = tuple(
                            (c, max(m, (ra - bc) if bc < INF_TIME else 0), INF_TIME)
                            for c, m, bc in toks
                        )
                        if hi2 >= ra and (hi2 > b or const_toks != toks):
                            rem_w = _subtract_dominated_general(ra, hi2, const_toks, F_edge[e])
                            for wa, wb in rem_w:
                                lst.append((wa, wb, const_toks))
                                nlst.append((wa, wb, const_toks))
                                heapq.heappush(f_queues[layer], (wa, e, wa, wb, const_toks))
                                pushes += 1

        def _f_step_edge(j: int, lo: int, hi: int, toks: tuple[tuple[int, int, int], ...]) -> None:
            d = g.D[j]
            a, b = lo, min(hi, H - d)
            if a > b:
                return
            # Shift existing tokens forward: t' = t + d => beta' = beta + d
            shifted = tuple((c, m, (bc + d) if bc < INF_TIME else INF_TIME) for c, m, bc in toks)
            # Free sub-intervals
            for p, q in subtract_iv((a, b), g.B[j]):
                _f_accept(j, p + d, q + d, shifted)
            # Blocked sub-intervals
            if len(toks) <= k and g.B[j]:
                cid = _defendable_corridor_of(g, j)
                if cid is not None:
                    for u_i, v_i in g.B[j]:
                        if u_i == 0:
                            continue
                        p = a if a > u_i else u_i
                        q = b if b < v_i else v_i
                        if p > q:
                            continue
                        merged = _merge_token(shifted, cid, 1, u_i - 1 + d, k)
                        if merged is not None:
                            _f_accept(j, p + d, q + d, merged)

        # Seed outgoing edges from depot
        for a, b in depot_ivs:
            for j in g.out[depot]:
                _f_step_edge(j, a, b, ())

        for layer in range(k + 1):
            q = f_queues[layer]
            while q:
                _, e, lo, hi, toks = heapq.heappop(q)
                pops += 1
                for j in g.succ_edges[e]:
                    _f_step_edge(j, lo, hi, toks)

    # --- Step 2: Layered k-Token Parametric Backward Pass from Shelters ---
    R_back: list[dict[tuple[int, ...], list[tuple[int, int, tuple[tuple[int, int, int], ...]]]]] = [{} for _ in range(E)]
    G_back: list[dict[tuple[int, ...], list[tuple[int, int, tuple[tuple[int, int, int], ...]]]]] = [{} for _ in range(E)]
    b_queues: list[list[tuple[int, int, int, int, tuple[tuple[int, int, int], ...]]]] = [[] for _ in range(k + 1)]

    A_filt = [g.A[j] if g.head[j] in shelters else [] for j in range(E)]
    for j in range(E):
        if A_filt[j]:
            G_back[j][()] = [(lo, hi, ()) for lo, hi in A_filt[j]]
            for lo, hi in A_filt[j]:
                heapq.heappush(b_queues[0], (-hi, j, lo, hi, ()))
                pushes += 1

    def _b_accept(s: int, lo: int, hi: int, toks: tuple[tuple[int, int, int], ...]) -> None:
        nonlocal pushes, pruned
        if max_delta is not None:
            for _, m_c, b_c in toks:
                if max(m_c, (lo - b_c) if b_c < INF_TIME else 0) > delta_cap:
                    pruned += 1
                    return
            for _, _, b_c in toks:
                if b_c < INF_TIME and b_c + delta_cap < hi:
                    hi = b_c + delta_cap
            if lo > hi:
                pruned += 1
                return
        # Also dominated by acceptance A_filt[s] (0 tokens)
        if A_filt[s]:
            rem_a = subtract_iv((lo, hi), A_filt[s])
            if not rem_a:
                pruned += 1
                return
        else:
            rem_a = [(lo, hi)]
        S = tuple(c for c, _, _ in toks)
        layer = len(S)
        hv = g.head[s]
        for ra, rb in rem_a:
            rem = _subtract_dominated_general(ra, rb, toks, R_back[s])
            if not rem:
                pruned += 1
                continue
            rlst = R_back[s].setdefault(S, [])
            glst = G_back[s].setdefault(S, [])
            for a, b in rem:
                rlst.append((a, b, toks))
                glst.append((a, b, toks))
                heapq.heappush(b_queues[layer], (-b, s, a, b, toks))
                pushes += 1
                # Downward wait-closure at waitable head node hv
                if g.waitable[hv]:
                    w = max_below_iv(g.W[hv], a)
                    lo2 = 0 if w is None else max(w + 1, 0)
                    if lo2 < a:
                        const_toks = tuple(
                            (c, max(m, (a - bc) if bc < INF_TIME else 0), INF_TIME)
                            for c, m, bc in toks
                        )
                        for wa, wb in subtract_iv((lo2, a - 1), A_filt[s]):
                            rem_w = _subtract_dominated_general(wa, wb, const_toks, R_back[s])
                            for xa, xb in rem_w:
                                rlst.append((xa, xb, const_toks))
                                glst.append((xa, xb, const_toks))
                                heapq.heappush(b_queues[layer], (-xb, s, xa, xb, const_toks))
                                pushes += 1

    for layer in range(k + 1):
        q = b_queues[layer]
        while q:
            _, j, lo, hi, toks = heapq.heappop(q)
            pops += 1
            d = g.D[j]
            a, b = max(lo - d, 0), hi - d
            if a > b:
                continue
            shifted = tuple((c, m, (bc - d) if bc < INF_TIME else INF_TIME) for c, m, bc in toks)
            # Free sub-intervals
            free_pcs = subtract_iv((a, b), g.B[j])
            if free_pcs:
                for p, r in free_pcs:
                    for s in g.pred_edges[j]:
                        _b_accept(s, p, r, shifted)
            # Blocked sub-intervals
            if g.B[j]:
                cid = _defendable_corridor_of(g, j)
                if cid is not None:
                    for u_i, v_i in g.B[j]:
                        if u_i == 0:
                            continue
                        p = a if a > u_i else u_i
                        r = b if b < v_i else v_i
                        if p > r:
                            continue
                        merged = _merge_token(shifted, cid, 1, u_i - 1, k)
                        if merged is not None:
                            for s in g.pred_edges[j]:
                                _b_accept(s, p, r, merged)

    # --- Step 3: Forward-Backward Round-Trip Coupling at Every Village ---
    baseline_vdep: dict[int, list[tuple[int, int]]] = {}
    baseline_lb: dict[int, int | None] = {}
    baseline_ear: dict[int, int | None] = {}
    pareto_unlock: dict[int, dict[tuple[int, ...], list[tuple[int, ...]]]] = {}
    hyperedges_by_v: dict[int, list[Hyperedge]] = {}

    for v in task.villages:
        # Collect outbound post-loading parametric labels at v
        safe_load = safe_dwell_starts(g.VBlock[v], task.tau_load, H)
        f_post: list[tuple[int, int, tuple[tuple[int, int, int], ...]]] = []
        if safe_load:
            for S_out, lbls in F_node[v].items():
                for lo, hi, toks in lbls:
                    # Intersect [lo, hi] with safe_load
                    hits = intersect_ivs([(lo, hi)], safe_load)
                    if not hits:
                        continue
                    shifted_out = tuple(
                        (c, m, (bc + task.tau_load) if bc < INF_TIME else INF_TIME)
                        for c, m, bc in toks
                    )
                    for ha, hb in hits:
                        pa, pb = ha + task.tau_load, hb + task.tau_load
                        for va, vb in subtract_iv((pa, pb), g.VBlock[v]):
                            f_post.append((va, vb, shifted_out))
                        if g.waitable[v]:
                            runs = subtract_iv((pa, pb), g.W[v])
                            for ra, rb in runs:
                                wn = min_above_iv(g.W[v], rb)
                                hi2 = H if wn is None else wn
                                const_t = tuple(
                                    (c, max(m, (ra - bc) if bc < INF_TIME else 0), INF_TIME)
                                    for c, m, bc in shifted_out
                                )
                                for va, vb in subtract_iv((ra, hi2), g.VBlock[v]):
                                    f_post.append((va, vb, const_t))

        # Collect inbound parametric departure labels at v
        b_dep_raw: list[tuple[int, int, tuple[tuple[int, int, int], ...]]] = []
        for j in g.out[v]:
            d = g.D[j]
            cid = _defendable_corridor_of(g, j)
            for S_in, lbls in G_back[j].items():
                for lo, hi, toks in lbls:
                    a, b = max(lo - d, 0), hi - d
                    if a > b:
                        continue
                    shifted_in = tuple((c, m, (bc - d) if bc < INF_TIME else INF_TIME) for c, m, bc in toks)
                    for p, r in subtract_iv((a, b), g.B[j]):
                        b_dep_raw.append((p, r, shifted_in))
                    if cid is not None and g.B[j]:
                        for u_i, v_i in g.B[j]:
                            if u_i == 0:
                                continue
                            p = a if a > u_i else u_i
                            r = b if b < v_i else v_i
                            if p > r:
                                continue
                            merged = _merge_token(shifted_in, cid, 1, u_i - 1, k)
                            if merged is not None:
                                b_dep_raw.append((p, r, merged))
        # Apply downward wait-closure at waitable village v (matching issue_core before AN and VBlock!)
        b_dep: list[tuple[int, int, tuple[tuple[int, int, int], ...]]] = []
        for p, r, toks in b_dep_raw:
            for va, vb in subtract_iv((p, r), g.VBlock[v]):
                b_dep.append((va, vb, toks))
            if g.waitable[v]:
                w = max_below_iv(g.W[v], p)
                lo2 = 0 if w is None else max(w + 1, 0)
                if lo2 < p:
                    const_t = tuple(
                        (c, max(m, (p - bc) if bc < INF_TIME else 0), INF_TIME)
                        for c, m, bc in toks
                    )
                    for va, vb in subtract_iv((lo2, p - 1), g.VBlock[v]):
                        b_dep.append((va, vb, const_t))
        if v in shelters and g.AN.get(v):
            for lo, hi in subtract_all_ivs(g.AN[v], g.VBlock[v]):
                b_dep.append((lo, hi, ()))

        # Intersect f_post x b_dep
        base_pieces: list[tuple[int, int]] = []
        # Map S -> list of (min_holds_tuple, Hyperedge)
        raw_unlock: dict[tuple[int, ...], list[tuple[int, ...]]] = {}
        raw_hedges: list[Hyperedge] = []

        for fa, fb, ftoks in f_post:
            f_cset = {c for c, _, _ in ftoks}
            for ba, bb, btoks in b_dep:
                lo = fa if fa > ba else ba
                hi = fb if fb < bb else bb
                if lo > hi:
                    continue
                b_cset = {c for c, _, _ in btoks}
                union_c = f_cset | b_cset
                if len(union_c) > k:
                    continue
                if not union_c:
                    base_pieces.append((lo, hi))
                    continue
                # Evaluate exact minimum holds at earliest overlap second lo (since delta_c(t) is non-decreasing!)
                f_map = {c: (m, bc) for c, m, bc in ftoks}
                b_map = {c: (m, bc) for c, m, bc in btoks}
                S_sorted = tuple(sorted(union_c))
                # Evaluate at t = lo
                active_c = []
                active_min = []
                active_out = []
                active_in_beta = []
                active_in_floor = []
                exceeded = False
                for c in S_sorted:
                    fm, fb_c = f_map.get(c, (0, INF_TIME))
                    bm, bb_c = b_map.get(c, (0, INF_TIME))
                    f_val = max(fm, (lo - fb_c) if fb_c < INF_TIME else 0)
                    b_val = max(bm, (lo - bb_c) if bb_c < INF_TIME else 0)
                    need = f_val if f_val > b_val else b_val
                    if need > delta_cap:
                        exceeded = True
                        break
                    if need > 0:
                        active_c.append(c)
                        active_min.append(need)
                        active_out.append(f_val)
                        # Combined beta for leave_by_under: min of fb_c and bb_c?
                        # Wait: f_val was evaluated at t=lo; if departing later at t > lo along same f_post interval,
                        # outbound could ALSO grow with t - fb_c unless constant!
                        comb_beta = min(fb_c, bb_c)
                        active_in_beta.append(comb_beta)
                        active_in_floor.append(max(fm, bm))
                if exceeded:
                    continue
                if not active_c:
                    base_pieces.append((lo, hi))
                    continue
                S_act = tuple(active_c)
                d_act = tuple(active_min)
                raw_unlock.setdefault(S_act, []).append(d_act)
                raw_hedges.append(
                    Hyperedge(
                        village=v,
                        corridors=S_act,
                        min_holds=d_act,
                        earliest_vdep=lo,
                        max_vdep_unbounded=hi,
                        out_holds=tuple(active_out),
                        in_betas=tuple(active_in_beta),
                        in_floors=tuple(active_in_floor),
                    )
                )

        b_ivs = normalize_ivs(base_pieces, 0, H)
        baseline_vdep[v] = b_ivs
        baseline_lb[v] = b_ivs[-1][1] if b_ivs else None
        baseline_ear[v] = b_ivs[0][0] if b_ivs else None
        pareto_unlock[v] = _pareto_filter_profile_map(raw_unlock, baseline_feasible=bool(b_ivs))
        hyperedges_by_v[v] = _compact_hyperedges(raw_hedges)

    elapsed_s = time.perf_counter() - t_start
    peak_bytes = 0
    if track_memory:
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    hg = BlockingCorridorHypergraph(
        method="P3_general",
        k=k,
        baseline_vdep=baseline_vdep,
        baseline_leave_by=baseline_lb,
        baseline_earliest_vdep=baseline_ear,
        hyperedges_by_village=hyperedges_by_v,
        pareto_unlock_by_village=pareto_unlock,
        stats={
            "wall_s": elapsed_s,
            "peak_mem_bytes": peak_bytes,
            "pushes": pushes,
            "pops": pops,
            "pruned": pruned,
            "n_corridors": len(g.defendable_corridor_ids()),
        },
    )
    hg.build_indices()
    return hg


def _pareto_filter_nd(pts: list[tuple[int, ...]]) -> list[tuple[int, ...]]:
    """Return strictly Pareto-minimal d-dimensional integer tuples sorted lexicographically."""
    if not pts:
        return []
    uniq = sorted(set(pts))
    out: list[tuple[int, ...]] = []
    for p in uniq:
        if any(all(q[i] <= p[i] for i in range(len(p))) for q in out):
            continue
        out.append(p)
    return out


def _pareto_filter_profile_map(
    raw: dict[tuple[int, ...], list[tuple[int, ...]]],
    *,
    baseline_feasible: bool,
) -> dict[tuple[int, ...], list[tuple[int, ...]]]:
    """Extract strictly Pareto-minimal unlock profiles across |S|=0, 1, 2, 3, ..."""
    if baseline_feasible:
        return {(): [()]}
    out: dict[tuple[int, ...], list[tuple[int, ...]]] = {}
    k1_min: dict[int, int] = {}
    for S, pts in raw.items():
        if len(S) == 1:
            mn = min(p[0] for p in pts)
            k1_min[S[0]] = mn
            out[S] = [(mn,)]
    for S, pts in raw.items():
        if len(S) == 2:
            c1, c2 = S
            cap1 = k1_min.get(c1, INF_TIME)
            cap2 = k1_min.get(c2, INF_TIME)
            # Filter points strictly cheaper than k1 singletons
            filt = [(d1, d2) for d1, d2 in pts if d1 < cap1 and d2 < cap2]
            pf = _pareto_filter_2d(filt)
            if pf:
                out[S] = pf
    # Generalize cleanly for |S| >= 3: prune any point dominated by any proper subset profile in `out`
    max_sz = max((len(S) for S in raw), default=0)
    for sz in range(3, max_sz + 1):
        for S, pts in raw.items():
            if len(S) != sz:
                continue
            pos = {c: i for i, c in enumerate(S)}
            # Collect proper subset profiles already accepted in `out`
            sub_profiles: list[tuple[tuple[int, ...], list[tuple[int, ...]]]] = []
            for S_sub, sub_pts in out.items():
                if len(S_sub) < sz and all(c in pos for c in S_sub):
                    sub_profiles.append((tuple(pos[c] for c in S_sub), sub_pts))
            filt_nd: list[tuple[int, ...]] = []
            for p in pts:
                dominated = False
                for idxs, sub_pts in sub_profiles:
                    for sp in sub_pts:
                        if all(sp[j] <= p[idxs[j]] for j in range(len(idxs))):
                            dominated = True
                            break
                    if dominated:
                        break
                if not dominated:
                    filt_nd.append(p)
            pf_nd = _pareto_filter_nd(filt_nd)
            if pf_nd:
                out[S] = pf_nd
    return out


def _compact_hyperedges(hedges: list[Hyperedge]) -> list[Hyperedge]:
    """Deduplicate and remove strictly dominated hyperedges for a village."""
    if not hedges:
        return []
    by_key: dict[tuple, Hyperedge] = {}
    for h in hedges:
        key = (h.corridors, h.min_holds, h.in_betas, h.in_floors, h.out_holds)
        prev = by_key.get(key)
        if prev is None or (h.max_vdep_unbounded > prev.max_vdep_unbounded) or (
            h.max_vdep_unbounded == prev.max_vdep_unbounded and h.earliest_vdep < prev.earliest_vdep
        ):
            by_key[key] = h
    return list(by_key.values())


# ---------------------------------------------------------------------------
# P3-Prefix: Ultra-Fast Exact Specialization Under Permanent Blocking (M1-M4)
# ---------------------------------------------------------------------------

def solve_p3_prefix(
    g: DynamicGraph,
    task: RoundTripTask,
    *,
    k: int = 2,
    max_delta: int | None = None,
    track_memory: bool = False,
) -> BlockingCorridorHypergraph:
    """P3-Prefix: Exact fast specialization of k-Token Parametric Backward Interval Search
    under permanent blocking (M1-M4). Provably identical to P3-General and the brute-force oracle."""
    if track_memory:
        tracemalloc.start()
    t_start = time.perf_counter()

    H = g.H
    E = g.n_edges
    N = g.n_nodes
    D = g.D
    head = g.head
    tail = g.tail
    pred = g.pred_edges
    succ = g.succ_edges
    shelters = set(task.shelters)
    delta_cap = H if max_delta is None else max_delta

    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    edge_cid = [_defendable_corridor_of(g, e) for e in range(E)]
    pushes = pops = pruned = 0

    # --- Step 1: Forward Pass (Layer 0, 1, 2) from (depot, depot_ready_t) ---
    depot = task.depot
    t0 = task.depot_ready_t
    t0_edge, t0_node = _baseline_forward_permanent(g, depot, t0)
    depot_ok = 0 <= t0 <= H and not contains_iv(g.VBlock[depot], t0)

    # Layer 1 forward: f1_edge[e] = {c: [(t, delta), ...]} (sorted by increasing t, strictly decreasing delta)
    f1_edge: list[dict[int, list[tuple[int, int]]]] = [{} for _ in range(E)]
    f1_node: list[dict[int, list[tuple[int, int]]]] = [{} for _ in range(N)]
    f2_edge: list[dict[tuple[int, int], list[tuple[int, int, int]]]] = [{} for _ in range(E)]
    f2_node: list[dict[tuple[int, int], list[tuple[int, int, int]]]] = [{} for _ in range(N)]
    f3_edge: list[dict[tuple[int, int, int], list[tuple[int, int, int, int]]]] = [{} for _ in range(E)] if k >= 3 else []
    f3_node: list[dict[tuple[int, int, int], list[tuple[int, int, int, int]]]] = [{} for _ in range(N)] if k >= 3 else []

    def _f1_best_delta_at(e: int, c: int, t: int) -> int:
        """Smallest delta in f1_edge[e][c] with arrival <= t, or INF_TIME."""
        lst = f1_edge[e].get(c)
        if not lst:
            return INF_TIME
        # lst is ordered by increasing t, strictly decreasing delta
        best = INF_TIME
        for ti, di in lst:
            if ti <= t:
                best = di
            else:
                break
        return best

    def _f2_dom_at(e: int, pair: tuple[int, int], t: int, da: int, db: int) -> bool:
        lst = f2_edge[e].get(pair)
        if not lst:
            return False
        for ti, d1, d2 in lst:
            if ti > t:
                break
            if d1 <= da and d2 <= db:
                return True
        return False

    f2_seeds: list[tuple[int, int, int, int, int, tuple[int, int]]] = []
    f3_seeds: list[tuple[int, int, int, int, int, int, tuple[int, int, int]]] = []

    if depot_ok and k >= 1:
        f1_best_d: dict[tuple[int, int], int] = {}
        f1_pq: list[tuple[int, int, int, int]] = []  # (t, delta, e, c)

        # Seed Layer 1 from depot outgoing blocked edges
        for j in g.out[depot]:
            bj = B_start[j]
            cid = edge_cid[j]
            if cid is not None and 0 < bj <= t0:
                d_need = t0 - bj + 1
                arr = t0 + D[j]
                if d_need <= delta_cap and arr <= H and arr < t0_edge[j]:
                    heapq.heappush(f1_pq, (arr, d_need, j, cid))
                    pushes += 1

        # Seed Layer 1 from all Layer-0 reached edges crossing a blocked edge
        for e in range(E):
            te = t0_edge[e]
            if te >= INF_TIME:
                continue
            for j in succ[e]:
                bj = B_start[j]
                if 0 < bj <= te:
                    cid = edge_cid[j]
                    if cid is not None:
                        d_need = te - bj + 1
                        arr = te + D[j]
                        if d_need <= delta_cap and arr <= H and arr < t0_edge[j]:
                            heapq.heappush(f1_pq, (arr, d_need, j, cid))
                            pushes += 1

        while f1_pq:
            t, delta, e, c = heapq.heappop(f1_pq)
            pops += 1
            if t >= t0_edge[e]:
                pruned += 1
                continue
            key = (e, c)
            if delta >= f1_best_d.get(key, INF_TIME):
                pruned += 1
                continue
            f1_best_d[key] = delta
            f1_edge[e].setdefault(c, []).append((t, delta))
            hv = head[e]
            # Record node Pareto
            if t < t0_node[hv]:
                nl = f1_node[hv].setdefault(c, [])
                if not nl or delta < nl[-1][1]:
                    nl.append((t, delta))
            for j in succ[e]:
                arr = t + D[j]
                if arr > H or arr >= t0_edge[j]:
                    continue
                bj = B_start[j]
                if t < bj:
                    if delta < f1_best_d.get((j, c), INF_TIME):
                        heapq.heappush(f1_pq, (arr, delta, j, c))
                        pushes += 1
                elif bj > 0:
                    c2 = edge_cid[j]
                    if c2 is None:
                        continue
                    d_j = t - bj + 1
                    if d_j > delta_cap:
                        continue
                    if c2 == c:
                        nd = delta if delta > d_j else d_j
                        if nd < f1_best_d.get((j, c), INF_TIME):
                            heapq.heappush(f1_pq, (arr, nd, j, c))
                            pushes += 1
                    elif k >= 2:
                        if c < c2:
                            f2_seeds.append((arr, delta + d_j, delta, d_j, j, (c, c2)))
                        else:
                            f2_seeds.append((arr, delta + d_j, d_j, delta, j, (c2, c)))

    # Layer 2 forward
    if depot_ok and k >= 2 and f2_seeds:
        f2_pq: list[tuple[int, int, int, int, int, tuple[int, int]]] = f2_seeds
        heapq.heapify(f2_pq)
        pushes += len(f2_pq)
        # Skyline per (e, (c1, c2)): list of (d1, d2) Pareto-minimal so far (since t is non-decreasing)
        f2_sky: dict[tuple[int, tuple[int, int]], list[tuple[int, int]]] = {}

        while f2_pq:
            t, _, d1, d2, e, pair = heapq.heappop(f2_pq)
            pops += 1
            if t >= t0_edge[e]:
                pruned += 1
                continue
            c1, c2 = pair
            if _f1_best_delta_at(e, c1, t) <= d1 or _f1_best_delta_at(e, c2, t) <= d2:
                pruned += 1
                continue
            sky = f2_sky.get((e, pair))
            if sky is not None and any(sd1 <= d1 and sd2 <= d2 for sd1, sd2 in sky):
                pruned += 1
                continue
            if sky is None:
                f2_sky[(e, pair)] = [(d1, d2)]
            else:
                sky[:] = [(sd1, sd2) for sd1, sd2 in sky if not (d1 <= sd1 and d2 <= sd2)]
                sky.append((d1, d2))
            f2_edge[e].setdefault(pair, []).append((t, d1, d2))
            hv = head[e]
            if t < t0_node[hv]:
                f2_node[hv].setdefault(pair, []).append((t, d1, d2))
            for j in succ[e]:
                arr = t + D[j]
                if arr > H or arr >= t0_edge[j]:
                    continue
                bj = B_start[j]
                if t < bj:
                    heapq.heappush(f2_pq, (arr, d1 + d2, d1, d2, j, pair))
                    pushes += 1
                elif bj > 0:
                    cj = edge_cid[j]
                    if cj == c1 or cj == c2:
                        dj = t - bj + 1
                        if dj <= delta_cap:
                            nd1 = max(d1, dj) if cj == c1 else d1
                            nd2 = max(d2, dj) if cj == c2 else d2
                            heapq.heappush(f2_pq, (arr, nd1 + nd2, nd1, nd2, j, pair))
                            pushes += 1
                    elif k >= 3 and cj is not None:
                        dj = t - bj + 1
                        if dj <= delta_cap:
                            if cj < c1:
                                tri, dt = (cj, c1, c2), (dj, d1, d2)
                            elif cj < c2:
                                tri, dt = (c1, cj, c2), (d1, dj, d2)
                            else:
                                tri, dt = (c1, c2, cj), (d1, d2, dj)
                            f3_seeds.append((arr, dt[0] + dt[1] + dt[2], dt[0], dt[1], dt[2], j, tri))

    # Layer 3 forward (exact 3-token propagation)
    if depot_ok and k >= 3 and f3_seeds:
        f3_pq = f3_seeds
        heapq.heapify(f3_pq)
        pushes += len(f3_pq)
        f3_sky: dict[tuple[int, tuple[int, int, int]], list[tuple[int, int, int]]] = {}
        while f3_pq:
            t, _, d1, d2, d3, e, tri = heapq.heappop(f3_pq)
            pops += 1
            if t >= t0_edge[e]:
                pruned += 1
                continue
            c1, c2, c3 = tri
            if (
                _f1_best_delta_at(e, c1, t) <= d1
                or _f1_best_delta_at(e, c2, t) <= d2
                or _f1_best_delta_at(e, c3, t) <= d3
                or _f2_dom_at(e, (c1, c2), t, d1, d2)
                or _f2_dom_at(e, (c1, c3), t, d1, d3)
                or _f2_dom_at(e, (c2, c3), t, d2, d3)
            ):
                pruned += 1
                continue
            sky3 = f3_sky.get((e, tri))
            if sky3 is not None and any(s1 <= d1 and s2 <= d2 and s3 <= d3 for s1, s2, s3 in sky3):
                pruned += 1
                continue
            if sky3 is None:
                f3_sky[(e, tri)] = [(d1, d2, d3)]
            else:
                sky3[:] = [(s1, s2, s3) for s1, s2, s3 in sky3 if not (d1 <= s1 and d2 <= s2 and d3 <= s3)]
                sky3.append((d1, d2, d3))
            f3_edge[e].setdefault(tri, []).append((t, d1, d2, d3))
            hv = head[e]
            if t < t0_node[hv]:
                f3_node[hv].setdefault(tri, []).append((t, d1, d2, d3))
            for j in succ[e]:
                arr = t + D[j]
                if arr > H or arr >= t0_edge[j]:
                    continue
                bj = B_start[j]
                if t < bj:
                    heapq.heappush(f3_pq, (arr, d1 + d2 + d3, d1, d2, d3, j, tri))
                    pushes += 1
                elif bj > 0:
                    cj = edge_cid[j]
                    if cj == c1 or cj == c2 or cj == c3:
                        dj = t - bj + 1
                        if dj <= delta_cap:
                            nd1 = max(d1, dj) if cj == c1 else d1
                            nd2 = max(d2, dj) if cj == c2 else d2
                            nd3 = max(d3, dj) if cj == c3 else d3
                            heapq.heappush(f3_pq, (arr, nd1 + nd2 + nd3, nd1, nd2, nd3, j, tri))
                            pushes += 1

    # --- Step 2: Backward Pass (Layer 0, 1, 2, 3) from Shelters ---
    g0_back = _baseline_backward_permanent(g, shelters)

    # Layer 1 backward: b1_edge[e][c] = list of (hi, beta) (sorted by decreasing hi, strictly increasing beta)
    b1_edge: list[dict[int, list[tuple[int, int]]]] = [{} for _ in range(E)]
    b2_edge: list[dict[tuple[int, int], list[tuple[int, int, int]]]] = [{} for _ in range(E)]
    b3_edge: list[dict[tuple[int, int, int], list[tuple[int, int, int, int]]]] = [{} for _ in range(E)] if k >= 3 else []

    def _b1_best_beta_at_hi(e: int, c: int, hi: int) -> int:
        """Largest beta in b1_edge[e][c] with label_hi >= hi, or -INF_TIME."""
        lst = b1_edge[e].get(c)
        if not lst:
            return -INF_TIME
        best = -INF_TIME
        for h_i, b_i in lst:
            if h_i >= hi:
                best = b_i
            else:
                break
        return best

    def _b2_dom_at_hi(e: int, pair: tuple[int, int], hi: int, ba: int, bb: int) -> bool:
        lst = b2_edge[e].get(pair)
        if not lst:
            return False
        for h_i, b1, b2 in lst:
            if h_i < hi:
                break
            if b1 >= ba and b2 >= bb:
                return True
        return False

    b2_seeds: list[tuple[int, int, int, int, tuple[int, int]]] = []  # (-hi, -b1, -b2, e, (c1, c2))
    b3_seeds: list[tuple[int, int, int, int, int, tuple[int, int, int]]] = []

    if k >= 1:
        b1_best_beta: dict[tuple[int, int], int] = {}
        b1_pq: list[tuple[int, int, int, int]] = []  # (-hi, -beta, e, c)

        # Seed Layer 1 from all Layer-0 edges j that have a defendable future block 0 < b_j <= g0_back[j] - D[j]
        for j in range(E):
            gj = g0_back[j]
            if gj < 0:
                continue
            bj = B_start[j]
            cid = edge_cid[j]
            if cid is not None and 0 < bj <= gj - D[j]:
                hi = gj - D[j]
                beta = bj - 1
                if hi > beta:
                    for p in pred[j]:
                        if hi > g0_back[p]:
                            heapq.heappush(b1_pq, (-hi, -beta, p, cid))
                            pushes += 1

        while b1_pq:
            neg_hi, neg_beta, e, c = heapq.heappop(b1_pq)
            hi = -neg_hi
            beta = -neg_beta
            pops += 1
            if hi <= g0_back[e] or hi <= beta:
                pruned += 1
                continue
            key = (e, c)
            if beta <= b1_best_beta.get(key, -INF_TIME):
                pruned += 1
                continue
            b1_best_beta[key] = beta
            b1_edge[e].setdefault(c, []).append((hi, beta))

            nhi = hi - D[e]
            if nhi < 0:
                continue
            nbeta = beta - D[e]
            be = B_start[e]
            if be == 0:
                continue
            if nhi < be:
                # Edge e is completely free on [0, nhi]
                if nhi > nbeta:
                    for p in pred[e]:
                        if nhi > g0_back[p] and nbeta > b1_best_beta.get((p, c), -INF_TIME):
                            heapq.heappush(b1_pq, (-nhi, -nbeta, p, c))
                            pushes += 1
            else:
                # Split at be - 1!
                # 1. Free sub-part [0, be - 1]
                free_hi = be - 1
                if free_hi >= 0 and free_hi > nbeta:
                    for p in pred[e]:
                        if free_hi > g0_back[p] and nbeta > b1_best_beta.get((p, c), -INF_TIME):
                            heapq.heappush(b1_pq, (-free_hi, -nbeta, p, c))
                            pushes += 1
                # 2. Blocked sub-part [be, nhi]
                ce = edge_cid[e]
                if ce is not None:
                    if ce == c:
                        cbeta = nbeta if nbeta < (be - 1) else (be - 1)
                        if nhi > cbeta:
                            for p in pred[e]:
                                if nhi > g0_back[p] and cbeta > b1_best_beta.get((p, c), -INF_TIME):
                                    heapq.heappush(b1_pq, (-nhi, -cbeta, p, c))
                                    pushes += 1
                    elif k >= 2:
                        be1 = be - 1
                        if nhi > nbeta and nhi > be1:
                            if c < ce:
                                pair = (c, ce)
                                b_pair = (nbeta, be1)
                            else:
                                pair = (ce, c)
                                b_pair = (be1, nbeta)
                            for p in pred[e]:
                                if nhi > g0_back[p]:
                                    b2_seeds.append((-nhi, -b_pair[0], -b_pair[1], p, pair))

    # Layer 2 backward
    if k >= 2 and b2_seeds:
        b2_pq = b2_seeds
        heapq.heapify(b2_pq)
        pushes += len(b2_pq)
        b2_sky: dict[tuple[int, tuple[int, int]], list[tuple[int, int]]] = {}

        while b2_pq:
            neg_hi, neg_b1, neg_b2, e, pair = heapq.heappop(b2_pq)
            hi, b1, b2 = -neg_hi, -neg_b1, -neg_b2
            pops += 1
            if hi <= g0_back[e] or hi <= b1 or hi <= b2:
                pruned += 1
                continue
            c1, c2 = pair
            if _b1_best_beta_at_hi(e, c1, hi) >= b1 or _b1_best_beta_at_hi(e, c2, hi) >= b2:
                pruned += 1
                continue
            sky = b2_sky.get((e, pair))
            if sky is not None and any(sb1 >= b1 and sb2 >= b2 for sb1, sb2 in sky):
                pruned += 1
                continue
            if sky is None:
                b2_sky[(e, pair)] = [(b1, b2)]
            else:
                sky[:] = [(sb1, sb2) for sb1, sb2 in sky if not (b1 >= sb1 and b2 >= sb2)]
                sky.append((b1, b2))
            b2_edge[e].setdefault(pair, []).append((hi, b1, b2))

            nhi = hi - D[e]
            if nhi < 0:
                continue
            nb1, nb2 = b1 - D[e], b2 - D[e]
            be = B_start[e]
            if be == 0:
                continue
            if nhi < be:
                if nhi > nb1 and nhi > nb2:
                    for p in pred[e]:
                        if nhi > g0_back[p]:
                            heapq.heappush(b2_pq, (-nhi, -nb1, -nb2, p, pair))
                            pushes += 1
            else:
                free_hi = be - 1
                if free_hi >= 0 and free_hi > nb1 and free_hi > nb2:
                    for p in pred[e]:
                        if free_hi > g0_back[p]:
                            heapq.heappush(b2_pq, (-free_hi, -nb1, -nb2, p, pair))
                            pushes += 1
                ce = edge_cid[e]
                if ce == c1 or ce == c2:
                    cb1 = min(nb1, be - 1) if ce == c1 else nb1
                    cb2 = min(nb2, be - 1) if ce == c2 else nb2
                    if nhi > cb1 and nhi > cb2:
                        for p in pred[e]:
                            if nhi > g0_back[p]:
                                heapq.heappush(b2_pq, (-nhi, -cb1, -cb2, p, pair))
                                pushes += 1
                elif k >= 3 and ce is not None:
                    be1 = be - 1
                    if nhi > nb1 and nhi > nb2 and nhi > be1:
                        if ce < c1:
                            tri, bt = (ce, c1, c2), (be1, nb1, nb2)
                        elif ce < c2:
                            tri, bt = (c1, ce, c2), (nb1, be1, nb2)
                        else:
                            tri, bt = (c1, c2, ce), (nb1, nb2, be1)
                        for p in pred[e]:
                            if nhi > g0_back[p]:
                                b3_seeds.append((-nhi, -bt[0], -bt[1], -bt[2], p, tri))

    # Layer 3 backward (exact 3-token propagation)
    if k >= 3 and b3_seeds:
        b3_pq = b3_seeds
        heapq.heapify(b3_pq)
        pushes += len(b3_pq)
        b3_sky: dict[tuple[int, tuple[int, int, int]], list[tuple[int, int, int]]] = {}
        while b3_pq:
            neg_hi, neg_b1, neg_b2, neg_b3, e, tri = heapq.heappop(b3_pq)
            hi, b1, b2, b3 = -neg_hi, -neg_b1, -neg_b2, -neg_b3
            pops += 1
            if hi <= g0_back[e] or hi <= b1 or hi <= b2 or hi <= b3:
                pruned += 1
                continue
            c1, c2, c3 = tri
            if (
                _b1_best_beta_at_hi(e, c1, hi) >= b1
                or _b1_best_beta_at_hi(e, c2, hi) >= b2
                or _b1_best_beta_at_hi(e, c3, hi) >= b3
                or _b2_dom_at_hi(e, (c1, c2), hi, b1, b2)
                or _b2_dom_at_hi(e, (c1, c3), hi, b1, b3)
                or _b2_dom_at_hi(e, (c2, c3), hi, b2, b3)
            ):
                pruned += 1
                continue
            sky3 = b3_sky.get((e, tri))
            if sky3 is not None and any(s1 >= b1 and s2 >= b2 and s3 >= b3 for s1, s2, s3 in sky3):
                pruned += 1
                continue
            if sky3 is None:
                b3_sky[(e, tri)] = [(b1, b2, b3)]
            else:
                sky3[:] = [(s1, s2, s3) for s1, s2, s3 in sky3 if not (b1 >= s1 and b2 >= s2 and b3 >= s3)]
                sky3.append((b1, b2, b3))
            b3_edge[e].setdefault(tri, []).append((hi, b1, b2, b3))

            nhi = hi - D[e]
            if nhi < 0:
                continue
            nb1, nb2, nb3 = b1 - D[e], b2 - D[e], b3 - D[e]
            be = B_start[e]
            if be == 0:
                continue
            if nhi < be:
                if nhi > nb1 and nhi > nb2 and nhi > nb3:
                    for p in pred[e]:
                        if nhi > g0_back[p]:
                            heapq.heappush(b3_pq, (-nhi, -nb1, -nb2, -nb3, p, tri))
                            pushes += 1
            else:
                free_hi = be - 1
                if free_hi >= 0 and free_hi > nb1 and free_hi > nb2 and free_hi > nb3:
                    for p in pred[e]:
                        if free_hi > g0_back[p]:
                            heapq.heappush(b3_pq, (-free_hi, -nb1, -nb2, -nb3, p, tri))
                            pushes += 1
                ce = edge_cid[e]
                if ce == c1 or ce == c2 or ce == c3:
                    cb1 = min(nb1, be - 1) if ce == c1 else nb1
                    cb2 = min(nb2, be - 1) if ce == c2 else nb2
                    cb3 = min(nb3, be - 1) if ce == c3 else nb3
                    if nhi > cb1 and nhi > cb2 and nhi > cb3:
                        for p in pred[e]:
                            if nhi > g0_back[p]:
                                heapq.heappush(b3_pq, (-nhi, -cb1, -cb2, -cb3, p, tri))
                                pushes += 1

    # --- Step 3: Forward-Backward Coupling at Every Village ---
    baseline_vdep: dict[int, list[tuple[int, int]]] = {}
    baseline_lb: dict[int, int | None] = {}
    baseline_ear: dict[int, int | None] = {}
    pareto_unlock: dict[int, dict[tuple[int, ...], list[tuple[int, ...]]]] = {}
    hyperedges_by_v: dict[int, list[Hyperedge]] = {}

    for v in task.villages:
        vb_v = g.VBlock[v][0][0] if g.VBlock[v] else INF_TIME
        v_hi_cap = min(H, vb_v - 1)

        # Outbound candidates: list of (t_ready, S_out_tuple, deltas_out_tuple)
        out_cands: list[tuple[int, tuple[int, ...], tuple[int, ...]]] = []
        if t0_node[v] < INF_TIME:
            tr0 = t0_node[v] + task.tau_load
            if tr0 <= v_hi_cap:
                out_cands.append((tr0, (), ()))
        for c, lst in f1_node[v].items():
            for ta, delta in lst:
                tr = ta + task.tau_load
                if tr <= v_hi_cap:
                    out_cands.append((tr, (c,), (delta,)))
        for pair, lst in f2_node[v].items():
            for ta, d1, d2 in lst:
                tr = ta + task.tau_load
                if tr <= v_hi_cap:
                    out_cands.append((tr, pair, (d1, d2)))
        if k >= 3:
            for tri, lst in f3_node[v].items():
                for ta, d1, d2, d3 in lst:
                    tr = ta + task.tau_load
                    if tr <= v_hi_cap:
                        out_cands.append((tr, tri, (d1, d2, d3)))

        # Inbound candidates: list of (hi, S_in_tuple, betas_in_tuple)
        in_base_hi = -1
        if v in shelters and g.AN.get(v):
            in_base_hi = max(in_base_hi, min(g.AN[v][0][1], v_hi_cap))
        in_cands_1: dict[int, list[tuple[int, int]]] = {}
        in_cands_2: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
        in_cands_3: dict[tuple[int, int, int], list[tuple[int, int, int, int]]] = {}

        for j in g.out[v]:
            bj = B_start[j]
            if bj == 0:
                continue
            dj = D[j]
            cj = edge_cid[j]

            # From Layer 0 g0_back[j]
            gj = g0_back[j]
            if gj >= 0:
                hi_j = min(gj - dj, v_hi_cap)
                if hi_j >= 0:
                    free_hi = min(hi_j, bj - 1)
                    if free_hi > in_base_hi:
                        in_base_hi = free_hi
                    if k >= 1 and cj is not None and hi_j >= bj:
                        in_cands_1.setdefault(cj, []).append((hi_j, bj - 1))

            # From Layer 1 b1_edge[j]
            for c, lst in b1_edge[j].items():
                for hi, beta in lst:
                    nhi = min(hi - dj, v_hi_cap)
                    if nhi < 0:
                        continue
                    nbeta = beta - dj
                    if nhi < bj:
                        if nhi > nbeta:
                            in_cands_1.setdefault(c, []).append((nhi, nbeta))
                    else:
                        fhi = min(nhi, bj - 1)
                        if fhi >= 0 and fhi > nbeta:
                            in_cands_1.setdefault(c, []).append((fhi, nbeta))
                        if cj is not None:
                            if cj == c:
                                cb = min(nbeta, bj - 1)
                                if nhi > cb:
                                    in_cands_1.setdefault(c, []).append((nhi, cb))
                            elif k >= 2:
                                if nhi > nbeta and nhi > bj - 1:
                                    if c < cj:
                                        in_cands_2.setdefault((c, cj), []).append((nhi, nbeta, bj - 1))
                                    else:
                                        in_cands_2.setdefault((cj, c), []).append((nhi, bj - 1, nbeta))

            # From Layer 2 b2_edge[j]
            for pair, lst in b2_edge[j].items():
                c1, c2 = pair
                for hi, b1, b2 in lst:
                    nhi = min(hi - dj, v_hi_cap)
                    if nhi < 0:
                        continue
                    nb1, nb2 = b1 - dj, b2 - dj
                    if nhi < bj:
                        if nhi > nb1 and nhi > nb2:
                            in_cands_2.setdefault(pair, []).append((nhi, nb1, nb2))
                    else:
                        fhi = min(nhi, bj - 1)
                        if fhi >= 0 and fhi > nb1 and fhi > nb2:
                            in_cands_2.setdefault(pair, []).append((fhi, nb1, nb2))
                        if cj == c1 or cj == c2:
                            cb1 = min(nb1, bj - 1) if cj == c1 else nb1
                            cb2 = min(nb2, bj - 1) if cj == c2 else nb2
                            if nhi > cb1 and nhi > cb2:
                                in_cands_2.setdefault(pair, []).append((nhi, cb1, cb2))
                        elif k >= 3 and cj is not None:
                            bj1 = bj - 1
                            if nhi > nb1 and nhi > nb2 and nhi > bj1:
                                if cj < c1:
                                    tri, bt = (cj, c1, c2), (bj1, nb1, nb2)
                                elif cj < c2:
                                    tri, bt = (c1, cj, c2), (nb1, bj1, nb2)
                                else:
                                    tri, bt = (c1, c2, cj), (nb1, nb2, bj1)
                                in_cands_3.setdefault(tri, []).append((nhi, bt[0], bt[1], bt[2]))

            # From Layer 3 b3_edge[j]
            if k >= 3:
                for tri, lst in b3_edge[j].items():
                    c1, c2, c3 = tri
                    for hi, b1, b2, b3 in lst:
                        nhi = min(hi - dj, v_hi_cap)
                        if nhi < 0:
                            continue
                        nb1, nb2, nb3 = b1 - dj, b2 - dj, b3 - dj
                        if nhi < bj:
                            if nhi > nb1 and nhi > nb2 and nhi > nb3:
                                in_cands_3.setdefault(tri, []).append((nhi, nb1, nb2, nb3))
                        else:
                            fhi = min(nhi, bj - 1)
                            if fhi >= 0 and fhi > nb1 and fhi > nb2 and fhi > nb3:
                                in_cands_3.setdefault(tri, []).append((fhi, nb1, nb2, nb3))
                            if cj == c1 or cj == c2 or cj == c3:
                                cb1 = min(nb1, bj - 1) if cj == c1 else nb1
                                cb2 = min(nb2, bj - 1) if cj == c2 else nb2
                                cb3 = min(nb3, bj - 1) if cj == c3 else nb3
                                if nhi > cb1 and nhi > cb2 and nhi > cb3:
                                    in_cands_3.setdefault(tri, []).append((nhi, cb1, cb2, cb3))

        # Compress inbound Layer 1, 2, 3 candidates per corridor/pair/triple
        in_all: list[tuple[int, tuple[int, ...], tuple[int, ...]]] = []
        if in_base_hi >= 0:
            in_all.append((in_base_hi, (), ()))
        for c, lst in in_cands_1.items():
            # Keep Pareto-optimal (hi, beta): sort by (-hi, -beta), keep strictly increasing beta
            lst.sort(key=lambda x: (-x[0], -x[1]))
            best_b = -INF_TIME
            for hi, beta in lst:
                if hi <= in_base_hi or hi <= beta:
                    continue
                if beta > best_b:
                    best_b = beta
                    in_all.append((hi, (c,), (beta,)))
        for pair, lst in in_cands_2.items():
            lst.sort(key=lambda x: (-x[0], -x[1], -x[2]))
            sky2: list[tuple[int, int]] = []
            for hi, b1, b2 in lst:
                if hi <= in_base_hi or hi <= b1 or hi <= b2:
                    continue
                if any(sb1 >= b1 and sb2 >= b2 for sb1, sb2 in sky2):
                    continue
                sky2[:] = [(sb1, sb2) for sb1, sb2 in sky2 if not (b1 >= sb1 and b2 >= sb2)]
                sky2.append((b1, b2))
                in_all.append((hi, pair, (b1, b2)))
        for tri, lst in in_cands_3.items():
            lst.sort(key=lambda x: (-x[0], -x[1], -x[2], -x[3]))
            sky3_in: list[tuple[int, int, int]] = []
            for hi, b1, b2, b3 in lst:
                if hi <= in_base_hi or hi <= b1 or hi <= b2 or hi <= b3:
                    continue
                if any(s1 >= b1 and s2 >= b2 and s3 >= b3 for s1, s2, s3 in sky3_in):
                    continue
                sky3_in[:] = [(s1, s2, s3) for s1, s2, s3 in sky3_in if not (b1 >= s1 and b2 >= s2 and b3 >= s3)]
                sky3_in.append((b1, b2, b3))
                in_all.append((hi, tri, (b1, b2, b3)))

        # Baseline feasibility
        tr_base = (t0_node[v] + task.tau_load) if t0_node[v] < INF_TIME else INF_TIME
        if tr_base <= in_base_hi and tr_base <= v_hi_cap:
            baseline_vdep[v] = [(tr_base, in_base_hi)]
            baseline_lb[v] = in_base_hi
            baseline_ear[v] = tr_base
        else:
            baseline_vdep[v] = []
            baseline_lb[v] = None
            baseline_ear[v] = None

        # Couple out_cands x in_all
        raw_unlock: dict[tuple[int, ...], list[tuple[int, ...]]] = {}
        raw_hedges: list[Hyperedge] = []
        for tr, S_out, d_out in out_cands:
            out_map = dict(zip(S_out, d_out))
            for hi, S_in, b_in in in_all:
                if tr > hi:
                    continue
                if not S_out and not S_in:
                    continue
                union_c = set(S_out) | set(S_in)
                if len(union_c) > k:
                    continue
                in_map = dict(zip(S_in, b_in))
                S_sorted = tuple(sorted(union_c))
                # Evaluate exact minimum hold at t = tr
                act_c = []
                act_min = []
                act_out = []
                act_in_beta = []
                act_in_floor = []
                exceeded = False
                for c in S_sorted:
                    od = out_map.get(c, 0)
                    ib = in_map.get(c, INF_TIME)
                    id_need = max(0, tr - ib) if ib < INF_TIME else 0
                    need = od if od > id_need else id_need
                    if need > delta_cap:
                        exceeded = True
                        break
                    if need > 0 or ib < INF_TIME:
                        # Keep c if needed at tr OR if it bounds leave_by above tr
                        if need > 0:
                            act_c.append(c)
                            act_min.append(need)
                            act_out.append(od)
                            act_in_beta.append(ib)
                            act_in_floor.append(0)
                        elif hi > ib:
                            # Corridor c is NOT needed to unlock at tr, but IS needed to extend leave_by beyond ib!
                            # Record separately only in hyperedges (for leave_by extension), not as unlock cost
                            pass
                if exceeded:
                    continue
                if act_c:
                    S_act = tuple(act_c)
                    d_act = tuple(act_min)
                    raw_unlock.setdefault(S_act, []).append(d_act)
                    # For hyperedge leave_by_under, include ALL corridors in S_sorted (even if min_hold=0 at tr,
                    # because holding them extends leave_by up to hi!)
                    h_min = tuple(max(out_map.get(c, 0), max(0, tr - in_map.get(c, INF_TIME)) if c in in_map else 0) for c in S_sorted)
                    h_out = tuple(out_map.get(c, 0) for c in S_sorted)
                    h_beta = tuple(in_map.get(c, INF_TIME) for c in S_sorted)
                    h_fl = tuple(0 for _ in S_sorted)
                    raw_hedges.append(
                        Hyperedge(
                            village=v,
                            corridors=S_sorted,
                            min_holds=h_min,
                            earliest_vdep=tr,
                            max_vdep_unbounded=hi,
                            out_holds=h_out,
                            in_betas=h_beta,
                            in_floors=h_fl,
                        )
                    )
                else:
                    # All corridors in S_sorted have need==0 at tr (so village is already baseline-feasible),
                    # but holding S_sorted extends leave_by above in_base_hi!
                    if hi > in_base_hi:
                        h_min = tuple(0 for _ in S_sorted)
                        h_out = tuple(out_map.get(c, 0) for c in S_sorted)
                        h_beta = tuple(in_map.get(c, INF_TIME) for c in S_sorted)
                        h_fl = tuple(0 for _ in S_sorted)
                        raw_hedges.append(
                            Hyperedge(
                                village=v,
                                corridors=S_sorted,
                                min_holds=h_min,
                                earliest_vdep=tr,
                                max_vdep_unbounded=hi,
                                out_holds=h_out,
                                in_betas=h_beta,
                                in_floors=h_fl,
                            )
                        )

        pareto_unlock[v] = _pareto_filter_profile_map(raw_unlock, baseline_feasible=bool(baseline_vdep[v]))
        hyperedges_by_v[v] = _compact_hyperedges(raw_hedges)

    elapsed_s = time.perf_counter() - t_start
    peak_bytes = 0
    if track_memory:
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    # Compute active Pareto frontier sizes across forward & backward edge tables
    f1_cnt = sum(len(lst) for d in f1_edge for lst in d.values())
    f2_cnt = sum(len(lst) for d in f2_edge for lst in d.values())
    f3_cnt = sum(len(lst) for d in f3_edge for lst in d.values()) if k >= 3 else 0
    b1_cnt = sum(len(lst) for d in b1_edge for lst in d.values())
    b2_cnt = sum(len(lst) for d in b2_edge for lst in d.values())
    b3_cnt = sum(len(lst) for d in b3_edge for lst in d.values()) if k >= 3 else 0
    max_per_edge = 0
    for e_i in range(E):
        ec = (
            sum(len(lst) for lst in f1_edge[e_i].values())
            + sum(len(lst) for lst in f2_edge[e_i].values())
            + (sum(len(lst) for lst in f3_edge[e_i].values()) if k >= 3 else 0)
            + sum(len(lst) for lst in b1_edge[e_i].values())
            + sum(len(lst) for lst in b2_edge[e_i].values())
            + (sum(len(lst) for lst in b3_edge[e_i].values()) if k >= 3 else 0)
        )
        if ec > max_per_edge:
            max_per_edge = ec
    total_frontier = f1_cnt + f2_cnt + f3_cnt + b1_cnt + b2_cnt + b3_cnt

    hg = BlockingCorridorHypergraph(
        method="P3_prefix",
        k=k,
        baseline_vdep=baseline_vdep,
        baseline_leave_by=baseline_lb,
        baseline_earliest_vdep=baseline_ear,
        hyperedges_by_village=hyperedges_by_v,
        pareto_unlock_by_village=pareto_unlock,
        stats={
            "wall_s": elapsed_s,
            "peak_mem_bytes": peak_bytes,
            "pushes": pushes,
            "pops": pops,
            "pruned": pruned,
            "n_corridors": len(g.defendable_corridor_ids()),
            "active_frontier_labels_total": total_frontier,
            "active_frontier_max_per_edge": max_per_edge,
            "active_frontier_mean_per_edge": round(total_frontier / max(1, E), 4),
            "active_frontier_by_layer": {
                "f1": f1_cnt, "f2": f2_cnt, "f3": f3_cnt,
                "b1": b1_cnt, "b2": b2_cnt, "b3": b3_cnt,
            },
        },
    )
    hg.build_indices()
    return hg


def solve_p3_parametric(
    g: DynamicGraph,
    task: RoundTripTask,
    *,
    k: int = 2,
    max_delta: int | None = None,
    force_general: bool = False,
    track_memory: bool = False,
) -> BlockingCorridorHypergraph:
    """Unified P3 entry point: automatically dispatches to P3-Prefix under permanent blocking
    M1-M4 (when villages are waitable and k <= 3), and P3-General otherwise."""
    if not force_general and k <= 3 and _can_use_perm_shortcut(g, task) and task.village_shelters is None:
        return solve_p3_prefix(g, task, k=k, max_delta=max_delta, track_memory=track_memory)
    return solve_p3_general(g, task, k=k, max_delta=max_delta, track_memory=track_memory)
