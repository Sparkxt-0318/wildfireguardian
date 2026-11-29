"""Part 2 (Tier 2): Reproducible Civilian Traffic Congestion + Police Contraflow / Priority-Lane Optimization.

Couples civilian evacuation congestion and Police priority-lane / contraflow tokens cleanly
into the existing G3r_1000m + P3 (k=2) + Exact Multi-Trip MILP + Abort-Safe PNR stack:

1. Reproducible Civilian Evacuation Congestion Model (zero private data):
   - Estimates baseline civilian arterial volume by routing village populations along
     free-flow shortest paths to safe unburned shelters on OSM/Overture road classes.
   - Applies a transparent, strictly monotonic BPR-style quartic congestion multiplier
     across 3 stress levels:
       * mild:     peak 2.0x travel time
       * severe:   peak 4.0x travel time
       * gridlock: peak 6.0x travel time
2. Unified Police Resource-Token Abstraction:
   - Partitions congested arterial segments into contiguous Police contraflow corridors C_pol
     (requiring a 10-minute police arrival safety buffer before fire arrival / peak congestion).
   - Deploying a Police team (budget M in {1, 2}) to C_pol restores edge travel times from
     D_cong[e] down to min(D_cong[e], max(D_free[e], round(1.2 * D_free[e]))).
3. Joint 3-Agency Coupled Evaluation:
   - (a) Unmitigated congestion (K=0, M=0)
   - (b) Forest Service holds only (K=2, M=0)
   - (c) Police contraflow only (K=0, M=2)
   - (d) Joint 3-Agency Coupled Optimization (K=2 Forest + M=2 Police + F=2 Fire vans)
   - (e) Naive Police Baseline H_POL (highest-volume congested arterials without coupled van routing)
   with provable strict monotonicity via exact dominating-graph trip replay.
"""
from __future__ import annotations

import heapq
import itertools
import time
from dataclasses import dataclass, field

from .corridors import _PhysicalSeg, _extract_physical_segments, build_corridors_g3_reach_aware
from .data_loader import DWELL_SHELTER_S, RealSnapshot
from .fleet import (
    CREW_REACH_BUFFER_S,
    CertifiedTrip,
    FleetConfig,
    FleetContext,
    FleetScheduleResult,
    _sched_lex_key,
    select_synergy,
)
from .fleet_milp import _verify_trips_valid_on_graph
from .model import INF_TIME, DynamicGraph, RoundTripTask, contains_iv
from .robust_envelope import compute_crew_node_arrivals
from .solvers import _baseline_backward_permanent, _baseline_forward_permanent, eval_round_trip_all_villages, solve_p3_parametric

# Stress levels: peak travel-time multiplier on saturated evacuation arterials
STRESS_LEVELS: dict[str, float] = {
    "mild": 2.0,
    "severe": 4.0,
    "gridlock": 6.0,
}

# Transparent OSM/Overture road-class evacuation capacity (evacuees per hour equivalent)
ROAD_CLASS_CAPACITY_PPH: dict[str | None, float] = {
    "motorway": 3600.0,
    "trunk": 2400.0,
    "primary": 1600.0,
    "secondary": 1200.0,
    "tertiary": 800.0,
    "unclassified": 500.0,
    "residential": 500.0,
    "living_street": 400.0,
    "service": 400.0,
    "track": 300.0,
    "path": 200.0,
    None: 500.0,
}

# BPR quartic parameters: bpr_raw = BPR_ALPHA * (V/C)^BPR_BETA, normalized at BPR_REF
BPR_ALPHA = 0.15
BPR_BETA = 4.0
BPR_REF = 1.5  # saturates cleanly around V/C = (1.5 / 0.15)^(1/4) ~= 1.78

POLICE_EMERGENCY_LANE_FACTOR = 1.2
POLICE_REACH_BUFFER_S = 600  # 10-minute police arrival safety buffer before fire / peak congestion
DEFAULT_POLICE_CORRIDOR_LENGTH_M = 5000.0
DEFAULT_PEAK_CONGESTION_DEADLINE_S = 3600


@dataclass
class EdgeLoadProfile:
    vol_dir: list[float]
    vol_eff: list[float]
    vc_ratio: list[float]
    loaded_edge_count: int
    max_vc_ratio: float


@dataclass
class CongestionModelResult:
    stress_level: str
    peak_multiplier: float
    D_free: list[int]
    D_cong: list[int]
    multipliers: list[float]
    edge_loads: EdgeLoadProfile
    congested_edge_count: int
    mean_congested_multiplier: float


@dataclass
class PoliceCorridorInfo:
    police_id: int
    name: str
    edges: list[int]
    undirected_count: int
    length_m: float
    road_names: list[str]
    road_classes: list[str]
    total_delay_saved_s: int
    volume_weighted_delay: float
    max_vc_ratio: float
    earliest_block_s: int | None
    police_travel_s: int | None
    margin_before_fire_s: int | None
    admissible: bool
    centroid_xy: tuple[float, float] | None = None


@dataclass
class ThreeAgencyPolicyResult:
    policy_name: str
    forest_corridors: list[int]
    forest_holds_s: dict[int, int]
    forest_exact_min_holds_s: dict[int, int]
    police_corridors: list[int]
    police_corridor_names: list[str]
    schedule: FleetScheduleResult
    wall_s: float = 0.0
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Graph Utilities (Clear Graph, Snapshot Cloning, Exact Monotone Trip Replay)
# ---------------------------------------------------------------------------

def build_clear_graph(g_free: DynamicGraph, *, dwell_shelter_s: int = DWELL_SHELTER_S) -> DynamicGraph:
    """Return unblocked free-flow graph `g_clear` (zero fire blocks, shelters open [0, H-dwell])."""
    H = g_free.H
    hi_sh = max(0, H - dwell_shelter_s)
    clear_B = [[] for _ in range(g_free.n_edges)]
    clear_W = [[] for _ in range(g_free.n_nodes)]
    clear_VB = [[] for _ in range(g_free.n_nodes)]
    clear_A = [[(0, hi_sh)] if g_free.A[e] else [] for e in range(g_free.n_edges)]
    clear_AN = {v: [(0, hi_sh)] for v, ivs in g_free.AN.items() if ivs}
    return DynamicGraph(
        H=H,
        n_nodes=g_free.n_nodes,
        tail=g_free.tail,
        head=g_free.head,
        D=list(g_free.D),
        waitable=list(g_free.waitable),
        forbidden=set(g_free.forbidden),
        B=clear_B,
        W=clear_W,
        VBlock=clear_VB,
        A=clear_A,
        AN=clear_AN,
        length_m=list(g_free.length_m),
        reverse_edge=list(g_free.reverse_edge),
        node_xy=g_free.node_xy,
        edge_names=g_free.edge_names,
        edge_classes=g_free.edge_classes,
        source_ways=g_free.source_ways,
    )


def clone_graph_with_D(g: DynamicGraph, new_D: list[int]) -> DynamicGraph:
    """Fast shallow clone of DynamicGraph replacing travel times `D` while preserving topology & blocking."""
    g2 = DynamicGraph.__new__(DynamicGraph)
    g2.H = g.H
    g2.n_nodes = g.n_nodes
    g2.tail = g.tail
    g2.head = g.head
    g2.D = list(new_D)
    g2.waitable = g.waitable
    g2.forbidden = g.forbidden
    g2.B = g.B
    g2.W = g.W
    g2.VBlock = g.VBlock
    g2.A = g.A
    g2.AN = g.AN
    g2.length_m = g.length_m
    g2.reverse_edge = g.reverse_edge
    g2.corridor_of_edge = g.corridor_of_edge
    g2.corridors = g.corridors
    g2.node_xy = g.node_xy
    g2.edge_names = g.edge_names
    g2.edge_classes = g.edge_classes
    g2.source_ways = g.source_ways
    g2.out = g.out
    g2.inc = g.inc
    g2.pred_edges = g.pred_edges
    g2.succ_edges = g.succ_edges
    return g2


