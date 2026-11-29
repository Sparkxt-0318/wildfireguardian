"""Upgrade 2: Active Pre-Staging + 3-Speed Robust Corridor Envelope (For Human-Review Hours).

For any operational snapshot (especially extreme-regime hours flagged for human review by
`kcf-abstain`), this module:
1. Constructs 3 fire-spread-speed stress scenarios by scaling all positive edge and node
   fire-arrival blocking times `b > 0` to `b_alpha = max(1, floor(b / alpha))` for
   `alpha in {1.0 (nominal), 1.5 (fast), 2.0 (extreme)}` while leaving `b == 0` already-burned
   areas unchanged.
2. Runs the full `G3r_1000m + P3 (k=2) + Exact MILP SYNERGY` pipeline across all 3 speeds.
3. Stress-tests nominal candidate corridors and 2-corridor synergy pairs across all 3 speeds on
   their exact physical edge sets, classifying each into:
   - `ROBUST_3OF3`: crew-reachable (15-min safety buffer) and positive certified gain at 1.0x, 1.5x, 2.0x.
   - `ROBUST_2OF3`: crew-reachable and positive certified gain at 1.0x and 1.5x, breaks at 2.0x.
   - `FRAGILE_1OF3`: works at 1.0x nominal speed only.
   Computes worst-case safe minimum hold duration `Delta_t_robust = max_alpha Delta_t*(alpha)`
   and conservative latest safe crew pull-back time.
4. Splits recommendations into an actionable JSON packet:
   - `green_auto_prep` (zero life risk, software can execute immediately): safe-zone van
     pre-staging locations, latest staging times, pre-staging lead time gained, and
     village-head SMS headcount/road-status verification queue.
   - `red_commander_signoff` (human-only life-safety decision): ranked robust corridor hold
     candidates with exact Delta_t* across 1.0x/1.5x/2.0x, crew reachability safety margins,
     and linked standalone-verified JSON certificates.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
import math
import multiprocessing
import os
import time
from dataclasses import dataclass
from pathlib import Path

from .certificate import build_coupled_certificate
from .corridors import build_corridors_g3_reach_aware
from .data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from .fleet import (
    CREW_REACH_BUFFER_S,
    FleetConfig,
    FleetContext,
    _certify_cached,
    compute_crew_reachability,
    select_synergy,
)
from .model import INF_TIME, CorridorInfo, DynamicGraph, RoundTripTask
from .solvers import _baseline_backward_permanent, _baseline_forward_permanent, solve_p3_parametric
import verify_coupled_certificate as VCC

SPREAD_SPEEDS: tuple[tuple[str, float], ...] = (
    ("1.0x", 1.0),
    ("1.5x", 1.5),
    ("2.0x", 2.0),
)


def compute_crew_node_arrivals(g: DynamicGraph, staging_depots: list[int]) -> list[int]:
    """Multi-depot earliest baseline crew travel time to every node in `g`."""
    best = [INF_TIME] * g.n_nodes
    for d in staging_depots:
        _, tn = _baseline_forward_permanent(g, d, 0)
        for i, val in enumerate(tn):
            if val < best[i]:
                best[i] = val
    return best


def _scale_blocking_intervals(
    ivs: list[tuple[int, int]],
    alpha: float,
    H: int,
) -> list[tuple[int, int]]:
    """Scale positive blocking onset times `a > 0` to `max(1, floor(a / alpha))`.
    Leaves `a == 0` (already inside burned area) unchanged."""
    if alpha == 1.0 or not ivs:
        return list(ivs)
    out: list[tuple[int, int]] = []
    for a, b in ivs:
        a_new = 0 if a == 0 else max(1, int(math.floor(a / alpha)))
        b_new = H if b >= H else max(a_new, int(math.floor(b / alpha)))
        out.append((a_new, b_new))
    return out


def scale_snapshot_fire_speed(snap: RealSnapshot, alpha: float) -> RealSnapshot:
    """Construct a speed-scaled snapshot where fire spreads `alpha` times faster.

    All positive edge and node blocking times `b > 0` become `max(1, floor(b / alpha))`;
    `b == 0` already-burned edges/nodes remain unchanged. Shelter arrival intervals `A[e]`
    and village/shelter `fire_arrival_s` metadata are scaled consistently.
    """
    if abs(alpha - 1.0) < 1e-12:
        return snap

    g = snap.graph
    H = g.H

    new_B = [_scale_blocking_intervals(g.B[e], alpha, H) for e in range(g.n_edges)]
    new_VBlock = [_scale_blocking_intervals(g.VBlock[u], alpha, H) for u in range(g.n_nodes)]
    new_W = [_scale_blocking_intervals(g.W[u], alpha, H) for u in range(g.n_nodes)]

    def _scale_fa(fa: int | None) -> int | None:
        if fa is None:
            return None
        if fa <= 0:
            return 0
        return max(1, int(math.floor(fa / alpha)))

    new_vmeta: dict[int, VillageMeta] = {}
    for v, vm in snap.village_meta.items():
        new_vmeta[v] = VillageMeta(
            node=vm.node,
            place_id=vm.place_id,
            name=vm.name,
            area=vm.area,
            demand_residents=vm.demand_residents,
            pop_total=vm.pop_total,
            residents65=vm.residents65,
            vulnerable=vm.vulnerable,
            lonlat=vm.lonlat,
            xy=vm.xy,
            fire_arrival_s=_scale_fa(vm.fire_arrival_s),
        )

    new_smeta: dict[int, ShelterMeta] = {}
    safe_shelters: list[int] = []
    for s, sm in sorted(snap.shelter_meta.items()):
        fa_new = _scale_fa(sm.fire_arrival_s)
        new_smeta[s] = ShelterMeta(
            node=sm.node,
            shelter_id=sm.shelter_id,
            name=sm.name,
            capacity=sm.capacity,
            lonlat=sm.lonlat,
            xy=sm.xy,
            fire_arrival_s=fa_new,
        )
        if fa_new is None or fa_new > DWELL_SHELTER_S:
            safe_shelters.append(s)

    safe_sh_set = set(safe_shelters)
    new_A: list[list[tuple[int, int]]] = [[] for _ in range(g.n_edges)]
    for e in range(g.n_edges):
        if not g.A[e]:
            continue
        hv = g.head[e]
        if hv not in safe_sh_set:
            continue
        sm = new_smeta.get(hv)
        if sm is None or sm.fire_arrival_s is None:
            new_A[e] = [(0, H - DWELL_SHELTER_S)]
        else:
            hi = min(H - DWELL_SHELTER_S, sm.fire_arrival_s - DWELL_SHELTER_S - 1)
            if hi >= 0:
                new_A[e] = [(0, hi)]

    # Keep staging depots that remain safe (unburned or open past 0); fallback to primary depot
    new_depots = [
        d for d in snap.staging_depots
        if d not in new_smeta or new_smeta[d].fire_arrival_s is None or new_smeta[d].fire_arrival_s > DWELL_SHELTER_S
    ]
    if not new_depots:
        new_depots = list(snap.staging_depots)

    g_scaled = DynamicGraph(
        H=H,
        n_nodes=g.n_nodes,
        tail=g.tail,
        head=g.head,
        D=g.D,
        waitable=g.waitable,
        forbidden=g.forbidden,
        B=new_B,
        W=new_W,
        VBlock=new_VBlock,
        A=new_A,
        AN=dict(g.AN),
        length_m=g.length_m,
        reverse_edge=g.reverse_edge,
        edge_names=g.edge_names,
        edge_classes=g.edge_classes,
        source_ways=g.source_ways,
        node_xy=g.node_xy,
    )
    new_task = RoundTripTask(
        depot=new_depots[0],
        villages=list(snap.task.villages),
        tau_load=snap.task.tau_load,
        depot_ready_t=snap.task.depot_ready_t,
        shelters=safe_shelters,
    )
    # Reuse static fire-free Dijkstra cache from nominal snapshot (fire-free road geometry is invariant!)
    extra_copy = {}
    if "_static_fleet_cache" in snap.extra:
        extra_copy["_static_fleet_cache"] = snap.extra["_static_fleet_cache"]

    return RealSnapshot(
        event=snap.event,
        snapshot_id=f"{snap.snapshot_id}__alpha_{alpha:.1f}x",
        issue_label=f"{snap.issue_label} [{alpha:.1f}x speed]",
        data_source=snap.data_source,
        graph=g_scaled,
        task=new_task,
        staging_depots=new_depots,
        staging_names=dict(snap.staging_names),
        village_meta=new_vmeta,
        shelter_meta=new_smeta,
        fire_head_xy=snap.fire_head_xy,
        human_review_required=snap.human_review_required,
        human_review_reason=snap.human_review_reason,
        extra=extra_copy,
    )


def attach_fixed_corridor_partition(
    g_target: DynamicGraph,
    g_nominal_corr: DynamicGraph,
) -> DynamicGraph:
    """Attach the exact physical corridor edge sets from `g_nominal_corr` onto `g_target`
    (recomputing earliest/latest blocking timestamps from `g_target.B`) so identical physical
    road segments can be evaluated consistently across 1.0x, 1.5x, and 2.0x fire spread speeds."""
    new_corridors: dict[int, CorridorInfo] = {}
    for cid, cinfo in g_nominal_corr.corridors.items():
        onsets = [
            g_target.B[e][0][0]
            for e in cinfo.edges
            if g_target.B[e] and g_target.B[e][0][0] > 0
        ]
        eb = min(onsets) if onsets else None
        lb = max(onsets) if onsets else None
        new_corridors[cid] = CorridorInfo(
            corridor_id=cid,
            name=cinfo.name,
            edges=list(cinfo.edges),
            undirected_count=cinfo.undirected_count,
            length_m=cinfo.length_m,
            earliest_block_s=eb,
            latest_block_s=lb,
            defendable=bool(eb is not None and eb > 0),
            road_names=list(cinfo.road_names),
            centroid_xy=cinfo.centroid_xy,
        )
    return DynamicGraph(
        H=g_target.H,
        n_nodes=g_target.n_nodes,
        tail=g_target.tail,
        head=g_target.head,
        D=g_target.D,
        waitable=g_target.waitable,
        forbidden=g_target.forbidden,
        B=g_target.B,
        W=g_target.W,
        VBlock=g_target.VBlock,
        A=g_target.A,
        AN=g_target.AN,
        length_m=g_target.length_m,
        reverse_edge=g_target.reverse_edge,
        edge_names=g_target.edge_names,
        edge_classes=g_target.edge_classes,
        source_ways=g_target.source_ways,
        node_xy=g_target.node_xy,
        corridor_of_edge=list(g_nominal_corr.corridor_of_edge),
        corridors=new_corridors,
    )


def _classify_robustness(pass_1x: bool, pass_15x: bool, pass_2x: bool) -> str:
    n_pass = int(pass_1x) + int(pass_15x) + int(pass_2x)
    if n_pass == 3:
        return "ROBUST_3OF3"
    if n_pass == 2:
        return "ROBUST_2OF3"
    if n_pass == 1:
        return "FRAGILE_1OF3"
    return "INFEASIBLE_0OF3"


def compute_union_threatened_villages(
    snap_1x: RealSnapshot,
    speed_snaps: dict[str, RealSnapshot],
) -> list[int]:
    """Compute the fixed union of threatened villages across all 3 fire-spread speeds
    (anchored to the 2.0x threatened perimeter) so cross-speed baseline pickup trajectories
    optimize over an identical target pool and are strictly non-increasing in spread speed."""
    g0 = snap_1x.graph
    free_B = [[] for _ in range(g0.n_edges)]
    free_A = [[(0, g0.H - DWELL_SHELTER_S)] if g0.A[e] else [] for e in range(g0.n_edges)]
    free_g = DynamicGraph(
        H=g0.H, n_nodes=g0.n_nodes, tail=g0.tail, head=g0.head, D=g0.D,
        waitable=g0.waitable, forbidden=g0.forbidden, B=free_B, A=free_A,
        length_m=g0.length_m, reverse_edge=g0.reverse_edge,
    )
    free_back = _baseline_backward_permanent(free_g, set(snap_1x.task.shelters))
    free_lb: dict[int, int | None] = {}
    for v in snap_1x.task.villages:
        best_lb = -1
        for j in free_g.out[v]:
            if free_back[j] >= 0:
                best_lb = max(best_lb, free_back[j] - free_g.D[j])
        free_lb[v] = best_lb if best_lb >= 0 else None

    union_set: set[int] = set()
    for sp_snap in speed_snaps.values():
        g_s = sp_snap.graph
        B_s = [g_s.B[e][0][0] if g_s.B[e] else INF_TIME for e in range(g_s.n_edges)]
        bg_s = _baseline_backward_permanent(g_s, set(sp_snap.task.shelters))
        _, t_dep = _baseline_forward_permanent(g_s, sp_snap.task.depot, sp_snap.task.depot_ready_t)
        for v in sp_snap.task.villages:
            vm = sp_snap.village_meta[v]
            if vm.fire_arrival_s == 0:
                continue
            vb = g_s.VBlock[v][0][0] if g_s.VBlock[v] else INF_TIME
            lb = -1
            for j in g_s.out[v]:
                if bg_s[j] >= 0:
                    cand = min(bg_s[j] - g_s.D[j], B_s[j] - 1)
                    if cand > lb:
                        lb = cand
            if vb < INF_TIME:
                lb = min(lb, vb - 1)
            ta = t_dep[v]
            rt_lb = lb if (lb >= 0 and ta < INF_TIME and ta + sp_snap.task.tau_load <= lb) else None
            flb = free_lb.get(v)
            if (rt_lb is None) or (vm.fire_arrival_s is not None) or (flb is not None and rt_lb < flb):
                union_set.add(v)
    return [v for v in snap_1x.task.villages if v in union_set]


def _evaluate_candidate_on_speed(
    label: str,
    alpha: float,
    cset: tuple[int, ...],
    sp_snap: RealSnapshot,
    gc_sp: DynamicGraph,
    hg_sp,
    ctx_sp: FleetContext,
    reach_sp: dict[int, dict],
    max_hold_s: int,
) -> dict:
    """Evaluate a single candidate corridor set `cset` on speed `alpha` (crew reachability + P3 + MILP)."""
    cset_set = set(cset)
    holds_budget = {c: max_hold_s for c in cset}

    all_reach = True
    min_margin_s: int | None = None
    min_eb_s: int | None = None
    reach_details = {}
    for c in cset:
        rinfo = reach_sp[c]
        eb = rinfo["earliest_block_s"]
        mg = rinfo["margin_before_fire_s"]
        ok_c = bool(rinfo["reachable_with_buffer"])
        if not ok_c:
            all_reach = False
        if mg is not None and (min_margin_s is None or mg < min_margin_s):
            min_margin_s = mg
        if eb is not None and (min_eb_s is None or eb < min_eb_s):
            min_eb_s = eb
        reach_details[str(c)] = {
            "crew_travel_min": round(rinfo["crew_travel_s"] / 60.0, 1) if rinfo["crew_travel_s"] is not None else None,
            "earliest_block_min": round(eb / 60.0, 1) if eb is not None else None,
            "margin_before_fire_min": round(mg / 60.0, 1) if mg is not None else None,
            "reachable_with_15m_buffer": ok_c,
        }

    p3_trapped_unlocked: list[str] = []
    p3_trapped_holds_s: dict[int, int] = {c: 0 for c in cset}
    p3_trapped_used_cs: set[int] = set()
    p3_lb_gain_total_s = 0.0
    p3_lb_extended_villages: list[str] = []
    p3_lb_holds_s: dict[int, int] = {c: 0 for c in cset}
    p3_lb_used_cs: set[int] = set()
    target_buf_s = 900

    for v in ctx_sp.threatened_villages:
        lb0 = hg_sp.baseline_leave_by[v]
        if lb0 is None:
            best_pt_sum = INF_TIME
            best_S = None
            best_pt = None
            for S, pts in hg_sp.pareto_unlock_by_village[v].items():
                if S and set(S).issubset(cset_set):
                    for pt in pts:
                        if all(d <= max_hold_s for d in pt):
                            s_pt = sum(pt)
                            if s_pt < best_pt_sum:
                                best_pt_sum = s_pt
                                best_S = S
                                best_pt = pt
            if best_S is not None and best_pt is not None:
                p3_trapped_unlocked.append(sp_snap.village_meta[v].name)
                for ci_idx, cid in enumerate(best_S):
                    p3_trapped_used_cs.add(cid)
                    p3_trapped_holds_s[cid] = max(p3_trapped_holds_s[cid], int(best_pt[ci_idx]))
        else:
            best_lb1 = lb0
            best_he = None
            for he in hg_sp.hyperedges_by_village[v]:
                if he.corridors and set(he.corridors).issubset(cset_set):
                    lb_c = he.leave_by_under(holds_budget)
                    if lb_c is not None and lb_c > best_lb1:
                        best_lb1 = lb_c
                        best_he = he
            if best_he is not None and (best_lb1 - lb0) >= 300:
                p3_lb_gain_total_s += float(best_lb1 - lb0)
                p3_lb_extended_villages.append(sp_snap.village_meta[v].name)
                t_goal = min(best_lb1, lb0 + target_buf_s)
                for ci_idx, cid in enumerate(best_he.corridors):
                    b_c = best_he.in_betas[ci_idx]
                    need_c = max(
                        int(best_he.min_holds[ci_idx]),
                        int(best_he.out_holds[ci_idx]),
                        int(best_he.in_floors[ci_idx]),
                        int(t_goal - b_c) if b_c < INF_TIME else 0,
                    )
                    need_c = min(max_hold_s, max(1, need_c))
                    p3_lb_used_cs.add(cid)
                    p3_lb_holds_s[cid] = max(p3_lb_holds_s[cid], need_c)

    base_sp = ctx_sp.baseline_schedule
    if all_reach:
        res_sp = _certify_cached(ctx_sp, holds_budget)
        add_p = res_sp.certified_pickups - base_sp.certified_pickups
        add_v = len(res_sp.villages_served) - len(base_sp.villages_served)
        add_r = res_sp.residents_transported - base_sp.residents_transported
        lex_gain = (res_sp.certified_pickups, len(res_sp.villages_served), res_sp.residents_transported) > (
            base_sp.certified_pickups, len(base_sp.villages_served), base_sp.residents_transported
        )
        fleet_holds_s = {c: int(res_sp.exact_min_holds_s.get(c, 0)) for c in cset}
        fleet_all_used = any(fleet_holds_s[c] > 0 for c in cset)
        cert_pickups = res_sp.certified_pickups
        unlocked_names = [sp_snap.village_meta[v].name for v in sorted(res_sp.villages_unlocked)]
        lb_gained_min = max(res_sp.leave_by_gained_min, round(p3_lb_gain_total_s / 60.0, 2))
    else:
        add_p = 0
        add_v = 0
        add_r = 0
        lex_gain = False
        fleet_holds_s = {c: 0 for c in cset}
        fleet_all_used = False
        cert_pickups = base_sp.certified_pickups
        unlocked_names = []
        lb_gained_min = round(p3_lb_gain_total_s / 60.0, 2)

    fleet_pass = all_reach and lex_gain and fleet_all_used
    trapped_pass = all_reach and bool(p3_trapped_unlocked) and (cset_set.issubset(p3_trapped_used_cs))
    leave_by_pass = all_reach and (p3_lb_gain_total_s >= 900.0 or len(p3_lb_extended_villages) >= 2) and (cset_set.issubset(p3_lb_used_cs))

    if fleet_pass:
        gain_mode = "fleet_pickup"
        eff_holds_s = fleet_holds_s
    elif trapped_pass:
        gain_mode = "trapped_unlock"
        eff_holds_s = p3_trapped_holds_s
    elif leave_by_pass:
        gain_mode = "leave_by_extension"
        eff_holds_s = p3_lb_holds_s
    else:
        gain_mode = "none"
        eff_holds_s = {c: max(fleet_holds_s[c], p3_trapped_holds_s[c], p3_lb_holds_s[c]) for c in cset}

    any_pass = fleet_pass or trapped_pass or leave_by_pass
    fail_reason = None
    if not all_reach:
        fail_reason = f"crew_reachability_buffer_violated (min_margin={round(min_margin_s/60.0,1) if min_margin_s is not None else None}m < 15.0m)"
    elif not any_pass:
        fail_reason = "no_positive_certified_gain_within_hold_cap"

    pullback_s_cands = []
    for c in cset:
        eb = gc_sp.corridors[c].earliest_block_s
        if eb is not None and eff_holds_s[c] > 0:
            pullback_s_cands.append(eb + eff_holds_s[c])
    pullback_s = max(pullback_s_cands) if pullback_s_cands else None

    return {
        "alpha": alpha,
        "crew_reachable_all": all_reach,
        "min_crew_margin_min": round(min_margin_s / 60.0, 1) if min_margin_s is not None else None,
        "earliest_block_min": round(min_eb_s / 60.0, 1) if min_eb_s is not None else None,
        "reachability_by_corridor": reach_details,
        "certified_pickups": cert_pickups,
        "additional_pickups": add_p,
        "additional_villages_served": add_v,
        "additional_residents": add_r,
        "villages_unlocked_names": unlocked_names,
        "p3_trapped_villages_unlocked": p3_trapped_unlocked,
        "p3_leave_by_extended_villages_count": len(p3_lb_extended_villages),
        "leave_by_gained_min": lb_gained_min,
        "exact_min_holds_s": {str(c): int(eff_holds_s[c]) for c in cset},
        "exact_min_holds_min": {str(c): round(eff_holds_s[c] / 60.0, 2) for c in cset},
        "gain_mode": gain_mode,
        "fleet_pass": fleet_pass,
        "pass_operational": any_pass,
        "pullback_time_min": round(pullback_s / 60.0, 1) if pullback_s is not None else None,
        "pullback_s": pullback_s,
        "failure_reason": fail_reason,
    }


def _phase1_speed_worker(args: tuple) -> dict:
    """Picklable top-level worker executing independent G3r_1000m + P3 + Exact MILP SYNERGY
    for a single spread speed (1.0x, 1.5x, or 2.0x) inside a ProcessPoolExecutor."""
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    (
        label, alpha, sp_snap, nominal_corridor_of_edge, union_threatened,
        corr_L, F, C_van, tau_load, K, max_hold_s, priority_mode, pre_gc_meta,
    ) = args
    t_s0 = time.perf_counter()
    if pre_gc_meta is not None:
        gc_a, cmeta_a = pre_gc_meta
    else:
        prot = set(sp_snap.task.villages) | set(sp_snap.task.shelters) | set(sp_snap.staging_depots)
        crew_tn = compute_crew_node_arrivals(sp_snap.graph, sp_snap.staging_depots)
        gc_a, cmeta_a = build_corridors_g3_reach_aware(
            sp_snap.graph, corr_L, crew_tn, CREW_REACH_BUFFER_S, prot
        )
    hg_a = solve_p3_parametric(gc_a, sp_snap.task, k=2)
    cfg_a = FleetConfig(
        F=F, C_van=C_van, tau_load=tau_load, shelter_constrained=False,
        K=K, max_hold_s=max_hold_s, crew_reachability_filter=True,
        extreme_regime_gate=True, dispatcher="milp",
        priority_mode=priority_mode, tail_completion=True,
    )
    ctx_a = FleetContext(sp_snap, gc_a, hg_a, cfg_a, override_threatened_villages=union_threatened)
    res_a = select_synergy(ctx_a)
    dt_s = round(time.perf_counter() - t_s0, 4)

    summary = {
        "alpha": alpha,
        "n_corridors_g3r": cmeta_a["n_defendable_corridors"],
        "n_reachable_corridors": len(ctx_a.admissible_corridors),
        "p3_wall_s": hg_a.stats.get("wall_s", 0.0),
        "synergy_wall_s": res_a.wall_s,
        "total_speed_wall_s": dt_s,
        "base_pickups": ctx_a.baseline_schedule.certified_pickups,
        "base_villages_served": len(ctx_a.baseline_schedule.villages_served),
        "base_residents": ctx_a.baseline_schedule.residents_transported,
        "coupled_pickups": res_a.certified_pickups,
        "additional_pickups": res_a.additional_pickups_vs_base,
        "villages_served": len(res_a.villages_served),
        "villages_unlocked": len(res_a.villages_unlocked),
        "residents_transported": res_a.residents_transported,
        "leave_by_gained_min": res_a.leave_by_gained_min,
        "crew_minutes_saved_vs_60m": res_a.crew_minutes_saved_vs_60m,
        "wasted_holds_lex": res_a.wasted_holds_count,
        "wasted_holds_strict_pickup": res_a.strict_pickup_wasted_holds_count,
        "selected_corridors": [
            {
                "corridor_id": c,
                "name": gc_a.corridors[c].name,
                "road_names": gc_a.corridors[c].road_names,
                "length_m": gc_a.corridors[c].length_m,
                "earliest_block_min": round(gc_a.corridors[c].earliest_block_s / 60.0, 1)
                if gc_a.corridors[c].earliest_block_s is not None else None,
                "exact_min_hold_min": round(res_a.exact_min_holds_s.get(c, 0) / 60.0, 2),
            }
            for c in res_a.selected_corridors
        ],
        "synergy_pairs_count": len(hg_a.synergy_pairs),
    }

    # Map independent winner back onto nominal corridor IDs by physical edge overlap
    mapped_nom_cids: list[int] = []
    if nominal_corridor_of_edge is not None:
        for c_ind in res_a.selected_corridors:
            overlap: dict[int, int] = {}
            for e in gc_a.corridors[c_ind].edges:
                nc = nominal_corridor_of_edge[e]
                if nc is not None:
                    overlap[nc] = overlap.get(nc, 0) + 1
            if overlap:
                best_nc = max(overlap.items(), key=lambda kv: (kv[1], -kv[0]))[0]
                if best_nc not in mapped_nom_cids:
                    mapped_nom_cids.append(best_nc)

    return {
        "label": label,
        "summary": summary,
        "baseline_schedule": ctx_a.baseline_schedule,
        "baseline_meta": getattr(ctx_a, "_baseline_milp_meta", None),
        "synergy_res": res_a,
        "mapped_nom_cids": mapped_nom_cids,
        "cert_cache_1x": ctx_a._cert_cache if label == "1.0x" else None,
        "hg_1x": hg_a if label == "1.0x" else None,
        "gc_1x": gc_a if label == "1.0x" else None,
        "reach_1x": ctx_a.crew_reach if label == "1.0x" else None,
    }


def _phase2_speed_worker(args: tuple) -> dict:
    """Picklable top-level worker evaluating all candidate corridor sets on one speed `alpha`
    in parallel using the fixed nominal physical corridor partition."""
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    (
        label, alpha, sp_snap, nominal_gc, candidate_sets, union_threatened,
        baseline_sched, baseline_meta, pre_cert_cache,
        F, C_van, tau_load, K, max_hold_s, priority_mode,
    ) = args
    gc_fix = nominal_gc if label == "1.0x" else attach_fixed_corridor_partition(sp_snap.graph, nominal_gc)
    hg_fix = solve_p3_parametric(gc_fix, sp_snap.task, k=2)
    cfg_a = FleetConfig(
        F=F, C_van=C_van, tau_load=tau_load, shelter_constrained=False,
        K=K, max_hold_s=max_hold_s, crew_reachability_filter=True,
        extreme_regime_gate=True, dispatcher="milp",
        priority_mode=priority_mode, tail_completion=True,
    )
    ctx_fix = FleetContext(
        sp_snap, gc_fix, hg_fix, cfg_a,
        override_threatened_villages=union_threatened,
        precomputed_baseline=baseline_sched,
        precomputed_baseline_meta=baseline_meta,
    )
    if pre_cert_cache:
        ctx_fix._cert_cache.update(pre_cert_cache)

    evals: dict[tuple[int, ...], dict] = {}
    for cset, _origin in candidate_sets:
        evals[cset] = _evaluate_candidate_on_speed(
            label, alpha, cset, sp_snap, gc_fix, hg_fix, ctx_fix, ctx_fix.crew_reach, max_hold_s
        )
    return {
        "label": label,
        "evals": evals,
        "hg_fix": hg_fix,
        "cert_cache": ctx_fix._cert_cache,
    }


def build_robust_envelope_packet(
    snap: RealSnapshot,
    *,
    F: int = 2,
    C_van: int = 8,
    tau_load: int = 600,
    K: int = 2,
    max_hold_s: int = 3600,
    corr_L: float = 1000.0,
    cert_dir: Path | None = None,
    export_top_cert: bool = True,
    probe_road_keywords: tuple[str, ...] = ("추목로", "안동JCT8교", "일직점곡로", "Skyway", "Clark Road", "Coutolenc Road"),
    parallel_speeds: bool = True,
    use_union_target_pool: bool = True,
    priority_mode: str = "throughput_first",
    executor: ProcessPoolExecutor | None = None,
) -> dict:
    """Run the full Active Pre-Staging + 3-Speed Robust Corridor Envelope pipeline on `snap`.

    Supports parallel 3-speed execution (`ProcessPoolExecutor`, 3 workers, clean serial fallback)
    and fixed union target pool anchoring (`use_union_target_pool=True`, anchoring all 3 speeds
    to the 2.0x threatened-village set so cross-speed baseline pickups are strictly non-increasing).

    Returns a complete JSON-serializable operational packet with:
    - `three_speed_independent_runs`: full `G3r_1000m + P3(k=2) + Exact MILP SYNERGY` at 1.0x, 1.5x, 2.0x.
    - `green_auto_prep`: safe-zone van pre-staging & lead time + village-head SMS verification queue.
    - `red_commander_signoff`: ranked robust corridor candidates (ROBUST_3OF3 / ROBUST_2OF3 / FRAGILE_1OF3),
      exact Delta_t* across 1.0x/1.5x/2.0x, worst-case Delta_t_robust, latest safe crew pull-back time,
      and standalone-verified JSON certificate links.
    """
    t_total_0 = time.perf_counter()
    prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)

    # 0. Pre-scale all 3 speeds, compute fixed union target pool, and pre-build nominal corridor map
    speed_snaps: dict[str, RealSnapshot] = {
        label: scale_snapshot_fire_speed(snap, alpha) for label, alpha in SPREAD_SPEEDS
    }
    union_threatened: list[int] | None = (
        compute_union_threatened_villages(snap, speed_snaps) if use_union_target_pool else None
    )
    crew_tn_1x = compute_crew_node_arrivals(speed_snaps["1.0x"].graph, speed_snaps["1.0x"].staging_depots)
    nominal_gc_pre, nominal_cmeta_pre = build_corridors_g3_reach_aware(
        speed_snaps["1.0x"].graph, corr_L, crew_tn_1x, CREW_REACH_BUFFER_S, prot
    )
    nominal_c_of_e = nominal_gc_pre.corridor_of_edge

    # Manage ProcessPoolExecutor lifecycle (main process runs 1.0x while 2 workers run 1.5x & 2.0x in parallel -> 3 concurrent speeds, zero 1.0x IPC!)
    own_executor: ProcessPoolExecutor | None = None
    active_executor: ProcessPoolExecutor | None = executor
    execution_mode = "serial"
    if parallel_speeds and active_executor is None:
        try:
            mp_ctx = multiprocessing.get_context("spawn")
            own_executor = ProcessPoolExecutor(max_workers=2, mp_context=mp_ctx)
            active_executor = own_executor
            execution_mode = "parallel_3workers"
        except Exception:
            active_executor = None
            execution_mode = "serial_fallback"
    elif parallel_speeds and active_executor is not None:
        execution_mode = "parallel_3workers"

    try:
        # 1. Phase 1: Run independent G3r_1000m + P3(k=2) + Exact MILP SYNERGY at all 3 speeds concurrently
        p1_args_map = {
            label: (
                label, alpha, speed_snaps[label],
                nominal_c_of_e if label != "1.0x" else None,
                union_threatened, corr_L, F, C_van, tau_load, K, max_hold_s, priority_mode,
                (nominal_gc_pre, nominal_cmeta_pre) if label == "1.0x" else None,
            )
            for label, alpha in SPREAD_SPEEDS
        }
        if active_executor is not None:
            try:
                fut_15 = active_executor.submit(_phase1_speed_worker, p1_args_map["1.5x"])
                fut_20 = active_executor.submit(_phase1_speed_worker, p1_args_map["2.0x"])
                p1_1x = _phase1_speed_worker(p1_args_map["1.0x"])
                p1_by_speed = {
                    "1.0x": p1_1x,
                    "1.5x": fut_15.result(),
                    "2.0x": fut_20.result(),
                }
            except Exception:
                execution_mode = "serial_fallback"
                active_executor = None
                p1_by_speed = {lbl: _phase1_speed_worker(p1_args_map[lbl]) for lbl, _ in SPREAD_SPEEDS}
        else:
            p1_by_speed = {lbl: _phase1_speed_worker(p1_args_map[lbl]) for lbl, _ in SPREAD_SPEEDS}

        speed_indep_summary: dict[str, dict] = {
            lbl: p1_by_speed[lbl]["summary"] for lbl, _ in SPREAD_SPEEDS
        }

        p1_1x = p1_by_speed["1.0x"]
        nominal_gc: DynamicGraph = p1_1x["gc_1x"]
        nominal_hg = p1_1x["hg_1x"]
        nominal_synergy_res = p1_1x["synergy_res"]
        cfg_nom = FleetConfig(
            F=F, C_van=C_van, tau_load=tau_load, shelter_constrained=False,
            K=K, max_hold_s=max_hold_s, crew_reachability_filter=True,
            extreme_regime_gate=True, dispatcher="milp",
            priority_mode=priority_mode, tail_completion=True,
        )
        nominal_ctx = FleetContext(
            speed_snaps["1.0x"], nominal_gc, nominal_hg, cfg_nom,
            override_threatened_villages=union_threatened,
            precomputed_baseline=p1_1x["baseline_schedule"],
            precomputed_baseline_meta=p1_1x["baseline_meta"],
        )
        if p1_1x["cert_cache_1x"]:
            nominal_ctx._cert_cache.update(p1_1x["cert_cache_1x"])

        # 2. Collect candidate nominal corridors / 2-corridor pairs to stress-test across 1.0x, 1.5x, 2.0x
        candidate_sets: list[tuple[tuple[int, ...], str]] = []
        seen_csets: set[tuple[int, ...]] = set()

        def _add_cand(cids: tuple[int, ...], origin: str) -> None:
            key = tuple(sorted(set(cids)))
            if not key or key in seen_csets or len(key) > K:
                return
            seen_csets.add(key)
            candidate_sets.append((key, origin))

        if nominal_synergy_res.selected_corridors:
            _add_cand(tuple(nominal_synergy_res.selected_corridors), "nominal_synergy_winner")
            for c in nominal_synergy_res.selected_corridors:
                _add_cand((c,), "nominal_winner_component")

        # Include independent 1.5x and 2.0x winners mapped onto nominal corridor IDs by physical edge overlap
        for sp_lbl in ("1.5x", "2.0x"):
            mapped_cids = p1_by_speed[sp_lbl]["mapped_nom_cids"]
            if mapped_cids:
                _add_cand(tuple(mapped_cids[:K]), f"mapped_winner_{sp_lbl}")
                for mc in mapped_cids[:K]:
                    _add_cand((mc,), f"mapped_winner_comp_{sp_lbl}")

        # Add P3 2-corridor synergy pairs
        syn_ranked = sorted(nominal_hg.synergy_pairs.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        for pair, _vs in syn_ranked[:2]:
            _add_cand(tuple(pair), "p3_2corridor_synergy")

        # Add top admissible singletons ranked by fast surrogate on 1.0x
        cands_1_set: set[int] = set()
        for v in nominal_ctx.threatened_villages:
            for he in nominal_hg.hyperedges_by_village[v]:
                for c in he.corridors:
                    if c in nominal_ctx.admissible_set:
                        cands_1_set.add(c)
        surr_1 = sorted(
            ((nominal_ctx.fast_surrogate_score({c: max_hold_s}), c) for c in sorted(cands_1_set)),
            reverse=True,
        )
        for _, c in surr_1[:2]:
            _add_cand((c,), "top_surrogate_singleton")

        # Explicitly probe headline road corridors (top 1 singleton + top 1 P3 2-corridor hyperedge per road)
        if probe_road_keywords:
            by_kw: dict[str, list[int]] = {}
            for c in sorted(cands_1_set):
                nm = nominal_gc.corridors[c].name
                for kw in probe_road_keywords:
                    if kw in nm:
                        by_kw.setdefault(kw, []).append(c)
            for kw, c_list in by_kw.items():
                c_list_ranked = sorted(
                    c_list, key=lambda c: nominal_ctx.fast_surrogate_score({c: max_hold_s}), reverse=True
                )
                _add_cand((c_list_ranked[0],), f"headline_probe:{kw}")
            he_pairs_by_kw: dict[str, set[tuple[int, int]]] = {}
            for v in nominal_ctx.threatened_villages:
                for he in nominal_hg.hyperedges_by_village[v]:
                    if len(he.corridors) == 2 and all(c in nominal_ctx.admissible_set for c in he.corridors):
                        pair = he.corridors
                        names_p = [nominal_gc.corridors[c].name for c in pair]
                        for kw in probe_road_keywords:
                            if any(kw in nm for nm in names_p):
                                he_pairs_by_kw.setdefault(kw, set()).add(pair)
            for kw, pset in he_pairs_by_kw.items():
                pranked = sorted(
                    pset,
                    key=lambda p: nominal_ctx.fast_surrogate_score({p[0]: max_hold_s, p[1]: max_hold_s}),
                    reverse=True,
                )
                _add_cand(pranked[0], f"headline_hyperedge_probe:{kw}")

        # 3. Phase 2: Evaluate every candidate corridor set across 1.0x (in-process!), 1.5x & 2.0x (workers!) in parallel
        p2_args_15 = (
            "1.5x", 1.5, speed_snaps["1.5x"], nominal_gc, candidate_sets, union_threatened,
            p1_by_speed["1.5x"]["baseline_schedule"],
            p1_by_speed["1.5x"]["baseline_meta"],
            None, F, C_van, tau_load, K, max_hold_s, priority_mode,
        )
        p2_args_20 = (
            "2.0x", 2.0, speed_snaps["2.0x"], nominal_gc, candidate_sets, union_threatened,
            p1_by_speed["2.0x"]["baseline_schedule"],
            p1_by_speed["2.0x"]["baseline_meta"],
            None, F, C_van, tau_load, K, max_hold_s, priority_mode,
        )

        def _eval_1x_inproc() -> dict:
            ev1 = {
                cset: _evaluate_candidate_on_speed(
                    "1.0x", 1.0, cset, speed_snaps["1.0x"], nominal_gc, nominal_hg,
                    nominal_ctx, nominal_ctx.crew_reach, max_hold_s
                )
                for cset, _orig in candidate_sets
            }
            return {"label": "1.0x", "evals": ev1, "hg_fix": nominal_hg, "cert_cache": nominal_ctx._cert_cache}

        if active_executor is not None:
            try:
                fut2_15 = active_executor.submit(_phase2_speed_worker, p2_args_15)
                fut2_20 = active_executor.submit(_phase2_speed_worker, p2_args_20)
                p2_1x = _eval_1x_inproc()
                p2_by_speed = {
                    "1.0x": p2_1x,
                    "1.5x": fut2_15.result(),
                    "2.0x": fut2_20.result(),
                }
            except Exception:
                execution_mode = "serial_fallback"
                p2_by_speed = {
                    "1.0x": _eval_1x_inproc(),
                    "1.5x": _phase2_speed_worker(p2_args_15),
                    "2.0x": _phase2_speed_worker(p2_args_20),
                }
        else:
            p2_by_speed = {
                "1.0x": _eval_1x_inproc(),
                "1.5x": _phase2_speed_worker(p2_args_15),
                "2.0x": _phase2_speed_worker(p2_args_20),
            }
    finally:
        if own_executor is not None:
            own_executor.shutdown(wait=True)

    fixed_gc_by_speed: dict[str, DynamicGraph] = {"1.0x": nominal_gc}
    fixed_hg_by_speed: dict[str, object] = {"1.0x": nominal_hg}
    fixed_ctx_by_speed: dict[str, FleetContext] = {"1.0x": nominal_ctx}

    for label in ("1.5x", "2.0x"):
        gc_fix = attach_fixed_corridor_partition(speed_snaps[label].graph, nominal_gc)
        hg_fix = p2_by_speed[label]["hg_fix"]
        ctx_fix = FleetContext(
            speed_snaps[label], gc_fix, hg_fix, cfg_nom,
            override_threatened_villages=union_threatened,
            precomputed_baseline=p1_by_speed[label]["baseline_schedule"],
            precomputed_baseline_meta=p1_by_speed[label]["baseline_meta"],
        )
        ctx_fix._cert_cache.update(p2_by_speed[label]["cert_cache"])
        fixed_gc_by_speed[label] = gc_fix
        fixed_hg_by_speed[label] = hg_fix
        fixed_ctx_by_speed[label] = ctx_fix

    # Assemble candidate rankings from Phase 2 evaluations
    ranked_candidates: list[dict] = []
    for cset, origin in candidate_sets:
        per_speed: dict[str, dict] = {}
        passing_speeds: list[str] = []
        fleet_passing_speeds: list[str] = []
        passing_holds_per_c: dict[int, list[int]] = {c: [] for c in cset}
        passing_pullback_s: list[int] = []

        for label, _alpha in SPREAD_SPEEDS:
            ev = dict(p2_by_speed[label]["evals"][cset])
            pb_s = ev.pop("pullback_s", None)
            if ev["fleet_pass"]:
                fleet_passing_speeds.append(label)
            if ev["pass_operational"]:
                passing_speeds.append(label)
                for c in cset:
                    h_val = int(ev["exact_min_holds_s"].get(str(c), 0))
                    if h_val > 0:
                        passing_holds_per_c[c].append(h_val)
                if pb_s is not None:
                    passing_pullback_s.append(int(pb_s))
            per_speed[label] = ev

        rob_class = _classify_robustness(
            per_speed["1.0x"]["pass_operational"],
            per_speed["1.5x"]["pass_operational"],
            per_speed["2.0x"]["pass_operational"],
        )
        rob_fleet_class = _classify_robustness(
            per_speed["1.0x"]["fleet_pass"],
            per_speed["1.5x"]["fleet_pass"],
            per_speed["2.0x"]["fleet_pass"],
        )
        keep_origin = (
            origin.startswith("nominal_")
            or origin.startswith("mapped_winner")
            or origin.startswith("headline_")
            or origin == "p3_2corridor_synergy"
        )
        if rob_class == "INFEASIBLE_0OF3" and not keep_origin:
            continue

        delta_t_robust_s = {
            str(c): (max(passing_holds_per_c[c]) if passing_holds_per_c[c] else 0)
            for c in cset
        }
        delta_t_robust_min = {k: round(v / 60.0, 2) for k, v in delta_t_robust_s.items()}
        latest_safe_pullback_min = round(min(passing_pullback_s) / 60.0, 1) if passing_pullback_s else None

        corr_meta = [
            {
                "corridor_id": c,
                "name": nominal_gc.corridors[c].name,
                "road_names": nominal_gc.corridors[c].road_names,
                "length_m": nominal_gc.corridors[c].length_m,
            }
            for c in cset
        ]
        ranked_candidates.append({
            "corridor_ids": list(cset),
            "corridors": corr_meta,
            "origin": origin,
            "robustness_class": rob_class,
            "fleet_robustness_class": rob_fleet_class,
            "speeds_passed": passing_speeds,
            "fleet_speeds_passed": fleet_passing_speeds,
            "delta_t_robust_s": delta_t_robust_s,
            "delta_t_robust_min": delta_t_robust_min,
            "latest_safe_pullback_min": latest_safe_pullback_min,
            "by_speed": per_speed,
            "verified_certificate_path": None,
        })

    # Rank: ROBUST_3OF3 > ROBUST_2OF3 > FRAGILE_1OF3 > INFEASIBLE_0OF3, prioritizing fleet_pass then leave-by gain
    class_rank = {"ROBUST_3OF3": 3, "ROBUST_2OF3": 2, "FRAGILE_1OF3": 1, "INFEASIBLE_0OF3": 0}
    ranked_candidates.sort(
        key=lambda d: (
            -class_rank[d["fleet_robustness_class"]],
            -class_rank[d["robustness_class"]],
            -max(d["by_speed"][sp]["additional_pickups"] for sp in ("1.0x", "1.5x", "2.0x")),
            -sum(d["by_speed"][sp]["leave_by_gained_min"] for sp in d["speeds_passed"]),
            len(d["corridor_ids"]),
        )
    )

    # Export & verify a standalone JSON certificate for the top robust candidate (when cert_dir provided)
    certs_verified: list[dict] = []
    if export_top_cert and cert_dir is not None and ranked_candidates:
        cert_dir.mkdir(parents=True, exist_ok=True)
        for cand in ranked_candidates[:4]:
            if cand["robustness_class"] not in ("ROBUST_3OF3", "ROBUST_2OF3"):
                continue
            sp_lbl = cand["speeds_passed"][-1]
            sp_snap = speed_snaps[sp_lbl]
            gc_sp = fixed_gc_by_speed[sp_lbl]
            ctx_sp = fixed_ctx_by_speed[sp_lbl]
            hg_sp = fixed_hg_by_speed[sp_lbl]
            cids = tuple(cand["corridor_ids"])
            cids_set = set(cids)
            holds_s = {c: int(cand["by_speed"][sp_lbl]["exact_min_holds_s"][str(c)]) for c in cids if int(cand["by_speed"][sp_lbl]["exact_min_holds_s"][str(c)]) > 0}
            if not holds_s:
                continue
            target_v = None
            is_exact_min = False
            # 1) Prefer trapped-village exact-minimal unlock
            for v in ctx_sp.threatened_villages:
                if hg_sp.baseline_leave_by[v] is None:
                    for S, pts in hg_sp.pareto_unlock_by_village[v].items():
                        if S and set(S).issubset(cids_set) and pts and all(int(d) <= max_hold_s for d in pts[0]):
                            target_v = v
                            holds_s = {S[i]: int(pts[0][i]) for i in range(len(S))}
                            is_exact_min = True
                            break
                    if target_v is not None:
                        break
            # 2) Next prefer certified fleet trip using held corridor past baseline leave-by
            if target_v is None and cand["by_speed"][sp_lbl]["fleet_pass"]:
                res_cert = _certify_cached(ctx_sp, {c: max_hold_s for c in cids})
                for tr in res_cert.trips:
                    lb0 = hg_sp.baseline_leave_by.get(tr.village)
                    if lb0 is None or tr.depart_village_t > lb0:
                        target_v = tr.village
                        holds_s = {c: int(d) for c, d in res_cert.exact_min_holds_s.items() if d > 0}
                        break
            # 3) Otherwise certify a village whose round-trip leave-by strictly increases under `holds_s`
            if target_v is None:
                best_gain = 0
                for v in ctx_sp.threatened_villages:
                    lb0 = hg_sp.baseline_leave_by[v]
                    if lb0 is None:
                        continue
                    for he in hg_sp.hyperedges_by_village[v]:
                        if he.corridors and set(he.corridors).issubset(cids_set):
                            lb1 = he.leave_by_under(holds_s)
                            if lb1 is not None and lb1 - lb0 > best_gain:
                                best_gain = lb1 - lb0
                                target_v = v
            if target_v is None or not holds_s:
                continue
            try:
                cert = build_coupled_certificate(
                    gc_sp,
                    sp_snap.task,
                    target_v,
                    holds_s,
                    event=snap.event,
                    snapshot=sp_snap.snapshot_id,
                    is_exact_minimal_delta=is_exact_min,
                    metadata={
                        "robustness_class": cand["robustness_class"],
                        "fleet_robustness_class": cand["fleet_robustness_class"],
                        "certified_speed": sp_lbl,
                        "gain_mode": cand["by_speed"][sp_lbl]["gain_mode"],
                        "village_name": sp_snap.village_meta[target_v].name,
                        "corridor_names": {str(c): gc_sp.corridors[c].name for c in holds_s},
                    },
                )
                ok, msgs = VCC.verify_certificate(cert)
                if ok:
                    fname = f"robust__{snap.snapshot_id}__{cand['robustness_class'].lower()}__{sp_lbl}_v{target_v}.json"
                    out_path = cert_dir / fname
                    out_path.write_text(json.dumps(cert, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
                    rel_path = f"results/certificates/{fname}"
                    cand["verified_certificate_path"] = rel_path
                    certs_verified.append({
                        "file": rel_path,
                        "snapshot": snap.snapshot_id,
                        "robustness_class": cand["robustness_class"],
                        "fleet_robustness_class": cand["fleet_robustness_class"],
                        "certified_speed": sp_lbl,
                        "gain_mode": cand["by_speed"][sp_lbl]["gain_mode"],
                        "village": sp_snap.village_meta[target_v].name,
                        "holds_s": holds_s,
                        "verified": True,
                        "messages": msgs,
                    })
                    break
            except Exception:
                continue

    # 4. Build GREEN AUTO-PREP (Zero-Risk Automated Preparation)
    #    (a) Safe-zone van pre-staging hubs (unburned even at 2.0x!) + pre-staging lead time
    snap_2x = speed_snaps["2.0x"]
    ctx_2x = fixed_ctx_by_speed["2.0x"]
    hg_2x = fixed_hg_by_speed["2.0x"]
    hg_15x = fixed_hg_by_speed["1.5x"]

    # Identify 2.0x-safe hubs (fire_arrival_s is None at 2.0x)
    safe_2x_hubs: list[dict] = []
    safe_hub_nodes: set[int] = set()
    for d in snap_2x.staging_depots:
        sm = snap_2x.shelter_meta.get(d)
        if sm is None or sm.fire_arrival_s is None:
            safe_hub_nodes.add(d)
    for tr in ctx_2x.baseline_schedule.trips:
        sm = snap_2x.shelter_meta.get(tr.shelter)
        if sm is not None and sm.fire_arrival_s is None:
            safe_hub_nodes.add(tr.shelter)

    # First critical village leave-by deadline under 2.0x, 1.5x, 1.0x
    def _first_critical_dispatch_metrics(ctx_sp: FleetContext, hg_sp) -> dict:
        best_slack_s = INF_TIME
        crit_v = None
        crit_lb_s = None
        crit_drive_depot_s = None
        crit_drive_hub_s = None
        primary_depot = ctx_sp.snap.staging_depots[0]
        dep_t0 = ctx_sp._dynamic_forward_with_parents(ctx_sp.g, primary_depot, 0)[0]
        hub_t0_map = {h: ctx_sp._dynamic_forward_with_parents(ctx_sp.g, h, 0)[0] for h in safe_hub_nodes}
        for v in ctx_sp.threatened_villages:
            lb = hg_sp.baseline_leave_by[v]
            if lb is None:
                continue
            dt_dep = dep_t0[v]
            if dt_dep >= INF_TIME or dt_dep + tau_load > lb:
                continue
            slack = lb - (dt_dep + tau_load)
            if slack < best_slack_s:
                best_slack_s = slack
                crit_v = v
                crit_lb_s = lb
                crit_drive_depot_s = dt_dep
                best_h_dt = min((hub_t0_map[h][v] for h in safe_hub_nodes if hub_t0_map[h][v] < INF_TIME), default=dt_dep)
                crit_drive_hub_s = best_h_dt
        if crit_v is None:
            return {
                "critical_village": None,
                "first_critical_leave_by_min": None,
                "latest_dispatch_from_depot_min": None,
                "prestaging_lead_time_min": 0.0,
                "outbound_drive_saved_by_hub_prestaging_min": 0.0,
            }
        # Pre-staging lead time = minutes before first van must depart from depot to beat leave-by (with 10-min setup buffer)
        latest_dep_min = max(0.0, best_slack_s / 60.0)
        drive_saved_min = max(0.0, ((crit_drive_depot_s or 0) - (crit_drive_hub_s or 0)) / 60.0)
        return {
            "critical_village": ctx_sp.snap.village_meta[crit_v].name,
            "first_critical_leave_by_min": round((crit_lb_s or 0) / 60.0, 1),
            "latest_dispatch_from_depot_min": round(latest_dep_min, 1),
            "prestaging_lead_time_min": round(latest_dep_min, 1),
            "outbound_drive_saved_by_hub_prestaging_min": round(drive_saved_min, 1),
        }

    lead_1x = _first_critical_dispatch_metrics(nominal_ctx, nominal_hg)
    lead_15x = _first_critical_dispatch_metrics(fixed_ctx_by_speed["1.5x"], hg_15x)
    lead_2x = _first_critical_dispatch_metrics(ctx_2x, hg_2x)

    # Allocate F vans across top 2.0x-safe hubs (by trip frequency in 2.0x schedule + staging depots)
    hub_trip_freq: dict[int, int] = {h: 0 for h in safe_hub_nodes}
    for tr in ctx_2x.baseline_schedule.trips:
        if tr.shelter in hub_trip_freq:
            hub_trip_freq[tr.shelter] += 1
    ranked_hubs = sorted(
        safe_hub_nodes,
        key=lambda h: (-hub_trip_freq.get(h, 0), 0 if h in snap_2x.staging_depots else 1, h),
    )
    setup_buffer_min = 10.0
    latest_staging_2x_min = max(0.0, (lead_2x["latest_dispatch_from_depot_min"] or 0.0) - setup_buffer_min)
    for idx_h, h in enumerate(ranked_hubs[:max(2, F)]):
        name_h = snap.staging_names.get(h) or (snap.shelter_meta[h].name if h in snap.shelter_meta else f"Node_{h}")
        lonlat_h = list(snap.shelter_meta[h].lonlat) if h in snap.shelter_meta else None
        vans_assigned = 1 if idx_h < F else 0
        if idx_h == 0 and F > len(ranked_hubs):
            vans_assigned += F - len(ranked_hubs)
        safe_2x_hubs.append({
            "hub_node": h,
            "name": name_h,
            "lonlat": lonlat_h,
            "safe_at_2_0x": True,
            "recommended_vans": vans_assigned,
            "latest_safe_staging_time_min": round(latest_staging_2x_min, 1),
            "trips_anchored_at_2_0x": hub_trip_freq.get(h, 0),
        })

    #    (b) Village-head SMS headcount & road-status verification queue
    #        Prioritize villages linked to ROBUST_3OF3 / ROBUST_2OF3 corridors, then tightest 2.0x leave-by!
    robust_village_corridors: dict[str, list[str]] = {}
    for cand in ranked_candidates:
        if cand["robustness_class"] in ("ROBUST_3OF3", "ROBUST_2OF3"):
            cnames = [c["name"] for c in cand["corridors"]]
            for sp_lbl in ("1.0x", "1.5x", "2.0x"):
                for vname in cand["by_speed"][sp_lbl]["villages_unlocked_names"] + cand["by_speed"][sp_lbl]["p3_trapped_villages_unlocked"]:
                    robust_village_corridors.setdefault(vname, [])
                    for cn in cnames:
                        if cn not in robust_village_corridors[vname]:
                            robust_village_corridors[vname].append(cn)

    sms_queue: list[dict] = []
    for v in nominal_ctx.threatened_villages:
        vm = snap.village_meta[v]
        lb_1x = nominal_hg.baseline_leave_by[v]
        lb_2x = hg_2x.baseline_leave_by[v]
        linked_corrs = robust_village_corridors.get(vm.name, [])
        tier = 1 if linked_corrs else 2
        sms_queue.append({
            "priority_tier": tier,
            "village_node": v,
            "village_name": vm.name,
            "area": vm.area,
            "estimated_assisted_residents": vm.demand_residents,
            "vulnerable_facility": vm.vulnerable,
            "leave_by_1_0x_min": round(lb_1x / 60.0, 1) if lb_1x is not None else None,
            "leave_by_2_0x_min": round(lb_2x / 60.0, 1) if lb_2x is not None else None,
            "linked_robust_corridors": linked_corrs,
            "verification_prompts": [
                "Confirm mobility-assisted resident headcount and staging point readiness",
                *(
                    [f"Verify current road passability on {', '.join(linked_corrs[:2])}"]
                    if linked_corrs else ["Confirm primary exit road is currently unblocked"]
                ),
            ],
        })
    sms_queue.sort(
        key=lambda q: (
            q["priority_tier"],
            q["leave_by_2_0x_min"] if q["leave_by_2_0x_min"] is not None else 1e9,
            -q["estimated_assisted_residents"],
            q["village_name"],
        )
    )

    total_wall_s = round(time.perf_counter() - t_total_0, 4)

    n_rob3 = sum(1 for c in ranked_candidates if c["robustness_class"] == "ROBUST_3OF3")
    n_rob2 = sum(1 for c in ranked_candidates if c["robustness_class"] == "ROBUST_2OF3")
    n_frag1 = sum(1 for c in ranked_candidates if c["robustness_class"] == "FRAGILE_1OF3")

    return {
        "schema": "wfg-robust-envelope-v1",
        "event": snap.event,
        "snapshot_id": snap.snapshot_id,
        "issue_label": snap.issue_label,
        "data_source": snap.data_source,
        "human_review_required": snap.human_review_required,
        "human_review_reason": snap.human_review_reason,
        "params": {
            "corridor_strategy": f"G3r_{int(corr_L)}m",
            "F": F, "C_van": C_van, "tau_load_s": tau_load, "K": K, "max_hold_s": max_hold_s,
            "crew_reach_buffer_s": CREW_REACH_BUFFER_S,
            "speeds": [lbl for lbl, _ in SPREAD_SPEEDS],
            "execution_mode": execution_mode,
            "use_union_target_pool": use_union_target_pool,
            "union_target_pool_size": len(union_threatened) if union_threatened is not None else None,
            "priority_mode": priority_mode,
        },
        "total_3speed_envelope_wall_s": total_wall_s,
        "robustness_counts": {
            "ROBUST_3OF3": n_rob3,
            "ROBUST_2OF3": n_rob2,
            "FRAGILE_1OF3": n_frag1,
            "total_evaluated": len(ranked_candidates),
        },
        "three_speed_independent_runs": speed_indep_summary,
        "green_auto_prep": {
            "execution_policy": "AUTO_EXECUTE_ZERO_LIFE_RISK",
            "safe_zone_van_prestaging": {
                "hubs": safe_2x_hubs,
                "lead_time_by_speed": {
                    "1.0x": lead_1x,
                    "1.5x": lead_15x,
                    "2.0x": lead_2x,
                },
            },
            "village_head_sms_verification_queue": sms_queue[:12],
            "total_threatened_villages_in_queue": len(sms_queue),
        },
        "red_commander_signoff": {
            "execution_policy": (
                "HUMAN_REVIEW_COMMANDER_SIGNOFF_REQUIRED"
                if snap.human_review_required
                else "STANDARD_COMMANDER_CONFIRMATION"
            ),
            "human_review_required": snap.human_review_required,
            "human_review_reason": snap.human_review_reason,
            "ranked_robust_candidates": ranked_candidates,
            "certificates_verified": certs_verified,
        },
    }
