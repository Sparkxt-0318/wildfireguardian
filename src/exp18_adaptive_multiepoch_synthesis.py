"""Experiment 18 (Capstone): Adaptive Multi-Epoch Dual-Map Synthesis (`Arm_C+` & `AMR-Graph`)
and 3-Regime Environmental Escape-Margin Diagnostic Bracket.

Builds strictly on top of read-only upstream `src/exp17_dual_map_coupling.py` and
`src/exp16_reachability_and_traffic_shift.py` with ZERO edits to any frozen module and
ZERO Layer 1/2 wildfire physics imports (AST-pure Layer 3).

Implements the pre-registered factorial ablation (`results_exp18/PROTOCOL_EXP18_CAPSTONE.md`):
  - `C0_ArmC_Baseline`: Exp 17 `Arm_C_Conditional_Hybrid` (static t=0 trunk, 1-hop fire gate).
  - `C1_MultiEpoch_Trunk`: `C0` + causal K_epoch=4 post-burn backup trunk union & off-trunk
    shelter-feeder connectors.
  - `C2_MultiHop_CC`: `C1` + exact O(|V_t| + |E_t|) iterative connected-component reachability
    closure for multi-hop rural/corridor cut recovery.
  - `C3_ArmC_Plus`: `C2` + universal Dual Fire-OR-Severe-Canyon-Bottleneck Gate with 2-tick
    `M03` halo persistence & mandatory `human review` escalation on congestion activation.
  - `C4_AMR_Graph`: `C3` + 3-Zone Spatial Adaptive Mesh Refinement (`AMR-Graph` Zone 1 focused
    downward reachability + exact sparse active-set `AMR-CTM` Zones 2/3 with < 1e-12 mass error
    and < 1e-9 numerical drift vs. dense `C3`).

Plus Pillar 3: Multi-Model Diagnostic Bracket (`L_free`, `L_flow`, `L_CTM_dual`) classifying
every feasible community/origin into Regime I (Fire-Front/Topographic-Standoff Limited),
Regime II (Corridor-Throat Capacity Limited), or Regime III (Queue-Spillback & Merge-Gridlock
Limited).

All outputs are strictly model outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import heapq
import math
import time
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

import numpy as np

from .ctm_traffic import (
    CTM_DT_S,
    MAX_CTM_SLOWDOWN_MULT,
    TARGET_CELL_LENGTH_M,
    WAVE_RATIO_W_OVER_VF,
    TimeDependentTravelTimes,
    _scurve_departure_weights,
    enforce_fifo_knots,
)
from .dynamic_router import (
    VALID_STRATEGIES,
    CohortRouteState,
    DynamicEvacuationRouter,
    EmergencyGateDecision,
    ExitCorridor,
    RouterConfig,
    SharedDynamicCTMNetwork,
    StrategySimulationResult,
    _reachable_from_shelters,
    _reverse_multi_source_dijkstra,
    _trace_path,
    _verify_fifo_strict,
    build_shared_dynamic_ctm_network,
    edge_capacity_vps,
    edge_lanes,
    enumerate_exit_corridors,
    evaluate_emergency_corridor_gate,
)
from .exp17_dual_map_coupling import (
    RESIDENTIAL_CLASSES,
    DualMapLeaveByResult,
    DualMapReplayResult,
    DualMapTrafficSkeleton,
    JointFlowTimingResult,
    MacroShortcut,
    _arm_c_unlocked_shortcuts,
    _chain_latest_dep_fifo,
    _discover_topological_shared_trunk,
    _project_hazard_arrays_to_traffic,
    build_dual_map_skeleton,
    build_master_ref_full_ctm_network,
    compute_exact_chain_block_s,
    solve_exact_full_leave_by,
    solve_joint_te_max_flow,
)
from .hazard_interface import EdgeHazardState, count_monotonicity_violations
from .model import INF_TIME, DynamicGraph
from .traffic_contraflow import POLICE_EMERGENCY_LANE_FACTOR

EXP18_ARMS: tuple[str, ...] = (
    "C0_ArmC_Baseline",
    "C1_MultiEpoch_Trunk",
    "C2_MultiHop_CC",
    "C3_ArmC_Plus",
    "C4_AMR_Graph",
)
EXP18_ALL_COMPARATORS: tuple[str, ...] = (
    "Ref_Full",
    "Arm_B_Macro_Shortcuts",
) + EXP18_ARMS

ALLEY_ONLY_CLASSES: frozenset[str | None] = frozenset({"service", "track", "path"})
COLLECTOR_MIN_CAP_VPS: float = 0.24
CONGESTION_JAM_MULT_THR: float = 2.5
CONGESTION_SEVERE_IMMEDIATE_MULT_THR: float = 3.5
CONGESTION_FIRE_LOOKAHEAD_S: float = float(INF_TIME)
REGIME_SHIFT_THRESHOLD_MIN: float = 15.0


# ---------------------------------------------------------------------------
# 1. Configuration & Extended Result Data Structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Exp18ArmConfig:
    """Factor flags governing each arm in the pre-registered `C0 -> C1 -> C2 -> C3 -> C4_AMR` ladder."""

    arm_name: str
    use_multiepoch_trunk: bool = False
    use_multihop_cc_unlock: bool = False
    use_dual_canyon_gate: bool = False
    use_m03_persistence: bool = False
    use_amr_zones: bool = False
    k_epochs: int = 4
    fire_persist_ticks: int = 2
    jam_mult_threshold: float = CONGESTION_JAM_MULT_THR
    jam_persist_ticks: int = 1
    collector_min_cap_vps: float = COLLECTOR_MIN_CAP_VPS


ARM_CONFIGS: dict[str, Exp18ArmConfig] = {
    "Arm_B_Macro_Shortcuts": Exp18ArmConfig(arm_name="Arm_B_Macro_Shortcuts"),
    "C0_ArmC_Baseline": Exp18ArmConfig(
        arm_name="C0_ArmC_Baseline",
        use_multiepoch_trunk=False,
        use_multihop_cc_unlock=False,
        use_dual_canyon_gate=False,
        use_m03_persistence=False,
        use_amr_zones=False,
    ),
    "C1_MultiEpoch_Trunk": Exp18ArmConfig(
        arm_name="C1_MultiEpoch_Trunk",
        use_multiepoch_trunk=True,
        use_multihop_cc_unlock=False,
        use_dual_canyon_gate=False,
        use_m03_persistence=False,
        use_amr_zones=False,
    ),
    "C2_MultiHop_CC": Exp18ArmConfig(
        arm_name="C2_MultiHop_CC",
        use_multiepoch_trunk=True,
        use_multihop_cc_unlock=True,
        use_dual_canyon_gate=False,
        use_m03_persistence=False,
        use_amr_zones=False,
    ),
    "C3_ArmC_Plus": Exp18ArmConfig(
        arm_name="C3_ArmC_Plus",
        use_multiepoch_trunk=True,
        use_multihop_cc_unlock=True,
        use_dual_canyon_gate=True,
        use_m03_persistence=True,
        use_amr_zones=False,
    ),
    "C4_AMR_Graph": Exp18ArmConfig(
        arm_name="C4_AMR_Graph",
        use_multiepoch_trunk=True,
        use_multihop_cc_unlock=True,
        use_dual_canyon_gate=True,
        use_m03_persistence=True,
        use_amr_zones=True,
    ),
}


@dataclass
class Exp18SkeletonBundle:
    """Wraps a `DualMapTrafficSkeleton` with Exp 18 factor metadata and Zone-1 pocket masks."""

    arm_name: str
    arm_cfg: Exp18ArmConfig
    skel: DualMapTrafficSkeleton
    multiepoch_meta: dict[str, Any] = field(default_factory=dict)
    # Precomputed shortcut collector/connector flags & Zone-1 pocket node mask
    shortcut_is_collector_grade: dict[int, bool] = field(default_factory=dict)
    zone1_detail_node_mask: bytearray = field(default_factory=bytearray)
    zone1_pocket_inc: list[list[int]] = field(default_factory=list)
    n_zone1_pockets: int = 0
    n_zone1_nodes: int = 0


@dataclass
class AMRZoneSnapshot:
    """Spatial snapshot of the 3 concurrent AMR zones at peak evacuation."""

    t_snapshot_s: int
    n_total_detail_edges: int
    n_zone1_detail_edges: int
    n_zone2_active_cells: int
    n_zone3_dormant_cells: int
    n_total_ctm_cells: int
    mean_zone2_active_cell_frac: float
    peak_zone2_active_cell_frac: float
    ctm_core_step_wall_s: float
    # Edge IDs in G_detail for cartographic plotting (fig4)
    zone1_detail_edges: tuple[int, ...] = ()
    zone2_detail_edges: tuple[int, ...] = ()
    zone3_detail_edges: tuple[int, ...] = ()


@dataclass
class Exp18ReplayResult:
    """Identical-physics `Ref_Full` replay output enriched with Exp 18 gating & AMR diagnostics."""

    replay: DualMapReplayResult
    fire_unlock_ticks: int = 0
    congestion_unlock_ticks: int = 0
    congestion_human_review_ticks: int = 0
    amr_ctm_enabled: bool = False
    ctm_core_step_wall_s: float = 0.0
    amr_snapshot: AMRZoneSnapshot | None = None


# ---------------------------------------------------------------------------
# 2. Factor C1: Multi-Epoch Post-Burn Backup Trunk Union & Shelter Connectors
# ---------------------------------------------------------------------------

def _forward_multi_source_dijkstra_detail(
    g: DynamicGraph,
    sources: Sequence[int],
    edge_costs: np.ndarray,
    blocked: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Forward multi-source Dijkstra on `g` returning `(dist, prev_edge)` per node."""
    N = g.n_nodes
    dist = np.full(N, math.inf, dtype=float)
    prev_e = np.full(N, -1, dtype=np.int64)
    pq: list[tuple[float, int]] = []
    for s in sources:
        si = int(s)
        if 0 <= si < N and dist[si] > 0.0:
            dist[si] = 0.0
            heapq.heappush(pq, (0.0, si))
    out_adj = g.out
    head = g.head
    heappop = heapq.heappop
    heappush = heapq.heappush
    while pq:
        d, u = heappop(pq)
        if d > dist[u]:
            continue
        for e in out_adj[u]:
            if blocked[e]:
                continue
            v = head[e]
            nd = d + float(edge_costs[e])
            if nd < dist[v]:
                dist[v] = nd
                prev_e[v] = e
                heappush(pq, (nd, v))
    return dist, prev_e