def clone_snapshot_with_graph(snap: RealSnapshot, g_new: DynamicGraph) -> RealSnapshot:
    """Return a RealSnapshot pointing to `g_new` with a fresh `extra` dict (stripping static fleet cache)."""
    extra_clean = {k: v for k, v in snap.extra.items() if k != "_static_fleet_cache"}
    return RealSnapshot(
        event=snap.event,
        snapshot_id=snap.snapshot_id,
        issue_label=snap.issue_label,
        data_source=snap.data_source,
        graph=g_new,
        task=snap.task,
        staging_depots=list(snap.staging_depots),
        staging_names=dict(snap.staging_names),
        village_meta=snap.village_meta,
        shelter_meta=snap.shelter_meta,
        fire_head_xy=snap.fire_head_xy,
        human_review_required=snap.human_review_required,
        human_review_reason=snap.human_review_reason,
        extra=extra_clean,
    )


def police_restored_edge_time(
    d_free: int,
    d_cong: int,
    *,
    factor: float = POLICE_EMERGENCY_LANE_FACTOR,
) -> int:
    """Exact restored travel time under Police contraflow / emergency-only lane."""
    target = max(int(d_free), int(round(factor * int(d_free))))
    return min(int(d_cong), target)


def replay_trips_on_dominating_graph(
    g_dom: DynamicGraph,
    trips: list[CertifiedTrip],
    tau_load: int,
    *,
    dwell_shelter_s: int = DWELL_SHELTER_S,
) -> list[CertifiedTrip] | None:
    """Exactly replay every van's certified edge-by-edge trip sequence on a dominating graph `g_dom`
    (D_dom <= D_orig and B_dom >= B_orig). Returns replayed CertifiedTrip list with updated exact
    timestamps, or None if validation fails.

    Under permanent blocking, this mathematically guarantees strict monotonicity across both
    Police contraflow speed restoration and Forest Service fire holds.
    """
    if not trips:
        return []
    by_van: dict[int, list[CertifiedTrip]] = {}
    for tr in trips:
        by_van.setdefault(tr.van_id, []).append(tr)

    replayed: list[CertifiedTrip] = []
    H = g_dom.H
    B_dom = [g_dom.B[e][0][0] if g_dom.B[e] else INF_TIME for e in range(g_dom.n_edges)]

    for fid in sorted(by_van):
        seq = sorted(by_van[fid], key=lambda t: (t.trip_index, t.depart_t))
        t_cur = 0
        for idx, tr in enumerate(seq, start=1):
            t_dep = t_cur if idx > 1 else min(t_cur, tr.depart_t)
            t = t_dep
            out_new: list[tuple[int, int]] = []
            for e, _old_enter in tr.outbound_edges:
                if t >= B_dom[e] or t + g_dom.D[e] > H:
                    return None
                out_new.append((e, t))
                t += g_dom.D[e]
            t_arr_v = t
            load_end = t_arr_v + tau_load
            vb = g_dom.VBlock[tr.village][0][0] if g_dom.VBlock[tr.village] else INF_TIME
            if load_end > H or load_end >= vb:
                return None
            t = load_end
            in_new: list[tuple[int, int]] = []
            for e, _old_enter in tr.inbound_edges:
                if t >= B_dom[e] or t + g_dom.D[e] > H:
                    return None
                in_new.append((e, t))
                t += g_dom.D[e]
            t_arr_s = t
            if t_arr_s + dwell_shelter_s > H:
                return None
            if in_new:
                last_e = in_new[-1][0]
                if not contains_iv(g_dom.A[last_e], t_arr_s):
                    return None
            replayed.append(
                CertifiedTrip(
                    van_id=tr.van_id,
                    trip_index=idx,
                    start_node=tr.start_node,
                    depart_t=t_dep,
                    village=tr.village,
                    village_name=tr.village_name,
                    arrive_village_t=t_arr_v,
                    load_end_t=load_end,
                    depart_village_t=load_end,
                    shelter=tr.shelter,
                    shelter_name=tr.shelter_name,
                    arrive_shelter_t=t_arr_s,
                    residents_transported=tr.residents_transported,
                    outbound_edges=out_new,
                    inbound_edges=in_new,
                )
            )
            t_cur = t_arr_s + dwell_shelter_s

    replayed.sort(key=lambda tr: (tr.depart_t, tr.van_id, tr.trip_index))
    if not _verify_trips_valid_on_graph(g_dom, B_dom, replayed):
        return None
    return replayed


# ---------------------------------------------------------------------------
# 1. Reproducible Civilian Evacuation Congestion Model
# ---------------------------------------------------------------------------

def estimate_civilian_edge_loads(
    g_free: DynamicGraph,
    village_pop: dict[int, float],
    target_shelters: list[int],
) -> EdgeLoadProfile:
    """Estimate civilian arterial loads by routing village populations along free-flow shortest
    paths to the nearest shelter in `target_shelters` on OSM/Overture road classes."""
    N = g_free.n_nodes
    E = g_free.n_edges
    dist = [INF_TIME] * N
    next_edge = [-1] * N
    pq: list[tuple[int, int]] = []
    for s in target_shelters:
        if 0 <= s < N:
            dist[s] = 0
            heapq.heappush(pq, (0, s))

    D = g_free.D
    tail = g_free.tail
    inc = g_free.inc
    while pq:
        d, u = heapq.heappop(pq)
        if d != dist[u]:
            continue
        for e in inc[u]:
            v = tail[e]
            nd = d + D[e]
            if nd < dist[v]:
                dist[v] = nd
                next_edge[v] = e
                heapq.heappush(pq, (nd, v))

    vol_dir = [0.0] * E
    for v, pop in village_pop.items():
        if pop <= 0 or not (0 <= v < N):
            continue
        cur = v
        seen: set[int] = set()
        while next_edge[cur] != -1 and cur not in seen:
            seen.add(cur)
            e = next_edge[cur]
            vol_dir[e] += float(pop)
            cur = g_free.head[e]

    vol_eff = [0.0] * E
    vc_ratio = [0.0] * E
    loaded = 0
    max_vc = 0.0
    classes = g_free.edge_classes
    rev_arr = g_free.reverse_edge
    for e in range(E):
        rev = rev_arr[e]
        cls = classes[e] if classes is not None else None
        cap = ROAD_CLASS_CAPACITY_PPH.get(cls, 500.0)
        if rev is not None and 0 <= rev < E:
            # Divided highways experience partial opposing spillover (0.4x); undivided 2-lane roads share full bidirectional queue
            opp_w = 0.4 if cls in ("motorway", "trunk") else 1.0
            ve = vol_dir[e] + opp_w * vol_dir[rev]
        else:
            ve = vol_dir[e]
        vol_eff[e] = ve
        if ve > 0.0:
            loaded += 1
            r = ve / cap
            vc_ratio[e] = r
            if r > max_vc:
                max_vc = r

    return EdgeLoadProfile(
        vol_dir=vol_dir,
        vol_eff=vol_eff,
        vc_ratio=vc_ratio,
        loaded_edge_count=loaded,
        max_vc_ratio=round(max_vc, 4),
    )


