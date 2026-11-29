"""Part 1: Exact, Machine-Checkable Failure-Cause Diagnosis Engine.

For every threatened village `v` on a congested, fire-impacted road graph `g_cong`
(compared against free-flow fire-blocked `g_free` and unblocked free-flow `g_clear`),
partitions all threatened villages into 5 mutually exclusive, collectively exhaustive
root causes:

1. `OPEN_TIER0`:
   Baseline round-trip assisted pickup is feasible under `g_cong` with 0 external interventions.
2. `CAUSE_CONGESTION_ONLY`:
   Infeasible under `g_cong`, but feasible under free-flow `g_free` (civilian arterial
   congestion, not fire blocking, caused the miss -> escalates to Tier 2 Police Contraflow).
3. `CAUSE_FIRE_HOLDABLE`:
   Infeasible even under free-flow `g_free`, AND unlockable on `g_cong` by <= k_max (2)
   crew-reachable Forest Service corridor holds within max_hold_s (60 min)
   -> escalates to Tier 1 Forest Service Corridor Defense.
4. `CAUSE_JOINT_FIRE_AND_CONGESTION`:
   Infeasible under `g_cong` AND infeasible under single-agency Tier 1 or Tier 2 alone,
   but unlockable when combining Forest Service corridor hold(s) with Police priority-lane
   restoration -> escalates to Joint Tier 1 + Tier 2.
5. `CAUSE_UNHOLDABLE_CUTOFF`:
   Infeasible even with reachable holds + free-flow (fire arrives faster than crew
   reachability, already inside burned area a=0, village burns before loading completes,
   exceeds k_max / 60-min hold cap, or exceeds optional PNR abort-safety cap)
   -> escalates to Tier 3 (Weather-Gated Helicopter or Certified Local TRA).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .abort_safety import EscapeOracle, analyze_trip_abort_safety
from .corridors import build_corridors_g3_reach_aware
from .data_loader import RealSnapshot
from .fleet import CREW_REACH_BUFFER_S, compute_crew_reachability
from .model import DynamicGraph, RoundTripTask, contains_iv
from .robust_envelope import compute_crew_node_arrivals
from .solvers import (
    BlockingCorridorHypergraph,
    eval_round_trip_all_villages,
    reconstruct_round_trip_witness,
    solve_p3_parametric,
)
from .traffic_contraflow import (
    DEFAULT_POLICE_CORRIDOR_LENGTH_M,
    PoliceCorridorInfo,
    apply_police_contraflow,
    build_clear_graph,
    build_police_corridors,
    build_snapshot_congestion,
)

# Canonical 5 mutually exclusive root causes
OPEN_TIER0 = "OPEN_TIER0"
CAUSE_CONGESTION_ONLY = "CAUSE_CONGESTION_ONLY"
CAUSE_FIRE_HOLDABLE = "CAUSE_FIRE_HOLDABLE"
CAUSE_JOINT_FIRE_AND_CONGESTION = "CAUSE_JOINT_FIRE_AND_CONGESTION"
CAUSE_UNHOLDABLE_CUTOFF = "CAUSE_UNHOLDABLE_CUTOFF"

ALL_CAUSES: tuple[str, ...] = (
    OPEN_TIER0,
    CAUSE_CONGESTION_ONLY,
    CAUSE_FIRE_HOLDABLE,
    CAUSE_JOINT_FIRE_AND_CONGESTION,
    CAUSE_UNHOLDABLE_CUTOFF,
)

ESCALATION_TIER_BY_CAUSE: dict[str, str] = {
    OPEN_TIER0: "TIER_0_BASELINE",
    CAUSE_CONGESTION_ONLY: "TIER_2_POLICE_CONTRAFLOW",
    CAUSE_FIRE_HOLDABLE: "TIER_1_FOREST_HOLD",
    CAUSE_JOINT_FIRE_AND_CONGESTION: "JOINT_TIER_1_2_FOREST_AND_POLICE",
    CAUSE_UNHOLDABLE_CUTOFF: "TIER_3_AERIAL_OR_TRA",
}


@dataclass
class VillageDiagnosis:
    village: int
    village_name: str
    cause: str
    escalation_tier: str
    sub_reason: str
    is_threatened: bool
    already_burning_t0: bool
    feasible_clear: bool
    feasible_free: bool
    feasible_cong: bool
    leave_by_clear_s: int | None
    leave_by_free_s: int | None
    leave_by_cong_s: int | None
    congestion_delay_s: int | None = None
    witness_forest_holds_s: dict[int, int] = field(default_factory=dict)
    witness_police_corridors: list[int] = field(default_factory=list)
    unlocked_at_police_12x: bool | None = None
    pnr_entrapment_exposure_s: int | None = None
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "village": self.village,
            "village_name": self.village_name,
            "cause": self.cause,
            "escalation_tier": self.escalation_tier,
            "sub_reason": self.sub_reason,
            "is_threatened": self.is_threatened,
            "already_burning_t0": self.already_burning_t0,
            "feasible_clear": self.feasible_clear,
            "feasible_free": self.feasible_free,
            "feasible_cong": self.feasible_cong,
            "leave_by_clear_s": self.leave_by_clear_s,
            "leave_by_free_s": self.leave_by_free_s,
            "leave_by_cong_s": self.leave_by_cong_s,
            "congestion_delay_s": self.congestion_delay_s,
            "witness_forest_holds_s": {str(k): int(v) for k, v in sorted(self.witness_forest_holds_s.items())},
            "witness_police_corridors": list(self.witness_police_corridors),
            "unlocked_at_police_12x": self.unlocked_at_police_12x,
            "pnr_entrapment_exposure_s": self.pnr_entrapment_exposure_s,
        }


@dataclass
class DiagnosisReport:
    villages: dict[int, VillageDiagnosis]
    threatened_villages: list[int]
    active_threatened_villages: list[int]  # excluding already burning a == 0
    counts_all_threatened: dict[str, int]
    counts_active_threatened: dict[str, int]
    unholdable_sub_reasons: dict[str, int]
    joint_police_corridor_sets: list[tuple[int, ...]]
    wall_s: float
    extra: dict = field(default_factory=dict)

    def villages_by_cause(self, cause: str, *, include_burning_t0: bool = True) -> list[int]:
        pool = self.threatened_villages if include_burning_t0 else self.active_threatened_villages
        return [v for v in pool if self.villages[v].cause == cause]

    def summary_dict(self) -> dict:
        return {
            "total_villages_checked": len(self.villages),
            "threatened_total": len(self.threatened_villages),
            "threatened_active_nonburning": len(self.active_threatened_villages),
            "counts_all_threatened": dict(self.counts_all_threatened),
            "counts_active_threatened": dict(self.counts_active_threatened),
            "unholdable_sub_reasons": dict(self.unholdable_sub_reasons),
            "wall_s": self.wall_s,
        }


def _find_minimal_hold_unlock(
    v: int,
    hg: BlockingCorridorHypergraph,
    admissible_corridors: set[int],
    *,
    k_max: int,
    max_hold_s: int,
) -> dict[int, int] | None:
    """Find a Pareto-minimal Forest Service hold set `S` (1 <= |S| <= k_max, all in
    `admissible_corridors`, all holds <= `max_hold_s`) unlocking village `v`."""
    pmap = hg.pareto_unlock_by_village.get(v, {})
    best_key = None
    best_holds: dict[int, int] | None = None
    for S, pts in pmap.items():
        if not S or len(S) > k_max:
            continue
        if not all(c in admissible_corridors for c in S):
            continue
        for pt in pts:
            if all(0 < int(d) <= max_hold_s for d in pt):
                key = (len(S), sum(int(d) for d in pt), S, pt)
                if best_key is None or key < best_key:
                    best_key = key
                    best_holds = {int(S[i]): int(pt[i]) for i in range(len(S))}
    return best_holds


def _check_pnr_exposure(
    g_base_esc: DynamicGraph,
    g_def: DynamicGraph,
    task: RoundTripTask,
    v: int,
    *,
    oracle_base: EscapeOracle | None = None,
) -> int | None:
    """Reconstruct earliest witness on `g_def` and compute exact PNR entrapment exposure on `g_base_esc`."""
    wit = reconstruct_round_trip_witness(g_def, task, v, prefer_latest_vdep=False)
    if wit is None:
        return None
    ab = analyze_trip_abort_safety(
        g_base_esc, g_def, wit, task.shelters, oracle_base=oracle_base
    )
    return int(ab["entrapment_exposure_s"])


def _witness_police_corridors_for_route(
    wit: dict | None,
    edge_to_pid: dict[int, int],
) -> list[int]:
    if not wit or not edge_to_pid:
        return []
    found: set[int] = set()
    for leg in wit.get("outbound_legs", []) + wit.get("inbound_legs", []):
        if leg and leg[0] == "EDGE":
            pid = edge_to_pid.get(int(leg[1]))
            if pid is not None:
                found.add(pid)
    return sorted(found)


def _witness_police_corridors_for_crew(
    g_pol: DynamicGraph,
    depots: list[int],
    forest_corridors: list[int],
    edge_to_pid: dict[int, int],
) -> list[int]:
    """Trace police corridors along shortest crew approach from `depots` to `forest_corridors`."""
    if not forest_corridors or not edge_to_pid:
        return []
    import heapq
    from .model import INF_TIME
    N = g_pol.n_nodes
    B_start = [g_pol.B[e][0][0] if g_pol.B[e] else INF_TIME for e in range(g_pol.n_edges)]
    dist = [INF_TIME] * N
    pe = [-1] * N
    pq: list[tuple[int, int]] = []
    for d in depots:
        if 0 <= d < N:
            dist[d] = 0
            heapq.heappush(pq, (0, d))
    while pq:
        t, u = heapq.heappop(pq)
        if t != dist[u]:
            continue
        for e in g_pol.out[u]:
            if t < B_start[e]:
                nt = t + g_pol.D[e]
                w = g_pol.head[e]
                if nt <= g_pol.H and nt < dist[w]:
                    dist[w] = nt
                    pe[w] = e
                    heapq.heappush(pq, (nt, w))
    found: set[int] = set()
    for cid in forest_corridors:
        cinfo = g_pol.corridors.get(cid)
        if not cinfo:
            continue
        endpoints = {g_pol.tail[e] for e in cinfo.edges} | {g_pol.head[e] for e in cinfo.edges}
        best_u = min(endpoints, key=lambda u: dist[u], default=None)
        if best_u is None or dist[best_u] >= INF_TIME:
            continue
        cur = best_u
        seen: set[int] = set()
        while pe[cur] != -1 and cur not in seen:
            seen.add(cur)
            e = pe[cur]
            pid = edge_to_pid.get(e)
            if pid is not None:
                found.add(pid)
            cur = g_pol.tail[e]
    return sorted(found)


def _route_congestion_delay_s(wit: dict | None, g_cong: DynamicGraph, g_free: DynamicGraph) -> int | None:
    if not wit:
        return None
    tot = 0
    for leg in wit.get("outbound_legs", []) + wit.get("inbound_legs", []):
        if leg and leg[0] == "EDGE":
            e = int(leg[1])
            tot += max(0, g_cong.D[e] - g_free.D[e])
    return int(tot)


def diagnose_villages(
    g_cong: DynamicGraph,
    g_free: DynamicGraph,
    g_clear: DynamicGraph,
    task: RoundTripTask,
    *,
    staging_depots: list[int] | None = None,
    k_max: int = 2,
    max_hold_s: int = 3600,
    crew_reach_buffer_s: int = CREW_REACH_BUFFER_S,
    crew_reachability_filter: bool = True,
    police_corridors: dict[int, PoliceCorridorInfo] | None = None,
    D_free: list[int] | None = None,
    max_pnr_exposure_s: int | None = None,
    village_names: dict[int, str] | None = None,
    hg_cong: BlockingCorridorHypergraph | None = None,
    hg_free: BlockingCorridorHypergraph | None = None,
) -> DiagnosisReport:
    """Run exact 5-class Failure-Cause Classification over all villages in `task.villages`.

    Works on BOTH arbitrary synthetic dynamic graphs and full real-event road networks.
    """
    t0 = time.perf_counter()
    depots = list(staging_depots) if staging_depots else [task.depot]
    vnames = village_names or {}
    d_free_arr = list(D_free) if D_free is not None else list(g_free.D)

    # 1. Exact baseline round-trip intervals on g_clear, g_free, g_cong
    rt_clear = eval_round_trip_all_villages(g_clear, task)
    rt_free = eval_round_trip_all_villages(g_free, task)
    rt_cong = eval_round_trip_all_villages(g_cong, task)

    # 2. Exact P3 (k=k_max) hypergraphs on g_cong and g_free
    hg_c = hg_cong if hg_cong is not None else solve_p3_parametric(g_cong, task, k=k_max)
    hg_f = hg_free if hg_free is not None else solve_p3_parametric(g_free, task, k=k_max)

    # 3. Crew reachability sets on g_cong (Tier 1 alone) and g_free (Joint Tier 1 + Police/Free-flow)
    cr_cong = compute_crew_reachability(g_cong, depots, buffer_s=crew_reach_buffer_s)
    cr_free = compute_crew_reachability(g_free, depots, buffer_s=crew_reach_buffer_s)
    cr_free_on_cong = compute_crew_reachability(
        g_cong.with_corridors(g_free.corridor_of_edge, g_free.corridors),
        depots,
        buffer_s=crew_reach_buffer_s,
    )
    if crew_reachability_filter:
        adm_cong = {c for c, info in cr_cong.items() if info["reachable_with_buffer"]}
        adm_free = {c for c, info in cr_free.items() if info["reachable_with_buffer"]}
        adm_free_on_cong = {c for c, info in cr_free_on_cong.items() if info["reachable_with_buffer"]}
    else:
        adm_cong = set(g_cong.corridors.keys())
        adm_free = set(g_free.corridors.keys())
        adm_free_on_cong = set(g_free.corridors.keys())
    all_corrs_free = set(g_free.corridors.keys())

    # Optional concrete Police priority-lane restored graph (all admissible Police corridors -> 1.2 * D_free)
    edge_to_pid: dict[int, int] = {}
    g_pol_all: DynamicGraph | None = None
    hg_pol: BlockingCorridorHypergraph | None = None
    adm_pol: set[int] = set()
    if police_corridors:
        adm_pids = sorted(pid for pid, p in police_corridors.items() if p.admissible)
        for pid in adm_pids:
            for e in police_corridors[pid].edges:
                edge_to_pid[e] = pid
        if adm_pids:
            g_pol_base = apply_police_contraflow(g_cong, d_free_arr, police_corridors, adm_pids)
            g_pol_all = g_pol_base.with_corridors(g_free.corridor_of_edge, g_free.corridors)
            hg_pol = solve_p3_parametric(g_pol_all, task, k=k_max)
            cr_pol = compute_crew_reachability(g_pol_all, depots, buffer_s=crew_reach_buffer_s)
            adm_pol = (
                {c for c, info in cr_pol.items() if info["reachable_with_buffer"]}
                if crew_reachability_filter
                else set(g_pol_all.corridors.keys())
            )

    # Optional EscapeOracles for PNR cap enforcement
    oracle_cong = EscapeOracle(g_cong, set(task.shelters)) if max_pnr_exposure_s is not None else None
    oracle_free = EscapeOracle(g_free, set(task.shelters)) if max_pnr_exposure_s is not None else None
    oracle_pol = EscapeOracle(g_pol_all, set(task.shelters)) if (max_pnr_exposure_s is not None and g_pol_all is not None) else None

    villages_out: dict[int, VillageDiagnosis] = {}
    threatened: list[int] = []
    active_threatened: list[int] = []
    counts_all = {c: 0 for c in ALL_CAUSES}
    counts_act = {c: 0 for c in ALL_CAUSES}
    unhold_subs: dict[str, int] = {}
    joint_pol_sets: set[tuple[int, ...]] = set()

    for v in task.villages:
        name = vnames.get(v, f"v{v}")
        burning_t0 = contains_iv(g_cong.VBlock[v], 0)
        has_vblock = bool(g_cong.VBlock[v])
        lb_clear = rt_clear[v][-1][1] if rt_clear[v] else None
        lb_free = rt_free[v][-1][1] if rt_free[v] else None
        lb_cong = rt_cong[v][-1][1] if rt_cong[v] else None

        feas_clear = lb_clear is not None
        feas_free = lb_free is not None
        feas_cong = lb_cong is not None
        is_threat = (
            burning_t0
            or has_vblock
            or (not feas_cong)
            or (not feas_free)
            or (lb_clear is not None and lb_cong is not None and lb_cong < lb_clear)
        )

        # ---- Exact 5-Class Mutually Exclusive Classifier ----
        witness_holds: dict[int, int] = {}
        witness_pids: list[int] = []
        cong_delay: int | None = None
        unlocked_12x: bool | None = None
        pnr_exp: int | None = None

        if burning_t0:
            cause = CAUSE_UNHOLDABLE_CUTOFF
            sub_reason = "ALREADY_BURNING_AT_T0"
        elif not feas_clear:
            cause = CAUSE_UNHOLDABLE_CUTOFF
            sub_reason = "DISCONNECTED_ON_CLEAR_GRAPH"
        elif feas_cong:
            if max_pnr_exposure_s is not None:
                pnr_exp = _check_pnr_exposure(g_cong, g_cong, task, v, oracle_base=oracle_cong)
                if pnr_exp is None or pnr_exp > max_pnr_exposure_s:
                    cause = CAUSE_UNHOLDABLE_CUTOFF
                    sub_reason = "EXCEEDS_PNR_SAFETY_CAP"
                else:
                    cause = OPEN_TIER0
                    sub_reason = "BASELINE_FEASIBLE"
            else:
                cause = OPEN_TIER0
                sub_reason = "BASELINE_FEASIBLE"
        elif feas_free:
            wit_f = reconstruct_round_trip_witness(g_free, task, v, prefer_latest_vdep=False)
            cong_delay = _route_congestion_delay_s(wit_f, g_cong, g_free)
            witness_pids = _witness_police_corridors_for_route(wit_f, edge_to_pid)
            if g_pol_all is not None:
                rt_p_v = eval_round_trip_all_villages(
                    g_pol_all,
                    RoundTripTask(task.depot, [v], task.tau_load, task.depot_ready_t, task.shelters),
                )[v]
                unlocked_12x = bool(rt_p_v)
            if max_pnr_exposure_s is not None:
                pnr_exp = _check_pnr_exposure(g_free, g_free, task, v, oracle_base=oracle_free)
                if pnr_exp is None or pnr_exp > max_pnr_exposure_s:
                    cause = CAUSE_UNHOLDABLE_CUTOFF
                    sub_reason = "EXCEEDS_PNR_SAFETY_CAP"
                else:
                    cause = CAUSE_CONGESTION_ONLY
                    sub_reason = "ARTERIAL_CONGESTION_EXCEEDS_LEAVE_BY"
            else:
                cause = CAUSE_CONGESTION_ONLY
                sub_reason = "ARTERIAL_CONGESTION_EXCEEDS_LEAVE_BY"
        else:
            # Infeasible under BOTH g_cong AND g_free -> check Tier 1 alone on g_cong first
            hold_c = _find_minimal_hold_unlock(v, hg_c, adm_cong, k_max=k_max, max_hold_s=max_hold_s)
            pnr_ok_c = True
            if hold_c is not None and max_pnr_exposure_s is not None:
                pnr_exp = _check_pnr_exposure(g_cong, g_cong.apply_defense(hold_c), task, v, oracle_base=oracle_cong)
                pnr_ok_c = (pnr_exp is not None and pnr_exp <= max_pnr_exposure_s)

            if hold_c is not None and pnr_ok_c:
                cause = CAUSE_FIRE_HOLDABLE
                sub_reason = "UNLOCKABLE_BY_FOREST_HOLD_ON_CONGESTED_GRAPH"
                witness_holds = hold_c
            else:
                # Tier 1 alone failed (or violated PNR on g_cong) AND Tier 2 alone failed (not feas_free).
                # Check Joint Tier 1 + Tier 2 (Police priority-lane / free-flow + <= k_max Forest holds)
                hold_p = (
                    _find_minimal_hold_unlock(v, hg_pol, adm_pol, k_max=k_max, max_hold_s=max_hold_s)
                    if hg_pol is not None
                    else None
                )
                hold_f = _find_minimal_hold_unlock(v, hg_f, adm_free, k_max=k_max, max_hold_s=max_hold_s)

                chosen_hold = hold_p if hold_p is not None else hold_f
                chosen_g = g_pol_all if hold_p is not None else g_free
                chosen_oracle = oracle_pol if hold_p is not None else oracle_free
                unlocked_12x = (hold_p is not None) if hg_pol is not None else None

                if chosen_hold is not None:
                    pnr_ok_j = True
                    if max_pnr_exposure_s is not None:
                        pnr_exp = _check_pnr_exposure(
                            chosen_g, chosen_g.apply_defense(chosen_hold), task, v, oracle_base=chosen_oracle
                        )
                        pnr_ok_j = (pnr_exp is not None and pnr_exp <= max_pnr_exposure_s)
                    if pnr_ok_j:
                        cause = CAUSE_JOINT_FIRE_AND_CONGESTION
                        witness_holds = chosen_hold
                        wit_j = reconstruct_round_trip_witness(
                            chosen_g.apply_defense(chosen_hold), task, v, prefer_latest_vdep=False
                        )
                        cong_delay = _route_congestion_delay_s(wit_j, g_cong, g_free)
                        van_pids = _witness_police_corridors_for_route(wit_j, edge_to_pid)
                        crew_pids = _witness_police_corridors_for_crew(
                            chosen_g, depots, list(chosen_hold.keys()), edge_to_pid
                        )
                        witness_pids = sorted(set(van_pids) | set(crew_pids))
                        if witness_pids:
                            joint_pol_sets.add(tuple(witness_pids[:2]))
                        # Distinguish whether congestion broke van speed, crew reachability, or both
                        crew_was_blocked = any(c not in adm_free_on_cong for c in chosen_hold)
                        van_hold_unfiltered = _find_minimal_hold_unlock(
                            v, hg_c, set(g_cong.corridors.keys()), k_max=k_max, max_hold_s=max_hold_s
                        )
                        van_was_blocked = (van_hold_unfiltered is None)
                        if crew_was_blocked and van_was_blocked:
                            sub_reason = "JOINT_CREW_AND_VAN_SPEED"
                        elif crew_was_blocked:
                            sub_reason = "JOINT_CREW_REACH_AND_FIRE_HOLD"
                        else:
                            sub_reason = "JOINT_VAN_SPEED_AND_FIRE_HOLD"
                    else:
                        cause = CAUSE_UNHOLDABLE_CUTOFF
                        sub_reason = "EXCEEDS_PNR_SAFETY_CAP"
                else:
                    cause = CAUSE_UNHOLDABLE_CUTOFF
                    if hold_c is not None and not pnr_ok_c:
                        sub_reason = "EXCEEDS_PNR_SAFETY_CAP"
                    else:
                        # Check if lifting crew reachability unlocks v on g_free
                        hold_prepos = _find_minimal_hold_unlock(
                            v, hg_f, all_corrs_free, k_max=k_max, max_hold_s=max_hold_s
                        )
                        if hold_prepos is not None:
                            sub_reason = "CREW_UNREACHABLE_BEFORE_FIRE"
                        else:
                            # Check if village itself burns before fastest unblocked arrival + loading
                            vb_v = g_cong.VBlock[v][0][0] if g_cong.VBlock[v] else None
                            ear_clear = rt_clear[v][0][0] if rt_clear[v] else None
                            if vb_v is not None and ear_clear is not None and ear_clear >= vb_v:
                                sub_reason = "VILLAGE_BURNS_BEFORE_VAN_LOADING"
                            else:
                                sub_reason = "EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET"

        diag = VillageDiagnosis(
            village=v,
            village_name=name,
            cause=cause,
            escalation_tier=ESCALATION_TIER_BY_CAUSE[cause],
            sub_reason=sub_reason,
            is_threatened=is_threat,
            already_burning_t0=burning_t0,
            feasible_clear=feas_clear,
            feasible_free=feas_free,
            feasible_cong=feas_cong,
            leave_by_clear_s=lb_clear,
            leave_by_free_s=lb_free,
            leave_by_cong_s=lb_cong,
            congestion_delay_s=cong_delay,
            witness_forest_holds_s=witness_holds,
            witness_police_corridors=witness_pids,
            unlocked_at_police_12x=unlocked_12x,
            pnr_entrapment_exposure_s=pnr_exp,
        )
        villages_out[v] = diag
        if is_threat:
            threatened.append(v)
            counts_all[cause] += 1
            if not burning_t0:
                active_threatened.append(v)
                counts_act[cause] += 1
            if cause == CAUSE_UNHOLDABLE_CUTOFF:
                unhold_subs[sub_reason] = unhold_subs.get(sub_reason, 0) + 1

    return DiagnosisReport(
        villages=villages_out,
        threatened_villages=threatened,
        active_threatened_villages=active_threatened,
        counts_all_threatened=counts_all,
        counts_active_threatened=counts_act,
        unholdable_sub_reasons=unhold_subs,
        joint_police_corridor_sets=sorted(joint_pol_sets),
        wall_s=round(time.perf_counter() - t0, 4),
    )


def diagnose_snapshot(
    snap_free: RealSnapshot,
    *,
    stress_level: str = "severe",
    k_max: int = 2,
    max_hold_s: int = 3600,
    crew_reachability_filter: bool = True,
    max_pnr_exposure_s: int | None = None,
    police_corridor_length_m: float = DEFAULT_POLICE_CORRIDOR_LENGTH_M,
) -> tuple[DiagnosisReport, dict]:
    """Convenience wrapper diagnosing a real-event snapshot under civilian congestion `stress_level`."""
    snap_cong, cong_res = build_snapshot_congestion(snap_free, stress_level=stress_level)
    g_free = snap_free.graph
    g_cong = snap_cong.graph
    g_clear = build_clear_graph(g_free)

    prot = set(snap_free.task.villages) | set(snap_free.task.shelters) | set(snap_free.staging_depots)
    crew_tn_f = compute_crew_node_arrivals(g_free, snap_free.staging_depots)
    gc_free, _ = build_corridors_g3_reach_aware(g_free, 1000.0, crew_tn_f, CREW_REACH_BUFFER_S, prot)
    crew_tn_c = compute_crew_node_arrivals(g_cong, snap_cong.staging_depots)
    gc_cong, _ = build_corridors_g3_reach_aware(g_cong, 1000.0, crew_tn_c, CREW_REACH_BUFFER_S, prot)

    pol_corrs = build_police_corridors(
        g_cong, cong_res.D_free, cong_res.edge_loads, snap_cong.staging_depots,
        length_budget_m=police_corridor_length_m, g_approach=g_free,
    )
    vnames = {v: vm.name for v, vm in snap_free.village_meta.items()}
    report = diagnose_villages(
        gc_cong,
        gc_free,
        g_clear,
        snap_free.task,
        staging_depots=snap_free.staging_depots,
        k_max=k_max,
        max_hold_s=max_hold_s,
        crew_reachability_filter=crew_reachability_filter,
        police_corridors=pol_corrs,
        D_free=cong_res.D_free,
        max_pnr_exposure_s=max_pnr_exposure_s,
        village_names=vnames,
    )
    aux = {
        "snap_cong": snap_cong,
        "congestion_result": cong_res,
        "gc_free": gc_free,
        "gc_cong": gc_cong,
        "g_clear": g_clear,
        "police_corridors": pol_corrs,
    }
    return report, aux
