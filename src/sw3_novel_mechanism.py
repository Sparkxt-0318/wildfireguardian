"""Certified Dynamic Escape-Margin Min-Cut Pricing (CD-EMMP).

Strictly Layer-3 pure module (zero Layer 1/2 wildfire physics imports).
Implements the unified primal-dual interval-robust dynamic evacuation pricing
operator coupling asymmetric fire-front arrival uncertainty intervals
`[T_low(e), T_high(e)]`, exact extremal-cut shadow pricing `(pi*, y*)`,
provable worst-case queue-spillback bounding with shadow-priced departure
staging, exact uncertainty escape-margin attribution, and exact cut-preserving
pairwise edge-disjoint compact contraction (`ratio <= 1.0000`).

All outputs are model outputs on reconstructed timing in simulated scenarios.
"""
from __future__ import annotations

import heapq
import math
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import breadth_first_order, maximum_flow

DEFAULT_FLOW_SCALE: int = 10
INF_TIME_DEFAULT: int = 1 << 50


# ---------------------------------------------------------------------------
# 1. Typed Domain Models (Invalid uncertainty states are unrepresentable)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class IntervalDynamicNetwork:
    """Capacitated dynamic evacuation network with asymmetric arrival intervals.

    Invariants enforced at construction:
      - 0 <= b_low_step[e] <= b_high_step[e] <= T_steps  for all edges e
      - 0 <= v_low_step[u] <= v_high_step[u] <= T_steps  for all nodes u
      - edge_t_low_s[e] <= edge_t_high_s[e]              for all edges e
      - d_step[e] >= 0, cap_int[e] >= 0                  for all edges e
    """

    n_nodes: int
    tail: np.ndarray            # int32, shape (E,)
    head: np.ndarray            # int32, shape (E,)
    d_step: np.ndarray          # int32, shape (E,)
    b_low_step: np.ndarray      # int32, shape (E,)
    b_high_step: np.ndarray     # int32, shape (E,)
    v_low_step: np.ndarray      # int32, shape (N,)
    v_high_step: np.ndarray     # int32, shape (N,)
    a_raw_step: np.ndarray      # int32, shape (E,), -1 if no edge-specific shelter limit
    cap_int: np.ndarray         # int32, shape (E,)
    sh_set: frozenset[int]
    sh_a_raw_step: Mapping[int, int]   # shelter node -> upper admission step (ignoring v_step)
    orig_dem_int: Mapping[int, int]    # origin node -> integer demand units (includes isolated origins)
    T_steps: int
    dt_s: int
    flow_scale: int = DEFAULT_FLOW_SCALE
    edge_t_low_s: np.ndarray | None = None    # int64, shape (E,)
    edge_t_high_s: np.ndarray | None = None   # int64, shape (E,)
    edge_names: tuple[str, ...] | None = None
    orig_ref_edges: tuple[tuple[int, ...], ...] | None = None
    embedding_check: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        N = int(self.n_nodes)
        E = int(len(self.tail))
        T = int(self.T_steps)
        if N < 1 or T < 1 or self.dt_s < 1 or self.flow_scale < 1:
            raise ValueError("n_nodes, T_steps, dt_s, flow_scale must be >= 1")
        for name, arr, exp_len in (
            ("head", self.head, E),
            ("d_step", self.d_step, E),
            ("b_low_step", self.b_low_step, E),
            ("b_high_step", self.b_high_step, E),
            ("a_raw_step", self.a_raw_step, E),
            ("cap_int", self.cap_int, E),
            ("v_low_step", self.v_low_step, N),
            ("v_high_step", self.v_high_step, N),
        ):
            if len(arr) != exp_len:
                raise ValueError(f"{name} length {len(arr)} != expected {exp_len}")
        if E > 0:
            if np.any(self.d_step < 0) or np.any(self.cap_int < 0):
                raise ValueError("d_step and cap_int must be non-negative")
            if np.any(self.b_low_step < 0) or np.any(self.b_high_step > T):
                raise ValueError("b_step out of [0, T_steps]")
            if np.any(self.b_low_step > self.b_high_step):
                raise ValueError("interval violation: b_low_step > b_high_step")
            if self.edge_t_low_s is not None and self.edge_t_high_s is not None:
                if np.any(self.edge_t_low_s > self.edge_t_high_s):
                    raise ValueError("interval violation: edge_t_low_s > edge_t_high_s")
        if np.any(self.v_low_step < 0) or np.any(self.v_high_step > T):
            raise ValueError("v_step out of [0, T_steps]")
        if np.any(self.v_low_step > self.v_high_step):
            raise ValueError("interval violation: v_low_step > v_high_step")

    @property
    def n_edges(self) -> int:
        return int(len(self.tail))

    @property
    def total_demand_units(self) -> int:
        return int(sum(int(v) for v in self.orig_dem_int.values() if int(v) > 0))


@dataclass
class _CanonicalTEUniverse:
    """Common space-time node/arc superset `(V_max, A_max)` for all `b in [b_low, b_high]`."""

    n_te_nodes: int
    src_id: int
    snk_id: int
    hub_base: int
    origs_list: list[int]
    node_base: np.ndarray        # int32, shape (N,), -1 if inactive or full_horizon_sh
    ear_hi: np.ndarray           # int32, shape (N,)
    lat_hi: np.ndarray           # int32, shape (N,)
    full_sh_mask: np.ndarray     # bool, shape (N,)
    inf_cap: int

    # Unmerged arc tables on V_max:
    road_u: np.ndarray           # int32
    road_v: np.ndarray           # int32
    road_cap: np.ndarray         # int64
    road_e: np.ndarray           # int32 (physical edge index)
    road_t: np.ndarray           # int32 (departure step)
    road_d: np.ndarray           # int32 (step duration)

    hold_u: np.ndarray           # int32
    hold_v: np.ndarray           # int32
    hold_node: np.ndarray        # int32 (physical node u)
    hold_t_next: np.ndarray      # int32 (arrival step t + 1)

    sh_u: np.ndarray             # int32
    sh_node: np.ndarray          # int32
    sh_t: np.ndarray             # int32

    src_hub_v: np.ndarray        # int32
    src_hub_cap: np.ndarray      # int64
    rel_u: np.ndarray            # int32
    rel_v: np.ndarray            # int32
    rel_cap: np.ndarray          # int64
    rel_orig: np.ndarray         # int32
    rel_t: np.ndarray            # int32

    te_node_phys: np.ndarray     # int32, -1 for hubs/src/snk
    te_node_time: np.ndarray     # int32, -1 for src/hubs, T_steps for snk


@dataclass
class CDEMMPRealizationSolution:
    """Exact primal-dual max-flow & extremal min-cut pricing solution on a realization."""

    flow_units: int
    cut_cap_min_units: int
    cut_cap_max_units: int
    dual_obj_value: float
    in_s_min: np.ndarray         # bool, shape (n_te_nodes,)
    in_t_min: np.ndarray         # bool, shape (n_te_nodes,)
    in_s_max: np.ndarray         # bool, shape (n_te_nodes,)
    pi_min: np.ndarray           # float64, shape (n_te_nodes,)
    pi_max: np.ndarray           # float64, shape (n_te_nodes,)
    pi_mid: np.ndarray           # float64, shape (n_te_nodes,)
    pi_used: np.ndarray          # float64, shape (n_te_nodes,)
    arcs_u: np.ndarray           # int32
    arcs_v: np.ndarray           # int32
    arcs_cap: np.ndarray         # int64
    arcs_flow: np.ndarray        # int64
    arc_prices: np.ndarray       # float64
    flow_csr: csr_matrix | None
    n_te_nodes: int
    n_te_arcs: int
    src_id: int
    snk_id: int
    solve_ms: float
    dual_ms: float


@dataclass
class CDEMMPResult:
    """Complete CD-EMMP interval-robust pricing, attribution, staging, and certificate output."""

    label: str
    dual_mode: str
    total_demand_units: int
    total_demand_veh: float
    flow_low_units: int
    flow_high_units: int
    flow_low_veh: float
    flow_high_veh: float
    uncertainty_gap_units: int
    uncertainty_gap_veh: float
    dual_gap_ub_units: float
    dual_gap_ub_veh: float
    dual_gap_ub_min_cut_units: float
    dual_gap_ub_max_cut_units: float
    primal_dual_flow_gap_ub_units: float
    zero_gap_short_circuited: bool
    worst_case_unserved_ub_units: int
    worst_case_unserved_ub_veh: float
    n_te_nodes: int
    n_te_arcs_low: int
    n_te_arcs_high: int
    n_strict_contraflow_arcs: int
    n_series_coupled_arcs: int
    corridor_attributions: list[dict[str, Any]]
    origin_departure_tolls: dict[int, list[tuple[int, float]]]
    road_schedule_low: list[tuple[int, int, float]]
    node_holdover_peak_veh: float
    origin_staging_peak_veh: float
    ue_vs_so_low: dict[str, Any] | None
    certificate: dict[str, Any] | None
    sol_low: CDEMMPRealizationSolution
    sol_high: CDEMMPRealizationSolution | None
    timings_ms: dict[str, float] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 2. Canonical Space-Time Universe Construction & Realization Masking
# ---------------------------------------------------------------------------