def build_congested_graph(
    g_free: DynamicGraph,
    edge_loads: EdgeLoadProfile,
    *,
    stress_level: str = "severe",
    peak_multiplier: float | None = None,
) -> tuple[DynamicGraph, CongestionModelResult]:
    """Apply transparent, monotonic BPR-style quartic congestion multiplier to `g_free`.

    Guarantees `D_free[e] <= D_mild[e] <= D_severe[e] <= D_gridlock[e]` for every edge `e`.
    """
    if peak_multiplier is None:
        if stress_level not in STRESS_LEVELS:
            raise ValueError(f"Unknown stress_level={stress_level!r}; expected one of {sorted(STRESS_LEVELS)}")
        m_peak = STRESS_LEVELS[stress_level]
    else:
        m_peak = float(peak_multiplier)
        if m_peak < 1.0:
            raise ValueError("peak_multiplier must be >= 1.0")

    D_free = list(g_free.D)
    D_cong = list(D_free)
    mults = [1.0] * g_free.n_edges
    cong_cnt = 0
    mult_sum = 0.0

    for e, rho in enumerate(edge_loads.vc_ratio):
        if rho <= 0.0 or m_peak <= 1.0:
            continue
        bpr_raw = BPR_ALPHA * (rho ** BPR_BETA)
        frac = min(1.0, bpr_raw / BPR_REF)
        mult = 1.0 + (m_peak - 1.0) * frac
        d_new = max(D_free[e], int(round(D_free[e] * mult)))
        D_cong[e] = d_new
        mults[e] = mult
        if d_new > D_free[e]:
            cong_cnt += 1
            mult_sum += mult

    g_cong = clone_graph_with_D(g_free, D_cong)
    res = CongestionModelResult(
        stress_level=stress_level,
        peak_multiplier=m_peak,
        D_free=D_free,
        D_cong=D_cong,
        multipliers=mults,
        edge_loads=edge_loads,
        congested_edge_count=cong_cnt,
        mean_congested_multiplier=round(mult_sum / cong_cnt, 3) if cong_cnt > 0 else 1.0,
    )
    return g_cong, res


def build_snapshot_congestion(
    snap: RealSnapshot,
    *,
    stress_level: str = "severe",
    peak_multiplier: float | None = None,
) -> tuple[RealSnapshot, CongestionModelResult]:
    """Build a congested RealSnapshot using unburned-shelter civilian shortest-path loads."""
    g_free = snap.graph
    unburned_sh = [s for s in snap.task.shelters if snap.shelter_meta[s].fire_arrival_s is None]
    target_sh = unburned_sh if unburned_sh else list(snap.task.shelters)
    v_pop = {v: float(vm.pop_total) for v, vm in snap.village_meta.items()}
    loads = estimate_civilian_edge_loads(g_free, v_pop, target_sh)
    g_cong, cong_res = build_congested_graph(
        g_free, loads, stress_level=stress_level, peak_multiplier=peak_multiplier
    )
    return clone_snapshot_with_graph(snap, g_cong), cong_res


# ---------------------------------------------------------------------------
# 2. Police Priority-Lane / Contraflow Corridor Abstraction
# ---------------------------------------------------------------------------

def build_police_corridors(
    g_cong: DynamicGraph,
    D_free: list[int],
    edge_loads: EdgeLoadProfile,
    staging_depots: list[int],
    *,
    length_budget_m: float = DEFAULT_POLICE_CORRIDOR_LENGTH_M,
    buffer_s: int = POLICE_REACH_BUFFER_S,
    peak_congestion_deadline_s: int | None = DEFAULT_PEAK_CONGESTION_DEADLINE_S,
    g_approach: DynamicGraph | None = None,
    factor: float = POLICE_EMERGENCY_LANE_FACTOR,
) -> dict[int, PoliceCorridorInfo]:
    """Partition congested arterial physical road segments into contiguous Police contraflow
    corridors of length <= `length_budget_m`, annotated with 10-minute police arrival margins."""
    segs, _ = _extract_physical_segments(g_cong)
    D_pol = [police_restored_edge_time(D_free[e], g_cong.D[e], factor=factor) for e in range(g_cong.n_edges)]

    # Keep physical segments that are not already burning at t=0 and strictly benefit from Police priority lane
    cong_segs: list[_PhysicalSeg] = []
    seg_saved: dict[int, int] = {}
    seg_vc: dict[int, float] = {}
    seg_vwd: dict[int, float] = {}
    for s in segs:
        if s.blocked_at_zero:
            continue
        saved = sum(g_cong.D[de] - D_pol[de] for de in s.dir_edges)
        if saved <= 0:
            continue
        cong_segs.append(s)
        seg_saved[s.seg_id] = max(1, int(round(saved / len(s.dir_edges))))
        seg_vc[s.seg_id] = max(edge_loads.vc_ratio[de] for de in s.dir_edges)
        max_ve = max(edge_loads.vol_eff[de] for de in s.dir_edges)
        seg_vwd[s.seg_id] = max_ve * s.length_m

    node_to_csegs: dict[int, list[int]] = {}
    for s in cong_segs:
        node_to_csegs.setdefault(s.u, []).append(s.seg_id)
        node_to_csegs.setdefault(s.v, []).append(s.seg_id)

    # Seed from heaviest congested arterial segments first
    ordered = sorted(
        cong_segs,
        key=lambda s: (-seg_vc[s.seg_id], -seg_saved[s.seg_id], s.road_name or "", s.seg_id),
    )

    assigned: set[int] = set()
    groups: list[list[_PhysicalSeg]] = []
    for seed in ordered:
        if seed.seg_id in assigned:
            continue
        assigned.add(seed.seg_id)
        grp = [seed]
        cur_len = seed.length_m
        grp_names = {seed.road_name} if seed.road_name else set()
        grp_ways = {seed.source_way} if seed.source_way is not None else set()
        grp_cls = {seed.road_class} if seed.road_class else set()
        frontier = {seed.u, seed.v}

        while cur_len < length_budget_m:
            best_cand: _PhysicalSeg | None = None
            best_key = None
            for fn in list(frontier):
                for nsid in node_to_csegs.get(fn, ()):
                    if nsid in assigned:
                        continue
                    cand = segs[nsid]
                    if cur_len + cand.length_m > length_budget_m:
                        continue
                    same_name = 0 if (cand.road_name and cand.road_name in grp_names) else 1
                    same_way = 0 if (cand.source_way is not None and cand.source_way in grp_ways) else 1
                    same_cls = 0 if (cand.road_class and cand.road_class in grp_cls) else 1
                    key = (same_name, same_way, same_cls, -seg_vc[nsid], -seg_saved[nsid], cand.seg_id)
                    if best_key is None or key < best_key:
                        best_key = key
                        best_cand = cand
            if best_cand is None:
                break
            assigned.add(best_cand.seg_id)
            grp.append(best_cand)
            cur_len += best_cand.length_m
            if best_cand.road_name:
                grp_names.add(best_cand.road_name)
            if best_cand.source_way is not None:
                grp_ways.add(best_cand.source_way)
            if best_cand.road_class:
                grp_cls.add(best_cand.road_class)
            frontier.add(best_cand.u)
            frontier.add(best_cand.v)
        groups.append(grp)

    # Police arrival times from staging depots (emergency pre-deployment approach)
    g_pol_app = g_approach if g_approach is not None else clone_graph_with_D(g_cong, D_free)
    pol_arr = compute_crew_node_arrivals(g_pol_app, staging_depots)
    eff_peak_dl = min(g_cong.H, peak_congestion_deadline_s) if peak_congestion_deadline_s is not None else g_cong.H

    corridors: dict[int, PoliceCorridorInfo] = {}
    for pid, grp in enumerate(groups):
        dir_edges = [de for s in grp for de in s.dir_edges]
        tot_len = round(sum(s.length_m for s in grp), 1)
        names = sorted({s.road_name for s in grp if s.road_name})
        classes = sorted({s.road_class for s in grp if s.road_class})
        onsets = [s.earliest_future_block_s for s in grp if s.earliest_future_block_s is not None]
        eb = min(onsets) if onsets else None

        best_t = INF_TIME
        for s in grp:
            if pol_arr[s.u] < best_t:
                best_t = pol_arr[s.u]
            if pol_arr[s.v] < best_t:
                best_t = pol_arr[s.v]

        pol_t = None if best_t >= INF_TIME else int(best_t)
        if pol_t is None:
            admissible = False
            margin_fire = None
        else:
            if eb is not None:
                margin_fire = int(eb - pol_t)
                admissible = (eb > 0) and (margin_fire >= buffer_s) and (pol_t + buffer_s <= eff_peak_dl)
            else:
                margin_fire = None
                admissible = (pol_t + buffer_s <= eff_peak_dl)

        cxy = None
        if g_cong.node_xy is not None:
            xs = [0.5 * (g_cong.node_xy[s.u][0] + g_cong.node_xy[s.v][0]) for s in grp]
            ys = [0.5 * (g_cong.node_xy[s.u][1] + g_cong.node_xy[s.v][1]) for s in grp]
            cxy = (sum(xs) / len(xs), sum(ys) / len(ys))

        label = f"{names[0]} (POL:{pid})" if names else f"POL:{pid}"
        corridors[pid] = PoliceCorridorInfo(
            police_id=pid,
            name=label,
            edges=dir_edges,
            undirected_count=len(grp),
            length_m=tot_len,
            road_names=names,
            road_classes=classes,
            total_delay_saved_s=int(sum(seg_saved[s.seg_id] for s in grp)),
            volume_weighted_delay=round(sum(seg_vwd[s.seg_id] for s in grp), 1),
            max_vc_ratio=round(max(seg_vc[s.seg_id] for s in grp), 3),
            earliest_block_s=eb,
            police_travel_s=pol_t,
            margin_before_fire_s=margin_fire,
            admissible=bool(admissible),
            centroid_xy=cxy,
        )
    return corridors


