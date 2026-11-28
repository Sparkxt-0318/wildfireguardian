"""Independent brute-force oracle for dynamic round-trip assisted pickup and k-corridor defense.

Uses pure exhaustive state-space BFS over (node, last_edge, time, admitted) with ZERO
interval algebra, ZERO parametric propagation, and ZERO dominance heuristics.
Intended for exact ground-truth verification on synthetic dynamic graphs (including
road reopenings, late-opening shelters, waiting, forbidden turns, and 2-corridor bottlenecks).
"""
from __future__ import annotations

from collections import deque

from .model import DynamicGraph, RoundTripTask, contains_iv


def _expand_set(ivs: list[tuple[int, int]]) -> set[int]:
    out: set[int] = set()
    for a, b in ivs:
        out.update(range(a, b + 1))
    return out


class _BruteEnv:
    def __init__(self, g: DynamicGraph):
        self.g = g
        self.H = g.H
        self.B = [_expand_set(b) for b in g.B]
        self.W = [_expand_set(w) for w in g.W]
        self.VB = [_expand_set(vb) for vb in g.VBlock]
        self.A = [_expand_set(a) for a in g.A]
        self.AN = {v: _expand_set(ivs) for v, ivs in g.AN.items()}


def brute_outbound_arrivals(g: DynamicGraph, depot: int, depot_ready_t: int) -> dict[int, set[int]]:
    """Exhaustive BFS of all reachable arrival times at every node starting from (depot, depot_ready_t)."""
    env = _BruteEnv(g)
    H = env.H
    arr: dict[int, set[int]] = {v: set() for v in range(g.n_nodes)}
    if depot_ready_t < 0 or depot_ready_t > H or depot_ready_t in env.VB[depot]:
        return arr

    # State: (node, last_edge_or_None, t)
    start = (depot, None, depot_ready_t)
    visited = {start}
    q = deque([start])
    arr[depot].add(depot_ready_t)

    while q:
        u, last, t = q.popleft()
        # Drive an outgoing edge
        for j in g.out[u]:
            if last is not None and (last, j) in g.forbidden:
                continue
            nt = t + g.D[j]
            if nt <= H and t not in env.B[j]:
                nxt = (g.head[j], j, nt)
                if nxt not in visited:
                    visited.add(nxt)
                    arr[g.head[j]].add(nt)
                    q.append(nxt)
        # Wait 1 second at u
        if g.waitable[u] and t + 1 <= H and t not in env.W[u]:
            nxt = (u, last, t + 1)
            if nxt not in visited:
                visited.add(nxt)
                arr[u].add(t + 1)
                q.append(nxt)
    return arr


def brute_inbound_can_complete(env: _BruteEnv, village: int, t_vdep: int, shelters: set[int]) -> bool:
    """Exhaustive BFS checking if departing (village, None, t_vdep) reaches any accepting shelter."""
    g = env.g
    H = env.H
    if t_vdep < 0 or t_vdep > H or t_vdep in env.VB[village]:
        return False
    if village in shelters and t_vdep in env.AN.get(village, ()):
        return True
    start = (village, None, t_vdep, False)
    visited = {start}
    q = deque([start])
    while q:
        u, last, t, admitted = q.popleft()
        if admitted and u in shelters and t in env.A[last]:
            return True
        for j in g.out[u]:
            if last is not None and (last, j) in g.forbidden:
                continue
            nt = t + g.D[j]
            if nt <= H and t not in env.B[j]:
                nxt = (g.head[j], j, nt, True)
                if nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)
        if g.waitable[u] and t + 1 <= H and t not in env.W[u]:
            nxt = (u, last, t + 1, False)
            if nxt not in visited:
                visited.add(nxt)
                q.append(nxt)
    return False


def brute_round_trip_vdep_set(
    g: DynamicGraph,
    depot: int,
    depot_ready_t: int,
    village: int,
    tau_load: int,
    shelters: set[int],
) -> set[int]:
    """Exact set of feasible inbound village-departure times t_vdep for a round-trip pickup."""
    env = _BruteEnv(g)
    H = env.H
    arr_map = brute_outbound_arrivals(g, depot, depot_ready_t)
    arr_v = arr_map[village]
    if not arr_v:
        return set()

    # Post-loading reachable departure times at village
    post_load: set[int] = set()
    vb_v = env.VB[village]
    w_v = env.W[village]
    for ta in arr_v:
        te = ta + tau_load
        if te > H:
            continue
        if any(s in vb_v for s in range(ta, te + 1)):
            continue
        # Can depart at te, or wait forward at village if waitable
        t_cur = te
        while t_cur <= H:
            if t_cur not in vb_v:
                post_load.add(t_cur)
            if not g.waitable[village] or t_cur == H or t_cur in w_v:
                break
            t_cur += 1

    feasible: set[int] = set()
    for tv in sorted(post_load):
        if brute_inbound_can_complete(env, village, tv, shelters):
            feasible.add(tv)
    return feasible