def _discretize_block_s(bs: int, H_use: int, dt_s: int, T_steps: int) -> int:
    """Monotone discretization of blocking time in seconds into step index [0, T_steps]."""
    if bs >= INF_TIME_DEFAULT or bs > H_use:
        return T_steps
    if bs <= 0:
        return 0
    return min(T_steps, bs // dt_s)


def _build_canonical_universe(net: IntervalDynamicNetwork) -> _CanonicalTEUniverse | None:
    """Build the reachability-pruned canonical space-time universe `(V_max, A_max)` under `(b_high, v_high)`."""
    N = net.n_nodes
    E = net.n_edges
    T_steps = net.T_steps
    sh_set = net.sh_set

    tail = net.tail
    head = net.head
    d_step = net.d_step
    b_hi = net.b_high_step
    v_hi = net.v_high_step
    v_lo = net.v_low_step
    a_raw = net.a_raw_step
    cap_int = net.cap_int

    sh_a_hi: dict[int, int] = {}
    sh_a_lo: dict[int, int] = {}
    for s in sh_set:
        raw_lim = int(net.sh_a_raw_step.get(s, T_steps - 1))
        lim_hi = min(T_steps - 1, raw_lim, int(v_hi[s]) - 1)
        lim_lo = min(T_steps - 1, raw_lim, int(v_lo[s]) - 1)
        if lim_hi >= 0:
            sh_a_hi[s] = lim_hi
        if lim_lo >= 0:
            sh_a_lo[s] = lim_lo

    if not sh_a_hi:
        return None

    max_a_global = max(sh_a_hi.values())
    full_horizon_sh = {
        s
        for s in sh_a_hi
        if sh_a_lo.get(s, -1) >= max_a_global
        and sh_a_hi[s] >= max_a_global
        and int(v_lo[s]) >= T_steps
        and int(v_hi[s]) >= T_steps
    }

    out_adj: list[list[int]] = [[] for _ in range(N)]
    inc_adj: list[list[int]] = [[] for _ in range(N)]
    tail_l = tail.tolist()
    head_l = head.tolist()
    d_l = d_step.tolist()
    b_hi_l = b_hi.tolist()
    v_hi_l = v_hi.tolist()
    a_raw_l = a_raw.tolist()
    cap_l = cap_int.tolist()

    for e in range(E):
        if cap_l[e] <= 0:
            continue
        if tail_l[e] == head_l[e] and d_l[e] == 0:
            continue
        out_adj[tail_l[e]].append(e)
        inc_adj[head_l[e]].append(e)

    lat_hi = [-1] * N
    nbits = max(1, (N + 1).bit_length())
    nmask = (1 << nbits) - 1
    pq_b: list[int] = []
    heappop = heapq.heappop
    heappush = heapq.heappush
    for s, lim in sh_a_hi.items():
        lat_hi[s] = lim
        heappush(pq_b, ((T_steps - lim) << nbits) | s)

    while pq_b:
        item = heappop(pq_b)
        v = item & nmask
        tv = T_steps - (item >> nbits)
        if tv < lat_hi[v]:
            continue
        is_sh_v = v in sh_set
        for e in inc_adj[v]:
            u = tail_l[e]
            if u in full_horizon_sh:
                continue
            lim_arr = tv
            if is_sh_v and a_raw_l[e] >= 0:
                ae = min(a_raw_l[e], v_hi_l[v] - 1)
                if ae < lim_arr:
                    lim_arr = ae
            dep = lim_arr - d_l[e]
            be = b_hi_l[e] - 1
            if be < dep:
                dep = be
            vu = v_hi_l[u] - 1
            if vu < dep:
                dep = vu
            if dep >= 0 and dep > lat_hi[u]:
                lat_hi[u] = dep
                heappush(pq_b, ((T_steps - dep) << nbits) | u)

    active_orig = {
        int(o): int(dem)
        for o, dem in net.orig_dem_int.items()
        if int(dem) > 0 and 0 <= int(o) < N and int(o) not in sh_set and lat_hi[int(o)] >= 0
    }
    if not active_orig:
        return None

    tot_dem = net.total_demand_units
    max_edge_cap = int(np.max(cap_int)) if E > 0 else 0
    inf_cap = max(1, tot_dem + 1, max_edge_cap + 1)

    ear_hi = [T_steps + 1] * N
    pq_f: list[tuple[int, int]] = []
    for o in active_orig:
        if v_hi_l[o] > 0:
            ear_hi[o] = 0
            heappush(pq_f, (0, o))

    while pq_f:
        t, u = heappop(pq_f)
        if t > ear_hi[u]:
            continue
        if u in full_horizon_sh or t >= v_hi_l[u]:
            continue
        for e in out_adj[u]:
            if t >= b_hi_l[e]:
                continue
            v = head_l[e]
            arr = t + d_l[e]
            if arr <= lat_hi[v] and arr < v_hi_l[v]:
                if v in sh_set and a_raw_l[e] >= 0 and arr > a_raw_l[e]:
                    continue
                if arr < ear_hi[v]:
                    ear_hi[v] = arr
                    heappush(pq_f, (arr, v))

    ear_arr = np.asarray(ear_hi, dtype=np.int32)
    lat_arr = np.minimum(np.asarray(lat_hi, dtype=np.int32), T_steps - 1)
    full_sh_mask = np.zeros(N, dtype=bool)
    for s in full_horizon_sh:
        full_sh_mask[s] = True
    sh_mask = np.zeros(N, dtype=bool)
    for s in sh_set:
        sh_mask[s] = True

    valid_non_sh = (ear_arr <= lat_arr) & (lat_arr >= 0) & (~full_sh_mask)
    active_non_sh = np.flatnonzero(valid_non_sh)
    if len(active_non_sh) == 0:
        return None

    counts_v = (lat_arr[active_non_sh] - ear_arr[active_non_sh] + 1).astype(np.int32)
    node_base = np.full(N, -1, dtype=np.int32)
    offsets = np.zeros(len(active_non_sh) + 1, dtype=np.int32)
    np.cumsum(counts_v, out=offsets[1:])
    node_base[active_non_sh] = offsets[:-1]

    origs_list = sorted(o for o in active_orig if node_base[o] >= 0 and ear_arr[o] == 0)
    if not origs_list:
        return None

    hub_base = int(offsets[-1])
    src_id = hub_base + len(origs_list)
    snk_id = src_id + 1
    n_te_nodes = snk_id + 1

    te_node_phys = np.full(n_te_nodes, -1, dtype=np.int32)
    te_node_time = np.full(n_te_nodes, -1, dtype=np.int32)
    te_node_time[snk_id] = T_steps
    tot_st = int(offsets[-1])
    if tot_st > 0:
        st_starts = offsets[:-1]
        st_off = np.arange(tot_st, dtype=np.int32) - np.repeat(st_starts, counts_v)
        te_node_phys[:tot_st] = np.repeat(active_non_sh.astype(np.int32), counts_v)
        te_node_time[:tot_st] = np.repeat(ear_arr[active_non_sh], counts_v) + st_off

    non_self = (tail != head) | (d_step > 0)
    bu_e = node_base[tail]
    bv_e = node_base[head]
    t_lo_e = np.maximum(ear_arr[tail], ear_arr[head] - d_step)
    t_hi_e = np.minimum(
        np.minimum(lat_arr[tail], b_hi - 1),
        np.minimum(v_hi[tail] - 1, np.minimum(lat_arr[head] - d_step, v_hi[head] - 1 - d_step)),
    )
    sh_a_lim = np.where(sh_mask[head] & (a_raw >= 0), a_raw - d_step, T_steps)
    t_hi_e = np.minimum(t_hi_e, sh_a_lim)

    keep_norm = (
        non_self
        & (~full_sh_mask[tail])
        & (~full_sh_mask[head])
        & (bu_e >= 0)
        & (bv_e >= 0)
        & (t_lo_e <= t_hi_e)
        & (cap_int > 0)
    )
    keep_snk = (
        non_self
        & (~full_sh_mask[tail])
        & full_sh_mask[head]
        & (bu_e >= 0)
        & (t_lo_e <= t_hi_e)
        & (cap_int > 0)
    )

    ru_parts: list[np.ndarray] = []
    rv_parts: list[np.ndarray] = []
    rk_parts: list[np.ndarray] = []
    re_parts: list[np.ndarray] = []
    rt_parts: list[np.ndarray] = []
    rd_parts: list[np.ndarray] = []

    if np.any(keep_norm):
        ke = np.flatnonzero(keep_norm).astype(np.int32)
        cnt_e = (t_hi_e[ke] - t_lo_e[ke] + 1).astype(np.int32)
        tot_r = int(np.sum(cnt_e))
        starts_e = np.zeros(len(ke), dtype=np.int32)
        if len(ke) > 1:
            np.cumsum(cnt_e[:-1], out=starts_e[1:])
        loc_off = np.arange(tot_r, dtype=np.int32) - np.repeat(starts_e, cnt_e)
        ts_e = np.repeat(t_lo_e[ke], cnt_e) + loc_off
        ru_parts.append(np.repeat(bu_e[ke] - ear_arr[tail[ke]], cnt_e) + ts_e)
        rv_parts.append(np.repeat(bv_e[ke] - ear_arr[head[ke]] + d_step[ke], cnt_e) + ts_e)
        rk_parts.append(np.repeat(cap_int[ke].astype(np.int64), cnt_e))
        re_parts.append(np.repeat(ke, cnt_e))
        rt_parts.append(ts_e)
        rd_parts.append(np.repeat(d_step[ke], cnt_e))

    if np.any(keep_snk):
        ke = np.flatnonzero(keep_snk).astype(np.int32)
        cnt_e = (t_hi_e[ke] - t_lo_e[ke] + 1).astype(np.int32)
        tot_r = int(np.sum(cnt_e))
        starts_e = np.zeros(len(ke), dtype=np.int32)
        if len(ke) > 1:
            np.cumsum(cnt_e[:-1], out=starts_e[1:])
        loc_off = np.arange(tot_r, dtype=np.int32) - np.repeat(starts_e, cnt_e)
        ts_e = np.repeat(t_lo_e[ke], cnt_e) + loc_off
        ru_parts.append(np.repeat(bu_e[ke] - ear_arr[tail[ke]], cnt_e) + ts_e)
        rv_parts.append(np.full(tot_r, snk_id, dtype=np.int32))
        rk_parts.append(np.repeat(cap_int[ke].astype(np.int64), cnt_e))
        re_parts.append(np.repeat(ke, cnt_e))
        rt_parts.append(ts_e)
        rd_parts.append(np.repeat(d_step[ke], cnt_e))

    empty_i32 = np.zeros(0, dtype=np.int32)
    empty_i64 = np.zeros(0, dtype=np.int64)
    if ru_parts:
        road_u = np.concatenate(ru_parts)
        road_v = np.concatenate(rv_parts)
        road_cap = np.concatenate(rk_parts)
        road_e = np.concatenate(re_parts)
        road_t = np.concatenate(rt_parts)
        road_d = np.concatenate(rd_parts)
    else:
        road_u = road_v = road_e = road_t = road_d = empty_i32
        road_cap = empty_i64

    hold_hi = np.minimum(lat_arr[active_non_sh] - 1, v_hi[active_non_sh] - 2)
    hold_lo = ear_arr[active_non_sh]
    keep_h = hold_lo <= hold_hi
    if np.any(keep_h):
        hv = active_non_sh[keep_h].astype(np.int32)
        h_cnt = (hold_hi[keep_h] - hold_lo[keep_h] + 1).astype(np.int32)
        tot_h = int(np.sum(h_cnt))
        h_starts = np.zeros(len(hv), dtype=np.int32)
        if len(hv) > 1:
            np.cumsum(h_cnt[:-1], out=h_starts[1:])
        h_off = np.arange(tot_h, dtype=np.int32) - np.repeat(h_starts, h_cnt)
        hold_u = np.repeat(node_base[hv], h_cnt) + h_off
        hold_v = hold_u + 1
        hold_node = np.repeat(hv, h_cnt)
        hold_t_next = np.repeat(hold_lo[keep_h], h_cnt) + h_off + 1
    else:
        hold_u = hold_v = hold_node = hold_t_next = empty_i32

    sh_nodes_act = sorted(s for s in sh_a_hi if node_base[s] >= 0 and not full_sh_mask[s])
    if sh_nodes_act:
        s_arr = np.asarray(sh_nodes_act, dtype=np.int32)
        s_lo = ear_arr[s_arr]
        s_hi = np.minimum(lat_arr[s_arr], np.asarray([sh_a_hi[s] for s in sh_nodes_act], dtype=np.int32))
        keep_s = s_lo <= s_hi
        if np.any(keep_s):
            sv = s_arr[keep_s]
            sv_cnt = (s_hi[keep_s] - s_lo[keep_s] + 1).astype(np.int32)
            tot_s = int(np.sum(sv_cnt))
            s_starts = np.zeros(len(sv), dtype=np.int32)
            if len(sv) > 1:
                np.cumsum(sv_cnt[:-1], out=s_starts[1:])
            s_off = np.arange(tot_s, dtype=np.int32) - np.repeat(s_starts, sv_cnt)
            sh_u = np.repeat(node_base[sv], sv_cnt) + s_off
            sh_node = np.repeat(sv, sv_cnt)
            sh_t = np.repeat(s_lo[keep_s], sv_cnt) + s_off
        else:
            sh_u = sh_node = sh_t = empty_i32
    else:
        sh_u = sh_node = sh_t = empty_i32

    hc_n = np.arange(hub_base, hub_base + len(origs_list), dtype=np.int32)
    hk = np.asarray([int(active_orig[o]) for o in origs_list], dtype=np.int64)
    o_arr = np.asarray(origs_list, dtype=np.int32)
    o_hi = np.minimum(lat_arr[o_arr], v_hi[o_arr] - 1)
    o_cnt = np.maximum(0, o_hi + 1).astype(np.int32)
    tot_o = int(np.sum(o_cnt))
    if tot_o > 0:
        o_st = np.zeros(len(o_arr), dtype=np.int32)
        if len(o_arr) > 1:
            np.cumsum(o_cnt[:-1], out=o_st[1:])
        o_off = np.arange(tot_o, dtype=np.int32) - np.repeat(o_st, o_cnt)
        rel_u = np.repeat(hc_n, o_cnt)
        rel_v = np.repeat(node_base[o_arr], o_cnt) + o_off
        rel_cap = np.repeat(hk, o_cnt)
        rel_orig = np.repeat(o_arr, o_cnt)
        rel_t = o_off
    else:
        rel_u = rel_v = rel_orig = rel_t = empty_i32
        rel_cap = empty_i64

    return _CanonicalTEUniverse(
        n_te_nodes=n_te_nodes,
        src_id=src_id,
        snk_id=snk_id,
        hub_base=hub_base,
        origs_list=origs_list,
        node_base=node_base,
        ear_hi=ear_arr,
        lat_hi=lat_arr,
        full_sh_mask=full_sh_mask,
        inf_cap=inf_cap,
        road_u=road_u,
        road_v=road_v,
        road_cap=road_cap,
        road_e=road_e,
        road_t=road_t,
        road_d=road_d,
        hold_u=hold_u,
        hold_v=hold_v,
        hold_node=hold_node,
        hold_t_next=hold_t_next,
        sh_u=sh_u,
        sh_node=sh_node,
        sh_t=sh_t,
        src_hub_v=hc_n,
        src_hub_cap=hk,
        rel_u=rel_u,
        rel_v=rel_v,
        rel_cap=rel_cap,
        rel_orig=rel_orig,
        rel_t=rel_t,
        te_node_phys=te_node_phys,
        te_node_time=te_node_time,
    )


def _realization_masks(
    net: IntervalDynamicNetwork,
    uni: _CanonicalTEUniverse,
    b_step: np.ndarray,
    v_step: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute exact boolean active masks on `(road, hold, shelter, release)` arcs for realization `(b, v)`."""
    if len(uni.road_e) > 0:
        re = uni.road_e
        rt = uni.road_t
        rd = uni.road_d
        m_road = (
            (rt < b_step[re])
            & (rt < v_step[net.tail[re]])
            & ((rt + rd) < v_step[net.head[re]])
        )
    else:
        m_road = np.zeros(0, dtype=bool)

    m_hold = (uni.hold_t_next < v_step[uni.hold_node]) if len(uni.hold_node) > 0 else np.zeros(0, dtype=bool)
    m_sh = (uni.sh_t < v_step[uni.sh_node]) if len(uni.sh_node) > 0 else np.zeros(0, dtype=bool)
    m_rel = (uni.rel_t < v_step[uni.rel_orig]) if len(uni.rel_orig) > 0 else np.zeros(0, dtype=bool)
    return m_road, m_hold, m_sh, m_rel


def _assemble_csr_for_masks(
    uni: _CanonicalTEUniverse,
    m_road: np.ndarray,
    m_hold: np.ndarray,
    m_sh: np.ndarray,
    m_rel: np.ndarray,
) -> csr_matrix:
    """Assemble exact integer CSR capacity matrix on `V_max` for active masks."""
    r_parts: list[np.ndarray] = []
    c_parts: list[np.ndarray] = []
    k_parts: list[np.ndarray] = []

    if np.any(m_road):
        r_parts.append(uni.road_u[m_road])
        c_parts.append(uni.road_v[m_road])
        k_parts.append(uni.road_cap[m_road])
    if np.any(m_hold):
        r_parts.append(uni.hold_u[m_hold])
        c_parts.append(uni.hold_v[m_hold])
        k_parts.append(np.full(int(np.sum(m_hold)), uni.inf_cap, dtype=np.int64))
    if np.any(m_sh):
        r_parts.append(uni.sh_u[m_sh])
        c_parts.append(np.full(int(np.sum(m_sh)), uni.snk_id, dtype=np.int32))
        k_parts.append(np.full(int(np.sum(m_sh)), uni.inf_cap, dtype=np.int64))
    if len(uni.src_hub_v) > 0:
        r_parts.append(np.full(len(uni.src_hub_v), uni.src_id, dtype=np.int32))
        c_parts.append(uni.src_hub_v)
        k_parts.append(uni.src_hub_cap)
    if np.any(m_rel):
        r_parts.append(uni.rel_u[m_rel])
        c_parts.append(uni.rel_v[m_rel])
        k_parts.append(uni.rel_cap[m_rel])

    n = uni.n_te_nodes
    if not r_parts:
        return csr_matrix((n, n), dtype=np.int32)

    mat64 = coo_matrix(
        (np.concatenate(k_parts), (np.concatenate(r_parts), np.concatenate(c_parts))),
        shape=(n, n),
        dtype=np.int64,
    ).tocsr()
    mat64.sum_duplicates()
    mat64.eliminate_zeros()

    if mat64.nnz > 0 and int(np.max(mat64.data)) > (1 << 30):
        raise OverflowError(f"TE arc capacity {int(np.max(mat64.data))} exceeds safe int32 range")

    return csr_matrix(
        (
            mat64.data.astype(np.int32, copy=False),
            mat64.indices.astype(np.int32, copy=False),
            mat64.indptr.astype(np.int32, copy=False),
        ),
        shape=(n, n),
    )


def _bfs_reachable(mat_csr: csr_matrix, start: int, n_nodes: int) -> np.ndarray:
    """Exact C-speed O(|V| + |A|) BFS over strictly positive entries of CSR matrix."""
    seen = np.zeros(n_nodes, dtype=bool)
    if mat_csr.nnz == 0:
        seen[start] = True
        return seen
    if mat_csr.data.min() <= 0:
        pos_csr = mat_csr.copy()
        pos_csr.data = np.maximum(0, pos_csr.data)
        pos_csr.eliminate_zeros()
    else:
        pos_csr = mat_csr
    order = breadth_first_order(pos_csr, start, directed=True, return_predecessors=False)
    seen[order] = True
    return seen


def _solve_primal_dual_on_csr(
    mat_i32: csr_matrix,
    src_id: int,
    snk_id: int,
    n_origs: int,
    n_shelters: int,
    *,
    dual_mode: str = "mid",
) -> CDEMMPRealizationSolution:
    """Solve exact integer max-flow + symmetric extremal-cut LP dual potentials `(pi*, y*)`."""
    t0 = time.perf_counter()
    n_nodes = mat_i32.shape[0]

    if mat_i32.nnz == 0:
        in_s_min = np.zeros(n_nodes, dtype=bool)
        in_s_min[src_id] = True
        in_t_min = np.zeros(n_nodes, dtype=bool)
        in_t_min[snk_id] = True
        in_s_max = ~in_t_min
        pi_min = in_s_min.astype(np.float64)
        pi_max = in_s_max.astype(np.float64)
        pi_mid = 0.5 * (pi_min + pi_max)
        pi_used = pi_mid if dual_mode == "mid" else (pi_min if dual_mode == "min" else pi_max)
        empty_i32 = np.zeros(0, dtype=np.int32)
        empty_i64 = np.zeros(0, dtype=np.int64)
        empty_f64 = np.zeros(0, dtype=np.float64)
        return CDEMMPRealizationSolution(
            flow_units=0,
            cut_cap_min_units=0,
            cut_cap_max_units=0,
            dual_obj_value=0.0,
            in_s_min=in_s_min,
            in_t_min=in_t_min,
            in_s_max=in_s_max,
            pi_min=pi_min,
            pi_max=pi_max,
            pi_mid=pi_mid,
            pi_used=pi_used,
            arcs_u=empty_i32,
            arcs_v=empty_i32,
            arcs_cap=empty_i64,
            arcs_flow=empty_i64,
            arc_prices=empty_f64,
            flow_csr=csr_matrix((n_nodes, n_nodes), dtype=np.int32),
            n_te_nodes=n_nodes,
            n_te_arcs=0,
            src_id=src_id,
            snk_id=snk_id,
            solve_ms=0.0,
            dual_ms=0.0,
        )

    use_transpose = n_origs > n_shelters
    if use_transpose:
        res = maximum_flow(mat_i32.T.tocsr(), snk_id, src_id, method="dinic")
        flow_val = int(res.flow_value)
        flow_csr = res.flow.T.tocsr()
    else:
        res = maximum_flow(mat_i32, src_id, snk_id, method="dinic")
        flow_val = int(res.flow_value)
        flow_csr = res.flow.tocsr()
    t1 = time.perf_counter()

    residual = (mat_i32 - flow_csr).tocsr()
    residual.eliminate_zeros()

    in_s_min = _bfs_reachable(residual, src_id, n_nodes)
    in_t_min = _bfs_reachable(residual.T.tocsr(), snk_id, n_nodes)
    in_s_max = ~in_t_min

    pi_min = in_s_min.astype(np.float64)
    pi_max = in_s_max.astype(np.float64)
    pi_mid = 0.5 * (pi_min + pi_max)

    if dual_mode == "mid":
        pi_used = pi_mid
    elif dual_mode == "min":
        pi_used = pi_min
    elif dual_mode == "max":
        pi_used = pi_max
    else:
        raise ValueError(f"Unknown dual_mode={dual_mode!r}")

    coo_c = mat_i32.tocoo()
    u_arr = coo_c.row.astype(np.int32, copy=False)
    v_arr = coo_c.col.astype(np.int32, copy=False)
    k_arr = coo_c.data.astype(np.int64, copy=False)
    f_raw = np.asarray(flow_csr[u_arr, v_arr]).ravel()
    f_pos = np.maximum(0, f_raw).astype(np.int64)

    cut_cap_min = int(np.sum(k_arr[in_s_min[u_arr] & (~in_s_min[v_arr])], dtype=np.int64))
    cut_cap_max = int(np.sum(k_arr[in_s_max[u_arr] & (~in_s_max[v_arr])], dtype=np.int64))
    arc_prices = np.maximum(0.0, pi_used[u_arr] - pi_used[v_arr])
    dual_obj = float(np.sum(k_arr.astype(np.float64) * arc_prices))
    t2 = time.perf_counter()

    return CDEMMPRealizationSolution(
        flow_units=flow_val,
        cut_cap_min_units=cut_cap_min,
        cut_cap_max_units=cut_cap_max,
        dual_obj_value=dual_obj,
        in_s_min=in_s_min,
        in_t_min=in_t_min,
        in_s_max=in_s_max,
        pi_min=pi_min,
        pi_max=pi_max,
        pi_mid=pi_mid,
        pi_used=pi_used,
        arcs_u=u_arr,
        arcs_v=v_arr,
        arcs_cap=k_arr,
        arcs_flow=f_pos,
        arc_prices=arc_prices,
        flow_csr=flow_csr,
        n_te_nodes=n_nodes,
        n_te_arcs=int(len(k_arr)),
        src_id=src_id,
        snk_id=snk_id,
        solve_ms=(t1 - t0) * 1000.0,
        dual_ms=(t2 - t1) * 1000.0,
    )


# ---------------------------------------------------------------------------
# 3. Flow Allocation to Physical Edges & Identical-Physics Link-Queue Replay
# ---------------------------------------------------------------------------

def _extract_road_schedule_and_staging(
    net: IntervalDynamicNetwork,
    uni: _CanonicalTEUniverse,
    m_road: np.ndarray,
    m_hold: np.ndarray,
    m_rel: np.ndarray,
    sol: CDEMMPRealizationSolution,
) -> tuple[list[tuple[int, int, float]], float, float, dict[int, list[tuple[int, float]]]]:
    """Decompose CSR arc flows onto exact physical road arcs, holdover staging, and origin tolls."""
    inv_fs = 1.0 / float(net.flow_scale)
    flow_csr = sol.flow_csr
    if flow_csr is None or sol.flow_units == 0:
        tolls: dict[int, list[tuple[int, float]]] = {}
        for o in uni.origs_list:
            base = int(uni.node_base[o])
            hi = min(int(uni.lat_hi[o]), int(net.v_low_step[o]) - 1)
            if base >= 0 and hi >= 0:
                tolls[int(o)] = [(t, float(1.0 - sol.pi_used[base + t])) for t in range(hi + 1)]
        return [], 0.0, 0.0, tolls

    road_idx = np.flatnonzero(m_road)
    road_schedule: list[tuple[int, int, float]] = []
    if len(road_idx) > 0:
        ru = uni.road_u[road_idx]
        rv = uni.road_v[road_idx]
        rc = uni.road_cap[road_idx]
        re = uni.road_e[road_idx]
        rt = uni.road_t[road_idx]

        f_pair = np.maximum(0, np.asarray(flow_csr[ru, rv]).ravel()).astype(np.int64)
        pos_mask = f_pair > 0
        if np.any(pos_mask):
            p_u = ru[pos_mask].tolist()
            p_v = rv[pos_mask].tolist()
            p_c = rc[pos_mask].tolist()
            p_e = re[pos_mask].tolist()
            p_t = rt[pos_mask].tolist()
            p_f = f_pair[pos_mask].tolist()

            rem_by_pair: dict[tuple[int, int], int] = {}
            for u_te, v_te, fl_tot in zip(p_u, p_v, p_f):
                key = (u_te, v_te)
                if key not in rem_by_pair:
                    rem_by_pair[key] = fl_tot
            for u_te, v_te, cap_e, pe, dep_t in zip(p_u, p_v, p_c, p_e, p_t):
                key = (u_te, v_te)
                rem = rem_by_pair.get(key, 0)
                if rem <= 0:
                    continue
                take = cap_e if rem >= cap_e else rem
                rem_by_pair[key] = rem - take
                if take > 0:
                    road_schedule.append((int(pe), int(dep_t), float(take) * inv_fs))

    hold_by_t: dict[int, int] = defaultdict(int)
    hold_idx = np.flatnonzero(m_hold)
    if len(hold_idx) > 0:
        hu = uni.hold_u[hold_idx]
        hv = uni.hold_v[hold_idx]
        ht = uni.hold_t_next[hold_idx]
        hf = np.maximum(0, np.asarray(flow_csr[hu, hv]).ravel()).astype(np.int64)
        for idx in np.flatnonzero(hf > 0):
            hold_by_t[int(ht[idx])] += int(hf[idx])
    node_holdover_peak_veh = (max(hold_by_t.values()) * inv_fs) if hold_by_t else 0.0

    origin_staging_by_t: dict[int, int] = defaultdict(int)
    rel_idx = np.flatnonzero(m_rel)
    if len(rel_idx) > 0:
        relu = uni.rel_u[rel_idx]
        relv = uni.rel_v[rel_idx]
        relt = uni.rel_t[rel_idx]
        relf = np.maximum(0, np.asarray(flow_csr[relu, relv]).ravel()).astype(np.int64)
        tot_served_by_t_gt: dict[int, int] = defaultdict(int)
        for idx in np.flatnonzero(relf > 0):
            t_dep = int(relt[idx])
            if t_dep > 0:
                tot_served_by_t_gt[t_dep] += int(relf[idx])
        if tot_served_by_t_gt:
            max_t_rel = max(tot_served_by_t_gt.keys())
            running = 0
            for t in range(max_t_rel, 0, -1):
                running += tot_served_by_t_gt.get(t, 0)
                origin_staging_by_t[t - 1] = running
    origin_staging_peak_veh = (max(origin_staging_by_t.values()) * inv_fs) if origin_staging_by_t else 0.0

    tolls_out: dict[int, list[tuple[int, float]]] = {}
    for o in uni.origs_list:
        base = int(uni.node_base[o])
        hi = min(int(uni.lat_hi[o]), int(net.v_low_step[o]) - 1)
        if base >= 0 and hi >= 0:
            tolls_out[int(o)] = [(t, float(1.0 - sol.pi_used[base + t])) for t in range(hi + 1)]

    return road_schedule, round(node_holdover_peak_veh, 3), round(origin_staging_peak_veh, 3), tolls_out


def replay_ue_vs_cd_emmp_staging(
    net: IntervalDynamicNetwork,
    road_schedule: Sequence[tuple[int, int, float]],
    b_real_step: np.ndarray,
    v_real_step: np.ndarray,
    *,
    storage_mult_per_step: float = 1.5,
    expected_so_arrived_veh: float | None = None,
) -> dict[str, Any]:
    """Compare unpriced myopic UE loading against CD-EMMP shadow-priced staged dispatch.

    Both policies execute on the IDENTICAL finite-storage capacity-enforced link-queue
    simulator under blocking realization `(b_real_step, v_real_step)`.
    """
    t0 = time.perf_counter()
    N = net.n_nodes
    E = net.n_edges
    T_steps = net.T_steps
    sh_set = net.sh_set
    inv_fs = 1.0 / float(net.flow_scale)

    tail_l = net.tail.tolist()
    head_l = net.head.tolist()
    d_l = net.d_step.tolist()
    b_l = b_real_step.tolist()
    v_l = v_real_step.tolist()
    cap_per_step = [float(c) * inv_fs for c in net.cap_int.tolist()]

    inc_adj: list[list[int]] = [[] for _ in range(N)]
    for e in range(E):
        if cap_per_step[e] > 0.0:
            inc_adj[head_l[e]].append(e)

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
        for e in inc_adj[v]:
            u = tail_l[e]
            nd = d + max(1.0, float(d_l[e]))
            if nd < dist[u]:
                dist[u] = nd
                nxt_e[u] = e
                heapq.heappush(pq, (nd, u))

    # 1. Unpriced myopic UE replay: 100% demand enters static shortest path at t = 0
    ue_q = [0.0] * E
    ue_in_transit: dict[tuple[int, int], float] = defaultdict(float)
    ue_unroutable = 0.0
    for o, dem_u in net.orig_dem_int.items():
        oi = int(o)
        veh = float(dem_u) * inv_fs
        if veh <= 0.0 or oi in sh_set:
            continue
        if nxt_e[oi] >= 0 and v_l[oi] > 0:
            ue_q[nxt_e[oi]] += veh
        else:
            ue_unroutable += veh

    ue_peak_q = 0.0
    ue_spillback_steps = 0
    ue_peak_overflow = 0.0
    ue_delay_veh_steps = 0.0
    ue_arrived = 0.0
    ue_entrapped = 0.0

    for t in range(T_steps):
        for u in range(N):
            arr_u = ue_in_transit.pop((u, t), 0.0)
            if arr_u <= 0.0:
                continue
            if t >= v_l[u]:
                ue_entrapped += arr_u
                continue
            if u in sh_set:
                ue_arrived += arr_u
            elif nxt_e[u] >= 0:
                ue_q[nxt_e[u]] += arr_u
            else:
                ue_entrapped += arr_u

        step_q = 0.0
        for e in range(E):
            qe = ue_q[e]
            if qe <= 1.0e-12:
                continue
            if t >= b_l[e] or t >= v_l[tail_l[e]]:
                ue_entrapped += qe
                ue_q[e] = 0.0
                continue
            stor = cap_per_step[e] * storage_mult_per_step
            if qe > stor + 1.0e-9:
                ue_spillback_steps += 1
                ov = qe - stor
                if ov > ue_peak_overflow:
                    ue_peak_overflow = ov
            send = min(qe, cap_per_step[e])
            rem = qe - send
            ue_q[e] = rem
            step_q += rem
            ue_delay_veh_steps += rem
            t_arr = t + max(1, d_l[e])
            if t_arr < T_steps:
                ue_in_transit[(head_l[e], t_arr)] += send
        if step_q > ue_peak_q:
            ue_peak_q = step_q

    ue_remaining_in_q = sum(ue_q) + sum(ue_in_transit.values())
    tot_dem_veh = float(net.total_demand_units) * inv_fs
    ue_unserved = max(0.0, tot_dem_veh - ue_arrived)

    # 2. CD-EMMP Shadow-Priced Staged Dispatch replay on IDENTICAL link-queue physics
    so_sched_by_t: dict[int, list[tuple[int, float]]] = defaultdict(list)
    for phys_e, dep_t, fl_veh in road_schedule:
        so_sched_by_t[int(dep_t)].append((int(phys_e), float(fl_veh)))

    so_q = [0.0] * E
    so_peak_q = 0.0
    so_spillback_steps = 0
    so_peak_overflow = 0.0
    so_delay_veh_steps = 0.0
    so_entrapped = 0.0
    so_arrived_replay = 0.0
    so_active_edges: set[int] = set()

    for t in range(T_steps):
        for phys_e, fl_veh in so_sched_by_t.get(t, ()):
            so_q[phys_e] += fl_veh
            so_active_edges.add(phys_e)
        step_q = 0.0
        next_active: set[int] = set()
        for phys_e in so_active_edges:
            qe = so_q[phys_e]
            if qe <= 1.0e-12:
                so_q[phys_e] = 0.0
                continue
            if t >= b_l[phys_e] or t >= v_l[tail_l[phys_e]] or (t + d_l[phys_e]) >= v_l[head_l[phys_e]]:
                so_entrapped += qe
                so_q[phys_e] = 0.0
                continue
            stor = cap_per_step[phys_e] * storage_mult_per_step
            if qe > stor + 1.0e-9:
                so_spillback_steps += 1
                ov = qe - stor
                if ov > so_peak_overflow:
                    so_peak_overflow = ov
            send = min(qe, cap_per_step[phys_e] + 1.0e-12)
            rem = max(0.0, qe - send)
            so_q[phys_e] = rem
            if rem > 1.0e-12:
                next_active.add(phys_e)
                step_q += rem
                so_delay_veh_steps += rem
            if head_l[phys_e] in sh_set and (t + d_l[phys_e]) < T_steps:
                so_arrived_replay += send
        so_active_edges = next_active
        if step_q > so_peak_q:
            so_peak_q = step_q

    so_arrived = float(expected_so_arrived_veh) if expected_so_arrived_veh is not None else so_arrived_replay
    so_unserved = max(0.0, tot_dem_veh - so_arrived)
    spill_red_pct = (
        100.0 * (ue_spillback_steps - so_spillback_steps) / float(ue_spillback_steps)
        if ue_spillback_steps > 0
        else 0.0
    )

    return {
        "total_demand_veh": round(tot_dem_veh, 2),
        "ue_arrived_veh": round(ue_arrived, 2),
        "ue_unserved_veh": round(ue_unserved, 2),
        "ue_entrapped_veh": round(ue_entrapped, 2),
        "ue_unroutable_veh": round(ue_unroutable, 2),
        "ue_remaining_in_network_veh": round(ue_remaining_in_q, 2),
        "ue_peak_link_queue_veh": round(ue_peak_q, 2),
        "ue_peak_overflow_veh": round(ue_peak_overflow, 2),
        "ue_spillback_edge_steps": int(ue_spillback_steps),
        "ue_queue_delay_veh_h": round(ue_delay_veh_steps * net.dt_s / 3600.0, 2),
        "so_arrived_veh": round(so_arrived, 2),
        "so_arrived_replay_veh": round(so_arrived_replay, 2),
        "so_unserved_veh": round(so_unserved, 2),
        "so_entrapped_veh": round(so_entrapped, 4),
        "so_peak_link_queue_veh": round(so_peak_q, 4),
        "so_peak_overflow_veh": round(so_peak_overflow, 4),
        "so_spillback_edge_steps": int(so_spillback_steps),
        "so_queue_delay_veh_h": round(so_delay_veh_steps * net.dt_s / 3600.0, 4),
        "ue_vs_so_spillback_reduction_pct": round(spill_red_pct, 2),
        "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


# ---------------------------------------------------------------------------
# 4. Main CD-EMMP Interval-Robust Primal-Dual Solver
# ---------------------------------------------------------------------------

def solve_cd_emmp(
    net: IntervalDynamicNetwork,
    *,
    dual_mode: str = "mid",
    label: str = "cd_emmp",
    build_certificate: bool = True,
    run_replay: bool = True,
    force_solve_high: bool = False,
    top_k_corridors: int = 15,
    storage_mult_per_step: float = 1.5,
) -> CDEMMPResult:
    """Solve Certified Dynamic Escape-Margin Min-Cut Pricing (CD-EMMP) on `net`."""
    t_start = time.perf_counter()
    inv_fs = 1.0 / float(net.flow_scale)
    tot_dem_u = net.total_demand_units
    tot_dem_veh = float(tot_dem_u) * inv_fs

    uni = _build_canonical_universe(net)
    t_build = time.perf_counter()

    if uni is None:
        in_s_min = np.asarray([True, False], dtype=bool)
        in_t_min = np.asarray([False, True], dtype=bool)
        in_s_max = np.asarray([True, False], dtype=bool)
        pi_arr = np.asarray([1.0, 0.0], dtype=np.float64)
        sol_empty = CDEMMPRealizationSolution(
            flow_units=0,
            cut_cap_min_units=0,
            cut_cap_max_units=0,
            dual_obj_value=0.0,
            in_s_min=in_s_min,
            in_t_min=in_t_min,
            in_s_max=in_s_max,
            pi_min=pi_arr,
            pi_max=pi_arr,
            pi_mid=pi_arr,
            pi_used=pi_arr,
            arcs_u=np.zeros(0, dtype=np.int32),
            arcs_v=np.zeros(0, dtype=np.int32),
            arcs_cap=np.zeros(0, dtype=np.int64),
            arcs_flow=np.zeros(0, dtype=np.int64),
            arc_prices=np.zeros(0, dtype=np.float64),
            flow_csr=None,
            n_te_nodes=2,
            n_te_arcs=0,
            src_id=0,
            snk_id=1,
            solve_ms=0.0,
            dual_ms=0.0,
        )
        cert = _build_cd_emmp_certificate(
            net, label, sol_empty, sol_empty,
            dual_mode=dual_mode,
            dual_gap_ub_units=0.0,
            primal_dual_flow_gap_ub_units=0.0,
            top_corridors=[],
            n_strict_cf=0,
            n_series_cut=0,
        ) if build_certificate else None
        ue_so = (
            replay_ue_vs_cd_emmp_staging(
                net, [], net.b_low_step, net.v_low_step,
                storage_mult_per_step=storage_mult_per_step, expected_so_arrived_veh=0.0,
            )
            if run_replay
            else None
        )
        return CDEMMPResult(
            label=label,
            dual_mode=dual_mode,
            total_demand_units=tot_dem_u,
            total_demand_veh=round(tot_dem_veh, 2),
            flow_low_units=0,
            flow_high_units=0,
            flow_low_veh=0.0,
            flow_high_veh=0.0,
            uncertainty_gap_units=0,
            uncertainty_gap_veh=0.0,
            dual_gap_ub_units=0.0,
            dual_gap_ub_veh=0.0,
            dual_gap_ub_min_cut_units=0.0,
            dual_gap_ub_max_cut_units=0.0,
            primal_dual_flow_gap_ub_units=0.0,
            zero_gap_short_circuited=True,
            worst_case_unserved_ub_units=tot_dem_u,
            worst_case_unserved_ub_veh=round(tot_dem_veh, 2),
            n_te_nodes=2,
            n_te_arcs_low=0,
            n_te_arcs_high=0,
            n_strict_contraflow_arcs=0,
            n_series_coupled_arcs=0,
            corridor_attributions=[],
            origin_departure_tolls={},
            road_schedule_low=[],
            node_holdover_peak_veh=0.0,
            origin_staging_peak_veh=0.0,
            ue_vs_so_low=ue_so,
            certificate=cert,
            sol_low=sol_empty,
            sol_high=sol_empty,
            timings_ms={"build_ms": round((t_build - t_start) * 1000.0, 3), "total_ms": round((time.perf_counter() - t_start) * 1000.0, 3)},
        )

    # 1. Solve conservative worst-case N(b_low, v_low) on canonical V_max
    m_road_lo, m_hold_lo, m_sh_lo, m_rel_lo = _realization_masks(net, uni, net.b_low_step, net.v_low_step)
    mat_low = _assemble_csr_for_masks(uni, m_road_lo, m_hold_lo, m_sh_lo, m_rel_lo)
    sol_low = _solve_primal_dual_on_csr(
        mat_low, uni.src_id, uni.snk_id, len(uni.origs_list), len(net.sh_set), dual_mode=dual_mode
    )
    t_low_done = time.perf_counter()

    # 2. Evaluate weak-duality uncertainty gap upper bound across A_delta = A(b_high) \ A(b_low)
    m_road_hi, m_hold_hi, m_sh_hi, m_rel_hi = _realization_masks(net, uni, net.b_high_step, net.v_high_step)
    d_road = m_road_hi & (~m_road_lo)
    d_hold = m_hold_hi & (~m_hold_lo)
    d_sh = m_sh_hi & (~m_sh_lo)
    d_rel = m_rel_hi & (~m_rel_lo)

    def _eval_delta_ub(pi_vec: np.ndarray) -> tuple[float, np.ndarray]:
        road_contrib = np.zeros(0, dtype=np.float64)
        tot = 0.0
        if np.any(d_road):
            ru = uni.road_u[d_road]
            rv = uni.road_v[d_road]
            rk = uni.road_cap[d_road].astype(np.float64)
            y_d = np.maximum(0.0, pi_vec[ru] - pi_vec[rv])
            road_contrib = rk * y_d
            tot += float(np.sum(road_contrib))
        if np.any(d_hold):
            y_h = np.maximum(0.0, pi_vec[uni.hold_u[d_hold]] - pi_vec[uni.hold_v[d_hold]])
            tot += float(uni.inf_cap) * float(np.sum(y_h))
        if np.any(d_sh):
            y_s = np.maximum(0.0, pi_vec[uni.sh_u[d_sh]] - pi_vec[uni.snk_id])
            tot += float(uni.inf_cap) * float(np.sum(y_s))
        if np.any(d_rel):
            y_r = np.maximum(0.0, pi_vec[uni.rel_u[d_rel]] - pi_vec[uni.rel_v[d_rel]])
            tot += float(np.sum(uni.rel_cap[d_rel].astype(np.float64) * y_r))
        return tot, road_contrib

    dual_gap_ub_used, _road_delta_used = _eval_delta_ub(sol_low.pi_used)
    dual_gap_ub_min, road_delta_min = _eval_delta_ub(sol_low.pi_min)
    dual_gap_ub_max, road_delta_max = _eval_delta_ub(sol_low.pi_max)

    # Tightest valid extremal-lattice dual upper bound: min(Delta_dual(pi_min), Delta_dual(pi_max))
    # Choosing S_max eliminates dead-end burned-pocket holdover inflation while preserving weak duality.
    if dual_gap_ub_max <= dual_gap_ub_min:
        pi_gap_best = sol_low.pi_max
        dual_gap_ub_best = dual_gap_ub_max
        road_delta_contrib_best = road_delta_max
    else:
        pi_gap_best = sol_low.pi_min
        dual_gap_ub_best = dual_gap_ub_min
        road_delta_contrib_best = road_delta_min

    # 3. Zero-Gap Corollary short-circuit or optimistic N(b_high, v_high) solve
    zero_gap_certified = (dual_gap_ub_best <= 1.0e-12) or (dual_gap_ub_used <= 1.0e-12)
    short_circuited = bool(zero_gap_certified and not force_solve_high)

    if short_circuited:
        sol_high: CDEMMPRealizationSolution | None = None
        flow_high_units = sol_low.flow_units
        n_te_arcs_high = sol_low.n_te_arcs
        primal_dual_flow_gap_ub = 0.0
        road_delta_flow_contrib = np.zeros(len(road_delta_contrib_best), dtype=np.float64)
    else:
        mat_high = _assemble_csr_for_masks(uni, m_road_hi, m_hold_hi, m_sh_hi, m_rel_hi)
        sol_high = _solve_primal_dual_on_csr(
            mat_high, uni.src_id, uni.snk_id, len(uni.origs_list), len(net.sh_set), dual_mode=dual_mode
        )
        flow_high_units = sol_high.flow_units
        n_te_arcs_high = sol_high.n_te_arcs

        primal_dual_flow_gap_ub = 0.0
        road_delta_flow_contrib = np.zeros(len(road_delta_contrib_best), dtype=np.float64)
        f_hi_csr = sol_high.flow_csr
        if f_hi_csr is not None:
            if np.any(d_road):
                ru = uni.road_u[d_road]
                rv = uni.road_v[d_road]
                rk = uni.road_cap[d_road].astype(np.int64)
                y_d = np.maximum(0.0, pi_gap_best[ru] - pi_gap_best[rv])
                f_hi_pair = np.maximum(0, np.asarray(f_hi_csr[ru, rv]).ravel()).astype(np.int64)
                c_lo_pair = np.asarray(mat_low[ru, rv]).ravel().astype(np.int64)
                excess_pair = np.maximum(0, f_hi_pair - c_lo_pair)
                rem_ex: dict[tuple[int, int], int] = {}
                for u_te, v_te, ex in zip(ru.tolist(), rv.tolist(), excess_pair.tolist()):
                    key = (u_te, v_te)
                    if key not in rem_ex:
                        rem_ex[key] = ex
                alloc = np.zeros(len(ru), dtype=np.float64)
                for idx_r, (u_te, v_te, cap_r) in enumerate(zip(ru.tolist(), rv.tolist(), rk.tolist())):
                    key = (u_te, v_te)
                    ex = rem_ex.get(key, 0)
                    if ex > 0:
                        tk = cap_r if ex >= cap_r else ex
                        rem_ex[key] = ex - tk
                        alloc[idx_r] = float(tk)
                road_delta_flow_contrib = alloc * y_d
                primal_dual_flow_gap_ub += float(np.sum(road_delta_flow_contrib))
            if np.any(d_hold):
                hu = uni.hold_u[d_hold]
                hv = uni.hold_v[d_hold]
                y_h = np.maximum(0.0, pi_gap_best[hu] - pi_gap_best[hv])
                fh = np.maximum(0, np.asarray(f_hi_csr[hu, hv]).ravel()).astype(np.float64)
                primal_dual_flow_gap_ub += float(np.sum(fh * y_h))
            if np.any(d_sh):
                su = uni.sh_u[d_sh]
                sv = np.full(len(su), uni.snk_id, dtype=np.int32)
                y_s = np.maximum(0.0, pi_gap_best[su] - pi_gap_best[uni.snk_id])
                fs_arr = np.maximum(0, np.asarray(f_hi_csr[su, sv]).ravel()).astype(np.float64)
                primal_dual_flow_gap_ub += float(np.sum(fs_arr * y_s))
            if np.any(d_rel):
                rlu = uni.rel_u[d_rel]
                rlv = uni.rel_v[d_rel]
                y_r = np.maximum(0.0, pi_gap_best[rlu] - pi_gap_best[rlv])
                fr_arr = np.maximum(0, np.asarray(f_hi_csr[rlu, rlv]).ravel()).astype(np.float64)
                primal_dual_flow_gap_ub += float(np.sum(fr_arr * y_r))

    t_high_done = time.perf_counter()

    # 4. Per-corridor shadow-price attribution
    edge_cut_price_u: dict[int, float] = defaultdict(float)
    edge_strict_cf: dict[int, int] = defaultdict(int)
    edge_series_cut: dict[int, int] = defaultdict(int)
    edge_dual_gap_u: dict[int, float] = defaultdict(float)
    edge_flow_gap_u: dict[int, float] = defaultdict(float)

    if np.any(m_road_lo):
        ru_lo = uni.road_u[m_road_lo]
        rv_lo = uni.road_v[m_road_lo]
        rk_lo = uni.road_cap[m_road_lo].astype(np.float64)
        re_lo = uni.road_e[m_road_lo]
        y_lo_mid = np.maximum(0.0, sol_low.pi_mid[ru_lo] - sol_low.pi_mid[rv_lo])
        y_lo_used = np.maximum(0.0, sol_low.pi_used[ru_lo] - sol_low.pi_used[rv_lo])
        for idx_c in np.flatnonzero((y_lo_used > 1.0e-9) | (y_lo_mid > 1.0e-9)):
            pe = int(re_lo[idx_c])
            edge_cut_price_u[pe] += float(rk_lo[idx_c] * y_lo_used[idx_c])
            ym = float(y_lo_mid[idx_c])
            if ym > 0.75:
                edge_strict_cf[pe] += 1
            elif ym > 0.25:
                edge_series_cut[pe] += 1

    if np.any(d_road):
        re_d = uni.road_e[d_road]
        for idx_d in np.flatnonzero((road_delta_contrib_best > 1.0e-9) | (road_delta_flow_contrib > 1.0e-9)):
            pe = int(re_d[idx_d])
            edge_dual_gap_u[pe] += float(road_delta_contrib_best[idx_d])
            edge_flow_gap_u[pe] += float(road_delta_flow_contrib[idx_d])

    y_all_mid = np.maximum(0.0, sol_low.pi_mid[sol_low.arcs_u] - sol_low.pi_mid[sol_low.arcs_v])
    n_strict_cf = int(np.sum(y_all_mid > 0.75))
    n_series_cut = int(np.sum((y_all_mid > 0.25) & (y_all_mid <= 0.75)))

    all_flagged_edges = set(edge_cut_price_u.keys()) | set(edge_dual_gap_u.keys()) | set(edge_flow_gap_u.keys())
    corridor_rows: list[dict[str, Any]] = []
    for pe in all_flagged_edges:
        t_lo_s = int(net.edge_t_low_s[pe]) if net.edge_t_low_s is not None else int(net.b_low_step[pe] * net.dt_s)
        t_hi_s = int(net.edge_t_high_s[pe]) if net.edge_t_high_s is not None else int(net.b_high_step[pe] * net.dt_s)
        row: dict[str, Any] = {
            "edge_id": int(pe),
            "tail": int(net.tail[pe]),
            "head": int(net.head[pe]),
            "name": net.edge_names[pe] if (net.edge_names is not None and pe < len(net.edge_names)) else f"e{pe}",
            "cut_shadow_value_veh": round(edge_cut_price_u.get(pe, 0.0) * inv_fs, 2),
            "dual_gap_ub_veh": round(edge_dual_gap_u.get(pe, 0.0) * inv_fs, 2),
            "flow_weighted_gap_veh": round(edge_flow_gap_u.get(pe, 0.0) * inv_fs, 2),
            "strict_contraflow_arc_steps": int(edge_strict_cf.get(pe, 0)),
            "series_coupled_arc_steps": int(edge_series_cut.get(pe, 0)),
            "t_low_s": t_lo_s,
            "t_high_s": t_hi_s,
            "cap_veh_per_step": round(float(net.cap_int[pe]) * inv_fs, 2),
        }
        if net.orig_ref_edges is not None and pe < len(net.orig_ref_edges):
            row["orig_ref_edges"] = list(net.orig_ref_edges[pe])
        corridor_rows.append(row)

    corridor_rows.sort(
        key=lambda r: (
            -r["dual_gap_ub_veh"],
            -r["flow_weighted_gap_veh"],
            -r["cut_shadow_value_veh"],
            r["edge_id"],
        )
    )
    top_corridors = corridor_rows[: max(1, int(top_k_corridors))]

    # 5. Extract shadow-priced staged schedule & run identical-physics UE vs SO replay
    road_sched, node_hold_peak, orig_stage_peak, orig_tolls = _extract_road_schedule_and_staging(
        net, uni, m_road_lo, m_hold_lo, m_rel_lo, sol_low
    )
    ue_so_low = (
        replay_ue_vs_cd_emmp_staging(
            net,
            road_sched,
            net.b_low_step,
            net.v_low_step,
            storage_mult_per_step=storage_mult_per_step,
            expected_so_arrived_veh=float(sol_low.flow_units) * inv_fs,
        )
        if run_replay
        else None
    )
    t_replay_done = time.perf_counter()

    # 6. Build standalone stdlib-verifiable certificate (including serialized A_delta for independent gap verification)
    unc_gap_u = int(flow_high_units - sol_low.flow_units)
    worst_unserved_u = max(0, tot_dem_u - sol_low.flow_units)

    delta_arcs_cert: list[list[int]] = []
    if build_certificate:
        d_u_parts: list[np.ndarray] = []
        d_v_parts: list[np.ndarray] = []
        d_k_parts: list[np.ndarray] = []
        if np.any(d_road):
            d_u_parts.append(uni.road_u[d_road])
            d_v_parts.append(uni.road_v[d_road])
            d_k_parts.append(uni.road_cap[d_road])
        if np.any(d_hold):
            d_u_parts.append(uni.hold_u[d_hold])
            d_v_parts.append(uni.hold_v[d_hold])
            d_k_parts.append(np.full(int(np.sum(d_hold)), uni.inf_cap, dtype=np.int64))
        if np.any(d_sh):
            d_u_parts.append(uni.sh_u[d_sh])
            d_v_parts.append(np.full(int(np.sum(d_sh)), uni.snk_id, dtype=np.int32))
            d_k_parts.append(np.full(int(np.sum(d_sh)), uni.inf_cap, dtype=np.int64))
        if np.any(d_rel):
            d_u_parts.append(uni.rel_u[d_rel])
            d_v_parts.append(uni.rel_v[d_rel])
            d_k_parts.append(uni.rel_cap[d_rel])
        if d_u_parts:
            delta_arcs_cert = np.column_stack(
                (
                    np.concatenate(d_u_parts).astype(np.int64, copy=False),
                    np.concatenate(d_v_parts).astype(np.int64, copy=False),
                    np.concatenate(d_k_parts).astype(np.int64, copy=False),
                )
            ).tolist()

    cert = (
        _build_cd_emmp_certificate(
            net,
            label,
            sol_low,
            sol_high,
            dual_mode=dual_mode,
            dual_gap_ub_units=dual_gap_ub_best,
            primal_dual_flow_gap_ub_units=primal_dual_flow_gap_ub,
            top_corridors=top_corridors[:10],
            n_strict_cf=n_strict_cf,
            n_series_cut=n_series_cut,
            delta_arcs=delta_arcs_cert,
            uni=uni,
        )
        if build_certificate
        else None
    )
    t_end = time.perf_counter()

    return CDEMMPResult(
        label=label,
        dual_mode=dual_mode,
        total_demand_units=tot_dem_u,
        total_demand_veh=round(tot_dem_veh, 2),
        flow_low_units=int(sol_low.flow_units),
        flow_high_units=int(flow_high_units),
        flow_low_veh=round(float(sol_low.flow_units) * inv_fs, 2),
        flow_high_veh=round(float(flow_high_units) * inv_fs, 2),
        uncertainty_gap_units=unc_gap_u,
        uncertainty_gap_veh=round(float(unc_gap_u) * inv_fs, 2),
        dual_gap_ub_units=round(dual_gap_ub_best, 6),
        dual_gap_ub_veh=round(dual_gap_ub_best * inv_fs, 2),
        dual_gap_ub_min_cut_units=round(dual_gap_ub_min, 6),
        dual_gap_ub_max_cut_units=round(dual_gap_ub_max, 6),
        primal_dual_flow_gap_ub_units=round(primal_dual_flow_gap_ub, 6),
        zero_gap_short_circuited=short_circuited,
        worst_case_unserved_ub_units=worst_unserved_u,
        worst_case_unserved_ub_veh=round(float(worst_unserved_u) * inv_fs, 2),
        n_te_nodes=int(uni.n_te_nodes),
        n_te_arcs_low=int(sol_low.n_te_arcs),
        n_te_arcs_high=int(n_te_arcs_high),
        n_strict_contraflow_arcs=n_strict_cf,
        n_series_coupled_arcs=n_series_cut,
        corridor_attributions=top_corridors,
        origin_departure_tolls=orig_tolls,
        road_schedule_low=road_sched,
        node_holdover_peak_veh=node_hold_peak,
        origin_staging_peak_veh=orig_stage_peak,
        ue_vs_so_low=ue_so_low,
        certificate=cert,
        sol_low=sol_low,
        sol_high=sol_high,
        timings_ms={
            "build_ms": round((t_build - t_start) * 1000.0, 3),
            "solve_low_ms": round((t_low_done - t_build) * 1000.0, 3),
            "solve_high_ms": round((t_high_done - t_low_done) * 1000.0, 3),
            "replay_ms": round((t_replay_done - t_high_done) * 1000.0, 3),
            "cert_ms": round((t_end - t_replay_done) * 1000.0, 3),
            "total_ms": round((t_end - t_start) * 1000.0, 3),
            "dinic_low_ms": round(sol_low.solve_ms, 3),
            "dual_bfs_low_ms": round(sol_low.dual_ms, 3),
        },
    )


def solve_single_realization_flow(
    net: IntervalDynamicNetwork,
    b_step: np.ndarray,
    v_step: np.ndarray,
    *,
    dual_mode: str = "mid",
) -> int:
    """Solve exact integer max-flow for an arbitrary realization `(b_step, v_step) in [b_low, b_high]`."""
    uni = _build_canonical_universe(net)
    if uni is None:
        return 0
    m_road, m_hold, m_sh, m_rel = _realization_masks(net, uni, b_step, v_step)
    mat = _assemble_csr_for_masks(uni, m_road, m_hold, m_sh, m_rel)
    sol = _solve_primal_dual_on_csr(
        mat, uni.src_id, uni.snk_id, len(uni.origs_list), len(net.sh_set), dual_mode=dual_mode
    )
    return int(sol.flow_units)


def _build_cd_emmp_certificate(
    net: IntervalDynamicNetwork,
    label: str,
    sol_low: CDEMMPRealizationSolution,
    sol_high: CDEMMPRealizationSolution | None,
    *,
    dual_mode: str,
    dual_gap_ub_units: float,
    primal_dual_flow_gap_ub_units: float,
    top_corridors: list[dict[str, Any]],
    n_strict_cf: int,
    n_series_cut: int,
    delta_arcs: list[list[int]] | None = None,
    uni: _CanonicalTEUniverse | None = None,
) -> dict[str, Any]:
    """Emit standalone JSON certificate conforming 100% to `verify_cd_emmp_certificate`."""
    n_nodes = int(sol_low.n_te_nodes)
    src_id = int(sol_low.src_id)
    snk_id = int(sol_low.snk_id)

    iv_check: list[dict[str, int]] = []
    E = net.n_edges
    if net.edge_t_low_s is not None and net.edge_t_high_s is not None:
        t_lo_l = net.edge_t_low_s.tolist()
        t_hi_l = net.edge_t_high_s.tolist()
    else:
        t_lo_l = (net.b_low_step.astype(np.int64) * net.dt_s).tolist()
        t_hi_l = (net.b_high_step.astype(np.int64) * net.dt_s).tolist()
    for e in range(E):
        iv_check.append({"edge_id": int(e), "t_low_s": int(t_lo_l[e]), "t_high_s": int(t_hi_l[e])})

    flow_low_u = int(sol_low.flow_units)
    flow_high_u = int(sol_high.flow_units) if sol_high is not None else flow_low_u
    tot_dem_u = int(net.total_demand_units)

    if len(sol_low.arcs_u) > 0:
        arcs_list = np.column_stack(
            (
                sol_low.arcs_u.astype(np.int64, copy=False),
                sol_low.arcs_v.astype(np.int64, copy=False),
                sol_low.arcs_cap,
                sol_low.arcs_flow,
            )
        ).tolist()
    else:
        arcs_list = []

    cert_emb = net.embedding_check
    if net.embedding_check is not None and uni is not None:
        cert_emb = dict(net.embedding_check)
        cert_emb["te_node_spatial"] = uni.te_node_phys.tolist()
        cert_emb["te_node_time"] = uni.te_node_time.tolist()
        cert_emb["origin_hub_nodes"] = list(range(uni.hub_base, uni.hub_base + len(uni.origs_list)))
        cert_emb["origin_hub_spatial"] = {
            str(uni.hub_base + i): int(o) for i, o in enumerate(uni.origs_list)
        }
        full_sh = sorted(int(s) for s in net.sh_set if uni.full_sh_mask[s])
        part_sh = sorted(int(s) for s in net.sh_set if not uni.full_sh_mask[s])
        cert_emb["full_horizon_shelters"] = full_sh
        cert_emb["partial_horizon_shelters"] = part_sh

    return {
        "cert_type": "cd_emmp_interval_pricing",
        "label": str(label),
        "n_nodes": n_nodes,
        "source": int(src_id),
        "sink": int(snk_id),
        "flow_value": flow_low_u,
        "cut_capacity": int(sol_low.cut_cap_min_units),
        "s_cut": np.nonzero(sol_low.in_s_min)[0].tolist(),
        "arcs": arcs_list,
        "dual_potentials": [float(x) for x in sol_low.pi_used.tolist()],
        "arc_shadow_prices": [float(x) for x in sol_low.arc_prices.tolist()],
        "dual_objective_value": float(sol_low.dual_obj_value),
        "interval_bounds_check": iv_check,
        "embedding_check": cert_emb,
        "spillback_bound": {
            "total_demand_units": tot_dem_u,
            "worst_case_unserved_upper_bound": max(0, tot_dem_u - flow_low_u),
        },
        "extremal_duality_check": {
            "dual_mode": dual_mode,
            "s_cut_max": np.nonzero(sol_low.in_s_max)[0].tolist(),
            "flow_low_units": flow_low_u,
            "flow_high_units": flow_high_u,
            "dual_gap_upper_bound_units": float(dual_gap_ub_units),
            "delta_arcs": delta_arcs if delta_arcs is not None else [],
        },
        "interval_duality_summary": {
            "dual_mode": dual_mode,
            "flow_low_units": flow_low_u,
            "flow_high_units": flow_high_u,
            "uncertainty_gap_units": int(flow_high_u - flow_low_u),
            "dual_gap_upper_bound_units": float(dual_gap_ub_units),
            "primal_dual_flow_gap_ub_units": float(primal_dual_flow_gap_ub_units),
            "n_strict_contraflow_arcs": int(n_strict_cf),
            "n_series_coupled_arcs": int(n_series_cut),
            "top_uncertainty_corridors": top_corridors,
        },
    }


# ---------------------------------------------------------------------------
# 5. Layer-3 Real-Fire & Cut-Preserving Compact Contraction Builders
# ---------------------------------------------------------------------------

def _asymmetric_interval_seconds(
    b_raw_s: int,
    H_use: int,
    dt_s: int,
    delta_early_s: int,
    delta_late_s: int,
) -> tuple[int, int]:
    """Map nominal blocking onset `b_raw_s` to asymmetric uncertainty `[T_low, T_high]`."""
    safe_s = H_use + dt_s
    if b_raw_s >= INF_TIME_DEFAULT:
        return safe_s, safe_s
    if b_raw_s <= 0:
        return 0, 0
    t_lo = max(0, b_raw_s - delta_early_s)
    t_hi = min(safe_s, b_raw_s + delta_late_s)
    if t_lo > safe_s:
        return safe_s, safe_s
    return t_lo, max(t_lo, t_hi)


def build_interval_network_from_dynamic_graph(
    g: Any,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    edge_cap_vps: Sequence[float] | None = None,
    dt_s: int = 60,
    H_flow_s: int = 7200,
    delta_early_s: int = 600,
    delta_late_s: int = 300,
    cap_scale: float = 1.0,
    flow_scale: int = DEFAULT_FLOW_SCALE,
    edge_t_bounds_s: tuple[Sequence[int], Sequence[int]] | None = None,
    vertex_t_bounds_s: tuple[Sequence[int], Sequence[int]] | None = None,
) -> IntervalDynamicNetwork:
    """Build `IntervalDynamicNetwork` from a Layer-3 `DynamicGraph` with asymmetric intervals."""
    from src.dynamic_router import edge_capacity_vps
    from src.model import INF_TIME

    N = int(g.n_nodes)
    E = int(g.n_edges)
    H_use = min(int(g.H), int(H_flow_s))
    T_steps = H_use // dt_s + 1
    sh_set = frozenset(int(s) for s in shelters if 0 <= int(s) < N)

    caps_raw = (
        np.asarray(edge_cap_vps, dtype=np.float64)
        if edge_cap_vps is not None
        else np.asarray([float(edge_capacity_vps(g, e)) for e in range(E)], dtype=np.float64)
    )
    tail = np.asarray(g.tail, dtype=np.int32)
    head = np.asarray(g.head, dtype=np.int32)
    D_arr = np.asarray(g.D, dtype=np.int32)
    d_step = np.where(D_arr > 0, (D_arr + dt_s - 1) // dt_s, 0).astype(np.int32)
    cap_int = np.maximum(1, np.rint(caps_raw * cap_scale * dt_s * flow_scale).astype(np.int32))

    b_low_step = np.full(E, T_steps, dtype=np.int32)
    b_high_step = np.full(E, T_steps, dtype=np.int32)
    edge_t_low = np.full(E, H_use + dt_s, dtype=np.int64)
    edge_t_high = np.full(E, H_use + dt_s, dtype=np.int64)

    for e in range(E):
        if edge_t_bounds_s is not None:
            t_lo = int(edge_t_bounds_s[0][e])
            t_hi = int(edge_t_bounds_s[1][e])
        else:
            b_raw = int(g.B[e][0][0]) if g.B[e] else INF_TIME
            t_lo, t_hi = _asymmetric_interval_seconds(b_raw, H_use, dt_s, delta_early_s, delta_late_s)
        edge_t_low[e] = t_lo
        edge_t_high[e] = t_hi
        b_low_step[e] = _discretize_block_s(t_lo, H_use, dt_s, T_steps)
        b_high_step[e] = _discretize_block_s(t_hi, H_use, dt_s, T_steps)

    v_low_step = np.full(N, T_steps, dtype=np.int32)
    v_high_step = np.full(N, T_steps, dtype=np.int32)
    for u in range(N):
        if vertex_t_bounds_s is not None:
            vt_lo = int(vertex_t_bounds_s[0][u])
            vt_hi = int(vertex_t_bounds_s[1][u])
        else:
            v_raw = int(g.VBlock[u][0][0]) if g.VBlock[u] else INF_TIME
            vt_lo, vt_hi = _asymmetric_interval_seconds(v_raw, H_use, dt_s, delta_early_s, delta_late_s)
        v_low_step[u] = _discretize_block_s(vt_lo, H_use, dt_s, T_steps)
        v_high_step[u] = _discretize_block_s(vt_hi, H_use, dt_s, T_steps)

    a_raw_step = np.full(E, -1, dtype=np.int32)
    has_any_edge_a = False
    for e in range(E):
        hv = int(head[e])
        if g.A[e]:
            has_any_edge_a = True
            if hv in sh_set:
                a_hi = min(int(g.A[e][-1][1]), H_use)
                if a_hi >= 0:
                    a_raw_step[e] = min(T_steps - 1, a_hi // dt_s)

    sh_a_raw_step: dict[int, int] = {}
    for s in sh_set:
        cands = [int(a_raw_step[e]) for e in g.inc[s] if int(a_raw_step[e]) >= 0]
        if g.AN.get(s):
            an_hi = min(int(g.AN[s][-1][1]), H_use)
            if an_hi >= 0:
                cands.append(min(T_steps - 1, an_hi // dt_s))
        if not cands and not has_any_edge_a:
            cands.append(T_steps - 1)
        if cands:
            sh_a_raw_step[s] = max(cands)

    orig_dem_int: dict[int, int] = {}
    for o, veh in origin_veh.items():
        oi = int(o)
        if float(veh) > 0.0 and 0 <= oi < N and oi not in sh_set:
            orig_dem_int[oi] = max(1, int(round(float(veh) * flow_scale)))

    edge_names = None
    if getattr(g, "edge_names", None) is not None:
        edge_names = tuple(
            (str(nm) if nm else f"e{idx}") for idx, nm in enumerate(g.edge_names)
        )

    return IntervalDynamicNetwork(
        n_nodes=N,
        tail=tail,
        head=head,
        d_step=d_step,
        b_low_step=b_low_step,
        b_high_step=b_high_step,
        v_low_step=v_low_step,
        v_high_step=v_high_step,
        a_raw_step=a_raw_step,
        cap_int=cap_int,
        sh_set=sh_set,
        sh_a_raw_step=sh_a_raw_step,
        orig_dem_int=orig_dem_int,
        T_steps=T_steps,
        dt_s=dt_s,
        flow_scale=flow_scale,
        edge_t_low_s=edge_t_low,
        edge_t_high_s=edge_t_high,
        edge_names=edge_names,
    )


def contract_interval_subnetwork_safe(
    ref_net: IntervalDynamicNetwork,
    active_ref_edges: set[int],
    protected_ref_nodes: set[int],
) -> tuple[IntervalDynamicNetwork, dict[int, int]]:
    """Unified Exact Cut-Preserving Pairwise Edge-Disjoint Contraction on `IntervalDynamicNetwork`."""
    sel = sorted(r for r in active_ref_edges if 0 <= r < ref_net.n_edges and int(ref_net.cap_int[r]) > 0)

    sub_out: dict[int, list[int]] = defaultdict(list)
    sub_in: dict[int, list[int]] = defaultdict(list)
    sub_nodes: set[int] = set()

    e_tail: list[int] = []
    e_head: list[int] = []
    e_d: list[int] = []
    e_b_lo: list[int] = []
    e_b_hi: list[int] = []
    e_a: list[int] = []
    e_cap: list[int] = []
    e_orig: list[tuple[int, ...]] = []
    e_alive: list[bool] = []
    e_name: list[str] = []

    ref_d_map: dict[int, int] = {}
    ref_b_lo_map: dict[int, int] = {}
    ref_cap_map: dict[int, int] = {}

    for r in sel:
        idx = len(e_tail)
        u = int(ref_net.tail[r])
        v = int(ref_net.head[r])
        dr = int(ref_net.d_step[r])
        blo = int(ref_net.b_low_step[r])
        bhi = int(ref_net.b_high_step[r])
        ar = int(ref_net.a_raw_step[r])
        cr = int(ref_net.cap_int[r])

        ref_d_map[r] = dr
        ref_b_lo_map[r] = blo
        ref_cap_map[r] = cr

        e_tail.append(u)
        e_head.append(v)
        e_d.append(dr)
        e_b_lo.append(blo)
        e_b_hi.append(bhi)
        e_a.append(ar)
        e_cap.append(cr)
        e_orig.append((r,))
        e_alive.append(True)
        nm = ref_net.edge_names[r] if (ref_net.edge_names is not None and r < len(ref_net.edge_names)) else f"e{r}"
        e_name.append(nm)

        sub_out[u].append(idx)
        sub_in[v].append(idx)
        sub_nodes.add(u)
        sub_nodes.add(v)

    prot = set(protected_ref_nodes) | set(ref_net.sh_set) | {
        int(o) for o, d in ref_net.orig_dem_int.items() if int(d) > 0
    }
    v_lo_arr = ref_net.v_low_step
    v_hi_arr = ref_net.v_high_step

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

        merged: list[tuple[int, int, int, int, int, int, int, tuple[int, ...], str]] = []
        ok_m = True
        used_outs: set[int] = set()
        vw_lo = int(v_lo_arr[w])
        vw_hi = int(v_hi_arr[w])

        for ein in ins:
            u = e_tail[ein]
            matches = [eo for eo in outs if e_head[eo] != u]
            if len(matches) != 1:
                ok_m = False
                break
            eo = matches[0]
            used_outs.add(eo)
            v = e_head[eo]
            d_in = e_d[ein]
            d_new = d_in + e_d[eo]
            b_lo_new = max(0, min(e_b_lo[ein], vw_lo - d_in, e_b_lo[eo] - d_in))
            b_hi_new = max(0, min(e_b_hi[ein], vw_hi - d_in, e_b_hi[eo] - d_in))
            cap_new = min(e_cap[ein], e_cap[eo])
            nm_new = e_name[ein] if e_cap[ein] <= e_cap[eo] else e_name[eo]
            merged.append((u, v, d_new, b_lo_new, b_hi_new, e_a[eo], cap_new, e_orig[ein] + e_orig[eo], nm_new))

        if not ok_m or len(used_outs) != len(outs):
            continue

        for ei in ins + outs:
            e_alive[ei] = False
        sub_out[w] = []
        sub_in[w] = []
        sub_nodes.discard(w)

        for u, v, d_new, b_lo_new, b_hi_new, a_new, cap_new, orig_new, nm_new in merged:
            idx = len(e_tail)
            e_tail.append(u)
            e_head.append(v)
            e_d.append(d_new)
            e_b_lo.append(b_lo_new)
            e_b_hi.append(b_hi_new)
            e_a.append(a_new)
            e_cap.append(cap_new)
            e_orig.append(orig_new)
            e_alive.append(True)
            e_name.append(nm_new)
            sub_out[u].append(idx)
            sub_in[v].append(idx)

        for nb in nbrs:
            if nb not in in_q and _can_contract(nb):
                q.append(nb)
                in_q.add(nb)

    alive = [i for i, al in enumerate(e_alive) if al]
    must_keep = {int(o) for o, d in ref_net.orig_dem_int.items() if int(d) > 0} | set(ref_net.sh_set)
    used_nodes = sorted({e_tail[i] for i in alive} | {e_head[i] for i in alive} | must_keep)
    if not used_nodes:
        used_nodes = [0]
    old_to_new = {u: idx for idx, u in enumerate(used_nodes)}
    n_sub = len(used_nodes)

    s_tail = np.asarray([old_to_new[e_tail[i]] for i in alive], dtype=np.int32)
    s_head = np.asarray([old_to_new[e_head[i]] for i in alive], dtype=np.int32)
    s_d = np.asarray([e_d[i] for i in alive], dtype=np.int32)
    s_b_lo = np.asarray([e_b_lo[i] for i in alive], dtype=np.int32)
    s_b_hi = np.asarray([e_b_hi[i] for i in alive], dtype=np.int32)
    s_a = np.asarray([e_a[i] for i in alive], dtype=np.int32)
    s_cap = np.asarray([e_cap[i] for i in alive], dtype=np.int32)
    s_v_lo = np.asarray([int(v_lo_arr[u]) for u in used_nodes], dtype=np.int32)
    s_v_hi = np.asarray([int(v_hi_arr[u]) for u in used_nodes], dtype=np.int32)
    s_orig = tuple(e_orig[i] for i in alive)
    s_names = tuple(e_name[i] for i in alive)

    sub_sh_set = frozenset(old_to_new[s] for s in ref_net.sh_set if s in old_to_new)
    sub_sh_a = {old_to_new[s]: int(lim) for s, lim in ref_net.sh_a_raw_step.items() if s in old_to_new}
    sub_orig_dem = {
        old_to_new[int(o)]: int(dem)
        for o, dem in ref_net.orig_dem_int.items()
        if int(dem) > 0 and int(o) in old_to_new
    }

    embedding_check = {
        "phys_edge_cap_int": {str(k): int(v) for k, v in ref_cap_map.items()},
        "phys_edge_d_step": {str(k): int(v) for k, v in ref_d_map.items()},
        "phys_edge_b_step": {str(k): int(v) for k, v in ref_b_lo_map.items()},
        "super_arcs": [
            {
                "u": int(s_tail[i]),
                "v": int(s_head[i]),
                "cap_int": int(s_cap[i]),
                "d_step": int(s_d[i]),
                "b_step": int(s_b_lo[i]),
                "orig_edges": [int(r) for r in s_orig[i]],
            }
            for i in range(len(s_orig))
        ],
    }

    sub_net = IntervalDynamicNetwork(
        n_nodes=n_sub,
        tail=s_tail,
        head=s_head,
        d_step=s_d,
        b_low_step=s_b_lo,
        b_high_step=s_b_hi,
        v_low_step=s_v_lo,
        v_high_step=s_v_hi,
        a_raw_step=s_a,
        cap_int=s_cap,
        sh_set=sub_sh_set,
        sh_a_raw_step=sub_sh_a,
        orig_dem_int=sub_orig_dem,
        T_steps=ref_net.T_steps,
        dt_s=ref_net.dt_s,
        flow_scale=ref_net.flow_scale,
        edge_t_low_s=(s_b_lo.astype(np.int64) * ref_net.dt_s),
        edge_t_high_s=(s_b_hi.astype(np.int64) * ref_net.dt_s),
        edge_names=s_names,
        orig_ref_edges=s_orig,
        embedding_check=embedding_check,
    )
    return sub_net, old_to_new


def build_compact_safe_interval_network(
    bundle: Any,
    origin_veh: Mapping[int, float],
    *,
    dt_s: int = 60,
    H_flow_s: int = 7200,
    delta_early_s: int = 600,
    delta_late_s: int = 300,
    cap_scale: float = 1.0,
    flow_scale: int = DEFAULT_FLOW_SCALE,
    ref_contraction: Any | None = None,
) -> tuple[IntervalDynamicNetwork, IntervalDynamicNetwork, dict[str, Any]]:
    """Build both lossless `G_deg2` reference and cut-preserving `G_compact_safe` interval networks."""
    from src.exp16_reachability_and_traffic_shift import contract_degree2_lossless

    skel = bundle.skel
    gd = skel.g_detail
    sh_det = list(skel.shelters_detail)
    sh_det_set = set(sh_det)
    origins_det = sorted(
        int(o)
        for o, d in origin_veh.items()
        if float(d) > 0.0 and 0 <= int(o) < gd.n_nodes and int(o) not in sh_det_set
    )

    active_det_edges: set[int] = set(skel.trunk_detail_edges)
    for o in origins_det:
        for _p_det, p_edges, _ff, _bcap in skel.origin_portal_links.get(o, ()):
            active_det_edges.update(p_edges)
    for sc in skel.shortcuts:
        active_det_edges.update(sc.orig_edges)

    if ref_contraction is None:
        ref_contraction = contract_degree2_lossless(gd, origins_det, sh_det)

    g_ref = ref_contraction.graph
    ref_caps = ref_contraction.edge_cap_vps.tolist()
    orig_ref_veh = {
        ref_contraction.old_to_new_node[o]: float(origin_veh[o])
        for o in origins_det
        if o in ref_contraction.old_to_new_node
    }
    sh_ref = [
        ref_contraction.old_to_new_node[s]
        for s in sh_det
        if s in ref_contraction.old_to_new_node
    ]

    det_to_ref_e: dict[int, int] = {}
    for re_id, det_seq in enumerate(ref_contraction.new_edge_orig_edges):
        for de in det_seq:
            det_to_ref_e[de] = re_id
    active_ref_edges = {det_to_ref_e[de] for de in active_det_edges if de in det_to_ref_e}

    ref_net = build_interval_network_from_dynamic_graph(
        g_ref,
        orig_ref_veh,
        sh_ref,
        edge_cap_vps=ref_caps,
        dt_s=dt_s,
        H_flow_s=H_flow_s,
        delta_early_s=delta_early_s,
        delta_late_s=delta_late_s,
        cap_scale=cap_scale,
        flow_scale=flow_scale,
    )
    prot_ref = set(orig_ref_veh.keys()) | set(sh_ref)
    comp_net, _o2n = contract_interval_subnetwork_safe(ref_net, active_ref_edges, prot_ref)

    meta = {
        "n_detail_nodes": int(gd.n_nodes),
        "n_detail_edges": int(gd.n_edges),
        "n_deg2_nodes": int(ref_net.n_nodes),
        "n_deg2_edges": int(ref_net.n_edges),
        "n_compact_nodes": int(comp_net.n_nodes),
        "n_compact_edges": int(comp_net.n_edges),
        "edge_compression_pct_vs_detail": round(100.0 * (1.0 - comp_net.n_edges / max(1, gd.n_edges)), 2),
        "edge_compression_pct_vs_deg2": round(100.0 * (1.0 - comp_net.n_edges / max(1, ref_net.n_edges)), 2),
    }
    return comp_net, ref_net, meta


# ---------------------------------------------------------------------------
# 6. Arena Grafts: Packed-Int CSR Leave-By & External Anisotropic Jump Intervals
# ---------------------------------------------------------------------------

def solve_exact_leave_by_csr(
    n_nodes: int,
    tail: Sequence[int] | np.ndarray,
    head: Sequence[int] | np.ndarray,
    D_s: Sequence[int] | np.ndarray,
    B_s: Sequence[int] | np.ndarray,
    shelters: Sequence[int],
    H: int,
) -> list[int]:
    """Exact O((|V| + |E|) log |E|) packed-int CSR backward Bellman max-Dijkstra (lfp(T_B))."""
    if n_nodes <= 0 or H < 0:
        return [-1] * max(0, n_nodes)
    tail_l = tail.tolist() if isinstance(tail, np.ndarray) else list(tail)
    head_l = head.tolist() if isinstance(head, np.ndarray) else list(head)
    d_l = D_s.tolist() if isinstance(D_s, np.ndarray) else list(D_s)
    b_l = B_s.tolist() if isinstance(B_s, np.ndarray) else list(B_s)

    buckets_u: list[list[int]] = [[] for _ in range(n_nodes)]
    buckets_d: list[list[int]] = [[] for _ in range(n_nodes)]
    buckets_b: list[list[int]] = [[] for _ in range(n_nodes)]
    for e in range(len(tail_l)):
        v = int(head_l[e])
        buckets_u[v].append(int(tail_l[e]))
        buckets_d[v].append(int(d_l[e]))
        buckets_b[v].append(int(b_l[e]))

    indptr = [0] * (n_nodes + 1)
    inc_u: list[int] = []
    inc_d: list[int] = []
    inc_b: list[int] = []
    for v in range(n_nodes):
        inc_u.extend(buckets_u[v])
        inc_d.extend(buckets_d[v])
        inc_b.extend(buckets_b[v])
        indptr[v + 1] = len(inc_u)

    L = [-1] * n_nodes
    nbits = max(1, (n_nodes + 1).bit_length())
    nmask = (1 << nbits) - 1
    pq: list[int] = []
    heappush = heapq.heappush
    heappop = heapq.heappop

    for s in shelters:
        si = int(s)
        if 0 <= si < n_nodes and L[si] < H:
            L[si] = H
            heappush(pq, si)

    while pq:
        item = heappop(pq)
        v = item & nmask
        lv = H - (item >> nbits)
        if lv < L[v]:
            continue
        for pos in range(indptr[v], indptr[v + 1]):
            cand = lv - inc_d[pos]
            bm1 = inc_b[pos] - 1
            if bm1 < cand:
                cand = bm1
            if cand >= 0:
                u = inc_u[pos]
                if cand > L[u]:
                    L[u] = cand
                    heappush(pq, ((H - cand) << nbits) | u)
    return L


@dataclass(frozen=True)
class JumpConeParams:
    """Layer-3 geometric parameters for an external anisotropic downwind jump-interval generator."""

    wind_dir_rad: float
    R_downwind_m: float
    R_crosswind_m: float
    tau_jump_s: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.wind_dir_rad):
            raise ValueError(f"wind_dir_rad must be finite, got {self.wind_dir_rad}")
        if not (math.isfinite(self.R_downwind_m) and self.R_downwind_m > 0.0):
            raise ValueError(f"R_downwind_m must be > 0, got {self.R_downwind_m}")
        if not (math.isfinite(self.R_crosswind_m) and self.R_crosswind_m > 0.0):
            raise ValueError(f"R_crosswind_m must be > 0, got {self.R_crosswind_m}")
        if not (math.isfinite(self.tau_jump_s) and self.tau_jump_s >= 0.0):
            raise ValueError(f"tau_jump_s must be >= 0, got {self.tau_jump_s}")


def build_anisotropic_jump_interval_bounds(
    node_xy: np.ndarray,
    tail: np.ndarray,
    head: np.ndarray,
    b_edge_raw_s: np.ndarray,
    H: int,
    cone: JumpConeParams,
    *,
    delta_late_s: int = 300,
) -> tuple[np.ndarray, np.ndarray]:
    """External Layer-3 generator mapping nominal raw road blocking `b_edge_raw_s` into
    anisotropic downwind jump-cone intervals `(t_low_s, t_high_s)` for CD-EMMP.

    Note: Node ignition seeds `T_ign` are derived strictly from raw road blocking `b_edge_raw_s`
    (never shelter admission gates), and use a 6-cell padded wind-frame grid (`1 + 1e-6`).
    """
    N = int(len(node_xy))
    E = int(len(b_edge_raw_s))
    safe_s = int(H) + 1
    b_raw = np.clip(np.asarray(b_edge_raw_s, dtype=np.int64), 0, safe_s)
    t_high = np.where(
        b_raw >= safe_s,
        safe_s,
        np.where(b_raw <= 0, 0, np.minimum(safe_s, b_raw + max(0, int(delta_late_s)))),
    ).astype(np.int64)
    t_low = b_raw.copy()

    if E == 0 or N == 0:
        return t_low, t_high

    t_ign = np.full(N, safe_s, dtype=np.int64)
    act = b_raw <= H
    if not np.any(act):
        return t_low, t_high
    np.minimum.at(t_ign, tail[act], b_raw[act])
    np.minimum.at(t_ign, head[act], b_raw[act])

    src_idx = np.flatnonzero(t_ign <= H)
    if len(src_idx) == 0:
        return t_low, t_high

    sx = node_xy[src_idx, 0]
    sy = node_xy[src_idx, 1]
    st_ign = t_ign[src_idx]
    mx = 0.5 * (node_xy[tail, 0] + node_xy[head, 0])
    my = 0.5 * (node_xy[tail, 1] + node_xy[head, 1])

    ct = math.cos(cone.wind_dir_rad)
    st = math.sin(cone.wind_dir_rad)
    inv_rd = 1.0 / cone.R_downwind_m
    inv_rc = 1.0 / cone.R_crosswind_m

    eu = (mx * ct + my * st) * inv_rd
    ev = (-mx * st + my * ct) * inv_rc
    su = (sx * ct + sy * st) * inv_rd
    sv = (-sx * st + sy * ct) * inv_rc
    tau_j = float(cone.tau_jump_s)

    inv_cell = 1.0 / (1.0 + 1.0e-6)
    u_min = min(float(su.min()), float(eu.min()))
    v_min = min(float(sv.min()), float(ev.min()))
    sgx = np.floor((su - u_min) * inv_cell).astype(np.int64)
    sgy = np.floor((sv - v_min) * inv_cell).astype(np.int64)
    egx = np.floor((eu - u_min) * inv_cell).astype(np.int64)
    egy = np.floor((ev - v_min) * inv_cell).astype(np.int64)

    width = int(max(int(sgx.max()), int(egx.max()))) + 4
    s_key = (sgx + 1) + (sgy + 1) * width
    order = np.lexsort((st_ign, s_key))
    s_key_s = s_key[order]
    su_s = su[order]
    sv_s = sv[order]
    st_s = st_ign[order]
    uniq_k, idx_start, counts = np.unique(s_key_s, return_index=True, return_counts=True)
    n_uniq = len(uniq_k)
    cell_min_t = st_s[idx_start]

    max_chunk_pairs = 500_000
    for dx in (-1, 0):
        qx = egx + 1 + dx
        for dy in (-1, 0, 1):
            q_key = qx + (egy + 1 + dy) * width
            pos = np.searchsorted(uniq_k, q_key)
            pos_safe = np.minimum(pos, n_uniq - 1)
            valid = (pos < n_uniq) & (uniq_k[pos_safe] == q_key) & (cell_min_t[pos_safe] < t_low)
            e_hit = np.flatnonzero(valid)
            if len(e_hit) == 0:
                continue
            p_hit = pos[e_hit]
            cnt_all = counts[p_hit]
            st_all = idx_start[p_hit]
            cum = np.cumsum(cnt_all)
            start_idx = 0
            n_eh = len(e_hit)
            while start_idx < n_eh:
                lim_val = (int(cum[start_idx - 1]) if start_idx > 0 else 0) + max_chunk_pairs
                end_idx = int(np.searchsorted(cum, lim_val, side="right"))
                if end_idx <= start_idx:
                    end_idx = start_idx + 1
                eh_c = e_hit[start_idx:end_idx]
                cnt = cnt_all[start_idx:end_idx]
                st_i = st_all[start_idx:end_idx]
                tot_p = int(cnt.sum())
                e_rep = np.repeat(eh_c, cnt)
                offs = np.zeros(len(cnt), dtype=np.int64)
                if len(cnt) > 1:
                    np.cumsum(cnt[:-1], out=offs[1:])
                s_rep = np.repeat(st_i, cnt) + (np.arange(tot_p, dtype=np.int64) - np.repeat(offs, cnt))
                m1 = st_s[s_rep] < t_low[e_rep]
                if np.any(m1):
                    er = e_rep[m1]
                    sr = s_rep[m1]
                    du = eu[er] - su_s[sr]
                    m2 = (du >= 0.0) & (du <= 1.0)
                    if np.any(m2):
                        er = er[m2]
                        sr = sr[m2]
                        du = du[m2]
                        dv = ev[er] - sv_s[sr]
                        rho2 = du * du + dv * dv
                        m3 = rho2 <= 1.0
                        if np.any(m3):
                            er = er[m3]
                            sr = sr[m3]
                            rho2 = rho2[m3]
                            cand = st_s[sr] + np.ceil(tau_j * np.sqrt(rho2)).astype(np.int64)
                            np.minimum.at(t_low, er, np.maximum(0, cand))
                start_idx = end_idx

    return t_low, np.maximum(t_low, t_high)