def apply_police_contraflow(
    g_cong: DynamicGraph,
    D_free: list[int],
    police_corridors: dict[int, PoliceCorridorInfo],
    selected_pids: list[int] | set[int] | tuple[int, ...],
    *,
    factor: float = POLICE_EMERGENCY_LANE_FACTOR,
) -> DynamicGraph:
    """Apply Police priority-lane / contraflow speed restoration on `selected_pids`.

    Every edge `e` in an active Police corridor has its travel time lowered from `g_cong.D[e]`
    to `min(g_cong.D[e], max(D_free[e], round(factor * D_free[e])))`.
    """
    if not selected_pids:
        return g_cong
    D_new = list(g_cong.D)
    for pid in selected_pids:
        pinfo = police_corridors.get(int(pid))
        if pinfo is None:
            continue
        for e in pinfo.edges:
            D_new[e] = police_restored_edge_time(D_free[e], D_new[e], factor=factor)
    return clone_graph_with_D(g_cong, D_new)


# ---------------------------------------------------------------------------
# 3. 3-Agency Coupled Optimization (Forest Service + Police + Fire Vans)
# ---------------------------------------------------------------------------

def _threatened_pool_on_graph(snap: RealSnapshot, g: DynamicGraph) -> list[int]:
    """Fixed active threatened-village target pool on `g` (excluding already burning a==0)."""
    g_clr = build_clear_graph(g)
    rt_clr = eval_round_trip_all_villages(g_clr, snap.task)
    rt_g = eval_round_trip_all_villages(g, snap.task)
    out = []
    for v in snap.task.villages:
        vm = snap.village_meta[v]
        if vm.fire_arrival_s == 0:
            continue
        lb_g = rt_g[v][-1][1] if rt_g[v] else None
        lb_c = rt_clr[v][-1][1] if rt_clr[v] else None
        if lb_g is None or vm.fire_arrival_s is not None or (lb_c is not None and lb_g < lb_c):
            out.append(v)
    return out


def _screen_police_corridors(
    snap_cong: RealSnapshot,
    D_free: list[int],
    police_corridors: dict[int, PoliceCorridorInfo],
    threatened_pool: list[int],
    admissible_pids: list[int],
    *,
    top_n_exact_screen: int = 12,
) -> list[tuple[tuple[int, float, int], int]]:
    """Fast screening of admissible Police corridors using round-trip congestion-relief impact."""
    g_cong = snap_cong.graph
    if not admissible_pids:
        return []

    # 1. Pre-rank by how much congestion delay lies on shortest paths to/from threatened villages
    edge_to_pid: dict[int, int] = {}
    for pid in admissible_pids:
        for e in police_corridors[pid].edges:
            edge_to_pid[e] = pid

    # Forward shortest-path tree on g_cong from primary staging depots
    pid_path_score: dict[int, float] = {pid: 0.0 for pid in admissible_pids}
    t_pool_set = set(threatened_pool)
    for dep in snap_cong.staging_depots[:2]:
        dist = [INF_TIME] * g_cong.n_nodes
        pe = [-1] * g_cong.n_nodes
        dist[dep] = 0
        pq = [(0, dep)]
        while pq:
            d, u = heapq.heappop(pq)
            if d != dist[u]:
                continue
            for e in g_cong.out[u]:
                nd = d + g_cong.D[e]
                w = g_cong.head[e]
                if nd < dist[w]:
                    dist[w] = nd
                    pe[w] = e
                    heapq.heappush(pq, (nd, w))
        for v in threatened_pool:
            cur = v
            seen: set[int] = set()
            while pe[cur] != -1 and cur not in seen:
                seen.add(cur)
                e = pe[cur]
                pid = edge_to_pid.get(e)
                if pid is not None:
                    d_pol = police_restored_edge_time(D_free[e], g_cong.D[e])
                    pid_path_score[pid] += float(g_cong.D[e] - d_pol)
                cur = g_cong.tail[e]

    # Backward shortest-path tree from safe shelters on g_cong
    dist_b = [INF_TIME] * g_cong.n_nodes
    ne = [-1] * g_cong.n_nodes
    pq_b: list[tuple[int, int]] = []
    for s in snap_cong.task.shelters:
        dist_b[s] = 0
        heapq.heappush(pq_b, (0, s))
    while pq_b:
        d, u = heapq.heappop(pq_b)
        if d != dist_b[u]:
            continue
        for e in g_cong.inc[u]:
            w = g_cong.tail[e]
            nd = d + g_cong.D[e]
            if nd < dist_b[w]:
                dist_b[w] = nd
                ne[w] = e
                heapq.heappush(pq_b, (nd, w))
    for v in threatened_pool:
        cur = v
        seen = set()
        while ne[cur] != -1 and cur not in seen:
            seen.add(cur)
            e = ne[cur]
            pid = edge_to_pid.get(e)
            if pid is not None:
                d_pol = police_restored_edge_time(D_free[e], g_cong.D[e])
                pid_path_score[pid] += float(g_cong.D[e] - d_pol)
            cur = g_cong.head[e]

    pre_ranked = sorted(
        admissible_pids,
        key=lambda pid: (-pid_path_score[pid], -police_corridors[pid].total_delay_saved_s, pid),
    )

    # 2. Exact round-trip leave-by & turnaround screening on top_n_exact_screen candidates
    base_rt = eval_round_trip_all_villages(g_cong, snap_cong.task)
    base_lb = {v: (base_rt[v][-1][1] if base_rt[v] else None) for v in threatened_pool}
    base_ear = {v: (base_rt[v][0][0] if base_rt[v] else None) for v in threatened_pool}

    scored: list[tuple[tuple[int, float, int], int]] = []
    for pid in pre_ranked[:top_n_exact_screen]:
        g_p = apply_police_contraflow(g_cong, D_free, police_corridors, [pid])
        rt_p = eval_round_trip_all_villages(g_p, snap_cong.task)
        unlocked = 0
        gain_s = 0.0
        for v in threatened_pool:
            if not rt_p[v]:
                continue
            ear_p, lb_p = rt_p[v][0][0], rt_p[v][-1][1]
            if base_lb[v] is None:
                unlocked += 1
                gain_s += float(max(600, lb_p - ear_p + 600))
            else:
                gain_s += float(max(0, lb_p - base_lb[v])) + float(max(0, (base_ear[v] or ear_p) - ear_p))
        # Add path travel-time savings so fast multi-trip turnarounds also rank high
        score_val = gain_s + 0.5 * pid_path_score[pid]
        scored.append(((unlocked, round(score_val, 2), police_corridors[pid].total_delay_saved_s), pid))

    scored.sort(reverse=True)
    return scored


