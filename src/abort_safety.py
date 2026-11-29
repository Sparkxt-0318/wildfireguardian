"""Part 3: Abort-Safe / Point-of-No-Return (PNR) Certification & Rolling-Horizon Surprise-Reality Simulator.

Provides:
1. `EscapeOracle`: exact backward shelter-escape leave-by bounds and earliest-arrival
   escape witness reconstruction on any dynamic road graph (unheld baseline `g_base`,
   accelerated fire graphs `g_15x` / `g_20x`, or conservative safety envelope `g_env`).
2. `analyze_trip_abort_safety`: computes exact Point-of-No-Return (PNR) timestamps
   (`pnr_abort_hold_s`, `pnr_accel_1_5x_s`, `pnr_accel_2_0x_s`), exact abort phase
   (`full_abort_safe`, `loading`, `outbound`, `immediate_exposure`), certified unheld
   abort-escape witness legs, and `entrapment_exposure_s`.
3. `make_abort_trip_filter`: pluggable dispatcher filter enforcing `entrapment_exposure_s <= max_exposure_s`
   inside `solve_exact_fleet_milp` and `_complete_continuous_tail`.
4. `build_conservative_escape_graph`: constructs the unified conservative escape envelope
   `g_env` whose blocking onsets lower-bound 1.5x/2.0x acceleration, hold collapse, and
   20-minute early surprise road blockages simultaneously (mathematical zero-entrapment invariant).
5. Post-shock true-world graph builders (`S1a: 1.5x @ 30m`, `S1b: 2.0x @ 30m`,
   `S2: hold collapse @ eb + 50% Delta_t*`, `S3: unpredicted near-front blockage 20m early`)
   and exact physical Rolling-Horizon Surprise-Reality Simulator comparing live policies:
   - `O1_static_nominal`: static nominal plan without replanning or abort gating.
   - `O2_reactive_replan`: nominal pre-shock dispatch + reactive P3/MILP replanning at `t_shock`.
   - `O3_proactive_robust_pnr`: Green 2.0x-safe hub pre-staging + robust corridor holds +
     PNR abort-safe dispatch gating + online P3/MILP recourse at `t_shock` (0 entrapments).
"""
from __future__ import annotations

import heapq
import math
import time
from dataclasses import dataclass, replace
from typing import Callable

from .corridors import build_corridors_g3_reach_aware
from .data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from .fleet import (
    CREW_REACH_BUFFER_S,
    CertifiedTrip,
    FleetConfig,
    FleetContext,
    compute_crew_reachability,
    select_synergy,
)
from .fleet_milp import _verify_trips_valid_on_graph
from .model import INF_TIME, CorridorInfo, DynamicGraph, RoundTripTask
from .robust_envelope import (
    attach_fixed_corridor_partition,
    build_robust_envelope_packet,
    compute_crew_node_arrivals,
    scale_snapshot_fire_speed,
)
from .solvers import _baseline_backward_permanent, solve_p3_parametric


# ---------------------------------------------------------------------------
# 1. Exact Shelter-Escape Oracle on Any Permanent DynamicGraph
# ---------------------------------------------------------------------------

class EscapeOracle:
    """Exact backward shelter-escape oracle on a dynamic graph `g`."""

    def __init__(self, g: DynamicGraph, shelters: set[int]) -> None:
        self.g = g
        self.shelters = set(shelters)
        self.H = g.H
        self.B_arr = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(g.n_edges)]
        self.V_arr = [g.VBlock[u][0][0] if g.VBlock[u] else INF_TIME for u in range(g.n_nodes)]
        self.best_g = _baseline_backward_permanent(g, self.shelters)
        # Precompute direct shelter acceptance upper bound for nodes already in `shelters`
        self._direct_sh_hi: dict[int, int] = {}
        for s in self.shelters:
            hi = -1
            if g.AN.get(s):
                hi = max(hi, g.AN[s][-1][1])
            for inc_e in g.inc[s]:
                if g.A[inc_e]:
                    hi = max(hi, g.A[inc_e][-1][1])
            if hi >= 0 and self.V_arr[s] < INF_TIME:
                hi = min(hi, self.V_arr[s] - 1)
            self._direct_sh_hi[s] = hi

    def direct_shelter_hi(self, u: int) -> int:
        return self._direct_sh_hi.get(u, -1)

    def escape_leave_by(self, u: int, last_edge: int | None = None) -> int:
        """Return exact latest timestamp `t >= 0` at which a vehicle at `(u, last_edge)`
        can reach a task shelter on `self.g`, or `-1` if no escape exists."""
        g = self.g
        vb = self.V_arr[u]
        if vb <= 0:
            return -1
        best = self.direct_shelter_hi(u)
        for j in g.out[u]:
            if last_edge is not None and (last_edge, j) in g.forbidden:
                continue
            bg = self.best_g[j]
            if bg < 0:
                continue
            cand = min(bg - g.D[j], self.B_arr[j] - 1)
            if cand > best:
                best = cand
        if best < 0:
            return -1
        if vb < INF_TIME:
            best = min(best, vb - 1)
        return best if best >= 0 else -1

    def can_escape_at(self, u: int, t: int, last_edge: int | None = None) -> bool:
        if t < 0 or t > self.H:
            return False
        return t <= self.escape_leave_by(u, last_edge=last_edge)

    def reconstruct_escape_legs(
        self,
        u: int,
        start_t: int,
        last_edge: int | None = None,
    ) -> tuple[list[list], int | None, int | None]:
        """Reconstruct an exact earliest-arrival escape leg sequence `[['EDGE', e, a, b], ...]`
        from `(u, start_t, last_edge)` to a valid task shelter on `self.g`.
        Returns `(legs, shelter_node, arrive_t)` or `([], None, None)` if impossible."""
        g = self.g
        if start_t < 0 or start_t > self.H:
            return [], None, None
        if start_t >= self.V_arr[u]:
            return [], None, None
        if u in self.shelters and start_t <= self.direct_shelter_hi(u):
            return [], u, start_t
        if not self.can_escape_at(u, start_t, last_edge=last_edge):
            return [], None, None

        # Forward dynamic Dijkstra pruned tightly by `self.best_g` (exact and fast!)
        # State: (t, node, last_e) -> handles forbidden turns cleanly when present
        has_forb = bool(g.forbidden)
        if not has_forb:
            dist = [INF_TIME] * g.n_nodes
            parent: dict[int, tuple[int, int, int]] = {}
            dist[u] = start_t
            pq: list[tuple[int, int]] = [(start_t, u)]
            goal_node = None
            goal_t = None
            while pq:
                t, cur = heapq.heappop(pq)
                if t > dist[cur]:
                    continue
                if cur != u and cur in self.shelters:
                    pe = parent[cur][1]
                    if g.A[pe] and g.A[pe][0][0] <= t <= g.A[pe][-1][1]:
                        goal_node, goal_t = cur, t
                        break
                for j in g.out[cur]:
                    bg = self.best_g[j]
                    if bg < 0 or t >= self.B_arr[j]:
                        continue
                    nt = t + g.D[j]
                    if nt > bg or nt > self.H:
                        continue
                    nxt = g.head[j]
                    if nt >= self.V_arr[nxt]:
                        continue
                    if nxt in self.shelters and g.A[j] and g.A[j][0][0] <= nt <= g.A[j][-1][1]:
                        if nt < dist[nxt]:
                            dist[nxt] = nt
                            parent[nxt] = (cur, j, t)
                            heapq.heappush(pq, (nt, nxt))
                        continue
                    if nt < dist[nxt]:
                        dist[nxt] = nt
                        parent[nxt] = (cur, j, t)
                        heapq.heappush(pq, (nt, nxt))
            if goal_node is None or goal_t is None:
                return [], None, None
            legs: list[list] = []
            cur = goal_node
            while cur != u:
                prev, e, t_enter = parent[cur]
                legs.append(["EDGE", e, t_enter, t_enter + g.D[e]])
                cur = prev
            legs.reverse()
            return legs, goal_node, goal_t

        # Exact turn-aware state Dijkstra when g.forbidden is non-empty
        dist_e: dict[tuple[int, int | None], int] = {(u, last_edge): start_t}
        parent_e: dict[tuple[int, int | None], tuple[tuple[int, int | None], int, int]] = {}
        pq_e: list[tuple[int, int, int]] = [(start_t, u, -1 if last_edge is None else last_edge)]
        goal_st = None
        goal_t = None
        while pq_e:
            t, cur, le_raw = heapq.heappop(pq_e)
            le = None if le_raw == -1 else le_raw
            st = (cur, le)
            if t > dist_e.get(st, INF_TIME):
                continue
            if le is not None and cur in self.shelters and g.A[le] and g.A[le][0][0] <= t <= g.A[le][-1][1]:
                goal_st, goal_t = st, t
                break
            for j in g.out[cur]:
                if le is not None and (le, j) in g.forbidden:
                    continue
                bg = self.best_g[j]
                if bg < 0 or t >= self.B_arr[j]:
                    continue
                nt = t + g.D[j]
                if nt > bg or nt > self.H:
                    continue
                nxt = g.head[j]
                if nt >= self.V_arr[nxt]:
                    continue
                nst = (nxt, j)
                if nt < dist_e.get(nst, INF_TIME):
                    dist_e[nst] = nt
                    parent_e[nst] = (st, j, t)
                    heapq.heappush(pq_e, (nt, nxt, j))
        if goal_st is None or goal_t is None:
            return [], None, None
        legs = []
        st_cur = goal_st
        while st_cur != (u, last_edge):
            prev_st, e, t_enter = parent_e[st_cur]
            legs.append(["EDGE", e, t_enter, t_enter + g.D[e]])
            st_cur = prev_st
        legs.reverse()
        return legs, goal_st[0], goal_t


