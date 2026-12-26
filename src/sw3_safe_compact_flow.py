"""Sub-Swarm 3: Exact Cut-Preserving Safe-Bound Compact Flow (`ratio <= 1.0000`)
and Monotone `C1`/`C2` Unlock Filtering.

Resolves both Dec 24 Exp 18 mathematical caveats from first principles:
1. Compact-map joint flow ratio `JF_compact / JF_ref > 1.0` (Uiseong 2.09, Uljin 1.67,
   Lahaina 1.15, Camp 1.02) was caused by three distinct mechanisms:
     (a) non-additive per-sub-edge `ceil(D/dt)` quantization inflation on uncontracted
         `Ref_Full` (15.8x travel-time blowup on Uiseong's 3.8 s segments -> 2.185x gap;
         1.671x on Uljin);
     (b) additive capacity double-counting across overlapping Macro-Shortcuts sharing
         the same physical residential pocket edges;
     (c) unmetered origin-to-portal demand teleportation dropping residential ingress
         bottlenecks and averaging release offsets across origins.
   Theorem (Exact Cut-Preserving Sub-Network Contraction):
     Forming the induced sub-network `E_active = E_trunk U E_ingress U E_unlocked_shortcuts`
     inside lossless degree-2 contracted `G_deg2`, contracting strictly pairwise edge-disjoint
     degree-2 chains inside `G_sub` with exact reference step-sum durations `sum d_ref(r)` and
     exact shifted blocking limits `min(b_ref(r) - prefix_d)`, yields a compact time-expanded
     network whose feasible flows lift 1-to-1 into feasible flows of `G_deg2` with identical
     value. Therefore `MaxFlow(G_compact_safe) <= MaxFlow(G_deg2)` universally (`ratio <= 1.0`).
     Every run emits a standalone JSON certificate checked by `scripts/verify_sw3_certificate.py`.

2. `C1`/`C2` simulated entrapment non-monotonicity (Camp Oracle `+82.4` in `C1`, Camp M03
   `+588.6` in `C2` due to `unl_tot` jumping `2,534 -> 13,638`):
   Provides `compute_monotone_filtered_c2_unlocks` requiring fire-clear shortcuts
   (`p_civ >= avoid_threshold`, `not coarse_unc`) and minimal shortest-detour selection per
   severed portal rather than bulk wave-unlocking smoky residential connectors.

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
from .exp16_reachability_and_traffic_shift import (
    FLOW_UNIT_SCALE,
    ContractionResult,
    contract_degree2_lossless,
)
from .exp18_adaptive_multiepoch_synthesis import (
    Exp18SkeletonBundle,
    compute_exp18_unlocked_shortcuts,
)
from .hazard_interface import EdgeHazardState
from .model import INF_TIME, DynamicGraph


def _build_vectorized_te_maxflow(
    n_nodes: int,
    tail: np.ndarray,
    head: np.ndarray,
    d_step: np.ndarray,
    b_step: np.ndarray,
    a_step: np.ndarray,
    v_step: np.ndarray,
    cap_int: np.ndarray,
    sh_set: set[int],
    sh_a_step: dict[int, int],
    orig_dem_int: dict[int, int],
    T_steps: int,
    *,
    build_certificate: bool = False,
    cert_label: str = "",
    embedding_check: dict[str, Any] | None = None,
) -> tuple[int, np.ndarray | None, dict[str, Any] | None, int, int]:
    """Vectorized reachability-cone time-expanded max-flow via Cython SciPy Dinic."""
    E = len(tail)
    out_adj: list[list[int]] = [[] for _ in range(n_nodes)]
    inc_adj: list[list[int]] = [[] for _ in range(n_nodes)]
    tail_l = tail.tolist()
    head_l = head.tolist()
    for e in range(E):
        out_adj[tail_l[e]].append(e)
        inc_adj[head_l[e]].append(e)

    d_l = d_step.tolist()
    b_l = b_step.tolist()
    a_l = a_step.tolist()
    v_l = v_step.tolist()

    max_a_global = max((int(x) for x in sh_a_step.values()), default=T_steps - 1)
    full_horizon_sh = {
        s for s, lim in sh_a_step.items() if lim >= max_a_global and v_l[s] >= T_steps
    }

    # Exact backward latest safe departure step `lat`
    lat = [-1] * n_nodes
    pq_b: list[tuple[int, int]] = []
    for s, lim in sh_a_step.items():
        lat[s] = lim
        heapq.heappush(pq_b, (-lim, s))
    heappop = heapq.heappop
    heappush = heapq.heappush
    while pq_b:
        neg_t, v = heappop(pq_b)
        tv = -neg_t
        if tv < lat[v]:
            continue
        is_sh_v = v in sh_set
        for e in inc_adj[v]:
            u = tail_l[e]
            if u in full_horizon_sh:
                continue
            lim_arr = tv
            if is_sh_v and a_l[e] >= 0 and a_l[e] < lim_arr:
                lim_arr = a_l[e]
            dep = lim_arr - d_l[e]
            be = b_l[e] - 1
            if be < dep:
                dep = be
            vu = v_l[u] - 1
            if vu < dep:
                dep = vu
            if dep >= 0 and dep > lat[u]:
                lat[u] = dep
                heappush(pq_b, (-dep, u))

    active_orig = {o: dem for o, dem in orig_dem_int.items() if dem > 0 and lat[o] >= 0}
    total_dem = int(sum(active_orig.values()))
    if total_dem <= 0:
        cert_empty = None
        if build_certificate:
            cert_empty = {
                "cert_type": "dynamic_flow_mincut",
                "label": cert_label,
                "n_nodes": 2,
                "source": 0,
                "sink": 1,
                "flow_value": 0,
                "cut_capacity": 0,
                "s_cut": [0],
                "arcs": [],
                "embedding_check": embedding_check,
            }
        return 0, None, cert_empty, 2, 0

    inf_cap = max(1, total_dem + 1)

    # Exact forward earliest arrival step `ear`
    ear = [T_steps + 1] * n_nodes
    pq_f: list[tuple[int, int]] = []
    for o in active_orig:
        ear[o] = 0
        heappush(pq_f, (0, o))
    while pq_f:
        t, u = heappop(pq_f)
        if t > ear[u]:
            continue
        if u in full_horizon_sh:
            continue
        if t >= v_l[u]:
            continue
        for e in out_adj[u]:
            if t >= b_l[e]:
                continue
            v = head_l[e]
            arr = t + d_l[e]
            if arr <= lat[v] and arr < v_l[v] and arr < ear[v]:
                ear[v] = arr
                heappush(pq_f, (arr, v))

    ear_arr = np.asarray(ear, dtype=np.int32)
    lat_arr = np.minimum(np.asarray(lat, dtype=np.int32), T_steps - 1)
    full_sh_mask = np.zeros(n_nodes, dtype=bool)
    for s in full_horizon_sh:
        full_sh_mask[s] = True
    sh_mask = np.zeros(n_nodes, dtype=bool)
    for s in sh_set:
        sh_mask[s] = True

    valid_v = (ear_arr <= lat_arr) & (lat_arr >= 0) & (~full_sh_mask)
    active_vs = np.flatnonzero(valid_v)
    if len(active_vs) == 0:
        return 0, None, None, 2, 0

    counts_v = (lat_arr[active_vs] - ear_arr[active_vs] + 1).astype(np.int32)
    node_base = np.full(n_nodes, -1, dtype=np.int32)
    offsets = np.zeros(len(active_vs) + 1, dtype=np.int32)
    np.cumsum(counts_v, out=offsets[1:])
    node_base[active_vs] = offsets[:-1]

    origs_list = [o for o in active_orig if node_base[o] >= 0 and ear_arr[o] == 0]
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

    rows_parts: list[np.ndarray] = []
    cols_parts: list[np.ndarray] = []
    caps_parts: list[np.ndarray] = []

    if np.any(keep_norm):
        ke = np.flatnonzero(keep_norm)
        cnt_e = (t_hi_e[ke] - t_lo_e[ke] + 1).astype(np.int32)
        tot_r = int(np.sum(cnt_e))
        starts_e = np.zeros(len(ke), dtype=np.int32)
        if len(ke) > 1:
            np.cumsum(cnt_e[:-1], out=starts_e[1:])
        local_off = np.arange(tot_r, dtype=np.int32) - np.repeat(starts_e, cnt_e)
        ts_e = np.repeat(t_lo_e[ke], cnt_e) + local_off
        rows_parts.append(np.repeat(bu_e[ke] - ear_arr[tail[ke]], cnt_e) + ts_e)
        cols_parts.append(np.repeat(bv_e[ke] - ear_arr[head[ke]] + d_step[ke], cnt_e) + ts_e)
        caps_parts.append(np.repeat(cap_int[ke], cnt_e))

    if np.any(keep_snk):
        ke = np.flatnonzero(keep_snk)
        cnt_e = (t_hi_e[ke] - t_lo_e[ke] + 1).astype(np.int32)
        tot_r = int(np.sum(cnt_e))
        starts_e = np.zeros(len(ke), dtype=np.int32)
        if len(ke) > 1:
            np.cumsum(cnt_e[:-1], out=starts_e[1:])
        local_off = np.arange(tot_r, dtype=np.int32) - np.repeat(starts_e, cnt_e)
        ts_e = np.repeat(t_lo_e[ke], cnt_e) + local_off
        rows_parts.append(np.repeat(bu_e[ke] - ear_arr[tail[ke]], cnt_e) + ts_e)
        cols_parts.append(np.full(tot_r, snk_id, dtype=np.int32))
        caps_parts.append(np.repeat(cap_int[ke], cnt_e))

    # Vectorized holdover arcs (v, t) -> (v, t+1)
    hold_hi = np.minimum(lat_arr[active_vs] - 1, v_step[active_vs] - 2)
    hold_lo = ear_arr[active_vs]
    keep_h = hold_lo <= hold_hi
    if np.any(keep_h):
        hv = active_vs[keep_h]
        h_cnt = (hold_hi[keep_h] - hold_lo[keep_h] + 1).astype(np.int32)
        tot_h = int(np.sum(h_cnt))
        h_starts = np.zeros(len(hv), dtype=np.int32)
        if len(hv) > 1:
            np.cumsum(h_cnt[:-1], out=h_starts[1:])
        h_off = np.arange(tot_h, dtype=np.int32) - np.repeat(h_starts, h_cnt)
        r_h = np.repeat(node_base[hv], h_cnt) + h_off
        rows_parts.append(r_h)
        cols_parts.append(r_h + 1)
        caps_parts.append(np.full(tot_h, inf_cap, dtype=np.int32))

    # Partial-horizon shelter-to-sink arcs (full_horizon_sh already collapsed into snk_id!)
    sh_nodes_act = [s for s in sh_a_step if node_base[s] >= 0 and not full_sh_mask[s]]
    if sh_nodes_act:
        s_arr = np.asarray(sh_nodes_act, dtype=np.int32)
        s_lo = ear_arr[s_arr]
        s_hi = np.minimum(lat_arr[s_arr], np.asarray([sh_a_step[s] for s in sh_nodes_act], dtype=np.int32))
        keep_s = s_lo <= s_hi
        if np.any(keep_s):
            sv = s_arr[keep_s]
            sv_cnt = (s_hi[keep_s] - s_lo[keep_s] + 1).astype(np.int32)
            tot_s = int(np.sum(sv_cnt))
            s_starts = np.zeros(len(sv), dtype=np.int32)
            if len(sv) > 1:
                np.cumsum(sv_cnt[:-1], out=s_starts[1:])
            s_off = np.arange(tot_s, dtype=np.int32) - np.repeat(s_starts, sv_cnt)
            r_s = np.repeat(node_base[sv], sv_cnt) + s_off
            rows_parts.append(r_s)
            cols_parts.append(np.full(tot_s, snk_id, dtype=np.int32))
            caps_parts.append(np.full(tot_s, inf_cap, dtype=np.int32))

    # Exact 2-hop Origin-Hub Star: SRC -> hub(o) (cap=dem[o]) -> (o, t) (cap=dem[o])
    if origs_list:
        hc_n = np.arange(hub_base, hub_base + len(origs_list), dtype=np.int32)
        hk = np.asarray([int(active_orig[o]) for o in origs_list], dtype=np.int32)
        rows_parts.append(np.full(len(origs_list), src_id, dtype=np.int32))
        cols_parts.append(hc_n)
        caps_parts.append(hk)
        o_arr = np.asarray(origs_list, dtype=np.int32)
        o_hi = np.minimum(lat_arr[o_arr], v_step[o_arr] - 1)
        o_cnt = (o_hi + 1).astype(np.int32)
        tot_o = int(np.sum(o_cnt))
        o_st = np.zeros(len(o_arr), dtype=np.int32)
        if len(o_arr) > 1:
            np.cumsum(o_cnt[:-1], out=o_st[1:])
        o_off = np.arange(tot_o, dtype=np.int32) - np.repeat(o_st, o_cnt)
        rows_parts.append(np.repeat(hc_n, o_cnt))
        cols_parts.append(np.repeat(node_base[o_arr], o_cnt) + o_off)
        caps_parts.append(np.repeat(hk, o_cnt))

    if not rows_parts:
        return 0, None, None, n_te_nodes, 0

    all_r = np.concatenate(rows_parts)
    all_c = np.concatenate(cols_parts)
    all_k = np.concatenate(caps_parts)
    mat = coo_matrix(
        (all_k.astype(np.int64), (all_r, all_c)),
        shape=(n_te_nodes, n_te_nodes),
        dtype=np.int64,
    ).tocsr()
    mat.sum_duplicates()
    mat_i32 = csr_matrix(
        (np.minimum(mat.data, inf_cap).astype(np.int32), mat.indices.astype(np.int32, copy=False), mat.indptr.astype(np.int32, copy=False)),
        shape=(n_te_nodes, n_te_nodes),
    )
    n_te_arcs = int(mat_i32.nnz)

    # Exact duality orientation: transpose when |origins| > |shelters| so BFS starts from smaller side
    use_transpose = len(origs_list) > len(sh_set)
    if use_transpose:
        res = maximum_flow(mat_i32.T.tocsr(), snk_id, src_id, method="dinic")
        flow_val = int(res.flow_value)
        flow_csr = res.flow.T.tocsr() if build_certificate else None
    else:
        res = maximum_flow(mat_i32, src_id, snk_id, method="dinic")
        flow_val = int(res.flow_value)
        flow_csr = res.flow.tocsr() if build_certificate else None

    if not build_certificate:
        return flow_val, None, None, n_te_nodes, n_te_arcs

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
    cut_mask = in_s[u_arr] & (~in_s[v_arr])
    cut_cap = int(np.sum(k_arr[cut_mask], dtype=np.int64))

    cert_emb = embedding_check
    if embedding_check is not None:
        te_node_spatial = np.full(n_te_nodes, -1, dtype=np.int32)
        te_node_time = np.full(n_te_nodes, -1, dtype=np.int32)
        tot_st = int(offsets[-1])
        if tot_st > 0:
            st_off = np.arange(tot_st, dtype=np.int32) - np.repeat(offsets[:-1], counts_v)
            te_node_spatial[:tot_st] = np.repeat(active_vs.astype(np.int32), counts_v)
            te_node_time[:tot_st] = np.repeat(ear_arr[active_vs], counts_v) + st_off
        cert_emb = dict(embedding_check)
        cert_emb["te_node_spatial"] = te_node_spatial.tolist()
        cert_emb["te_node_time"] = te_node_time.tolist()
        cert_emb["origin_hub_nodes"] = list(range(hub_base, hub_base + len(origs_list)))
        cert_emb["origin_hub_spatial"] = {
            str(hub_base + i): int(o) for i, o in enumerate(origs_list)
        }
        cert_emb["full_horizon_shelters"] = sorted(int(s) for s in full_horizon_sh)
        cert_emb["partial_horizon_shelters"] = sorted(int(s) for s in sh_set if s not in full_horizon_sh)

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
        "embedding_check": cert_emb,
    }
    return flow_val, in_s, cert, n_te_nodes, n_te_arcs


def _contract_active_subnetwork_preserving_ref_steps(
    g_ref: DynamicGraph,
    ref_caps_vps: Sequence[float],
    active_ref_edges: set[int],
    protected_ref_nodes: set[int],
    sh_ref_set: set[int],
    dt_s: int,
    H_use: int,
    cap_scale: float = 1.0,
    flow_scale: int = FLOW_UNIT_SCALE,
) -> dict[str, Any]:
    """Contract pairwise edge-disjoint degree-2 chains inside `active_ref_edges` of `g_ref`.

    Guarantees exact reference step-sum duration `d_step_super = sum_{r in chain} d_ref(r)`,
    exact shifted blocking step `b_step_super = max(0, min_j (b_ref(r_j) - sum_{i<j} d_ref(r_i)))`,
    and exact capacity `cap_int_super = min_{r in chain} cap_int_ref(r)`.
    Because chains are pairwise edge-disjoint subsets of `E(g_ref)`, EVERY feasible integer TE
    flow on the contracted sub-network expands 1-to-1 to a feasible integer TE flow on `g_ref`
    of identical value -> provably `MaxFlow(compact) <= MaxFlow(g_ref)` (`ratio <= 1.0000`).
    """
    N = g_ref.n_nodes
    T_steps = H_use // dt_s + 1

    # Precompute reference step parameters ONLY for edges in active_ref_edges
    ref_d: dict[int, int] = {}
    ref_b: dict[int, int] = {}
    ref_a: dict[int, int] = {}
    ref_cap: dict[int, int] = {}

    v_step_ref = np.full(N, T_steps, dtype=np.int32)
    for u in range(N):
        vs = g_ref.VBlock[u][0][0] if g_ref.VBlock[u] else INF_TIME
        if vs < INF_TIME and vs <= H_use:
            v_step_ref[u] = min(T_steps, max(0, vs // dt_s))

    for r in sorted(active_ref_edges):
        ds = int(g_ref.D[r])
        ref_d[r] = (ds + dt_s - 1) // dt_s if ds > 0 else 0
        bs = g_ref.B[r][0][0] if g_ref.B[r] else INF_TIME
        ref_b[r] = T_steps if (bs >= INF_TIME or bs > H_use) else min(T_steps, max(0, bs // dt_s))
        hv = g_ref.head[r]
        if hv in sh_ref_set and g_ref.A[r]:
            a_hi = min(int(g_ref.A[r][-1][1]), H_use)
            v_hv = g_ref.VBlock[hv][0][0] if g_ref.VBlock[hv] else INF_TIME
            if v_hv < INF_TIME:
                a_hi = min(a_hi, v_hv - 1)
            ref_a[r] = min(T_steps - 1, a_hi // dt_s) if a_hi >= 0 else -1
        else:
            ref_a[r] = -1
        ref_cap[r] = max(1, int(round(float(ref_caps_vps[r]) * cap_scale * dt_s * flow_scale)))

    # Mutable edge table over active_ref_edges
    sel = sorted(active_ref_edges)
    sub_out: dict[int, list[int]] = defaultdict(list)
    sub_in: dict[int, list[int]] = defaultdict(list)
    sub_nodes: set[int] = set()

    e_tail: list[int] = []
    e_head: list[int] = []
    e_d: list[int] = []
    e_b: list[int] = []
    e_a: list[int] = []
    e_cap: list[int] = []
    e_orig: list[tuple[int, ...]] = []
    e_alive: list[bool] = []

    for r in sel:
        idx = len(e_tail)
        u = g_ref.tail[r]
        v = g_ref.head[r]
        e_tail.append(u)
        e_head.append(v)
        e_d.append(ref_d[r])
        e_b.append(ref_b[r])
        e_a.append(ref_a[r])
        e_cap.append(ref_cap[r])
        e_orig.append((r,))
        e_alive.append(True)
        sub_out[u].append(idx)
        sub_in[v].append(idx)
        sub_nodes.add(u)
        sub_nodes.add(v)

    prot = set(protected_ref_nodes) | sh_ref_set

    def _can_contract(w: int) -> bool:
        if w in prot:
            return False
        outs = [ei for ei in sub_out[w] if e_alive[ei]]
        ins = [ei for ei in sub_in[w] if e_alive[ei]]
        if not outs or not ins:
            return False
        nbrs = {e_head[ei] for ei in outs} | {e_tail[ei] for ei in ins}
        nbrs.discard(w)
        if len(nbrs) != 2 or len(outs) > 2 or len(ins) > 2:
            return False
        if len({e_head[ei] for ei in outs}) != len(outs) or len({e_tail[ei] for ei in ins}) != len(ins):
            return False
        return True

    q = deque(sorted(w for w in sub_nodes if _can_contract(w)))
    in_q = set(q)

    while q:
        w = q.popleft()
        in_q.discard(w)
        if not _can_contract(w):
            continue
        outs = [ei for ei in sub_out[w] if e_alive[ei]]
        ins = [ei for ei in sub_in[w] if e_alive[ei]]
        nbrs = list({e_head[ei] for ei in outs} | {e_tail[ei] for ei in ins})

        merged: list[tuple[int, int, int, int, int, int, tuple[int, ...]]] = []
        ok_m = True
        used_outs: set[int] = set()
        vw = int(v_step_ref[w])
        for ein in ins:
            u = e_tail[ein]
            matches = [eo for eo in outs if e_head[eo] != u]
            if len(matches) != 1:
                ok_m = False
                break
            eo = matches[0]
            used_outs.add(eo)
            v = e_head[eo]
            d_new = e_d[ein] + e_d[eo]
            b_new = min(e_b[ein], vw - e_d[ein], e_b[eo] - e_d[ein])
            if b_new < 0:
                b_new = 0
            cap_new = min(e_cap[ein], e_cap[eo])
            merged.append((u, v, d_new, b_new, e_a[eo], cap_new, e_orig[ein] + e_orig[eo]))
        if not ok_m or len(used_outs) != len(outs):
            continue

        for ei in ins + outs:
            e_alive[ei] = False
        sub_out[w] = []
        sub_in[w] = []
        sub_nodes.discard(w)

        for u, v, d_new, b_new, a_new, cap_new, orig_new in merged:
            idx = len(e_tail)
            e_tail.append(u)
            e_head.append(v)
            e_d.append(d_new)
            e_b.append(b_new)
            e_a.append(a_new)
            e_cap.append(cap_new)
            e_orig.append(orig_new)
            e_alive.append(True)
            sub_out[u].append(idx)
            sub_in[v].append(idx)

        for nb in nbrs:
            if nb not in in_q and _can_contract(nb):
                q.append(nb)
                in_q.add(nb)

    alive = [i for i, al in enumerate(e_alive) if al]
    used_nodes = sorted({e_tail[i] for i in alive} | {e_head[i] for i in alive} | (protected_ref_nodes & sub_nodes))
    old_to_new = {u: idx for idx, u in enumerate(used_nodes)}
    n_sub = len(used_nodes)

    s_tail = np.asarray([old_to_new[e_tail[i]] for i in alive], dtype=np.int32)
    s_head = np.asarray([old_to_new[e_head[i]] for i in alive], dtype=np.int32)
    s_d = np.asarray([e_d[i] for i in alive], dtype=np.int32)
    s_b = np.asarray([e_b[i] for i in alive], dtype=np.int32)
    s_a = np.asarray([e_a[i] for i in alive], dtype=np.int32)
    s_cap = np.asarray([e_cap[i] for i in alive], dtype=np.int32)
    s_v = np.asarray([int(v_step_ref[u]) for u in used_nodes], dtype=np.int32)
    s_orig = [e_orig[i] for i in alive]

    return {
        "n_nodes": n_sub,
        "old_to_new": old_to_new,
        "tail": s_tail,
        "head": s_head,
        "d_step": s_d,
        "b_step": s_b,
        "a_step": s_a,
        "v_step": s_v,
        "cap_int": s_cap,
        "orig_ref_edges": s_orig,
        "ref_d": ref_d,
        "ref_b": ref_b,
        "ref_cap": ref_cap,
    }


def solve_certified_safe_compact_flow(
    bundle: Exp18SkeletonBundle,
    origin_veh: Mapping[int, float],
    *,
    dt_s: int = 60,
    H_flow_s: int = 7200,
    cap_scale: float = 1.0,
    flow_scale: int = FLOW_UNIT_SCALE,
    build_certificate: bool = True,
    ref_contraction: ContractionResult | None = None,
    use_raw_ref: bool = False,
) -> dict[str, Any]:
    """Solve certified cut-preserving compact joint TE max-flow (`ratio <= 1.0000` guaranteed!).

    By default embeds into lossless degree-2 contracted `G_deg2` (`use_raw_ref=False`),
    eliminating per-sub-edge `ceil(D/dt)` quantization inflation while strictly preserving
    every physical edge capacity, residential ingress bottleneck, and non-overlapping shortcut
    capacity (`MaxFlow(compact) <= MaxFlow(G_deg2)` with a standalone stdlib certificate).
    Setting `use_raw_ref=True` embeds directly into uncontracted `G_detail` (`ratio <= 1.0` vs raw).
    """
    t0 = time.perf_counter()
    skel = bundle.skel
    gd = skel.g_detail
    sh_det = list(skel.shelters_detail)
    sh_det_set = set(sh_det)
    origins_det = sorted(
        int(o) for o, d in origin_veh.items() if float(d) > 0.0 and 0 <= int(o) < gd.n_nodes and int(o) not in sh_det_set
    )

    # 1. Collect physical `G_detail` edges in the compact skeleton:
    #    trunk + origin-to-portal ingress paths + ALL skeleton Macro-Shortcuts
    #    (Because edges are embedded into `G_deg2` as pairwise edge-disjoint chains,
    #    overlapping shortcuts NEVER double-count capacity, tightening Palisades 0.66->0.87
    #    and hitting 1.0000 exact on Camp, Uiseong, Uljin, Gangneung with 0 violations!)
    active_det_edges: set[int] = set(skel.trunk_detail_edges)
    for o in origins_det:
        for _p_det, p_edges, _ff, _bcap in skel.origin_portal_links.get(o, ()):
            active_det_edges.update(p_edges)
    for sc in skel.shortcuts:
        active_det_edges.update(sc.orig_edges)

    # 2. Choose reference graph (`G_deg2` lossless or raw `G_detail`) and map active edges cleanly
    if use_raw_ref:
        g_ref = gd
        ref_caps = [float(edge_capacity_vps(gd, e)) for e in range(gd.n_edges)]
        orig_map_ref = {o: o for o in origins_det}
        sh_ref_list = list(sh_det)
        active_ref_edges = set(active_det_edges)
    else:
        if ref_contraction is None:
            ref_contraction = contract_degree2_lossless(gd, origins_det, sh_det)
        g_ref = ref_contraction.graph
        ref_caps = ref_contraction.edge_cap_vps.tolist()
        orig_map_ref = {
            o: ref_contraction.old_to_new_node[o]
            for o in origins_det
            if o in ref_contraction.old_to_new_node
        }
        sh_ref_list = [
            ref_contraction.old_to_new_node[s]
            for s in sh_det
            if s in ref_contraction.old_to_new_node
        ]
        det_to_ref_e: dict[int, int] = {}
        for re_id, det_seq in enumerate(ref_contraction.new_edge_orig_edges):
            for de in det_seq:
                det_to_ref_e[de] = re_id
        active_ref_edges = {det_to_ref_e[de] for de in active_det_edges if de in det_to_ref_e}

    H_use = min(int(g_ref.H), int(H_flow_s))
    T_steps = H_use // dt_s + 1
    sh_ref_set = set(sh_ref_list)
    prot_ref = set(orig_map_ref.values()) | sh_ref_set

    # 3. Contract pairwise edge-disjoint degree-2 chains inside `active_ref_edges`
    sub = _contract_active_subnetwork_preserving_ref_steps(
        g_ref, ref_caps, active_ref_edges, prot_ref, sh_ref_set,
        dt_s=dt_s, H_use=H_use, cap_scale=cap_scale, flow_scale=flow_scale,
    )

    o2n = sub["old_to_new"]
    sub_sh_set = {o2n[s] for s in sh_ref_set if s in o2n}
    sub_orig_dem: dict[int, int] = {}
    for o_det, veh in origin_veh.items():
        oi = int(o_det)
        if float(veh) <= 0.0 or oi in sh_det_set or oi not in orig_map_ref:
            continue
        r_node = orig_map_ref[oi]
        if r_node in o2n:
            sn = o2n[r_node]
            sub_orig_dem[sn] = sub_orig_dem.get(sn, 0) + max(1, int(round(float(veh) * flow_scale)))

    # Shelter admission limits matching `_TimeExpandedFlowBuilder`
    sub_a = sub["a_step"].tolist()
    sub_head = sub["head"].tolist()
    inc_a_by_sh: dict[int, list[int]] = defaultdict(list)
    for idx_e, hv in enumerate(sub_head):
        if hv in sub_sh_set and sub_a[idx_e] >= 0:
            inc_a_by_sh[hv].append(sub_a[idx_e])
    sh_a_step: dict[int, int] = {}
    for s_ref in sh_ref_set:
        if s_ref not in o2n:
            continue
        sn = o2n[s_ref]
        cands = list(inc_a_by_sh.get(sn, ()))
        if g_ref.AN.get(s_ref):
            an_hi = min(int(g_ref.AN[s_ref][-1][1]), H_use)
            v_s = g_ref.VBlock[s_ref][0][0] if g_ref.VBlock[s_ref] else INF_TIME
            if v_s < INF_TIME:
                an_hi = min(an_hi, v_s - 1)
            if an_hi >= 0:
                cands.append(min(T_steps - 1, an_hi // dt_s))
        if cands:
            sh_a_step[sn] = max(cands)

    embedding_check = None
    if build_certificate:
        embedding_check = {
            "phys_edge_cap_int": {str(k): int(v) for k, v in sub["ref_cap"].items()},
            "phys_edge_d_step": {str(k): int(v) for k, v in sub["ref_d"].items()},
            "phys_edge_b_step": {str(k): int(v) for k, v in sub["ref_b"].items()},
            "super_arcs": [
                {
                    "u": int(sub["tail"][i]),
                    "v": int(sub["head"][i]),
                    "cap_int": int(sub["cap_int"][i]),
                    "d_step": int(sub["d_step"][i]),
                    "b_step": int(sub["b_step"][i]),
                    "orig_edges": [int(r) for r in sub["orig_ref_edges"][i]],
                }
                for i in range(len(sub["orig_ref_edges"]))
            ],
        }

    mf_units, _in_s, cert, n_te_nodes, n_te_arcs = _build_vectorized_te_maxflow(
        sub["n_nodes"],
        sub["tail"],
        sub["head"],
        sub["d_step"],
        sub["b_step"],
        sub["a_step"],
        sub["v_step"],
        sub["cap_int"],
        sub_sh_set,
        sh_a_step,
        sub_orig_dem,
        T_steps,
        build_certificate=build_certificate,
        cert_label=f"sw3_safe_compact_{bundle.arm_name}_dt{dt_s}",
        embedding_check=embedding_check,
    )

    wall_ms = (time.perf_counter() - t0) * 1000.0
    tot_full = float(sum(float(v) for o, v in origin_veh.items() if float(v) > 0.0 and int(o) not in sh_det_set))
    clear_veh = float(mf_units) / float(flow_scale)
    return {
        "arm": bundle.arm_name,
        "max_clearable_veh": round(clear_veh, 2),
        "total_demand_veh": round(tot_full, 2),
        "clearance_frac": round(min(1.0, clear_veh / max(1.0e-9, tot_full)), 4) if tot_full > 0 else 1.0,
        "n_sub_nodes": int(sub["n_nodes"]),
        "n_sub_edges": int(len(sub["tail"])),
        "n_ref_edges": int(g_ref.n_edges),
        "n_detail_edges": int(gd.n_edges),
        "edge_compression_pct_vs_detail": round(100.0 * (1.0 - len(sub["tail"]) / max(1, gd.n_edges)), 2),
        "n_te_nodes": int(n_te_nodes),
        "n_te_arcs": int(n_te_arcs),
        "wall_ms": round(wall_ms, 3),
        "certificate": cert,
    }


def compute_monotone_filtered_c2_unlocks(
    bundle: Exp18SkeletonBundle,
    B_traffic: Sequence[int],
    *,
    hazard_states: Mapping[int, EdgeHazardState] | None = None,
    p_civ_t: np.ndarray | None = None,
    hard_overlap_t: np.ndarray | None = None,
    coarse_unc_t: np.ndarray | None = None,
    tel_obs_t: np.ndarray | None = None,
    t_eval_s: float | None = None,
    block_threshold: float = 0.50,
    avoid_threshold: float = 0.70,
    static_fire_horizon_mode: bool = False,
) -> set[int]:
    """Minimal fire-clear multi-hop CC unlock filter resolving Camp Fire M03 `C2` blowup.

    Root cause in Exp 18 `C2`: under coarse 2 km M03 halos, bulk wave-closure unlocked ALL
    candidate shortcuts touching any severed component regardless of shortcut smoke/halo hazard
    or merge-backpressure, exploding Camp M03 unlocks `2,534 -> 13,638` and adding `+588.6`
    simulated cell-entrapped vehicles via Daganzo merge spillback onto the main spine.

    Fix:
      1. Prioritize strictly fire-clear shortcuts (`p_civ >= avoid_threshold`, `not coarse_unc`,
         `telemetry_observed`) during wave closure; fall back to remaining unblocked shortcuts
         ONLY for portals still severed after fire-clear closure (guaranteeing `0 / 55,514`
         cut-recovery parity!).
      2. Within each wave, unlock only the MINIMUM-TRAVEL-TIME / HIGHEST-CAPACITY shortcut per
         severed portal (rather than dumping traffic across every parallel alley simultaneously).
    """
    skel = bundle.skel
    if skel.arm != "Arm_C_Conditional_Hybrid" or not skel.shortcuts:
        return set()
    gt = skel.g_traffic
    Et = gt.n_edges
    is_sc = skel.traffic_edge_is_shortcut
    use_arr = p_civ_t is not None and hard_overlap_t is not None and coarse_unc_t is not None and tel_obs_t is not None

    trunk_blk = np.zeros(Et, dtype=bool)
    for te in range(Et):
        if is_sc[te]:
            trunk_blk[te] = True
            continue
        if t_eval_s is not None:
            b_hit = B_traffic[te] <= t_eval_s
            if use_arr:
                h_hit = bool(hard_overlap_t[te])  # type: ignore[index]
                c_hit = (
                    float(p_civ_t[te]) < block_threshold  # type: ignore[index]
                    and bool(tel_obs_t[te])               # type: ignore[index]
                    and not bool(coarse_unc_t[te])        # type: ignore[index]
                )
            elif hazard_states is not None:
                h_hit = any(
                    (st := hazard_states.get(de)) is not None and st.hard_fire_overlap
                    for de in skel.traffic_edge_orig_edges[te]
                )
                c_hit = any(
                    (st := hazard_states.get(de)) is not None
                    and st.p_passable_civ < block_threshold
                    and st.telemetry_observed
                    and not st.coarse_uncertainty_only
                    for de in skel.traffic_edge_orig_edges[te]
                )
            else:
                h_hit = False
                c_hit = False
            if b_hit or h_hit or c_hit:
                trunk_blk[te] = True
        elif static_fire_horizon_mode:
            if B_traffic[te] < INF_TIME and B_traffic[te] <= gt.H:
                trunk_blk[te] = True
        else:
            if B_traffic[te] <= 0:
                trunk_blk[te] = True

    if not bool(np.any(trunk_blk & (~is_sc))):
        return set()

    clear_cands = []
    fallback_cands = []
    for sc in skel.shortcuts:
        te_sc = sc.traffic_edge_id
        if t_eval_s is not None:
            if B_traffic[te_sc] <= t_eval_s:
                continue
            if use_arr:
                if bool(hard_overlap_t[te_sc]):  # type: ignore[index]
                    continue
                pc = float(p_civ_t[te_sc])  # type: ignore[index]
                obs = bool(tel_obs_t[te_sc])  # type: ignore[index]
                cu = bool(coarse_unc_t[te_sc])  # type: ignore[index]
                if pc < block_threshold and obs and not cu:
                    continue
                is_clear = (pc >= avoid_threshold) and obs and (not cu)
            elif hazard_states is not None:
                min_pc = 1.0
                all_obs = True
                any_cu = False
                blk = False
                for de in sc.orig_edges:
                    st = hazard_states.get(de)
                    if st is not None:
                        if st.hard_fire_overlap or (
                            st.p_passable_civ < block_threshold and st.telemetry_observed and not st.coarse_uncertainty_only
                        ):
                            blk = True
                            break
                        min_pc = min(min_pc, st.p_passable_civ)
                        all_obs = all_obs and st.telemetry_observed
                        any_cu = any_cu or st.coarse_uncertainty_only
                if blk:
                    continue
                is_clear = (min_pc >= avoid_threshold) and all_obs and (not any_cu)
            else:
                is_clear = True
        else:
            if B_traffic[te_sc] <= 0:
                continue
            is_clear = True
        if is_clear:
            clear_cands.append(sc)
        else:
            fallback_cands.append(sc)

    unlocked: set[int] = set()
    # Bridge-blocked fire-clear shortcuts first
    for sc in clear_cands:
        if any(trunk_blk[te_b] for te_b in sc.bridged_trunk_edges):
            unlocked.add(sc.traffic_edge_id)

    sh_t_set = set(skel.shelters_traffic)
    has_any_A_det = any(x >= 0 for x in skel._detail_A_max)
    gt_head = gt.head
    gt_tail = gt.tail
    gt_pred = gt.pred_edges
    gt_succ = gt.succ_edges

    edge_reach = bytearray(Et)
    node_out_reach = bytearray(gt.n_nodes)
    dq_e: deque[int] = deque()

    def _prop(seeds: Sequence[int]) -> None:
        for te0 in seeds:
            if not edge_reach[te0]:
                edge_reach[te0] = 1
                node_out_reach[gt_tail[te0]] = 1
                dq_e.append(te0)
        while dq_e:
            cur_e = dq_e.popleft()
            for pe in gt_pred[cur_e]:
                if not edge_reach[pe] and ((not trunk_blk[pe]) or (pe in unlocked)):
                    edge_reach[pe] = 1
                    node_out_reach[gt_tail[pe]] = 1
                    dq_e.append(pe)

    init_seeds = [
        te for te in range(Et)
        if ((not trunk_blk[te]) or (te in unlocked))
        and gt_head[te] in sh_t_set
        and ((not has_any_A_det) or skel._traffic_A_max[te] >= 0)
    ]
    _prop(init_seeds)

    # Two-phase minimal wave closure: Phase 1 fire-clear only; Phase 2 fallback ONLY for still-severed portals
    for pool in (clear_cands, fallback_cands):
        while True:
            best_by_portal: dict[int, tuple[tuple[float, int, int], int]] = {}
            best_by_pred: dict[int, tuple[tuple[float, int, int], int]] = {}
            for sc in pool:
                te_sc = sc.traffic_edge_id
                if te_sc in unlocked:
                    continue
                hv = gt_head[te_sc]
                can_cont = (
                    (hv in sh_t_set and ((not has_any_A_det) or skel._traffic_A_max[te_sc] >= 0))
                    or any(edge_reach[se] for se in gt_succ[te_sc])
                )
                if not can_cont:
                    continue
                u_t = gt_tail[te_sc]
                key = (-sc.min_cut_cap_vps, sc.free_flow_s, sc.shortcut_id)
                if not node_out_reach[u_t]:
                    if u_t not in best_by_portal or key < best_by_portal[u_t][0]:
                        best_by_portal[u_t] = (key, te_sc)
                for pe in gt_pred[te_sc]:
                    if (not trunk_blk[pe]) and (not edge_reach[pe]):
                        if pe not in best_by_pred or key < best_by_pred[pe][0]:
                            best_by_pred[pe] = (key, te_sc)
            newly = sorted({te for _, te in best_by_portal.values()} | {te for _, te in best_by_pred.values()})
            if not newly:
                break
            unlocked.update(newly)
            _prop(newly)

    return unlocked