def evaluate_three_agency_suite(
    snap_free: RealSnapshot,
    *,
    stress_level: str = "severe",
    F: int = 2,
    C_van: int = 8,
    tau_load: int = 600,
    K_forest: int = 2,
    M_police: int = 2,
    shelter_constrained: bool = False,
    crew_reachability_filter: bool = True,
    priority_mode: str = "throughput_first",
    abort_safe_filter: bool = False,
    max_entrapment_exposure_s: int = 0,
    police_corridor_length_m: float = DEFAULT_POLICE_CORRIDOR_LENGTH_M,
    extra_joint_police_sets: list[tuple[int, ...]] | None = None,
) -> dict:
    """Evaluate all 5 multi-agency policies on `snap_free` under civilian traffic `stress_level`:
      (a) baseline_unmitigated   (K=0, M=0)
      (b) forest_only            (K=K_forest, M=0)
      (c) police_only            (K=0, M=M_police)
      (d) joint_3agency          (K=K_forest, M=M_police)
      (e) naive_police_h_pol     (K=0, M=M_police, highest-volume congested arterials blindly)

    Guarantees strict monotonicity across Police and Forest interventions via exact dominating-graph
    incumbent replay, and tests explicitly for super-additive cross-agency synergy.
    """
    t_all = time.perf_counter()
    snap_cong, cong_res = build_snapshot_congestion(snap_free, stress_level=stress_level)
    g_free = snap_free.graph
    g_cong = snap_cong.graph
    D_free = cong_res.D_free

    pol_corrs = build_police_corridors(
        g_cong,
        D_free,
        cong_res.edge_loads,
        snap_cong.staging_depots,
        length_budget_m=police_corridor_length_m,
        g_approach=g_free,
    )
    adm_pids = sorted(pid for pid, p in pol_corrs.items() if p.admissible)
    prot = set(snap_cong.task.villages) | set(snap_cong.task.shelters) | set(snap_cong.staging_depots)

    # Fixed threatened target pool anchored to g_cong (invariant across all 5 policies!)
    fixed_pool = _threatened_pool_on_graph(snap_cong, g_cong)

    # Shared certified-trips incumbent registry keyed by police_set (tuple of sorted pids)
    # Every police_set -> best (lex_key, trips) certified with K=0 (and per-forest holds inside FleetContext)
    pol_best_incumbents: dict[tuple[int, ...], tuple[tuple[int, ...], list[CertifiedTrip]]] = {}

    def _make_fleet_cfg(K_val: int) -> FleetConfig:
        return FleetConfig(
            F=F,
            C_van=C_van,
            tau_load=tau_load,
            shelter_constrained=shelter_constrained,
            K=K_val,
            max_hold_s=3600,
            crew_reachability_filter=crew_reachability_filter,
            extreme_regime_gate=False,
            dispatcher="milp",
            priority_mode=priority_mode,
            tail_completion=True,
            abort_safe_filter=abort_safe_filter,
            max_entrapment_exposure_s=max_entrapment_exposure_s,
        )

    def _lex_of_trips(trips: list[CertifiedTrip], trapped_set: set[int]) -> tuple[int, ...]:
        sv = {tr.village for tr in trips}
        res_tot = sum(tr.residents_transported for tr in trips)
        if priority_mode == "trapped_equity_first":
            tv = {tr.village for tr in trips if tr.village in trapped_set}
            tp = sum(1 for tr in trips if tr.village in trapped_set)
            return (len(tv), tp, len(trips), len(sv), res_tot)
        return (len(trips), len(sv), res_tot)

    # Compute baseline trapped villages on unmitigated g_cong (consistent anchor for trapped-equity mode!)
    crew_tn_0 = compute_crew_node_arrivals(g_cong, snap_cong.staging_depots)
    gc_0, _ = build_corridors_g3_reach_aware(g_cong, 1000.0, crew_tn_0, CREW_REACH_BUFFER_S, prot)
    hg_0 = solve_p3_parametric(gc_0, snap_cong.task, k=2)
    cfg_base = _make_fleet_cfg(K_forest)
    ctx_0 = FleetContext(
        snap_cong, gc_0, hg_0, cfg_base,
        override_threatened_villages=fixed_pool,
    )
    anchor_trapped_set = set(ctx_0.baseline_trapped_villages)

    # (a) Unmitigated baseline (K=0, M=0)
    t_a = time.perf_counter()
    res_base = ctx_0.baseline_schedule
    pol_best_incumbents[()] = (_lex_of_trips(res_base.trips, anchor_trapped_set), list(res_base.trips))
    pol_a = ThreeAgencyPolicyResult(
        policy_name="unmitigated_K0_M0",
        forest_corridors=[],
        forest_holds_s={},
        forest_exact_min_holds_s={},
        police_corridors=[],
        police_corridor_names=[],
        schedule=res_base,
        wall_s=round(time.perf_counter() - t_a, 4),
    )

    # Helper to certify K=0 schedule on police set P with exact dominating-graph incumbent replay
    pol_ctx_cache: dict[tuple[int, ...], tuple[FleetContext, DynamicGraph]] = {(): (ctx_0, gc_0)}
    pol_k0_cache: dict[tuple[int, ...], FleetScheduleResult] = {(): res_base}

    def _best_replayed_incumbent(g_target: DynamicGraph, pids_tup: tuple[int, ...]) -> list[CertifiedTrip] | None:
        pset = set(pids_tup)
        best_k = None
        best_tr = None
        for sub_p, (rk, trs) in pol_best_incumbents.items():
            if set(sub_p).issubset(pset):
                if best_k is None or rk > best_k:
                    rep = replay_trips_on_dominating_graph(g_target, trs, tau_load)
                    if rep is not None:
                        best_k = rk
                        best_tr = rep
        return best_tr

    def _certify_police_only(pids_tup: tuple[int, ...]) -> FleetScheduleResult:
        pids_tup = tuple(sorted(set(pids_tup)))
        if pids_tup in pol_k0_cache:
            return pol_k0_cache[pids_tup]
        g_p = apply_police_contraflow(g_cong, D_free, pol_corrs, pids_tup)
        snap_p = clone_snapshot_with_graph(snap_cong, g_p)
        # Lightweight context (reuse gc_0 corridor ids; P3 not needed for K=0)
        gc_p = g_p.with_corridors(gc_0.corridor_of_edge, gc_0.corridors)
        cfg_k0 = _make_fleet_cfg(0)
        # Seed replayed subset incumbent to guarantee 100% strict monotonicity
        inc_trips = _best_replayed_incumbent(gc_p, pids_tup)
        ctx_p = FleetContext(
            snap_p, gc_p, hg_0, cfg_k0,
            override_threatened_villages=fixed_pool,
            precomputed_baseline=res_base,
        )
        # Anchor trapped set to unmitigated g_cong so equity comparisons are strictly consistent!
        ctx_p.baseline_trapped_villages = set(anchor_trapped_set)
        if inc_trips is not None:
            ctx_p._monotonic_incumbents[((-1, 1),)] = (_lex_of_trips(inc_trips, anchor_trapped_set), inc_trips)
        # Run certify_schedule directly using solve_exact_fleet_milp with replayed incumbent
        B_def = [gc_p.B[e][0][0] if gc_p.B[e] else INF_TIME for e in range(gc_p.n_edges)]
        best_g_all = _baseline_backward_permanent(gc_p, set(snap_p.task.shelters))
        v_lb_all = {}
        for v in ctx_p.threatened_villages:
            vb = gc_p.VBlock[v][0][0] if gc_p.VBlock[v] else INF_TIME
            lb = -1
            for j in gc_p.out[v]:
                if best_g_all[j] >= 0:
                    cand = min(best_g_all[j] - gc_p.D[j], B_def[j] - 1)
                    if cand > lb:
                        lb = cand
            if vb < INF_TIME:
                lb = min(lb, vb - 1)
            v_lb_all[v] = lb
        from .fleet_milp import MILPDispatcherConfig, solve_exact_fleet_milp
        abort_ok_fn = None
        v_esc_lb = None
        if cfg_k0.abort_safe_filter:
            from .abort_safety import make_abort_trip_filter
            abort_ok_fn, v_esc_lb = make_abort_trip_filter(
                gc_p, set(snap_p.task.shelters), ctx_p.threatened_villages,
                max_entrapment_exposure_s=cfg_k0.max_entrapment_exposure_s,
            )
        t_start = time.perf_counter()
        fwd_cache: dict = {}
        trips, served_vs, res_tot, milp_meta = solve_exact_fleet_milp(
            ctx_p, gc_p, B_def, best_g_all, v_lb_all, fwd_cache,
            cfg_milp=MILPDispatcherConfig(grid_step_s=cfg_k0.milp_grid_step_s),
            baseline_incumbent=inc_trips,
            trapped_set=anchor_trapped_set,
            abort_trip_ok_fn=abort_ok_fn,
            village_escape_lb=v_esc_lb,
        )
        # Double-check incumbent dominance against replayed subset incumbent
        if inc_trips is not None and _lex_of_trips(inc_trips, anchor_trapped_set) > _lex_of_trips(trips, anchor_trapped_set):
            trips = inc_trips
            served_vs = {tr.village for tr in trips}
            res_tot = sum(tr.residents_transported for tr in trips)

        trapped_resc = served_vs & anchor_trapped_set
        trapped_p = sum(1 for tr in trips if tr.village in anchor_trapped_set)
        trapped_r = sum(tr.residents_transported for tr in trips if tr.village in anchor_trapped_set)
        sched = FleetScheduleResult(
            selected_corridors=[],
            budget_holds_s={},
            exact_min_holds_s={},
            trips=trips,
            certified_pickups=len(trips),
            residents_transported=res_tot,
            villages_served=served_vs,
            villages_unlocked=served_vs - res_base.villages_served,
            additional_pickups_vs_base=len(trips) - res_base.certified_pickups,
            leave_by_gained_min=0.0,
            crew_minutes_saved_vs_60m=0.0,
            wasted_holds_count=0,
            wasted_corridor_ids=[],
            per_corridor_additional_pickups={},
            trapped_villages_rescued=trapped_resc,
            trapped_pickups=trapped_p,
            trapped_residents_transported=trapped_r,
            wall_s=round(time.perf_counter() - t_start, 4),
            extra=dict(milp_meta),
        )
        pol_k0_cache[pids_tup] = sched
        pol_best_incumbents[pids_tup] = (_lex_of_trips(trips, anchor_trapped_set), list(trips))
        return sched

    # (b) Forest Service holds only (K=K_forest, M=0)
    t_b = time.perf_counter()
    res_forest = select_synergy(ctx_0) if K_forest > 0 else res_base
    pol_b = ThreeAgencyPolicyResult(
        policy_name=f"forest_only_K{K_forest}_M0",
        forest_corridors=list(res_forest.selected_corridors),
        forest_holds_s=dict(res_forest.budget_holds_s),
        forest_exact_min_holds_s=dict(res_forest.exact_min_holds_s),
        police_corridors=[],
        police_corridor_names=[],
        schedule=res_forest,
        wall_s=round(time.perf_counter() - t_b, 4),
    )

    # (e) Naive Police Baseline H_POL: blindly pick top-M admissible congested corridors by volume_weighted_delay
    # Compute H_POL corridor set before (c) so coupled Police-only searches a strict superset of H_POL!
    t_e = time.perf_counter()
    hpol_ranked = sorted(
        adm_pids,
        key=lambda pid: (-pol_corrs[pid].volume_weighted_delay, -pol_corrs[pid].total_delay_saved_s, pid),
    )
    hpol_pids = tuple(sorted(hpol_ranked[:M_police]))
    res_hpol = _certify_police_only(hpol_pids)
    pol_e = ThreeAgencyPolicyResult(
        policy_name=f"H_POL_naive_M{M_police}",
        forest_corridors=[],
        forest_holds_s={},
        forest_exact_min_holds_s={},
        police_corridors=list(hpol_pids),
        police_corridor_names=[pol_corrs[p].name for p in hpol_pids],
        schedule=res_hpol,
        wall_s=round(time.perf_counter() - t_e, 4),
    )

    # (c) Police contraflow only (K=0, M=M_police)
    t_c = time.perf_counter()
    screened_1 = _screen_police_corridors(snap_cong, D_free, pol_corrs, fixed_pool, adm_pids, top_n_exact_screen=12)
    best_pol_pids: tuple[int, ...] = hpol_pids
    best_pol_sched = res_hpol
    best_pol_key = _lex_of_trips(res_hpol.trips, anchor_trapped_set)
    if _lex_of_trips(res_base.trips, anchor_trapped_set) >= best_pol_key:
        best_pol_pids = ()
        best_pol_sched = res_base
        best_pol_key = _lex_of_trips(res_base.trips, anchor_trapped_set)

    top_single_pids = [pid for _, pid in screened_1[:6]]
    if M_police >= 1:
        for pid in top_single_pids[:4]:
            sc = _certify_police_only((pid,))
            rk = _lex_of_trips(sc.trips, anchor_trapped_set)
            if rk > best_pol_key:
                best_pol_key = rk
                best_pol_sched = sc
                best_pol_pids = (pid,)

    # Build unified M=2 pair pool shared across police_only and joint_3agency (zero search-space asymmetry!)
    eval_pairs: list[tuple[int, ...]] = []
    if M_police >= 2 and len(top_single_pids) >= 2:
        p12 = tuple(sorted(top_single_pids[:2]))
        eval_pairs.append(p12)
        pair_cands = []
        base_rt = eval_round_trip_all_villages(g_cong, snap_cong.task)
        for p1, p2 in itertools.combinations(top_single_pids[:6], 2):
            g_pair = apply_police_contraflow(g_cong, D_free, pol_corrs, (p1, p2))
            rt_pair = eval_round_trip_all_villages(g_pair, snap_cong.task)
            u_cnt = sum(1 for v in fixed_pool if rt_pair[v] and not base_rt[v])
            d_save = pol_corrs[p1].total_delay_saved_s + pol_corrs[p2].total_delay_saved_s
            pair_cands.append(((u_cnt, d_save), tuple(sorted((p1, p2)))))
        pair_cands.sort(reverse=True)
        for _, pair in pair_cands[:4]:
            if pair not in eval_pairs:
                eval_pairs.append(pair)
    if extra_joint_police_sets:
        for ps in extra_joint_police_sets:
            ps_clean = tuple(sorted(p for p in set(ps) if p in adm_pids))[:M_police]
            if ps_clean and ps_clean not in eval_pairs:
                eval_pairs.append(ps_clean)

    for pair in eval_pairs:
        sc = _certify_police_only(pair)
        rk = _lex_of_trips(sc.trips, anchor_trapped_set)
        if rk > best_pol_key:
            best_pol_key = rk
            best_pol_sched = sc
            best_pol_pids = pair

    # Prune any Police token whose removal keeps certified lexicographic key unchanged
    pruned_pids = list(best_pol_pids)
    changed = True
    while changed and pruned_pids:
        changed = False
        for p in list(pruned_pids):
            sub = tuple(x for x in pruned_pids if x != p)
            sc_sub = _certify_police_only(sub)
            if _lex_of_trips(sc_sub.trips, anchor_trapped_set) >= _lex_of_trips(best_pol_sched.trips, anchor_trapped_set):
                pruned_pids = list(sub)
                best_pol_sched = sc_sub
                changed = True
                break
    best_pol_pids = tuple(pruned_pids)

    pol_c = ThreeAgencyPolicyResult(
        policy_name=f"police_only_K0_M{M_police}",
        forest_corridors=[],
        forest_holds_s={},
        forest_exact_min_holds_s={},
        police_corridors=list(best_pol_pids),
        police_corridor_names=[pol_corrs[p].name for p in best_pol_pids],
        schedule=best_pol_sched,
        wall_s=round(time.perf_counter() - t_c, 4),
    )

    # (d) Joint 3-Agency Coupled Optimization (K=K_forest + M=M_police + F vans)
    t_d = time.perf_counter()
    # Start with best of (a), (b), (c)
    best_joint_pol = pol_b if _lex_of_trips(pol_b.schedule.trips, anchor_trapped_set) >= _lex_of_trips(pol_c.schedule.trips, anchor_trapped_set) else pol_c
    best_joint_key = _lex_of_trips(best_joint_pol.schedule.trips, anchor_trapped_set)
    best_joint_gc = gc_0

    # Candidate Police sets for joint optimization (ALL already evaluated in police_only above!)
    cand_pol_sets: list[tuple[int, ...]] = []
    if best_pol_pids:
        cand_pol_sets.append(best_pol_pids)
    if extra_joint_police_sets:
        for ps in extra_joint_police_sets:
            ps_clean = tuple(sorted(p for p in set(ps) if p in adm_pids))[:M_police]
            if ps_clean and ps_clean not in cand_pol_sets:
                cand_pol_sets.append(ps_clean)
    if hpol_pids and hpol_pids not in cand_pol_sets:
        cand_pol_sets.append(hpol_pids)
    if top_single_pids and (top_single_pids[0],) not in cand_pol_sets and M_police >= 1:
        cand_pol_sets.append((top_single_pids[0],))

    # Evaluate up to 2 top distinct non-empty Police sets (best_pol_pids + top joint-cause/hpol set)
    for ps in cand_pol_sets[:2]:
        g_p = apply_police_contraflow(g_cong, D_free, pol_corrs, ps)
        snap_p = clone_snapshot_with_graph(snap_cong, g_p)
        crew_tn_p = compute_crew_node_arrivals(g_p, snap_p.staging_depots)
        gc_p, _ = build_corridors_g3_reach_aware(g_p, 1000.0, crew_tn_p, CREW_REACH_BUFFER_S, prot)
        hg_p = solve_p3_parametric(gc_p, snap_p.task, k=2)
        base_p_sched = _certify_police_only(ps)
        ctx_p = FleetContext(
            snap_p, gc_p, hg_p, _make_fleet_cfg(K_forest),
            override_threatened_villages=fixed_pool,
            precomputed_baseline=base_p_sched,
        )
        ctx_p.baseline_trapped_villages = set(anchor_trapped_set)
        # Seed forest-only trips replayed on g_p as monotone incumbent if forest holds map cleanly!
        res_jp = select_synergy(ctx_p) if K_forest > 0 else base_p_sched
        # Also verify monotonicity vs Forest-only (if Forest-only holds are applied on g_p!)
        if res_forest.exact_min_holds_s:
            g_fp_check = apply_police_contraflow(
                gc_0.apply_defense(res_forest.budget_holds_s), D_free, pol_corrs, ps
            )
            rep_f = replay_trips_on_dominating_graph(g_fp_check, res_forest.trips, tau_load)
            if rep_f is not None and _lex_of_trips(rep_f, anchor_trapped_set) > _lex_of_trips(res_jp.trips, anchor_trapped_set):
                # Re-use Forest-only holds + Police set ps (monotone floor)
                res_jp = FleetScheduleResult(
                    selected_corridors=list(res_forest.selected_corridors),
                    budget_holds_s=dict(res_forest.budget_holds_s),
                    exact_min_holds_s=dict(res_forest.exact_min_holds_s),
                    trips=rep_f,
                    certified_pickups=len(rep_f),
                    residents_transported=sum(tr.residents_transported for tr in rep_f),
                    villages_served={tr.village for tr in rep_f},
                    villages_unlocked={tr.village for tr in rep_f} - res_base.villages_served,
                    additional_pickups_vs_base=len(rep_f) - res_base.certified_pickups,
                    leave_by_gained_min=res_forest.leave_by_gained_min,
                    crew_minutes_saved_vs_60m=res_forest.crew_minutes_saved_vs_60m,
                    wasted_holds_count=0,
                    wasted_corridor_ids=[],
                    per_corridor_additional_pickups={},
                    trapped_villages_rescued={tr.village for tr in rep_f} & anchor_trapped_set,
                    trapped_pickups=sum(1 for tr in rep_f if tr.village in anchor_trapped_set),
                    trapped_residents_transported=sum(tr.residents_transported for tr in rep_f if tr.village in anchor_trapped_set),
                )
                gc_p = gc_0.with_corridors(gc_0.corridor_of_edge, gc_0.corridors)

        rk_jp = _lex_of_trips(res_jp.trips, anchor_trapped_set)
        if rk_jp > best_joint_key:
            best_joint_key = rk_jp
            best_joint_gc = gc_p
            best_joint_pol = ThreeAgencyPolicyResult(
                policy_name=f"joint_3agency_K{K_forest}_M{M_police}",
                forest_corridors=list(res_jp.selected_corridors),
                forest_holds_s=dict(res_jp.budget_holds_s),
                forest_exact_min_holds_s=dict(res_jp.exact_min_holds_s),
                police_corridors=list(ps),
                police_corridor_names=[pol_corrs[p].name for p in ps],
                schedule=res_jp,
            )

    pol_d = ThreeAgencyPolicyResult(
        policy_name=f"joint_3agency_K{K_forest}_M{M_police}",
        forest_corridors=list(best_joint_pol.forest_corridors),
        forest_holds_s=dict(best_joint_pol.forest_holds_s),
        forest_exact_min_holds_s=dict(best_joint_pol.forest_exact_min_holds_s),
        police_corridors=list(best_joint_pol.police_corridors),
        police_corridor_names=list(best_joint_pol.police_corridor_names),
        schedule=best_joint_pol.schedule,
        wall_s=round(time.perf_counter() - t_d, 4),
    )

    # Cross-agency synergy analysis: Joint gain vs (Forest-only gain + Police-only gain)
    dp_f = pol_b.schedule.certified_pickups - pol_a.schedule.certified_pickups
    dp_p = pol_c.schedule.certified_pickups - pol_a.schedule.certified_pickups
    dp_j = pol_d.schedule.certified_pickups - pol_a.schedule.certified_pickups
    syn_pickups = dp_j - (dp_f + dp_p)

    dr_f = pol_b.schedule.residents_transported - pol_a.schedule.residents_transported
    dr_p = pol_c.schedule.residents_transported - pol_a.schedule.residents_transported
    dr_j = pol_d.schedule.residents_transported - pol_a.schedule.residents_transported
    syn_residents = dr_j - (dr_f + dr_p)

    dt_f = len(pol_b.schedule.trapped_villages_rescued) - len(pol_a.schedule.trapped_villages_rescued)
    dt_p = len(pol_c.schedule.trapped_villages_rescued) - len(pol_a.schedule.trapped_villages_rescued)
    dt_j = len(pol_d.schedule.trapped_villages_rescued) - len(pol_a.schedule.trapped_villages_rescued)
    syn_trapped = dt_j - (dt_f + dt_p)

    # Strict monotonicity checks on this snapshot:
    # (1) Forest >= Base, (2) Police >= Base, (3) H_POL >= Base, (4) Police >= H_POL, (5) Joint >= max(Forest, Police)
    k_a = _lex_of_trips(pol_a.schedule.trips, anchor_trapped_set)
    k_b = _lex_of_trips(pol_b.schedule.trips, anchor_trapped_set)
    k_c = _lex_of_trips(pol_c.schedule.trips, anchor_trapped_set)
    k_d = _lex_of_trips(pol_d.schedule.trips, anchor_trapped_set)
    k_e = _lex_of_trips(pol_e.schedule.trips, anchor_trapped_set)
    mono_violations = 0
    if k_b < k_a:
        mono_violations += 1
    if k_c < k_a:
        mono_violations += 1
    if k_e < k_a:
        mono_violations += 1
    if k_c < k_e:
        mono_violations += 1
    if k_d < k_b or k_d < k_c:
        mono_violations += 1

    # Genuine cross-agency synergy strictly requires BOTH Forest holds AND Police contraflow active!
    uses_both_agencies = bool(pol_d.forest_corridors) and bool(pol_d.police_corridors)
    has_genuine_synergy = uses_both_agencies and bool(syn_pickups > 0 or syn_trapped > 0 or syn_residents > 0)

    return {
        "stress_level": stress_level,
        "peak_multiplier": cong_res.peak_multiplier,
        "congestion_summary": {
            "loaded_edges": cong_res.edge_loads.loaded_edge_count,
            "congested_edges": cong_res.congested_edge_count,
            "max_vc_ratio": cong_res.edge_loads.max_vc_ratio,
            "mean_congested_multiplier": cong_res.mean_congested_multiplier,
            "police_corridors_total": len(pol_corrs),
            "police_corridors_admissible": len(adm_pids),
            "threatened_pool_count": len(fixed_pool),
            "baseline_trapped_count": len(anchor_trapped_set),
        },
        "policies": {
            "unmitigated": pol_a,
            "forest_only": pol_b,
            "police_only": pol_c,
            "joint_3agency": pol_d,
            "naive_h_pol": pol_e,
        },
        "cross_agency_synergy": {
            "uses_both_agencies": uses_both_agencies,
            "forest_only_pickup_gain": dp_f,
            "police_only_pickup_gain": dp_p,
            "joint_pickup_gain": dp_j,
            "superadditive_pickup_synergy": syn_pickups,
            "forest_only_resident_gain": dr_f,
            "police_only_resident_gain": dr_p,
            "joint_resident_gain": dr_j,
            "superadditive_resident_synergy": syn_residents,
            "forest_only_trapped_gain": dt_f,
            "police_only_trapped_gain": dt_p,
            "joint_trapped_gain": dt_j,
            "superadditive_trapped_synergy": syn_trapped,
            "has_strict_synergy": has_genuine_synergy,
        },
        "monotonicity_violations": mono_violations,
        "snap_cong": snap_cong,
        "congestion_result": cong_res,
        "police_corridors": pol_corrs,
        "joint_forest_graph": best_joint_gc,
        "wall_s": round(time.perf_counter() - t_all, 4),
    }