# ---------------------------------------------------------------------------
# 2. Conservative Unified Escape Envelope (Mathematical Zero-Entrapment Invariant)
# ---------------------------------------------------------------------------

def build_conservative_escape_graph(
    g_base: DynamicGraph,
    *,
    accel_alpha: float = 2.0,
    early_shift_s: int = 1200,
    t_now: int = 0,
) -> DynamicGraph:
    """Build conservative rolling escape graph `g_env(t_now)` from unheld baseline `g_base`
    where every positive blocking onset `b > t_now` is tightened to:
        b_env(t_now) = min(t_now + max(1, floor((b - t_now) / accel_alpha)), max(1, b - early_shift_s))
    while `b <= t_now` stays unchanged (`b`) and shelter acceptance intervals shrink consistently.

    Mathematical property: for EVERY post-shock world `g_true` triggered at any `t_shock >= t_now`
    by S1a (1.5x at t_shock), S1b (2.0x at t_shock), S2 (hold collapse), or
    S3 (<= early_shift_s early blockage), `B_true[e] >= B_env(t_now)[e]` and
    `V_true[u] >= V_env(t_now)[u]` everywhere, so any state abort-escapable on `g_env(t_now)`
    is guaranteed escapable on `g_true`.
    """
    H = g_base.H

    def _tighten_ivs(ivs: list[tuple[int, int]]) -> list[tuple[int, int]]:
        if not ivs:
            return []
        out = []
        for a, b in ivs:
            if a <= t_now:
                a_new = a
            else:
                a_acc = t_now + max(1, int(math.floor((a - t_now) / accel_alpha)))
                a_shf = max(1, a - early_shift_s)
                a_new = min(a_acc, a_shf)
            if b >= H:
                b_new = H
            elif b <= t_now:
                b_new = b
            else:
                b_acc = t_now + max(1, int(math.floor((b - t_now) / accel_alpha)))
                b_shf = max(1, b - early_shift_s)
                b_new = max(a_new, min(b_acc, b_shf))
            out.append((a_new, b_new))
        return out

    new_B = [_tighten_ivs(g_base.B[e]) for e in range(g_base.n_edges)]
    new_V = [_tighten_ivs(g_base.VBlock[u]) for u in range(g_base.n_nodes)]
    new_W = [_tighten_ivs(g_base.W[u]) for u in range(g_base.n_nodes)]
    new_A: list[list[tuple[int, int]]] = []
    for e in range(g_base.n_edges):
        if not g_base.A[e]:
            new_A.append([])
            continue
        hd = g_base.head[e]
        lo0, hi0 = g_base.A[e][0]
        if new_V[hd]:
            hi_new = min(hi0, new_V[hd][0][0] - DWELL_SHELTER_S)
        else:
            hi_new = hi0
        new_A.append([(lo0, hi_new)] if hi_new >= lo0 else [])
    new_AN: dict[int, list[tuple[int, int]]] = {}
    for u, ivs in g_base.AN.items():
        if not ivs:
            continue
        lo0, hi0 = ivs[0]
        hi_new = min(hi0, new_V[u][0][0] - DWELL_SHELTER_S) if new_V[u] else hi0
        if hi_new >= lo0:
            new_AN[u] = [(lo0, hi_new)]

    return DynamicGraph(
        H=H,
        n_nodes=g_base.n_nodes,
        tail=list(g_base.tail),
        head=list(g_base.head),
        D=list(g_base.D),
        waitable=list(g_base.waitable),
        forbidden=set(g_base.forbidden),
        B=new_B,
        W=new_W,
        VBlock=new_V,
        A=new_A,
        AN=new_AN,
        length_m=list(g_base.length_m),
        corridor_of_edge=list(g_base.corridor_of_edge),
        corridors=dict(g_base.corridors),
        edge_names=list(g_base.edge_names),
        node_xy=list(g_base.node_xy),
        reverse_edge=list(g_base.reverse_edge),
    )


# ---------------------------------------------------------------------------
# 3. Exact Per-Trip Point-of-No-Return (PNR) & Abort-Safety Analysis
# ---------------------------------------------------------------------------

def _extract_trajectory_from_trip_or_witness(
    g_def: DynamicGraph,
    trip_or_witness: CertifiedTrip | dict,
) -> dict:
    """Normalize either a `CertifiedTrip` or a certificate `witness_round_trip` dict into
    explicit outbound checkpoints, loading interval, and inbound checkpoints."""
    if isinstance(trip_or_witness, CertifiedTrip):
        start_node = int(trip_or_witness.start_node)
        depart_t = int(trip_or_witness.depart_t)
        village = int(trip_or_witness.village)
        arrive_village_t = int(trip_or_witness.arrive_village_t)
        load_end_t = int(trip_or_witness.load_end_t)
        depart_village_t = int(trip_or_witness.depart_village_t)
        shelter = int(trip_or_witness.shelter)
        arrive_shelter_t = int(trip_or_witness.arrive_shelter_t)

        # Outbound checkpoints: list of (node, t, last_edge)
        out_ckpts: list[tuple[int, int, int | None]] = [(start_node, depart_t, None)]
        for e, t_enter in trip_or_witness.outbound_edges:
            out_ckpts.append((g_def.head[e], int(t_enter) + g_def.D[e], int(e)))
        in_edges = [(int(e), int(t_enter)) for e, t_enter in trip_or_witness.inbound_edges]
    else:
        w = trip_or_witness
        depart_t = int(w["depot_depart_t"])
        arrive_village_t = int(w["village_arrive_t"])
        load_end_t = int(w["load_end_t"])
        depart_village_t = int(w["village_depart_t"])
        shelter = int(w["shelter_node"])
        arrive_shelter_t = int(w["shelter_arrive_t"])
        out_legs = w["outbound_legs"]
        if out_legs:
            first_leg = out_legs[0]
            start_node = g_def.tail[int(first_leg[1])] if first_leg[0] == "EDGE" else int(first_leg[1])
        else:
            start_node = int(w.get("depot_node", w.get("village_node", 0)))
        out_ckpts = [(start_node, depart_t, None)]
        last_e: int | None = None
        for leg in out_legs:
            kind, x, a, b = leg[0], int(leg[1]), int(leg[2]), int(leg[3])
            if kind == "EDGE":
                last_e = x
                out_ckpts.append((g_def.head[x], b, last_e))
            elif kind == "WAIT":
                out_ckpts.append((x, b, last_e))
        village = out_ckpts[-1][0]
        in_edges = [
            (int(leg[1]), int(leg[2]))
            for leg in w["inbound_legs"]
            if leg[0] == "EDGE"
        ]

    return {
        "start_node": start_node,
        "depart_t": depart_t,
        "village": village,
        "arrive_village_t": arrive_village_t,
        "load_end_t": load_end_t,
        "depart_village_t": depart_village_t,
        "shelter": shelter,
        "arrive_shelter_t": arrive_shelter_t,
        "out_ckpts": out_ckpts,
        "in_edges": in_edges,
    }


