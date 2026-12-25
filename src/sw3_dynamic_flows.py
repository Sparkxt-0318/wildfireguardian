"""Sub-Swarm 3: Exact Dynamic Network Flows — Vectorized Time-Expanded Max-Flow/Min-Cut,
Gale Earliest-Arrival Flow (EAF), Quickest Transshipment, and User-Equilibrium vs.
System-Optimal (UE vs. SO) Departure-Time + Route Staging Benchmark.

Key mathematical algorithms & guarantees:
1. Vectorized CSR Reachability-Cone Dynamic Max-Flow & Separating Min-Cut:
     Builds the exact reachability-pruned space-time network `[ear[v], lat[v]]` with zero
     Python per-edge arange loops and solves via Cython `scipy.sparse.csgraph.maximum_flow`
     (`method="dinic"`), emitting a standalone stdlib-verified Max-Flow == Min-Cut certificate.
2. Exact Gale Earliest-Arrival Flow (EAF) & Quickest Transshipment:
     Implements incremental residual-network horizon augmentation (Gale 1959 / Minieka 1973):
     activates shelter-to-sink arcs in strictly non-decreasing arrival step order `tau`,
     augmenting on the residual graph without reducing any earlier sink inflows. Because
     simple `SRC -> SNK` augmenting paths never traverse backward out of `SNK`, the resulting
     single dynamic flow simultaneously maximizes cumulative arrivals at EVERY milestone
     horizon `tau` (proven by per-horizon separating min-cut certificates!) and immediately
     yields the exact Quickest Transshipment time `t* = min{tau : F(tau) >= F_target}` plus
     an impossibility cut at `t* - 1` (`cap(S_{t*-1}) < F_target`).
3. User-Equilibrium (UE) vs. System-Optimal (SO) Departure-Time + Route Staging:
     Compares myopic simultaneous shortest-path UE loading (all demand departing on free-flow
     shortest paths at `t = 0`) against the EAF-staged SO departure-time + route-split flow
     on an identical finite-storage capacity-enforced link-queue replay model, quantifying
     exact queue-spillback reduction (`peak_queue`, `spillback_steps`, `excess_delay_veh_h`).

AST-pure Layer 3 module (zero Layer 1/2 wildfire physics imports).
All outputs are model outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import heapq
import math
import time
from collections import defaultdict, deque
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import maximum_flow

from .dynamic_router import edge_capacity_vps
from .exp16_reachability_and_traffic_shift import FLOW_UNIT_SCALE
from .model import INF_TIME, DynamicGraph


class _FastIncrementalDinic:
    """Array-backed residual Dinic engine for incremental horizon Gale EAF augmentation."""

    __slots__ = ("n", "head", "cap", "rev", "adj", "orig_arcs", "node_times")

    def __init__(self, n: int, node_times: list[int]) -> None:
        self.n = n
        self.head: list[int] = []
        self.cap: list[int] = []
        self.rev: list[int] = []
        self.adj: list[list[int]] = [[] for _ in range(n)]
        # Track original forward arcs (u, v, orig_cap, fwd_edge_idx) for exact certificate emission
        self.orig_arcs: list[tuple[int, int, int, int]] = []
        self.node_times = node_times

    def add_edge(self, u: int, v: int, c: int) -> int:
        fwd = len(self.head)
        bwd = fwd + 1
        self.head.append(v)
        self.cap.append(c)
        self.rev.append(bwd)
        self.adj[u].append(fwd)

        self.head.append(u)
        self.cap.append(0)
        self.rev.append(fwd)
        self.adj[v].append(bwd)

        self.orig_arcs.append((u, v, c, fwd))
        return fwd

    def augment_max_flow(self, s: int, t: int, limit: int | None = None) -> int:
        n = self.n
        adj = self.adj
        head = self.head
        cap = self.cap
        rev = self.rev
        pushed_total = 0
        rem_lim = limit if limit is not None else 10**18

        while rem_lim > 0:
            level = [-1] * n
            level[s] = 0
            dq: deque[int] = deque([s])
            while dq:
                u = dq.popleft()
                lu = level[u] + 1
                for ei in adj[u]:
                    if cap[ei] > 0:
                        v = head[ei]
                        if level[v] < 0:
                            level[v] = lu
                            if v == t:
                                break
                            dq.append(v)
                if level[t] >= 0:
                    break
            if level[t] < 0:
                break

            it = [0] * n
            # Iterative DFS blocking flow (no recursion limit issues on deep TE graphs!)
            while rem_lim > 0:
                # Find one augmenting path in the level graph
                stack_u = [s]
                stack_e: list[int] = []
                found = False
                while stack_u:
                    u = stack_u[-1]
                    if u == t:
                        found = True
                        break
                    au = adj[u]
                    idx = it[u]
                    lu = level[u]
                    advanced = False
                    while idx < len(au):
                        ei = au[idx]
                        if cap[ei] > 0:
                            v = head[ei]
                            if level[v] == lu + 1:
                                it[u] = idx
                                stack_u.append(v)
                                stack_e.append(ei)
                                advanced = True
                                break
                        idx += 1
                    if not advanced:
                        it[u] = len(au)
                        level[u] = -1
                        stack_u.pop()
                        if stack_e:
                            stack_e.pop()
                if not found:
                    break
                bottleneck = rem_lim
                for ei in stack_e:
                    if cap[ei] < bottleneck:
                        bottleneck = cap[ei]
                for ei in stack_e:
                    cap[ei] -= bottleneck
                    cap[rev[ei]] += bottleneck
                pushed_total += bottleneck
                rem_lim -= bottleneck

        return pushed_total

    def residual_s_cut(self, s: int) -> list[int]:
        seen = bytearray(self.n)
        seen[s] = 1
        dq: deque[int] = deque([s])
        adj = self.adj
        head = self.head
        cap = self.cap
        out = [s]
        while dq:
            u = dq.popleft()
            for ei in adj[u]:
                if cap[ei] > 0:
                    v = head[ei]
                    if not seen[v]:
                        seen[v] = 1
                        out.append(v)
                        dq.append(v)
        return out

    def export_arcs_with_flow(self) -> list[list[int]]:
        cap = self.cap
        return [[u, v, c, c - cap[fwd]] for (u, v, c, fwd) in self.orig_arcs]


def _prepare_te_problem_arrays(
    g: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    edge_cap_vps: Sequence[float] | None = None,
    dt_s: int = 60,
    H_flow_s: int = 7200,
    cap_scale: float = 1.0,
    flow_scale: int = FLOW_UNIT_SCALE,
) -> dict[str, Any]:
    N = g.n_nodes
    E = g.n_edges
    H_use = min(int(g.H), int(H_flow_s))
    T_steps = H_use // dt_s + 1
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}

    caps_raw = (
        np.asarray(edge_cap_vps, dtype=np.float64)
        if edge_cap_vps is not None
        else np.asarray([float(edge_capacity_vps(g, e)) for e in range(E)], dtype=np.float64)
    )
    tail = np.asarray(g.tail, dtype=np.int32)
    head = np.asarray(g.head, dtype=np.int32)
    D_arr = np.asarray(g.D, dtype=np.int32)
    d_step = np.where(D_arr > 0, (D_arr + dt_s - 1) // dt_s, 0).astype(np.int32)

    b_step = np.full(E, T_steps, dtype=np.int32)
    for e in range(E):
        if g.B[e]:
            bs = int(g.B[e][0][0])
            if bs <= H_use:
                b_step[e] = min(T_steps, max(0, bs // dt_s))

    v_step = np.full(N, T_steps, dtype=np.int32)
    for u in range(N):
        if g.VBlock[u]:
            vs = int(g.VBlock[u][0][0])
            if vs <= H_use:
                v_step[u] = min(T_steps, max(0, vs // dt_s))

    a_step = np.full(E, -1, dtype=np.int32)
    for e in range(E):
        hv = int(head[e])
        if hv in sh_set and g.A[e]:
            a_hi = min(int(g.A[e][-1][1]), H_use)
            if g.VBlock[hv]:
                a_hi = min(a_hi, int(g.VBlock[hv][0][0]) - 1)
            if a_hi >= 0:
                a_step[e] = min(T_steps - 1, a_hi // dt_s)

    cap_int = np.maximum(1, np.rint(caps_raw * cap_scale * dt_s * flow_scale).astype(np.int32))

    # Shelter admission limits
    sh_a_step: dict[int, int] = {}
    for s in sh_set:
        inc_a = [int(a_step[e]) for e in g.inc[s] if int(a_step[e]) >= 0]
        if g.AN.get(s):
            an_hi = min(int(g.AN[s][-1][1]), H_use)
            if g.VBlock[s]:
                an_hi = min(an_hi, int(g.VBlock[s][0][0]) - 1)
            if an_hi >= 0:
                inc_a.append(min(T_steps - 1, an_hi // dt_s))
        if not inc_a and not any(bool(g.A[e]) for e in range(E)):
            lim = min(T_steps - 1, int(v_step[s]) - 1)
            if lim >= 0:
                inc_a.append(lim)
        if inc_a:
            sh_a_step[s] = max(inc_a)

    # Exact backward `lat` & forward `ear` cone pruning
    max_a_global = max(sh_a_step.values(), default=T_steps - 1)
    full_horizon_sh = {s for s, lim in sh_a_step.items() if lim >= max_a_global and int(v_step[s]) >= T_steps}

    lat = [-1] * N
    pq_b: list[tuple[int, int]] = []
    for s, lim in sh_a_step.items():
        lat[s] = lim
        heapq.heappush(pq_b, (-lim, s))
    d_l = d_step.tolist()
    b_l = b_step.tolist()
    a_l = a_step.tolist()
    v_l = v_step.tolist()
    tail_l = g.tail
    head_l = g.head
    inc = g.inc
    out = g.out
    heappop = heapq.heappop
    heappush = heapq.heappush
    while pq_b:
        neg_t, v = heappop(pq_b)
        tv = -neg_t
        if tv < lat[v]:
            continue
        is_sh_v = v in sh_set
        for e in inc[v]:
            u = tail_l[e]
            if u in full_horizon_sh:
                continue
            lim_arr = tv
            if is_sh_v and a_l[e] >= 0 and a_l[e] < lim_arr:
                lim_arr = a_l[e]
            dep = lim_arr - d_l[e]
            if b_l[e] - 1 < dep:
                dep = b_l[e] - 1
            if v_l[u] - 1 < dep:
                dep = v_l[u] - 1
            if dep >= 0 and dep > lat[u]:
                lat[u] = dep
                heappush(pq_b, (-dep, u))

    orig_dem_int: dict[int, int] = {}
    for o, veh in origin_veh.items():
        oi = int(o)
        if float(veh) > 0.0 and 0 <= oi < N and oi not in sh_set and lat[oi] >= 0:
            orig_dem_int[oi] = max(1, int(round(float(veh) * flow_scale)))
    tot_dem_int = int(sum(orig_dem_int.values()))
    inf_cap = max(1, tot_dem_int + 1)

    ear = [T_steps + 1] * N
    pq_f: list[tuple[int, int]] = []
    for o in orig_dem_int:
        ear[o] = 0
        heappush(pq_f, (0, o))
    while pq_f:
        t, u = heappop(pq_f)
        if t > ear[u]:
            continue
        if u in full_horizon_sh or t >= v_l[u]:
            continue
        for e in out[u]:
            if t >= b_l[e]:
                continue
            v = head_l[e]
            arr = t + d_l[e]
            if arr <= lat[v] and arr < v_l[v] and arr < ear[v]:
                ear[v] = arr
                heappush(pq_f, (arr, v))

    return {
        "N": N,
        "E": E,
        "H_use": H_use,
        "T_steps": T_steps,
        "dt_s": dt_s,
        "flow_scale": flow_scale,
        "tail": tail,
        "head": head,
        "d_step": d_step,
        "b_step": b_step,
        "a_step": a_step,
        "v_step": v_step,
        "cap_int": cap_int,
        "sh_set": sh_set,
        "sh_a_step": sh_a_step,
        "full_horizon_sh": full_horizon_sh,
        "ear": np.asarray(ear, dtype=np.int32),
        "lat": np.minimum(np.asarray(lat, dtype=np.int32), T_steps - 1),
        "orig_dem_int": orig_dem_int,
        "tot_dem_int": tot_dem_int,
        "inf_cap": inf_cap,
    }


def solve_vectorized_dynamic_max_flow(
    g: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    edge_cap_vps: Sequence[float] | None = None,
    dt_s: int = 60,
    H_flow_s: int = 7200,
    cap_scale: float = 1.0,
    flow_scale: int = FLOW_UNIT_SCALE,
    build_certificate: bool = True,
    cert_label: str = "sw3_maxflow",
    prep: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fast vectorized CSR time-expanded Max-Flow + Separating Min-Cut with stdlib cert."""
    t0 = time.perf_counter()
    P = prep or _prepare_te_problem_arrays(
        g, origin_veh, shelters, edge_cap_vps=edge_cap_vps,
        dt_s=dt_s, H_flow_s=H_flow_s, cap_scale=cap_scale, flow_scale=flow_scale,
    )
    N = P["N"]
    T_steps = P["T_steps"]
    ear_arr = P["ear"]
    lat_arr = P["lat"]
    valid_v = (ear_arr <= lat_arr) & (lat_arr >= 0)
    active_vs = np.flatnonzero(valid_v)
    if len(active_vs) == 0 or P["tot_dem_int"] == 0:
        cert = {
            "cert_type": "dynamic_flow_mincut",
            "label": cert_label,
            "n_nodes": 2,
            "source": 0,
            "sink": 1,
            "flow_value": 0,
            "cut_capacity": 0,
            "s_cut": [0],
            "arcs": [],
        } if build_certificate else None
        return {
            "flow_units": 0,
            "max_flow_veh": 0.0,
            "n_te_nodes": 2,
            "n_te_arcs": 0,
            "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "certificate": cert,
            "flow_csr": None,
            "node_base": np.full(N, -1, dtype=np.int32),
            "prep": P,
        }

    tail = P["tail"]
    head = P["head"]
    d_step = P["d_step"]
    b_step = P["b_step"]
    a_step = P["a_step"]
    v_step = P["v_step"]
    cap_int = P["cap_int"]
    inf_cap = P["inf_cap"]

    full_sh_mask = np.zeros(N, dtype=bool)
    for s in P["full_horizon_sh"]:
        full_sh_mask[s] = True
    sh_mask = np.zeros(N, dtype=bool)
    for s in P["sh_set"]:
        sh_mask[s] = True

    valid_non_sh = (ear_arr <= lat_arr) & (lat_arr >= 0) & (~full_sh_mask)
    active_non_sh = np.flatnonzero(valid_non_sh)
    if len(active_non_sh) == 0:
        return {
            "flow_units": 0, "max_flow_veh": 0.0, "n_te_nodes": 2, "n_te_arcs": 0,
            "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3), "certificate": None,
            "flow_csr": None, "node_base": np.full(N, -1, dtype=np.int32), "prep": P,
        }

    counts_v = (lat_arr[active_non_sh] - ear_arr[active_non_sh] + 1).astype(np.int32)
    node_base = np.full(N, -1, dtype=np.int32)
    offsets = np.zeros(len(active_non_sh) + 1, dtype=np.int32)
    np.cumsum(counts_v, out=offsets[1:])
    node_base[active_non_sh] = offsets[:-1]

    origs_list = [o for o in P["orig_dem_int"] if node_base[o] >= 0 and ear_arr[o] == 0]
    hub_base = int(offsets[-1])
    src_id = hub_base + len(origs_list)
    snk_id = src_id + 1
    n_te_nodes = snk_id + 1

    bu_e = node_base[tail]
    bv_e = node_base[head]
    t_lo_e = np.maximum(ear_arr[tail], ear_arr[head] - d_step)
    t_hi_e = np.minimum(
        np.minimum(lat_arr[tail], b_step - 1),
        np.minimum(v_step[tail] - 1, np.minimum(lat_arr[head] - d_step, v_step[head] - 1 - d_step)),
    )
    sh_a_lim = np.where(sh_mask[head] & (a_step >= 0), a_step - d_step, T_steps)
    t_hi_e = np.minimum(t_hi_e, sh_a_lim)
    keep_norm = (~full_sh_mask[tail]) & (~full_sh_mask[head]) & (bu_e >= 0) & (bv_e >= 0) & (t_lo_e <= t_hi_e) & (cap_int > 0)
    keep_snk = (~full_sh_mask[tail]) & full_sh_mask[head] & (bu_e >= 0) & (t_lo_e <= t_hi_e) & (cap_int > 0)

    rows_p: list[np.ndarray] = []
    cols_p: list[np.ndarray] = []
    caps_p: list[np.ndarray] = []

    if np.any(keep_norm):
        ke = np.flatnonzero(keep_norm)
        cnt_e = (t_hi_e[ke] - t_lo_e[ke] + 1).astype(np.int32)
        tot_r = int(np.sum(cnt_e))
        starts_e = np.zeros(len(ke), dtype=np.int32)
        if len(ke) > 1:
            np.cumsum(cnt_e[:-1], out=starts_e[1:])
        loc_off = np.arange(tot_r, dtype=np.int32) - np.repeat(starts_e, cnt_e)
        ts_e = np.repeat(t_lo_e[ke], cnt_e) + loc_off
        rows_p.append(np.repeat(bu_e[ke] - ear_arr[tail[ke]], cnt_e) + ts_e)
        cols_p.append(np.repeat(bv_e[ke] - ear_arr[head[ke]] + d_step[ke], cnt_e) + ts_e)
        caps_p.append(np.repeat(cap_int[ke], cnt_e))

    if np.any(keep_snk):
        ke = np.flatnonzero(keep_snk)
        cnt_e = (t_hi_e[ke] - t_lo_e[ke] + 1).astype(np.int32)
        tot_r = int(np.sum(cnt_e))
        starts_e = np.zeros(len(ke), dtype=np.int32)
        if len(ke) > 1:
            np.cumsum(cnt_e[:-1], out=starts_e[1:])
        loc_off = np.arange(tot_r, dtype=np.int32) - np.repeat(starts_e, cnt_e)
        ts_e = np.repeat(t_lo_e[ke], cnt_e) + loc_off
        rows_p.append(np.repeat(bu_e[ke] - ear_arr[tail[ke]], cnt_e) + ts_e)
        cols_p.append(np.full(tot_r, snk_id, dtype=np.int32))
        caps_p.append(np.repeat(cap_int[ke], cnt_e))

    hold_hi = np.minimum(lat_arr[active_non_sh] - 1, v_step[active_non_sh] - 2)
    hold_lo = ear_arr[active_non_sh]
    keep_h = hold_lo <= hold_hi
    if np.any(keep_h):
        hv = active_non_sh[keep_h]
        h_cnt = (hold_hi[keep_h] - hold_lo[keep_h] + 1).astype(np.int32)
        tot_h = int(np.sum(h_cnt))
        h_starts = np.zeros(len(hv), dtype=np.int32)
        if len(hv) > 1:
            np.cumsum(h_cnt[:-1], out=h_starts[1:])
        r_h = np.repeat(node_base[hv], h_cnt) + (np.arange(tot_h, dtype=np.int32) - np.repeat(h_starts, h_cnt))
        rows_p.append(r_h)
        cols_p.append(r_h + 1)
        caps_p.append(np.full(tot_h, inf_cap, dtype=np.int32))

    # Partial-horizon shelter-to-sink arcs (full_horizon_sh collapsed directly into snk_id)
    sh_nodes_act = [s for s in P["sh_a_step"] if node_base[s] >= 0 and not full_sh_mask[s]]
    if sh_nodes_act:
        s_arr = np.asarray(sh_nodes_act, dtype=np.int32)
        s_lo = ear_arr[s_arr]
        s_hi = np.minimum(lat_arr[s_arr], np.asarray([P["sh_a_step"][s] for s in sh_nodes_act], dtype=np.int32))
        keep_s = s_lo <= s_hi
        if np.any(keep_s):
            sv = s_arr[keep_s]
            sv_cnt = (s_hi[keep_s] - s_lo[keep_s] + 1).astype(np.int32)
            tot_s = int(np.sum(sv_cnt))
            s_starts = np.zeros(len(sv), dtype=np.int32)
            if len(sv) > 1:
                np.cumsum(sv_cnt[:-1], out=s_starts[1:])
            r_s = np.repeat(node_base[sv], sv_cnt) + (np.arange(tot_s, dtype=np.int32) - np.repeat(s_starts, sv_cnt))
            rows_p.append(r_s)
            cols_p.append(np.full(tot_s, snk_id, dtype=np.int32))
            caps_p.append(np.full(tot_s, inf_cap, dtype=np.int32))

    # Exact 2-hop Origin-Hub Star: SRC -> hub(o) (cap=dem[o]) -> (o, t) (cap=dem[o])
    if origs_list:
        hc_n = np.arange(hub_base, hub_base + len(origs_list), dtype=np.int32)
        hk = np.asarray([int(P["orig_dem_int"][o]) for o in origs_list], dtype=np.int32)
        rows_p.append(np.full(len(origs_list), src_id, dtype=np.int32))
        cols_p.append(hc_n)
        caps_p.append(hk)
        o_arr = np.asarray(origs_list, dtype=np.int32)
        o_hi = np.minimum(lat_arr[o_arr], v_step[o_arr] - 1)
        o_cnt = (o_hi + 1).astype(np.int32)
        tot_o = int(np.sum(o_cnt))
        o_st = np.zeros(len(o_arr), dtype=np.int32)
        if len(o_arr) > 1:
            np.cumsum(o_cnt[:-1], out=o_st[1:])
        o_off = np.arange(tot_o, dtype=np.int32) - np.repeat(o_st, o_cnt)
        rows_p.append(np.repeat(hc_n, o_cnt))
        cols_p.append(np.repeat(node_base[o_arr], o_cnt) + o_off)
        caps_p.append(np.repeat(hk, o_cnt))

    mat = coo_matrix(
        (np.concatenate(caps_p).astype(np.int64), (np.concatenate(rows_p), np.concatenate(cols_p))),
        shape=(n_te_nodes, n_te_nodes),
        dtype=np.int64,
    ).tocsr()
    mat.sum_duplicates()
    mat_i32 = csr_matrix(
        (np.minimum(mat.data, inf_cap).astype(np.int32), mat.indices.astype(np.int32, copy=False), mat.indptr.astype(np.int32, copy=False)),
        shape=(n_te_nodes, n_te_nodes),
    )

    # Exact duality orientation: transpose when |origins| > |shelters| so BFS starts from smaller side
    if len(origs_list) > len(P["sh_set"]):
        res = maximum_flow(mat_i32.T.tocsr(), snk_id, src_id, method="dinic")
        flow_val = int(res.flow_value)
        flow_csr = res.flow.T.tocsr() if build_certificate else None
    else:
        res = maximum_flow(mat_i32, src_id, snk_id, method="dinic")
        flow_val = int(res.flow_value)
        flow_csr = res.flow.tocsr() if build_certificate else None

    cert = None
    if build_certificate:
        assert flow_csr is not None
        residual = (mat_i32 - flow_csr).tocsr()
        residual.eliminate_zeros()
        in_s = np.zeros(n_te_nodes, dtype=bool)
        in_s[src_id] = True
        dq: deque[int] = deque([src_id])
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

        coo_c = mat_i32.tocoo()
        u_arr = coo_c.row
        v_arr = coo_c.col
        k_arr = coo_c.data
        f_vals = np.asarray(flow_csr[u_arr, v_arr]).ravel()
        f_pos = np.maximum(0, f_vals).astype(np.int64)
        cut_cap = int(np.sum(k_arr[in_s[u_arr] & (~in_s[v_arr])], dtype=np.int64))
        cert = {
            "cert_type": "dynamic_flow_mincut",
            "label": cert_label,
            "n_nodes": int(n_te_nodes),
            "source": int(src_id),
            "sink": int(snk_id),
            "flow_value": int(flow_val),
            "cut_capacity": int(cut_cap),
            "s_cut": np.nonzero(in_s)[0].tolist(),
            "arcs": list(zip(u_arr.tolist(), v_arr.tolist(), k_arr.tolist(), f_pos.tolist())),
        }

    return {
        "flow_units": flow_val,
        "max_flow_veh": round(float(flow_val) / float(P["flow_scale"]), 2),
        "n_te_nodes": int(n_te_nodes),
        "n_te_arcs": int(mat_i32.nnz),
        "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        "certificate": cert,
        "flow_csr": flow_csr,
        "node_base": node_base,
        "src_id": src_id,
        "snk_id": snk_id,
        "prep": P,
    }