def check_police_monotonicity_single(
    snap_free: RealSnapshot,
    cong_res: CongestionModelResult,
    pol_corrs: dict[int, PoliceCorridorInfo],
    base_pids: tuple[int, ...],
    add_pid: int,
    *,
    F: int = 2,
    C_van: int = 8,
    tau_load: int = 600,
    priority_mode: str = "throughput_first",
) -> tuple[bool, tuple[int, ...], tuple[int, ...]]:
    """Verify strict monotonicity: adding `add_pid` to `base_pids` never reduces certified pickups."""
    g_cong = clone_graph_with_D(snap_free.graph, cong_res.D_cong)
    D_free = cong_res.D_free
    snap_cong = clone_snapshot_with_graph(snap_free, g_cong)
    fixed_pool = _threatened_pool_on_graph(snap_cong, g_cong)

    g_base = apply_police_contraflow(g_cong, D_free, pol_corrs, base_pids)
    g_sup = apply_police_contraflow(g_cong, D_free, pol_corrs, tuple(sorted(set(base_pids) | {add_pid})))

    snap_b = clone_snapshot_with_graph(snap_cong, g_base)
    snap_s = clone_snapshot_with_graph(snap_cong, g_sup)
    hg_b = solve_p3_parametric(g_base, snap_b.task, k=1)
    cfg = FleetConfig(
        F=F, C_van=C_van, tau_load=tau_load, K=0, dispatcher="milp",
        priority_mode=priority_mode, tail_completion=True,
    )
    ctx_b = FleetContext(snap_b, g_base, hg_b, cfg, override_threatened_villages=fixed_pool)
    anchor_trapped = set(ctx_b.baseline_trapped_villages)
    res_b = ctx_b.baseline_schedule

    rep = replay_trips_on_dominating_graph(g_sup, res_b.trips, tau_load)
    from .fleet_milp import MILPDispatcherConfig, solve_exact_fleet_milp
    B_sup = [g_sup.B[e][0][0] if g_sup.B[e] else INF_TIME for e in range(g_sup.n_edges)]
    bg_sup = _baseline_backward_permanent(g_sup, set(snap_s.task.shelters))
    v_lb_sup = {}
    for v in fixed_pool:
        vb = g_sup.VBlock[v][0][0] if g_sup.VBlock[v] else INF_TIME
        lb = -1
        for j in g_sup.out[v]:
            if bg_sup[j] >= 0:
                cand = min(bg_sup[j] - g_sup.D[j], B_sup[j] - 1)
                if cand > lb:
                    lb = cand
        if vb < INF_TIME:
            lb = min(lb, vb - 1)
        v_lb_sup[v] = lb
    ctx_s = FleetContext(snap_s, g_sup, hg_b, cfg, override_threatened_villages=fixed_pool, precomputed_baseline=res_b)
    ctx_s.baseline_trapped_villages = anchor_trapped
    trips_s, _, _, _ = solve_exact_fleet_milp(
        ctx_s, g_sup, B_sup, bg_sup, v_lb_sup, {},
        cfg_milp=MILPDispatcherConfig(grid_step_s=cfg.milp_grid_step_s),
        baseline_incumbent=rep,
        trapped_set=anchor_trapped,
    )

    def _k(trips):
        sv = {t.village for t in trips}
        rt = sum(t.residents_transported for t in trips)
        if priority_mode == "trapped_equity_first":
            return (len({t.village for t in trips if t.village in anchor_trapped}),
                    sum(1 for t in trips if t.village in anchor_trapped), len(trips), len(sv), rt)
        return (len(trips), len(sv), rt)

    kb = _k(res_b.trips)
    ks = _k(trips_s)
    return (ks >= kb), kb, ks