def _compute_pnr_against_oracle(traj: dict, oracle: EscapeOracle) -> dict:
    """Compute exact PNR timestamp, phase, node, escape witness, and entrapment exposure
    along a trip's `[depart_t, load_end_t]` trajectory against `oracle`."""
    out_ckpts: list[tuple[int, int, int | None]] = traj["out_ckpts"]
    village: int = traj["village"]
    depart_t: int = traj["depart_t"]
    arrive_village_t: int = traj["arrive_village_t"]
    load_end_t: int = traj["load_end_t"]
    m = len(out_ckpts) - 1  # number of outbound steps; out_ckpts[m] is arrival at village

    # Check checkpoint 0 (depot departure)
    u0, t0, le0 = out_ckpts[0]
    if not oracle.can_escape_at(u0, t0, last_edge=le0):
        return {
            "pnr_s": None,
            "pnr_phase": "immediate_exposure",
            "pnr_node": u0,
            "pnr_checkpoint_idx": None,
            "pnr_last_edge": None,
            "abort_witness_legs": [],
            "abort_shelter_node": None,
            "abort_shelter_arrive_t": None,
            "entrapment_exposure_s": max(0, load_end_t - depart_t),
        }

    # Walk outbound checkpoints k = 1 .. m-1 (intermediate junctions) and k = m (arrival at village, parked: last_edge=None)
    for k in range(1, m + 1):
        uk, tk, lek = out_ckpts[k]
        # At arrival at village (k == m), vehicle stops to load so turn restriction clears (last_edge=None)
        check_le = None if k == m else lek
        if not oracle.can_escape_at(uk, tk, last_edge=check_le):
            # Exact PNR is checkpoint k - 1!
            up, tp, lep = out_ckpts[k - 1]
            legs, sh_node, sh_arr = oracle.reconstruct_escape_legs(up, tp, last_edge=lep)
            return {
                "pnr_s": tp,
                "pnr_phase": "outbound",
                "pnr_node": up,
                "pnr_checkpoint_idx": k - 1,
                "pnr_last_edge": lep,
                "abort_witness_legs": legs,
                "abort_shelter_node": sh_node,
                "abort_shelter_arrive_t": sh_arr,
                "entrapment_exposure_s": max(0, load_end_t - tp),
            }

    # Every outbound checkpoint 0..m (including arriving at village at arrive_village_t) is escapable!
    lb_v = oracle.escape_leave_by(village, last_edge=None)
    if lb_v >= load_end_t:
        legs, sh_node, sh_arr = oracle.reconstruct_escape_legs(village, load_end_t, last_edge=None)
        return {
            "pnr_s": load_end_t,
            "pnr_phase": "full_abort_safe",
            "pnr_node": village,
            "pnr_checkpoint_idx": m,
            "pnr_last_edge": None,
            "abort_witness_legs": legs,
            "abort_shelter_node": sh_node,
            "abort_shelter_arrive_t": sh_arr,
            "entrapment_exposure_s": 0,
        }

    # PNR falls strictly inside loading dwell: arrive_village_t <= lb_v < load_end_t
    pnr_t = max(arrive_village_t, lb_v)
    legs, sh_node, sh_arr = oracle.reconstruct_escape_legs(village, pnr_t, last_edge=None)
    return {
        "pnr_s": pnr_t,
        "pnr_phase": "loading",
        "pnr_node": village,
        "pnr_checkpoint_idx": m,
        "pnr_last_edge": None,
        "abort_witness_legs": legs,
        "abort_shelter_node": sh_node,
        "abort_shelter_arrive_t": sh_arr,
        "entrapment_exposure_s": max(0, load_end_t - pnr_t),
    }


def analyze_trip_abort_safety(
    g_base: DynamicGraph,
    g_def: DynamicGraph,
    trip_or_witness: CertifiedTrip | dict,
    shelters: set[int] | list[int],
    *,
    oracle_base: EscapeOracle | None = None,
    oracle_15x: EscapeOracle | None = None,
    oracle_20x: EscapeOracle | None = None,
    g_15x: DynamicGraph | None = None,
    g_20x: DynamicGraph | None = None,
) -> dict:
    """Compute complete exact Point-of-No-Return (PNR) and abort-safety certification block
    for a round-trip dispatch on `g_def` against unheld baseline `g_base` (and optionally
    1.5x and 2.0x accelerated unheld fire graphs)."""
    sh_set = set(shelters)
    ob = oracle_base if oracle_base is not None else EscapeOracle(g_base, sh_set)
    traj = _extract_trajectory_from_trip_or_witness(g_def, trip_or_witness)

    res_base = _compute_pnr_against_oracle(traj, ob)

    # Check whether planned inbound route itself stays unblocked on unheld g_base
    in_safe = True
    for e, t_enter in traj["in_edges"]:
        if t_enter >= ob.B_arr[e]:
            in_safe = False
            break

    out = {
        "pnr_abort_hold_s": res_base["pnr_s"],
        "pnr_phase": res_base["pnr_phase"],
        "pnr_node": res_base["pnr_node"],
        "pnr_checkpoint_idx": res_base["pnr_checkpoint_idx"],
        "pnr_last_edge": res_base["pnr_last_edge"],
        "abort_witness_legs": res_base["abort_witness_legs"],
        "abort_shelter_node": res_base["abort_shelter_node"],
        "abort_shelter_arrive_t": res_base["abort_shelter_arrive_t"],
        "entrapment_exposure_s": res_base["entrapment_exposure_s"],
        "inbound_unheld_safe": in_safe,
        "trip_depart_t": traj["depart_t"],
        "trip_arrive_village_t": traj["arrive_village_t"],
        "trip_load_end_t": traj["load_end_t"],
        "pnr_margin_after_arrival_s": (
            res_base["pnr_s"] - traj["arrive_village_t"]
            if res_base["pnr_s"] is not None
            else None
        ),
    }

    o15 = oracle_15x if oracle_15x is not None else (EscapeOracle(g_15x, sh_set) if g_15x is not None else None)
    if o15 is not None:
        r15 = _compute_pnr_against_oracle(traj, o15)
        out["pnr_accel_1_5x_s"] = r15["pnr_s"]
        out["pnr_phase_1_5x"] = r15["pnr_phase"]
        out["entrapment_exposure_1_5x_s"] = r15["entrapment_exposure_s"]
    else:
        out["pnr_accel_1_5x_s"] = None
        out["pnr_phase_1_5x"] = None
        out["entrapment_exposure_1_5x_s"] = None

    o20 = oracle_20x if oracle_20x is not None else (EscapeOracle(g_20x, sh_set) if g_20x is not None else None)
    if o20 is not None:
        r20 = _compute_pnr_against_oracle(traj, o20)
        out["pnr_accel_2_0x_s"] = r20["pnr_s"]
        out["pnr_phase_2_0x"] = r20["pnr_phase"]
        out["entrapment_exposure_2_0x_s"] = r20["entrapment_exposure_s"]
    else:
        out["pnr_accel_2_0x_s"] = None
        out["pnr_phase_2_0x"] = None
        out["entrapment_exposure_2_0x_s"] = None

    return out


# ---------------------------------------------------------------------------
# 4. Pluggable Abort-Safe Trip Filter for Exact MILP Dispatcher
# ---------------------------------------------------------------------------

def make_abort_trip_filter(
    g_escape: DynamicGraph,
    shelters: set[int] | list[int],
    villages: list[int],
    *,
    max_entrapment_exposure_s: int = 0,
    require_inbound_escapable: bool = False,
) -> tuple[Callable, dict[int, int]]:
    """Build `(abort_trip_ok_fn, village_escape_lb)` for `solve_exact_fleet_milp`.

    - `village_escape_lb[v] = oracle.escape_leave_by(v) + max_entrapment_exposure_s`
      tightens the MILP's per-village leave-by bound upfront (so infeasible exposed trips
      are pruned BEFORE HiGHS solves!).
    - `abort_trip_ok_fn(cur, tc, out_e, v, ta, load_end, s, in_e, sh_arr)` verifies the
      exact outbound checkpoints (and optionally inbound checkpoints) against `oracle`.
    """
    sh_set = set(shelters)
    oracle = EscapeOracle(g_escape, sh_set)
    v_esc_lb: dict[int, int] = {}
    for v in villages:
        lb_v = oracle.escape_leave_by(v, last_edge=None)
        if lb_v < 0:
            # If village has zero escape on g_escape, trip is only possible if max_entrapment_exposure_s > 0
            # and an earlier outbound checkpoint has exposure <= max_entrapment_exposure_s.
            v_esc_lb[v] = -1 if max_entrapment_exposure_s <= 0 else g_escape.H
        else:
            v_esc_lb[v] = min(g_escape.H, lb_v + max_entrapment_exposure_s)

    def _abort_ok(
        cur: int,
        tc: int,
        out_edges: list[tuple[int, int]],
        v: int,
        ta: int,
        load_end: int,
        s: int,
        in_edges: list[tuple[int, int]],
        sh_arr: int,
    ) -> bool:
        out_ckpts: list[tuple[int, int, int | None]] = [(cur, tc, None)]
        for e, t_enter in out_edges:
            out_ckpts.append((g_escape.head[e], int(t_enter) + g_escape.D[e], int(e)))
        traj = {
            "start_node": cur,
            "depart_t": tc,
            "village": v,
            "arrive_village_t": ta,
            "load_end_t": load_end,
            "depart_village_t": load_end,
            "shelter": s,
            "arrive_shelter_t": sh_arr,
            "out_ckpts": out_ckpts,
            "in_edges": in_edges,
        }
        pnr = _compute_pnr_against_oracle(traj, oracle)
        if pnr["entrapment_exposure_s"] > max_entrapment_exposure_s:
            return False
        if require_inbound_escapable:
            # Also require every inbound checkpoint (node reached after each inbound edge) to be
            # escapable on g_escape so a mid-inbound shock NEVER strands the van either!
            last_in: int | None = None
            for e, t_enter in in_edges:
                nxt = g_escape.head[e]
                t_arr = int(t_enter) + g_escape.D[e]
                if not oracle.can_escape_at(nxt, t_arr, last_edge=int(e)):
                    return False
                last_in = int(e)
        return True

    return _abort_ok, v_esc_lb


