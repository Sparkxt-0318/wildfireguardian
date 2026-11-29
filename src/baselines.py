"""Part 4: Human-commander baseline models of current agency triage (H1, H2, H3).

- H1 (Nearest-Fire Triage): Forest Service defends the top-K reachable corridors threatened
  earliest / closest to the fire head; Fire dispatches vans on remaining open roads.
- H2 (Village-Entrance Triage): Forest Service defends the top-K reachable corridors directly
  outside (closest to) the largest threatened villages; Fire dispatches vans on remaining open roads.
- H3 (Siloed Agencies): Forest Service defends the top-K reachable corridors minimizing total
  blocked road length (longest threatened road corridors); Fire independently schedules pickup
  vans using earliest-leave-by greedy (EDF).
"""
from __future__ import annotations

import math
import time

from .fleet import FleetContext, FleetScheduleResult


def _corridor_dist_to_xy(ctx: FleetContext, cid: int, xy: tuple[float, float]) -> float:
    cinfo = ctx.g.corridors[cid]
    if cinfo.centroid_xy is not None:
        return math.hypot(cinfo.centroid_xy[0] - xy[0], cinfo.centroid_xy[1] - xy[1])
    if ctx.g.node_xy is not None and cinfo.edges:
        e0 = cinfo.edges[0]
        ux, uy = ctx.g.node_xy[ctx.g.tail[e0]]
        return math.hypot(ux - xy[0], uy - xy[1])
    return 1e12


def run_h1_nearest_fire(ctx: FleetContext) -> FleetScheduleResult:
    """H1 (Nearest-Fire Triage): Forest Service defends top-K admissible corridors threatened
    earliest / closest to the fire head; Fire dispatches vans on remaining open roads."""
    t0 = time.perf_counter()
    K = ctx.cfg.K
    H_cap = ctx.cfg.max_hold_s
    fh = ctx.snap.fire_head_xy

    scored = []
    for cid in ctx.admissible_corridors:
        cinfo = ctx.g.corridors[cid]
        eb = cinfo.earliest_block_s
        if eb is None or eb <= 0:
            continue
        d_head = _corridor_dist_to_xy(ctx, cid, fh) if fh is not None else 0.0
        scored.append((eb, d_head, cid))
    scored.sort()

    chosen = [cid for _, _, cid in scored[:K]]
    holds = {cid: H_cap for cid in chosen}
    res = ctx.certify_schedule(holds, mode="coupled", compute_exact_marginal_wasted=True)
    res.wall_s = round(time.perf_counter() - t0, 4)
    res.extra["algorithm"] = "H1_nearest_fire"
    return res


def run_h2_village_entrance(ctx: FleetContext) -> FleetScheduleResult:
    """H2 (Village-Entrance Triage): Forest Service defends the admissible corridor directly
    outside (closest to) each of the top-K largest threatened villages; Fire dispatches vans
    on remaining open roads."""
    t0 = time.perf_counter()
    K = ctx.cfg.K
    H_cap = ctx.cfg.max_hold_s

    # Rank threatened villages by total population (descending), then assisted-pickup demand
    ranked_vs = sorted(
        ctx.threatened_villages,
        key=lambda v: (
            -ctx.snap.village_meta[v].pop_total,
            -ctx.snap.village_meta[v].demand_residents,
            ctx.snap.village_meta[v].fire_arrival_s if ctx.snap.village_meta[v].fire_arrival_s is not None else 1 << 40,
            v,
        ),
    )

    chosen: list[int] = []
    chosen_set: set[int] = set()
    admissible = ctx.admissible_corridors

    for v in ranked_vs:
        if len(chosen) >= K:
            break
        vxy = ctx.snap.village_meta[v].xy
        # First prefer an admissible corridor directly incident to village v's edges
        inc_cids = set()
        for e in ctx.g.out[v] + ctx.g.inc[v]:
            cid = ctx.g.corridor_of_edge[e]
            if cid is not None and cid in ctx.admissible_set and cid not in chosen_set:
                inc_cids.add(cid)
        if inc_cids:
            best_c = min(inc_cids, key=lambda c: (ctx.g.corridors[c].earliest_block_s or (1 << 40), c))
            chosen.append(best_c)
            chosen_set.add(best_c)
            continue
        # Otherwise pick closest admissible threatened corridor to village v
        best_c = None
        best_d = 1e18
        for cid in admissible:
            if cid in chosen_set:
                continue
            d = _corridor_dist_to_xy(ctx, cid, vxy)
            if d < best_d:
                best_d = d
                best_c = cid
        if best_c is not None:
            chosen.append(best_c)
            chosen_set.add(best_c)

    holds = {cid: H_cap for cid in chosen}
    res = ctx.certify_schedule(holds, mode="coupled", compute_exact_marginal_wasted=True)
    res.wall_s = round(time.perf_counter() - t0, 4)
    res.extra["algorithm"] = "H2_village_entrance"
    return res


def run_h3_siloed_agencies(ctx: FleetContext) -> FleetScheduleResult:
    """H3 (Siloed Agencies): Forest Service defends top-K admissible corridors minimizing
    total blocked road length (longest threatened road corridors); Fire independently
    schedules pickup vans on the remaining open roads (using exact MILP when configured,
    or legacy EDF when dispatcher=='edf')."""
    t0 = time.perf_counter()
    K = ctx.cfg.K
    H_cap = ctx.cfg.max_hold_s

    scored = []
    for cid in ctx.admissible_corridors:
        cinfo = ctx.g.corridors[cid]
        if cinfo.earliest_block_s is None or cinfo.earliest_block_s <= 0:
            continue
        scored.append((-cinfo.length_m, cinfo.earliest_block_s, cid))
    scored.sort()

    chosen = [cid for _, _, cid in scored[:K]]
    holds = {cid: H_cap for cid in chosen}
    dispatch_mode = "coupled" if ctx.cfg.dispatcher == "milp" else "edf"
    res = ctx.certify_schedule(holds, mode=dispatch_mode, compute_exact_marginal_wasted=True)
    res.wall_s = round(time.perf_counter() - t0, 4)
    res.extra["algorithm"] = "H3_siloed_agencies"
    return res