def discover_multiepoch_backup_trunk(
    g_detail: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    base_trunk_edges: set[int] | None = None,
    corridors: Sequence[ExitCorridor] | None = None,
    extra_monitor_edges: Sequence[int] | None = None,
    background_corridor_paths: Mapping[int, Sequence[int]] | None = None,
    k_epochs: int = 4,
    discrete_shelter_cap: int = 32,
) -> tuple[set[int], dict[str, Any]]:
    """Factor `C1`: Multi-Epoch Post-Burn Backup Trunk Union + Off-Trunk Shelter Connectors.

    1. Starts from Exp 17's `t = 0` topological shared trunk `E_trunk^{(0)}`.
    2. Connects off-trunk evacuation shelters (`|sh_list| <= 32` or any shelter serving >= 1
       origin across `t = 0` or post-burn epochs) via shortest arterial-preferring connectors
       from `V_trunk` into `E_trunk` (recovering Palisades' 5 off-trunk shelters while avoiding
       unused boundary tracks on Camp Fire's 322 perimeter nodes).
    3. Extracts `k_epochs` (default 4) causal fire-blocking epochs `{q25, q50, q75, q100}` from
       finite blocking times on `E_trunk^{(0)}` (falling back to horizon slices if needed). At each
       epoch `tau_k`, identifies origins still shelter-reachable on `G_detail` yet severed from
       shelters on the current `E_trunk`, and unions the non-residential backup highway backbone
       (plus minimal shelter-access suffix) into `E_trunk`.

    Zero per-fire tuning; strictly preserves `E_trunk^{(0)} subseteq E_trunk^{(C1)}`.
    """
    t0 = time.perf_counter()
    N = g_detail.n_nodes
    E = g_detail.n_edges
    H = g_detail.H
    sh_list = sorted({int(s) for s in shelters if 0 <= int(s) < N})
    sh_set = set(sh_list)
    origins = sorted(
        int(o) for o, d in origin_veh.items() if float(d) > 0.0 and 0 <= int(o) < N and int(o) not in sh_set
    )
    if not origins or not sh_list or E == 0:
        return set(), {"base_edges": 0, "final_edges": 0, "epochs_s": []}

    if base_trunk_edges is not None:
        e_trunk: set[int] = set(base_trunk_edges)
    else:
        e_trunk = _discover_topological_shared_trunk(
            g_detail,
            origin_veh,
            sh_list,
            corridors=corridors,
            extra_monitor_edges=extra_monitor_edges,
            background_corridor_paths=background_corridor_paths,
        )
    n_base = len(e_trunk)

    D_free = np.maximum(1.0, np.asarray(g_detail.D, dtype=float))
    cls = g_detail.edge_classes or [None] * E
    has_nonres = any(cls[e] not in RESIDENTIAL_CLASSES for e in range(E))
    art_w = np.array(
        [1.0 if (not has_nonres or cls[e] not in RESIDENTIAL_CLASSES) else 2.5 for e in range(E)],
        dtype=float,
    )
    B_start = np.array([g_detail.B[e][0][0] if g_detail.B[e] else INF_TIME for e in range(E)], dtype=np.int64)
    V_start = np.array([g_detail.VBlock[u][0][0] if g_detail.VBlock[u] else INF_TIME for u in range(N)], dtype=np.int64)
    tail_arr = np.asarray(g_detail.tail, dtype=np.int64)
    head_arr = np.asarray(g_detail.head, dtype=np.int64)

    def _add_edge_with_nonres_rev(ei: int) -> None:
        e_trunk.add(ei)
        rv = g_detail.reverse_edge[ei]
        if rv is not None and 0 <= rv < E:
            if (not has_nonres) or (cls[rv] not in RESIDENTIAL_CLASSES):
                e_trunk.add(int(rv))

    # --- Part A: Off-trunk shelter-feeder connectors ---
    trunk_nodes: set[int] = set()
    for e in e_trunk:
        trunk_nodes.add(g_detail.tail[e])
        trunk_nodes.add(g_detail.head[e])

    # Identify active target shelters to attach if off-trunk
    no_blk = np.zeros(E, dtype=bool)
    _, nxt_t0 = _reverse_multi_source_dijkstra(g_detail, sh_list, D_free, no_blk)
    served_shelters_t0: set[int] = set()
    for o in origins:
        p0 = _trace_path(g_detail, o, nxt_t0, sh_set)
        if p0:
            served_shelters_t0.add(g_detail.head[p0[-1]])

    if len(sh_list) <= discrete_shelter_cap:
        target_shelters = list(sh_list)
    else:
        target_shelters = sorted(served_shelters_t0)

    off_trunk_shelters = [s for s in target_shelters if s not in trunk_nodes]
    n_shelter_edges_added = 0
    n_shelters_attached = 0
    if off_trunk_shelters and trunk_nodes:
        dist_f, prev_e = _forward_multi_source_dijkstra_detail(
            g_detail, sorted(trunk_nodes), D_free * art_w, no_blk
        )
        for s in off_trunk_shelters:
            if not math.isfinite(dist_f[s]):
                continue
            cur = s
            path_rev: list[int] = []
            seen: set[int] = set()
            while cur not in trunk_nodes and prev_e[cur] >= 0 and cur not in seen:
                seen.add(cur)
                ep = int(prev_e[cur])
                path_rev.append(ep)
                cur = g_detail.tail[ep]
            if cur in trunk_nodes and path_rev:
                before = len(e_trunk)
                for ep in path_rev:
                    _add_edge_with_nonres_rev(ep)
                n_shelter_edges_added += len(e_trunk) - before
                n_shelters_attached += 1

    # --- Part B: Multi-Epoch Post-Burn Backup Trunk Union ---
    # Select causal quantiles from finite blocking times on the base trunk (including post-last-block)
    trk_blks = sorted({int(B_start[e]) for e in e_trunk if 0 < int(B_start[e]) < H})
    epochs_s: list[int] = []
    if len(trk_blks) >= max(2, k_epochs):
        qs = np.linspace(1.0 / float(k_epochs), 1.0, num=k_epochs)
        raw_ep = [min(H - 1, int(round(float(np.quantile(trk_blks, q)))) + 1) for q in qs]
        epochs_s = sorted({t for t in raw_ep if 0 < t < H})
    elif trk_blks:
        raw_ep = sorted({min(H - 1, t + 1) for t in trk_blks})
        # Also include mid/late horizon slices if fewer than k_epochs
        for frac in (0.25, 0.50, 0.75, 0.90):
            cand = int(round(H * frac))
            if 0 < cand < H:
                raw_ep.append(cand)
        epochs_s = sorted(set(raw_ep))[: max(k_epochs, 4)]
    else:
        all_blks = sorted({int(B_start[e]) for e in range(E) if 0 < int(B_start[e]) < H})
        if all_blks:
            qs = np.linspace(1.0 / float(k_epochs), 1.0, num=k_epochs)
            epochs_s = sorted({min(H - 1, int(round(float(np.quantile(all_blks, q)))) + 1) for q in qs if 0 < H - 1})

    n_epoch_edges_added = 0
    n_severed_origins_rescued = 0
    epoch_diag: list[dict[str, Any]] = []

    for tau_k in epochs_s:
        blk_k = (B_start <= tau_k) | (V_start[tail_arr] <= tau_k) | (V_start[head_arr] <= tau_k)
        dist_full_k, nxt_full_k = _reverse_multi_source_dijkstra(g_detail, sh_list, D_free * art_w, blk_k)

        # Check which origins can still reach a shelter at tau_k using current e_trunk + pocket ingress
        in_trk = np.zeros(E, dtype=bool)
        if e_trunk:
            in_trk[list(e_trunk)] = True
        blk_trk_k = blk_k | (~in_trk)
        dist_trk_k, _ = _reverse_multi_source_dijkstra(g_detail, sh_list, D_free, blk_trk_k)
        live_trk_k = [u for u in range(N) if math.isfinite(dist_trk_k[u])]
        live_trk_set = set(live_trk_k)

        if live_trk_k:
            # Block non-live shelters so pocket ingress cannot bypass e_trunk directly to an off-trunk shelter
            blk_pkt_k = blk_k | in_trk | np.array(
                [head_arr[e] in sh_set and int(head_arr[e]) not in live_trk_set for e in range(E)],
                dtype=bool,
            )
            dist_via_trk_k, _ = _reverse_multi_source_dijkstra(g_detail, live_trk_k, D_free, blk_pkt_k)
        else:
            dist_via_trk_k = np.full(N, math.inf, dtype=float)

        severed_at_k = [
            o for o in origins if math.isfinite(dist_full_k[o]) and not math.isfinite(dist_via_trk_k[o])
        ]
        before_k = len(e_trunk)
        if severed_at_k:
            for o in severed_at_k:
                p_k = _trace_path(g_detail, o, nxt_full_k, sh_set)
                if not p_k:
                    continue
                # Prefer adding from first non-residential backbone edge onward so origin driveways stay in pockets;
                # if path has no non-residential edge (rural track/residential bridge), add full backup path.
                if has_nonres:
                    first_nonres = next((i for i, e in enumerate(p_k) if cls[e] not in RESIDENTIAL_CLASSES), None)
                else:
                    first_nonres = 0
                start_idx = first_nonres if first_nonres is not None else 0
                for e_add in p_k[start_idx:]:
                    _add_edge_with_nonres_rev(e_add)
                # Verify origin o can reach the newly added backup portal via open non-trunk edges;
                # if p_k[:start_idx] crossed a currently burned trunk node, add the prefix too.
                if start_idx > 0:
                    portal_node = g_detail.tail[p_k[start_idx]]
                    if any(g_detail.head[ep] in live_trk_set for ep in p_k[:start_idx]):
                        for e_add in p_k[:start_idx]:
                            _add_edge_with_nonres_rev(e_add)
            n_severed_origins_rescued += len(severed_at_k)
        added_k = len(e_trunk) - before_k
        n_epoch_edges_added += added_k
        epoch_diag.append({
            "tau_s": int(tau_k),
            "severed_origins_found": len(severed_at_k),
            "edges_added": int(added_k),
        })

    # Recompute final delta relative to base trunk
    meta = {
        "base_trunk_edges": n_base,
        "final_trunk_edges": len(e_trunk),
        "extra_edges_total": len(e_trunk) - n_base,
        "extra_edges_pct_of_detail": round(100.0 * (len(e_trunk) - n_base) / max(1, E), 3),
        "extra_edges_pct_of_base": round(100.0 * (len(e_trunk) - n_base) / max(1, n_base), 2),
        "n_shelters_attached": n_shelters_attached,
        "shelter_connector_edges_added": n_shelter_edges_added,
        "k_epochs_evaluated": len(epochs_s),
        "epochs_s": epochs_s,
        "epoch_edges_added": n_epoch_edges_added,
        "epoch_severed_origin_hits": n_severed_origins_rescued,
        "epoch_details": epoch_diag,
        "wall_s": round(time.perf_counter() - t0, 4),
    }
    return e_trunk, meta


# ---------------------------------------------------------------------------
# 3. Exp 18 Skeleton Builder (Shares Base vs. Multi-Epoch Trunks Cleanly)
# ---------------------------------------------------------------------------

def _decorate_skeleton_bundle(
    arm_name: str,
    arm_cfg: Exp18ArmConfig,
    skel: DualMapTrafficSkeleton,
    origins: Sequence[int],
    multiepoch_meta: dict[str, Any] | None = None,
) -> Exp18SkeletonBundle:
    """Attach shortcut collector-grade metadata and Zone-1 focused pocket masks to a skeleton."""
    gd = skel.g_detail
    N = gd.n_nodes
    E = gd.n_edges
    cls = gd.edge_classes or [None] * E
    orig_set = set(int(o) for o in origins)

    # Precompute collector/connector grade for each Macro-Shortcut (used by C3 congestion gate)
    sc_coll: dict[int, bool] = {}
    for sc in skel.shortcuts:
        all_alley = all(cls[e] in ALLEY_ONLY_CLASSES for e in sc.orig_edges)
        sc_coll[sc.traffic_edge_id] = (not all_alley) and (sc.min_cut_cap_vps >= arm_cfg.collector_min_cap_vps - 1.0e-9)

    # Precompute Zone 1 (Threat-Front & Pickup Interiors) pocket mask for C4_AMR:
    # A residential pocket is in Zone 1 iff it contains >= 1 origin/pickup node OR >= 1 fire-threatened edge (B < H)
    # OR >= 1 fire-threatened interior node (VBlock < H).
    z1_node_mask = bytearray(N)
    for u in skel.trunk_detail_nodes:
        z1_node_mask[u] = 1
    n_z1_pockets = 0
    for pkt in skel.pockets:
        has_orig = bool(pkt.origin_nodes) or any(u in orig_set for u in pkt.interior_nodes)
        has_fire = any(skel._detail_B_base[e] <= gd.H for e in pkt.edges) or any(
            skel._detail_V_base[u] <= gd.H for u in pkt.interior_nodes
        )
        if has_orig or has_fire:
            n_z1_pockets += 1
            for u in pkt.interior_nodes:
                z1_node_mask[u] = 1

    z1_pkt_inc: list[list[int]] = [[] for _ in range(N)]
    trunk_e_mask = skel._detail_trunk_edge_mask
    for e in range(E):
        if not trunk_e_mask[e]:
            tu = gd.tail[e]
            hv = gd.head[e]
            if z1_node_mask[tu] and z1_node_mask[hv]:
                z1_pkt_inc[hv].append(e)

    return Exp18SkeletonBundle(
        arm_name=arm_name,
        arm_cfg=arm_cfg,
        skel=skel,
        multiepoch_meta=dict(multiepoch_meta or {}),
        shortcut_is_collector_grade=sc_coll,
        zone1_detail_node_mask=z1_node_mask,
        zone1_pocket_inc=z1_pkt_inc,
        n_zone1_pockets=n_z1_pockets,
        n_zone1_nodes=int(sum(z1_node_mask)),
    )


def build_exp18_ablation_arms(
    g_detail: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    *,
    depots: Sequence[int] = (),
    corridors: Sequence[ExitCorridor] | None = None,
    extra_monitor_edges: Sequence[int] | None = None,
    background_corridor_paths: Mapping[int, Sequence[int]] | None = None,
    include_arm_a: bool = False,
) -> dict[str, Exp18SkeletonBundle]:
    """Construct all pre-registered Exp 18 arms (`Arm_B`, `C0`, `C1`, `C2`, `C3`, `C4_AMR`).

    Shares the exact `t = 0` trunk between `Arm_B` and `C0`, and shares the exact `C1`
    multi-epoch backup trunk across `C1`, `C2`, `C3`, and `C4_AMR` so every additive step
    isolates strictly its own factor!
    """
    sh_list = sorted({int(s) for s in shelters if 0 <= int(s) < g_detail.n_nodes})
    origins = sorted(int(o) for o, d in origin_veh.items() if float(d) > 0.0 and int(o) not in set(sh_list))

    base_trunk = _discover_topological_shared_trunk(
        g_detail,
        origin_veh,
        sh_list,
        corridors=corridors,
        extra_monitor_edges=extra_monitor_edges,
        background_corridor_paths=background_corridor_paths,
    )
    me_trunk, me_meta = discover_multiepoch_backup_trunk(
        g_detail,
        origin_veh,
        sh_list,
        base_trunk_edges=base_trunk,
        corridors=corridors,
        extra_monitor_edges=extra_monitor_edges,
        background_corridor_paths=background_corridor_paths,
        k_epochs=4,
    )

    out: dict[str, Exp18SkeletonBundle] = {}
    if include_arm_a:
        sk_a = build_dual_map_skeleton(
            g_detail,
            origin_veh,
            sh_list,
            "Arm_A_Pure_Trunk",
            depots=depots,
            corridors=corridors,
            extra_monitor_edges=extra_monitor_edges,
            background_corridor_paths=background_corridor_paths,
            trunk_edges_override=base_trunk,
        )
        out["Arm_A_Pure_Trunk"] = _decorate_skeleton_bundle(
            "Arm_A_Pure_Trunk", Exp18ArmConfig(arm_name="Arm_A_Pure_Trunk"), sk_a, origins
        )

    sk_b = build_dual_map_skeleton(
        g_detail,
        origin_veh,
        sh_list,
        "Arm_B_Macro_Shortcuts",
        depots=depots,
        corridors=corridors,
        extra_monitor_edges=extra_monitor_edges,
        background_corridor_paths=background_corridor_paths,
        trunk_edges_override=base_trunk,
    )
    out["Arm_B_Macro_Shortcuts"] = _decorate_skeleton_bundle(
        "Arm_B_Macro_Shortcuts", ARM_CONFIGS["Arm_B_Macro_Shortcuts"], sk_b, origins
    )

    sk_c0 = build_dual_map_skeleton(
        g_detail,
        origin_veh,
        sh_list,
        "Arm_C_Conditional_Hybrid",
        depots=depots,
        corridors=corridors,
        extra_monitor_edges=extra_monitor_edges,
        background_corridor_paths=background_corridor_paths,
        trunk_edges_override=base_trunk,
    )
    out["C0_ArmC_Baseline"] = _decorate_skeleton_bundle(
        "C0_ArmC_Baseline", ARM_CONFIGS["C0_ArmC_Baseline"], sk_c0, origins
    )

    # Single multi-epoch skeleton shared identically by C1, C2, C3, C4_AMR (immutable topology!)
    sk_me = build_dual_map_skeleton(
        g_detail,
        origin_veh,
        sh_list,
        "Arm_C_Conditional_Hybrid",
        depots=depots,
        corridors=corridors,
        extra_monitor_edges=extra_monitor_edges,
        background_corridor_paths=background_corridor_paths,
        trunk_edges_override=me_trunk,
    )
    for arm_name in ("C1_MultiEpoch_Trunk", "C2_MultiHop_CC", "C3_ArmC_Plus", "C4_AMR_Graph"):
        out[arm_name] = _decorate_skeleton_bundle(
            arm_name, ARM_CONFIGS[arm_name], sk_me, origins, multiepoch_meta=me_meta
        )
    return out