# ---------------------------------------------------------------------------
# 5. Post-Shock True-World Graph Builders (S1a, S1b, S2, S3)
# ---------------------------------------------------------------------------

def _post_shock_scale_ivs(ivs: list[tuple[int, int]], t_shock: int, alpha: float, H: int) -> list[tuple[int, int]]:
    if not ivs or alpha <= 1.0:
        return list(ivs)
    out = []
    for a, b in ivs:
        if a <= t_shock:
            a_new = a
        else:
            a_new = t_shock + max(1, int(math.floor((a - t_shock) / alpha)))
        if b >= H:
            b_new = H
        elif b <= t_shock:
            b_new = b
        else:
            b_new = max(a_new, t_shock + max(1, int(math.floor((b - t_shock) / alpha))))
        out.append((a_new, b_new))
    return out


def build_post_shock_accel_graph(
    g_base: DynamicGraph,
    deployed_holds: dict[int, int],
    crew_reach: dict[int, dict],
    *,
    t_shock: int = 1800,
    alpha: float = 1.5,
) -> tuple[DynamicGraph, dict]:
    """S1a/S1b: Mid-fire acceleration to `alpha`x starting at `t_shock`.
    Prior to `t_shock`, world matches nominal exactly; after `t_shock`, remaining fire arrival
    intervals compress by `1/alpha`. Deployed holds survive only if crew still meets the
    15-min safety buffer against the accelerated fire arrival."""
    H = g_base.H
    new_B = [_post_shock_scale_ivs(g_base.B[e], t_shock, alpha, H) for e in range(g_base.n_edges)]
    new_V = [_post_shock_scale_ivs(g_base.VBlock[u], t_shock, alpha, H) for u in range(g_base.n_nodes)]
    new_W = [_post_shock_scale_ivs(g_base.W[u], t_shock, alpha, H) for u in range(g_base.n_nodes)]
    new_A: list[list[tuple[int, int]]] = []
    for e in range(g_base.n_edges):
        if not g_base.A[e]:
            new_A.append([])
            continue
        hd = g_base.head[e]
        lo0, hi0 = g_base.A[e][0]
        hi_new = min(hi0, new_V[hd][0][0] - DWELL_SHELTER_S) if new_V[hd] else hi0
        new_A.append([(lo0, hi_new)] if hi_new >= lo0 else [])
    new_AN = {}
    for u, ivs in g_base.AN.items():
        if not ivs:
            continue
        lo0, hi0 = ivs[0]
        hi_new = min(hi0, new_V[u][0][0] - DWELL_SHELTER_S) if new_V[u] else hi0
        if hi_new >= lo0:
            new_AN[u] = [(lo0, hi_new)]

    g_acc = DynamicGraph(
        H=H, n_nodes=g_base.n_nodes, tail=list(g_base.tail), head=list(g_base.head),
        D=list(g_base.D), waitable=list(g_base.waitable), forbidden=set(g_base.forbidden),
        B=new_B, W=new_W, VBlock=new_V, A=new_A, AN=new_AN,
        length_m=list(g_base.length_m), corridor_of_edge=list(g_base.corridor_of_edge),
        corridors=dict(g_base.corridors), edge_names=list(g_base.edge_names),
        node_xy=list(g_base.node_xy), reverse_edge=list(g_base.reverse_edge),
    )

    surviving_holds: dict[int, int] = {}
    failed_holds: list[int] = []
    for cid, delta in deployed_holds.items():
        if delta <= 0 or cid not in g_base.corridors:
            continue
        eb_new = min((g_acc.B[e][0][0] for e in g_base.corridors[cid].edges if g_acc.B[e]), default=INF_TIME)
        ct = crew_reach.get(cid, {}).get("crew_travel_s")
        if ct is not None and eb_new < INF_TIME and (ct + CREW_REACH_BUFFER_S <= eb_new):
            surviving_holds[cid] = delta
        else:
            failed_holds.append(cid)

    g_true = g_acc.apply_defense(surviving_holds) if surviving_holds else g_acc
    return g_true, {
        "surprise": f"S1_accel_{alpha:.1f}x",
        "t_shock": t_shock,
        "alpha": alpha,
        "surviving_holds": surviving_holds,
        "failed_holds": failed_holds,
        "applicable": True,
    }


def build_hold_collapse_graph(
    g_base: DynamicGraph,
    deployed_holds: dict[int, int],
    *,
    collapse_fraction: float = 0.5,
) -> tuple[DynamicGraph, dict]:
    """S2: Early crew pull-back / corridor hold collapse at `eb + collapse_fraction * Delta_t*`.
    The earliest active held corridor collapses immediately at `t_shock` (its blocking onset
    snaps to `max(eb, t_shock)` while all other deployed holds remain active)."""
    active = [
        (g_base.corridors[c].earliest_block_s, c, d)
        for c, d in deployed_holds.items()
        if d > 0 and c in g_base.corridors and g_base.corridors[c].earliest_block_s is not None
    ]
    if not active:
        return g_base, {
            "surprise": "S2_hold_collapse",
            "t_shock": 1800,
            "collapsed_corridor": None,
            "collapsed_corridor_name": None,
            "applicable": False,
        }
    active.sort()
    eb, c_col, delta = active[0]
    t_shock = int(eb) + max(60, int(round(collapse_fraction * delta)))
    # Apply remaining holds normally; on c_col, hold expires at t_shock!
    eff_holds = {c: d for c, d in deployed_holds.items() if d > 0 and c != c_col}
    eff_holds[c_col] = max(0, t_shock - int(eb))
    g_true = g_base.apply_defense(eff_holds)
    return g_true, {
        "surprise": "S2_hold_collapse",
        "t_shock": t_shock,
        "collapsed_corridor": c_col,
        "collapsed_corridor_name": g_base.corridors[c_col].name,
        "nominal_hold_s": delta,
        "collapsed_at_elapsed_hold_s": max(0, t_shock - int(eb)),
        "applicable": True,
    }


def select_surprise_block_corridor(
    g_corr: DynamicGraph,
    nominal_trips: list[CertifiedTrip],
    *,
    early_shift_s: int = 1200,
) -> tuple[int | None, int]:
    """Deterministically select the primary near-front threatened corridor traversed by the
    nominal fleet (or earliest threatened corridor with `eb > early_shift_s + 300`) for S3
    so O1, O2, and O3 face the exact same surprise road blockage."""
    # Prefer threatened corridors actually traversed by nominal van trips with eb >= 1500s
    used_cids: list[tuple[int, int]] = []
    seen: set[int] = set()
    for tr in nominal_trips:
        for e, t_enter in tr.outbound_edges + tr.inbound_edges:
            cid = g_corr.corridor_of_edge[e]
            if cid is not None and cid not in seen:
                eb = g_corr.corridors[cid].earliest_block_s
                if eb is not None and eb > early_shift_s + 300:
                    seen.add(cid)
                    used_cids.append((eb, cid))
    if used_cids:
        used_cids.sort()
        eb, cid = used_cids[0]
        return cid, max(300, eb - early_shift_s)
    # Fallback: earliest defendable corridor with eb > early_shift_s + 300
    all_cids = [
        (cinfo.earliest_block_s, cid)
        for cid, cinfo in g_corr.corridors.items()
        if cinfo.earliest_block_s is not None and cinfo.earliest_block_s > early_shift_s + 300
    ]
    if all_cids:
        all_cids.sort()
        eb, cid = all_cids[0]
        return cid, max(300, eb - early_shift_s)
    return None, 1200


def build_surprise_block_graph(
    g_base: DynamicGraph,
    deployed_holds: dict[int, int],
    crew_reach: dict[int, dict],
    target_corridor: int | None,
    t_shock: int,
    *,
    early_shift_s: int = 1200,
) -> tuple[DynamicGraph, dict]:
    """S3: Unpredicted near-front road blockage on `target_corridor` arriving `early_shift_s`
    (20 min) earlier than forecast (realized at `t_shock`)."""
    if target_corridor is None or target_corridor not in g_base.corridors:
        g_true = g_base.apply_defense(deployed_holds) if deployed_holds else g_base
        return g_true, {
            "surprise": "S3_early_block_20m",
            "t_shock": t_shock,
            "target_corridor": None,
            "target_corridor_name": None,
            "applicable": False,
        }
    H = g_base.H
    c_edges = set(g_base.corridors[target_corridor].edges)
    new_B = []
    for e in range(g_base.n_edges):
        if e in c_edges and g_base.B[e]:
            a0, b0 = g_base.B[e][0]
            a_new = 0 if a0 == 0 else max(1, a0 - early_shift_s)
            new_B.append([(a_new, H)])
        else:
            new_B.append(list(g_base.B[e]))
    g_s3 = DynamicGraph(
        H=H, n_nodes=g_base.n_nodes, tail=list(g_base.tail), head=list(g_base.head),
        D=list(g_base.D), waitable=list(g_base.waitable), forbidden=set(g_base.forbidden),
        B=new_B, W=[list(x) for x in g_base.W], VBlock=[list(x) for x in g_base.VBlock],
        A=[list(x) for x in g_base.A], AN={k: list(v) for k, v in g_base.AN.items()},
        length_m=list(g_base.length_m), corridor_of_edge=list(g_base.corridor_of_edge),
        corridors=dict(g_base.corridors), edge_names=list(g_base.edge_names),
        node_xy=list(g_base.node_xy), reverse_edge=list(g_base.reverse_edge),
    )
    surv_holds: dict[int, int] = {}
    for cid, d in deployed_holds.items():
        if d <= 0:
            continue
        if cid == target_corridor:
            eb_new = min((g_s3.B[e][0][0] for e in c_edges if g_s3.B[e]), default=INF_TIME)
            ct = crew_reach.get(cid, {}).get("crew_travel_s")
            if ct is not None and eb_new < INF_TIME and ct + CREW_REACH_BUFFER_S <= eb_new:
                surv_holds[cid] = d
        else:
            surv_holds[cid] = d
    g_true = g_s3.apply_defense(surv_holds) if surv_holds else g_s3
    return g_true, {
        "surprise": "S3_early_block_20m",
        "t_shock": t_shock,
        "target_corridor": target_corridor,
        "target_corridor_name": g_base.corridors[target_corridor].name,
        "early_shift_s": early_shift_s,
        "applicable": True,
    }