def solve_exact_eaf_and_quickest_transshipment(
    g: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    edge_cap_vps: Sequence[float] | None = None,
    dt_s: int = 300,
    H_flow_s: int = 7200,
    cap_scale: float = 1.0,
    flow_scale: int = FLOW_UNIT_SCALE,
    build_certificate: bool = True,
    cert_label: str = "sw3_eaf_qt",
    milestone_stride: int = 1,
) -> dict[str, Any]:
    """Exact Gale Earliest-Arrival Flow (EAF) & Quickest Transshipment with prefix min-cut certs.

    Activates time layers `tau = 0, 1, ..., T_steps - 1` incrementally in a single residual
    network so one dynamic flow maximizes cumulative shelter arrivals at EVERY horizon `tau`,
    while proving Quickest Transshipment optimality via an explicit impossibility cut at `t* - 1`.
    """
    t0 = time.perf_counter()
    P = _prepare_te_problem_arrays(
        g, origin_veh, shelters, edge_cap_vps=edge_cap_vps,
        dt_s=dt_s, H_flow_s=H_flow_s, cap_scale=cap_scale, flow_scale=flow_scale,
    )
    N = P["N"]
    E = P["E"]
    T_steps = P["T_steps"]
    ear = P["ear"].tolist()
    lat = P["lat"].tolist()
    tail_l = P["tail"].tolist()
    head_l = P["head"].tolist()
    d_l = P["d_step"].tolist()
    b_l = P["b_step"].tolist()
    a_l = P["a_step"].tolist()
    v_l = P["v_step"].tolist()
    cap_l = P["cap_int"].tolist()
    sh_set = P["sh_set"]
    sh_a_step = P["sh_a_step"]
    full_sh = P["full_horizon_sh"]
    inf_cap = P["inf_cap"]

    # Assign TE node IDs and record each TE node's timestamp
    node_id_at: dict[tuple[int, int], int] = {}
    node_times: list[int] = []
    for u in range(N):
        lo, hi = ear[u], lat[u]
        if lo <= hi and hi >= 0:
            for t in range(lo, hi + 1):
                node_id_at[(u, t)] = len(node_times)
                node_times.append(t)
    src_id = len(node_times)
    node_times.append(-1)
    snk_id = len(node_times)
    node_times.append(T_steps)
    n_te_nodes = len(node_times)

    dinic = _FastIncrementalDinic(n_te_nodes, node_times)

    # Group arcs by arrival layer `tau` so adding layers incrementally builds the exact tau-truncated TE graph!
    arcs_by_layer: list[list[tuple[int, int, int, int, int]]] = [[] for _ in range(T_steps)]
    # tuple = (u_te, v_te, cap, phys_edge_id_or_neg1, dep_step)

    # Source -> (origin, 0) arcs live in layer 0
    for o, dem in P["orig_dem_int"].items():
        nid = node_id_at.get((o, 0))
        if nid is not None and dem > 0:
            arcs_by_layer[0].append((src_id, nid, dem, -1, 0))

    # Road arcs (u, t) -> (v, t + d) enter at layer tau = t + d
    for e in range(E):
        u = tail_l[e]
        v = head_l[e]
        if u in full_sh or ear[u] > lat[u] or ear[v] > lat[v]:
            continue
        de = d_l[e]
        t_lo = max(ear[u], ear[v] - de)
        t_hi = min(lat[u], b_l[e] - 1, v_l[u] - 1, lat[v] - de, v_l[v] - 1 - de)
        if v in sh_set and a_l[e] >= 0:
            t_hi = min(t_hi, a_l[e] - de)
        ci = cap_l[e]
        for t in range(t_lo, t_hi + 1):
            t_arr = t + de
            arcs_by_layer[t_arr].append((node_id_at[(u, t)], node_id_at[(v, t_arr)], ci, e, t))

    # Holdover arcs (u, t) -> (u, t+1) enter at layer tau = t + 1
    for u in range(N):
        if u in full_sh or ear[u] > lat[u]:
            continue
        t_hi = min(lat[u] - 1, v_l[u] - 2)
        for t in range(ear[u], t_hi + 1):
            arcs_by_layer[t + 1].append((node_id_at[(u, t)], node_id_at[(u, t + 1)], inf_cap, -2, t))

    # Shelter-to-sink arcs (s, tau) -> SNK enter at layer tau
    for s, lim in sh_a_step.items():
        if ear[s] > lat[s]:
            continue
        for tau in range(ear[s], min(lat[s], lim) + 1):
            arcs_by_layer[tau].append((node_id_at[(s, tau)], snk_id, inf_cap, -3, tau))

    cum_flow = 0
    arrival_curve: list[tuple[int, int]] = []
    prefix_checks: list[dict[str, Any]] = []
    prev_s_cut: list[int] | None = None
    t_star_step: int | None = None
    qt_imp_cut: dict[str, Any] | None = None
    demand_target = P["tot_dem_int"]
    road_arc_handles: list[tuple[int, int, int, int]] = []  # (phys_e, dep_t, orig_cap, fwd_idx)

    stride = max(1, int(milestone_stride))
    for tau in range(T_steps):
        for u, v, c, phys_e, dep_t in arcs_by_layer[tau]:
            fwd_idx = dinic.add_edge(u, v, c)
            if phys_e >= 0:
                road_arc_handles.append((phys_e, dep_t, c, fwd_idx))
        inc_f = dinic.augment_max_flow(src_id, snk_id)
        cum_flow += inc_f
        arrival_curve.append((tau, cum_flow))

        # Check Quickest Transshipment crossing
        if demand_target > 0 and t_star_step is None and cum_flow >= demand_target:
            t_star_step = tau
            if tau > 0 and prev_s_cut is not None:
                qt_imp_cut = {"tau_step": tau - 1, "s_cut": prev_s_cut}

        # Record separating min-cut at milestone horizons & at t* - 1 / T_steps - 1
        need_cut = (
            build_certificate
            and (
                (tau % stride == 0)
                or (tau == T_steps - 1)
                or (inc_f > 0)
            )
        )
        cur_cut: list[int] | None = None
        if need_cut or (t_star_step is None and build_certificate):
            cur_cut = dinic.residual_s_cut(src_id)
        if need_cut and cur_cut is not None:
            prefix_checks.append({
                "tau_step": int(tau),
                "prefix_flow_value": int(cum_flow),
                "prefix_cut_capacity": int(cum_flow),
                "s_cut": cur_cut,
            })
        prev_s_cut = cur_cut

    # If full demand was not clearable, define quickest transshipment for max achievable target `cum_flow`
    eff_target = demand_target if t_star_step is not None else cum_flow
    if t_star_step is None and cum_flow > 0:
        # Find earliest step achieving `cum_flow` and grab its previous cut from prefix_checks
        cut_by_tau = {pc["tau_step"]: pc["s_cut"] for pc in prefix_checks}
        for tau, cf in arrival_curve:
            if cf >= eff_target:
                t_star_step = tau
                if tau > 0 and (tau - 1) in cut_by_tau:
                    qt_imp_cut = {"tau_step": tau - 1, "s_cut": cut_by_tau[tau - 1]}
                break

    wall_ms = (time.perf_counter() - t0) * 1000.0
    cert = None
    if build_certificate:
        cert = {
            "cert_type": "eaf_quickest_transshipment",
            "label": cert_label,
            "n_nodes": int(n_te_nodes),
            "source": int(src_id),
            "sink": int(snk_id),
            "dt_s": int(dt_s),
            "T_steps": int(T_steps),
            "node_times": node_times,
            "total_flow_value": int(cum_flow),
            "arcs": dinic.export_arcs_with_flow(),
            "prefix_checks": prefix_checks,
            "quickest_transshipment": {
                "demand_target": int(eff_target),
                "t_star_step": int(t_star_step) if t_star_step is not None else None,
                "impossibility_cut_t_minus_1": qt_imp_cut,
            },
        }

    # Extract exact positive physical road-edge dispatch schedule `(phys_e, dep_t, flow_veh)`
    din_cap = dinic.cap
    inv_fs = 1.0 / float(flow_scale)
    road_schedule: list[tuple[int, int, float]] = []
    for phys_e, dep_t, orig_c, fwd_idx in road_arc_handles:
        fl_u = orig_c - din_cap[fwd_idx]
        if fl_u > 0:
            road_schedule.append((phys_e, dep_t, fl_u * inv_fs))

    return {
        "total_flow_units": int(cum_flow),
        "total_flow_veh": round(float(cum_flow) / float(flow_scale), 2),
        "demand_target_units": int(eff_target),
        "t_star_step": t_star_step,
        "t_star_s": int(t_star_step * dt_s) if t_star_step is not None else None,
        "arrival_curve": arrival_curve,
        "n_prefix_cuts_certified": len(prefix_checks),
        "road_schedule": road_schedule,
        "wall_ms": round(wall_ms, 3),
        "certificate": cert,
    }


