"""Experiment 16: Implicit Backward Reachability vs. Time-Expanded Networks,
Lossless & Conservative Community Contraction, and Shared-Traffic Leave-By Shifts.

All reachability, contraction, multi-unit flow, CTM queue, and closed-loop physical
replay outputs are strictly model outputs on reconstructed fire timing in simulated
scenarios. Never claims real-world lives saved.

Terminology (PROJECT_MASTER_CONTEXT.md Section 2.2):
- Roads are "blocked" (never "closed" or "cut off").
- Safe periods are "time intervals" (never "windows").
- Deadlines are "leave-by" times; margins are "safety buffers".
"""
from __future__ import annotations

import heapq
import math
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

import numpy as np

from .model import INF_TIME, DynamicGraph


# ---------------------------------------------------------------------------
# Step 1: Compact Reachability Problem & Exact Solvers (Implicit vs. TEN)
# ---------------------------------------------------------------------------

@dataclass
class StaticReachabilityProblem:
    """Compact flat/CSR representation shared identically by implicit and explicit TEN solvers.

    `state_mode == "node"`:
        States `0 .. n_nodes - 1` are road nodes; state `sink_state = n_nodes` is super-sink.
        Provably bit-exact whenever no non-U-turn forbidden turns exist and either U-turns are
        unrestricted or shelters have uniform self-admission.
    `state_mode == "edge"`:
        States `0 .. n_orig_edges - 1` represent entering directed edge `e` at `tail[e]`;
        state `sink_state = n_orig_edges` is super-sink. Provably bit-exact under arbitrary
        turn restrictions (matching `src/solvers.py` and `research/evacuation_evidence/explicit.py`).
    """

    state_mode: str  # "node" or "edge"
    shelter_self_admit: bool
    n_nodes: int
    n_orig_edges: int
    n_states: int
    sink_state: int
    H_s: int
    dt_s: int
    t_steps: int  # discrete time indices 0 .. t_steps - 1

    # State-graph directed arcs (u_state -> v_state), length n_arcs
    arc_u: np.ndarray          # int32
    arc_v: np.ndarray          # int32
    arc_d: np.ndarray          # int32 (in steps)
    arc_blk: np.ndarray        # int32 (exclusive upper step bound: valid for t_step < arc_blk)
    arc_orig_edge: np.ndarray  # int32 (original directed edge index `e`)

    # Reverse CSR adjacency indexed by v_state
    rev_indptr: np.ndarray     # int32, len n_states + 1
    rev_arc_idx: np.ndarray    # int32
    rev_u: np.ndarray          # int32
    rev_d: np.ndarray          # int32
    rev_blk: np.ndarray        # int32

    # Forward CSR adjacency indexed by u_state
    fwd_indptr: np.ndarray     # int32, len n_states + 1
    fwd_arc_idx: np.ndarray    # int32

    # Base blocking arrays in step units
    edge_tail: np.ndarray      # int32, len n_orig_edges
    edge_head: np.ndarray      # int32, len n_orig_edges
    edge_blk_step: np.ndarray  # int32, len n_orig_edges
    edge_a_step: np.ndarray    # int32, len n_orig_edges (-1 if not a shelter-entry edge)
    edge_d_step: np.ndarray    # int32, len n_orig_edges
    node_vblk_step: np.ndarray # int32, len n_nodes
    node_an_step: np.ndarray   # int32, len n_nodes (-1 unless shelter self-admitted)
    node_out_edges: list[list[int]]
    node_inc_edges: list[list[int]]

    # Mapping from original edge to arc indices for O(1) incremental updates
    orig_edge_to_arcs: list[list[int]]

    # Exact explicit space-time size diagnostics
    explicit_states_total: int
    explicit_arcs_total: int
    build_s: float = 0.0


@dataclass
class ReachabilityResult:
    """Output of a prefix-monotone backward reachability solver."""

    method: str
    state_mode: str
    H_s: int
    dt_s: int
    t_steps: int
    node_leave_by: np.ndarray        # int64, len n_nodes, in seconds (-1 if infeasible)
    state_leave_by_step: np.ndarray  # int32, len n_states, in step units (-1 if infeasible)
    build_s: float
    solve_s: float
    total_s: float
    n_states_touched: int
    n_relaxations: int
    explicit_states_total: int
    explicit_arcs_total: int
    best_out_arc: np.ndarray | None = None


def _is_uturn(g: DynamicGraph, e1: int, e2: int) -> bool:
    if g.reverse_edge[e1] == e2:
        return True
    return g.tail[e1] == g.head[e2] and g.head[e1] == g.tail[e2]


def _extract_node_leave_by_sec(
    prob: StaticReachabilityProblem,
    state_steps: np.ndarray,
    node_an_step: np.ndarray,
) -> np.ndarray:
    """Extract per-node leave-by seconds from state leave-by steps."""
    N = prob.n_nodes
    if prob.state_mode == "node":
        ns = np.maximum(state_steps[:N], node_an_step)
        return np.where(ns >= 0, ns.astype(np.int64) * prob.dt_s, -1)

    # Edge-state mode: node leave-by is max over outgoing edges (and shelter AN self-admission)
    ns = node_an_step.copy()
    if prob.n_orig_edges > 0:
        edge_steps = state_steps[: prob.n_orig_edges]
        valid = edge_steps >= 0
        if np.any(valid):
            np.maximum.at(ns, prob.edge_tail[valid], edge_steps[valid])
    return np.where(ns >= 0, ns.astype(np.int64) * prob.dt_s, -1)