# ---------------------------------------------------------------------------
# 6. Exact Time-Shifted Post-Shock Online MILP Recourse Solver
# ---------------------------------------------------------------------------

def _shift_ivs(ivs: list[tuple[int, int]], t_ref: int, H_rem: int) -> list[tuple[int, int]]:
    out = []
    for a, b in ivs:
        na = max(0, a - t_ref)
        nb = min(H_rem, b - t_ref)
        if na <= nb:
            out.append((na, nb))
    return out


def _solve_post_shock_recourse(
    snap: RealSnapshot,
    g_true: DynamicGraph,
    surviving_vans: list[tuple[int, int, int]],  # [(van_id, hub_node, avail_t)]
    rem_demand: dict[int, int],
    threatened_villages: list[int],
    cfg: FleetConfig,
    *,
    trapped_villages: set[int] | None = None,
    g_escape_env: DynamicGraph | None = None,
) -> tuple[list[CertifiedTrip], float]:
    """Run exact time-shifted P3 + MILP online recourse on revealed true world `g_true`
    from each surviving van's exact post-shock `(hub_node, avail_t)` and remaining demands."""
    t0 = time.perf_counter()
    if not surviving_vans:
        return [], 0.0
    rem_vs = [v for v in threatened_villages if rem_demand.get(v, 0) > 0]
    if not rem_vs:
        return [], 0.0

    t_ref = min(avail_t for _, _, avail_t in surviving_vans)
    H_rem = g_true.H - t_ref
    if H_rem <= cfg.tau_load + DWELL_SHELTER_S + 10:
        return [], 0.0

    # Shift g_true to [0, H_rem] and add one lightweight virtual start node per van whose avail_t > t_ref
    n_orig = g_true.n_nodes
    tail = list(g_true.tail)
    head = list(g_true.head)
    D = list(g_true.D)
    length_m = list(g_true.length_m)
    edge_names = list(g_true.edge_names) if g_true.edge_names else [""] * g_true.n_edges
    reverse_edge = list(g_true.reverse_edge) if g_true.reverse_edge else [-1] * g_true.n_edges
    B = [_shift_ivs(g_true.B[e], t_ref, H_rem) for e in range(g_true.n_edges)]
    A = [_shift_ivs(g_true.A[e], t_ref, H_rem) for e in range(g_true.n_edges)]
    W = [_shift_ivs(g_true.W[u], t_ref, H_rem) for u in range(n_orig)]
    VBlock = [_shift_ivs(g_true.VBlock[u], t_ref, H_rem) for u in range(n_orig)]
    waitable = list(g_true.waitable)
    node_xy = list(g_true.node_xy) if g_true.node_xy else [(0.0, 0.0)] * n_orig
    AN = {}
    for u, ivs in g_true.AN.items():
        s_ivs = _shift_ivs(ivs, t_ref, H_rem)
        if s_ivs:
            AN[u] = s_ivs

    n_nodes = n_orig
    start_depots: list[int] = []
    virt_edge_to_van: dict[int, tuple[int, int]] = {}  # edge_idx -> (hub_node, orig_avail_t)
    van_id_order: list[int] = []
    for vid, hub, av_t in surviving_vans:
        van_id_order.append(vid)
        delay = av_t - t_ref
        if delay <= 0:
            start_depots.append(hub)
        else:
            vnode = n_nodes
            n_nodes += 1
            waitable.append(True)
            W.append([])
            VBlock.append([])
            node_xy.append(node_xy[hub] if hub < len(node_xy) else (0.0, 0.0))
            e_idx = len(tail)
            tail.append(vnode)
            head.append(hub)
            D.append(int(delay))
            length_m.append(0.0)
            edge_names.append(f"virt_avail_{vid}")
            reverse_edge.append(-1)
            B.append([])
            A.append([])
            start_depots.append(vnode)
            virt_edge_to_van[e_idx] = (hub, av_t)

    g_rem = DynamicGraph(
        H=H_rem,
        n_nodes=n_nodes,
        tail=tail,
        head=head,
        D=D,
        waitable=waitable,
        forbidden=set(g_true.forbidden),
        B=B,
        W=W,
        VBlock=VBlock,
        A=A,
        AN=AN,
        length_m=length_m,
        corridor_of_edge=[None] * len(tail),
        corridors={},
        edge_names=edge_names,
        node_xy=node_xy,
        reverse_edge=reverse_edge,
    )

    new_vmeta = {}
    for v, vm in snap.village_meta.items():
        dm = rem_demand.get(v, 0)
        new_vmeta[v] = replace(vm, demand_residents=max(0, dm))
    new_task = RoundTripTask(
        depot=start_depots[0],
        villages=rem_vs,
        tau_load=cfg.tau_load,
        depot_ready_t=0,
        shelters=list(snap.task.shelters),
    )
    snap_rem = replace(
        snap,
        graph=g_rem,
        task=new_task,
        staging_depots=start_depots,
        village_meta=new_vmeta,
        extra={},
    )
    hg_rem = solve_p3_parametric(g_rem, new_task, k=0)
    custom_af = None
    use_af = False
    if g_escape_env is not None:
        # Build time-shifted escape envelope matching g_rem's node/edge layout!
        B_env = [_shift_ivs(g_escape_env.B[e], t_ref, H_rem) for e in range(g_escape_env.n_edges)]
        A_env = [_shift_ivs(g_escape_env.A[e], t_ref, H_rem) for e in range(g_escape_env.n_edges)]
        W_env = [_shift_ivs(g_escape_env.W[u], t_ref, H_rem) for u in range(n_orig)]
        V_env = [_shift_ivs(g_escape_env.VBlock[u], t_ref, H_rem) for u in range(n_orig)]
        AN_env = {}
        for u, ivs in g_escape_env.AN.items():
            s_ivs = _shift_ivs(ivs, t_ref, H_rem)
            if s_ivs:
                AN_env[u] = s_ivs
        for _ in range(n_nodes - n_orig):
            W_env.append([])
            V_env.append([])
        for _ in range(len(tail) - g_escape_env.n_edges):
            B_env.append([])
            A_env.append([])
        g_env_rem = DynamicGraph(
            H=H_rem, n_nodes=n_nodes, tail=tail, head=head, D=D, waitable=waitable,
            forbidden=set(g_escape_env.forbidden), B=B_env, W=W_env, VBlock=V_env,
            A=A_env, AN=AN_env, length_m=length_m, corridor_of_edge=[None] * len(tail),
            corridors={}, edge_names=edge_names, node_xy=node_xy, reverse_edge=reverse_edge,
        )
        custom_af = make_abort_trip_filter(
            g_env_rem, set(snap.task.shelters), rem_vs,
            max_entrapment_exposure_s=0, require_inbound_escapable=True,
        )
        use_af = True

    cfg_rem = replace(
        cfg,
        F=len(surviving_vans),
        K=0,
        crew_reachability_filter=False,
        abort_safe_filter=use_af,
        max_entrapment_exposure_s=0,
        tail_completion=True,
    )
    ctx_rem = FleetContext(
        snap_rem, g_rem, hg_rem, cfg_rem,
        override_threatened_villages=rem_vs,
        custom_abort_filter=custom_af,
    )
    base_rem = ctx_rem.baseline_schedule

    # Map trips back to original clock (+ t_ref) and strip leading virtual delay edge
    mapped: list[CertifiedTrip] = []
    for tr in base_rem.trips:
        orig_vid = van_id_order[tr.van_id]
        out_e = list(tr.outbound_edges)
        s_node = tr.start_node
        dep_t = tr.depart_t + t_ref
        if out_e and out_e[0][0] in virt_edge_to_van:
            hub_real, av_real = virt_edge_to_van[out_e[0][0]]
            out_e = out_e[1:]
            s_node = hub_real
            dep_t = av_real
        mapped.append(CertifiedTrip(
            van_id=orig_vid,
            trip_index=tr.trip_index,
            start_node=s_node,
            depart_t=dep_t,
            village=tr.village,
            village_name=tr.village_name,
            arrive_village_t=tr.arrive_village_t + t_ref,
            load_end_t=tr.load_end_t + t_ref,
            depart_village_t=tr.depart_village_t + t_ref,
            shelter=tr.shelter,
            shelter_name=tr.shelter_name,
            arrive_shelter_t=tr.arrive_shelter_t + t_ref,
            residents_transported=tr.residents_transported,
            outbound_edges=[(e, t + t_ref) for e, t in out_e],
            inbound_edges=[(e, t + t_ref) for e, t in tr.inbound_edges],
        ))
    return mapped, round(time.perf_counter() - t0, 4)