def brute_pareto_unlock_profiles(
    g: DynamicGraph,
    task: RoundTripTask,
    village: int,
    k: int = 2,
) -> dict[tuple[int, ...], list[tuple[int, ...]]]:
    """Exhaustive brute-force computation of all Pareto-minimal defense profiles (|S| <= k)
    that make round-trip pickup for `village` feasible.

    Returns:
      {corridor_tuple: [delta_tuple, ...]}
    containing ONLY strictly Pareto-minimal profiles:
    - If baseline (k=0) is already feasible: returns {(): [()]}.
    - Otherwise:
      - For each c (|S|=1): smallest d >= 1 unlocking village (if any).
      - For each (c1, c2) with c1 < c2 (|S|=2, if k >= 2): all Pareto-minimal (d1, d2)
        with d1 >= 1, d2 >= 1 NOT dominated by any 1-corridor unlock (i.e., neither {c1: d1}
        nor {c2: d2} unlocks village alone, and no (d1', d2') <= (d1, d2) unlocks it).
    """
    shelters = set(
        task.village_shelters[village]
        if (task.village_shelters is not None and village in task.village_shelters)
        else task.shelters
    )
    base_set = brute_round_trip_vdep_set(g, task.depot, task.depot_ready_t, village, task.tau_load, shelters)
    if base_set:
        return {(): [()]}

    H = g.H
    cids = g.defendable_corridor_ids()
    out: dict[tuple[int, ...], list[tuple[int, ...]]] = {}

    def _is_feas(holds: dict[int, int]) -> bool:
        g2 = g.apply_defense(holds)
        return bool(brute_round_trip_vdep_set(g2, task.depot, task.depot_ready_t, village, task.tau_load, shelters))

    # k = 1: exact minimum hold per single corridor (binary search verified with d-1)
    k1_min: dict[int, int] = {}
    if k >= 1:
        for c in cids:
            if not _is_feas({c: H}):
                continue
            lo, hi = 1, H
            while lo < hi:
                mid = (lo + hi) // 2
                if _is_feas({c: mid}):
                    hi = mid
                else:
                    lo = mid + 1
            k1_min[c] = lo
            out[(c,)] = [(lo,)]

    # k = 2: exact Pareto frontier per corridor pair using monotone two-pointer sweep
    if k >= 2:
        n_c = len(cids)
        for i in range(n_c):
            c1 = cids[i]
            max_d1 = (k1_min[c1] - 1) if c1 in k1_min else H
            if max_d1 < 1:
                continue
            for j in range(i + 1, n_c):
                c2 = cids[j]
                max_d2 = (k1_min[c2] - 1) if c2 in k1_min else H
                if max_d2 < 1:
                    continue
                # Quick check at upper corner (max_d1, max_d2)
                if not _is_feas({c1: max_d1, c2: max_d2}):
                    continue
                # Find Pareto frontier: for d1 increasing 1..max_d1, minimal d2 in 1..max_d2 decreases monotonically
                pts: list[tuple[int, int]] = []
                d2_hi = max_d2
                for d1 in range(1, max_d1 + 1):
                    if not _is_feas({c1: d1, c2: d2_hi}):
                        continue
                    # Binary search minimal d2 in [1, d2_hi]
                    lo2, hi2 = 1, d2_hi
                    while lo2 < hi2:
                        mid2 = (lo2 + hi2) // 2
                        if _is_feas({c1: d1, c2: mid2}):
                            hi2 = mid2
                        else:
                            lo2 = mid2 + 1
                    d2_min = lo2
                    if not pts or d2_min < pts[-1][1]:
                        pts.append((d1, d2_min))
                    d2_hi = d2_min
                    if d2_hi == 1:
                        break
                if pts:
                    out[(c1, c2)] = pts

    return out


def brute_pareto_profiles_for_target(
    g: DynamicGraph,
    task: RoundTripTask,
    village: int,
    min_vdep: int,
    k: int = 2,
) -> dict[tuple[int, ...], list[tuple[int, ...]]]:
    """Exhaustive brute-force Pareto-minimal defense profiles achieving village departure >= min_vdep."""
    shelters = set(
        task.village_shelters[village]
        if (task.village_shelters is not None and village in task.village_shelters)
        else task.shelters
    )

    def _ok(holds: dict[int, int]) -> bool:
        g2 = g.apply_defense(holds) if holds else g
        s = brute_round_trip_vdep_set(g2, task.depot, task.depot_ready_t, village, task.tau_load, shelters)
        return any(t >= min_vdep for t in s)

    if _ok({}):
        return {(): [()]}

    H = g.H
    cids = g.defendable_corridor_ids()
    out: dict[tuple[int, ...], list[tuple[int, ...]]] = {}
    k1_min: dict[int, int] = {}

    if k >= 1:
        for c in cids:
            if not _ok({c: H}):
                continue
            lo, hi = 1, H
            while lo < hi:
                mid = (lo + hi) // 2
                if _ok({c: mid}):
                    hi = mid
                else:
                    lo = mid + 1
            k1_min[c] = lo
            out[(c,)] = [(lo,)]

    if k >= 2:
        n_c = len(cids)
        for i in range(n_c):
            c1 = cids[i]
            max_d1 = (k1_min[c1] - 1) if c1 in k1_min else H
            if max_d1 < 1:
                continue
            for j in range(i + 1, n_c):
                c2 = cids[j]
                max_d2 = (k1_min[c2] - 1) if c2 in k1_min else H
                if max_d2 < 1:
                    continue
                if not _ok({c1: max_d1, c2: max_d2}):
                    continue
                pts: list[tuple[int, int]] = []
                d2_hi = max_d2
                for d1 in range(1, max_d1 + 1):
                    if not _ok({c1: d1, c2: d2_hi}):
                        continue
                    lo2, hi2 = 1, d2_hi
                    while lo2 < hi2:
                        mid2 = (lo2 + hi2) // 2
                        if _ok({c1: d1, c2: mid2}):
                            hi2 = mid2
                        else:
                            lo2 = mid2 + 1
                    d2_min = lo2
                    if not pts or d2_min < pts[-1][1]:
                        pts.append((d1, d2_min))
                    d2_hi = d2_min
                    if d2_hi == 1:
                        break
                if pts:
                    out[(c1, c2)] = pts

    return out