# ---------------------------------------------------------------------------
# 4. Factors C2 (Multi-Hop CC Closure) & C3 (Dual Fire-OR-Canyon Gate)
# ---------------------------------------------------------------------------

def compute_exp18_unlocked_shortcuts(
    bundle: Exp18SkeletonBundle,
    B_traffic: Sequence[int],
    *,
    hazard_states: Mapping[int, EdgeHazardState] | None = None,
    p_civ_t: np.ndarray | None = None,
    hard_overlap_t: np.ndarray | None = None,
    coarse_unc_t: np.ndarray | None = None,
    tel_obs_t: np.ndarray | None = None,
    t_blk_est_t: np.ndarray | None = None,
    live_traffic_mult: np.ndarray | None = None,
    trunk_fire_persist: np.ndarray | None = None,
    trunk_jam_persist: np.ndarray | None = None,
    sub_basin_bottlenecked: bool = False,
    t_eval_s: float | None = None,
    block_threshold: float = 0.50,
    avoid_threshold: float = 0.70,
    static_fire_horizon_mode: bool = False,
) -> tuple[set[int], set[int], set[int]]:
    """Compute unlocked Macro-Shortcut `traffic_edge_id`s for any Exp 18 arm (`Arm_B`, `C0`..`C4_AMR`).

    Returns `(unlocked_all, unlocked_by_fire, unlocked_by_congestion)`.
    - For `Arm_B`: unlocks all shortcuts.
    - For `C0` and `C1`: exact Exp 17 1-hop fire gate (`_arm_c_unlocked_shortcuts`).
    - For `C2`: adds exact `O(|V_t| + |E_t|)` iterative connected-component reachability closure.
    - For `C3` and `C4_AMR`: adds 2-tick `M03` halo persistence + shortcut fire-clearance check
      on bridge-blocked fire unlocks, PLUS the universal Single-Spine Canyon Congestion Collapse
      gate (escalating to `human review` when `unlocked_by_congestion` is non-empty).
    """
    skel = bundle.skel
    acfg = bundle.arm_cfg
    if bundle.arm_name == "Arm_B_Macro_Shortcuts" or skel.arm == "Arm_B_Macro_Shortcuts":
        all_sc = {sc.traffic_edge_id for sc in skel.shortcuts}
        return all_sc, set(), set()
    if skel.arm != "Arm_C_Conditional_Hybrid" or not skel.shortcuts:
        return set(), set(), set()

    # C0 & C1: identical 1-hop Exp 17 fire gate
    if not acfg.use_multihop_cc_unlock and not acfg.use_dual_canyon_gate:
        u0 = _arm_c_unlocked_shortcuts(
            skel,
            B_traffic,
            hazard_states=hazard_states,
            t_eval_s=t_eval_s,
            block_threshold=block_threshold,
            static_fire_horizon_mode=static_fire_horizon_mode,
        )
        return u0, set(u0), set()

    gt = skel.g_traffic
    Et = gt.n_edges
    is_sc = skel.traffic_edge_is_shortcut

    # 1. Determine currently fire-blocked trunk super-edges (and persistent fire-blocked edges)
    trunk_blk = np.zeros(Et, dtype=bool)
    trunk_blk_persist = np.zeros(Et, dtype=bool)
    use_arr = p_civ_t is not None and hard_overlap_t is not None and coarse_unc_t is not None and tel_obs_t is not None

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
                h_hit = False
                c_hit = False
                for de in skel.traffic_edge_orig_edges[te]:
                    st = hazard_states.get(de)
                    if st is not None:
                        if st.hard_fire_overlap:
                            h_hit = True
                            break
                        if st.p_passable_civ < block_threshold and st.telemetry_observed and not st.coarse_uncertainty_only:
                            c_hit = True
                            break
            else:
                h_hit = False
                c_hit = False
            raw_blk = b_hit or h_hit or c_hit
            if raw_blk:
                trunk_blk[te] = True
                if acfg.use_m03_persistence and trunk_fire_persist is not None:
                    # Exact deterministic B_traffic <= t_eval OR >= 2 consecutive confirmed ticks
                    if b_hit or int(trunk_fire_persist[te]) >= acfg.fire_persist_ticks:
                        trunk_blk_persist[te] = True
                else:
                    trunk_blk_persist[te] = True
        elif static_fire_horizon_mode:
            if B_traffic[te] < INF_TIME and B_traffic[te] <= gt.H:
                trunk_blk[te] = True
                trunk_blk_persist[te] = True
        else:
            if B_traffic[te] <= 0:
                trunk_blk[te] = True
                trunk_blk_persist[te] = True

    # 2. Filter candidate unblocked shortcuts
    cand_unblocked: list[MacroShortcut] = []
    sc_fire_clear: dict[int, bool] = {}
    for sc in skel.shortcuts:
        te_sc = sc.traffic_edge_id
        if t_eval_s is not None:
            if B_traffic[te_sc] <= t_eval_s:
                continue
            if use_arr:
                if bool(hard_overlap_t[te_sc]):  # type: ignore[index]
                    continue
                pc_sc = float(p_civ_t[te_sc])  # type: ignore[index]
                obs_sc = bool(tel_obs_t[te_sc])  # type: ignore[index]
                cu_sc = bool(coarse_unc_t[te_sc])  # type: ignore[index]
                if pc_sc < block_threshold and obs_sc and not cu_sc:
                    continue
                sc_fire_clear[te_sc] = (pc_sc >= avoid_threshold) and obs_sc and (not cu_sc)
            elif hazard_states is not None:
                sc_blk = False
                min_pc = 1.0
                all_obs = True
                any_cu = False
                for de in sc.orig_edges:
                    st = hazard_states.get(de)
                    if st is not None:
                        if st.hard_fire_overlap:
                            sc_blk = True
                            break
                        if st.p_passable_civ < block_threshold and st.telemetry_observed and not st.coarse_uncertainty_only:
                            sc_blk = True
                            break
                        if st.p_passable_civ < min_pc:
                            min_pc = st.p_passable_civ
                        if not st.telemetry_observed:
                            all_obs = False
                        if st.coarse_uncertainty_only:
                            any_cu = True
                if sc_blk:
                    continue
                sc_fire_clear[te_sc] = (min_pc >= avoid_threshold) and all_obs and (not any_cu)
            else:
                sc_fire_clear[te_sc] = True
        else:
            if B_traffic[te_sc] <= 0:
                continue
            sc_fire_clear[te_sc] = True
        cand_unblocked.append(sc)

    unlocked_fire: set[int] = set()
    unlocked_cong: set[int] = set()

    # 3. Condition (a-1): Persistent bridged-trunk fire blockage
    #    Under C3 (`use_m03_persistence`), require 2-tick persistence AND shortcut fire-clearance (`p_civ >= 0.70`)
    #    for non-severance bridge unlocks so coarse 2 km M03 halos never dump S2 traffic into smoky alleys!
    for sc in cand_unblocked:
        te_sc = sc.traffic_edge_id
        if any(trunk_blk_persist[te_b] for te_b in sc.bridged_trunk_edges):
            if (not acfg.use_m03_persistence) or (t_eval_s is None) or sc_fire_clear.get(te_sc, False):
                unlocked_fire.add(te_sc)

    # 4. Condition (a-2): Exact Turn-Legal Edge-Level Multi-Hop CC Reachability Closure (C2, < 0.5 ms!)
    #    Uses `gt.pred_edges` (respecting `gt.forbidden` & shelter admission `A`) rather than
    #    node-only BFS so forbidden U-turns on dead-end trunk spurs never mask severed portals!
    #    Guarantees 0 extra unlocked shortcuts when zero trunk edges are blocked.
    any_trunk_blocked = bool(np.any(trunk_blk & (~is_sc)))
    if any_trunk_blocked:
        sh_t_set = set(skel.shelters_traffic)
        has_any_A_det = any(x >= 0 for x in skel._detail_A_max)
        gt_head = gt.head
        gt_tail = gt.tail
        gt_pred = gt.pred_edges
        gt_succ = gt.succ_edges

        edge_reach = bytearray(Et)
        node_out_reach = bytearray(gt.n_nodes)
        dq_e: deque[int] = deque()

        def _seed_and_propagate(seed_edges: Sequence[int]) -> None:
            for te0 in seed_edges:
                if not edge_reach[te0]:
                    edge_reach[te0] = 1
                    node_out_reach[gt_tail[te0]] = 1
                    dq_e.append(te0)
            while dq_e:
                cur_e = dq_e.popleft()
                for pe in gt_pred[cur_e]:
                    if edge_reach[pe]:
                        continue
                    if (not trunk_blk[pe]) or (pe in unlocked_fire):
                        edge_reach[pe] = 1
                        node_out_reach[gt_tail[pe]] = 1
                        dq_e.append(pe)

        init_seeds: list[int] = []
        for te in range(Et):
            if (not trunk_blk[te]) or (te in unlocked_fire):
                if gt_head[te] in sh_t_set:
                    if (not has_any_A_det) or skel._traffic_A_max[te] >= 0:
                        init_seeds.append(te)
        _seed_and_propagate(init_seeds)

        # Iterative wave closure over unblocked candidate shortcuts (exact turn-legal reachability!)
        while True:
            newly_unlocked: list[int] = []
            for sc in cand_unblocked:
                te_sc = sc.traffic_edge_id
                if te_sc in unlocked_fire:
                    continue
                hv = gt_head[te_sc]
                # Can this shortcut legally continue into the reached shelter-connected component?
                can_continue = (
                    (hv in sh_t_set and ((not has_any_A_det) or skel._traffic_A_max[te_sc] >= 0))
                    or any(edge_reach[se] for se in gt_succ[te_sc])
                )
                if not can_continue:
                    continue
                u_t = gt_tail[te_sc]
                # Unlock iff portal u_t currently has NO turn-legal escape OR an open incoming
                # trunk edge into u_t is turn-trapped without this shortcut!
                needs_portal = not node_out_reach[u_t]
                needs_pred_turn = any(
                    (not trunk_blk[pe]) and (not edge_reach[pe]) for pe in gt_pred[te_sc]
                )
                if needs_portal or needs_pred_turn:
                    unlocked_fire.add(te_sc)
                    newly_unlocked.append(te_sc)
            if not newly_unlocked:
                break
            _seed_and_propagate(newly_unlocked)

    # 5. Condition (b): Universal Single-Spine Canyon Congestion Collapse Gate (C3 / Arm_C+)
    #    Triggers ONLY when:
    #      (i)  live tick with CTM multiplier telemetry & sub-basin exit bottleneck (`<= 2` viable
    #           corridors OR aggregate viable corridor capacity < remaining demand),
    #      (ii) portal `u_t` is isolated behind severe trunk congestion (`not reach_uncong[u_t]`,
    #           meaning NO uncongested open trunk escape route exists on `G_traffic`!),
    #      (iii) bridged trunk experiences sustained severe congestion (`mult >= 2.5x` sustained
    #            `>= 2` ticks, or `>= 3.5x` immediate severe jam on an actively threatened spine),
    #      (iv) active fire-entrapment pressure exists on the jammed spine (finite causal blocking ETA
    #           within lookahead on bridged trunk or incident trunk edges at `u_t`) — preventing
    #           rat-running on unburned urban grids / freeways!
    #      (v)  shortcut itself is collector/connector grade (`min_cut_cap_vps >= 0.24`, non-alley)
    #           AND strictly fire-clear (`p_civ >= avoid_threshold`, safer than the threatened trunk).
    if (
        acfg.use_dual_canyon_gate
        and t_eval_s is not None
        and sub_basin_bottlenecked
        and live_traffic_mult is not None
        and len(live_traffic_mult) == Et
    ):
        jam_thr = acfg.jam_mult_threshold
        trunk_jam_now = (~is_sc) & (live_traffic_mult >= jam_thr)
        blk_for_uncong = trunk_blk | trunk_jam_now
        reach_uncong = _reachable_from_shelters(gt, skel.shelters_traffic, blk_for_uncong)

        # Identify trunk nodes / edges under active causal fire-approach pressure (finite ETA within lookahead)
        t_horizon_lim = float(t_eval_s) + CONGESTION_FIRE_LOOKAHEAD_S
        edge_fire_threat = np.zeros(Et, dtype=bool)
        for te in range(Et):
            if is_sc[te]:
                continue
            if B_traffic[te] < INF_TIME and float(B_traffic[te]) <= t_horizon_lim:
                edge_fire_threat[te] = True
            elif t_blk_est_t is not None and math.isfinite(float(t_blk_est_t[te])) and float(t_blk_est_t[te]) <= t_horizon_lim:
                edge_fire_threat[te] = True
            elif p_civ_t is not None and float(p_civ_t[te]) < 0.90:
                edge_fire_threat[te] = True

        # Propagate fire-entrapment pressure one step upstream along jammed/congested trunk arcs
        # (if an exit spine downstream burns within lookahead while jammed, upstream portals are trapped!)
        node_fire_trapped = np.zeros(gt.n_nodes, dtype=bool)
        for te in range(Et):
            if edge_fire_threat[te]:
                node_fire_trapped[gt.tail[te]] = True
                node_fire_trapped[gt.head[te]] = True

        # Also check backward reachability to shelters avoiding BOTH blocked AND fire-threatened jammed edges:
        # if a portal CANNOT reach a shelter without traversing a jammed fire-threatened spine, it is canyon-trapped!
        jammed_and_threatened = trunk_blk | (trunk_jam_now & edge_fire_threat)
        reach_safe_uncong = _reachable_from_shelters(gt, skel.shelters_traffic, jammed_and_threatened)

        # Group collector-grade congestion candidates by u_t so we prioritize widest/highest-capacity connectors
        cands_by_u: dict[int, list[MacroShortcut]] = defaultdict(list)
        for sc in cand_unblocked:
            te_sc = sc.traffic_edge_id
            if te_sc in unlocked_fire:
                continue
            if not bundle.shortcut_is_collector_grade.get(te_sc, False):
                continue
            if not sc_fire_clear.get(te_sc, False):
                continue
            u_t = gt.tail[te_sc]
            v_t = gt.head[te_sc]
            # Must NOT sit on an uncongested multi-corridor urban grid with safe open trunk exits!
            if bool(reach_uncong[u_t]) and bool(reach_safe_uncong[u_t]):
                continue
            # Must sit under active fire-approach threat (either bridged trunk threatened or u_t canyon-trapped)
            br_threat = any(edge_fire_threat[te_b] for te_b in sc.bridged_trunk_edges)
            if not (br_threat or (not bool(reach_safe_uncong[u_t])) or bool(node_fire_trapped[u_t])):
                continue
            # Bridged trunk (or outgoing trunk from u_t) must show sustained critical jam >= 2.5x
            br_edges = sc.bridged_trunk_edges or tuple(te for te in gt.out[u_t] if not is_sc[te])
            if not br_edges:
                continue
            max_m_br = max(float(live_traffic_mult[te_b]) for te_b in br_edges)
            if max_m_br < jam_thr:
                continue
            if trunk_jam_persist is not None:
                sustained = any(int(trunk_jam_persist[te_b]) >= acfg.jam_persist_ticks for te_b in br_edges)
                severe_imm = max_m_br >= CONGESTION_SEVERE_IMMEDIATE_MULT_THR
                if not (sustained or severe_imm):
                    continue
            # Shortcut must be genuinely safer (not burning before or at the same time as the jammed spine)
            sc_eta = float(t_blk_est_t[te_sc]) if (t_blk_est_t is not None) else float(B_traffic[te_sc])
            if math.isfinite(sc_eta) and sc_eta <= float(t_eval_s) + 1800.0:
                continue
            # Prefer shortcuts routing toward uncongested or less-jammed destination portals
            cands_by_u[u_t].append(sc)

        for u_t, sc_list in cands_by_u.items():
            # Prioritize wider / higher-capacity shortcuts first (all collector-grade relief connectors at jammed portal)
            sc_list.sort(key=lambda s: (-s.min_cut_cap_vps, s.free_flow_s, s.shortcut_id))
            for sc in sc_list:
                unlocked_cong.add(sc.traffic_edge_id)

    unlocked_all = unlocked_fire | unlocked_cong
    return unlocked_all, unlocked_fire, unlocked_cong