# ---------------------------------------------------------------------------
# 7. Exact Physical Vehicle-by-Vehicle Rolling-Horizon Simulator (O1, O2, O3)
# ---------------------------------------------------------------------------

def _simulate_plan_on_true_world(
    snap: RealSnapshot,
    g_true: DynamicGraph,
    planned_trips: list[CertifiedTrip],
    initial_depots: list[int],
    threatened_villages: list[int],
    trapped_set: set[int],
    cfg: FleetConfig,
    t_shock: int,
    *,
    allow_reactive_replan: bool,
) -> dict:
    """Physically simulate all `F` vans executing `planned_trips` on the true dynamic graph
    `g_true`, where the surprise shock hits at `t_shock`.

    - If `allow_reactive_replan=False` (Policy O1): vans blindly follow `planned_trips` even
      after `t_shock` until hitting a blocked edge/village; if trapped with zero escape route
      on `g_true`, the van is recorded as `entrapped` and lost.
    - If `allow_reactive_replan=True` (Policies O2 & O3): at `t_shock`, every in-transit van
      checks whether its current trip can still finish safely on `g_true` (including dynamic
      inbound re-routing from the village). If not, it immediately executes an emergency
      abort-escape from its next reachable node `(u, t)` on `g_true`: if escapable -> safely
      aborts to shelter; if NOT escapable -> `entrapped`! All surviving vans then run online
      exact P3+MILP recourse on `g_true` over the remaining horizon.
    """
    F = cfg.F
    sh_set = set(snap.task.shelters)
    oracle_true = EscapeOracle(g_true, sh_set)
    B_true = oracle_true.B_arr
    V_true = oracle_true.V_arr

    by_van: dict[int, list[CertifiedTrip]] = {f: [] for f in range(F)}
    for tr in planned_trips:
        by_van[tr.van_id].append(tr)
    for f in range(F):
        by_van[f].sort(key=lambda tr: tr.depart_t)

    rem_demand = {v: snap.village_meta[v].demand_residents for v in snap.task.villages}
    completed_trips: list[CertifiedTrip] = []
    aborted_safely_count = 0
    route_blocked_disruptions = 0
    entrapped_vans = 0
    entrapment_events: list[dict] = []
    surviving_vans: list[tuple[int, int, int]] = []  # (van_id, hub, avail_t)

    def _try_dynamic_inbound(v: int, t_dep: int) -> tuple[list[tuple[int, int]], int | None, int | None]:
        legs, sh, arr = oracle_true.reconstruct_escape_legs(v, t_dep, last_edge=None)
        if sh is None or arr is None or arr + DWELL_SHELTER_S > g_true.H:
            return [], None, None
        return [(int(l[1]), int(l[2])) for l in legs], sh, arr

    def _check_trip_blind_on_true(tr: CertifiedTrip) -> tuple[str, int, int, int | None]:
        """Step through `tr` edge-by-edge on `g_true`.
        Returns `(status, fail_node, fail_t, last_e)` where status in {'ok', 'blocked_out', 'blocked_load', 'blocked_in'}."""
        cur = tr.start_node
        t = tr.depart_t
        last_e: int | None = None
        if t >= V_true[cur]:
            return "blocked_out", cur, t, None
        for e, t_enter in tr.outbound_edges:
            if t_enter >= B_true[e] or t_enter + g_true.D[e] > g_true.H:
                return "blocked_out", cur, t_enter, last_e
            cur = g_true.head[e]
            t = t_enter + g_true.D[e]
            last_e = e
            if t >= V_true[cur]:
                return "blocked_out", cur, t, last_e
        if tr.load_end_t >= V_true[tr.village] or tr.load_end_t > g_true.H:
            return "blocked_load", tr.village, min(tr.load_end_t, V_true[tr.village]), None
        cur = tr.village
        last_e = None
        for e, t_enter in tr.inbound_edges:
            if t_enter >= B_true[e] or t_enter + g_true.D[e] > g_true.H:
                return "blocked_in", cur, t_enter, last_e
            cur = g_true.head[e]
            t = t_enter + g_true.D[e]
            last_e = e
            if t >= V_true[cur]:
                return "blocked_in", cur, t, last_e
        # Check shelter acceptance
        if tr.inbound_edges:
            last_in_e = tr.inbound_edges[-1][0]
            if not (g_true.A[last_in_e] and g_true.A[last_in_e][0][0] <= tr.arrive_shelter_t <= g_true.A[last_in_e][-1][1]):
                return "blocked_in", cur, tr.arrive_shelter_t, last_in_e
        return "ok", tr.shelter, tr.arrive_shelter_t, None

    if not allow_reactive_replan:
        # Policy O1: Static nominal blind execution on g_true
        for f in range(F):
            van_alive = True
            for tr in by_van[f]:
                if not van_alive:
                    break
                status, fnode, ft, fle = _check_trip_blind_on_true(tr)
                if status == "ok":
                    take = min(rem_demand.get(tr.village, 0), cfg.C_van, tr.residents_transported)
                    if take > 0:
                        rem_demand[tr.village] -= take
                        completed_trips.append(replace(tr, residents_transported=take))
                else:
                    route_blocked_disruptions += 1
                    # Check if van is physically entrapped at failure point (zero escape on g_true!)
                    can_esc = oracle_true.can_escape_at(fnode, ft, last_edge=fle)
                    if not can_esc:
                        entrapped_vans += 1
                        van_alive = False
                        entrapment_events.append({
                            "van_id": f,
                            "phase": status,
                            "node": fnode,
                            "t": ft,
                            "village": tr.village_name,
                        })
                    else:
                        # Static O1 has no replanner: van aborts back to shelter and stops its static plan
                        aborted_safely_count += 1
                        van_alive = False
        replan_wall_s = 0.0
    else:
        # Policies O2 & O3: Execute planned trips up to t_shock; handle in-transit vans at t_shock; replan!
        for f in range(F):
            hub_cur = initial_depots[f % len(initial_depots)]
            avail_t = t_shock
            handled_in_transit = False
            van_entrapped = False

            for tr in by_van[f]:
                if tr.arrive_shelter_t + DWELL_SHELTER_S <= t_shock:
                    # Completed cleanly before shock!
                    status, _, _, _ = _check_trip_blind_on_true(tr)
                    if status == "ok":
                        take = min(rem_demand.get(tr.village, 0), cfg.C_van, tr.residents_transported)
                        if take > 0:
                            rem_demand[tr.village] -= take
                            completed_trips.append(replace(tr, residents_transported=take))
                        hub_cur = tr.shelter
                        avail_t = max(t_shock, tr.arrive_shelter_t + DWELL_SHELTER_S)
                        continue
                if tr.depart_t >= t_shock:
                    # Has not departed yet when shock hits -> wait at hub_cur for online recourse!
                    avail_t = max(avail_t, t_shock)
                    break

                # Van IS IN-TRANSIT at t_shock (tr.depart_t < t_shock < tr.arrive_shelter_t + DWELL)!
                handled_in_transit = True
                # First check if planned trip still completes cleanly on g_true
                status, fnode, ft, fle = _check_trip_blind_on_true(tr)
                if status == "ok":
                    take = min(rem_demand.get(tr.village, 0), cfg.C_van, tr.residents_transported)
                    if take > 0:
                        rem_demand[tr.village] -= take
                        completed_trips.append(replace(tr, residents_transported=take))
                    hub_cur = tr.shelter
                    avail_t = tr.arrive_shelter_t + DWELL_SHELTER_S
                    break

                # Planned trip disrupted! Determine van's exact physical position at/after t_shock
                if t_shock < tr.arrive_village_t:
                    # Van is mid-outbound: completes whichever edge it already entered before t_shock
                    u_pos, t_pos, le_pos = tr.start_node, tr.depart_t, None
                    for e, t_enter in tr.outbound_edges:
                        if t_enter < t_shock:
                            # Already entered edge e before shock; arrives at head[e] at t_enter + D[e]
                            u_pos = g_true.head[e]
                            t_pos = t_enter + g_true.D[e]
                            le_pos = e
                        else:
                            break
                    route_blocked_disruptions += 1
                    legs_esc, sh_esc, arr_esc = oracle_true.reconstruct_escape_legs(u_pos, t_pos, last_edge=le_pos)
                    if sh_esc is not None and arr_esc is not None:
                        aborted_safely_count += 1
                        hub_cur = sh_esc
                        avail_t = min(g_true.H, arr_esc + DWELL_SHELTER_S)
                    else:
                        entrapped_vans += 1
                        van_entrapped = True
                        entrapment_events.append({
                            "van_id": f, "phase": "in_transit_outbound",
                            "node": u_pos, "t": t_pos, "village": tr.village_name,
                        })
                    break

                if tr.arrive_village_t <= t_shock < tr.depart_village_t:
                    # Van is currently loading at `tr.village`!
                    # Option A: finish loading if village stays safe & an alternative inbound route exists on g_true
                    if tr.load_end_t < V_true[tr.village]:
                        alt_in, alt_sh, alt_arr = _try_dynamic_inbound(tr.village, tr.load_end_t)
                        if alt_sh is not None and alt_arr is not None:
                            take = min(rem_demand.get(tr.village, 0), cfg.C_van, tr.residents_transported)
                            if take > 0:
                                rem_demand[tr.village] -= take
                                completed_trips.append(replace(
                                    tr,
                                    shelter=alt_sh,
                                    shelter_name=snap.shelter_meta[alt_sh].name if alt_sh in snap.shelter_meta else f"S{alt_sh}",
                                    arrive_shelter_t=alt_arr,
                                    residents_transported=take,
                                    inbound_edges=alt_in,
                                ))
                            hub_cur = alt_sh
                            avail_t = alt_arr + DWELL_SHELTER_S
                            break
                    # Option B: immediate abort from (village, t_shock) on g_true
                    route_blocked_disruptions += 1
                    legs_esc, sh_esc, arr_esc = oracle_true.reconstruct_escape_legs(tr.village, t_shock, last_edge=None)
                    if sh_esc is not None and arr_esc is not None:
                        aborted_safely_count += 1
                        hub_cur = sh_esc
                        avail_t = min(g_true.H, arr_esc + DWELL_SHELTER_S)
                    else:
                        entrapped_vans += 1
                        van_entrapped = True
                        entrapment_events.append({
                            "van_id": f, "phase": "in_transit_loading",
                            "node": tr.village, "t": t_shock, "village": tr.village_name,
                        })
                    break

                # Van is mid-inbound (tr.depart_village_t <= t_shock < tr.arrive_shelter_t)
                u_pos, t_pos, le_pos = tr.village, tr.depart_village_t, None
                for e, t_enter in tr.inbound_edges:
                    if t_enter < t_shock:
                        u_pos = g_true.head[e]
                        t_pos = t_enter + g_true.D[e]
                        le_pos = e
                    else:
                        break
                route_blocked_disruptions += 1
                legs_esc, sh_esc, arr_esc = oracle_true.reconstruct_escape_legs(u_pos, t_pos, last_edge=le_pos)
                if sh_esc is not None and arr_esc is not None:
                    # Van already has loaded residents on board! Reaching alt shelter still completes the pickup!
                    take = min(rem_demand.get(tr.village, 0), cfg.C_van, tr.residents_transported)
                    if take > 0:
                        rem_demand[tr.village] -= take
                        completed_trips.append(replace(
                            tr,
                            shelter=sh_esc,
                            shelter_name=snap.shelter_meta[sh_esc].name if sh_esc in snap.shelter_meta else f"S{sh_esc}",
                            arrive_shelter_t=arr_esc,
                            residents_transported=take,
                        ))
                    aborted_safely_count += 1
                    hub_cur = sh_esc
                    avail_t = min(g_true.H, arr_esc + DWELL_SHELTER_S)
                else:
                    entrapped_vans += 1
                    van_entrapped = True
                    entrapment_events.append({
                        "van_id": f, "phase": "in_transit_inbound",
                        "node": u_pos, "t": t_pos, "village": tr.village_name,
                    })
                break

            if not van_entrapped:
                # Verify waiting hub is still safe at avail_t; if not, escape immediately!
                if avail_t >= V_true[hub_cur]:
                    legs_esc, sh_esc, arr_esc = oracle_true.reconstruct_escape_legs(hub_cur, t_shock, last_edge=None)
                    if sh_esc is not None and arr_esc is not None:
                        aborted_safely_count += 1
                        hub_cur = sh_esc
                        avail_t = min(g_true.H, arr_esc + DWELL_SHELTER_S)
                    else:
                        entrapped_vans += 1
                        van_entrapped = True
                        entrapment_events.append({
                            "van_id": f, "phase": "hub_overrun",
                            "node": hub_cur, "t": t_shock, "village": "hub",
                        })
            if not van_entrapped and avail_t < g_true.H:
                surviving_vans.append((f, hub_cur, avail_t))

        # Run exact online MILP recourse on g_true for all surviving vans
        post_trips, replan_wall_s = _solve_post_shock_recourse(
            snap, g_true, surviving_vans, rem_demand, threatened_villages, cfg,
            trapped_villages=trapped_set,
        )
        completed_trips.extend(post_trips)

    served_vs = {tr.village for tr in completed_trips}
    trapped_rescued = served_vs & trapped_set
    residents_tot = sum(tr.residents_transported for tr in completed_trips)
    return {
        "certified_pickups": len(completed_trips),
        "unique_villages_served": len(served_vs),
        "trapped_villages_rescued": len(trapped_rescued),
        "residents_transported": residents_tot,
        "entrapped_vans": entrapped_vans,
        "aborted_safely_count": aborted_safely_count,
        "route_blocked_disruptions": route_blocked_disruptions,
        "entrapment_events": entrapment_events,
        "post_shock_replan_wall_s": replan_wall_s,
    }