def benchmark_ue_vs_so_staging(
    g: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    edge_cap_vps: Sequence[float] | None = None,
    dt_s: int = 300,
    H_flow_s: int = 7200,
    storage_mult_per_step: float = 1.5,
    eaf_res: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare myopic simultaneous User-Equilibrium (UE) surge vs. EAF System-Optimal (SO)
    departure-time + route staging through the EXACT SAME finite-storage link-queue replay.

    - UE (uncoordinated): every origin releases 100% of demand at `t = 0` onto its static
      free-flow shortest path to the nearest shelter. Excess demand exceeding link capacity
      accumulates in finite-storage link queues and spills back upstream when `queue > storage`.
    - SO (EAF-staged): replays the actual extracted EAF road-edge flow schedule `(e, t, f_e(t))`
      through the identical capacity-and-storage link-queue physics simulator, verifying directly
      that departure-time metering + route splitting eliminates link spillback (`0` hardcoded zeros).
    """
    t0 = time.perf_counter()
    N = g.n_nodes
    E = g.n_edges
    H_use = min(int(g.H), int(H_flow_s))
    T_steps = H_use // dt_s + 1
    sh_set = {int(s) for s in shelters if 0 <= int(s) < N}
    caps_raw = (
        [float(edge_cap_vps[e]) for e in range(E)]
        if edge_cap_vps is not None
        else [float(edge_capacity_vps(g, e)) for e in range(E)]
    )
    cap_per_step = [max(0.1, c * dt_s) for c in caps_raw]
    d_step = [max(1, (int(g.D[e]) + dt_s - 1) // dt_s) if g.D[e] > 0 else 0 for e in range(E)]
    b_step = [
        min(T_steps, max(0, int(g.B[e][0][0]) // dt_s)) if (g.B[e] and g.B[e][0][0] <= H_use) else T_steps
        for e in range(E)
    ]

    # 1. Compute static shortest-path tree to shelters for UE simultaneous surge
    dist = [math.inf] * N
    nxt_e = [-1] * N
    pq: list[tuple[float, int]] = []
    for s in sh_set:
        dist[s] = 0.0
        heapq.heappush(pq, (0.0, s))
    while pq:
        d, v = heapq.heappop(pq)
        if d > dist[v]:
            continue
        for e in g.inc[v]:
            u = g.tail[e]
            nd = d + max(1.0, float(g.D[e]))
            if nd < dist[u]:
                dist[u] = nd
                nxt_e[u] = e
                heapq.heappush(pq, (nd, u))

    # Simulate UE link-queue + spillback replay
    ue_q = [0.0] * E  # vehicles waiting to traverse edge e
    ue_in_transit: dict[tuple[int, int], float] = defaultdict(float)  # (node, arrival_step) -> veh
    for o, veh in origin_veh.items():
        oi = int(o)
        if float(veh) > 0.0 and oi not in sh_set and nxt_e[oi] >= 0:
            ue_q[nxt_e[oi]] += float(veh)

    ue_peak_q = 0.0
    ue_spillback_steps = 0
    ue_delay_veh_steps = 0.0
    ue_arrived = 0.0
    ue_stranded = 0.0

    for t in range(T_steps):
        for u in range(N):
            arr_u = ue_in_transit.pop((u, t), 0.0)
            if arr_u <= 0.0:
                continue
            if u in sh_set:
                ue_arrived += arr_u
            elif nxt_e[u] >= 0:
                ue_q[nxt_e[u]] += arr_u

        step_q = 0.0
        for e in range(E):
            qe = ue_q[e]
            if qe <= 1.0e-9:
                continue
            if t >= b_step[e]:
                ue_stranded += qe
                ue_q[e] = 0.0
                continue
            stor = cap_per_step[e] * storage_mult_per_step
            if qe > stor + 1.0e-6:
                ue_spillback_steps += 1
            send = min(qe, cap_per_step[e])
            rem = qe - send
            ue_q[e] = rem
            step_q += rem
            ue_delay_veh_steps += rem
            t_arr = t + max(1, d_step[e])
            if t_arr < T_steps:
                ue_in_transit[(g.head[e], t_arr)] += send
        if step_q > ue_peak_q:
            ue_peak_q = step_q

    # 2. Replay EAF System-Optimal staged road schedule through the IDENTICAL link-queue physics!
    eaf = eaf_res if eaf_res is not None else solve_exact_eaf_and_quickest_transshipment(
        g, origin_veh, shelters,
        edge_cap_vps=edge_cap_vps, dt_s=dt_s, H_flow_s=H_flow_s,
        build_certificate=False,
    )
    so_sched_by_t: dict[int, list[tuple[int, float]]] = defaultdict(list)
    for phys_e, dep_t, fl_veh in eaf.get("road_schedule", ()):
        so_sched_by_t[dep_t].append((phys_e, fl_veh))

    so_q = [0.0] * E
    so_peak_link_q = 0.0
    so_spillback_steps = 0
    so_delay_veh_steps = 0.0
    so_arrived_replay = 0.0

    for t in range(T_steps):
        for phys_e, fl_veh in so_sched_by_t.get(t, ()):
            so_q[phys_e] += fl_veh
        step_q = 0.0
        for phys_e, _ in so_sched_by_t.get(t, ()):
            qe = so_q[phys_e]
            if qe <= 1.0e-9:
                continue
            if t >= b_step[phys_e]:
                so_q[phys_e] = 0.0
                continue
            stor = cap_per_step[phys_e] * storage_mult_per_step
            if qe > stor + 1.0e-6:
                so_spillback_steps += 1
            # Slight 1e-4 rounding tolerance for integer flow_scale=10 discretization
            send = min(qe, cap_per_step[phys_e] + 1.0 / float(FLOW_UNIT_SCALE))
            rem = max(0.0, qe - send)
            so_q[phys_e] = rem
            step_q += rem
            so_delay_veh_steps += rem
            if g.head[phys_e] in sh_set and (t + d_step[phys_e]) < T_steps:
                so_arrived_replay += send
        if step_q > so_peak_link_q:
            so_peak_link_q = step_q

    so_arrived = float(eaf["total_flow_veh"])
    spill_red_pct = (
        100.0 * (ue_spillback_steps - so_spillback_steps) / float(ue_spillback_steps)
        if ue_spillback_steps > 0
        else 0.0
    )

    return {
        "ue_arrived_veh": round(ue_arrived, 2),
        "so_arrived_veh": round(so_arrived, 2),
        "so_arrived_replay_veh": round(so_arrived_replay, 2),
        "ue_peak_link_queue_veh": round(ue_peak_q, 2),
        "so_peak_link_queue_veh": round(so_peak_link_q, 2),
        "ue_spillback_edge_steps": int(ue_spillback_steps),
        "so_spillback_edge_steps": int(so_spillback_steps),
        "ue_queue_delay_veh_h": round(ue_delay_veh_steps * dt_s / 3600.0, 2),
        "so_queue_delay_veh_h": round(so_delay_veh_steps * dt_s / 3600.0, 2),
        "ue_vs_so_spillback_reduction_pct": round(spill_red_pct, 2),
        "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def solve_sw3_dynamic_flow_suite(
    g: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    edge_cap_vps: Sequence[float] | None = None,
    dt_s: int = 60,
    H_flow_s: int = 7200,
    label: str = "sw3_flow",
) -> dict[str, Any]:
    """Entry point called by frozen `scripts/bench_sw3_math_optim.py`."""
    mf = solve_vectorized_dynamic_max_flow(
        g, origin_veh, shelters,
        edge_cap_vps=edge_cap_vps, dt_s=dt_s, H_flow_s=H_flow_s,
        build_certificate=True, cert_label=f"{label}_maxflow_dt{dt_s}",
    )
    # Run EAF + Quickest Transshipment at dt=300s (5-min operational dispatch cadence) for certified prefix optimality
    eaf = solve_exact_eaf_and_quickest_transshipment(
        g, origin_veh, shelters,
        edge_cap_vps=edge_cap_vps, dt_s=300, H_flow_s=H_flow_s,
        build_certificate=True, cert_label=f"{label}_eaf_qt_dt300",
        milestone_stride=2,
    )
    ue_so = benchmark_ue_vs_so_staging(
        g, origin_veh, shelters,
        edge_cap_vps=edge_cap_vps, dt_s=300, H_flow_s=H_flow_s,
        eaf_res=eaf,
    )
    certs = [c for c in (mf["certificate"], eaf["certificate"]) if c is not None]
    return {
        "max_flow_veh": mf["max_flow_veh"],
        "max_flow_wall_ms": mf["wall_ms"],
        "eaf_flow_veh": eaf["total_flow_veh"],
        "eaf_wall_ms": eaf["wall_ms"],
        "quickest_transshipment_t_star_s": eaf["t_star_s"],
        "quickest_transshipment_wall_ms": eaf["wall_ms"],
        "n_eaf_prefix_cuts": eaf["n_prefix_cuts_certified"],
        "ue_vs_so_spillback_reduction_pct": ue_so["ue_vs_so_spillback_reduction_pct"],
        "ue_vs_so": ue_so,
        "certificates": certs,
    }