def build_reachability_problem(
    g: DynamicGraph,
    shelters: Sequence[int],
    *,
    H: int | None = None,
    dt: int = 1,
    B_override: Sequence[int] | None = None,
    V_override: Sequence[int] | None = None,
    shelter_self_admit: bool = True,
    state_mode: str = "auto",
) -> StaticReachabilityProblem:
    """Build the compact static/CSR reachability problem shared by implicit and TEN solvers."""
    t0 = time.perf_counter()
    if dt < 1:
        raise ValueError(f"dt must be >= 1, got {dt}")
    if state_mode not in ("auto", "node", "edge"):
        raise ValueError(f"Invalid state_mode={state_mode!r}")
    H_eff = int(g.H if H is None else min(int(H), int(g.H)))
    if H_eff < 0:
        raise ValueError(f"H must be >= 0, got {H_eff}")
    t_steps = H_eff // dt + 1
    N = g.n_nodes
    E = g.n_edges
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}

    edge_tail = np.asarray(g.tail, dtype=np.int32)
    edge_head = np.asarray(g.head, dtype=np.int32)
    edge_d_step = np.empty(E, dtype=np.int32)
    edge_blk_step = np.empty(E, dtype=np.int32)
    edge_a_step = np.full(E, -1, dtype=np.int32)
    node_vblk_step = np.empty(N, dtype=np.int32)
    node_an_step = np.full(N, -1, dtype=np.int32)

    V_raw = [
        int(V_override[u]) if V_override is not None else (g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME)
        for u in range(N)
    ]
    for u in range(N):
        vs = V_raw[u]
        if vs >= INF_TIME or vs > H_eff:
            node_vblk_step[u] = t_steps
        elif vs <= 0:
            node_vblk_step[u] = 0
        else:
            node_vblk_step[u] = min(t_steps, vs // dt)

    for e in range(E):
        d_s = int(g.D[e])
        edge_d_step[e] = 0 if d_s == 0 else (d_s + dt - 1) // dt
        bs = int(B_override[e]) if B_override is not None else (g.B[e][0][0] if g.B[e] else INF_TIME)
        if bs >= INF_TIME or bs > H_eff:
            edge_blk_step[e] = t_steps
        elif bs <= 0:
            edge_blk_step[e] = 0
        else:
            edge_blk_step[e] = min(t_steps, bs // dt)

        hv = g.head[e]
        if hv in sh_set and g.A[e]:
            a_hi = min(int(g.A[e][-1][1]), H_eff)
            v_hv = V_raw[hv]
            if v_hv < INF_TIME:
                a_hi = min(a_hi, v_hv - 1)
            if a_hi >= 0:
                edge_a_step[e] = min(t_steps - 1, a_hi // dt)

    for u in sh_set:
        an_hi = -1
        an_ivs = g.AN.get(u)
        if an_ivs:
            an_hi = min(int(an_ivs[-1][1]), H_eff)
        elif shelter_self_admit:
            # Physically, starting already at a shelter admits up to max incoming A[e]
            inc_a_raw = [int(g.A[e][-1][1]) for e in g.inc[u] if g.A[e]]
            if inc_a_raw:
                an_hi = min(max(inc_a_raw), H_eff)
        if an_hi >= 0:
            v_u = V_raw[u]
            if v_u < INF_TIME:
                an_hi = min(an_hi, v_u - 1)
            if an_hi >= 0:
                node_an_step[u] = min(t_steps - 1, an_hi // dt)

    # Decide exact state representation ("node" vs "edge")
    if state_mode == "auto":
        has_non_uturn = False
        has_uturn_forb = False
        for e1, e2 in g.forbidden:
            if _is_uturn(g, e1, e2):
                has_uturn_forb = True
            else:
                has_non_uturn = True
                break
        if has_non_uturn:
            chosen_mode = "edge"
        elif has_uturn_forb:
            # Node mode is provably bit-exact with U-turn-only restrictions iff every shelter
            # with incoming admission has uniform A[e] covered by node_an_step[s].
            needs_edge = False
            for s in sh_set:
                inc_a = [int(edge_a_step[e]) for e in g.inc[s] if int(edge_a_step[e]) >= 0]
                if inc_a and int(node_an_step[s]) < max(inc_a):
                    needs_edge = True
                    break
            chosen_mode = "edge" if needs_edge else "node"
        else:
            chosen_mode = "node"
    else:
        chosen_mode = state_mode

    arc_u_l: list[int] = []
    arc_v_l: list[int] = []
    arc_d_l: list[int] = []
    arc_blk_l: list[int] = []
    arc_oe_l: list[int] = []
    orig_edge_to_arcs: list[list[int]] = [[] for _ in range(E)]

    tail = g.tail
    head = g.head

    if chosen_mode == "node":
        n_states = N + 1
        sink_state = N
        for e in range(E):
            u = tail[e]
            v = head[e]
            d_st = int(edge_d_step[e])
            b_st = int(edge_blk_step[e])
            vu_st = int(node_vblk_step[u])
            vv_st = int(node_vblk_step[v])
            eff_blk = min(b_st, vu_st, vv_st - d_st, t_steps - d_st)
            if eff_blk < 0:
                eff_blk = 0

            aidx = len(arc_u_l)
            arc_u_l.append(u)
            arc_v_l.append(v)
            arc_d_l.append(d_st)
            arc_blk_l.append(eff_blk)
            arc_oe_l.append(e)
            orig_edge_to_arcs[e].append(aidx)

            a_sh = int(edge_a_step[e])
            if a_sh >= 0:
                eff_sh = min(b_st, vu_st, a_sh - d_st + 1)
                if eff_sh < 0:
                    eff_sh = 0
                aidx2 = len(arc_u_l)
                arc_u_l.append(u)
                arc_v_l.append(sink_state)
                arc_d_l.append(d_st)
                arc_blk_l.append(eff_sh)
                arc_oe_l.append(e)
                orig_edge_to_arcs[e].append(aidx2)
    else:
        # Exact directed-edge state graph: state `e` = ready to enter directed edge `e`
        n_states = E + 1
        sink_state = E
        succ = g.succ_edges
        for e in range(E):
            u = tail[e]
            v = head[e]
            d_st = int(edge_d_step[e])
            b_st = int(edge_blk_step[e])
            vu_st = int(node_vblk_step[u])
            vv_st = int(node_vblk_step[v])
            eff_blk = min(b_st, vu_st, vv_st - d_st, t_steps - d_st)
            if eff_blk < 0:
                eff_blk = 0

            for e_next in succ[e]:
                aidx = len(arc_u_l)
                arc_u_l.append(e)
                arc_v_l.append(e_next)
                arc_d_l.append(d_st)
                arc_blk_l.append(eff_blk)
                arc_oe_l.append(e)
                orig_edge_to_arcs[e].append(aidx)

            a_sh = int(edge_a_step[e])
            if a_sh >= 0:
                eff_sh = min(b_st, vu_st, a_sh - d_st + 1)
                if eff_sh < 0:
                    eff_sh = 0
                aidx2 = len(arc_u_l)
                arc_u_l.append(e)
                arc_v_l.append(sink_state)
                arc_d_l.append(d_st)
                arc_blk_l.append(eff_sh)
                arc_oe_l.append(e)
                orig_edge_to_arcs[e].append(aidx2)

    arc_u = np.asarray(arc_u_l, dtype=np.int32)
    arc_v = np.asarray(arc_v_l, dtype=np.int32)
    arc_d = np.asarray(arc_d_l, dtype=np.int32)
    arc_blk = np.asarray(arc_blk_l, dtype=np.int32)
    arc_orig_edge = np.asarray(arc_oe_l, dtype=np.int32)

    rev_counts = np.bincount(arc_v, minlength=n_states)
    rev_indptr = np.zeros(n_states + 1, dtype=np.int32)
    np.cumsum(rev_counts, out=rev_indptr[1:])
    rev_order = np.argsort(arc_v, kind="mergesort").astype(np.int32)
    rev_u = arc_u[rev_order]
    rev_d = arc_d[rev_order]
    rev_blk = arc_blk[rev_order]

    fwd_counts = np.bincount(arc_u, minlength=n_states)
    fwd_indptr = np.zeros(n_states + 1, dtype=np.int32)
    np.cumsum(fwd_counts, out=fwd_indptr[1:])
    fwd_order = np.argsort(arc_u, kind="mergesort").astype(np.int32)

    non_sink_mask = arc_v != sink_state
    explicit_states_total = int((n_states - 1) * t_steps)
    explicit_arcs_total = int(np.sum(np.maximum(0, arc_blk[non_sink_mask]), dtype=np.int64))

    return StaticReachabilityProblem(
        state_mode=chosen_mode,
        shelter_self_admit=shelter_self_admit,
        n_nodes=N,
        n_orig_edges=E,
        n_states=n_states,
        sink_state=sink_state,
        H_s=H_eff,
        dt_s=dt,
        t_steps=t_steps,
        arc_u=arc_u,
        arc_v=arc_v,
        arc_d=arc_d,
        arc_blk=arc_blk,
        arc_orig_edge=arc_orig_edge,
        rev_indptr=rev_indptr,
        rev_arc_idx=rev_order,
        rev_u=rev_u,
        rev_d=rev_d,
        rev_blk=rev_blk,
        fwd_indptr=fwd_indptr,
        fwd_arc_idx=fwd_order,
        edge_tail=edge_tail,
        edge_head=edge_head,
        edge_blk_step=edge_blk_step,
        edge_a_step=edge_a_step,
        edge_d_step=edge_d_step,
        node_vblk_step=node_vblk_step,
        node_an_step=node_an_step,
        node_out_edges=[list(xs) for xs in g.out],
        node_inc_edges=[list(xs) for xs in g.inc],
        orig_edge_to_arcs=orig_edge_to_arcs,
        explicit_states_total=explicit_states_total,
        explicit_arcs_total=explicit_arcs_total,
        build_s=time.perf_counter() - t0,
    )


def solve_implicit_backward(
    prob: StaticReachabilityProblem,
    *,
    track_best_arc: bool = False,
) -> ReachabilityResult:
    """Implicit backward bottleneck Dijkstra on static CSR graph (no (node, t) materialization)."""
    t0 = time.perf_counter()
    n_st = prob.n_states
    sink = prob.sink_state
    t_max = prob.t_steps - 1

    best = [-1] * n_st
    best_out = [-1] * n_st if track_best_arc else None
    pq: list[tuple[int, int]] = []

    best[sink] = t_max
    heapq.heappush(pq, (-t_max, sink))

    if prob.state_mode == "node":
        an_step = prob.node_an_step.tolist()
        for u in range(prob.n_nodes):
            ans = an_step[u]
            if ans >= 0:
                best[u] = ans
                heapq.heappush(pq, (-ans, u))

    rev_indptr = prob.rev_indptr.tolist()
    rev_u = prob.rev_u.tolist()
    rev_d = prob.rev_d.tolist()
    rev_blk = prob.rev_blk.tolist()
    rev_arc = prob.rev_arc_idx.tolist() if track_best_arc else None

    heappop = heapq.heappop
    heappush = heapq.heappush
    touched = 0
    relaxations = 0

    while pq:
        neg_t, v = heappop(pq)
        tv = -neg_t
        if tv < best[v]:
            continue
        touched += 1
        start = rev_indptr[v]
        end = rev_indptr[v + 1]
        for idx in range(start, end):
            b_lim = rev_blk[idx] - 1
            if b_lim < 0:
                continue
            cand = tv - rev_d[idx]
            if b_lim < cand:
                cand = b_lim
            if cand >= 0:
                u = rev_u[idx]
                relaxations += 1
                if cand > best[u]:
                    best[u] = cand
                    if best_out is not None and rev_arc is not None:
                        best_out[u] = rev_arc[idx]
                    heappush(pq, (-cand, u))

    solve_s = time.perf_counter() - t0
    state_arr = np.asarray(best, dtype=np.int32)
    node_sec = _extract_node_leave_by_sec(prob, state_arr, prob.node_an_step)

    return ReachabilityResult(
        method="implicit_backward",
        state_mode=prob.state_mode,
        H_s=prob.H_s,
        dt_s=prob.dt_s,
        t_steps=prob.t_steps,
        node_leave_by=node_sec,
        state_leave_by_step=state_arr,
        build_s=prob.build_s,
        solve_s=solve_s,
        total_s=prob.build_s + solve_s,
        n_states_touched=touched,
        n_relaxations=relaxations,
        explicit_states_total=prob.explicit_states_total,
        explicit_arcs_total=prob.explicit_arcs_total,
        best_out_arc=np.asarray(best_out, dtype=np.int32) if best_out is not None else None,
    )


def solve_explicit_ten_csr_array(prob: StaticReachabilityProblem) -> ReachabilityResult:
    """Well-engineered Explicit Time-Expanded Network backward sweep (uint8 array + duration-grouped CSR)."""
    t0_build = time.perf_counter()
    T = prob.t_steps
    n_st = prob.n_states
    sink = prob.sink_state

    valid_mask = prob.arc_blk > 0
    au = prob.arc_u[valid_mask]
    av = prob.arc_v[valid_mask]
    ad = prob.arc_d[valid_mask]
    ab = prob.arc_blk[valid_mask]

    is_sink_arc = av == sink
    sink_u = au[is_sink_arc]
    sink_blk = ab[is_sink_arc]

    m_u = au[~is_sink_arc]
    m_v = av[~is_sink_arc]
    m_d = ad[~is_sink_arc]
    m_b = ab[~is_sink_arc]

    if len(m_d) > 0:
        order = np.lexsort((-m_b, m_d))
        m_u = m_u[order]
        m_v = m_v[order]
        m_d = m_d[order]
        m_b = m_b[order]
        uniq_d, starts = np.unique(m_d, return_index=True)
        ends = np.append(starts[1:], len(m_d))
        groups = [
            (int(d_val), m_u[s:e], m_v[s:e], m_b[s:e])
            for d_val, s, e in zip(uniq_d.tolist(), starts.tolist(), ends.tolist())
        ]
    else:
        groups = []

    n_phys = n_st - 1
    reach = np.zeros((T, n_phys), dtype=np.uint8)
    build_ten_s = time.perf_counter() - t0_build

    t0_solve = time.perf_counter()
    if prob.state_mode == "node":
        an_step = prob.node_an_step
        for u in np.nonzero(an_step >= 0)[0].tolist():
            reach[: int(an_step[u]) + 1, u] = 1

    if len(sink_u) > 0:
        max_sb = np.zeros(n_phys, dtype=np.int32)
        np.maximum.at(max_sb, sink_u, sink_blk)
        for u in np.nonzero(max_sb > 0)[0].tolist():
            reach[: int(max_sb[u]), u] = 1

    ptrs = [0] * len(groups)
    n_groups = len(groups)
    relaxations = 0

    for t in range(T - 1, -1, -1):
        row_t = reach[t]
        for gi in range(n_groups):
            d_val, gu, gv, gb = groups[gi]
            t_arr = t + d_val
            if t_arr >= T:
                continue
            p = ptrs[gi]
            glen = len(gb)
            while p < glen and gb[p] > t:
                p += 1
            ptrs[gi] = p
            if p == 0:
                continue
            ok = reach[t_arr, gv[:p]] != 0
            if np.any(ok):
                row_t[gu[:p][ok]] = 1
            relaxations += p

    any_reach = reach.any(axis=0)
    last_step = np.full(n_st, -1, dtype=np.int32)
    last_step[sink] = T - 1
    if np.any(any_reach):
        rev_first = np.argmax(reach[::-1, any_reach], axis=0)
        last_step[:n_phys][any_reach] = (T - 1) - rev_first.astype(np.int32)

    solve_s = time.perf_counter() - t0_solve
    node_sec = _extract_node_leave_by_sec(prob, last_step, prob.node_an_step)

    return ReachabilityResult(
        method="explicit_ten_csr_array",
        state_mode=prob.state_mode,
        H_s=prob.H_s,
        dt_s=prob.dt_s,
        t_steps=T,
        node_leave_by=node_sec,
        state_leave_by_step=last_step,
        build_s=prob.build_s + build_ten_s,
        solve_s=solve_s,
        total_s=prob.build_s + build_ten_s + solve_s,
        n_states_touched=int(reach.sum()),
        n_relaxations=relaxations,
        explicit_states_total=prob.explicit_states_total,
        explicit_arcs_total=prob.explicit_arcs_total,
    )


def solve_explicit_ten_bitpacked(prob: StaticReachabilityProblem) -> ReachabilityResult:
    """Well-engineered Explicit Time-Expanded Network using bit-packed time vectors per state."""
    t0_build = time.perf_counter()
    T = prob.t_steps
    n_st = prob.n_states
    sink = prob.sink_state

    uniq_blks = set(int(x) for x in np.unique(prob.rev_blk) if x > 0)
    uniq_blks.add(T)
    if prob.state_mode == "node":
        for x in prob.node_an_step.tolist():
            if x >= 0:
                uniq_blks.add(x + 1)
    mask_cache = {k: (1 << k) - 1 for k in uniq_blks}

    rev_indptr = prob.rev_indptr.tolist()
    rev_u = prob.rev_u.tolist()
    rev_d = prob.rev_d.tolist()
    rev_blk = prob.rev_blk.tolist()
    rev_mask = [mask_cache[b] if b > 0 else 0 for b in rev_blk]
    build_ten_s = time.perf_counter() - t0_build

    t0_solve = time.perf_counter()
    reach = [0] * n_st
    processed = [0] * n_st
    in_queue = bytearray(n_st)
    queue: deque[int] = deque()

    reach[sink] = mask_cache[T]
    queue.append(sink)
    in_queue[sink] = 1

    if prob.state_mode == "node":
        an_step = prob.node_an_step.tolist()
        for u in range(prob.n_nodes):
            ans = an_step[u]
            if ans >= 0:
                reach[u] = mask_cache[ans + 1]
                queue.append(u)
                in_queue[u] = 1

    popleft = queue.popleft
    append = queue.append
    touched = 0
    relaxations = 0

    while queue:
        v = popleft()
        in_queue[v] = 0
        delta = reach[v] ^ processed[v]
        if not delta:
            continue
        processed[v] = reach[v]
        touched += 1
        start = rev_indptr[v]
        end = rev_indptr[v + 1]
        for idx in range(start, end):
            m = rev_mask[idx]
            if not m:
                continue
            relaxations += 1
            d_val = rev_d[idx]
            dep = (delta >> d_val) & m if d_val else (delta & m)
            if not dep:
                continue
            u = rev_u[idx]
            fresh = dep & ~reach[u]
            if fresh:
                reach[u] |= fresh
                if not in_queue[u]:
                    in_queue[u] = 1
                    append(u)

    last_step = np.array([r.bit_length() - 1 if r else -1 for r in reach], dtype=np.int32)
    solve_s = time.perf_counter() - t0_solve
    node_sec = _extract_node_leave_by_sec(prob, last_step, prob.node_an_step)

    return ReachabilityResult(
        method="explicit_ten_bitpacked",
        state_mode=prob.state_mode,
        H_s=prob.H_s,
        dt_s=prob.dt_s,
        t_steps=T,
        node_leave_by=node_sec,
        state_leave_by_step=last_step,
        build_s=prob.build_s + build_ten_s,
        solve_s=solve_s,
        total_s=prob.build_s + build_ten_s + solve_s,
        n_states_touched=touched,
        n_relaxations=relaxations,
        explicit_states_total=prob.explicit_states_total,
        explicit_arcs_total=prob.explicit_arcs_total,
    )


class ImplicitIncrementalUpdater:
    """Exact incremental backward reachability updater for live 5-minute hazard updates."""

    def __init__(self, prob: StaticReachabilityProblem) -> None:
        self.prob = prob
        self.arc_blk = prob.arc_blk.copy()
        self.edge_blk_step = prob.edge_blk_step.copy()
        self.node_vblk_step = prob.node_vblk_step.copy()
        self.node_an_step = prob.node_an_step.copy()
        self.edge_a_step = prob.edge_a_step.copy()

        n_arcs = len(prob.arc_u)
        self.arc_to_rev_pos = np.empty(n_arcs, dtype=np.int32)
        self.arc_to_rev_pos[prob.rev_arc_idx] = np.arange(n_arcs, dtype=np.int32)
        self.rev_blk = prob.rev_blk.copy()

        init_res = solve_implicit_backward(prob, track_best_arc=True)
        self.best = init_res.state_leave_by_step.tolist()
        assert init_res.best_out_arc is not None
        self.best_out = init_res.best_out_arc.tolist()

        self.spt_children: list[set[int]] = [set() for _ in range(prob.n_states)]
        arc_v = prob.arc_v.tolist()
        for u, aidx in enumerate(self.best_out):
            if aidx >= 0:
                self.spt_children[arc_v[aidx]].add(u)

        self._arc_u = prob.arc_u.tolist()
        self._arc_v = arc_v
        self._arc_d = prob.arc_d.tolist()
        self._arc_oe = prob.arc_orig_edge.tolist()
        self._rev_indptr = prob.rev_indptr.tolist()
        self._rev_arc_idx = prob.rev_arc_idx.tolist()
        self._rev_u = prob.rev_u.tolist()
        self._rev_d = prob.rev_d.tolist()
        self._fwd_indptr = prob.fwd_indptr.tolist()
        self._fwd_arc_idx = prob.fwd_arc_idx.tolist()
        self._edge_tail = prob.edge_tail.tolist()
        self._edge_head = prob.edge_head.tolist()

    def current_node_leave_by(self) -> np.ndarray:
        return _extract_node_leave_by_sec(
            self.prob, np.asarray(self.best, dtype=np.int32), self.node_an_step
        )

    def _recompute_arc_blk(self, aidx: int) -> int:
        e = self._arc_oe[aidx]
        v_st = self._arc_v[aidx]
        d_st = self._arc_d[aidx]
        b_st = int(self.edge_blk_step[e])
        vu_st = int(self.node_vblk_step[self._edge_tail[e]])
        if v_st == self.prob.sink_state:
            a_sh = int(self.edge_a_step[e])
            if a_sh < 0:
                return 0
            return max(0, min(b_st, vu_st, a_sh - d_st + 1))
        vv_st = int(self.node_vblk_step[self._edge_head[e]])
        return max(0, min(b_st, vu_st, vv_st - d_st, self.prob.t_steps - d_st))

    def apply_tightening(
        self,
        *,
        edge_block_updates: Mapping[int, int] | None = None,
        node_block_updates: Mapping[int, int] | None = None,
    ) -> ReachabilityResult:
        """Apply monotone hazard tightenings (seconds) and repair only affected upstream states."""
        t0 = time.perf_counter()
        dt = self.prob.dt_s
        H_eff = self.prob.H_s
        T = self.prob.t_steps

        touched_arcs: set[int] = set()
        directly_invalid_states: set[int] = set()

        if node_block_updates:
            for u, vs_raw in node_block_updates.items():
                u_i = int(u)
                vs = int(vs_raw)
                new_vstep = T if (vs >= INF_TIME or vs > H_eff) else (0 if vs <= 0 else min(T, vs // dt))
                if new_vstep < int(self.node_vblk_step[u_i]):
                    self.node_vblk_step[u_i] = new_vstep
                    if int(self.node_an_step[u_i]) >= 0:
                        cap_an = -1 if vs <= 0 else min(int(self.node_an_step[u_i]), (vs - 1) // dt)
                        if cap_an < int(self.node_an_step[u_i]):
                            self.node_an_step[u_i] = cap_an
                            if self.prob.state_mode == "node" and self.best[u_i] > cap_an:
                                directly_invalid_states.add(u_i)
                    # Touch all incident edges (both incoming and outgoing)
                    for e_out in self.prob.node_out_edges[u_i]:
                        for aidx in self.prob.orig_edge_to_arcs[e_out]:
                            touched_arcs.add(aidx)
                    for e_in in self.prob.node_inc_edges[u_i]:
                        if int(self.edge_a_step[e_in]) >= 0:
                            cap_a = -1 if vs <= 0 else min(int(self.edge_a_step[e_in]), (vs - 1) // dt)
                            if cap_a < int(self.edge_a_step[e_in]):
                                self.edge_a_step[e_in] = cap_a
                        for aidx in self.prob.orig_edge_to_arcs[e_in]:
                            touched_arcs.add(aidx)

        if edge_block_updates:
            for e, bs_raw in edge_block_updates.items():
                e_i = int(e)
                bs = int(bs_raw)
                new_bstep = T if (bs >= INF_TIME or bs > H_eff) else (0 if bs <= 0 else min(T, bs // dt))
                if new_bstep < int(self.edge_blk_step[e_i]):
                    self.edge_blk_step[e_i] = new_bstep
                    for aidx in self.prob.orig_edge_to_arcs[e_i]:
                        touched_arcs.add(aidx)

        for aidx in touched_arcs:
            new_ab = self._recompute_arc_blk(aidx)
            if new_ab < int(self.arc_blk[aidx]):
                self.arc_blk[aidx] = new_ab
                self.rev_blk[int(self.arc_to_rev_pos[aidx])] = new_ab
                u_st = self._arc_u[aidx]
                if self.best_out[u_st] == aidx and self.best[u_st] >= new_ab:
                    directly_invalid_states.add(u_st)

        affected: set[int] = set(directly_invalid_states)
        q_inv: deque[int] = deque(directly_invalid_states)
        while q_inv:
            cur = q_inv.popleft()
            for ch in self.spt_children[cur]:
                if ch not in affected:
                    affected.add(ch)
                    q_inv.append(ch)

        if not affected:
            solve_s = time.perf_counter() - t0
            st_arr = np.asarray(self.best, dtype=np.int32)
            node_sec = self.current_node_leave_by()
            return ReachabilityResult(
                method="implicit_incremental",
                state_mode=self.prob.state_mode,
                H_s=H_eff,
                dt_s=dt,
                t_steps=T,
                node_leave_by=node_sec,
                state_leave_by_step=st_arr,
                build_s=0.0,
                solve_s=solve_s,
                total_s=solve_s,
                n_states_touched=0,
                n_relaxations=0,
                explicit_states_total=self.prob.explicit_states_total,
                explicit_arcs_total=self.prob.explicit_arcs_total,
            )

        for u in affected:
            old_a = self.best_out[u]
            if old_a >= 0:
                self.spt_children[self._arc_v[old_a]].discard(u)
            self.best[u] = -1
            self.best_out[u] = -1

        pq: list[tuple[int, int]] = []
        relaxations = 0
        is_node_mode = self.prob.state_mode == "node"
        for u in affected:
            best_c = -1
            best_a = -1
            if is_node_mode:
                ans = int(self.node_an_step[u])
                if ans >= 0:
                    best_c = ans
            for pos in range(self._fwd_indptr[u], self._fwd_indptr[u + 1]):
                aidx = self._fwd_arc_idx[pos]
                v = self._arc_v[aidx]
                if v in affected:
                    continue
                tv = self.best[v]
                if tv < 0:
                    continue
                b_lim = int(self.arc_blk[aidx]) - 1
                if b_lim < 0:
                    continue
                cand = tv - self._arc_d[aidx]
                if b_lim < cand:
                    cand = b_lim
                relaxations += 1
                if cand > best_c:
                    best_c = cand
                    best_a = aidx
            if best_c >= 0:
                self.best[u] = best_c
                self.best_out[u] = best_a
                if best_a >= 0:
                    self.spt_children[self._arc_v[best_a]].add(u)
                heapq.heappush(pq, (-best_c, u))

        heappop = heapq.heappop
        heappush = heapq.heappush
        touched = 0
        while pq:
            neg_t, v = heappop(pq)
            tv = -neg_t
            if tv < self.best[v]:
                continue
            touched += 1
            for pos in range(self._rev_indptr[v], self._rev_indptr[v + 1]):
                u = self._rev_u[pos]
                if u not in affected:
                    continue
                b_lim = int(self.rev_blk[pos]) - 1
                if b_lim < 0:
                    continue
                cand = tv - self._rev_d[pos]
                if b_lim < cand:
                    cand = b_lim
                relaxations += 1
                if cand > self.best[u]:
                    old_a = self.best_out[u]
                    if old_a >= 0:
                        self.spt_children[self._arc_v[old_a]].discard(u)
                    new_a = self._rev_arc_idx[pos]
                    self.best[u] = cand
                    self.best_out[u] = new_a
                    self.spt_children[v].add(u)
                    heappush(pq, (-cand, u))

        solve_s = time.perf_counter() - t0
        st_arr = np.asarray(self.best, dtype=np.int32)
        node_sec = self.current_node_leave_by()
        return ReachabilityResult(
            method="implicit_incremental",
            state_mode=self.prob.state_mode,
            H_s=H_eff,
            dt_s=dt,
            t_steps=T,
            node_leave_by=node_sec,
            state_leave_by_step=st_arr,
            build_s=0.0,
            solve_s=solve_s,
            total_s=solve_s,
            n_states_touched=touched,
            n_relaxations=relaxations,
            explicit_states_total=self.prob.explicit_states_total,
            explicit_arcs_total=self.prob.explicit_arcs_total,
        )


# ---------------------------------------------------------------------------
# Step 2: Lossless Degree-2 Contraction & Conservative Community Coarsening
# ---------------------------------------------------------------------------

BACKBONE_ROAD_CLASSES = frozenset({
    "motorway",
    "motorway_link",
    "trunk",
    "trunk_link",
    "primary",
    "primary_link",
    "secondary",
    "secondary_link",
    "tertiary",
    "tertiary_link",
})


@dataclass
class ContractionResult:
    """Output of Stage 2A lossless contraction or Stage 2B conservative town coarsening."""

    stage: str
    radius_m: float
    graph: DynamicGraph
    edge_cap_vps: np.ndarray            # float64, len graph.n_edges
    old_to_new_node: dict[int, int]     # retained/clustered original node -> new node ID
    new_to_old_nodes: list[list[int]]   # new node ID -> original node ID(s)
    new_edge_orig_edges: list[tuple[int, ...]]
    origins_mapped: list[int]
    shelters_mapped: list[int]
    depots_mapped: list[int]
    stats: dict[str, Any]


def _default_edge_caps(g: DynamicGraph, edge_cap_vps: Sequence[float] | None = None) -> list[float]:
    if edge_cap_vps is not None:
        if len(edge_cap_vps) != g.n_edges:
            raise ValueError("edge_cap_vps length mismatch")
        return [float(c) for c in edge_cap_vps]
    from .dynamic_router import edge_capacity_vps

    return [float(edge_capacity_vps(g, e)) for e in range(g.n_edges)]


def contract_degree2_lossless(
    g: DynamicGraph,
    origins: Sequence[int],
    shelters: Sequence[int],
    *,
    depots: Sequence[int] = (),
    keep_nodes: Sequence[int] = (),
    edge_cap_vps: Sequence[float] | None = None,
    prune_dead_ends: bool = False,
) -> ContractionResult:
    """Stage 2A: Lossless topological degree-2 chain contraction (`G_deg2`).

    Merges maximal chains of intermediate degree-2 road nodes (both one-way and two-way),
    respecting exact directionality, turn restrictions, shelter/origin/waitable retention,
    and exact earliest fire-blocking propagation along the chain:
        D_new = D[e1] + D[e2]
        B_start_new = min(B_start[e1], V_start[w] - D[e1], B_start[e2] - D[e1])
        cap_vps_new = min(cap_vps[e1], cap_vps[e2])
    Guarantees 0 s exact leave-by error on every retained node and origin.
    """
    t0 = time.perf_counter()
    N = g.n_nodes
    E = g.n_edges
    H = g.H

    protected: set[int] = set()
    for grp in (origins, shelters, depots, keep_nodes):
        for u in grp:
            if 0 <= int(u) < N:
                protected.add(int(u))
    for u in range(N):
        if g.waitable[u]:
            protected.add(u)

    # Protect any junction that carries a non-U-turn forbidden turn
    has_forb = bool(g.forbidden)
    forb_by_first: dict[int, set[int]] = defaultdict(set)
    forb_by_second: dict[int, set[int]] = defaultdict(set)
    for e1, e2 in g.forbidden:
        forb_by_first[e1].add(e2)
        forb_by_second[e2].add(e1)
        if not _is_uturn(g, e1, e2):
            protected.add(g.head[e1])

    # Mutable edge table (append new contracted edges; mark merged edges alive=False)
    e_tail = list(g.tail)
    e_head = list(g.head)
    e_D = [int(d) for d in g.D]
    e_len = [float(x) for x in g.length_m]
    e_B = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    e_A = [list(g.A[e]) for e in range(E)]
    e_cap = _default_edge_caps(g, edge_cap_vps)
    e_cls = list(g.edge_classes) if g.edge_classes is not None else [None] * E
    e_name = list(g.edge_names) if g.edge_names is not None else [None] * E
    e_way = list(g.source_ways) if g.source_ways is not None else [None] * E
    e_rev: list[int | None] = list(g.reverse_edge)
    e_orig: list[tuple[int, ...]] = [(e,) for e in range(E)]
    e_alive = [True] * E

    V_start = [g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME for u in range(N)]
    n_alive = [True] * N
    out_adj: list[list[int]] = [list(g.out[u]) for u in range(N)]
    inc_adj: list[list[int]] = [list(g.inc[u]) for u in range(N)]

    def _add_forb(a: int, b: int) -> None:
        forb_by_first[a].add(b)
        forb_by_second[b].add(a)

    def _del_forb(a: int, b: int) -> None:
        s1 = forb_by_first.get(a)
        if s1 is not None:
            s1.discard(b)
        s2 = forb_by_second.get(b)
        if s2 is not None:
            s2.discard(a)

    def _has_forb_pair(a: int, b: int) -> bool:
        s1 = forb_by_first.get(a)
        return s1 is not None and b in s1

    def _merge_two(e1: int, e2: int, w: int) -> int:
        u = e_tail[e1]
        v = e_head[e2]
        d1 = e_D[e1]
        d_new = d1 + e_D[e2]
        len_new = e_len[e1] + e_len[e2]
        b_cand = e_B[e1]
        vw = V_start[w]
        if vw < INF_TIME:
            b_vw = max(0, vw - d1)
            if b_vw < b_cand:
                b_cand = b_vw
        if e_B[e2] < INF_TIME:
            b_e2 = max(0, e_B[e2] - d1)
            if b_e2 < b_cand:
                b_cand = b_e2
        cap1, cap2 = e_cap[e1], e_cap[e2]
        if cap1 <= cap2:
            cap_new, cls_new = cap1, e_cls[e1]
        else:
            cap_new, cls_new = cap2, e_cls[e2]
        name_new = e_name[e1] if (e_name[e1] and e_len[e1] >= e_len[e2]) else (e_name[e2] or e_name[e1])
        way_new = e_way[e1] if e_len[e1] >= e_len[e2] else e_way[e2]

        eid = len(e_tail)
        e_tail.append(u)
        e_head.append(v)
        e_D.append(d_new)
        e_len.append(len_new)
        e_B.append(b_cand)
        e_A.append(list(e_A[e2]))
        e_cap.append(cap_new)
        e_cls.append(cls_new)
        e_name.append(name_new)
        e_way.append(way_new)
        e_rev.append(None)
        e_orig.append(e_orig[e1] + e_orig[e2])
        e_alive.append(True)
        out_adj[u].append(eid)
        inc_adj[v].append(eid)
        return eid

    def _kill_edge(e: int) -> None:
        e_alive[e] = False
        out_adj[e_tail[e]].remove(e)
        inc_adj[e_head[e]].remove(e)

    def _remap_forbidden(old_edges: set[int], first_map: dict[int, int], second_map: dict[int, int], drop_pairs: set[tuple[int, int]]) -> None:
        if not has_forb:
            return
        affected_pairs: list[tuple[int, int]] = []
        for oe in old_edges:
            for b in list(forb_by_first.get(oe, ())):
                affected_pairs.append((oe, b))
            for a in list(forb_by_second.get(oe, ())):
                affected_pairs.append((a, oe))
        seen: set[tuple[int, int]] = set()
        for pair in affected_pairs:
            if pair in seen:
                continue
            seen.add(pair)
            _del_forb(pair[0], pair[1])
            if pair in drop_pairs:
                continue
            na = first_map.get(pair[0], pair[0])
            nb = second_map.get(pair[1], pair[1])
            if e_alive[na] and e_alive[nb]:
                _add_forb(na, nb)

    q: deque[int] = deque(u for u in range(N) if u not in protected)
    in_q = bytearray(N)
    for u in q:
        in_q[u] = 1

    contracted_oneway = 0
    contracted_twoway = 0
    pruned_dead_end_nodes = 0

    while q:
        w = q.popleft()
        in_q[w] = 0
        if not n_alive[w] or w in protected:
            continue

        inc_w = inc_adj[w]
        out_w = out_adj[w]
        ni = len(inc_w)
        no = len(out_w)

        # Optional lossless dead-end degree-1 pruning (disabled by default)
        if prune_dead_ends:
            nbrs = {e_tail[e] for e in inc_w} | {e_head[e] for e in out_w}
            nbrs.discard(w)
            if len(nbrs) <= 1:
                dead_edges = list(inc_w) + list(out_w)
                for e in set(dead_edges):
                    if e_alive[e]:
                        _kill_edge(e)
                        if has_forb:
                            for b in list(forb_by_first.get(e, ())):
                                _del_forb(e, b)
                            for a in list(forb_by_second.get(e, ())):
                                _del_forb(a, e)
                n_alive[w] = False
                pruned_dead_end_nodes += 1
                for nb in nbrs:
                    if n_alive[nb] and nb not in protected and not in_q[nb]:
                        in_q[nb] = 1
                        q.append(nb)
                continue

        # Case A: One-way degree-2 node (in=1, out=1, distinct neighbors u != v)
        if ni == 1 and no == 1:
            e1 = inc_w[0]
            e2 = out_w[0]
            u = e_tail[e1]
            v = e_head[e2]
            if u == w or v == w or u == v:
                continue
            if has_forb and _has_forb_pair(e1, e2):
                continue
            e_new = _merge_two(e1, e2, w)
            _kill_edge(e1)
            _kill_edge(e2)
            _remap_forbidden({e1, e2}, {e2: e_new}, {e1: e_new}, set())
            n_alive[w] = False
            contracted_oneway += 1
            continue

        # Case B: Two-way bidirectional degree-2 node (in=2, out=2, exactly 2 distinct neighbors {u, v})
        if ni == 2 and no == 2:
            t0_e, t1_e = e_tail[inc_w[0]], e_tail[inc_w[1]]
            h0_e, h1_e = e_head[out_w[0]], e_head[out_w[1]]
            if t0_e == t1_e or h0_e == h1_e:
                continue
            if {t0_e, t1_e} != {h0_e, h1_e}:
                continue
            u, v = t0_e, t1_e
            if u == w or v == w or u == v:
                continue
            e_uw = inc_w[0]
            e_vw = inc_w[1]
            e_wv = out_w[0] if e_head[out_w[0]] == v else out_w[1]
            e_wu = out_w[1] if e_wv == out_w[0] else out_w[0]
            if has_forb:
                if _has_forb_pair(e_uw, e_wv) or _has_forb_pair(e_vw, e_wu):
                    continue
                if not (_has_forb_pair(e_uw, e_wu) and _has_forb_pair(e_vw, e_wv)):
                    continue

            e_uv = _merge_two(e_uw, e_wv, w)
            e_vu = _merge_two(e_vw, e_wu, w)
            e_rev[e_uv] = e_vu
            e_rev[e_vu] = e_uv
            _kill_edge(e_uw)
            _kill_edge(e_wv)
            _kill_edge(e_vw)
            _kill_edge(e_wu)
            _remap_forbidden(
                {e_uw, e_wv, e_vw, e_wu},
                first_map={e_wv: e_uv, e_wu: e_vu},
                second_map={e_uw: e_uv, e_vw: e_vu},
                drop_pairs={(e_uw, e_wu), (e_vw, e_wv)},
            )
            n_alive[w] = False
            contracted_twoway += 1

    # Compact surviving nodes and edges into a clean DynamicGraph
    old_to_new_node: dict[int, int] = {}
    new_to_old_nodes: list[list[int]] = []
    for u in range(N):
        if n_alive[u]:
            old_to_new_node[u] = len(new_to_old_nodes)
            new_to_old_nodes.append([u])
    N_new = len(new_to_old_nodes)

    old_to_new_edge: dict[int, int] = {}
    new_tail: list[int] = []
    new_head: list[int] = []
    new_D: list[int] = []
    new_len: list[float] = []
    new_B: list[list[tuple[int, int]]] = []
    new_A: list[list[tuple[int, int]]] = []
    new_cap: list[float] = []
    new_cls: list[str | None] = []
    new_name: list[str | None] = []
    new_way: list[int | None] = []
    new_orig: list[tuple[int, ...]] = []
    alive_old_eids: list[int] = []

    for eid in range(len(e_tail)):
        if not e_alive[eid]:
            continue
        ne = len(new_tail)
        old_to_new_edge[eid] = ne
        alive_old_eids.append(eid)
        new_tail.append(old_to_new_node[e_tail[eid]])
        new_head.append(old_to_new_node[e_head[eid]])
        new_D.append(e_D[eid])
        new_len.append(e_len[eid])
        new_B.append([(e_B[eid], H)] if e_B[eid] <= H else [])
        new_A.append(e_A[eid])
        new_cap.append(e_cap[eid])
        new_cls.append(e_cls[eid])
        new_name.append(e_name[eid])
        new_way.append(e_way[eid])
        new_orig.append(e_orig[eid])

    new_rev: list[int | None] = [
        old_to_new_edge.get(e_rev[eid]) if e_rev[eid] is not None else None
        for eid in alive_old_eids
    ]
    new_forb: set[tuple[int, int]] = set()
    if has_forb:
        for a, bs in forb_by_first.items():
            na = old_to_new_edge.get(a)
            if na is None:
                continue
            for b in bs:
                nb = old_to_new_edge.get(b)
                if nb is not None:
                    new_forb.add((na, nb))

    new_waitable = [g.waitable[olds[0]] for olds in new_to_old_nodes]
    new_W = [list(g.W[olds[0]]) for olds in new_to_old_nodes]
    new_VBlock = [list(g.VBlock[olds[0]]) for olds in new_to_old_nodes]
    new_AN = {
        old_to_new_node[u]: list(ivs)
        for u, ivs in g.AN.items()
        if u in old_to_new_node
    }
    new_xy = (
        [g.node_xy[olds[0]] for olds in new_to_old_nodes]
        if g.node_xy is not None
        else None
    )

    g_new = DynamicGraph(
        H=H,
        n_nodes=N_new,
        tail=new_tail,
        head=new_head,
        D=new_D,
        waitable=new_waitable,
        forbidden=new_forb,
        B=new_B,
        W=new_W,
        VBlock=new_VBlock,
        A=new_A,
        AN=new_AN,
        length_m=new_len,
        reverse_edge=new_rev,
        node_xy=new_xy,
        edge_names=new_name,
        edge_classes=new_cls,
        source_ways=new_way,
    )

    wall_s = time.perf_counter() - t0
    return ContractionResult(
        stage="G_deg2_lossless" + ("_pruned" if prune_dead_ends else ""),
        radius_m=0.0,
        graph=g_new,
        edge_cap_vps=np.asarray(new_cap, dtype=np.float64),
        old_to_new_node=old_to_new_node,
        new_to_old_nodes=new_to_old_nodes,
        new_edge_orig_edges=new_orig,
        origins_mapped=[old_to_new_node[int(o)] for o in origins if int(o) in old_to_new_node],
        shelters_mapped=[old_to_new_node[int(s)] for s in shelters if int(s) in old_to_new_node],
        depots_mapped=[old_to_new_node[int(d)] for d in depots if int(d) in old_to_new_node],
        stats={
            "orig_nodes": N,
            "orig_edges": E,
            "new_nodes": g_new.n_nodes,
            "new_edges": g_new.n_edges,
            "node_reduction_frac": round(1.0 - g_new.n_nodes / max(1, N), 5),
            "edge_reduction_frac": round(1.0 - g_new.n_edges / max(1, E), 5),
            "contracted_oneway_nodes": contracted_oneway,
            "contracted_twoway_nodes": contracted_twoway,
            "pruned_dead_end_nodes": pruned_dead_end_nodes,
            "wall_s": round(wall_s, 5),
        },
    )


def coarsen_inner_community_conservative(
    g: DynamicGraph,
    origins: Sequence[int],
    shelters: Sequence[int],
    *,
    radius_m: float,
    depots: Sequence[int] = (),
    corridor_edges: frozenset[int] | None = None,
    early_front_s: int = 1800,
    edge_cap_vps: Sequence[float] | None = None,
) -> ContractionResult:
    """Stage 2B: Conservative inner-community micro-street coarsening (`G_town(r)`).

    Simplifies dense residential/local micro-streets within `radius_m` around community
    origins while keeping full fidelity on arterial/collector exit corridors and early
    fire-front-exposed roads.

    Hard Conservatism Theorem (verified 0 unsafe overestimates):
      - All edges entering a collapsed cluster `C_k` from outside are removed (`in_deg(c_k) == 0`),
        so outside nodes never gain shortcuts.
      - Every retained egress super-edge `c_k -> p` rounds egress duration UP (`max_{o in O_k} D(P*)`),
        rounds internal block deadline DOWN (`min_{o in O_k} B_path(P*)`), and bounds capacity DOWN
        (`min_{o in O_k} min_cap(P*)`) over concrete verified internal witness paths `P*(o -> p)`.
      - Therefore `leave_by_coarse(v) <= leave_by_exact(v)` holds for 100.0% of origins.
    """
    from scipy.spatial import cKDTree

    t0 = time.perf_counter()
    N = g.n_nodes
    E = g.n_edges
    H = g.H
    caps = _default_edge_caps(g, edge_cap_vps)

    if radius_m <= 0.0 or g.node_xy is None:
        return ContractionResult(
            stage="G_town_conservative",
            radius_m=float(radius_m),
            graph=g,
            edge_cap_vps=np.asarray(caps, dtype=np.float64),
            old_to_new_node={u: u for u in range(N)},
            new_to_old_nodes=[[u] for u in range(N)],
            new_edge_orig_edges=[(e,) for e in range(E)],
            origins_mapped=[int(o) for o in origins],
            shelters_mapped=[int(s) for s in shelters],
            depots_mapped=[int(d) for d in depots],
            stats={
                "orig_nodes": N,
                "orig_edges": E,
                "new_nodes": N,
                "new_edges": E,
                "node_reduction_frac": 0.0,
                "edge_reduction_frac": 0.0,
                "clusters_formed": 0,
                "origins_clustered": 0,
                "nodes_absorbed": 0,
                "wall_s": round(time.perf_counter() - t0, 5),
            },
        )

    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}
    dep_set = {int(d) for d in depots if 0 <= int(d) < N}
    orig_set = {int(o) for o in origins if 0 <= int(o) < N and int(o) not in sh_set}

    # 1. Identify protected backbone & fire-front-exposed edges
    if corridor_edges is None:
        from .dynamic_router import enumerate_exit_corridors

        corrs = enumerate_exit_corridors(g, sorted(orig_set), sorted(sh_set), max_corridors=12)
        corr_set: set[int] = set()
        for c in corrs:
            corr_set.update(c.edges)
            corr_set.update(c.reverse_edges)
    else:
        corr_set = set(corridor_edges)

    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(E)]
    V_start = [g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME for u in range(N)]

    non_uturn_edges: set[int] = set()
    non_uturn_nodes: set[int] = set()
    for e1, e2 in g.forbidden:
        if not _is_uturn(g, e1, e2):
            non_uturn_edges.add(e1)
            non_uturn_edges.add(e2)
            non_uturn_nodes.add(g.head[e1])

    protected_edge = bytearray(E)
    for e in range(E):
        cls = g.edge_classes[e] if g.edge_classes else None
        if (
            cls in BACKBONE_ROAD_CLASSES
            or e in corr_set
            or B_start[e] < early_front_s
            or e in non_uturn_edges
        ):
            protected_edge[e] = 1

    # Nodes touching any protected edge, shelter, depot, early VBlock, or non-U-turn stay full-fidelity
    eligible = bytearray(N)
    for u in range(N):
        if u in sh_set or u in dep_set or u in non_uturn_nodes or V_start[u] < early_front_s:
            continue
        if any(protected_edge[e] for e in g.out[u]) or any(protected_edge[e] for e in g.inc[u]):
            continue
        eligible[u] = 1

    elig_nodes = [u for u in range(N) if eligible[u]]
    elig_origins = sorted(o for o in orig_set if eligible[o])

    if not elig_nodes or not elig_origins:
        return ContractionResult(
            stage="G_town_conservative",
            radius_m=float(radius_m),
            graph=g,
            edge_cap_vps=np.asarray(caps, dtype=np.float64),
            old_to_new_node={u: u for u in range(N)},
            new_to_old_nodes=[[u] for u in range(N)],
            new_edge_orig_edges=[(e,) for e in range(E)],
            origins_mapped=[int(o) for o in origins],
            shelters_mapped=[int(s) for s in shelters],
            depots_mapped=[int(d) for d in depots],
            stats={
                "orig_nodes": N,
                "orig_edges": E,
                "new_nodes": N,
                "new_edges": E,
                "node_reduction_frac": 0.0,
                "edge_reduction_frac": 0.0,
                "clusters_formed": 0,
                "origins_clustered": 0,
                "nodes_absorbed": 0,
                "wall_s": round(time.perf_counter() - t0, 5),
            },
        )

    # 2. Spatial grouping of eligible origins within radius_m + Voronoi assignment of eligible micro-streets
    xy = np.asarray(g.node_xy, dtype=float)
    # Greedily form community seed hubs separated by >= radius_m among eligible origins
    seed_origins: list[int] = []
    seed_xy_list: list[tuple[float, float]] = []
    r2 = float(radius_m) * float(radius_m)
    for o in elig_origins:
        ox, oy = float(xy[o, 0]), float(xy[o, 1])
        too_close = False
        for sx, sy in seed_xy_list:
            dx = ox - sx
            dy = oy - sy
            if dx * dx + dy * dy <= r2:
                too_close = True
                break
        if not too_close:
            seed_origins.append(o)
            seed_xy_list.append((ox, oy))

    tree = cKDTree(np.asarray(seed_xy_list, dtype=float))
    elig_xy = xy[elig_nodes]
    dists, nearest_idx = tree.query(elig_xy, distance_upper_bound=float(radius_m))
    raw_groups: dict[int, set[int]] = defaultdict(set)
    node_group: dict[int, int] = {}
    for u, dist, sidx in zip(elig_nodes, dists.tolist(), nearest_idx.tolist()):
        if math.isfinite(dist) and sidx < len(seed_origins):
            raw_groups[sidx].add(u)
            node_group[u] = sidx

    # Enforce strict non-touching clusters: no directed edge may connect two different clusters,
    # guaranteeing every portal p is unclustered and every supernode c_k has strictly in_deg(c_k) == 0.
    to_uncluster: set[int] = set()
    for u, ga in node_group.items():
        for e in g.out[u]:
            v = g.head[e]
            gb = node_group.get(v)
            if gb is not None and gb != ga:
                # Prefer keeping origins clustered by unclustering non-origin boundary buffers first
                if v not in orig_set:
                    to_uncluster.add(v)
                elif u not in orig_set:
                    to_uncluster.add(u)
                else:
                    # Both endpoints are origins in different clusters -> uncluster higher group node
                    to_uncluster.add(v if gb > ga else u)
    for u in to_uncluster:
        ga = node_group.pop(u, None)
        if ga is not None:
            raw_groups[ga].discard(u)

    # Split each raw spatial group into undirected connected components inside `raw_groups[sidx]`,
    # retaining only components that contain >= 1 origin and >= 2 nodes.
    clusters: list[tuple[set[int], list[int]]] = []
    for sidx in sorted(raw_groups.keys()):
        gset = raw_groups[sidx]
        seen_c: set[int] = set()
        for u0 in sorted(gset):
            if u0 in seen_c:
                continue
            comp: set[int] = set()
            dq: deque[int] = deque([u0])
            seen_c.add(u0)
            while dq:
                x = dq.popleft()
                comp.add(x)
                for e in g.out[x]:
                    y = g.head[e]
                    if y in gset and y not in seen_c:
                        seen_c.add(y)
                        dq.append(y)
                for e in g.inc[x]:
                    y = g.tail[e]
                    if y in gset and y not in seen_c:
                        seen_c.add(y)
                        dq.append(y)
            comp_origs = sorted(x for x in comp if x in orig_set)
            if comp_origs and len(comp) >= 2:
                clusters.append((comp, comp_origs))

    # Precompute exact base reachability + witness paths on `g` so we never accept a cluster
    # collapse that severs the sole feasible exit of ANY reachable origin (inside or outside).
    base_prob = build_reachability_problem(g, sorted(sh_set), H=H, dt=1, shelter_self_admit=True)
    base_res = solve_implicit_backward(base_prob, track_best_arc=True)
    base_reach = base_res.node_leave_by
    base_best_out = base_res.best_out_arc

    # Helper to build G_town from an accepted cluster list
    def _materialize_town(
        acc: list[tuple[set[int], list[int], list[tuple[int, int, int, float, float, tuple[int, ...]]]]],
    ) -> tuple[DynamicGraph, np.ndarray, dict[int, int], list[list[int]], list[tuple[int, ...]]]:
        nc_idx: dict[int, int] = {}
        for ci, (cmp, _, _) in enumerate(acc):
            for u in cmp:
                nc_idx[u] = ci

        o2n: dict[int, int] = {}
        n2o: list[list[int]] = []
        n_wait: list[bool] = []
        n_W: list[list[tuple[int, int]]] = []
        n_VB: list[list[tuple[int, int]]] = []
        n_xy: list[tuple[float, float]] = []

        for u in range(N):
            if u not in nc_idx:
                nid = len(n2o)
                o2n[u] = nid
                n2o.append([u])
                n_wait.append(g.waitable[u])
                n_W.append(list(g.W[u]))
                n_VB.append(list(g.VBlock[u]))
                n_xy.append(g.node_xy[u])

        cl_nid: list[int] = []
        for cmp, cmp_origs, _ps in acc:
            nid = len(n2o)
            cl_nid.append(nid)
            for u in cmp:
                o2n[u] = nid
            n2o.append(sorted(cmp))
            n_wait.append(any(g.waitable[u] for u in cmp_origs))
            v_min = min(V_start[u] for u in cmp)
            vb_list = [(v_min, H)] if v_min <= H else []
            n_VB.append(vb_list)
            n_W.append(list(vb_list))
            ox = float(np.mean([g.node_xy[o][0] for o in cmp_origs]))
            oy = float(np.mean([g.node_xy[o][1] for o in cmp_origs]))
            n_xy.append((ox, oy))

        o2ne: dict[int, int] = {}
        nt: list[int] = []
        nh: list[int] = []
        nD: list[int] = []
        nl: list[float] = []
        nB: list[list[tuple[int, int]]] = []
        nA: list[list[tuple[int, int]]] = []
        ncap: list[float] = []
        ncls: list[str | None] = []
        nnm: list[str | None] = []
        nwy: list[int | None] = []
        norg: list[tuple[int, ...]] = []
        ret_old: list[int] = []

        for e in range(E):
            u = g.tail[e]
            v = g.head[e]
            if u in nc_idx or v in nc_idx:
                continue
            ne = len(nt)
            o2ne[e] = ne
            ret_old.append(e)
            nt.append(o2n[u])
            nh.append(o2n[v])
            nD.append(int(g.D[e]))
            nl.append(float(g.length_m[e]))
            nB.append(list(g.B[e]))
            nA.append(list(g.A[e]))
            ncap.append(caps[e])
            ncls.append(g.edge_classes[e] if g.edge_classes else None)
            nnm.append(g.edge_names[e] if g.edge_names else None)
            nwy.append(g.source_ways[e] if g.source_ways else None)
            norg.append((e,))

        nrev: list[int | None] = [
            o2ne.get(g.reverse_edge[e]) if g.reverse_edge[e] is not None else None
            for e in ret_old
        ]

        for ci, (cmp, _co, pspecs) in enumerate(acc):
            cnid = cl_nid[ci]
            for p, wD, wB, wCap, wLen, rep_es in pspecs:
                pnid = o2n[p]
                nt.append(cnid)
                nh.append(pnid)
                nD.append(int(wD))
                nl.append(float(wLen))
                nB.append([(int(wB), H)] if wB <= H else [])
                if p in sh_set:
                    inc_a = [g.A[eb][-1][1] for eb in g.inc[p] if g.tail[eb] in cmp and g.A[eb]]
                    nA.append([(0, min(inc_a))] if inc_a else [])
                else:
                    nA.append([])
                ncap.append(float(wCap))
                ncls.append("residential")
                nnm.append(f"CommunityEgress_C{ci}")
                nwy.append(None)
                norg.append(rep_es)
                nrev.append(None)

        nforb: set[tuple[int, int]] = set()
        for a, b in g.forbidden:
            na = o2ne.get(a)
            nb = o2ne.get(b)
            if na is not None and nb is not None:
                nforb.add((na, nb))

        nAN = {o2n[u]: list(ivs) for u, ivs in g.AN.items() if u not in nc_idx}
        gt = DynamicGraph(
            H=H,
            n_nodes=len(n2o),
            tail=nt,
            head=nh,
            D=nD,
            waitable=n_wait,
            forbidden=nforb,
            B=nB,
            W=n_W,
            VBlock=n_VB,
            A=nA,
            AN=nAN,
            length_m=nl,
            reverse_edge=nrev,
            node_xy=n_xy,
            edge_names=nnm,
            edge_classes=ncls,
            source_ways=nwy,
        )
        return gt, np.asarray(ncap, dtype=np.float64), o2n, n2o, norg

    # Verify zero inter-cluster edges across all candidate clusters
    all_cand_nodes: set[int] = set()
    for comp, _ in clusters:
        all_cand_nodes.update(comp)

    # 3. For each cluster C_k, find exact conservative witness paths to strictly UNCLUSTERED portals
    accepted_clusters: list[tuple[set[int], list[int], list[tuple[int, int, int, float, float, tuple[int, ...]]]]] = []

    for comp, comp_origs in clusters:
        portals: set[int] = set()
        portal_in_edges: dict[int, list[int]] = defaultdict(list)
        touches_other_cluster = False
        for u in comp:
            for e in g.out[u]:
                hv = g.head[e]
                if hv not in comp:
                    if hv in all_cand_nodes:
                        touches_other_cluster = True
                        break
                    portals.add(hv)
                    portal_in_edges[hv].append(e)
            if touches_other_cluster:
                break
        if touches_other_cluster or not portals:
            continue

        cluster_portal_edges: list[tuple[int, int, int, float, float, tuple[int, ...]]] = []
        best_portal_lb = -1
        for p in sorted(portals):
            best_t: dict[int, int] = {}
            next_e: dict[int, int] = {}
            pq: list[tuple[int, int]] = []
            vp_lim = min(H, V_start[p] - 1) if V_start[p] < INF_TIME else H
            if vp_lim < 0:
                continue

            for eb in portal_in_edges[p]:
                u = g.tail[eb]
                dep = min(vp_lim - g.D[eb], B_start[eb] - 1)
                if V_start[u] < INF_TIME:
                    dep = min(dep, V_start[u] - 1)
                if dep >= 0 and dep > best_t.get(u, -1):
                    best_t[u] = dep
                    next_e[u] = eb
                    heapq.heappush(pq, (-dep, u))

            while pq:
                neg_t, v = heapq.heappop(pq)
                tv = -neg_t
                if tv < best_t.get(v, -1):
                    continue
                for e_in in g.inc[v]:
                    u = g.tail[e_in]
                    if u not in comp:
                        continue
                    if (e_in, next_e[v]) in g.forbidden:
                        continue
                    dep = min(tv - g.D[e_in], B_start[e_in] - 1)
                    if V_start[u] < INF_TIME:
                        dep = min(dep, V_start[u] - 1)
                    if dep >= 0 and dep > best_t.get(u, -1):
                        best_t[u] = dep
                        next_e[u] = e_in
                        heapq.heappush(pq, (-dep, u))

            all_ok = True
            worst_D = 0
            worst_B = INF_TIME
            worst_cap = math.inf
            worst_len = 0.0
            rep_edges: tuple[int, ...] = ()

            for o in comp_origs:
                if o not in best_t:
                    all_ok = False
                    break
                cur = o
                path_es: list[int] = []
                visited_p: set[int] = {o}
                tau = 0
                b_path = INF_TIME
                cap_path = math.inf
                len_path = 0.0
                prev_e: int | None = None
                while cur != p:
                    e_step = next_e.get(cur)
                    if e_step is None:
                        all_ok = False
                        break
                    if prev_e is not None and (prev_e, e_step) in g.forbidden:
                        all_ok = False
                        break
                    if V_start[cur] < INF_TIME:
                        b_path = min(b_path, max(0, V_start[cur] - tau))
                    if B_start[e_step] < INF_TIME:
                        b_path = min(b_path, max(0, B_start[e_step] - tau))
                    tau += int(g.D[e_step])
                    len_path += float(g.length_m[e_step])
                    cap_path = min(cap_path, caps[e_step])
                    path_es.append(e_step)
                    prev_e = e_step
                    cur = g.head[e_step]
                    if cur != p and (cur in visited_p or cur not in comp):
                        all_ok = False
                        break
                    visited_p.add(cur)
                if not all_ok or not path_es:
                    all_ok = False
                    break
                if V_start[p] < INF_TIME:
                    b_path = min(b_path, max(0, V_start[p] - tau))
                if tau > worst_D:
                    worst_D = tau
                    rep_edges = tuple(path_es)
                if b_path < worst_B:
                    worst_B = b_path
                if cap_path < worst_cap:
                    worst_cap = cap_path
                if len_path > worst_len:
                    worst_len = len_path

            if all_ok and worst_D > 0 and worst_B > 0:
                cluster_portal_edges.append((p, worst_D, worst_B, worst_cap, worst_len, rep_edges))
                p_lb = int(base_reach[p])
                if p_lb >= 0:
                    cand_lb = min(p_lb - worst_D, worst_B - 1)
                    if cand_lb > best_portal_lb:
                        best_portal_lb = cand_lb

        any_orig_feas = any(int(base_reach[o]) >= 0 for o in comp_origs)
        if cluster_portal_edges and (not any_orig_feas or best_portal_lb >= 0):
            accepted_clusters.append((comp, comp_origs, cluster_portal_edges))

    # 4. Materialize G_town(r) and restore any bridge cluster whose removal would disconnect
    #    a feasible origin (typically 0-2 refinement passes; preserves strict conservatism).
    g_town, cap_arr, old_to_new_node, new_to_old_nodes, new_orig = _materialize_town(accepted_clusters)
    sh_mapped_cur = [old_to_new_node[int(s)] for s in shelters if int(s) in old_to_new_node]
    for _pass in range(4):
        if not accepted_clusters:
            break
        rt = solve_implicit_backward(
            build_reachability_problem(g_town, sh_mapped_cur, H=H, dt=1, shelter_self_admit=True)
        ).node_leave_by
        disc_origs = [
            o for o in orig_set
            if int(base_reach[o]) >= 0 and int(rt[old_to_new_node[o]]) < 0
        ]
        if not disc_origs:
            break
        # Trace each disconnected origin's optimal path in `g` and un-collapse any cluster it traverses
        nc_map = {u: ci for ci, (cmp, _, _) in enumerate(accepted_clusters) for u in cmp}
        bad_cidxs: set[int] = set()
        for o in disc_origs:
            if o in nc_map:
                bad_cidxs.add(nc_map[o])
            if base_best_out is not None:
                if base_prob.state_mode == "node":
                    cur_s = o
                    for _ in range(N):
                        aidx = int(base_best_out[cur_s])
                        if aidx < 0:
                            break
                        nxt = int(base_prob.arc_v[aidx])
                        if nxt == base_prob.sink_state:
                            break
                        if nxt in nc_map:
                            bad_cidxs.add(nc_map[nxt])
                        cur_s = nxt
                else:
                    # Pick best outgoing edge state of o
                    best_e = max(
                        g.out[o],
                        key=lambda e_i: int(base_res.state_leave_by_step[e_i]),
                        default=-1,
                    )
                    cur_s = best_e
                    for _ in range(E):
                        if cur_s < 0 or cur_s == base_prob.sink_state:
                            break
                        u_h = g.head[cur_s]
                        if u_h in nc_map:
                            bad_cidxs.add(nc_map[u_h])
                        aidx = int(base_best_out[cur_s])
                        if aidx < 0:
                            break
                        cur_s = int(base_prob.arc_v[aidx])
        if not bad_cidxs:
            break
        accepted_clusters = [c for ci, c in enumerate(accepted_clusters) if ci not in bad_cidxs]
        g_town, cap_arr, old_to_new_node, new_to_old_nodes, new_orig = _materialize_town(accepted_clusters)
        sh_mapped_cur = [old_to_new_node[int(s)] for s in shelters if int(s) in old_to_new_node]

    wall_s = time.perf_counter() - t0
    nodes_absorbed = sum(len(c[0]) for c in accepted_clusters)
    origs_clustered = sum(len(c[1]) for c in accepted_clusters)
    return ContractionResult(
        stage="G_town_conservative",
        radius_m=float(radius_m),
        graph=g_town,
        edge_cap_vps=cap_arr,
        old_to_new_node=old_to_new_node,
        new_to_old_nodes=new_to_old_nodes,
        new_edge_orig_edges=new_orig,
        origins_mapped=[old_to_new_node[int(o)] for o in origins if int(o) in old_to_new_node],
        shelters_mapped=sh_mapped_cur,
        depots_mapped=[old_to_new_node[int(d)] for d in depots if int(d) in old_to_new_node],
        stats={
            "orig_nodes": N,
            "orig_edges": E,
            "new_nodes": g_town.n_nodes,
            "new_edges": g_town.n_edges,
            "node_reduction_frac": round(1.0 - g_town.n_nodes / max(1, N), 5),
            "edge_reduction_frac": round(1.0 - g_town.n_edges / max(1, E), 5),
            "clusters_formed": len(accepted_clusters),
            "origins_clustered": origs_clustered,
            "nodes_absorbed": nodes_absorbed,
            "wall_s": round(wall_s, 5),
        },
    )


# ---------------------------------------------------------------------------
# Step 3: Joint Multi-Shelter Dynamic Flow, Min-Cut Attribution & CTM Replay
# ---------------------------------------------------------------------------

FLOW_UNIT_SCALE = 10  # decivehicles (0.1 veh exact integer resolution across dt=10s & 60s)


@dataclass
class JointFlowLeaveByResult:
    """Output of joint multi-shelter time-expanded flow & lexicographic min-cut peeling."""

    dt_s: int
    cap_scale: float
    flow_unit_scale: int
    n_te_nodes: int
    n_te_arcs: int
    total_demand_veh: float
    max_clearable_veh: float
    clearance_frac_at_t0: float
    pre_t0_advance_needed_s: int | None
    minimax_advance_s: int
    origin_free_leave_by_s: dict[int, int]
    origin_lex_leave_by_s: dict[int, int]
    origin_lex_advance_s: dict[int, int]
    origin_bottleneck_road: dict[int, str]
    bottleneck_roads: list[dict[str, Any]]
    all_round_bottleneck_roads: list[dict[str, Any]]
    n_flow_solves: int
    build_s: float
    solve_s: float
    verified_certificates_count: int
    all_certificates_valid: bool
    certificates: list[dict[str, Any]] = field(default_factory=list)


class _TimeExpandedFlowBuilder:
    """Reusable reachability-cone-pruned multi-shelter time-expanded flow network."""

    def __init__(
        self,
        g: DynamicGraph,
        origins: Sequence[int],
        shelters: Sequence[int],
        origin_veh: Mapping[int, float],
        *,
        dt_s: int = 60,
        cap_scale: float = 1.0,
        edge_cap_vps: Sequence[float] | None = None,
        flow_scale: int = FLOW_UNIT_SCALE,
        shift_pre_t0_steps: int = 0,
    ) -> None:
        t0 = time.perf_counter()
        self.g = g
        self.dt_s = int(dt_s)
        self.cap_scale = float(cap_scale)
        self.flow_scale = int(flow_scale)
        self.shift_pre = max(0, int(shift_pre_t0_steps))

        N = g.n_nodes
        E = g.n_edges
        H_eff = int(g.H) + self.shift_pre * self.dt_s
        self.H_eff = H_eff
        T_steps = H_eff // self.dt_s + 1
        self.T_steps = T_steps
        sh_set = {int(s) for s in shelters if 0 <= int(s) < N}
        self.sh_set = sh_set

        caps_raw = _default_edge_caps(g, edge_cap_vps)

        # Edge durations, block steps, node block steps, and shelter admission steps
        # When shift_pre > 0, all fire block times and shelter limits shift right by shift_pre steps
        # (representing unblocked pre-t=0 evacuation capacity).
        d_step = np.empty(E, dtype=np.int32)
        b_step = np.empty(E, dtype=np.int32)
        a_step = np.full(E, -1, dtype=np.int32)
        v_step = np.empty(N, dtype=np.int32)
        cap_int = np.empty(E, dtype=np.int32)

        for u in range(N):
            vs = g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME
            if vs >= INF_TIME or vs > g.H:
                v_step[u] = T_steps
            else:
                v_step[u] = min(T_steps, max(0, vs // self.dt_s + self.shift_pre))

        for e in range(E):
            d_s = int(g.D[e])
            d_step[e] = 1 if d_s > 0 else 0
            if d_s > 0:
                d_step[e] = (d_s + self.dt_s - 1) // self.dt_s
            bs = g.B[e][0][0] if g.B[e] else INF_TIME
            if bs >= INF_TIME or bs > g.H:
                b_step[e] = T_steps
            else:
                b_step[e] = min(T_steps, max(0, bs // self.dt_s + self.shift_pre))

            hv = g.head[e]
            if hv in sh_set and g.A[e]:
                a_hi = min(int(g.A[e][-1][1]), g.H)
                v_hv = g.VBlock[hv][0][0] if g.VBlock[hv] else INF_TIME
                if v_hv < INF_TIME:
                    a_hi = min(a_hi, v_hv - 1)
                if a_hi >= 0:
                    a_step[e] = min(T_steps - 1, a_hi // self.dt_s + self.shift_pre)

            c_val = int(round(caps_raw[e] * self.cap_scale * self.dt_s * self.flow_scale))
            cap_int[e] = max(1, c_val)

        # Shelter admission limit per shelter node
        sh_a_step: dict[int, int] = {}
        full_horizon_shelters: set[int] = set()
        max_a_global = max((int(x) for x in a_step if x >= 0), default=T_steps - 1)
        for s in sh_set:
            inc_a = [int(a_step[e]) for e in g.inc[s] if int(a_step[e]) >= 0]
            an_s = -1
            if g.AN.get(s):
                an_hi = min(int(g.AN[s][-1][1]), g.H)
                v_s = g.VBlock[s][0][0] if g.VBlock[s] else INF_TIME
                if v_s < INF_TIME:
                    an_hi = min(an_hi, v_s - 1)
                if an_hi >= 0:
                    an_s = min(T_steps - 1, an_hi // self.dt_s + self.shift_pre)
            lim = max(inc_a + ([an_s] if an_s >= 0 else []), default=-1)
            if lim >= 0:
                sh_a_step[s] = lim
                if lim >= max_a_global and int(v_step[s]) >= T_steps:
                    full_horizon_shelters.add(s)

        # Compute exact latest safe departure step `lat[v]` to any shelter (backward Dijkstra)
        lat = np.full(N, -1, dtype=np.int32)
        pq_b: list[tuple[int, int]] = []
        for s, lim in sh_a_step.items():
            lat[s] = lim
            heapq.heappush(pq_b, (-lim, s))
        while pq_b:
            neg_t, v = heapq.heappop(pq_b)
            tv = -neg_t
            if tv < lat[v]:
                continue
            for e in g.inc[v]:
                u = g.tail[e]
                if u in full_horizon_shelters:
                    continue
                lim_arr = tv
                if v in sh_set and a_step[e] >= 0 and int(a_step[e]) < lim_arr:
                    lim_arr = int(a_step[e])
                dep = min(lim_arr - int(d_step[e]), int(b_step[e]) - 1, int(v_step[u]) - 1)
                if dep >= 0 and dep > lat[u]:
                    lat[u] = dep
                    heapq.heappush(pq_b, (-dep, u))

        # Active origins with positive demand & feasible free-flow exit
        self.orig_dem_int: dict[int, int] = {}
        self.orig_free_step: dict[int, int] = {}
        for o in origins:
            oi = int(o)
            if oi in sh_set:
                continue
            veh = float(origin_veh.get(oi, 0.0))
            if veh <= 0.0:
                continue
            self.orig_free_step[oi] = int(lat[oi])
            if int(lat[oi]) >= 0:
                self.orig_dem_int[oi] = max(1, int(round(veh * self.flow_scale)))

        self.total_demand_int = int(sum(self.orig_dem_int.values()))
        self.inf_cap = max(1, self.total_demand_int + 1)

        # Compute forward earliest arrival step `ear[v]` from active origins (stopping at full-horizon shelters!)
        ear = np.full(N, T_steps + 1, dtype=np.int32)
        pq_f: list[tuple[int, int]] = []
        for o in self.orig_dem_int:
            ear[o] = 0
            heapq.heappush(pq_f, (0, o))
        while pq_f:
            t, u = heapq.heappop(pq_f)
            if t > ear[u]:
                continue
            if u in full_horizon_shelters:
                continue
            for e in g.out[u]:
                if t >= int(b_step[e]) or t >= int(v_step[u]):
                    continue
                v = g.head[e]
                arr = t + int(d_step[e])
                if arr <= int(lat[v]) and arr < int(v_step[v]) and arr < int(ear[v]):
                    ear[v] = arr
                    heapq.heappush(pq_f, (arr, v))

        self.ear = ear
        self.lat = lat
        self.d_step = d_step
        self.b_step = b_step
        self.a_step = a_step
        self.v_step = v_step
        self.cap_int = cap_int
        self.sh_a_step = sh_a_step
        self.full_horizon_shelters = full_horizon_shelters

        # Assign compact contiguous TE vertex IDs for active (v, t) with ear[v] <= t <= lat[v]
        node_base_id = np.full(N, -1, dtype=np.int32)
        node_t0 = np.zeros(N, dtype=np.int32)
        node_t1 = np.full(N, -1, dtype=np.int32)
        cur_id = 0
        for v in range(N):
            ev = int(ear[v])
            lv = int(lat[v])
            if ev <= lv and lv >= 0:
                hi = min(lv, T_steps - 1)
                if ev <= hi:
                    node_base_id[v] = cur_id
                    node_t0[v] = ev
                    node_t1[v] = hi
                    cur_id += hi - ev + 1

        self.source_id = cur_id
        self.sink_id = cur_id + 1
        self.n_te_nodes = cur_id + 2
        self.node_base_id = node_base_id
        self.node_t0 = node_t0
        self.node_t1 = node_t1

        # Build base arcs as vectorized NumPy arrays (road arcs + holdover arcs + shelter-to-sink arcs)
        rows_l: list[np.ndarray] = []
        cols_l: list[np.ndarray] = []
        caps_l: list[np.ndarray] = []
        # Metadata for road arcs (for bottleneck road attribution on separating cuts)
        road_rows_l: list[np.ndarray] = []
        road_cols_l: list[np.ndarray] = []
        road_eid_l: list[np.ndarray] = []
        road_t_l: list[np.ndarray] = []
        road_cap_l: list[np.ndarray] = []

        # 1. Road-time arcs
        for e in range(E):
            u = g.tail[e]
            v = g.head[e]
            if u in full_horizon_shelters:
                continue
            bu = int(node_base_id[u])
            bv = int(node_base_id[v])
            if bu < 0 or bv < 0:
                continue
            de = int(d_step[e])
            t_lo = max(int(node_t0[u]), int(node_t0[v]) - de)
            t_hi = min(int(node_t1[u]), int(b_step[e]) - 1, int(v_step[u]) - 1, int(node_t1[v]) - de, int(v_step[v]) - 1 - de)
            if v in sh_set and int(a_step[e]) >= 0:
                t_hi = min(t_hi, int(a_step[e]) - de)
            if t_lo > t_hi:
                continue
            ts = np.arange(t_lo, t_hi + 1, dtype=np.int32)
            r_arr = bu + (ts - int(node_t0[u]))
            c_arr = bv + (ts + de - int(node_t0[v]))
            k_arr = np.full(len(ts), int(cap_int[e]), dtype=np.int32)
            rows_l.append(r_arr)
            cols_l.append(c_arr)
            caps_l.append(k_arr)
            road_rows_l.append(r_arr)
            road_cols_l.append(c_arr)
            road_eid_l.append(np.full(len(ts), e, dtype=np.int32))
            road_t_l.append(ts)
            road_cap_l.append(k_arr)

        # 2. Holdover (point-queue storage) arcs (v, t) -> (v, t+1)
        for v in range(N):
            bv = int(node_base_id[v])
            if bv < 0 or v in full_horizon_shelters:
                continue
            t_lo = int(node_t0[v])
            t_hi = min(int(node_t1[v]) - 1, int(v_step[v]) - 2)
            if t_lo > t_hi:
                continue
            ts = np.arange(t_lo, t_hi + 1, dtype=np.int32)
            r_arr = bv + (ts - t_lo)
            c_arr = r_arr + 1
            rows_l.append(r_arr)
            cols_l.append(c_arr)
            caps_l.append(np.full(len(ts), self.inf_cap, dtype=np.int32))

        # 3. Shelter-to-sink arcs (s, t) -> sink_id
        for s, lim in sh_a_step.items():
            bs = int(node_base_id[s])
            if bs < 0:
                continue
            t_lo = int(node_t0[s])
            t_hi = min(int(node_t1[s]), lim)
            if t_lo > t_hi:
                continue
            ts = np.arange(t_lo, t_hi + 1, dtype=np.int32)
            rows_l.append(bs + (ts - t_lo))
            cols_l.append(np.full(len(ts), self.sink_id, dtype=np.int32))
            caps_l.append(np.full(len(ts), self.inf_cap, dtype=np.int32))

        if rows_l:
            self.base_rows = np.concatenate(rows_l)
            self.base_cols = np.concatenate(cols_l)
            self.base_caps = np.concatenate(caps_l)
        else:
            self.base_rows = np.empty(0, dtype=np.int32)
            self.base_cols = np.empty(0, dtype=np.int32)
            self.base_caps = np.empty(0, dtype=np.int32)

        if road_rows_l:
            self.road_rows = np.concatenate(road_rows_l)
            self.road_cols = np.concatenate(road_cols_l)
            self.road_eids = np.concatenate(road_eid_l)
            self.road_ts = np.concatenate(road_t_l)
            self.road_caps = np.concatenate(road_cap_l)
        else:
            self.road_rows = np.empty(0, dtype=np.int32)
            self.road_cols = np.empty(0, dtype=np.int32)
            self.road_eids = np.empty(0, dtype=np.int32)
            self.road_ts = np.empty(0, dtype=np.int32)
            self.road_caps = np.empty(0, dtype=np.int32)

        # Pre-compile static CSR for rows 0 .. source_id - 1 ONCE (only row `source_id` changes per solve!)
        from scipy.sparse import coo_matrix

        if len(self.base_rows) > 0:
            base_mat = coo_matrix(
                (self.base_caps.astype(np.int64), (self.base_rows, self.base_cols)),
                shape=(self.n_te_nodes, self.n_te_nodes),
                dtype=np.int64,
            ).tocsr()
            base_mat.sum_duplicates()
            self._base_csr_data = np.minimum(base_mat.data, self.inf_cap).astype(np.int32)
            self._base_csr_indices = base_mat.indices.astype(np.int32, copy=False)
            self._base_csr_indptr = base_mat.indptr.astype(np.int32, copy=False)
        else:
            self._base_csr_data = np.empty(0, dtype=np.int32)
            self._base_csr_indices = np.empty(0, dtype=np.int32)
            self._base_csr_indptr = np.zeros(self.n_te_nodes + 1, dtype=np.int32)

        self.build_s = time.perf_counter() - t0
        self.n_solves = 0

    def te_node_id(self, v: int, t_step: int) -> int:
        bv = int(self.node_base_id[v])
        if bv < 0:
            return -1
        t0 = int(self.node_t0[v])
        t1 = int(self.node_t1[v])
        if t_step < t0 or t_step > t1:
            return -1
        return bv + (t_step - t0)

    def solve_for_release_steps(
        self,
        release_steps: Mapping[int, int],
        *,
        extract_cut: bool = False,
        build_certificate: bool = False,
        cert_label: str = "",
    ) -> tuple[int, np.ndarray | None, dict[str, Any] | None]:
        """Solve exact integer max-flow for given per-origin release steps `tau[o]`."""
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import maximum_flow

        # Aggregate source arcs by target TE node (usually distinct, sum duplicates just in case)
        src_by_col: dict[int, int] = {}
        for o, dem in self.orig_dem_int.items():
            tau = int(release_steps.get(o, 0))
            nid = self.te_node_id(o, tau)
            if nid >= 0 and dem > 0:
                src_by_col[nid] = min(self.inf_cap, src_by_col.get(nid, 0) + dem)

        if not src_by_col or len(self._base_csr_data) == 0:
            return 0, None, None

        # Fast O(nnz) append of row `source_id` (rows `source_id` and `sink_id` are empty in base CSR!)
        sorted_cols = sorted(src_by_col.keys())
        src_cols_arr = np.asarray(sorted_cols, dtype=np.int32)
        src_caps_arr = np.asarray([src_by_col[c] for c in sorted_cols], dtype=np.int32)
        n_src = len(sorted_cols)

        data = np.concatenate([self._base_csr_data, src_caps_arr])
        indices = np.concatenate([self._base_csr_indices, src_cols_arr])
        indptr = self._base_csr_indptr.copy()
        nnz_base = int(indptr[self.source_id])
        indptr[self.source_id + 1] = nnz_base + n_src
        indptr[self.sink_id + 1] = nnz_base + n_src

        mat_i32 = csr_matrix((data, indices, indptr), shape=(self.n_te_nodes, self.n_te_nodes))

        res = maximum_flow(mat_i32, self.source_id, self.sink_id, method="dinic")
        self.n_solves += 1
        flow_val = int(res.flow_value)

        if not extract_cut and not build_certificate:
            return flow_val, None, None

        # Extract residual graph R = mat_i32 - res.flow (SciPy flow is skew-symmetric!)
        flow_csr = res.flow
        residual = (mat_i32 - flow_csr).tocsr()
        residual.eliminate_zeros()

        # BFS from source_id on residual > 0 to get exact separating min-cut S_cut
        in_s = np.zeros(self.n_te_nodes, dtype=bool)
        in_s[self.source_id] = True
        dq: deque[int] = deque([self.source_id])
        r_indptr = residual.indptr
        r_indices = residual.indices
        r_data = residual.data
        while dq:
            u = dq.popleft()
            for pos in range(r_indptr[u], r_indptr[u + 1]):
                if r_data[pos] > 0:
                    v = int(r_indices[pos])
                    if not in_s[v]:
                        in_s[v] = True
                        dq.append(v)

        cert: dict[str, Any] | None = None
        if build_certificate:
            # Build clean positive-flow arc list matching mat_i32 entries
            # For each (u, v) in mat_i32, actual forward flow is max(0, flow_csr[u, v]).
            # Handle bidirectional (u, v) and (v, u) pairs accurately by querying flow_csr.
            f_dok = flow_csr.tocsr()
            coo_c = mat_i32.tocoo()
            u_arr = coo_c.row
            v_arr = coo_c.col
            k_arr = coo_c.data
            # Vectorized lookup of flow values along (u_arr, v_arr)
            f_vals = np.asarray(f_dok[u_arr, v_arr]).ravel()
            f_pos = np.maximum(0, f_vals).astype(np.int64)
            arcs_list = [
                [int(u), int(v), int(k), int(fl)]
                for u, v, k, fl in zip(u_arr.tolist(), v_arr.tolist(), k_arr.tolist(), f_pos.tolist())
            ]
            s_cut_nodes = np.nonzero(in_s)[0].tolist()
            # Compute cut capacity independently
            cut_mask = in_s[u_arr] & (~in_s[v_arr])
            cut_cap = int(np.sum(k_arr[cut_mask], dtype=np.int64))
            cert = {
                "label": cert_label,
                "n_nodes": int(self.n_te_nodes),
                "source": int(self.source_id),
                "sink": int(self.sink_id),
                "flow_value": int(flow_val),
                "cut_capacity": int(cut_cap),
                "s_cut": s_cut_nodes,
                "arcs": arcs_list,
            }

        return flow_val, in_s, cert

    def attribute_cut_bottlenecks(self, in_s: np.ndarray) -> list[dict[str, Any]]:
        """Map saturated road-time arcs crossing `in_s -> ~in_s` back to physical road names."""
        if len(self.road_rows) == 0:
            return []
        cross = in_s[self.road_rows] & (~in_s[self.road_cols])
        idxs = np.nonzero(cross)[0]
        if len(idxs) == 0:
            return []

        by_road: dict[str, dict[str, Any]] = {}
        names = self.g.edge_names
        classes = self.g.edge_classes
        tot_cut_units = 0
        for idx in idxs.tolist():
            e = int(self.road_eids[idx])
            t_s = (int(self.road_ts[idx]) - self.shift_pre) * self.dt_s
            cap_u = int(self.road_caps[idx])
            tot_cut_units += cap_u
            nm = (names[e] if names and names[e] else None) or f"Unnamed_{classes[e] if classes else 'road'}_E{e}"
            rec = by_road.get(nm)
            if rec is None:
                rec = {
                    "road_name": nm,
                    "road_class": (classes[e] if classes else None) or "unknown",
                    "cut_capacity_veh": 0.0,
                    "n_cut_arcs": 0,
                    "t_min_s": t_s,
                    "t_max_s": t_s,
                    "edge_ids": set(),
                }
                by_road[nm] = rec
            rec["cut_capacity_veh"] += cap_u / float(self.flow_scale)
            rec["n_cut_arcs"] += 1
            if t_s < rec["t_min_s"]:
                rec["t_min_s"] = t_s
            if t_s > rec["t_max_s"]:
                rec["t_max_s"] = t_s
            rec["edge_ids"].add(e)

        tot_veh = max(1e-9, tot_cut_units / float(self.flow_scale))
        out: list[dict[str, Any]] = []
        for rec in by_road.values():
            out.append({
                "road_name": rec["road_name"],
                "road_class": rec["road_class"],
                "cut_capacity_veh": round(rec["cut_capacity_veh"], 2),
                "cut_share": round(rec["cut_capacity_veh"] / tot_veh, 4),
                "n_cut_arcs": rec["n_cut_arcs"],
                "n_distinct_edges": len(rec["edge_ids"]),
                "t_min_s": int(rec["t_min_s"]),
                "t_max_s": int(rec["t_max_s"]),
            })
        out.sort(key=lambda r: (-r["cut_capacity_veh"], r["road_name"]))
        return out

    def attribute_origin_bottlenecks(
        self,
        in_s: np.ndarray,
        origins: Sequence[int],
    ) -> dict[int, str]:
        """Attribute each origin in `origins` to the controlling downstream saturated road
        crossing `in_s -> ~in_s`, reached via internal non-cut arcs inside `in_s`."""
        if len(self.road_rows) == 0:
            return {}
        in_u = in_s[self.road_rows]
        in_v = in_s[self.road_cols]
        cross_idxs = np.nonzero(in_u & (~in_v))[0]
        if len(cross_idxs) == 0:
            return {}
        internal_idxs = np.nonzero(in_u & in_v)[0]

        E = self.g.n_edges
        has_internal = bytearray(E)
        if len(internal_idxs) > 0:
            for e_id in np.unique(self.road_eids[internal_idxs]).tolist():
                has_internal[int(e_id)] = 1

        cut_cap_edge: dict[int, int] = defaultdict(int)
        for idx in cross_idxs.tolist():
            cut_cap_edge[int(self.road_eids[idx])] += int(self.road_caps[idx])

        names = self.g.edge_names
        classes = self.g.edge_classes

        def _road_label(e_id: int) -> tuple[str, bool]:
            nm = names[e_id] if names and names[e_id] else None
            if nm:
                return str(nm), True
            cls = (classes[e_id] if classes else None) or "road"
            return f"Unnamed_{cls}_E{e_id}", False

        result: dict[int, str] = {}
        for o in origins:
            oi = int(o)
            visited: set[int] = {oi}
            dq: deque[int] = deque([oi])
            while dq:
                u = dq.popleft()
                for e in self.g.out[u]:
                    if has_internal[e]:
                        v = self.g.head[e]
                        if v not in visited:
                            visited.add(v)
                            dq.append(v)

            named_scores: dict[str, int] = defaultdict(int)
            all_scores: dict[str, int] = defaultdict(int)
            for u in visited:
                for e in self.g.out[u]:
                    c_u = cut_cap_edge.get(e, 0)
                    if c_u > 0:
                        lbl, is_named = _road_label(e)
                        all_scores[lbl] += c_u
                        if is_named:
                            named_scores[lbl] += c_u

            if named_scores:
                # Pick highest-capacity named bottleneck road reachable from o (tie-break by name)
                top_nm = min(named_scores.items(), key=lambda kv: (-kv[1], kv[0]))[0]
                result[oi] = top_nm
            elif all_scores:
                top_nm = min(all_scores.items(), key=lambda kv: (-kv[1], kv[0]))[0]
                result[oi] = top_nm
        return result


def solve_joint_flow_leave_by(
    g: DynamicGraph,
    origins: Sequence[int],
    shelters: Sequence[int],
    origin_veh: Mapping[int, float],
    *,
    dt_s: int = 60,
    cap_scale: float = 1.0,
    edge_cap_vps: Sequence[float] | None = None,
    max_peel_rounds: int = 20,
    compute_pre_t0_if_deficit: bool = True,
    verify_certificates: bool = True,
    return_certificates: bool = False,
) -> JointFlowLeaveByResult:
    """Solve joint multi-shelter time-expanded flow, minimax/lexicographic leave-by shifts,
    per-corridor bottleneck attribution, and zero-solver-import min-cut certification."""
    from scripts.run_exp16_verify_certificate import verify_flow_and_mincut_certificate

    net = _TimeExpandedFlowBuilder(
        g, origins, shelters, origin_veh,
        dt_s=dt_s, cap_scale=cap_scale, edge_cap_vps=edge_cap_vps,
    )
    t0_solve = time.perf_counter()

    orig_list = sorted(net.orig_dem_int.keys())
    free_step = {o: int(net.orig_free_step[o]) for o in orig_list}
    free_sec = {int(o): (int(net.orig_free_step[int(o)]) * dt_s if int(net.orig_free_step[int(o)]) >= 0 else -1) for o in origins if int(o) in net.orig_free_step}

    certs_checked: list[dict[str, Any]] = []
    n_verified = 0
    all_valid = True

    def _check_cert(cert: dict[str, Any] | None) -> None:
        nonlocal n_verified, all_valid
        if cert is None:
            return
        if verify_certificates:
            ok, errs = verify_flow_and_mincut_certificate(cert)
            n_verified += 1
            if not ok:
                all_valid = False
                raise RuntimeError(f"Flow/min-cut certificate failed stdlib verification ({cert.get('label')}): {errs[:5]}")
        if return_certificates:
            certs_checked.append(cert)

    # 1. Maximum clearable flow from t = 0 (tau_o = 0 for all active origins)
    t0_releases = {o: 0 for o in orig_list}
    f_max, in_s_t0, cert_t0 = net.solve_for_release_steps(
        t0_releases, extract_cut=True, build_certificate=verify_certificates or return_certificates, cert_label=f"t0_maxflow_dt{dt_s}"
    )
    _check_cert(cert_t0)
    f_target = f_max

    # If F_max < total_demand, optionally compute exact pre-t=0 advance needed to clear 100%
    pre_t0_advance_s: int | None = None
    if f_max < net.total_demand_int and compute_pre_t0_if_deficit:
        # Exponential + binary search for smallest pre-t=0 shift (in steps) clearing 100% of demand
        # Capped at 4 hours pre-t=0 (240 min) so pathological uncapacitated deficits don't explode
        max_pre_steps = min(4 * 3600 // dt_s, 240)
        lo_p, hi_p = 1, max_pre_steps
        # Quick feasibility check at hi_p
        net_hi = _TimeExpandedFlowBuilder(
            g, origins, shelters, origin_veh,
            dt_s=dt_s, cap_scale=cap_scale, edge_cap_vps=edge_cap_vps, shift_pre_t0_steps=hi_p
        )
        f_hi, _, _ = net_hi.solve_for_release_steps({o: 0 for o in net_hi.orig_dem_int})
        if f_hi >= net_hi.total_demand_int:
            while lo_p < hi_p:
                mid_p = (lo_p + hi_p) // 2
                net_m = _TimeExpandedFlowBuilder(
                    g, origins, shelters, origin_veh,
                    dt_s=dt_s, cap_scale=cap_scale, edge_cap_vps=edge_cap_vps, shift_pre_t0_steps=mid_p
                )
                fm, _, _ = net_m.solve_for_release_steps({o: 0 for o in net_m.orig_dem_int})
                if fm >= net_m.total_demand_int:
                    hi_p = mid_p
                else:
                    lo_p = mid_p + 1
            pre_t0_advance_s = int(lo_p * dt_s)

    # 2. Binary search minimum uniform advance `Delta_minimax` (in steps) achieving `f_target`
    max_free_step = max(free_step.values(), default=0)

    def _releases_with(pinned: Mapping[int, int], unpinned_adv: int) -> dict[int, int]:
        out: dict[int, int] = {}
        for o in orig_list:
            adv = pinned[o] if o in pinned else unpinned_adv
            out[o] = max(0, free_step[o] - adv)
        return out

    lo, hi = 0, max_free_step
    while lo < hi:
        mid = (lo + hi) // 2
        fm, _, _ = net.solve_for_release_steps(_releases_with({}, mid))
        if fm >= f_target:
            hi = mid
        else:
            lo = mid + 1
    minimax_adv_steps = lo

    # Extract binding min-cut at minimax_adv_steps - 1 (or t0 cut if deficit at t=0)
    primary_bottlenecks: list[dict[str, Any]] = []
    in_s_bind: np.ndarray | None = None
    f_bind: int = f_target
    if minimax_adv_steps > 0:
        f_bind, in_s_bind, cert_bind = net.solve_for_release_steps(
            _releases_with({}, minimax_adv_steps - 1),
            extract_cut=True,
            build_certificate=verify_certificates or return_certificates,
            cert_label=f"minimax_binding_cut_dt{dt_s}",
        )
        _check_cert(cert_bind)
        if in_s_bind is not None:
            primary_bottlenecks = net.attribute_cut_bottlenecks(in_s_bind)
    elif in_s_t0 is not None:
        primary_bottlenecks = net.attribute_cut_bottlenecks(in_s_t0)

    # 3. Iterative Lexicographic Min-Cut Peeling -> individualized L_flow_lex(o) & per-origin bottleneck road
    pinned_adv: dict[int, int] = {}
    origin_bneck: dict[int, str] = {}
    all_round_bneck_agg: dict[str, dict[str, Any]] = {}
    unpinned: set[int] = set(orig_list)
    cur_hi = minimax_adv_steps

    for rnd in range(max_peel_rounds):
        if not unpinned:
            break
        if rnd == 0:
            # Reuse minimax binary search & binding cut already computed above!
            d_cur = minimax_adv_steps
        else:
            lo_r, hi_r = 0, cur_hi
            while lo_r < hi_r:
                mid_r = (lo_r + hi_r) // 2
                fm, _, _ = net.solve_for_release_steps(_releases_with(pinned_adv, mid_r))
                if fm >= f_target:
                    hi_r = mid_r
                else:
                    lo_r = mid_r + 1
            d_cur = lo_r
        cur_hi = d_cur
        if d_cur == 0:
            for o in unpinned:
                pinned_adv[o] = 0
                origin_bneck[o] = "None (uncongested)"
            unpinned.clear()
            break

        # Extract separating min-cut at d_cur - 1 to identify which unpinned origins are blocked by this cut
        rel_below = _releases_with(pinned_adv, d_cur - 1)
        if rnd == 0 and in_s_bind is not None:
            f_below, in_s_r = f_bind, in_s_bind
        else:
            f_below, in_s_r, _ = net.solve_for_release_steps(rel_below, extract_cut=True)
        if in_s_r is None or f_below >= f_target:
            for o in unpinned:
                pinned_adv[o] = d_cur
                origin_bneck[o] = primary_bottlenecks[0]["road_name"] if primary_bottlenecks else "Shared bottleneck"
            unpinned.clear()
            break

        rnd_bnecks = net.attribute_cut_bottlenecks(in_s_r)
        for rb in rnd_bnecks[:8]:
            nm = rb["road_name"]
            prev = all_round_bneck_agg.get(nm)
            if prev is None or rb["cut_capacity_veh"] > prev["cut_capacity_veh"]:
                all_round_bneck_agg[nm] = dict(rb, first_peel_round=rnd, peel_advance_s=int(d_cur * dt_s))
        fallback_rd = rnd_bnecks[0]["road_name"] if rnd_bnecks else (
            primary_bottlenecks[0]["road_name"] if primary_bottlenecks else "Shared bottleneck"
        )

        newly_pinned: list[int] = []
        for o in sorted(unpinned):
            te_o = net.te_node_id(o, rel_below[o])
            if te_o >= 0 and bool(in_s_r[te_o]):
                newly_pinned.append(o)
        if not newly_pinned:
            # Coupled fallback: pin remaining unpinned origins at d_cur
            newly_pinned = sorted(unpinned)
        per_o_rd = net.attribute_origin_bottlenecks(in_s_r, newly_pinned)
        for o in newly_pinned:
            pinned_adv[o] = d_cur
            origin_bneck[o] = per_o_rd.get(o, fallback_rd)
            unpinned.discard(o)

    # Pin any leftover origins (if max_peel_rounds reached) conservatively at cur_hi
    for o in sorted(unpinned):
        pinned_adv[o] = cur_hi
        origin_bneck[o] = primary_bottlenecks[0]["road_name"] if primary_bottlenecks else "Shared bottleneck"

    # Final certified solve of the exact individualized lexicographic schedule
    final_rel = {o: max(0, free_step[o] - pinned_adv[o]) for o in orig_list}
    f_final, _, cert_final = net.solve_for_release_steps(
        final_rel,
        extract_cut=True,
        build_certificate=verify_certificates or return_certificates,
        cert_label=f"lex_final_schedule_dt{dt_s}",
    )
    _check_cert(cert_final)
    if f_final < f_target:
        raise RuntimeError(f"Final lexicographic schedule flow {f_final} < target {f_target}")

    lex_leave_by_s: dict[int, int] = {}
    lex_advance_s: dict[int, int] = {}
    for o in origins:
        oi = int(o)
        if oi in free_step:
            lb_f = free_step[oi] * dt_s
            lb_l = final_rel[oi] * dt_s
            lex_leave_by_s[oi] = lb_l
            lex_advance_s[oi] = lb_f - lb_l
        elif oi in free_sec:
            lex_leave_by_s[oi] = free_sec[oi]
            lex_advance_s[oi] = 0

    solve_s = time.perf_counter() - t0_solve
    return JointFlowLeaveByResult(
        dt_s=dt_s,
        cap_scale=cap_scale,
        flow_unit_scale=net.flow_scale,
        n_te_nodes=net.n_te_nodes,
        n_te_arcs=int(len(net.base_rows) + len(orig_list)),
        total_demand_veh=round(net.total_demand_int / float(net.flow_scale), 2),
        max_clearable_veh=round(f_max / float(net.flow_scale), 2),
        clearance_frac_at_t0=round(f_max / max(1.0, float(net.total_demand_int)), 5),
        pre_t0_advance_needed_s=pre_t0_advance_s,
        minimax_advance_s=int(minimax_adv_steps * dt_s),
        origin_free_leave_by_s=free_sec,
        origin_lex_leave_by_s=lex_leave_by_s,
        origin_lex_advance_s=lex_advance_s,
        origin_bottleneck_road=origin_bneck,
        bottleneck_roads=primary_bottlenecks[:12],
        all_round_bottleneck_roads=sorted(
            all_round_bneck_agg.values(), key=lambda r: (-r["cut_capacity_veh"], r["road_name"])
        )[:20],
        n_flow_solves=net.n_solves,
        build_s=round(net.build_s, 5),
        solve_s=round(solve_s, 5),
        verified_certificates_count=n_verified,
        all_certificates_valid=all_valid,
        certificates=certs_checked,
    )


def solve_max_total_slack_lp(
    g: DynamicGraph,
    origins: Sequence[int],
    shelters: Sequence[int],
    origin_veh: Mapping[int, float],
    *,
    dt_s: int = 60,
    cap_scale: float = 1.0,
    edge_cap_vps: Sequence[float] | None = None,
    target_clearable_veh: float | None = None,
) -> dict[str, Any]:
    """Solve exact Maximum Total-Slack schedule via HiGHS LP on the time-expanded flow network.

    Maximizes total vehicle-weighted departure time `sum_{o,t} t * y_{o,t}` subject to clearing
    `target_clearable_veh` (or maximum achievable flow if None) and respecting exact road-time
    capacities and flow conservation at every `(v, t)` node.
    """
    from scipy.optimize import linprog
    from scipy.sparse import csc_matrix

    t0 = time.perf_counter()
    net = _TimeExpandedFlowBuilder(
        g, origins, shelters, origin_veh,
        dt_s=dt_s, cap_scale=cap_scale, edge_cap_vps=edge_cap_vps,
    )
    if target_clearable_veh is None:
        f_max_int, _, _ = net.solve_for_release_steps({o: 0 for o in net.orig_dem_int})
        target_veh = f_max_int / float(net.flow_scale)
    else:
        target_veh = float(target_clearable_veh)

    orig_list = sorted(net.orig_dem_int.keys())
    n_base_arcs = len(net.base_rows)
    if n_base_arcs == 0 or not orig_list or target_veh <= 0.0:
        return {"status": "empty", "cleared_veh": 0.0, "total_slack_veh_min": 0.0, "wall_s": 0.0}

    # Variables:
    #   [0 .. n_base_arcs - 1]        : flow on each base arc (road, holdover, shelter->sink) in vehicles
    #   [n_base_arcs .. n_vars - 1]   : y_{o, t} = vehicles departing origin `o` at step `t`
    y_origs: list[int] = []
    y_steps: list[int] = []
    y_te_nodes: list[int] = []
    y_orig_idx: list[int] = []
    for o_idx, o in enumerate(orig_list):
        t0_o = int(net.node_t0[o])
        t1_o = int(net.node_t1[o])
        if t1_o < t0_o:
            continue
        for t in range(t0_o, t1_o + 1):
            y_origs.append(o)
            y_steps.append(t)
            y_te_nodes.append(net.te_node_id(o, t))
            y_orig_idx.append(o_idx)

    n_y = len(y_origs)
    n_vars = n_base_arcs + n_y
    n_phys_te = net.source_id  # vertices 0 .. source_id - 1 (exclude source and sink)

    # Objective: minimize -sum_{o,t} (t * dt_s / 60.0) * y_{o,t}
    c_obj = np.zeros(n_vars, dtype=np.float64)
    c_obj[n_base_arcs:] = -np.asarray(y_steps, dtype=np.float64) * (float(dt_s) / 60.0)

    # Variable bounds as clean (n_vars, 2) array
    ub = np.empty(n_vars, dtype=np.float64)
    ub[:n_base_arcs] = net.base_caps.astype(np.float64) / float(net.flow_scale)
    ub[n_base_arcs:] = np.inf
    bounds = np.column_stack([np.zeros(n_vars, dtype=np.float64), ub])

    # Equality constraints:
    #   Rows 0 .. n_phys_te - 1 : flow conservation (sum_in + y_{v,t} - sum_out == 0)
    #   Row n_phys_te           : sum_{o,t} y_{o,t} == target_veh
    arc_ids = np.arange(n_base_arcs, dtype=np.int32)
    mask_u = net.base_rows < n_phys_te
    mask_v = net.base_cols < n_phys_te
    y_ids = np.arange(n_base_arcs, n_vars, dtype=np.int32)

    eq_rows = np.concatenate([
        net.base_rows[mask_u],
        net.base_cols[mask_v],
        np.asarray(y_te_nodes, dtype=np.int32),
        np.full(n_y, n_phys_te, dtype=np.int32),
    ])
    eq_cols = np.concatenate([
        arc_ids[mask_u],
        arc_ids[mask_v],
        y_ids,
        y_ids,
    ])
    eq_vals = np.concatenate([
        np.full(int(mask_u.sum()), -1.0, dtype=np.float64),
        np.full(int(mask_v.sum()), +1.0, dtype=np.float64),
        np.full(n_y, +1.0, dtype=np.float64),
        np.full(n_y, +1.0, dtype=np.float64),
    ])
    A_eq = csc_matrix((eq_vals, (eq_rows, eq_cols)), shape=(n_phys_te + 1, n_vars))
    b_eq = np.zeros(n_phys_te + 1, dtype=np.float64)
    b_eq[n_phys_te] = target_veh

    # Inequality constraints: sum_t y_{o,t} <= dem[o] for each origin o
    A_ub = csc_matrix(
        (np.ones(n_y, dtype=np.float64), (np.asarray(y_orig_idx, dtype=np.int32), y_ids)),
        shape=(len(orig_list), n_vars),
    )
    b_ub = np.asarray([net.orig_dem_int[o] / float(net.flow_scale) for o in orig_list], dtype=np.float64)

    lp_res = linprog(
        c=c_obj,
        A_ub=A_ub,
        b_ub=b_ub,
        A_eq=A_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
        options={"presolve": True},
    )
    wall_s = time.perf_counter() - t0
    if not lp_res.success or lp_res.x is None:
        return {
            "status": f"failed:{lp_res.message}",
            "cleared_veh": 0.0,
            "total_slack_veh_min": 0.0,
            "wall_s": round(wall_s, 4),
        }

    y_sol = lp_res.x[n_base_arcs:]
    by_o_mean: dict[int, float] = {}
    by_o_first: dict[int, int] = {}
    by_o_last: dict[int, int] = {}
    by_o_cleared: dict[int, float] = {}

    acc_w: dict[int, float] = defaultdict(float)
    acc_tw: dict[int, float] = defaultdict(float)
    for o, t_st, val in zip(y_origs, y_steps, y_sol.tolist()):
        if val > 1.0e-6:
            t_sec = t_st * dt_s
            acc_w[o] += val
            acc_tw[o] += val * t_sec
            if o not in by_o_first or t_sec < by_o_first[o]:
                by_o_first[o] = t_sec
            if o not in by_o_last or t_sec > by_o_last[o]:
                by_o_last[o] = t_sec

    for o in orig_list:
        w = acc_w.get(o, 0.0)
        by_o_cleared[o] = round(w, 2)
        if w > 1.0e-6:
            by_o_mean[o] = round(acc_tw[o] / w, 1)
        else:
            by_o_mean[o] = -1.0
            by_o_first[o] = -1
            by_o_last[o] = -1

    return {
        "status": "optimal",
        "cleared_veh": round(float(np.sum(y_sol)), 2),
        "total_slack_veh_min": round(float(-lp_res.fun), 2),
        "n_lp_vars": n_vars,
        "n_lp_eq": n_phys_te + 1,
        "origin_mean_dep_s": by_o_mean,
        "origin_first_dep_s": by_o_first,
        "origin_last_dep_s": by_o_last,
        "origin_cleared_veh": by_o_cleared,
        "wall_s": round(wall_s, 4),
    }


def build_deadline_constrained_departure_weights(
    origin_deadlines_s: Mapping[int, int],
    *,
    H_s: int,
    dt_s: int = 15,
    wave_width_s: int = 3600,
) -> dict[int, np.ndarray]:
    """Construct exact normalized per-origin CTM departure weights finishing strictly by `L(v)`.

    For each origin `v` with advised leave-by `L(v)`:
      - If `L(v) <= 0`: all vehicles mobilize immediately in step 0 (`w[0] = 1.0`).
      - Else: map the frozen logistic S-curve departure profile onto the time interval
        `[max(0, L(v) - wave_width_s), L(v)]`, with zero departures strictly after `L(v)`.
    """
    from .ctm_traffic import _scurve_departure_weights

    n_steps = max(1, int(H_s) // int(dt_s))
    out: dict[int, np.ndarray] = {}
    for o, dl_raw in origin_deadlines_s.items():
        oi = int(o)
        dl = int(dl_raw)
        w = np.zeros(n_steps, dtype=np.float64)
        if dl < dt_s:
            w[0] = 1.0
            out[oi] = w
            continue
        end_step = min(n_steps - 1, dl // dt_s)
        width_steps = max(1, min(end_step + 1, int(wave_width_s) // int(dt_s)))
        start_step = max(0, end_step - width_steps + 1)
        span = end_step - start_step + 1
        sub_w = _scurve_departure_weights(span, dt_s, t_mob_s=span * dt_s)
        s_sub = float(sub_w.sum())
        if s_sub <= 0.0:
            w[start_step : end_step + 1] = 1.0 / float(span)
        else:
            w[start_step : end_step + 1] = sub_w / s_sub
        out[oi] = w
    return out


def compute_node_leave_by_from_td(
    g: DynamicGraph,
    shelters: Sequence[int],
    d_td: Any,
    *,
    shelter_self_admit: bool = True,
) -> dict[int, int]:
    """Compute exact per-node FIFO time-dependent leave-by using frozen `_backward_leave_by_td`."""
    from .dynamic_router import _backward_leave_by_td

    sh_set = {int(s) for s in shelters if 0 <= int(s) < g.n_nodes}
    best_g, B_start, V_start = _backward_leave_by_td(g, sh_set, d_td)
    node_lb: dict[int, int] = {}
    for u in range(g.n_nodes):
        lb = -1
        for j in g.out[u]:
            if best_g[j] >= 0:
                dl = d_td.latest_dep_for_arrival(j, best_g[j])
                if dl >= 0:
                    cand = min(dl, B_start[j] - 1)
                    if cand > lb:
                        lb = cand
        if u in sh_set:
            if g.AN.get(u):
                lb = max(lb, min(g.AN[u][-1][1], g.H))
            elif shelter_self_admit:
                inc_a = [g.A[e][-1][1] for e in g.inc[u] if g.A[e]]
                if inc_a:
                    lb = max(lb, min(max(inc_a), g.H))
        if V_start[u] < INF_TIME and lb >= 0:
            lb = min(lb, V_start[u] - 1)
        node_lb[u] = int(lb)
    return node_lb


def run_ctm_leave_by_and_replay(
    *,
    g: DynamicGraph,
    origins: Sequence[int],
    shelters: Sequence[int],
    origin_pop: Mapping[int, float],
    adapter: Any,
    flow_leave_by_s: Mapping[int, int],
    t_mob_s: int = 3600,
    occupancy: float = 1.8,
    cap_scale: float = 1.0,
    lag_safety_buffer_s: float = 1800.0,
    gate_hold_horizon_s: float = 300.0,
) -> dict[str, Any]:
    """Run Steps 3B and 3C inside frozen `run_strategy_simulation`:
      - Baseline S1, S3, S4 -> extract exact FIFO CTM leave-by (`L_CTM_S1`, `L_CTM_S3`, `L_CTM_S4_civ`, `L_CTM_S4_van`)
      - Closed-loop physical replay of departures finishing by `L_free` vs `L_flow` vs `L_CTM`
        under S1, S3, and S4, verifying mass_err < 1e-12 and 0 FIFO violations.
    """
    from .dynamic_router import (
        RouterConfig,
        build_shared_dynamic_ctm_network,
        enumerate_exit_corridors,
        run_strategy_simulation,
    )

    sh_list = sorted({int(s) for s in shelters if 0 <= int(s) < g.n_nodes})
    sh_set = set(sh_list)
    orig_list = [int(o) for o in origins if 0 <= int(o) < g.n_nodes and int(o) not in sh_set]
    origin_veh = {
        int(v): max(1.0, float(pop) / float(occupancy))
        for v, pop in origin_pop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }

    cfg = RouterConfig(
        mobilization_horizon_s=int(t_mob_s),
        occupancy=float(occupancy),
        lag_safety_buffer_s=float(lag_safety_buffer_s),
        gate_hold_horizon_s=float(gate_hold_horizon_s),
    )

    corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), sh_list, max_corridors=cfg.max_corridors)
    shared_ctm = build_shared_dynamic_ctm_network(g, origin_veh, sh_list, corridors, dt_s=cfg.dt_s)

    # Evaluate oracle/adapter hazard stream once across all 5-minute routing ticks
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]
    eval_edges_set: set[int] = set(shared_ctm.allowed_edges)
    for c in corridors:
        eval_edges_set.update(c.edges)
        eval_edges_set.update(c.reverse_edges)
    for e in range(g.n_edges):
        if g.B[e]:
            eval_edges_set.add(e)
    for e in list(eval_edges_set):
        rv = g.reverse_edge[e]
        if rv is not None and 0 <= rv < g.n_edges:
            eval_edges_set.add(rv)
    eval_edges = sorted(eval_edges_set)
    hazard_stream = adapter.evaluate_stream(g, ticks, edge_ids=eval_edges)

    # Free-flow exact leave-by
    free_res = solve_implicit_backward(
        build_reachability_problem(g, sh_list, H=g.H, dt=1, shelter_self_admit=True)
    )
    L_free = {o: int(free_res.node_leave_by[o]) for o in orig_list}

    # Baseline S1, S3, S4 CTM runs
    base_sims: dict[str, Any] = {}
    L_ctm_civ: dict[str, dict[int, int]] = {}
    L_ctm_van: dict[str, dict[int, int]] = {}
    max_mass_err = 0.0
    fifo_viol_tot = 0

    for strat in ("S1", "S3", "S4"):
        sim = run_strategy_simulation(
            g,
            origin_pop,
            sh_list,
            hazard_stream,
            strategy=strat,
            cfg=cfg,
            corridors=corridors,
            shared_ctm=shared_ctm,
            adapter_name=f"exp16_cap{cap_scale}",
            capacity_scale=cap_scale,
        )
        base_sims[strat] = sim
        max_mass_err = max(max_mass_err, float(sim.max_mass_conservation_rel_err))
        fifo_viol_tot += int(sim.fifo_violations_civ) + int(sim.fifo_violations_van)

        lb_c = compute_node_leave_by_from_td(g, sh_list, sim.d_td_civ)
        L_ctm_civ[strat] = {o: lb_c[o] for o in orig_list}
        if strat == "S4":
            lb_v = compute_node_leave_by_from_td(g, sh_list, sim.d_td_van)
            L_ctm_van[strat] = {o: lb_v[o] for o in orig_list}

    # Closed-loop CTM physical replays under deadline-constrained departure schedules
    # Wave width = min(3600, t_mob_s) finishing strictly at each village's advised deadline
    wave_w = min(3600, int(t_mob_s))
    schedules: dict[str, tuple[str, Mapping[int, int]]] = {
        "S1_L_free": ("S1", L_free),
        "S3_L_free": ("S3", L_free),
        "S1_L_flow": ("S1", flow_leave_by_s),
        "S3_L_flow": ("S3", flow_leave_by_s),
        "S1_L_CTM": ("S1", L_ctm_civ["S1"]),
        "S3_L_CTM": ("S3", L_ctm_civ["S3"]),
        "S4_L_CTM": ("S4", L_ctm_civ["S4"]),
    }
    replay_summaries: dict[str, dict[str, Any]] = {}
    for arm_name, (strat, sched_map) in schedules.items():
        w_per_o = build_deadline_constrained_departure_weights(
            sched_map, H_s=g.H, dt_s=cfg.dt_s, wave_width_s=wave_w
        )
        rsim = run_strategy_simulation(
            g,
            origin_pop,
            sh_list,
            hazard_stream,
            strategy=strat,
            cfg=cfg,
            corridors=corridors,
            shared_ctm=shared_ctm,
            adapter_name=f"exp16_replay_{arm_name}_cap{cap_scale}",
            capacity_scale=cap_scale,
            per_origin_departure_weights=w_per_o,
        )
        max_mass_err = max(max_mass_err, float(rsim.max_mass_conservation_rel_err))
        fifo_viol_tot += int(rsim.fifo_violations_civ) + int(rsim.fifo_violations_van)
        replay_summaries[arm_name] = {
            "strategy": strat,
            "total_demand_veh": rsim.total_demand_vehicles,
            "injected_veh": rsim.total_injected_vehicles,
            "arrived_veh": rsim.total_arrived_vehicles,
            "uncleared_veh": round(max(0.0, rsim.total_demand_vehicles - rsim.total_arrived_vehicles), 2),
            "arrival_rate": rsim.arrival_rate,
            "entrapped_veh": rsim.total_simulated_entrapped_vehicles,
            "uninjected_burned_veh": rsim.uninjected_burned_demand_vehicles,
            "peak_queue_veh": rsim.peak_network_queue_vehicles,
            "peak_queue_time_s": rsim.peak_queue_time_s,
            "spillback_junction_steps": rsim.spillback_junction_steps,
            "spillback_cells_count": rsim.spillback_cells_count,
            "max_mass_conservation_rel_err": rsim.max_mass_conservation_rel_err,
            "fifo_violations_civ": rsim.fifo_violations_civ,
            "fifo_violations_van": rsim.fifo_violations_van,
            "gate_pass_ticks": rsim.gate_pass_ticks,
            "sim_wall_s": rsim.sim_wall_s,
        }

    baseline_summaries = {
        st: {
            "total_demand_veh": sim.total_demand_vehicles,
            "injected_veh": sim.total_injected_vehicles,
            "arrived_veh": sim.total_arrived_vehicles,
            "uncleared_veh": round(max(0.0, sim.total_demand_vehicles - sim.total_arrived_vehicles), 2),
            "arrival_rate": sim.arrival_rate,
            "entrapped_veh": sim.total_simulated_entrapped_vehicles,
            "uninjected_burned_veh": sim.uninjected_burned_demand_vehicles,
            "peak_queue_veh": sim.peak_network_queue_vehicles,
            "peak_queue_time_s": sim.peak_queue_time_s,
            "mean_peak_mult": sim.mean_peak_multiplier_loaded,
            "max_mult": sim.max_travel_time_multiplier,
            "spillback_junction_steps": sim.spillback_junction_steps,
            "gate_pass_ticks": sim.gate_pass_ticks,
            "gate_fail_ticks": sim.gate_fail_ticks,
            "max_mass_conservation_rel_err": sim.max_mass_conservation_rel_err,
            "fifo_violations_civ": sim.fifo_violations_civ,
            "fifo_violations_van": sim.fifo_violations_van,
            "sim_wall_s": sim.sim_wall_s,
        }
        for st, sim in base_sims.items()
    }

    return {
        "cap_scale": cap_scale,
        "L_free_s": L_free,
        "L_CTM_S1_s": L_ctm_civ["S1"],
        "L_CTM_S3_s": L_ctm_civ["S3"],
        "L_CTM_S4_civ_s": L_ctm_civ["S4"],
        "L_CTM_S4_van_s": L_ctm_van["S4"],
        "baselines": baseline_summaries,
        "replays": replay_summaries,
        "base_sims": base_sims,
        "max_mass_conservation_rel_err": max_mass_err,
        "fifo_violations_total": fifo_viol_tot,
    }