def run_rolling_horizon_comparison(
    snap: RealSnapshot,
    *,
    F: int = 2,
    C_van: int = 8,
    tau_load: int = 600,
    K: int = 2,
    max_hold_s: int = 3600,
    corr_L: float = 1000.0,
    priority_mode: str = "throughput_first",
    robust_packet: dict | None = None,
) -> dict:
    """Run head-to-head Rolling-Horizon Surprise-Reality comparison of:
      - O1_static_nominal
      - O2_reactive_replan
      - O3_proactive_robust_pnr
    across all 4 surprise scenarios (`S1a_1.5x`, `S1b_2.0x`, `S2_hold_collapse`, `S3_early_block_20m`).
    """
    prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
    crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
    g_corr, _ = build_corridors_g3_reach_aware(snap.graph, corr_L, crew_tn, CREW_REACH_BUFFER_S, prot)
    hg_nom = solve_p3_parametric(g_corr, snap.task, k=2)

    cfg_nom = FleetConfig(
        F=F, C_van=C_van, tau_load=tau_load, shelter_constrained=False,
        K=K, max_hold_s=max_hold_s, crew_reachability_filter=True,
        extreme_regime_gate=True, dispatcher="milp",
        priority_mode=priority_mode, tail_completion=True,
    )
    ctx_nom = FleetContext(snap, g_corr, hg_nom, cfg_nom)
    res_nom = select_synergy(ctx_nom)
    holds_nom = {c: int(d) for c, d in res_nom.exact_min_holds_s.items() if d > 0}
    trips_nom = list(res_nom.trips)
    depots_nom = [snap.staging_depots[f % len(snap.staging_depots)] for f in range(F)]
    threatened = list(ctx_nom.threatened_villages)
    trapped_set = set(ctx_nom.baseline_trapped_villages)

    # Build O3 proactive plan:
    # 1) Green 2.0x-safe hub pre-staging + Robust corridor selection (ROBUST_3OF3 > ROBUST_2OF3)
    if robust_packet is None:
        robust_packet = build_robust_envelope_packet(
            snap, F=F, C_van=C_van, tau_load=tau_load, K=K, max_hold_s=max_hold_s,
            corr_L=corr_L, export_top_cert=False, parallel_speeds=True,
            use_union_target_pool=True, priority_mode=priority_mode,
        )
    green_hubs = robust_packet["green_auto_prep"]["safe_zone_van_prestaging"]["hubs"]
    depots_o3: list[int] = []
    for h_info in green_hubs:
        for _ in range(int(h_info.get("recommended_vans", 0))):
            depots_o3.append(int(h_info["hub_node"]))
    if len(depots_o3) < F:
        for f in range(len(depots_o3), F):
            depots_o3.append(snap.staging_depots[f % len(snap.staging_depots)])
    depots_o3 = depots_o3[:F]

    # Select top ROBUST_3OF3 or ROBUST_2OF3 hold from envelope (never rely on fragile 1/3!)
    holds_o3: dict[int, int] = {}
    selected_rob_class = "NONE"
    for cand in robust_packet["red_commander_signoff"]["ranked_robust_candidates"]:
        if cand["robustness_class"] in ("ROBUST_3OF3", "ROBUST_2OF3"):
            h_rob = {int(k): int(v) for k, v in cand["delta_t_robust_s"].items() if int(v) > 0}
            if h_rob and all(c in g_corr.corridors for c in h_rob):
                holds_o3 = h_rob
                selected_rob_class = cand["robustness_class"]
                break

    # 2) Build conservative escape envelope g_env (guarantees zero entrapment across S1a, S1b, S2, S3!)
    g_env = build_conservative_escape_graph(g_corr, accel_alpha=2.0, early_shift_s=1200)
    abort_ok_o3, v_esc_o3 = make_abort_trip_filter(
        g_env, set(snap.task.shelters), threatened,
        max_entrapment_exposure_s=0, require_inbound_escapable=True,
    )
    snap_o3 = replace(snap, staging_depots=depots_o3)
    cfg_o3 = replace(
        cfg_nom,
        abort_safe_filter=True,
        max_entrapment_exposure_s=0,
    )
    ctx_o3 = FleetContext(
        snap_o3, g_corr, hg_nom, cfg_o3,
        override_threatened_villages=threatened,
        custom_abort_filter=(abort_ok_o3, v_esc_o3),
    )
    res_o3_plan = ctx_o3.certify_schedule(holds_o3, mode="coupled") if holds_o3 else ctx_o3.baseline_schedule
    trips_o3 = list(res_o3_plan.trips)
    g_o3_nom_def = g_corr.apply_defense(holds_o3) if holds_o3 else g_corr

    def _build_o3_rolling_trips(t_shock_lim: int, cadence_s: int = 3600) -> list[CertifiedTrip]:
        """True rolling-horizon pre-shock controller for O3: every `cadence_s` (1 hour)
        that nominal fire behavior is confirmed before `t_shock_lim`, roll `g_env(t_now)`
        forward so O3 never sits artificially parked waiting for a late shock, while EVERY
        dispatched trip remains 100% certified against `g_env(t_now)` (with `t_now <= t_shock_lim`)."""
        if t_shock_lim <= cadence_s:
            return trips_o3
        rem_dem = {v: snap.village_meta[v].demand_residents for v in snap.task.villages}
        locked: list[CertifiedTrip] = []
        van_cur: list[tuple[int, int, int]] = [(f, depots_o3[f], 0) for f in range(F)]
        cur_plan = trips_o3
        t_now = 0
        while t_now < t_shock_lim:
            t_next = min(t_shock_lim, t_now + cadence_s)
            by_v: dict[int, list[CertifiedTrip]] = {f: [] for f in range(F)}
            for tr in cur_plan:
                by_v[tr.van_id].append(tr)
            next_vans: list[tuple[int, int, int]] = []
            for f, h_cur, av_cur in van_cur:
                by_v[f].sort(key=lambda x: x.depart_t)
                for tr in by_v[f]:
                    if tr.depart_t < av_cur:
                        continue
                    if tr.depart_t >= t_next:
                        break
                    take = min(rem_dem.get(tr.village, 0), C_van, tr.residents_transported)
                    if take <= 0:
                        continue
                    rem_dem[tr.village] -= take
                    locked.append(replace(tr, residents_transported=take))
                    h_cur = tr.shelter
                    av_cur = tr.arrive_shelter_t + DWELL_SHELTER_S
                next_vans.append((f, h_cur, max(t_next, av_cur)))
            van_cur = next_vans
            t_now = t_next
            if t_now >= t_shock_lim:
                break
            g_env_roll = build_conservative_escape_graph(
                g_corr, accel_alpha=2.0, early_shift_s=1200, t_now=t_now
            )
            cur_plan, _ = _solve_post_shock_recourse(
                snap, g_o3_nom_def, van_cur, rem_dem, threatened, cfg_nom,
                trapped_villages=trapped_set, g_escape_env=g_env_roll,
            )
            if not cur_plan:
                break
        return locked

    # Identify common S3 surprise road corridor from nominal operations
    s3_cid, s3_tshock = select_surprise_block_corridor(g_corr, trips_nom, early_shift_s=1200)

    # Run all 4 surprise scenarios head-to-head
    scenarios_out: dict[str, dict] = {}
    policy_specs = [
        ("O1_static_nominal", trips_nom, holds_nom, depots_nom, False),
        ("O2_reactive_replan", trips_nom, holds_nom, depots_nom, True),
        ("O3_proactive_robust_pnr", trips_o3, holds_o3, depots_o3, True),
    ]

    for sc_key in ("S1a_accel_1.5x", "S1b_accel_2.0x", "S2_hold_collapse", "S3_early_block_20m"):
        sc_res: dict[str, dict] = {}
        for pol_name, p_trips, p_holds, p_depots, allow_replan in policy_specs:
            if sc_key == "S1a_accel_1.5x":
                g_true, sc_meta = build_post_shock_accel_graph(
                    g_corr, p_holds, ctx_nom.crew_reach, t_shock=1800, alpha=1.5
                )
            elif sc_key == "S1b_accel_2.0x":
                g_true, sc_meta = build_post_shock_accel_graph(
                    g_corr, p_holds, ctx_nom.crew_reach, t_shock=1800, alpha=2.0
                )
            elif sc_key == "S2_hold_collapse":
                g_true, sc_meta = build_hold_collapse_graph(g_corr, p_holds, collapse_fraction=0.5)
            else:
                g_true, sc_meta = build_surprise_block_graph(
                    g_corr, p_holds, ctx_nom.crew_reach, s3_cid, s3_tshock, early_shift_s=1200
                )

            eff_trips = (
                _build_o3_rolling_trips(int(sc_meta["t_shock"]), cadence_s=3600)
                if pol_name == "O3_proactive_robust_pnr"
                else p_trips
            )
            sim = _simulate_plan_on_true_world(
                snap, g_true, eff_trips, p_depots, threatened, trapped_set, cfg_nom,
                t_shock=int(sc_meta["t_shock"]),
                allow_reactive_replan=allow_replan,
            )
            sim["shock_meta"] = sc_meta
            sim["deployed_holds_s"] = p_holds
            sim["pre_shock_planned_trips"] = len(eff_trips)
            sc_res[pol_name] = sim
        scenarios_out[sc_key] = sc_res

    # Also compute exact PNR audit on the nominal & O3 trips (against unheld baseline, 1.5x, 2.0x)
    g_15x = scale_snapshot_fire_speed(snap, 1.5).graph
    g_20x = scale_snapshot_fire_speed(snap, 2.0).graph
    sh_set = set(snap.task.shelters)
    ob = EscapeOracle(g_corr, sh_set)
    o15 = EscapeOracle(g_15x, sh_set)
    o20 = EscapeOracle(g_20x, sh_set)
    g_nom_def = g_corr.apply_defense(holds_nom) if holds_nom else g_corr
    g_o3_def = g_corr.apply_defense(holds_o3) if holds_o3 else g_corr

    nom_pnrs = [
        analyze_trip_abort_safety(g_corr, g_nom_def, tr, sh_set, oracle_base=ob, oracle_15x=o15, oracle_20x=o20)
        for tr in trips_nom
    ]
    o3_pnrs = [
        analyze_trip_abort_safety(g_corr, g_o3_def, tr, sh_set, oracle_base=ob, oracle_15x=o15, oracle_20x=o20)
        for tr in trips_o3
    ]

    return {
        "event": snap.event,
        "snapshot_id": snap.snapshot_id,
        "issue_label": snap.issue_label,
        "human_review_required": snap.human_review_required,
        "priority_mode": priority_mode,
        "o1_o2_nominal_holds_s": holds_nom,
        "o3_robust_holds_s": holds_o3,
        "o3_robust_class": selected_rob_class,
        "o3_prestage_hubs": depots_o3,
        "s3_surprise_corridor": {
            "corridor_id": s3_cid,
            "name": g_corr.corridors[s3_cid].name if (s3_cid is not None and s3_cid in g_corr.corridors) else None,
            "t_shock_s": s3_tshock,
        },
        "pre_shock_pnr_summary": {
            "nominal_trips": len(nom_pnrs),
            "nominal_exposed_hold_collapse_trips": sum(1 for p in nom_pnrs if p["entrapment_exposure_s"] > 0),
            "nominal_exposed_2_0x_trips": sum(1 for p in nom_pnrs if (p["entrapment_exposure_2_0x_s"] or 0) > 0),
            "nominal_max_exposure_hold_s": max((p["entrapment_exposure_s"] for p in nom_pnrs), default=0),
            "nominal_max_exposure_2_0x_s": max(((p["entrapment_exposure_2_0x_s"] or 0) for p in nom_pnrs), default=0),
            "o3_trips": len(o3_pnrs),
            "o3_exposed_hold_collapse_trips": sum(1 for p in o3_pnrs if p["entrapment_exposure_s"] > 0),
            "o3_exposed_2_0x_trips": sum(1 for p in o3_pnrs if (p["entrapment_exposure_2_0x_s"] or 0) > 0),
            "o3_max_exposure_hold_s": max((p["entrapment_exposure_s"] for p in o3_pnrs), default=0),
            "o3_max_exposure_2_0x_s": max(((p["entrapment_exposure_2_0x_s"] or 0) for p in o3_pnrs), default=0),
        },
        "scenarios": scenarios_out,
    }