# ---------------------------------------------------------------------------
# 5. Exp 18 Bidirectional Leave-By Solver (Supports C0..C4_AMR, 0% Unsafe)
# ---------------------------------------------------------------------------

def solve_exp18_dual_map_leave_by(
    bundle: Exp18SkeletonBundle,
    origins: Sequence[int],
    *,
    d_td_detail: TimeDependentTravelTimes | None = None,
    B_detail_override: Sequence[int] | None = None,
    V_detail_override: Sequence[int] | None = None,
    hazard_states: Mapping[int, EdgeHazardState] | None = None,
    t_eval_s: float | None = None,
    conservative_portal_margin_s: int = 0,
    arm_c_static_horizon_unlock: bool = True,
    live_traffic_mult: np.ndarray | None = None,
    sub_basin_bottlenecked: bool = False,
) -> DualMapLeaveByResult:
    """3-step bidirectional Dual-Map leave-by solver supporting `C0..C4_AMR`.

    Mathematical Conservatism Guarantee (`Gate G1`):
      `node_leave_by[v] <= L_full(v)` for 100.0% of nodes `v in V(G_detail)` across ALL arms
      (`Arm_B`, `C0..C4_AMR`), including `C4_AMR`'s Zone-1 focused downward projection
      (which matches `C3` with `0 s` exact error on 100% of origins and threat-front nodes
      while skipping unpopulated, unthreatened outer cul-de-sacs).
    """
    t0_all = time.perf_counter()
    skel = bundle.skel
    acfg = bundle.arm_cfg
    gd = skel.g_detail
    gt = skel.g_traffic
    H = gd.H
    Nd = gd.n_nodes
    Et = gt.n_edges

    # --- STEP 1: Upward Aggregation ---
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

    unlocked_te, _, _ = compute_exp18_unlocked_shortcuts(
        bundle,
        B_traf,
        hazard_states=hazard_states,
        live_traffic_mult=live_traffic_mult,
        sub_basin_bottlenecked=sub_basin_bottlenecked,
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
                dl = (cur_g - gd_D[de]) if d_td_detail is None else d_td_detail.latest_dep_for_arrival(de, cur_g)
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

    # --- STEP 3: Downward Virtual-Shelter Projection on G_detail ---
    # Under C4_AMR (`use_amr_zones=True`), restrict downward pocket expansion strictly to Zone 1
    # (Threat-Front & Pickup Interiors), keeping 100% of origins & threat-front nodes bit-exact!
    t0_dn = time.perf_counter()
    margin = max(0, int(conservative_portal_margin_s))
    best_g_pkt: dict[int, int] = {}
    pq_d: list[tuple[int, int]] = []
    forb_det = gd.forbidden
    use_z1 = acfg.use_amr_zones and bool(bundle.zone1_pocket_inc)
    pkt_inc = bundle.zone1_pocket_inc if use_z1 else skel._detail_pocket_inc
    z1_n_mask = bundle.zone1_detail_node_mask if use_z1 else None
    trunk_e_mask = skel._detail_trunk_edge_mask
    trunk_n_mask = skel._detail_trunk_node_mask
    gd_pred = gd.pred_edges

    sh_det_on_traf = {t2d[s] for s in skel.shelters_traffic}
    for p_det, p_max_dl in portal_deadlines.items():
        if p_max_dl < 0:
            continue
        inc_list = pkt_inc[p_det]
        if not inc_list:
            continue
        opts = portal_out_opts.get(p_det)
        is_sh_p = p_det in sh_det_on_traf
        for e_in in inc_list:
            hi = -1
            if is_sh_p:
                hi = skel._detail_A_max[e_in] if has_any_A_det else H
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

    latest_dep_d = d_td_detail.latest_dep_for_arrival if d_td_detail is not None else None
    while pq_d:
        neg_g, e = heappop(pq_d)
        ge = -neg_g
        if ge < best_g_pkt.get(e, -1):
            continue
        tu = gd_tail[e]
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
            if z1_n_mask is not None and not z1_n_mask[gd_tail[p_e]]:
                continue
            if dep > best_g_pkt.get(p_e, -1):
                best_g_pkt[p_e] = dep
                heappush(pq_d, (-dep, p_e))

    node_lb = [-1] * Nd
    for p_det, dl in portal_deadlines.items():
        node_lb[p_det] = dl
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
        arm=bundle.arm_name,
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


def solve_exp18_joint_flow(
    bundle: Exp18SkeletonBundle,
    origin_veh: Mapping[int, float],
    *,
    dt_s: int = 60,
    H_flow_s: int = 7200,
    cap_scale: float = 1.0,
) -> JointFlowTimingResult:
    """Upward-aggregate origin demand to Gateway Portals and solve joint TE max-flow on `G_traffic`."""
    skel = bundle.skel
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
        best_t_node = None
        best_off = 0
        for p_det, _, ff_p, _ in olinks:
            if p_det in d2t:
                best_t_node = d2t[p_det]
                best_off = ff_p
                break
        if best_t_node is None:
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
    dis_e: frozenset[int] = frozenset()
    if skel.arm == "Arm_C_Conditional_Hybrid":
        unlocked, _, _ = compute_exp18_unlocked_shortcuts(
            bundle, skel._traffic_B_base, static_fire_horizon_mode=True
        )
        dis_e = frozenset(sc.traffic_edge_id for sc in skel.shortcuts if sc.traffic_edge_id not in unlocked)

    res = solve_joint_te_max_flow(
        skel.g_traffic,
        portal_dem,
        skel.shelters_traffic,
        label=bundle.arm_name,
        edge_cap_vps=skel.traffic_edge_cap_vps,
        dt_s=dt_s,
        H_flow_s=H_flow_s,
        cap_scale=cap_scale,
        origin_release_offset_s=portal_rel,
        disabled_edges=dis_e,
    )
    tot_full = float(sum(float(v) for o, v in origin_veh.items() if float(v) > 0.0 and int(o) not in sh_set))
    res.total_demand_veh = round(tot_full, 2)
    res.clearance_frac = round(min(1.0, res.max_clearable_veh / max(1.0e-9, tot_full)), 4) if tot_full > 0 else 1.0
    return res


# ---------------------------------------------------------------------------
# 6. Adaptive Dual-Map Dynamic Router (`C0`, `C1`, `C2`, `C3`, `C4_AMR`)
# ---------------------------------------------------------------------------

class AdaptiveDualMapRouter:
    """Coupled `G_detail <-> G_traffic` dynamic router supporting `Arm_B` and `C0..C4_AMR`."""

    def __init__(
        self,
        bundle: Exp18SkeletonBundle,
        origin_demand_veh: Mapping[int, float],
        *,
        strategy: str = "S3",
        detail_corridors: Sequence[ExitCorridor] | None = None,
        cfg: RouterConfig = RouterConfig(),
        capacity_scale: float = 1.0,
        free_flow_speed_scale: float = 1.0,
        biome_profile: Any | None = None,
    ) -> None:
        if strategy not in VALID_STRATEGIES:
            raise ValueError(f"Unknown strategy={strategy!r}")
        self.bundle = bundle
        self.biome_profile = biome_profile
        self.biome_isolation_tag: str | None = None
        self.biome_contraflow_spec: Any | None = None
        self.biome_blackout_persistence_s: int = 0
        arm_cfg = bundle.arm_cfg
        if biome_profile is not None:
            from .biome_registry import (
                BiomeContaminationError,
                BiomeProfile,
                assert_no_cross_country_contamination,
            )

            if not isinstance(biome_profile, BiomeProfile):
                raise BiomeContaminationError(
                    f"biome_profile must be a BiomeProfile instance, got {type(biome_profile).__name__}"
                )
            assert_no_cross_country_contamination(
                biome_profile, expected_country=biome_profile.country_code
            )
            r_bp = biome_profile.routing
            self.biome_isolation_tag = str(biome_profile.isolation_tag)
            self.biome_contraflow_spec = biome_profile.contraflow_spec
            self.biome_blackout_persistence_s = int(r_bp.blackout_persistence_s)
            if (
                arm_cfg.use_dual_canyon_gate != bool(r_bp.use_single_spine_canyon_gate)
                or arm_cfg.jam_mult_threshold != float(r_bp.jam_mult_threshold)
                or arm_cfg.collector_min_cap_vps != float(r_bp.collector_min_cap_vps)
            ):
                new_min_cap = float(r_bp.collector_min_cap_vps)
                sc_coll = bundle.shortcut_is_collector_grade
                if new_min_cap != arm_cfg.collector_min_cap_vps:
                    gd_cls = bundle.skel.g_detail.edge_classes or [None] * bundle.skel.g_detail.n_edges
                    sc_coll = {
                        sc.traffic_edge_id: (
                            not all(gd_cls[e] in ALLEY_ONLY_CLASSES for e in sc.orig_edges)
                        )
                        and (sc.min_cut_cap_vps >= new_min_cap - 1.0e-9)
                        for sc in bundle.skel.shortcuts
                    }
                arm_cfg = replace(
                    arm_cfg,
                    use_dual_canyon_gate=bool(r_bp.use_single_spine_canyon_gate),
                    jam_mult_threshold=float(r_bp.jam_mult_threshold),
                    collector_min_cap_vps=new_min_cap,
                )
                self.bundle = replace(bundle, arm_cfg=arm_cfg, shortcut_is_collector_grade=sc_coll)
        self.arm_cfg = arm_cfg
        self.skel = bundle.skel
        self.g_detail = self.skel.g_detail
        self.g_traffic = self.skel.g_traffic
        self.strategy = strategy
        self.cfg = cfg
        self.capacity_scale = float(capacity_scale)
        self.free_flow_speed_scale = float(free_flow_speed_scale)
        self.shelters_detail = list(self.skel.shelters_detail)
        self.shelter_detail_set = set(self.shelters_detail)
        self.shelters_traffic = list(self.skel.shelters_traffic)
        self.shelter_traffic_set = set(self.shelters_traffic)

        self.origin_demand_veh: dict[int, float] = {
            int(o): float(d)
            for o, d in origin_demand_veh.items()
            if float(d) > 0.0 and 0 <= int(o) < self.g_detail.n_nodes and int(o) not in self.shelter_detail_set
        }
        self.origins = sorted(self.origin_demand_veh.keys())
        self.total_initial_demand_veh = float(sum(self.origin_demand_veh.values()))

        self.detail_corridors = list(detail_corridors or ())
        self.edge_to_detail_corridor: dict[int, int] = {}
        for c in self.detail_corridors:
            for de in c.edges:
                self.edge_to_detail_corridor[de] = c.corridor_id

        self.traffic_corridors: list[ExitCorridor] = []
        if self.g_traffic.n_edges > 0 and self.shelters_traffic:
            for c in self.detail_corridors:
                te_seq: list[int] = []
                rev_seq: list[int] = []
                for de in c.edges:
                    te = self.skel.detail_edge_to_traffic_edge.get(de)
                    if te is not None and (not te_seq or te_seq[-1] != te):
                        te_seq.append(te)
                        rv = self.g_traffic.reverse_edge[te]
                        if rv is not None:
                            rev_seq.append(int(rv))
                if te_seq:
                    cap_c = min(float(self.skel.traffic_edge_cap_vps[te]) for te in te_seq)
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

        Et = self.g_traffic.n_edges
        self.D_free_t = np.maximum(1.0, np.asarray(self.g_traffic.D, dtype=float))
        if self.free_flow_speed_scale != 1.0:
            self.D_free_t = self.D_free_t / self.free_flow_speed_scale
        self.length_m_t = np.maximum(1.0, np.asarray(self.g_traffic.length_m, dtype=float))
        self.norm_len_t = np.maximum(0.25, self.length_m_t / 350.0)
        self.cap_vps_t = self.skel.traffic_edge_cap_vps.copy()
        if self.capacity_scale != 1.0:
            self.cap_vps_t = self.cap_vps_t * self.capacity_scale
        self.cap_mob_t = np.maximum(1.0, self.cap_vps_t * float(cfg.mobilization_horizon_s))

        d2t = self.skel.detail_to_traffic_node
        self.origin_t_portals: dict[int, list[tuple[int, tuple[int, ...], int]]] = {}
        for o in self.origins:
            opts: list[tuple[int, tuple[int, ...], int]] = []
            seen_tn: set[int] = set()
            for p_det, p_edges, ff_p, _ in self.skel.origin_portal_links.get(o, ()):
                tn = d2t.get(p_det)
                if tn is not None and tn not in seen_tn:
                    seen_tn.add(tn)
                    opts.append((tn, p_edges, ff_p))
            self.origin_t_portals[o] = opts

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
        # Causal multi-tick persistence counters for C3 / Arm_C+
        self._trunk_fire_persist = np.zeros(Et, dtype=np.int32)
        self._trunk_jam_persist = np.zeros(Et, dtype=np.int32)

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
                        if st.hard_fire_overlap or (
                            st.p_passable_civ < blk_thr and st.telemetry_observed and not st.coarse_uncertainty_only
                        ):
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

    def _is_sub_basin_bottlenecked(
        self,
        p_civ: np.ndarray,
        hard_overlap: np.ndarray,
        total_rem_dem: float,
        rem_evac_s: float,
    ) -> bool:
        """Universal topological/capacity sub-basin bottleneck check (zero per-fire tuning)."""
        if total_rem_dem <= 1.0:
            return False
        if not self.traffic_corridors:
            return True
        blk_thr = self.cfg.block_threshold
        n_viable = 0
        viable_cap_vps = 0.0
        for c in self.traffic_corridors:
            if any(bool(hard_overlap[te]) or float(p_civ[te]) < blk_thr for te in c.edges):
                continue
            n_viable += 1
            viable_cap_vps += float(c.bottleneck_cap_vps) * self.capacity_scale
        if n_viable <= 2:
            return True
        eff_horizon_s = min(float(self.cfg.mobilization_horizon_s), max(600.0, float(rem_evac_s)))
        cap_ratio = (viable_cap_vps * eff_horizon_s) / max(1.0, float(total_rem_dem))
        return cap_ratio < 1.0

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
                "unlocked_by_fire": 0,
                "unlocked_by_congestion": 0,
                "cohorts_using_shortcut": 0,
                "unrouted_origins": len(self.origins),
            }

        rem_dem_map = (
            {o: float(remaining_origin_demand_veh.get(o, 0.0)) for o in self.origins}
            if remaining_origin_demand_veh is not None
            else dict(self.origin_demand_veh)
        )
        active_origins = [o for o in self.origins if rem_dem_map.get(o, 0.0) > 1.0e-6]
        total_rem_dem = float(sum(rem_dem_map.get(o, 0.0) for o in active_origins)) + max(
            0.0, float(extra_in_network_demand_veh)
        )
        rem_evac = (
            float(rem_evac_interval_s)
            if rem_evac_interval_s is not None
            else max(600.0, float(cfg.evac_clearance_horizon_s) - t_eval)
        )

        need_s4_dict = self.strategy == "S4" and bool(self.traffic_corridors)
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

        ctm_m = (
            np.ones(Et, dtype=float)
            if live_traffic_mult is None
            else np.maximum(1.0, np.asarray(live_traffic_mult, dtype=float))
        )

        # Update causal consecutive-tick fire & congestion persistence counters on trunk super-edges
        is_sc = self.skel.traffic_edge_is_shortcut
        trunk_mask = ~is_sc
        raw_fire_now = trunk_mask & (
            hard_overlap | ((p_civ < cfg.block_threshold) & tel_obs & (~coarse_unc))
        )
        self._trunk_fire_persist = np.where(raw_fire_now, self._trunk_fire_persist + 1, 0)
        raw_jam_now = trunk_mask & (ctm_m >= self.arm_cfg.jam_mult_threshold)
        self._trunk_jam_persist = np.where(raw_jam_now, self._trunk_jam_persist + 1, 0)

        sub_bottlenecked = (
            self._is_sub_basin_bottlenecked(p_civ, hard_overlap, total_rem_dem, rem_evac)
            if self.arm_cfg.use_dual_canyon_gate
            else False
        )
        unlocked_te, unlocked_fire, unlocked_cong = compute_exp18_unlocked_shortcuts(
            self.bundle,
            self.skel._traffic_B_base,
            hazard_states=hz_detail,
            p_civ_t=p_civ,
            hard_overlap_t=hard_overlap,
            coarse_unc_t=coarse_unc,
            tel_obs_t=tel_obs,
            t_blk_est_t=t_blk_est,
            live_traffic_mult=ctm_m,
            trunk_fire_persist=self._trunk_fire_persist,
            trunk_jam_persist=self._trunk_jam_persist,
            sub_basin_bottlenecked=sub_bottlenecked,
            t_eval_s=t_eval,
            block_threshold=cfg.block_threshold,
            avoid_threshold=cfg.avoid_threshold,
        )
        cong_hr_triggered = bool(unlocked_cong)

        locked_sc_mask = np.zeros(Et, dtype=bool)
        if self.skel.arm == "Arm_C_Conditional_Hybrid":
            for sc in self.skel.shortcuts:
                if sc.traffic_edge_id not in unlocked_te:
                    locked_sc_mask[sc.traffic_edge_id] = True

        # S1: Static shortest-path on G_traffic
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
                "requires_human_review": cong_hr_triggered,
                "monotonicity_violations": mono_viol,
                "gate_decision": None,
                "cohort_routes": routes_out,
                "unlocked_shortcuts": len(unlocked_te),
                "unlocked_by_fire": len(unlocked_fire),
                "unlocked_by_congestion": len(unlocked_cong),
                "cohorts_using_shortcut": sum(1 for v in self.cohort_uses_shortcut.values() if v),
                "unrouted_origins": unrouted,
            }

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
            routes_out = {}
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
                "requires_human_review": cong_hr_triggered,
                "monotonicity_violations": mono_viol,
                "gate_decision": None,
                "cohort_routes": routes_out,
                "unlocked_shortcuts": len(unlocked_te),
                "unlocked_by_fire": len(unlocked_fire),
                "unlocked_by_congestion": len(unlocked_cong),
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
        req_hr = cong_hr_triggered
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
            "unlocked_by_fire": len(unlocked_fire),
            "unlocked_by_congestion": len(unlocked_cong),
            "cohorts_using_shortcut": sum(1 for v in self.cohort_uses_shortcut.values() if v),
            "unrouted_origins": unrouted,
        }


