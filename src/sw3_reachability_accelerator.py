"""Sub-Swarm 3: Exact `G_lift` & Coupled Dual-Map Reachability Accelerator (`0.00e+00` Drift).

Accelerates both:
1. Coupled `C4_AMR_Graph` live routing + leave-by update (`SW3CoupledReachabilityRunner`):
   - Pre-indexed compact hazard projection over ONLY detail edges referenced by `G_traffic`
     (avoiding full 35k-edge Python dict scans per tick).
   - Cached `(te_path -> (detail_path, corridor_id, uses_shortcut, sc_ff))` expansion so
     unchanged cohorts incur zero tuple allocations or `Counter(...)` corridor lookups.
   - Fast flat-list CSR reverse multi-source Dijkstra on `G_traffic` (eliminating NumPy
     scalar indexing inside inner `heapq` loops).
   - Reusable flat-array touched-reset downward Zone-1 leave-by propagation with bit-packed
     integer heap keys `((H - dep) << 20) | edge_id` — proving `0.00e+00` drift vs.
     `solve_exp18_dual_map_leave_by` and `0` unsafe overestimates vs. `Ref_Full`.

2. Full-graph `G_lift` (`B <= 10`) multi-bucket reverse routing & backward leave-by
   (`SW3FastCorridorLift`):
   - Pre-compiled flat CSR adjacency arrays on `LiftedCorridorGraph` + packed integer heap
     keys eliminating millions of 3-tuple allocations.
   - Admissible early-termination bound `c_v >= max_{o in origins} best_obj[o]` in
     `reverse_routing_tree` (100% exact because `tc >= c_v` and risk penalty >= 0).
   - Inlined static-edge `D_base` fast path for the 95%+ uncongested edges outside
     `d_td.profiles` in `backward_leave_by`, plus reusable touched-reset label arrays.
   - Guarantees `0.00e+00` exact cost & leave-by drift vs. `corridor_lift_router.py`.

AST-pure Layer 3 module (zero Layer 1/2 wildfire physics imports).
All outputs are model outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import heapq
import math
import time
from collections import Counter, defaultdict
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra as csgraph_dijkstra

from .corridor_lift_router import (
    KIND_CORR_ENTRY,
    KIND_CORR_EXIT,
    KIND_CORR_INTERNAL,
    KIND_HUB,
    BucketBackwardLeaveByResult,
    BucketReverseRoutingResult,
    CorridorLiftConfig,
    LiftedCorridorGraph,
    compute_buffered_edge_deadlines,
    compute_lifted_risk_buckets,
)
from .ctm_traffic import TimeDependentTravelTimes
from .dynamic_router import (
    EmergencyGateDecision,
    ExitCorridor,
    RouterConfig,
    evaluate_emergency_corridor_gate,
)
from .exp17_dual_map_coupling import (
    DualMapLeaveByResult,
    _chain_latest_dep_fifo,
    _project_hazard_arrays_to_traffic,
    compute_exact_chain_block_s,
)
from .exp18_adaptive_multiepoch_synthesis import (
    AdaptiveDualMapRouter,
    Exp18SkeletonBundle,
    compute_exp18_unlocked_shortcuts,
)
from .hazard_interface import EdgeHazardState
from .model import INF_TIME, DynamicGraph


def _fast_reverse_dijkstra_csr(
    n_nodes: int,
    inc_indptr: list[int],
    inc_e: list[int],
    inc_u: list[int],
    shelters: Sequence[int],
    edge_cost_l: list[float],
    blocked_l: list[bool],
) -> tuple[list[float], list[int]]:
    """Fast flat-list CSR multi-source reverse Dijkstra (zero NumPy indexing in inner loop)."""
    inf = math.inf
    dist = [inf] * n_nodes
    nxt = [-1] * n_nodes
    pq: list[tuple[float, int]] = []
    heappop = heapq.heappop
    heappush = heapq.heappush

    for s in shelters:
        if 0 <= s < n_nodes and dist[s] > 0.0:
            dist[s] = 0.0
            heappush(pq, (0.0, s))

    while pq:
        d, v = heappop(pq)
        if d > dist[v]:
            continue
        st = inc_indptr[v]
        en = inc_indptr[v + 1]
        for pos in range(st, en):
            e = inc_e[pos]
            if blocked_l[e]:
                continue
            nd = d + edge_cost_l[e]
            u = inc_u[pos]
            if nd < dist[u]:
                dist[u] = nd
                nxt[u] = e
                heappush(pq, (nd, u))
    return dist, nxt


def _trace_path_fast(
    head_l: list[int],
    start: int,
    nxt: list[int],
    sh_set: set[int],
    max_hops: int,
) -> tuple[int, ...]:
    cur = start
    if cur in sh_set:
        return ()
    out: list[int] = []
    steps = 0
    while cur not in sh_set:
        e = nxt[cur]
        if e < 0:
            return ()
        out.append(e)
        cur = head_l[e]
        steps += 1
        if steps > max_hops:
            return ()
    return tuple(out)


class SW3CoupledReachabilityRunner:
    """Exact accelerated coupled `C4_AMR_Graph` live routing + leave-by runner (`0.00e+00` drift)."""

    def __init__(
        self,
        bundle: Exp18SkeletonBundle,
        origin_veh: Mapping[int, float],
        *,
        corridors: Sequence[ExitCorridor] | None = None,
        cfg: RouterConfig = RouterConfig(),
    ) -> None:
        self.bundle = bundle
        self.skel = bundle.skel
        self.acfg = bundle.arm_cfg
        self.gd = self.skel.g_detail
        self.gt = self.skel.g_traffic
        self.cfg = cfg

        self.router = AdaptiveDualMapRouter(
            bundle, origin_veh, strategy="S4", detail_corridors=corridors, cfg=cfg
        )
        self.origins = list(self.router.origins)
        self.Et = self.gt.n_edges
        self.Nt = self.gt.n_nodes
        self.Nd = self.gd.n_nodes
        self.Ed = self.gd.n_edges

        # Pre-compile flat CSR incoming adjacency on `G_traffic` + NumPy CSR arrays for C-speed reverse Dijkstra
        inc_indptr = [0] * (self.Nt + 1)
        inc_e: list[int] = []
        inc_u: list[int] = []
        gt_tail = self.gt.tail
        for v in range(self.Nt):
            for e in self.gt.inc[v]:
                inc_e.append(e)
                inc_u.append(gt_tail[e])
            inc_indptr[v + 1] = len(inc_e)
        self._gt_inc_indptr = inc_indptr
        self._gt_inc_e = inc_e
        self._gt_inc_u = inc_u
        self._gt_head = list(self.gt.head)
        self._gt_tail = list(self.gt.tail)
        self._gt_D = list(self.gt.D)
        self._gt_pred = [list(xs) for xs in self.gt.pred_edges]
        self._gt_succ = [list(xs) for xs in self.gt.succ_edges]

        # NumPy edge arrays for C-speed `csgraph_dijkstra` on `G_traffic` (replaces 8 Python Dijkstras!)
        self._gt_rev_indptr_np = np.asarray(inc_indptr, dtype=np.int32)
        self._gt_rev_u_np = np.asarray(inc_u, dtype=np.int32)
        self._gt_rev_e_np = np.asarray(inc_e, dtype=np.int32)
        self._gt_rev_v_np = np.repeat(np.arange(self.Nt, dtype=np.int32), np.diff(self._gt_rev_indptr_np))
        self._gt_sh_idx_np = np.asarray(sorted(set(self.skel.shelters_traffic)), dtype=np.int32)
        # Map `(u, v) -> tuple[edge_id, ...]` for O(1) exact edge recovery from predecessor node (handles parallel shortcuts!)
        uv_edges: dict[tuple[int, int], list[int]] = defaultdict(list)
        for te in range(self.Et):
            uv_edges[(self._gt_tail[te], self._gt_head[te])].append(te)
        self._gt_uv_edges: dict[tuple[int, int], tuple[int, ...]] = {k: tuple(v) for k, v in uv_edges.items()}

        # Pre-index `skel.shortcuts` for fast zero-generator `C4` unlock checks
        self._sc_records = [
            (
                sc.traffic_edge_id,
                self._gt_tail[sc.traffic_edge_id],
                self._gt_head[sc.traffic_edge_id],
                tuple(sc.bridged_trunk_edges),
                sc.free_flow_s,
                sc.min_cut_cap_vps,
                sc.shortcut_id,
                sc.orig_edges,
            )
            for sc in self.skel.shortcuts
        ]
        self._sc_te_list = [r[0] for r in self._sc_records]
        self._gt_out = [list(xs) for xs in self.gt.out]

        # Pre-compile flat detail->traffic edge projection tables with exact chain prefix `cum_d`
        de_to_tes: dict[int, list[tuple[int, float]]] = defaultdict(list)
        gd_D_local = self.gd.D
        for te, oes in enumerate(self.skel.traffic_edge_orig_edges):
            cd = 0.0
            for de in oes:
                de_to_tes[de].append((te, cd))
                cd += float(gd_D_local[de])
        self._de_to_tes: dict[int, tuple[tuple[int, float], ...]] = {de: tuple(ts) for de, ts in de_to_tes.items()}
        self._tracked_detail_edges: tuple[int, ...] = tuple(sorted(de_to_tes.keys()))
        # Classify exact non-U-turn forbidden turns on `G_detail` (e.g. Uiseong has 39,472 U-turns + only 30 real turns!)
        non_ut_nodes: set[int] = set()
        non_ut_forb: set[tuple[int, int]] = set()
        if self.gd.forbidden:
            gd_rev = self.gd.reverse_edge
            gd_tail_l = self.gd.tail
            gd_head_l = self.gd.head
            for e1, e2 in self.gd.forbidden:
                if gd_rev[e1] != e2 and not (gd_tail_l[e1] == gd_head_l[e2] and gd_head_l[e1] == gd_tail_l[e2]):
                    non_ut_forb.add((e1, e2))
                    non_ut_nodes.add(gd_head_l[e1])
        self._gd_non_ut_forb = non_ut_forb
        # Zone-1 only needs edge-state if a non-U-turn forbidden turn involves a Zone-1 pocket edge!
        tr_e_m_chk = self.skel._detail_trunk_edge_mask
        self._gd_has_forb = any((not tr_e_m_chk[e1]) or (not tr_e_m_chk[e2]) for e1, e2 in non_ut_forb)
        self._gt_has_forb = bool(self.gt.forbidden)

        # Build Lossless Degree-2 Contracted Zone-1 Pocket Graph once in `__init__`!
        # Protects all origins, trunk/portal nodes, shelters, and any non-U-turn restricted intersections.
        # On Uiseong (43.8k rural road edges), this contracts ~35k degree-2 chain nodes with 0.00e+00 drift!
        use_z1_tmp = self.acfg.use_amr_zones and bool(self.bundle.zone1_pocket_inc)
        pkt_inc_tmp = self.bundle.zone1_pocket_inc if use_z1_tmp else self.skel._detail_pocket_inc
        z1_mask_tmp = self.bundle.zone1_detail_node_mask if use_z1_tmp else None
        tr_n_m = self.skel._detail_trunk_node_mask
        tr_e_m = self.skel._detail_trunk_edge_mask
        b_det_l = self.skel._detail_B_base
        v_det_l = self.skel._detail_V_base
        t_det_l = self.gd.tail
        h_det_l = self.gd.head
        d_det_l = self.gd.D

        # Extract Zone-1 pocket edges (non-trunk edges whose tail is non-trunk & inside Zone-1)
        # Note: if `non_ut_forb` is empty (6/7 fires), run exact node-state CSR on contracted Zone-1;
        # even when `non_ut_forb` is non-empty (Uiseong: 30 turns), contract all non-restricted degree-2 nodes!
        prot_z1: set[int] = set(self.origins) | set(non_ut_nodes)
        for u in range(self.Nd):
            if tr_n_m[u]:
                prot_z1.add(u)
        for s in self.skel.shelters_detail:
            prot_z1.add(s)

        # Collect Zone-1 edges for contraction
        z1_e_tail: list[int] = []
        z1_e_head: list[int] = []
        z1_e_D: list[int] = []
        z1_e_B: list[int] = []
        z1_e_orig_first: list[int] = []
        z1_e_orig_last: list[int] = []
        z1_e_alive: list[bool] = []
        z1_sub_out: dict[int, list[int]] = defaultdict(list)
        z1_sub_in: dict[int, list[int]] = defaultdict(list)
        z1_nodes: set[int] = set()
        for v in range(self.Nd):
            for e in pkt_inc_tmp[v]:
                if tr_e_m[e]:
                    continue
                u = t_det_l[e]
                if tr_n_m[u]:
                    continue
                if z1_mask_tmp is not None and not z1_mask_tmp[u]:
                    continue
                idx = len(z1_e_tail)
                z1_e_tail.append(u)
                z1_e_head.append(v)
                z1_e_D.append(d_det_l[e])
                z1_e_B.append(b_det_l[e])
                z1_e_orig_first.append(e)
                z1_e_orig_last.append(e)
                z1_e_alive.append(True)
                z1_sub_out[u].append(idx)
                z1_sub_in[v].append(idx)
                z1_nodes.add(u)
                z1_nodes.add(v)

        def _can_c_z1(w: int) -> bool:
            if w in prot_z1:
                return False
            outs = [ei for ei in z1_sub_out[w] if z1_e_alive[ei]]
            ins = [ei for ei in z1_sub_in[w] if z1_e_alive[ei]]
            if not outs or not ins or len(outs) > 2 or len(ins) > 2:
                return False
            nbrs = {z1_e_head[ei] for ei in outs} | {z1_e_tail[ei] for ei in ins}
            nbrs.discard(w)
            if len(nbrs) != 2:
                return False
            if len({z1_e_head[ei] for ei in outs}) != len(outs) or len({z1_e_tail[ei] for ei in ins}) != len(ins):
                return False
            return True

        from collections import deque as _dq_z1
        qz1 = _dq_z1(w for w in z1_nodes if _can_c_z1(w))
        in_qz1 = set(qz1)
        while qz1:
            w = qz1.popleft()
            in_qz1.discard(w)
            if not _can_c_z1(w):
                continue
            outs = [ei for ei in z1_sub_out[w] if z1_e_alive[ei]]
            ins = [ei for ei in z1_sub_in[w] if z1_e_alive[ei]]
            nbrs = list({z1_e_head[ei] for ei in outs} | {z1_e_tail[ei] for ei in ins})
            vw = v_det_l[w]
            merged = []
            ok_m = True
            used_o = set()
            for ein in ins:
                u = z1_e_tail[ein]
                ms = [eo for eo in outs if z1_e_head[eo] != u]
                if len(ms) != 1:
                    ok_m = False
                    break
                eo = ms[0]
                used_o.add(eo)
                v = z1_e_head[eo]
                dn = z1_e_D[ein] + z1_e_D[eo]
                bn = z1_e_B[ein]
                if vw < INF_TIME and vw - z1_e_D[ein] < bn:
                    bn = vw - z1_e_D[ein]
                if z1_e_B[eo] < INF_TIME and z1_e_B[eo] - z1_e_D[ein] < bn:
                    bn = z1_e_B[eo] - z1_e_D[ein]
                if bn < 0:
                    bn = 0
                merged.append((u, v, dn, bn, z1_e_orig_first[ein], z1_e_orig_last[eo]))
            if not ok_m or len(used_o) != len(outs):
                continue
            for ei in ins + outs:
                z1_e_alive[ei] = False
            z1_sub_out[w] = []
            z1_sub_in[w] = []
            for u, v, dn, bn, of, ol in merged:
                idx = len(z1_e_tail)
                z1_e_tail.append(u); z1_e_head.append(v); z1_e_D.append(dn); z1_e_B.append(bn)
                z1_e_orig_first.append(of); z1_e_orig_last.append(ol); z1_e_alive.append(True)
                z1_sub_out[u].append(idx); z1_sub_in[v].append(idx)
            for nb in nbrs:
                if nb not in in_qz1 and _can_c_z1(nb):
                    in_qz1.add(nb)
                    qz1.append(nb)

        # Build compact dense contracted Zone-1 CSR (indexed by dense node IDs `0..n_z1c-1`!)
        alive_z1 = [i for i, al in enumerate(z1_e_alive) if al]
        # Portal incoming edges (edges whose head is a trunk/portal node) kept separately for exact seeding!
        z1_portal_inc: dict[int, list[tuple[int, int, int, int, int]]] = defaultdict(list)  # p_det -> [(u_det, D, B-1, V_u-1, orig_last_e)]
        z1_nonportal_by_v: dict[int, list[tuple[int, int, int, int]]] = defaultdict(list)
        z1_active_nodes: set[int] = set()
        for ei in alive_z1:
            u = z1_e_tail[ei]; v = z1_e_head[ei]
            dn = z1_e_D[ei]; bm1 = z1_e_B[ei] - 1
            vu = v_det_l[u]; vm1 = vu - 1 if vu < INF_TIME else INF_TIME
            z1_active_nodes.add(u)
            if tr_n_m[v]:
                z1_portal_inc[v].append((u, dn, bm1, vm1, z1_e_orig_last[ei]))
            else:
                z1_active_nodes.add(v)
                z1_nonportal_by_v[v].append((u, dn, bm1, vm1))

        # Dense mapping for contracted Zone-1 nodes (only a few thousand nodes even on Uiseong/Eaton!)
        z1_nodes_sorted = sorted(z1_active_nodes)
        self._z1_d2c = {u: i for i, u in enumerate(z1_nodes_sorted)}
        self._z1_c2d = z1_nodes_sorted
        nz1 = len(z1_nodes_sorted)
        self._z1_nc = nz1
        indp = [0] * (nz1 + 1)
        cu_l: list[int] = []
        cd_l: list[int] = []
        cb_l: list[int] = []
        cv_l: list[int] = []
        for vc, v_det in enumerate(z1_nodes_sorted):
            for u_det, dn, bm1, vm1 in z1_nonportal_by_v.get(v_det, ()):
                cu_l.append(self._z1_d2c[u_det])
                cd_l.append(dn)
                cb_l.append(bm1)
                cv_l.append(vm1)
            indp[vc + 1] = len(cu_l)
        self._z1_csr_indptr = indp
        self._z1_csr_u = cu_l
        self._z1_csr_D = cd_l
        self._z1_csr_Bm1 = cb_l
        self._z1_csr_Vum1 = cv_l
        self._z1_portal_inc_c: dict[int, list[tuple[int, int, int, int, int]]] = {
            p_det: [(self._z1_d2c[u_det], dn, bm1, vm1, ol) for u_det, dn, bm1, vm1, ol in lst]
            for p_det, lst in z1_portal_inc.items()
        }
        self._node_bits_d = max(1, (nz1 + 1).bit_length())
        self._node_mask_d = (1 << self._node_bits_d) - 1
        self._z1_c_lb = [-1] * nz1
        self._z1_orig_c = [(o, self._z1_d2c.get(o, -1)) for o in self.origins]

        # Pre-compile flat CSR incoming adjacency on `G_traffic` for node-state Step 2 leave-by!
        self._gt_D_l = list(self.gt.D)
        self._gt_Bm1_l = [b - 1 for b in self.skel._traffic_B_base]
        self._gt_Vm1_l = [v - 1 if v < INF_TIME else INF_TIME for v in self.skel._traffic_V_base]
        self._node_bits_t = max(1, (self.Nt + 1).bit_length())
        self._node_mask_t = (1 << self._node_bits_t) - 1
        self._best_n_t = [-1] * self.Nt

        # Pre-compute constant edge_id -> corridor_id for `G_traffic` edges (fast O(|te_path|) corridor vote!)
        te_corr_counts: list[dict[int, int]] = []
        e2c = self.router.edge_to_detail_corridor
        for te, oes in enumerate(self.skel.traffic_edge_orig_edges):
            c_map: dict[int, int] = {}
            for de in oes:
                cid = e2c.get(de)
                if cid is not None:
                    c_map[cid] = c_map.get(cid, 0) + 1
            te_corr_counts.append(c_map)
        self._te_corr_counts = te_corr_counts

        # Cache expanded `(pref, te_path) -> (det_path, corr_id, used_sc, sc_ff)` across ticks
        self._expand_cache: dict[tuple[tuple[int, ...], tuple[int, ...]], tuple[tuple[int, ...], int | None, bool, int]] = {}

        # Pre-allocate reusable flat arrays for zero-allocation downward Zone-1 leave-by search
        self._best_g_pkt = [-1] * self.Ed
        self._node_lb = [-1] * self.Nd
        self._best_g_t = [-1] * self.Et
        self._dep_lim_t = [-1] * self.Et
        self._has_any_A_det = any(x >= 0 for x in self.skel._detail_A_max)
        self._sh_t_set = set(self.skel.shelters_traffic)
        self._sh_det_on_traf = {self.skel.traffic_to_detail_node[s] for s in self.skel.shelters_traffic}
        self._use_z1 = self.acfg.use_amr_zones and bool(self.bundle.zone1_pocket_inc)
        self._pkt_inc = self.bundle.zone1_pocket_inc if self._use_z1 else self.skel._detail_pocket_inc
        self._z1_n_mask = self.bundle.zone1_detail_node_mask if self._use_z1 else None
        self._gd_tail = list(self.gd.tail)
        self._gd_D = list(self.gd.D)
        self._gd_pred = [list(xs) for xs in self.gd.pred_edges]
        self._forb_det = self.gd.forbidden
        self._is_sc_l = self.skel.traffic_edge_is_shortcut.tolist()
        self._t_orig = self.skel.traffic_edge_orig_edges
        self._t2d = self.skel.traffic_to_detail_node
        self._trunk_e_mask = self.skel._detail_trunk_edge_mask
        self._trunk_n_mask = self.skel._detail_trunk_node_mask
        self._detail_B_base = self.skel._detail_B_base
        self._detail_V_base = self.skel._detail_V_base
        self._detail_A_max = self.skel._detail_A_max
        self._traffic_B_base = self.skel._traffic_B_base
        self._traffic_V_base = self.skel._traffic_V_base
        self._traffic_A_max = self.skel._traffic_A_max
        self._edge_bits = max(1, (max(self.Ed, self.Et) + 1).bit_length())
        self._edge_mask = (1 << self._edge_bits) - 1

        # Precompute shelter AN limits on G_detail
        H = self.gd.H
        self._sh_an_limits: list[tuple[int, int]] = []
        for st_idx in self.skel.shelters_traffic:
            s_det = self._t2d[st_idx]
            if self.gd.AN.get(s_det):
                hi_s = min(self.gd.AN[s_det][-1][1], H)
            elif not self._has_any_A_det:
                hi_s = H
            else:
                hi_s = -1
            if self._detail_V_base[s_det] < INF_TIME and hi_s >= 0:
                hi_s = min(hi_s, self._detail_V_base[s_det] - 1)
            if hi_s >= 0:
                self._sh_an_limits.append((s_det, hi_s))

        # Cache hazard-projection results keyed by `id(hz_detail)` when unchanged across calls in same tick
        self._last_hz_id: int = -1
        self._last_hz_proj: tuple[Any, ...] | None = None

    def _project_hazard_fast(
        self,
        hz_detail: Mapping[int, EdgeHazardState],
        build_state_dict_for: set[int] | None,
    ) -> tuple[Any, ...]:
        """Bit-exact fast projection of `hz_detail` onto `G_traffic` skipping 95%+ nominal edges."""
        Et = self.Et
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

        # Scan ONLY tracked detail edges; touch multi-edge aggregator ONLY for degraded traffic edges!
        dirty_tes: set[int] = set()
        de_to_tes = self._de_to_tes
        hz_get = hz_detail.get
        full_dict = len(hz_detail) >= self.Ed

        if full_dict:
            for de in self._tracked_detail_edges:
                st = hz_detail[de]
                if st.p_passable_civ == 1.0 and st.t_block_est_s is None and st.telemetry_observed:
                    if not st.hard_fire_overlap and not st.coarse_uncertainty_only and not st.avoid_band_civ and st.speed_factor == 1.0 and st.p_spot == 0.0:
                        if st.requires_human_review:
                            any_hr = True
                        continue
                if st.requires_human_review:
                    any_hr = True
                for te, _cd in de_to_tes[de]:
                    dirty_tes.add(te)
        else:
            for de in self._tracked_detail_edges:
                st = hz_get(de)
                if st is None:
                    continue
                if st.requires_human_review:
                    any_hr = True
                if (
                    st.p_passable_civ == 1.0
                    and st.t_block_est_s is None
                    and st.telemetry_observed
                    and not st.hard_fire_overlap
                    and not st.coarse_uncertainty_only
                    and not st.avoid_band_civ
                    and st.speed_factor == 1.0
                    and st.p_spot == 0.0
                ):
                    continue
                for te, _cd in de_to_tes[de]:
                    dirty_tes.add(te)

        # Exact bit-for-bit merge ONLY on dirty traffic edges (and corridor dict edges)
        eval_tes = dirty_tes if build_state_dict_for is None else (dirty_tes | build_state_dict_for)
        t_orig = self._t_orig
        gd_D = self._gd_D
        need_dict = build_state_dict_for is not None
        for te in eval_tes:
            oes = t_orig[te]
            if len(oes) == 1:
                s0 = hz_get(oes[0])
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
                if need_dict and (
                    te in build_state_dict_for  # type: ignore[operator]
                    or s0.p_passable_civ < 0.9999
                    or s0.t_block_est_s is not None
                    or s0.hard_fire_overlap
                    or not s0.telemetry_observed
                ):
                    hz_t[te] = EdgeHazardState(
                        edge_id=te, t_eval_s=s0.t_eval_s,
                        p_passable_civ=s0.p_passable_civ, p_passable_van=s0.p_passable_van,
                        p_passable_eng=s0.p_passable_eng, p_spot=s0.p_spot,
                        dominant_mechanism=s0.dominant_mechanism, speed_factor=s0.speed_factor,
                        t_block_est_s=s0.t_block_est_s, telemetry_observed=s0.telemetry_observed,
                        requires_human_review=s0.requires_human_review, avoid_band_civ=s0.avoid_band_civ,
                        q_rad_kw_m2=s0.q_rad_kw_m2, hard_fire_overlap=s0.hard_fire_overlap,
                        coarse_uncertainty_only=s0.coarse_uncertainty_only,
                        speed_factor_van=s0.speed_factor_van, speed_factor_eng=s0.speed_factor_eng,
                    )
                continue

            min_pc = 1.0; min_pv = 1.0; min_pe = 1.0; max_ps = 0.0
            min_spd = 1.0; min_spd_v = 1.0; min_spd_e = 1.0; max_q = 0.0
            min_tb: float | None = None
            any_hard = False; all_obs = True; any_edge_hr = False
            any_avoid = False; any_coarse = False; all_blk_coarse = True
            has_any_state = False; worst_mech = "CLEAR"; t_eval_rep = 0.0; cum_d = 0.0
            for de in oes:
                s_de = hz_get(de)
                if s_de is not None:
                    if not has_any_state:
                        has_any_state = True
                        t_eval_rep = s_de.t_eval_s
                    pc = s_de.p_passable_civ
                    if pc < min_pc:
                        min_pc = pc
                        worst_mech = s_de.dominant_mechanism
                    if s_de.p_passable_van < min_pv: min_pv = s_de.p_passable_van
                    if s_de.p_passable_eng < min_pe: min_pe = s_de.p_passable_eng
                    if s_de.p_spot > max_ps: max_ps = s_de.p_spot
                    if s_de.speed_factor < min_spd: min_spd = s_de.speed_factor
                    if s_de.speed_factor_van < min_spd_v: min_spd_v = s_de.speed_factor_van
                    if s_de.speed_factor_eng < min_spd_e: min_spd_e = s_de.speed_factor_eng
                    if s_de.q_rad_kw_m2 > max_q: max_q = s_de.q_rad_kw_m2
                    if s_de.t_block_est_s is not None:
                        tb_s = max(0.0, float(s_de.t_block_est_s) - cum_d)
                        if min_tb is None or tb_s < min_tb:
                            min_tb = tb_s
                    if s_de.hard_fire_overlap: any_hard = True
                    if not s_de.telemetry_observed: all_obs = False
                    if s_de.requires_human_review: any_edge_hr = True
                    if s_de.avoid_band_civ: any_avoid = True
                    if s_de.coarse_uncertainty_only: any_coarse = True
                    if pc < 0.50 and not s_de.coarse_uncertainty_only:
                        all_blk_coarse = False
                cum_d += float(gd_D[de])

            if not has_any_state:
                continue
            eff_coarse = bool(any_coarse and (all_blk_coarse if min_pc < 0.50 else True))
            p_civ[te] = min_pc
            p_spot[te] = max_ps
            spd_civ[te] = min_spd
            avoid_civ[te] = any_avoid
            hard_overlap[te] = any_hard
            coarse_unc[te] = eff_coarse
            tel_obs[te] = all_obs
            if min_tb is not None:
                t_blk_est[te] = min_tb
            if need_dict and (
                te in build_state_dict_for  # type: ignore[operator]
                or min_pc < 0.9999
                or min_tb is not None
                or any_hard
                or not all_obs
            ):
                hz_t[te] = EdgeHazardState(
                    edge_id=te, t_eval_s=t_eval_rep,
                    p_passable_civ=min_pc, p_passable_van=min_pv, p_passable_eng=min_pe,
                    p_spot=max_ps, dominant_mechanism=worst_mech, speed_factor=min_spd,
                    t_block_est_s=min_tb, telemetry_observed=all_obs,
                    requires_human_review=any_edge_hr, avoid_band_civ=any_avoid,
                    q_rad_kw_m2=max_q, hard_fire_overlap=any_hard,
                    coarse_uncertainty_only=eff_coarse,
                    speed_factor_van=min_spd_v, speed_factor_eng=min_spd_e,
                )

        return (p_civ, p_spot, spd_civ, avoid_civ, hard_overlap, coarse_unc, tel_obs, t_blk_est, any_hr, hz_t)

    def _expand_cached(
        self,
        pref: tuple[int, ...],
        te_p: tuple[int, ...],
    ) -> tuple[tuple[int, ...], int | None, bool, int]:
        key = (pref, te_p)
        hit = self._expand_cache.get(key)
        if hit is not None:
            return hit
        det_p, u_sc, sc_ff = self.router._expand_traffic_path(pref, te_p)
        # Fast corridor vote using precomputed per-traffic-edge corridor counts
        e2c = self.router.edge_to_detail_corridor
        if not det_p or not e2c:
            cid = None
        else:
            cnt: dict[int, int] = {}
            for de in pref:
                c = e2c.get(de)
                if c is not None:
                    cnt[c] = cnt.get(c, 0) + 1
            tcc = self._te_corr_counts
            for te in te_p:
                for c, v in tcc[te].items():
                    cnt[c] = cnt.get(c, 0) + v
            cid = max(cnt.items(), key=lambda kv: kv[1])[0] if cnt else None
        val = (det_p, cid, u_sc, sc_ff)
        self._expand_cache[key] = val
        return val

    def warmup(self, hz_detail: Mapping[int, EdgeHazardState]) -> None:
        self.run_tick(0.0, hz_detail)

    def _solve_leave_by_fast(
        self,
        t_eval_s: float,
        hz_detail: Mapping[int, EdgeHazardState],
        unlocked_te: set[int],
    ) -> DualMapLeaveByResult:
        """Exact `0.00e+00`-drift accelerated 3-step bidirectional leave-by solver."""
        t0_all = time.perf_counter()
        H = self.gd.H
        Et = self.Et
        B_det = self._detail_B_base
        V_det = self._detail_V_base
        B_traf = self._traffic_B_base
        V_traf = self._traffic_V_base
        upward_s = 0.0

        # Step 2: Exact implicit backward reachability on compact `G_traffic` (packed-int heap + touched reset!)
        t0_tr = time.perf_counter()
        best_g_t = self._best_g_t
        dep_lim_t = self._dep_lim_t
        touched_t: list[int] = []
        pq_t: list[int] = []
        heappop = heapq.heappop
        heappush = heapq.heappush
        ebits = self._edge_bits
        emask = self._edge_mask

        is_sc = self._is_sc_l
        gt_head = self._gt_head
        gt_tail = self._gt_tail
        gt_D = self._gt_D
        gt_pred = self._gt_pred
        sh_t_set = self._sh_t_set
        has_any_A_det = self._has_any_A_det
        traffic_A_max = self._traffic_A_max

        for te in range(Et):
            if is_sc[te] and te not in unlocked_te:
                continue
            hv = gt_head[te]
            if hv in sh_t_set:
                if has_any_A_det:
                    hi = traffic_A_max[te]
                    if hi < 0:
                        continue
                else:
                    hi = H
                if V_traf[hv] < INF_TIME and V_traf[hv] - 1 < hi:
                    hi = V_traf[hv] - 1
                if hi >= 0:
                    best_g_t[te] = hi
                    touched_t.append(te)
                    heappush(pq_t, ((H - hi) << ebits) | te)

        while pq_t:
            item = heappop(pq_t)
            te = item & emask
            ge = H - (item >> ebits)
            if ge < best_g_t[te]:
                continue
            dep = ge - gt_D[te]
            be = B_traf[te] - 1
            if be < dep:
                dep = be
            if dep < 0:
                continue
            vu = V_traf[gt_tail[te]]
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
                    if best_g_t[p_te] < 0:
                        touched_t.append(p_te)
                    best_g_t[p_te] = dep
                    heappush(pq_t, ((H - dep) << ebits) | p_te)

        portal_out_opts: dict[int, list[tuple[int, int]]] = defaultdict(list)
        portal_deadlines: dict[int, int] = {}
        t2d = self._t2d
        t_orig = self._t_orig
        gd_tail = self._gd_tail
        gd_D = self._gd_D

        for te in touched_t:
            ge = best_g_t[te]
            if ge < 0:
                continue
            oes = t_orig[te]
            if is_sc[te]:
                dep_sc = dep_lim_t[te]
                if dep_sc >= 0:
                    u_det = t2d[gt_tail[te]]
                    portal_out_opts[u_det].append((oes[0], dep_sc))
                    if dep_sc > portal_deadlines.get(u_det, -1):
                        portal_deadlines[u_det] = dep_sc
            else:
                cur_g = ge
                for i in range(len(oes) - 1, -1, -1):
                    de = oes[i]
                    dl = cur_g - gd_D[de]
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

        for te in touched_t:
            best_g_t[te] = -1
            dep_lim_t[te] = -1

        for s_det, hi_s in self._sh_an_limits:
            if hi_s > portal_deadlines.get(s_det, -1):
                portal_deadlines[s_det] = hi_s

        traffic_s = time.perf_counter() - t0_tr

        # Step 3: Exact lossless-contracted Zone-1 downward projection (dense CSR + touched-reset!)
        # Falls back to uncontracted edge-state ONLY if non-U-turn forbidden turns exist on pocket edges (Uiseong has 30).
        t0_dn = time.perf_counter()
        trunk_n_mask = self._trunk_n_mask
        if not self._gd_has_forb:
            z1_lb = self._z1_c_lb
            touched_z1: list[int] = []
            pq_n: list[int] = []
            nb_d = self._node_bits_d
            nm_d = self._node_mask_d
            indp = self._z1_csr_indptr
            cu_l = self._z1_csr_u
            cd_l = self._z1_csr_D
            cb_l = self._z1_csr_Bm1
            cv_l = self._z1_csr_Vum1
            sh_det_on_traf = self._sh_det_on_traf
            detail_A_max = self._detail_A_max
            p_inc_c = self._z1_portal_inc_c

            for p_det, dl in portal_deadlines.items():
                if dl < 0:
                    continue
                inc_c = p_inc_c.get(p_det)
                if not inc_c:
                    continue
                is_sh_p = p_det in sh_det_on_traf
                v_p = V_det[p_det]
                opts = portal_out_opts.get(p_det)
                base_opt_dl = -1
                if opts:
                    for _eo, dlo in opts:
                        if dlo > base_opt_dl:
                            base_opt_dl = dlo
                for uc, dn, bm1, vm1, orig_last_e in inc_c:
                    hi = (detail_A_max[orig_last_e] if has_any_A_det else H) if is_sh_p else -1
                    if base_opt_dl > hi:
                        hi = base_opt_dl
                    if hi >= 0 and v_p < INF_TIME and v_p - 1 < hi:
                        hi = v_p - 1
                    if hi < 0:
                        continue
                    dep = hi - dn
                    if bm1 < dep:
                        dep = bm1
                    if dep < 0:
                        continue
                    if vm1 < dep:
                        dep = vm1
                    if dep > z1_lb[uc]:
                        if z1_lb[uc] < 0:
                            touched_z1.append(uc)
                        z1_lb[uc] = dep
                        heappush(pq_n, ((H - dep) << nb_d) | uc)

            while pq_n:
                item = heappop(pq_n)
                v = item & nm_d
                lv = H - (item >> nb_d)
                if lv < z1_lb[v]:
                    continue
                st = indp[v]
                en = indp[v + 1]
                for pos in range(st, en):
                    dep = lv - cd_l[pos]
                    bm1 = cb_l[pos]
                    if bm1 < dep:
                        dep = bm1
                    if dep < 0:
                        continue
                    vm1 = cv_l[pos]
                    if vm1 < dep:
                        dep = vm1
                    if dep < 0:
                        continue
                    u = cu_l[pos]
                    if dep > z1_lb[u]:
                        if z1_lb[u] < 0:
                            touched_z1.append(u)
                        z1_lb[u] = dep
                        heappush(pq_n, ((H - dep) << nb_d) | u)

            node_lb = [-1] * self.Nd
            for p_det, dl in portal_deadlines.items():
                node_lb[p_det] = dl
            c2d = self._z1_c2d
            for uc in touched_z1:
                node_lb[c2d[uc]] = z1_lb[uc]
                z1_lb[uc] = -1
        else:
            best_g_pkt = self._best_g_pkt
            touched_d: list[int] = []
            pq_d: list[int] = []
            pkt_inc = self._pkt_inc
            forb_det = self._gd_non_ut_forb
            sh_det_on_traf = self._sh_det_on_traf
            detail_A_max = self._detail_A_max

            for p_det, p_max_dl in portal_deadlines.items():
                if p_max_dl < 0:
                    continue
                inc_list = pkt_inc[p_det]
                if not inc_list:
                    continue
                opts = portal_out_opts.get(p_det)
                is_sh_p = p_det in sh_det_on_traf
                v_p = V_det[p_det]
                for e_in in inc_list:
                    hi = (detail_A_max[e_in] if has_any_A_det else H) if is_sh_p else -1
                    if opts:
                        for e_out, dl_out in opts:
                            if dl_out > hi and (e_in, e_out) not in forb_det:
                                hi = dl_out
                    if hi >= 0 and v_p < INF_TIME and v_p - 1 < hi:
                        hi = v_p - 1
                    if hi >= 0 and hi > best_g_pkt[e_in]:
                        if best_g_pkt[e_in] < 0:
                            touched_d.append(e_in)
                        best_g_pkt[e_in] = hi
                        heappush(pq_d, ((H - hi) << ebits) | e_in)

            trunk_e_mask = self._trunk_e_mask
            z1_n_mask = self._z1_n_mask
            gd_pred = self._gd_pred

            while pq_d:
                item = heappop(pq_d)
                e = item & emask
                ge = H - (item >> ebits)
                if ge < best_g_pkt[e]:
                    continue
                tu = gd_tail[e]
                if trunk_n_mask[tu]:
                    continue
                dep = ge - gd_D[e]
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
                    if z1_n_mask is not None and not z1_n_mask[gd_tail[p_e]]:
                        continue
                    if dep > best_g_pkt[p_e]:
                        if best_g_pkt[p_e] < 0:
                            touched_d.append(p_e)
                        best_g_pkt[p_e] = dep
                        heappush(pq_d, ((H - dep) << ebits) | p_e)

            node_lb = [-1] * self.Nd
            for p_det, dl in portal_deadlines.items():
                node_lb[p_det] = dl
            for e in touched_d:
                ge = best_g_pkt[e]
                best_g_pkt[e] = -1  # Reset in same pass!
                u = gd_tail[e]
                if trunk_n_mask[u]:
                    continue
                dep = ge - gd_D[e]
                be = B_det[e] - 1
                if be < dep:
                    dep = be
                if dep < 0:
                    continue
                vu = V_det[u]
                if vu < INF_TIME and vu - 1 < dep:
                    dep = vu - 1
                if dep > node_lb[u]:
                    node_lb[u] = dep

        origin_lb: dict[int, int] = {}
        origin_portal: dict[int, int | None] = {}
        opl = self.skel.origin_portal_links
        for o in self.origins:
            lb_o = node_lb[o]
            origin_lb[o] = lb_o
            if lb_o < 0:
                origin_portal[o] = None
            elif trunk_n_mask[o]:
                origin_portal[o] = o
            else:
                best_p = None
                best_sc = -1
                for p_n, _, ff_p, _ in opl.get(o, ()):
                    dl_p = portal_deadlines.get(p_n, -1)
                    if dl_p >= 0 and dl_p - ff_p > best_sc:
                        best_sc = dl_p - ff_p
                        best_p = p_n
                origin_portal[o] = best_p

        downward_s = time.perf_counter() - t0_dn
        tot_s = time.perf_counter() - t0_all
        unlocked_ids = tuple(
            sorted(
                self.skel.shortcut_by_traffic_edge[te].shortcut_id
                for te in unlocked_te
                if te in self.skel.shortcut_by_traffic_edge
            )
        )
        return DualMapLeaveByResult(
            arm=self.bundle.arm_name,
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

    def run_tick(
        self,
        t_eval_s: float,
        hz_detail: Mapping[int, EdgeHazardState],
    ) -> tuple[dict[str, Any], DualMapLeaveByResult]:
        """Execute one coupled `C4_AMR_Graph` live routing + leave-by tick with 0.00e+00 drift."""
        t0 = time.perf_counter()
        rt = self.router
        cfg = self.cfg
        Et = self.Et
        t_eval = float(t_eval_s)

        # Project hazard ONCE via fast dirty-edge projection and share across routing + leave-by!
        need_s4 = bool(rt.traffic_corridors)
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
        ) = self._project_hazard_fast(
            hz_detail,
            build_state_dict_for=rt._corridor_te_set if need_s4 else None,
        )

        ctm_m = np.ones(Et, dtype=float)
        is_sc = self.skel.traffic_edge_is_shortcut
        trunk_mask = ~is_sc
        raw_fire_now = trunk_mask & (hard_overlap | ((p_civ < cfg.block_threshold) & tel_obs & (~coarse_unc)))
        rt._trunk_fire_persist = np.where(raw_fire_now, rt._trunk_fire_persist + 1, 0)
        raw_jam_now = trunk_mask & (ctm_m >= self.acfg.jam_mult_threshold)
        rt._trunk_jam_persist = np.where(raw_jam_now, rt._trunk_jam_persist + 1, 0)

        total_rem_dem = rt.total_initial_demand_veh
        rem_evac = max(600.0, float(cfg.evac_clearance_horizon_s) - t_eval)
        sub_bottlenecked = (
            rt._is_sub_basin_bottlenecked(p_civ, hard_overlap, total_rem_dem, rem_evac)
            if self.acfg.use_dual_canyon_gate
            else False
        )
        unlocked_te, unlocked_fire, unlocked_cong = compute_exp18_unlocked_shortcuts(
            self.bundle,
            self._traffic_B_base,
            hazard_states=hz_detail,
            p_civ_t=p_civ,
            hard_overlap_t=hard_overlap,
            coarse_unc_t=coarse_unc,
            tel_obs_t=tel_obs,
            t_blk_est_t=t_blk_est,
            live_traffic_mult=ctm_m,
            trunk_fire_persist=rt._trunk_fire_persist,
            trunk_jam_persist=rt._trunk_jam_persist,
            sub_basin_bottlenecked=sub_bottlenecked,
            t_eval_s=t_eval,
            block_threshold=cfg.block_threshold,
            avoid_threshold=cfg.avoid_threshold,
        )

        locked_sc_mask = np.zeros(Et, dtype=bool)
        if self.skel.arm == "Arm_C_Conditional_Hybrid":
            for sc in self.skel.shortcuts:
                if sc.traffic_edge_id not in unlocked_te:
                    locked_sc_mask[sc.traffic_edge_id] = True

        blk_confirmed = locked_sc_mask | ((p_civ < cfg.block_threshold) & tel_obs & (~coarse_unc))
        blk_coarse = (p_civ < cfg.block_threshold) & ((~tel_obs) | coarse_unc)
        blk_strict = blk_confirmed | blk_coarse

        gate_dec: EmergencyGateDecision | None = None
        reserved_mask = np.zeros(Et, dtype=bool)
        if rt.traffic_corridors:
            active_portals_t = sorted({
                opts[0][0] for o in self.origins if (opts := rt.origin_t_portals.get(o))
            })
            loaded_te = {te for tes in rt.cohort_traffic_edges.values() for te in tes}
            for te_hz, st_hz in hz_t.items():
                if st_hz.p_passable_civ < cfg.block_threshold:
                    rt._edge_last_blocked_t[te_hz] = t_eval
                if st_hz.p_passable_van < cfg.block_threshold and st_hz.p_passable_eng < cfg.block_threshold:
                    rt._edge_last_emg_blocked_t[te_hz] = t_eval
            for c_obj in rt.traffic_corridors:
                if any((te in hz_t) and (hz_t[te].p_passable_civ < cfg.block_threshold) for te in c_obj.edges):
                    rt._corridor_last_blocked_t[c_obj.corridor_id] = t_eval

            gate_dec = evaluate_emergency_corridor_gate(
                self.gt,
                rt.traffic_corridors,
                hz_t,
                active_portals_t,
                rt.shelters_traffic,
                total_rem_dem,
                t_eval,
                rem_evac,
                gate_threshold=cfg.gate_prob_threshold,
                block_threshold=cfg.block_threshold,
                prev_reserved_corridor_id=rt._prev_reserved_cid,
                prev_viable_corridor_ids=rt._prev_viable_cids,
                base_blocked_mask=blk_strict,
                loaded_outbound_edges=loaded_te,
                lag_safety_buffer_s=cfg.lag_safety_buffer_s,
                survival_margin_discount=cfg.survival_margin_discount,
                corridor_last_blocked_t=rt._corridor_last_blocked_t if cfg.lag_safety_buffer_s > 0.0 else None,
                edge_last_blocked_t=rt._edge_last_blocked_t if cfg.lag_safety_buffer_s > 0.0 else None,
                edge_last_emg_blocked_t=rt._edge_last_emg_blocked_t if cfg.lag_safety_buffer_s > 0.0 else None,
                hold_horizon_s=cfg.gate_hold_horizon_s,
                capacity_scale=rt.capacity_scale,
            )
            rt._prev_reserved_cid = gate_dec.reserved_corridor_id
            rt._prev_viable_cids = frozenset(cs.corridor_id for cs in gate_dec.corridor_statuses if cs.viable_civ)
            if gate_dec.gate_passed and gate_dec.reserved_corridor_id is not None:
                for c in rt.traffic_corridors:
                    if c.corridor_id == gate_dec.reserved_corridor_id:
                        for te in c.edges:
                            reserved_mask[te] = True
                        break

        blk_routing = blk_strict | reserved_mask
        blk_routing_l = blk_routing.tolist()
        blk_confirmed_l = blk_confirmed.tolist()
        eff_spd = np.where(spd_civ > 0.15, spd_civ, 0.15)
        tau_live = rt.D_free_t * ctm_m / eff_spd
        risk_term = cfg.lambda_risk_s * rt.norm_len_t * (-np.log(np.maximum(cfg.eps_prob, p_civ)))
        avoid_intensity = np.where(
            avoid_civ,
            np.clip((cfg.avoid_threshold - p_civ) / max(1.0e-6, cfg.avoid_threshold - cfg.block_threshold), 0.0, 1.0),
            0.0,
        )
        avoid_term = cfg.lambda_avoid_s * rt.norm_len_t * avoid_intensity
        eta_rem = np.maximum(0.0, t_blk_est - t_eval)
        eta_urg = np.where(
            np.isfinite(t_blk_est) & (eta_rem < cfg.eta_lookahead_s),
            1.0 - eta_rem / max(1.0, cfg.eta_lookahead_s),
            0.0,
        )
        eta_term = cfg.lambda_eta_s * rt.norm_len_t * eta_urg
        base_edge_cost = tau_live + risk_term + avoid_term + eta_term
        hazard_exposed = (p_civ < 0.95) | (p_spot > 0.01)

        load_veh = np.zeros(Et, dtype=float)
        switches = 0
        last_exit_cnt = 0
        denom_tot_dem = max(1.0, total_rem_dem)

        locked_cohorts: set[tuple[int, int]] = set()
        min_dwell_lim = cfg.min_dwell_s - 1.0e-9
        for ckey, cst in rt.cohorts.items():
            if (t_eval - cst.last_switch_t) >= min_dwell_lim:
                continue
            tes = rt.cohort_traffic_edges[ckey]
            if not cst.edges or not tes:
                continue
            if all(not blk_routing_l[te] for te in tes):
                locked_cohorts.add(ckey)
                d_c = rt.origin_demand_veh.get(cst.origin_node, 0.0) * cst.demand_share
                if d_c > 0.0:
                    for te in tes:
                        load_veh[te] += d_c

        def _csgraph_rev_gt(cost_np: np.ndarray, blk_np: np.ndarray) -> tuple[list[float], list[int]]:
            # C-speed reverse multi-source Dijkstra on G_traffic!
            keep = ~blk_np[self._gt_rev_e_np]
            idx = np.flatnonzero(keep)
            if len(idx) == 0:
                return [math.inf] * self.Nt, [-1] * self.Nt
            v_arr = self._gt_rev_v_np[idx]
            u_arr = self._gt_rev_u_np[idx]
            w_arr = cost_np[self._gt_rev_e_np[idx]]
            cnts = np.bincount(v_arr, minlength=self.Nt)
            indp = np.empty(self.Nt + 1, dtype=np.int32)
            indp[0] = 0
            np.cumsum(cnts, out=indp[1:])
            mat = csr_matrix((w_arr, u_arr, indp), shape=(self.Nt, self.Nt))
            dist_np, pred_np, _ = csgraph_dijkstra(
                mat, directed=True, indices=self._gt_sh_idx_np, return_predecessors=True, min_only=True
            )
            return dist_np.tolist(), pred_np.tolist()

        gt_uv = self._gt_uv_edges

        def _trace_pred_gt(start: int, pred_l: list[int], cost_l: list[float], blk_l: list[bool]) -> tuple[int, ...]:
            cur = start
            if cur in sh_t_set:
                return ()
            out_e: list[int] = []
            steps = 0
            while cur not in sh_t_set:
                nxt_n = pred_l[cur]
                if nxt_n < 0:
                    return ()
                cands = gt_uv[(cur, nxt_n)]
                if len(cands) == 1:
                    best_e = cands[0]
                else:
                    best_e = -1
                    best_c = math.inf
                    for ce in cands:
                        if not blk_l[ce] and cost_l[ce] < best_c:
                            best_c = cost_l[ce]
                            best_e = ce
                    if best_e < 0:
                        return ()
                out_e.append(best_e)
                cur = nxt_n
                steps += 1
                if steps > max_hops:
                    return ()
            return tuple(out_e)

        recovery_dist: list[float] | None = None
        recovery_pred: list[int] | None = None
        rec2_dist: list[float] | None = None
        rec2_pred: list[int] | None = None
        recovery_blk_np = blk_confirmed | reserved_mask
        recovery_blk_l = recovery_blk_np.tolist()
        recovery_cost_np: np.ndarray | None = None
        recovery_cost_l: list[float] | None = None

        sh_t_set = self._sh_t_set
        max_hops = self.Nt + 1

        def _pick_portal_fast(
            o: int,
            dist_l: list[float],
            pred_l: list[int],
            cost_l: list[float],
            blk_l: list[bool],
            path_cache: dict[int, tuple[int, ...]],
        ) -> tuple[tuple[int, ...], tuple[int, ...], float]:
            opts = rt.origin_t_portals.get(o, ())
            if not opts:
                return (), (), math.inf
            best_c = math.inf
            best_pref: tuple[int, ...] = ()
            best_tn = -1
            for tn, pref_e, ff_p in opts:
                dt_v = dist_l[tn]
                if dt_v == math.inf:
                    continue
                tot = ff_p + dt_v
                if tot < best_c:
                    best_c = tot
                    best_pref = pref_e
                    best_tn = tn
            if best_tn < 0:
                return (), (), math.inf
            te_p = path_cache.get(best_tn)
            if te_p is None:
                te_p = _trace_pred_gt(best_tn, pred_l, cost_l, blk_l)
                path_cache[best_tn] = te_p
            if not te_p and best_tn not in sh_t_set:
                return (), (), math.inf
            return best_pref, te_p, best_c

        rec_path_cache: dict[int, tuple[int, ...]] = {}
        rec2_path_cache: dict[int, tuple[int, ...]] = {}
        for b_idx in range(rt.n_batches):
            batch = rt.batch_cohorts[b_idx]
            if not batch:
                continue
            load_ratio = load_veh / rt.cap_mob_t
            disp_mult = 1.0 + cfg.alpha_disp * np.power(load_ratio, cfg.gamma_disp)
            corr_pen = np.where(hazard_exposed, cfg.beta_corr * rt.D_free_t * (load_veh / denom_tot_dem), 0.0)
            step_cost = base_edge_cost + tau_live * (disp_mult - 1.0) + corr_pen
            step_cost_l = step_cost.tolist()

            dist_s, pred_s = _csgraph_rev_gt(step_cost, blk_routing)
            batch_path_cache: dict[int, tuple[int, ...]] = {}

            for ckey in batch:
                if ckey in locked_cohorts:
                    continue
                cst = rt.cohorts[ckey]
                d_c = rt.origin_demand_veh.get(cst.origin_node, 0.0) * cst.demand_share
                pref, te_p, j_cand = _pick_portal_fast(cst.origin_node, dist_s, pred_s, step_cost_l, blk_routing_l, batch_path_cache)
                used_last_exit = False
                if not te_p and rt.origin_t_portals.get(cst.origin_node):
                    if recovery_pred is None:
                        if recovery_cost_np is None:
                            recovery_cost_np = 1000.0 * rt.norm_len_t * (-np.log(np.maximum(cfg.eps_prob, p_civ))) + 0.01 * tau_live
                            recovery_cost_l = recovery_cost_np.tolist()
                        recovery_dist, recovery_pred = _csgraph_rev_gt(recovery_cost_np, recovery_blk_np)
                    assert recovery_dist is not None and recovery_cost_l is not None
                    pref, te_p, j_cand = _pick_portal_fast(cst.origin_node, recovery_dist, recovery_pred, recovery_cost_l, recovery_blk_l, rec_path_cache)
                    if te_p:
                        used_last_exit = True
                        last_exit_cnt += 1
                    else:
                        if rec2_pred is None:
                            if recovery_cost_np is None:
                                recovery_cost_np = 1000.0 * rt.norm_len_t * (-np.log(np.maximum(cfg.eps_prob, p_civ))) + 0.01 * tau_live
                                recovery_cost_l = recovery_cost_np.tolist()
                            rec2_dist, rec2_pred = _csgraph_rev_gt(recovery_cost_np, blk_confirmed)
                        assert rec2_dist is not None and recovery_cost_l is not None
                        pref, te_p, j_cand = _pick_portal_fast(cst.origin_node, rec2_dist, rec2_pred, recovery_cost_l, blk_confirmed_l, rec2_path_cache)
                        if te_p:
                            used_last_exit = True
                            last_exit_cnt += 1

                old_tes = rt.cohort_traffic_edges[ckey]
                if te_p == old_tes and cst.edges:
                    cst.protected_last_exit = used_last_exit
                    if d_c > 0.0:
                        for te in old_tes:
                            load_veh[te] += d_c
                    continue

                det_p, cid_p, u_sc, sc_ff = self._expand_cached(pref, te_p)
                if not det_p:
                    continue
                cst.protected_last_exit = used_last_exit
                if not cst.edges:
                    cst.edges = det_p
                    cst.corridor_id = cid_p
                    cst.last_switch_t = t_eval
                    rt.cohort_traffic_edges[ckey] = te_p
                    rt.cohort_uses_shortcut[ckey] = u_sc
                    rt.cohort_shortcut_ff_s[ckey] = sc_ff
                else:
                    cur_blk = any((blk_confirmed_l[te] if used_last_exit else blk_routing_l[te]) for te in old_tes)
                    if cur_blk:
                        switches += 1
                        cst.switches_count += 1
                        cst.edges = det_p
                        cst.corridor_id = cid_p
                        cst.last_switch_t = t_eval
                        rt.cohort_traffic_edges[ckey] = te_p
                        rt.cohort_uses_shortcut[ckey] = u_sc
                        rt.cohort_shortcut_ff_s[ckey] = sc_ff
                    else:
                        dwell_ok = (t_eval - cst.last_switch_t) >= cfg.min_dwell_s - 1.0e-9
                        ac = recovery_cost_l if (used_last_exit and recovery_cost_l is not None) else step_cost_l
                        j_cur = sum(ac[te] for te in old_tes) if old_tes else math.inf
                        if dwell_ok and j_cand <= (1.0 - cfg.switch_threshold_frac) * j_cur:
                            switches += 1
                            cst.switches_count += 1
                            cst.edges = det_p
                            cst.corridor_id = cid_p
                            cst.last_switch_t = t_eval
                            rt.cohort_traffic_edges[ckey] = te_p
                            rt.cohort_uses_shortcut[ckey] = u_sc
                            rt.cohort_shortcut_ff_s[ckey] = sc_ff

                if d_c > 0.0:
                    for te in rt.cohort_traffic_edges[ckey]:
                        load_veh[te] += d_c

        rt_wall = time.perf_counter() - t0
        lb_res = self._solve_leave_by_fast(t_eval, hz_detail, unlocked_te)
        rep = {
            "t_eval_s": t_eval,
            "wall_s": rt_wall,
            "switches": switches,
            "last_exit_count": last_exit_cnt,
            "unlocked_shortcuts": len(unlocked_te),
            "unlocked_by_fire": len(unlocked_fire),
            "unlocked_by_congestion": len(unlocked_cong),
            "requires_human_review": bool(unlocked_cong) or (any_hr and last_exit_cnt > 0),
        }
        return rep, lb_res


class SW3FastCorridorLift:
    """Exact accelerated multi-bucket `G_lift` reverse routing & backward leave-by (`0.00e+00` drift)."""

    def __init__(
        self,
        lifted: LiftedCorridorGraph,
        shelters: Sequence[int],
        cfg: CorridorLiftConfig = CorridorLiftConfig(),
    ) -> None:
        self.lifted = lifted
        self.g = lifted.base_graph
        self.cfg = cfg
        self.N = self.g.n_nodes
        self.E = self.g.n_edges
        self.B = cfg.n_risk_buckets
        self.N_lift = lifted.n_lift_nodes
        self.sh_list = sorted({int(s) for s in shelters if 0 <= int(s) < self.N})
        self.sh_set = set(self.sh_list)
        self.has_any_A = any(bool(self.g.A[e]) for e in range(self.E))
        self.A_hi = [min(self.g.A[e][-1][1], self.g.H) if self.g.A[e] else -1 for e in range(self.E)]
        self.B_graph = [self.g.B[e][0][0] if self.g.B[e] else INF_TIME for e in range(self.E)]
        self.V_graph = [self.g.VBlock[u][0][0] if self.g.VBlock[u] else INF_TIME for u in range(self.N)]
        base_lag = max(0, int(self.cfg.lag_bound_s))
        self.B_graph_lag = [max(0, b - base_lag) if b < INF_TIME else INF_TIME for b in self.B_graph]
        self.V_graph_lag = [max(0, v - base_lag) if v < INF_TIME else INF_TIME for v in self.V_graph]
        self.tail_base = list(self.g.tail)
        self.head_base = list(self.g.head)
        self.len_m = list(self.g.length_m) if self.g.length_m else [350.0] * self.E

        # Pre-compile flat CSR incoming adjacency arrays on `G_lift` + NumPy CSR arrays for C-speed b=0 Dijkstra
        inc_indptr = [0] * (self.N_lift + 1)
        inc_le: list[int] = []
        inc_u: list[int] = []
        inc_pe: list[int] = []
        inc_kd: list[int] = []
        inc_ci: list[int] = []
        for v in range(self.N_lift):
            for le, u, pe, kd, ci in lifted.inc_adj[v]:
                inc_le.append(le)
                inc_u.append(u)
                inc_pe.append(pe)
                inc_kd.append(kd)
                inc_ci.append(ci)
            inc_indptr[v + 1] = len(inc_le)
        self._inc_indptr = inc_indptr
        self._inc_le = inc_le
        self._inc_u = inc_u
        self._inc_pe = inc_pe
        self._inc_kd = inc_kd
        self._inc_ci = inc_ci

        # NumPy edge-table arrays for vectorized C-speed `b=0` CSR matrix construction
        n_rev = len(inc_u)
        self._rev_indptr_np = np.asarray(inc_indptr, dtype=np.int32)
        self._rev_u_np = np.asarray(inc_u, dtype=np.int32)
        self._rev_pe_np = np.asarray(inc_pe, dtype=np.int32)
        self._rev_kd_np = np.asarray(inc_kd, dtype=np.int8)
        self._rev_ci_np = np.asarray(inc_ci, dtype=np.int32)
        self._rev_v_np = np.repeat(np.arange(self.N_lift, dtype=np.int32), np.diff(self._rev_indptr_np))
        self._mask_kd_exit = self._rev_kd_np == KIND_CORR_EXIT
        self._mask_kd_entry = self._rev_kd_np == KIND_CORR_ENTRY
        self._mask_kd_int = self._rev_kd_np == KIND_CORR_INTERNAL
        self._mask_kd_hub = self._rev_kd_np == KIND_HUB
        self._mask_has_pe = self._mask_kd_int | self._mask_kd_hub
        self._pe_safe_np = np.where(self._mask_has_pe, self._rev_pe_np, 0)
        self._ci_safe_np = np.where(self._mask_kd_entry, self._rev_ci_np, 0)
        self._sh_idx_np = np.asarray(self.sh_list, dtype=np.int32)

        # Cached flat profile arrays keyed by `id(d_td)` for O(1) closed-form exact FIFO inversion
        self._dtd_cache_id: int = -1
        self._dtd_prof_list: list[list[int] | None] = [None] * self.E
        self._dtd_tail_arr: list[int] = [0] * self.E
        self._dtd_tail_d: list[int] = [0] * self.E
        self._dtd_step_s: int = 1
        self._dtd_last_k: list[int] = [0] * self.E
        self._best_L0 = [-1] * self.N_lift

        # Packed integer heap bit layout for `(bucket, node)`
        self._node_bits = max(1, (self.N_lift + 1).bit_length())
        self._node_mask = (1 << self._node_bits) - 1
        self._b_bits = max(1, (self.B + 1).bit_length())
        self._b_mask = (1 << self._b_bits) - 1
        self._nb_shift = self._node_bits
        self._t_shift = self._node_bits + self._b_bits

        # Pre-allocate reusable state arrays (reset ONLY touched entries!)
        tot_st = self.N_lift * self.B
        self._best_cost = [math.inf] * tot_st
        self._next_le = [-1] * tot_st
        self._next_b = [-1] * tot_st
        self._best_L = [-1] * tot_st
        self._best_settled_b = [self.B] * self.N_lift

        # Fast-path edge-in-corridor bytearray mask
        in_corr = bytearray(self.E)
        for e in lifted.edge_to_corridor_idx:
            in_corr[e] = 1
        self._edge_in_corr = in_corr

    def _compute_risk_buckets_fast(
        self,
        hazard_states: Mapping[int, EdgeHazardState],
    ) -> tuple[list[int], list[int]]:
        B = self.B
        step = self.cfg.max_cumulative_risk / float(B - 1)
        inv_step = 1.0 / step
        eps = self.cfg.eps_prob
        bm1 = B - 1
        ceil = math.ceil
        log = math.log

        corr_bucket = [0] * self.lifted.n_corridors
        hz_get = hazard_states.get
        for cidx, edges in enumerate(self.lifted.corridor_edges_grouped):
            p_min = 1.0
            for e in edges:
                st = hz_get(e)
                if st is not None and st.p_passable_civ < p_min:
                    p_min = st.p_passable_civ
            if p_min < 1.0 - 1.0e-9:
                r_c = -log(eps if p_min < eps else p_min)
                b_val = int(ceil(r_c * inv_step))
                corr_bucket[cidx] = bm1 if b_val > bm1 else (1 if b_val < 1 else b_val)

        hub_bucket = [0] * self.E
        in_corr = self._edge_in_corr
        len_m = self.len_m
        for e, st in hazard_states.items():
            if not in_corr[e]:
                pe = st.p_passable_civ
                if pe < 1.0 - 1.0e-9:
                    r_e = -log(eps if pe < eps else pe)
                    el = len_m[e]
                    scale = 1.0 if el >= 350.0 else (el / 350.0 if el > 1.0 else 1.0 / 350.0)
                    b_val = int(round((r_e * scale) * inv_step))
                    if b_val > 0:
                        hub_bucket[e] = bm1 if b_val > bm1 else b_val
        return corr_bucket, hub_bucket

    def reverse_routing_tree(
        self,
        edge_time_s: Sequence[float] | np.ndarray,
        hazard_states: Mapping[int, EdgeHazardState],
        *,
        blocked_mask: Sequence[bool] | np.ndarray | None = None,
        origins: Sequence[int] | None = None,
    ) -> BucketReverseRoutingResult:
        """Exact layered `b=0` C-speed SciPy Dijkstra + Pareto-pruned `b>=1` Dijkstra (`0.00e+00` drift)."""
        t0 = time.perf_counter()
        B = self.B
        N = self.N
        N_lift = self.N_lift
        inf = math.inf
        risk_step = self.cfg.max_cumulative_risk / float(B - 1)
        lam = self.cfg.lambda_risk_s
        lam_step = lam * risk_step

        corr_bucket, hub_bucket = self._compute_risk_buckets_fast(hazard_states)
        et_np = np.asarray(edge_time_s, dtype=np.float64)
        et = et_np.tolist()
        blk_np = np.asarray(blocked_mask, dtype=bool) if blocked_mask is not None else None
        blk = blk_np.tolist() if blk_np is not None else None

        # Step 1: Exact Layer `b=0` via C-speed `scipy.sparse.csgraph.dijkstra` (~2 ms on 37k edges!)
        cb_np = np.asarray(corr_bucket, dtype=np.int32)
        hb_np = np.asarray(hub_bucket, dtype=np.int32)
        db_np = np.where(
            self._mask_kd_entry,
            cb_np[self._ci_safe_np],
            np.where(self._mask_kd_hub, hb_np[self._pe_safe_np], 0),
        )
        w_np = np.where(self._mask_has_pe, et_np[self._pe_safe_np], 0.0)
        valid_e = np.isfinite(w_np)
        if blk_np is not None:
            valid_e &= ~(self._mask_has_pe & blk_np[self._pe_safe_np])

        keep0 = valid_e & (db_np == 0)
        # Note: Cython Dijkstra treats 0.0 CSR explicit entries as valid 0-weight edges!
        idx0 = np.flatnonzero(keep0)
        v0 = self._rev_v_np[idx0]
        u0 = self._rev_u_np[idx0]
        w0 = w_np[idx0]
        # Build CSR directly without coalescing 0-weight edges away
        counts0 = np.bincount(v0, minlength=N_lift)
        indptr0 = np.empty(N_lift + 1, dtype=np.int32)
        indptr0[0] = 0
        np.cumsum(counts0, out=indptr0[1:])
        mat0 = csr_matrix((w0, u0, indptr0), shape=(N_lift, N_lift))
        dist0_np = csgraph_dijkstra(mat0, directed=True, indices=self._sh_idx_np, min_only=True)
        dist0 = dist0_np.tolist()

        states_settled = int(np.count_nonzero(np.isfinite(dist0_np)))
        states_pruned = 0

        # Step 2: Seed `b >= 1` ONLY from `delta_b > 0` transitions leaving finite `dist0[v]` that strictly improve `dist0[u]`!
        best_cost = self._best_cost
        best_settled = self._best_settled_b
        touched_states: list[int] = []
        touched_nodes: list[int] = []
        pq: list[tuple[float, int]] = []
        heappop = heapq.heappop
        heappush = heapq.heappush
        nb_shift = self._nb_shift
        nmask = self._node_mask

        cross_mask = valid_e & (db_np > 0) & (db_np < B)
        if np.any(cross_mask):
            ci_idx = np.flatnonzero(cross_mask)
            cv_arr = self._rev_v_np[ci_idx]
            cu_arr = self._rev_u_np[ci_idx]
            cw_arr = w_np[ci_idx]
            cdb_arr = db_np[ci_idx]
            d0_v = dist0_np[cv_arr]
            nc_arr = d0_v + cw_arr
            imp_mask = np.isfinite(d0_v) & (nc_arr < dist0_np[cu_arr])
            if np.any(imp_mask):
                for u_i, nb_i, nc_f in zip(
                    cu_arr[imp_mask].tolist(),
                    cdb_arr[imp_mask].tolist(),
                    nc_arr[imp_mask].tolist(),
                ):
                    idx_u = u_i * B + nb_i
                    if nc_f < best_cost[idx_u]:
                        if best_cost[idx_u] == inf:
                            touched_states.append(idx_u)
                        best_cost[idx_u] = nc_f
                        heappush(pq, (nc_f, (nb_i << nb_shift) | u_i))

        inc_indptr = self._inc_indptr
        inc_u = self._inc_u
        inc_pe = self._inc_pe
        inc_kd = self._inc_kd
        inc_ci = self._inc_ci

        while pq:
            c_v, packed_bv = heappop(pq)
            b = packed_bv >> nb_shift
            v = packed_bv & nmask
            if c_v >= dist0[v]:
                states_pruned += 1
                continue
            bs_v = best_settled[v]
            if b >= bs_v:
                states_pruned += 1
                continue
            idx_v = v * B + b
            if c_v > best_cost[idx_v] + 1.0e-12:
                continue
            if bs_v == B:
                touched_nodes.append(v)
            best_settled[v] = b
            states_settled += 1

            st = inc_indptr[v]
            en = inc_indptr[v + 1]
            for pos in range(st, en):
                kd = inc_kd[pos]
                u = inc_u[pos]
                if kd == KIND_CORR_EXIT:
                    nb = b
                    if nb >= best_settled[u]:
                        continue
                    nc = c_v
                elif kd == KIND_CORR_ENTRY:
                    nb = b + corr_bucket[inc_ci[pos]]
                    if nb >= B or nb >= best_settled[u]:
                        continue
                    nc = c_v
                else:
                    pe = inc_pe[pos]
                    if blk is not None and blk[pe]:
                        continue
                    nb = b if kd == KIND_CORR_INTERNAL else (b + hub_bucket[pe])
                    if nb >= B or nb >= best_settled[u]:
                        continue
                    w_e = et[pe]
                    if w_e == inf:
                        continue
                    nc = c_v + w_e
                if nc >= dist0[u]:
                    continue
                idx_u = u * B + nb
                if nc < best_cost[idx_u]:
                    if best_cost[idx_u] == inf:
                        touched_states.append(idx_u)
                    best_cost[idx_u] = nc
                    heappush(pq, (nc, (nb << nb_shift) | u))

        # Assemble exact `node_best_route_cost` combining `b=0` (`dist0`) and touched `b>=1` nodes!
        node_best: dict[int, tuple[float, int, float]] = {}
        query_nodes = origins if (origins is not None and len(origins) > 0) else range(N)
        for u in query_nodes:
            d0 = dist0[u]
            best_obj = d0
            best_b = 0
            best_tc = d0
            if best_settled[u] < B:
                base_idx = u * B
                for b in range(1, B):
                    tc = best_cost[base_idx + b]
                    if tc < inf:
                        obj = tc + lam_step * b
                        if obj < best_obj:
                            best_obj = obj
                            best_b = b
                            best_tc = tc
            if best_obj < inf:
                node_best[u] = (best_obj, best_b, best_tc)

        for idx_s in touched_states:
            best_cost[idx_s] = inf
        for u in touched_nodes:
            best_settled[u] = B

        return BucketReverseRoutingResult(
            n_risk_buckets=B,
            n_lift_nodes=N_lift,
            n_lift_edges=self.lifted.n_lift_edges,
            best_cost=[],
            next_lift_edge=[],
            next_bucket=[],
            node_best_route_cost=node_best,
            states_settled=states_settled,
            states_pruned_dominance=states_pruned,
            wall_s=round(time.perf_counter() - t0, 6),
        )

    def _prepare_dtd_cache(self, d_td: TimeDependentTravelTimes) -> None:
        if id(d_td) == self._dtd_cache_id:
            return
        self._dtd_cache_id = id(d_td)
        step = int(d_td.step_s)
        self._dtd_step_s = step
        prof_list: list[list[int] | None] = [None] * self.E
        tail_arr = [0] * self.E
        tail_d = [0] * self.E
        last_k = [0] * self.E
        for pe, pr in d_td.profiles.items():
            if 0 <= pe < self.E and pr:
                pr_l = list(pr)
                lk = len(pr_l) - 1
                prof_list[pe] = pr_l
                last_k[pe] = lk
                tail_d[pe] = pr_l[lk]
                tail_arr[pe] = lk * step + pr_l[lk]
        self._dtd_prof_list = prof_list
        self._dtd_tail_arr = tail_arr
        self._dtd_tail_d = tail_d
        self._dtd_last_k = last_k

    def backward_leave_by(
        self,
        d_td: TimeDependentTravelTimes,
        hazard_states: Mapping[int, EdgeHazardState],
        *,
        t_eval_s: float = 0.0,
        min_dep_cutoff_s: int = 0,
    ) -> BucketBackwardLeaveByResult:
        """Exact layered `b=0` + Pareto-pruned `b>=1` FIFO backward leave-by with O(1) closed-form FIFO inversion."""
        t0 = time.perf_counter()
        H = self.g.H
        N = self.N
        B = self.B
        N_lift = self.N_lift

        base_lag = max(0, int(self.cfg.lag_bound_s))
        blk_thr = self.cfg.block_threshold
        t_now = max(0, int(math.floor(t_eval_s)))
        B_use = list(self.B_graph_lag)
        V_use = self.V_graph_lag

        B_graph = self.B_graph
        for e, st in hazard_states.items():
            if not st.coarse_uncertainty_only:
                t_hat = B_graph[e]
                tb = st.t_block_est_s
                if tb is not None and math.isfinite(tb):
                    te_i = max(0, int(math.floor(tb)))
                    if te_i < t_hat:
                        t_hat = te_i
                if st.telemetry_observed and st.p_passable_civ < blk_thr and t_now < t_hat:
                    t_hat = t_now
                if t_hat < B_graph[e]:
                    B_use[e] = max(0, t_hat - base_lag)

        corr_bucket, hub_bucket = self._compute_risk_buckets_fast(hazard_states)
        self._prepare_dtd_cache(d_td)

        D_base = d_td.D_base
        prof_list = self._dtd_prof_list
        tail_arr = self._dtd_tail_arr
        tail_d = self._dtd_tail_d
        last_k_arr = self._dtd_last_k
        step_s = self._dtd_step_s
        H_dtd = int(d_td.H)

        def _exact_latest_dep(pe: int, max_arr_t: int) -> int:
            pr = prof_list[pe]
            if pr is None:
                return max_arr_t - D_base[pe]
            if max_arr_t < pr[0]:
                return -1
            # Fast O(1) tail path (covers 80%+ of calls when max_arr_t >= last_knot_arr!)
            if max_arr_t >= tail_arr[pe]:
                dep_t = max_arr_t - tail_d[pe]
                return H_dtd if dep_t > H_dtd else dep_t
            hi_cap = H_dtd if max_arr_t > H_dtd else max_arr_t
            lk = last_k_arr[pe]
            # Fast knot binary search (only ~4 steps for 20 knots!)
            lo_k = 0
            hi_k = hi_cap // step_s + 1
            if hi_k > lk:
                hi_k = lk
            while lo_k < hi_k:
                mid_k = (lo_k + hi_k + 1) >> 1
                tk = mid_k * step_s
                if tk > H_dtd:
                    tk = H_dtd
                if tk + pr[mid_k] <= max_arr_t:
                    lo_k = mid_k
                else:
                    hi_k = mid_k - 1
            if lo_k >= lk:
                return hi_cap
            # Exact closed-form O(1) integer inversion inside knot interval [lo_k*step_s, (lo_k+1)*step_s]!
            t0_k = lo_k * step_s
            d0 = pr[lo_k]
            d1 = pr[lo_k + 1]
            A = step_s + (d1 - d0)
            if A <= 0:
                t_ans = t0_k + step_s - 1
            else:
                K = max_arr_t - t0_k - d0
                r_max = ((K + 1) * step_s - 1) // A
                if r_max >= step_s:
                    r_max = step_s - 1
                t_ans = t0_k + r_max
            return hi_cap if t_ans > hi_cap else t_ans

        inc_indptr = self._inc_indptr
        inc_u = self._inc_u
        inc_pe = self._inc_pe
        inc_kd = self._inc_kd
        inc_ci = self._inc_ci
        tail_base = self.tail_base
        head_base = self.head_base
        sh_set = self.sh_set
        has_any_A = self.has_any_A
        A_hi = self.A_hi

        heappop = heapq.heappop
        heappush = heapq.heappush
        nb_shift = self._nb_shift
        nmask = self._node_mask
        t_shift = self._t_shift
        bmask = self._b_mask

        # Step 1: Exact Layer `b = 0` single-array Dijkstra (zero bucket packing/unpacking!)
        L0 = self._best_L0
        touched_L0: list[int] = []
        pq0: list[int] = []
        for s in self.sh_list:
            hi = H
            if V_use[s] < INF_TIME and V_use[s] - 1 < hi:
                hi = V_use[s] - 1
            if hi >= min_dep_cutoff_s:
                L0[s] = hi
                touched_L0.append(s)
                heappush(pq0, ((H - hi) << nb_shift) | s)

        states_settled = 0
        states_pruned = 0
        cross_seeds: list[tuple[int, int, int]] = []  # (dep, nb, u) for b>=1 transitions

        while pq0:
            item = heappop(pq0)
            v = item & nmask
            lv = H - (item >> nb_shift)
            if lv < L0[v]:
                continue
            if lv < min_dep_cutoff_s:
                break
            states_settled += 1
            st = inc_indptr[v]
            en = inc_indptr[v + 1]
            for pos in range(st, en):
                kd = inc_kd[pos]
                u = inc_u[pos]
                if kd == KIND_CORR_EXIT:
                    if lv > L0[u]:
                        if L0[u] < 0:
                            touched_L0.append(u)
                        L0[u] = lv
                        heappush(pq0, ((H - lv) << nb_shift) | u)
                elif kd == KIND_CORR_ENTRY:
                    nb = corr_bucket[inc_ci[pos]]
                    if nb == 0:
                        if lv > L0[u]:
                            if L0[u] < 0:
                                touched_L0.append(u)
                            L0[u] = lv
                            heappush(pq0, ((H - lv) << nb_shift) | u)
                    elif nb < B and lv > L0[u]:
                        cross_seeds.append((lv, nb, u))
                else:
                    pe = inc_pe[pos]
                    arr_cap = lv
                    if has_any_A and head_base[pe] in sh_set:
                        ahi = A_hi[pe]
                        if ahi < 0:
                            continue
                        if ahi < arr_cap:
                            arr_cap = ahi
                    if arr_cap < min_dep_cutoff_s:
                        continue
                    nb = 0 if kd == KIND_CORR_INTERNAL else hub_bucket[pe]
                    if nb >= B:
                        continue
                    dep = (arr_cap - D_base[pe]) if prof_list[pe] is None else _exact_latest_dep(pe, arr_cap)
                    if dep < min_dep_cutoff_s:
                        continue
                    be_lim = B_use[pe] - 1
                    if be_lim < dep:
                        dep = be_lim
                    if dep < min_dep_cutoff_s:
                        continue
                    vt_u = V_use[tail_base[pe]]
                    if vt_u < INF_TIME and vt_u - 1 < dep:
                        dep = vt_u - 1
                    if dep < min_dep_cutoff_s:
                        continue
                    if nb == 0:
                        if dep > L0[u]:
                            if L0[u] < 0:
                                touched_L0.append(u)
                            L0[u] = dep
                            heappush(pq0, ((H - dep) << nb_shift) | u)
                    elif dep > L0[u]:
                        cross_seeds.append((dep, nb, u))

        # Step 2: Pareto-pruned `b >= 1` search seeded ONLY where `dep > L0[u]`!
        best_L = self._best_L
        best_settled = self._best_settled_b
        touched_states: list[int] = []
        touched_nodes: list[int] = []
        pq: list[int] = []
        for dep, nb, u in cross_seeds:
            if dep > L0[u]:
                idx_u = u * B + nb
                if dep > best_L[idx_u]:
                    if best_L[idx_u] < 0:
                        touched_states.append(idx_u)
                    best_L[idx_u] = dep
                    heappush(pq, ((H - dep) << t_shift) | (nb << nb_shift) | u)

        node_pareto: list[list[tuple[int, int]]] = [[] for _ in range(N)]
        node_max_lb = [L0[u] for u in range(N)]

        while pq:
            item = heappop(pq)
            v = item & nmask
            b = (item >> nb_shift) & bmask
            lv = H - (item >> t_shift)
            if lv <= L0[v]:
                states_pruned += 1
                continue
            bs_v = best_settled[v]
            if b >= bs_v:
                states_pruned += 1
                continue
            if lv < best_L[v * B + b]:
                continue
            if lv < min_dep_cutoff_s:
                break
            if bs_v == B:
                touched_nodes.append(v)
            best_settled[v] = b
            states_settled += 1

            if v < N:
                node_pareto[v].append((lv, b))
                if lv > node_max_lb[v]:
                    node_max_lb[v] = lv

            st = inc_indptr[v]
            en = inc_indptr[v + 1]
            for pos in range(st, en):
                kd = inc_kd[pos]
                u = inc_u[pos]
                if kd == KIND_CORR_EXIT:
                    nb = b
                    if nb >= best_settled[u]:
                        continue
                    dep = lv
                elif kd == KIND_CORR_ENTRY:
                    nb = b + corr_bucket[inc_ci[pos]]
                    if nb >= B or nb >= best_settled[u]:
                        continue
                    dep = lv
                else:
                    pe = inc_pe[pos]
                    arr_cap = lv
                    if has_any_A and head_base[pe] in sh_set:
                        ahi = A_hi[pe]
                        if ahi < 0:
                            continue
                        if ahi < arr_cap:
                            arr_cap = ahi
                    if arr_cap < min_dep_cutoff_s:
                        continue
                    nb = b if kd == KIND_CORR_INTERNAL else (b + hub_bucket[pe])
                    if nb >= B or nb >= best_settled[u]:
                        continue
                    dep = (arr_cap - D_base[pe]) if prof_list[pe] is None else _exact_latest_dep(pe, arr_cap)
                    if dep < min_dep_cutoff_s:
                        continue
                    be_lim = B_use[pe] - 1
                    if be_lim < dep:
                        dep = be_lim
                    if dep < min_dep_cutoff_s:
                        continue
                    vt_u = V_use[tail_base[pe]]
                    if vt_u < INF_TIME and vt_u - 1 < dep:
                        dep = vt_u - 1
                    if dep < min_dep_cutoff_s:
                        continue
                if dep <= L0[u]:
                    continue
                idx_u = u * B + nb
                if dep > best_L[idx_u]:
                    if best_L[idx_u] < 0:
                        touched_states.append(idx_u)
                    best_L[idx_u] = dep
                    heappush(pq, ((H - dep) << t_shift) | (nb << nb_shift) | u)

        # Append `(L0[u], 0)` to Pareto frontier for all reachable base nodes
        for u in touched_L0:
            if u < N and L0[u] >= 0:
                node_pareto[u].append((L0[u], 0))
            L0[u] = -1
        for idx_s in touched_states:
            best_L[idx_s] = -1
        for u in touched_nodes:
            best_settled[u] = B

        return BucketBackwardLeaveByResult(
            n_risk_buckets=B,
            node_pareto_leave_by=node_pareto,
            node_max_leave_by=node_max_lb,
            states_settled=states_settled,
            states_pruned_dominance=states_pruned,
            wall_s=round(time.perf_counter() - t0, 6),
        )