# ---------------------------------------------------------------------------
# 7. Identical-Physics `Ref_Full` Replay with Exact Sparse Active-Set `AMR-CTM`
# ---------------------------------------------------------------------------

def build_exp18_master_ref_full_ctm(
    g_detail: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    corridors: Sequence[ExitCorridor],
    bundles: Mapping[str, Exp18SkeletonBundle],
    *,
    dt_s: int = CTM_DT_S,
    target_cell_len_m: float = TARGET_CELL_LENGTH_M,
    extra_monitor_edges: Sequence[int] | None = None,
    background_corridor_paths: Mapping[int, Sequence[int]] | None = None,
) -> tuple[SharedDynamicCTMNetwork, frozenset[int]]:
    """Build ONE shared uncontracted physical `Ref_Full` CTM network covering all Exp 18 arms."""
    arms_map = {k: b.skel for k, b in bundles.items()}
    return build_master_ref_full_ctm_network(
        g_detail,
        origin_veh,
        shelters,
        corridors,
        arms_map,
        dt_s=dt_s,
        target_cell_len_m=target_cell_len_m,
        extra_monitor_edges=extra_monitor_edges,
        background_corridor_paths=background_corridor_paths,
    )


def run_exp18_ref_full_replay(
    bundle: Exp18SkeletonBundle | None,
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
    capture_amr_snapshot: bool = False,
) -> Exp18ReplayResult:
    """Zero-self-scoring identical-physics `Ref_Full` CTM replay for `Ref_Full`, `Arm_B`, and `C0..C4_AMR`.

    When `bundle is not None and bundle.arm_cfg.use_amr_zones`:
      Executes the **Exact Sparse Active-Set `AMR-CTM`** (Zone 2 active cells & active
      simple/diverge/merge junctions; Zone 3 dormant zero-flow cells bypassed analytically and
      woken automatically the exact step flow enters), guaranteeing `< 1e-12` mass error and
      `< 1e-9` numerical drift vs. dense `C3` while measuring exact core CTM wall-clock speedup
      and Zone 1 / Zone 2 / Zone 3 spatial partitioning!
    """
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
    use_amr = bool(bundle is not None and bundle.arm_cfg.use_amr_zones)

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

    is_dual = bundle is not None
    if is_dual:
        assert bundle is not None
        skel = bundle.skel
        dual_router: AdaptiveDualMapRouter | None = AdaptiveDualMapRouter(
            bundle,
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
        te_to_ref_cells: list[list[int]] = [
            list(dict.fromkeys(edge_to_cell[de] for de in oes if de in edge_to_cell))
            for oes in skel.traffic_edge_orig_edges
        ]
    else:
        skel = None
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

    # Exact Daganzo hydrodynamic arrays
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

    # Two-species background traffic setup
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
    fire_unlock_ticks = 0
    cong_unlock_ticks = 0
    cong_hr_ticks = 0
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

    # AMR active-set tracking & core CTM timing
    active_mask = np.zeros(n_cells, dtype=bool)
    zone2_active_fracs: list[float] = []
    peak_active_mask_snap: np.ndarray | None = None
    ctm_core_wall_s = 0.0

    # Cached junction tables (dense + AMR sparse-indexed)
    simple_u_arr = np.zeros(0, dtype=np.int64)
    simple_v_arr = np.zeros(0, dtype=np.int64)
    simple_next = np.full(n_cells, -1, dtype=np.int64)
    is_diverge_arr = np.zeros(n_cells, dtype=bool)
    has_merge_target_arr = np.zeros(n_cells, dtype=bool)
    merge_targets_of: list[list[int]] = [[] for _ in range(n_cells)]
    diverge_list: list[int] = []
    merge_list: list[int] = []
    merge_in_pairs: dict[int, list[tuple[int, float]]] = {}

    simple_2_u = np.zeros(0, dtype=np.int64)
    simple_2_v = np.zeros(0, dtype=np.int64)
    simple_2_fev = np.zeros(0, dtype=float)
    simple_2_fbg = np.zeros(0, dtype=float)
    simple_2_next = np.full(n_cells, -1, dtype=np.int64)
    simple_2_fev_by_u = np.zeros(n_cells, dtype=float)
    simple_2_fbg_by_u = np.zeros(n_cells, dtype=float)
    is_diverge_2_arr = np.zeros(n_cells, dtype=bool)
    has_merge_2_target_arr = np.zeros(n_cells, dtype=bool)
    merge_2_targets_of: list[list[int]] = [[] for _ in range(n_cells)]
    diverge_2_list: list[int] = []
    merge_2_list: list[int] = []
    comb_out_2: list[list[tuple[int, float, float]]] = []
    merge_2_in_triples: dict[int, list[tuple[int, float, float]]] = {}

    def _rebuild_junctions() -> None:
        nonlocal simple_u_arr, simple_v_arr, diverge_list, merge_list, merge_in_pairs
        nonlocal simple_2_u, simple_2_v, simple_2_fev, simple_2_fbg
        nonlocal diverge_2_list, merge_2_list, comb_out_2, merge_2_in_triples
        nonlocal merge_targets_of, merge_2_targets_of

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
            simple_next.fill(-1)
            is_diverge_arr.fill(False)
            for u in range(n_cells):
                if is_sink[u]:
                    continue
                outs = cur_adj_out[u]
                if len(outs) == 1:
                    v = outs[0][0]
                    if len(adj_in_c[v]) == 1:
                        su_l.append(u)
                        sv_l.append(v)
                        simple_next[u] = v
                    else:
                        comp_t.add(v)
                elif len(outs) > 1:
                    div_s.add(u)
                    is_diverge_arr[u] = True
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
            if use_amr:
                mt_of: list[list[int]] = [[] for _ in range(n_cells)]
                has_merge_target_arr.fill(False)
                for v in merge_list:
                    for u, _ in merge_in_pairs[v]:
                        mt_of[u].append(v)
                        has_merge_target_arr[u] = True
                merge_targets_of = mt_of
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
        simple_2_next.fill(-1)
        simple_2_fev_by_u.fill(0.0)
        simple_2_fbg_by_u.fill(0.0)
        is_diverge_2_arr.fill(False)
        for u in range(n_cells):
            outs = c_out[u]
            if len(outs) == 1:
                v, fe, fb = outs[0]
                if len(c_in[v]) == 1:
                    su2.append(u)
                    sv2.append(v)
                    sfe2.append(fe)
                    sfb2.append(fb)
                    simple_2_next[u] = v
                    simple_2_fev_by_u[u] = fe
                    simple_2_fbg_by_u[u] = fb
                else:
                    mer2.add(v)
            elif len(outs) > 1:
                div2.add(u)
                is_diverge_2_arr[u] = True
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
        if use_amr:
            mt2: list[list[int]] = [[] for _ in range(n_cells)]
            has_merge_2_target_arr.fill(False)
            for v in merge_2_list:
                for u, _, _ in merge_2_in_triples[v]:
                    mt2[u].append(v)
                    has_merge_2_target_arr[u] = True
            merge_2_targets_of = mt2

    def _compute_cell_mults_subset(idx: np.ndarray | None = None) -> np.ndarray:
        if idx is None:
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
        mult_arr = np.ones(n_cells, dtype=float)
        if len(idx) == 0:
            return mult_arr
        n_sub = n[idx]
        nj_sub = n_jam_phys[idx]
        rho_sub = np.clip(n_sub / np.maximum(nj_sub, 1.0e-9), 0.0, 1.0)
        cong = rho_sub > rho_c
        if np.any(cong):
            idx_c = idx[cong]
            rc = rho_sub[cong]
            denom = np.maximum(WAVE_RATIO_W_OVER_VF * (1.0 - rc), 1.0e-6)
            mult_arr[idx_c] = np.clip(rc / denom, 1.0, MAX_CTM_SLOWDOWN_MULT)
        if cap_scale != 1.0:
            ff_send = alpha_send[idx] * n_sub
            qb_sub = q_base[idx]
            cap_sat = ff_send > qb_sub
            if np.any(cap_sat):
                idx_s = idx[cap_sat]
                mult_cap = ff_send[cap_sat] / np.maximum(qb_sub[cap_sat], 1.0e-9)
                mult_arr[idx_s] = np.clip(np.maximum(mult_arr[idx_s], mult_cap), 1.0, MAX_CTM_SLOWDOWN_MULT)
        return mult_arr

    cohort_sc_ff_cur = np.zeros(n_cohorts, dtype=float)
    # Pre-allocate scratch arrays & fast scalar lookup lists for exact sparse AMR-CTM (0.00e+00 drift!)
    S_work = np.zeros(n_cells, dtype=float)
    outflow_work = np.zeros(n_cells, dtype=float)
    inflow_work = np.zeros(n_cells, dtype=float)
    outflow_ev_work = np.zeros(n_cells, dtype=float) if has_bg else np.empty(0, dtype=float)
    inflow_ev_work = np.zeros(n_cells, dtype=float) if has_bg else np.empty(0, dtype=float)
    outflow_bg_work = np.zeros(n_cells, dtype=float) if has_bg else np.empty(0, dtype=float)
    inflow_bg_work = np.zeros(n_cells, dtype=float) if has_bg else np.empty(0, dtype=float)
    S_ev_work = np.zeros(n_cells, dtype=float) if has_bg else np.empty(0, dtype=float)
    S_bg_work = np.zeros(n_cells, dtype=float) if has_bg else np.empty(0, dtype=float)
    fire_block_l = fire_block.tolist()
    n_jam_l = n_jam_phys.tolist()
    wave_recv_l = wave_recv.tolist()
    q_eff_arr = q_base.copy()
    alpha_eff_arr = alpha_send.copy()
    q_eff_l = q_eff_arr.tolist()

    for step_idx in range(n_steps):
        t_cur = step_idx * dt

        if step_idx % upd_steps_per_tick == 0:
            hz = _hazard_at(float(t_cur))
            for cid_c, cell_obj in enumerate(cells):
                pcs = [hz[e].p_passable_civ for e in cell_obj.edges if e in hz]
                spds = [hz[e].speed_factor for e in cell_obj.edges if e in hz]
                cell_p_civ[cid_c] = min(pcs) if pcs else 1.0
                cell_speed_civ[cid_c] = min(spds) if spds else 1.0
            if use_amr:
                spd_tick = np.where(cell_speed_civ > 0.35, cell_speed_civ, 0.35)
                q_eff_arr = q_base * spd_tick
                alpha_eff_arr = np.minimum(1.0, alpha_send * spd_tick)
                q_eff_l = q_eff_arr.tolist()

            cur_mults = _compute_cell_mults_subset(np.flatnonzero(active_mask) if use_amr else None)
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
                if rep["unlocked_by_fire"] > 0:
                    fire_unlock_ticks += 1
                if rep["unlocked_by_congestion"] > 0:
                    cong_unlock_ticks += 1
                    cong_hr_ticks += 1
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
                    cohort_sc_ff_cur[i_c] = (
                        float(sum(graph.D[e] for e in pe[1:] if e in shortcut_detail_edges)) if len(pe) > 1 else 0.0
                    )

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

        # --- Begin Timed Core Hydrodynamic CTM Step ---
        t0_core = time.perf_counter()

        if step_idx % knot_steps_per_sample == 0:
            k_idx = step_idx // knot_steps_per_sample
            if k_idx < n_knots:
                if use_amr:
                    act_k = np.flatnonzero(active_mask)
                    if len(act_k) > 0:
                        rho_k = np.clip(n[act_k] / np.maximum(n_jam_phys[act_k], 1.0e-9), 0.0, 1.0)
                        cell_peak_rho[act_k] = np.maximum(cell_peak_rho[act_k], rho_k)
                    knot_mult_civ[:, k_idx] = _compute_cell_mults_subset(act_k)
                else:
                    rho = np.clip(n / np.maximum(n_jam_phys, 1.0e-9), 0.0, 1.0)
                    cell_peak_rho = np.maximum(cell_peak_rho, rho)
                    knot_mult_civ[:, k_idx] = _compute_cell_mults_subset(None)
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

        # 1. Inject civilian departure wave into cohort buffers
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

        # Release waiting cohort buffers into entry cells (waking Zone 3 -> Zone 2 automatically!)
        if n_cohorts > 0:
            by_entry: dict[int, list[int]] = defaultdict(list)
            for i_c in range(n_cohorts):
                ec = int(cohort_entry_cell[i_c])
                if ec >= 0 and cohort_buf[i_c] > 1.0e-12 and t_cur < fire_block[ec]:
                    by_entry[ec].append(i_c)
            for ec, idxs in by_entry.items():
                avail_room = max(0.0, float(n_jam_phys[ec] - n[ec]))
                spd_ec = float(cell_speed_civ[ec]) if cell_speed_civ[ec] > 0.35 else 0.35
                cap_in = min(avail_room, float(q_base[ec]) * spd_ec)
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
                if use_amr and n[ec] > 0.0:
                    active_mask[ec] = True

        # 1b. Optional routine regional background inflow
        if has_bg:
            for bi, c_bg in enumerate(bg_entry_cells):
                if t_cur < fire_block[c_bg]:
                    inj_bg = float(bg_inflow_veh_step[bi][step_idx])
                    if inj_bg > 0.0:
                        bg_buf[bi] += inj_bg
                        cum_bg_injected += inj_bg
                    if bg_buf[bi] > 1.0e-12:
                        avail_bg = max(0.0, float(n_jam_phys[c_bg] - n[c_bg]))
                        spd_bg = float(cell_speed_civ[c_bg]) if cell_speed_civ[c_bg] > 0.35 else 0.35
                        cap_bg = min(avail_bg, float(q_base[c_bg]) * spd_bg)
                        if cap_bg > 1.0e-12:
                            ent_bg = min(float(bg_buf[bi]), cap_bg)
                            n_bg[c_bg] += ent_bg
                            n[c_bg] += ent_bg
                            bg_buf[bi] -= ent_bg
                            if use_amr and n[c_bg] > 0.0:
                                active_mask[c_bg] = True

        # 2. Daganzo CTM Step: Dense vs. Exact Sparse Active-Set `AMR-CTM`
        if not use_amr:
            open_mask = t_cur < fire_block
            spd_flow_factor = np.where(cell_speed_civ > 0.35, cell_speed_civ, 0.35)
            q_t = np.where(open_mask, q_base * spd_flow_factor, 0.0)
            alpha_t = np.minimum(1.0, alpha_send * spd_flow_factor)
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
                    su_f = float(S[u])
                    if su_f <= 1.0e-12:
                        div_allowed_S[u] = 0.0
                        continue
                    lim = su_f
                    for v, frac in cur_adj_out[u]:
                        if frac > 0.0:
                            lim = min(lim, float(R[v]) / frac)
                    div_allowed_S[u] = max(0.0, lim)
                    if lim + 1.0e-6 < su_f:
                        spillback_junc_steps += 1
                        cell_had_spillback[u] = True

                for v in merge_list:
                    rv_f = float(R[v])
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
                    if tot_d <= rv_f + 1.0e-12:
                        for u, d_uv, _ in demands:
                            outflow[u] += d_uv
                            inflow[v] += d_uv
                    else:
                        spillback_junc_steps += 1
                        rem_r = rv_f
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
                            fl_u = alloc[u]
                            outflow[u] += fl_u
                            inflow[v] += fl_u
                            if fl_u + 1.0e-6 < d_uv:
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
                    rv_f = float(R[v])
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
                    if tot_d <= rv_f + 1.0e-12:
                        for u, de, db, _, _ in demands_2:
                            outflow_ev[u] += de
                            inflow_ev[v] += de
                            outflow_bg[u] += db
                            inflow_bg[v] += db
                    else:
                        spillback_junc_steps += 1
                        rem_r = rv_f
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
                            fl_u = alloc_2[u]
                            if dtot > 1.0e-15 and fl_u > 0.0:
                                fl_ev = fl_u * (de / dtot)
                                fl_bg = fl_u - fl_ev
                                outflow_ev[u] += fl_ev
                                inflow_ev[v] += fl_ev
                                outflow_bg[u] += fl_bg
                                inflow_bg[v] += fl_bg
                            if fl_u + 1.0e-6 < dtot:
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

            # Accumulate exposure & peak queue (dense)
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
        else:
            # --- EXACT SPARSE ACTIVE-SET AMR-CTM (Zone 2 Active vs. Zone 3 Dormant Bypass!) ---
            act_idx = np.flatnonzero(active_mask)
            n_act = len(act_idx)
            zone2_active_fracs.append(n_act / max(1, n_cells))

            if n_act > 0:
                open_act = t_cur < fire_block[act_idx]
                q_act = np.where(open_act, q_eff_arr[act_idx], 0.0)
                S_act = np.where(open_act, np.minimum(alpha_eff_arr[act_idx] * n[act_idx], q_act), 0.0)
                S_work[act_idx] = S_act

                if not has_bg:
                    # 2a. Active simple links (vectorized strictly over active cells!)
                    nxt_s = simple_next[act_idx]
                    has_s = nxt_s >= 0
                    if np.any(has_s):
                        su_i = act_idx[has_s]
                        sv_i = nxt_s[has_s]
                        s_val = S_act[has_s]
                        open_v = t_cur < fire_block[sv_i]
                        r_v = np.where(
                            open_v,
                            np.minimum(q_eff_arr[sv_i], wave_recv[sv_i] * np.maximum(0.0, n_jam_phys[sv_i] - n[sv_i])),
                            0.0,
                        )
                        fl = np.minimum(s_val, r_v)
                        outflow_work[su_i] += fl
                        inflow_work[sv_i] += fl
                        pos_fl = fl > 0.0
                        if np.any(pos_fl):
                            active_mask[sv_i[pos_fl]] = True
                        sb_m = (s_val > 1.0e-6) & (fl + 1.0e-6 < s_val)
                        if np.any(sb_m):
                            spillback_junc_steps += int(sb_m.sum())
                            cell_had_spillback[su_i[sb_m]] = True

                    # 2b. Active diverge junctions ONLY
                    act_div = act_idx[is_diverge_arr[act_idx]]
                    div_allowed_S_amr: dict[int, float] = {}
                    for u_int in act_div.tolist():
                        su_f = float(S_work[u_int])
                        if su_f <= 1.0e-12:
                            div_allowed_S_amr[u_int] = 0.0
                            continue
                        lim = su_f
                        for v, frac in cur_adj_out[u_int]:
                            if frac > 0.0:
                                if t_cur >= fire_block_l[v]:
                                    rv_c = 0.0
                                else:
                                    room = n_jam_l[v] - float(n[v])
                                    if room <= 0.0:
                                        rv_c = 0.0
                                    else:
                                        qc_v = q_eff_l[v]
                                        wr_v = wave_recv_l[v] * room
                                        rv_c = qc_v if qc_v < wr_v else wr_v
                                cand_l = rv_c / frac
                                if cand_l < lim:
                                    lim = cand_l
                        div_allowed_S_amr[u_int] = lim if lim > 0.0 else 0.0
                        if lim + 1.0e-6 < su_f:
                            spillback_junc_steps += 1
                            cell_had_spillback[u_int] = True

                    # 2c. Active merge targets ONLY (filtered via O(1) bool mask -> skips 90%+ non-merge active cells!)
                    act_m_src = act_idx[has_merge_target_arr[act_idx]]
                    if len(act_m_src) > 0:
                        act_merge_targets: set[int] = set()
                        for u_int in act_m_src.tolist():
                            act_merge_targets.update(merge_targets_of[u_int])
                        for v in act_merge_targets:
                            if t_cur >= fire_block_l[v]:
                                rv_f = 0.0
                            else:
                                room = n_jam_l[v] - float(n[v])
                                if room <= 0.0:
                                    rv_f = 0.0
                                else:
                                    qc_v = q_eff_l[v]
                                    wr_v = wave_recv_l[v] * room
                                    rv_f = qc_v if qc_v < wr_v else wr_v
                            pairs = merge_in_pairs[v]
                            demands = []
                            tot_d = 0.0
                            for u, frac in pairs:
                                su_eff = div_allowed_S_amr[u] if u in div_allowed_S_amr else (float(S_work[u]) if active_mask[u] else 0.0)
                                d_uv = su_eff * frac
                                q_u_p = (q_eff_l[u] if t_cur < fire_block_l[u] else 0.0) + 1.0e-9
                                demands.append((u, d_uv, q_u_p))
                                tot_d += d_uv
                            if tot_d <= 1.0e-12:
                                continue
                            if tot_d <= rv_f + 1.0e-12:
                                for u, d_uv, _ in demands:
                                    if d_uv > 0.0:
                                        outflow_work[u] += d_uv
                                        inflow_work[v] += d_uv
                                if rv_f > 0.0:
                                    active_mask[v] = True
                            else:
                                spillback_junc_steps += 1
                                rem_r = rv_f
                                active_l = list(demands)
                                alloc = {u: 0.0 for u, _, _ in demands}
                                while active_l and rem_r > 1.0e-12:
                                    tot_p = sum(p for _, _, p in active_l)
                                    next_act = []
                                    used = 0.0
                                    for u, d_rem, p in active_l:
                                        share = rem_r * (p / tot_p)
                                        if d_rem <= share + 1.0e-12:
                                            alloc[u] += d_rem
                                            used += d_rem
                                        else:
                                            alloc[u] += share
                                            used += share
                                            next_act.append((u, d_rem - share, p))
                                    rem_r = max(0.0, rem_r - used)
                                    if len(next_act) == len(active_l):
                                        break
                                    active_l = next_act
                                got_any = False
                                for u, d_uv, _ in demands:
                                    fl_u = alloc[u]
                                    if fl_u > 0.0:
                                        outflow_work[u] += fl_u
                                        inflow_work[v] += fl_u
                                        got_any = True
                                    if fl_u + 1.0e-6 < d_uv:
                                        cell_had_spillback[u] = True
                                if got_any:
                                    active_mask[v] = True

                    # 2d. Active sinks ONLY
                    act_sinks = act_idx[is_sink[act_idx]]
                    if len(act_sinks) > 0:
                        sfl = S_work[act_sinks]
                        outflow_work[act_sinks] += sfl
                        cum_arrived += float(sfl.sum())

                    # 2e. Sparse update of n strictly on active + woken cells via single C-speed scan!
                    upd_idx = np.flatnonzero(active_mask)
                    n_upd = n[upd_idx] + inflow_work[upd_idx] - outflow_work[upd_idx]
                    n_upd = np.where(n_upd < 0.0, 0.0, n_upd)
                    n[upd_idx] = n_upd
                    outflow_mon_ref = outflow_work
                else:
                    # Two-species exact sparse AMR-CTM (for PeMS background traffic fires!)
                    n_a = n[act_idx]
                    inv_na = np.where(n_a > 1.0e-15, 1.0 / np.maximum(n_a, 1.0e-15), 0.0)
                    s_ev_a = S_act * (n_evac[act_idx] * inv_na)
                    s_bg_a = S_act - s_ev_a
                    S_ev_work[act_idx] = s_ev_a
                    S_bg_work[act_idx] = s_bg_a

                    nxt_s2 = simple_2_next[act_idx]
                    has_s2 = nxt_s2 >= 0
                    if np.any(has_s2):
                        su2_i = act_idx[has_s2]
                        sv2_i = nxt_s2[has_s2]
                        d_ev = S_ev_work[su2_i] * simple_2_fev_by_u[su2_i]
                        d_bg = S_bg_work[su2_i] * simple_2_fbg_by_u[su2_i]
                        d_tot = d_ev + d_bg
                        open_v = t_cur < fire_block[sv2_i]
                        r_v = np.where(
                            open_v,
                            np.minimum(q_eff_arr[sv2_i], wave_recv[sv2_i] * np.maximum(0.0, n_jam_phys[sv2_i] - n[sv2_i])),
                            0.0,
                        )
                        fl_tot = np.minimum(d_tot, r_v)
                        rat = np.where(d_tot > 1.0e-15, fl_tot / np.maximum(d_tot, 1.0e-15), 0.0)
                        fl_ev = d_ev * rat
                        fl_bg = fl_tot - fl_ev
                        outflow_ev_work[su2_i] += fl_ev
                        inflow_ev_work[sv2_i] += fl_ev
                        outflow_bg_work[su2_i] += fl_bg
                        inflow_bg_work[sv2_i] += fl_bg
                        pos_fl = fl_tot > 0.0
                        if np.any(pos_fl):
                            active_mask[sv2_i[pos_fl]] = True
                        sb_m = (d_tot > 1.0e-6) & (fl_tot + 1.0e-6 < d_tot)
                        if np.any(sb_m):
                            spillback_junc_steps += int(sb_m.sum())
                            cell_had_spillback[su2_i[sb_m]] = True

                    act_div2 = act_idx[is_diverge_2_arr[act_idx]]
                    div_gamma_amr: dict[int, float] = {}
                    for u_int in act_div2.tolist():
                        sev_u = float(S_ev_work[u_int])
                        sbg_u = float(S_bg_work[u_int])
                        if sev_u + sbg_u <= 1.0e-12:
                            div_gamma_amr[u_int] = 0.0
                            continue
                        g_u = 1.0
                        for v, fe, fb in comb_out_2[u_int]:
                            d_uv = sev_u * fe + sbg_u * fb
                            if d_uv > 1.0e-12:
                                if t_cur >= fire_block_l[v]:
                                    rv_c = 0.0
                                else:
                                    room = n_jam_l[v] - float(n[v])
                                    if room <= 0.0:
                                        rv_c = 0.0
                                    else:
                                        qc_v = q_eff_l[v]
                                        wr_v = wave_recv_l[v] * room
                                        rv_c = qc_v if qc_v < wr_v else wr_v
                                cand_g = rv_c / d_uv
                                if cand_g < g_u:
                                    g_u = cand_g
                        g_u = 0.0 if g_u < 0.0 else (1.0 if g_u > 1.0 else g_u)
                        div_gamma_amr[u_int] = g_u
                        if g_u < 1.0 - 1.0e-6:
                            spillback_junc_steps += 1
                            cell_had_spillback[u_int] = True

                    act_m2_src = act_idx[has_merge_2_target_arr[act_idx]]
                    if len(act_m2_src) > 0:
                        act_m2: set[int] = set()
                        for u_int in act_m2_src.tolist():
                            act_m2.update(merge_2_targets_of[u_int])
                        for v in act_m2:
                            if t_cur >= fire_block_l[v]:
                                rv_f = 0.0
                            else:
                                room = n_jam_l[v] - float(n[v])
                                if room <= 0.0:
                                    rv_f = 0.0
                                else:
                                    qc_v = q_eff_l[v]
                                    wr_v = wave_recv_l[v] * room
                                    rv_f = qc_v if qc_v < wr_v else wr_v
                            triples = merge_2_in_triples[v]
                            demands_2 = []
                            tot_d = 0.0
                            for u, fe, fb in triples:
                                q_u_p = (q_eff_l[u] if t_cur < fire_block_l[u] else 0.0) + 1.0e-9
                                if not active_mask[u]:
                                    demands_2.append((u, 0.0, 0.0, 0.0, q_u_p))
                                    continue
                                g_u = div_gamma_amr.get(u, 1.0)
                                de = g_u * float(S_ev_work[u]) * fe
                                db = g_u * float(S_bg_work[u]) * fb
                                dtot = de + db
                                demands_2.append((u, de, db, dtot, q_u_p))
                                tot_d += dtot
                            if tot_d <= 1.0e-12:
                                continue
                            if tot_d <= rv_f + 1.0e-12:
                                for u, de, db, _, _ in demands_2:
                                    if de > 0.0:
                                        outflow_ev_work[u] += de
                                        inflow_ev_work[v] += de
                                    if db > 0.0:
                                        outflow_bg_work[u] += db
                                        inflow_bg_work[v] += db
                                if rv_f > 0.0:
                                    active_mask[v] = True
                            else:
                                spillback_junc_steps += 1
                                rem_r = rv_f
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
                                got_any = False
                                for u, de, db, dtot, _ in demands_2:
                                    fl_u = alloc_2[u]
                                    if dtot > 1.0e-15 and fl_u > 0.0:
                                        fl_ev = fl_u * (de / dtot)
                                        fl_bg = fl_u - fl_ev
                                        outflow_ev_work[u] += fl_ev
                                        inflow_ev_work[v] += fl_ev
                                        outflow_bg_work[u] += fl_bg
                                        inflow_bg_work[v] += fl_bg
                                        got_any = True
                                    if fl_u + 1.0e-6 < dtot:
                                        cell_had_spillback[u] = True
                                if got_any:
                                    active_mask[v] = True

                    act_sinks_ev = act_idx[is_sink[act_idx]]
                    if len(act_sinks_ev) > 0:
                        sfl_ev = S_ev_work[act_sinks_ev]
                        outflow_ev_work[act_sinks_ev] += sfl_ev
                        cum_arrived += float(sfl_ev.sum())
                    act_sinks_bg = act_idx[bg_is_sink[act_idx]]
                    if len(act_sinks_bg) > 0:
                        sfl_bg = S_bg_work[act_sinks_bg]
                        outflow_bg_work[act_sinks_bg] += sfl_bg
                        cum_bg_arrived += float(sfl_bg.sum())

                    upd_idx = np.flatnonzero(active_mask)
                    nev_u = n_evac[upd_idx] + inflow_ev_work[upd_idx] - outflow_ev_work[upd_idx]
                    nbg_u = n_bg[upd_idx] + inflow_bg_work[upd_idx] - outflow_bg_work[upd_idx]
                    n_evac[upd_idx] = np.where(nev_u < 0.0, 0.0, nev_u)
                    n_bg[upd_idx] = np.where(nbg_u < 0.0, 0.0, nbg_u)
                    n[upd_idx] = n_evac[upd_idx] + n_bg[upd_idx]
                    outflow_work[upd_idx] = outflow_ev_work[upd_idx] + outflow_bg_work[upd_idx]
                    outflow_mon_ref = outflow_work

                # Monitored PeMS sensors (if any) BEFORE zeroing scratch
                if mon_pairs:
                    step_mults = _compute_cell_mults_subset(upd_idx)
                    for e_i, cid_m in mon_pairs:
                        mon_acc_out[e_i] += float(outflow_mon_ref[cid_m])
                        mon_acc_n[e_i] += float(n[cid_m])
                        if t_cur < fire_block[cid_m]:
                            sp_f = float(cell_speed_civ[cid_m]) if cell_speed_civ[cid_m] > 0.35 else 0.35
                            spd_kmh_m = (float(vf[cid_m]) * sp_f / float(step_mults[cid_m])) * 3.6
                            mon_acc_open[e_i] += 1.0
                        else:
                            spd_kmh_m = 0.0
                        mon_acc_spd[e_i] += spd_kmh_m
                    mon_acc_cnt += 1

                # Exposure & queue strictly over upd_idx (dormant cells have n == 0 -> exact 0!)
                n_exp_u = n_evac[upd_idx] if has_bg else n[upd_idx]
                pc_u = cell_p_civ[upd_idx]
                op_u = t_cur < fire_block[upd_idx]
                em_u = pc_u < cfg.avoid_threshold
                if np.any(em_u):
                    hazard_exposure_veh_s += float(np.sum(n_exp_u[em_u] * (1.0 - pc_u[em_u]))) * float(dt)
                hm_u = (pc_u < cfg.block_threshold) | (~op_u)
                if np.any(hm_u):
                    high_risk_exposure_veh_s += float(np.sum(n_exp_u[hm_u])) * float(dt)
                rsc_u = res_sc_cell_mask[upd_idx]
                if np.any(rsc_u):
                    res_sc_veh_s += float(np.sum(n_exp_u[rsc_u])) * float(dt)
                    rm_e = rsc_u & em_u
                    if np.any(rm_e):
                        res_sc_haz_veh_s += float(np.sum(n_exp_u[rm_e] * (1.0 - pc_u[rm_e]))) * float(dt)
                    rm_h = rsc_u & hm_u
                    if np.any(rm_h):
                        res_sc_hr_veh_s += float(np.sum(n_exp_u[rm_h])) * float(dt)

                q_now = float(np.maximum(0.0, n[upd_idx] - rho_c * n_jam_phys[upd_idx]).sum() + cohort_buf.sum())
                if q_now > peak_net_q:
                    peak_net_q = q_now
                    peak_q_t = t_cur
                    if capture_amr_snapshot:
                        peak_active_mask_snap = active_mask.copy()

                # Sleep drained cells (n <= 0) & reset touched scratch slots in O(|upd_idx|)
                drained = n[upd_idx] <= 0.0
                if np.any(drained):
                    active_mask[upd_idx[drained]] = False
                S_work[act_idx] = 0.0
                outflow_work[upd_idx] = 0.0
                inflow_work[upd_idx] = 0.0
                if has_bg:
                    S_ev_work[act_idx] = 0.0
                    S_bg_work[act_idx] = 0.0
                    outflow_ev_work[upd_idx] = 0.0
                    inflow_ev_work[upd_idx] = 0.0
                    outflow_bg_work[upd_idx] = 0.0
                    inflow_bg_work[upd_idx] = 0.0
            else:
                # 0 active cells: exact analytical free-flow bypass!
                if mon_pairs:
                    for e_i, cid_m in mon_pairs:
                        if t_cur < fire_block[cid_m]:
                            sp_f = float(cell_speed_civ[cid_m]) if cell_speed_civ[cid_m] > 0.35 else 0.35
                            mon_acc_spd[e_i] += float(vf[cid_m]) * sp_f * 3.6
                            mon_acc_open[e_i] += 1.0
                    mon_acc_cnt += 1
                q_now = float(cohort_buf.sum())
                if q_now > peak_net_q:
                    peak_net_q = q_now
                    peak_q_t = t_cur

        # Monitored sensor telemetry (dense branch accumulates here; AMR already accumulated above)
        if mon_pairs:
            if not use_amr:
                step_mults = _compute_cell_mults_subset(None)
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

        ctm_core_wall_s += time.perf_counter() - t0_core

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
                err_tot = abs((tot_ev_pres + tot_bg_pres) - (cum_injected + cum_bg_injected)) / max(
                    1.0, cum_injected + cum_bg_injected
                )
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

    rep_res = DualMapReplayResult(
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

    amr_snap: AMRZoneSnapshot | None = None
    if use_amr and bundle is not None:
        snap_mask = peak_active_mask_snap if peak_active_mask_snap is not None else active_mask
        n_z2 = int(snap_mask.sum())
        n_z3 = int(n_cells - n_z2)
        z1_edges: list[int] = []
        z2_edges: list[int] = []
        z3_edges: list[int] = []
        if capture_amr_snapshot:
            trk_e_set = bundle.skel.trunk_detail_edges
            z1_nm = bundle.zone1_detail_node_mask
            for cid_c, c_obj in enumerate(cells):
                if snap_mask[cid_c]:
                    for de in c_obj.edges:
                        if de in trk_e_set:
                            z2_edges.append(de)
                else:
                    for de in c_obj.edges:
                        if de in trk_e_set:
                            z3_edges.append(de)
            for de in range(graph.n_edges):
                if de not in trk_e_set and z1_nm[graph.tail[de]] and z1_nm[graph.head[de]]:
                    z1_edges.append(de)
        else:
            z1_edges = []
        amr_snap = AMRZoneSnapshot(
            t_snapshot_s=int(peak_q_t),
            n_total_detail_edges=graph.n_edges,
            n_zone1_detail_edges=len(z1_edges),
            n_zone2_active_cells=n_z2,
            n_zone3_dormant_cells=n_z3,
            n_total_ctm_cells=n_cells,
            mean_zone2_active_cell_frac=round(float(np.mean(zone2_active_fracs)) if zone2_active_fracs else 0.0, 4),
            peak_zone2_active_cell_frac=round(float(np.max(zone2_active_fracs)) if zone2_active_fracs else 0.0, 4),
            ctm_core_step_wall_s=round(ctm_core_wall_s, 4),
            zone1_detail_edges=tuple(z1_edges),
            zone2_detail_edges=tuple(sorted(set(z2_edges))),
            zone3_detail_edges=tuple(sorted(set(z3_edges))),
        )

    return Exp18ReplayResult(
        replay=rep_res,
        fire_unlock_ticks=int(fire_unlock_ticks),
        congestion_unlock_ticks=int(cong_unlock_ticks),
        congestion_human_review_ticks=int(cong_hr_ticks),
        amr_ctm_enabled=use_amr,
        ctm_core_step_wall_s=round(ctm_core_wall_s, 4),
        amr_snapshot=amr_snap,
    )


# ---------------------------------------------------------------------------
# 8. Controlled 175-Cut Mid-Corridor Resilience Audit (All Exp 18 Arms)
# ---------------------------------------------------------------------------

def run_exp18_midtown_cut_audit(
    g_detail: DynamicGraph,
    origin_veh: Mapping[int, float],
    shelters: Sequence[int],
    bundles: Mapping[str, Exp18SkeletonBundle],
    *,
    max_cuts: int = 25,
    cut_times_s: Sequence[int] = (0, 1800),
) -> dict[str, Any]:
    """Controlled mid-corridor fire-cut resilience audit on the EXACT SAME top-25 cuts as Exp 17."""
    sh_list = sorted({int(s) for s in shelters if 0 <= int(s) < g_detail.n_nodes})
    sh_set = set(sh_list)
    origins = sorted(int(o) for o, d in origin_veh.items() if float(d) > 0.0 and int(o) not in sh_set)

    # Select identical top-25 cuts using Arm_A_Pure_Trunk & Arm_B_Macro_Shortcuts (exact Exp 17 parity!)
    arm_a = bundles["Arm_A_Pure_Trunk"].skel
    arm_b = bundles["Arm_B_Macro_Shortcuts"].skel

    D_f = np.maximum(1.0, np.asarray(g_detail.D, dtype=float))
    _, nxt0 = _reverse_multi_source_dijkstra(g_detail, sh_list, D_f, np.zeros(g_detail.n_edges, dtype=bool))
    edge_dem: dict[int, float] = defaultdict(float)
    for o in origins:
        for e in _trace_path(g_detail, o, nxt0, sh_set):
            edge_dem[e] += float(origin_veh[o])

    arm_a_gt = arm_a.g_traffic
    bridged_te_to_scs: dict[int, list[MacroShortcut]] = defaultdict(list)
    for sc in arm_b.shortcuts:
        for de in sc.bridged_trunk_detail_edges:
            te_a = arm_a.detail_edge_to_traffic_edge.get(de)
            if te_a is not None:
                bridged_te_to_scs[te_a].append(sc)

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
        for de in list(full_cut_edges):
            rv_d = g_detail.reverse_edge[de]
            if rv_d is not None and rv_d in arm_a.trunk_detail_edges:
                full_cut_edges.add(int(rv_d))
        dem_seg = max((edge_dem.get(de, 0.0) for de in full_cut_edges), default=0.0)
        uniq_scs = len({sc.shortcut_id for sc in sc_list})
        scored_cuts.append((dem_seg, tuple(sorted(full_cut_edges)), uniq_scs, te_a))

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

    eval_arms = [a for a in ("Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts") + EXP18_ARMS if a in bundles]
    E = g_detail.n_edges
    N = g_detail.n_nodes
    B_clean = [INF_TIME] * E
    V_clean = [INF_TIME] * N

    # Verify zero extra shortcuts unlocked on intact clean graph (0 rat-running when intact!)
    intact_unlocked: dict[str, int] = {}
    for arm in eval_arms:
        res_intact = solve_exp18_dual_map_leave_by(
            bundles[arm], origins, B_detail_override=B_clean, V_detail_override=V_clean, arm_c_static_horizon_unlock=True
        )
        intact_unlocked[arm] = len(res_intact.unlocked_shortcut_ids)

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
            for arm in eval_arms
        }
        for c_idx, (dem_seg, cut_es, uniq_scs) in enumerate(chosen_cuts):
            B_cut = list(B_clean)
            for de in cut_es:
                B_cut[de] = int(t_cut)
            lb_ref, _, _ = solve_exact_full_leave_by(g_detail, sh_list, B_override=B_cut, V_override=V_clean)
            ref_ok = [o for o in origins if lb_ref[o] >= int(t_cut)]
            for arm in eval_arms:
                res = solve_exp18_dual_map_leave_by(
                    bundles[arm],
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

        a_disc = arm_totals["Arm_A_Pure_Trunk"]["total_false_disconnected_origins"]
        a_veh = arm_totals["Arm_A_Pure_Trunk"]["total_false_severed_veh"]
        summary_t: dict[str, Any] = {}
        for arm in eval_arms:
            st = arm_totals[arm]
            vals = st["leave_by_loss_min_vals"]
            summary_t[arm] = {
                "cuts_evaluated": st["cuts_evaluated"],
                "cuts_with_false_disconnection": st["cuts_with_false_disconnection"],
                "total_ref_reachable_origins": st["total_ref_reachable_origins"],
                "total_false_disconnected_origins": st["total_false_disconnected_origins"],
                "false_disconnection_rate_pct": round(
                    100.0 * st["total_false_disconnected_origins"] / max(1, st["total_ref_reachable_origins"]), 3
                ),
                "total_false_severed_veh": round(st["total_false_severed_veh"], 1),
                "recovery_vs_arm_a_origins_pct": round(
                    100.0 * (a_disc - st["total_false_disconnected_origins"]) / float(a_disc), 2
                ) if a_disc > 0 else None,
                "recovery_vs_arm_a_veh_pct": round(
                    100.0 * (a_veh - st["total_false_severed_veh"]) / float(a_veh), 2
                ) if a_veh > 0.0 else None,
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
        }

    return {
        "n_cuts_selected": len(chosen_cuts),
        "intact_unlocked_shortcuts_by_arm": intact_unlocked,
        "by_cut_time": per_t_cut,
    }


# ---------------------------------------------------------------------------
# 9. Single-Core Contention-Free Coupled Latency Audit (Gate G2)
# ---------------------------------------------------------------------------

def benchmark_exp18_1core_latency(
    bundle: Exp18SkeletonBundle,
    origin_veh: Mapping[int, float],
    hz_sample: Mapping[int, EdgeHazardState],
    *,
    corridors: Sequence[ExitCorridor] | None = None,
    cfg: RouterConfig = RouterConfig(),
    n_repeats: int = 5,
    t_eval_s: float = 1800.0,
) -> dict[str, Any]:
    """Contention-free 1-core (`OMP_NUM_THREADS=1`) coupled tick benchmark (`Upward + Traffic + Downward`)."""
    skel = bundle.skel
    origins = sorted(int(o) for o, d in origin_veh.items() if float(d) > 0.0 and int(o) not in set(skel.shelters_detail))
    router = AdaptiveDualMapRouter(
        bundle,
        origin_veh,
        strategy="S4",
        detail_corridors=corridors,
        cfg=cfg,
    )
    # Warm-up
    router.compute_routing_update(0.0, hz_sample)
    solve_exp18_dual_map_leave_by(bundle, origins, hazard_states=hz_sample, t_eval_s=t_eval_s)

    route_ms: list[float] = []
    lb_up_ms: list[float] = []
    lb_tr_ms: list[float] = []
    lb_dn_ms: list[float] = []
    total_ms: list[float] = []

    for r in range(max(1, int(n_repeats))):
        t0 = time.perf_counter()
        rep = router.compute_routing_update(t_eval_s + r * 300.0, hz_sample)
        lb = solve_exp18_dual_map_leave_by(bundle, origins, hazard_states=hz_sample, t_eval_s=t_eval_s + r * 300.0)
        tot = (time.perf_counter() - t0) * 1000.0
        route_ms.append(rep["wall_s"] * 1000.0)
        lb_up_ms.append(lb.upward_wall_s * 1000.0)
        lb_tr_ms.append(lb.traffic_solve_wall_s * 1000.0)
        lb_dn_ms.append(lb.downward_wall_s * 1000.0)
        total_ms.append(tot)

    return {
        "arm": bundle.arm_name,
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
        "target_under_30ms": bool(float(np.median(total_ms)) < 30.0),
    }


# ---------------------------------------------------------------------------
# 10. Pillar 3: Multi-Model 3-Regime Environmental Vulnerability Classification
# ---------------------------------------------------------------------------

def classify_origin_vulnerability_regime(
    L_free_s: int,
    L_flow_s: int,
    L_ctm_dual_s: int,
    *,
    threshold_min: float = REGIME_SHIFT_THRESHOLD_MIN,
) -> dict[str, Any]:
    """Classify a feasible community/origin (`L_free_s >= 0`) into one of 3 mutually exclusive,
    collectively exhaustive environmental-infrastructure vulnerability regimes:

      - Regime I   (Fire-Front / Topographic-Standoff Limited):
          Combined traffic shift < 15 min (fire/smoke blocks the road before traffic queues
          dominate -> mitigated by early M03 multi-sensor warning & roadside fuel thinning).
      - Regime II  (Corridor-Throat Capacity Limited):
          (L_free - L_flow) >= 15 min and (L_free - L_flow) >= (L_flow - L_CTM_dual),
          or combined shift >= 15 min with throat shift >= spillback shift
          (separating min-cut throat capacity dominates -> mitigated by contraflow & staggered
          zone lead times).
      - Regime III (Queue-Spillback & Merge-Gridlock Limited):
          (L_flow - L_CTM_dual) > max(15 min, L_free - L_flow),
          or combined shift >= 15 min with spillback shift > throat shift
          (backward junction spillback degrades clearance below point-queue max-flow ->
          mitigated by S3 corridor dispersal & Arm_C+ dynamic gating).
    """
    if L_free_s < 0:
        return {
            "feasible_free": False,
            "regime_code": "UNFEASIBLE_T0",
            "regime_label": "Blocked at t=0",
            "delta_throat_min": None,
            "delta_spill_min": None,
            "delta_total_min": None,
            "mitigation_lever": "Pre-fire evacuation / local TRA",
        }

    lf_m = float(L_free_s) / 60.0
    lfl_m = float(max(0, L_flow_s)) / 60.0 if L_flow_s >= 0 else 0.0
    lctm_m = float(max(0, L_ctm_dual_s)) / 60.0 if L_ctm_dual_s >= 0 else 0.0

    delta_throat = max(0.0, lf_m - lfl_m)
    delta_spill = max(0.0, lfl_m - lctm_m)
    eff_coupled_m = min(lfl_m, lctm_m)
    delta_total = max(0.0, lf_m - eff_coupled_m)

    # Exact pre-registered 3-regime decision tree (mutually exclusive & exhaustive)
    if (lfl_m - lctm_m) > max(threshold_min, lf_m - lfl_m) or (
        L_ctm_dual_s < 0 and lfl_m >= threshold_min
    ):
        code = "Regime_III"
        label = "Queue-Spillback & Merge-Gridlock Limited"
        mitigation = "S3 corridor dispersal & Arm_C+ dynamic gating"
    elif (lf_m - lfl_m) >= threshold_min and (lf_m - lfl_m) >= (lfl_m - lctm_m):
        code = "Regime_II"
        label = "Corridor-Throat Capacity Limited"
        mitigation = "Contraflow & staggered zone lead times"
    elif delta_total >= threshold_min:
        if delta_throat >= delta_spill:
            code = "Regime_II"
            label = "Corridor-Throat Capacity Limited"
            mitigation = "Contraflow & staggered zone lead times"
        else:
            code = "Regime_III"
            label = "Queue-Spillback & Merge-Gridlock Limited"
            mitigation = "S3 corridor dispersal & Arm_C+ dynamic gating"
    else:
        code = "Regime_I"
        label = "Fire-Front / Topographic-Standoff Limited"
        mitigation = "Early M03 multi-sensor warning & roadside fuel thinning"

    return {
        "feasible_free": True,
        "regime_code": code,
        "regime_label": label,
        "delta_throat_min": round(delta_throat, 2),
        "delta_spill_min": round(delta_spill, 2),
        "delta_total_min": round(delta_total, 2),
        "coupled_escape_margin_min": round(eff_coupled_m, 2),
        "mitigation_lever": mitigation,
    }


__all__ = [
    "AMRZoneSnapshot",
    "ARM_CONFIGS",
    "EXP18_ALL_COMPARATORS",
    "EXP18_ARMS",
    "AdaptiveDualMapRouter",
    "Exp18ArmConfig",
    "Exp18ReplayResult",
    "Exp18SkeletonBundle",
    "benchmark_exp18_1core_latency",
    "build_exp18_ablation_arms",
    "build_exp18_master_ref_full_ctm",
    "classify_origin_vulnerability_regime",
    "compute_exp18_unlocked_shortcuts",
    "discover_multiepoch_backup_trunk",
    "run_exp18_midtown_cut_audit",
    "run_exp18_ref_full_replay",
    "solve_exp18_dual_map_leave_by",
    "solve_exp18_joint_flow",
]
