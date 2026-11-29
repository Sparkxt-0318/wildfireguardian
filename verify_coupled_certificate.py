#!/usr/bin/env python3
"""Standalone standard-library-only verifier for coupled corridor defense + round-trip pickup certificates.

ZERO solver imports. ZERO third-party dependencies.

Verifies a JSON certificate proving:
  (i)  Under the unmodified baseline dynamic road graph, the round-trip pickup
       (depot -> village -> loading dwell tau_load -> shelter) is either infeasible
       or expires at exact village-departure leave-by time T_0.
  (ii) Delaying the claimed corridor set C by Delta_t* yields a valid witness
       round-trip route (depot -> village -> load -> shelter) respecting travel times,
       forbidden turns, waitability, edge blocking intervals, node hazard blocking,
       loading dwell tau_load, and shelter acceptance time intervals.
  (iii) Optionally (when is_exact_minimal_delta is true), verifies exact 1-second
        minimality of every corridor hold Delta_t*[c]: reducing any single corridor's
        hold by 1 second causes the claimed unlock / target departure time to fail.

Usage:
  python3 verify_coupled_certificate.py cert.json [--skip-minimality]
"""
from __future__ import annotations

import argparse
import gzip
import heapq
import json
import lzma
import math
import sys
from bisect import bisect_left, bisect_right
from pathlib import Path

INF = 1 << 50
EARTH_RADIUS_M = 6371008.8
NIGHT_VFR_HOURS = frozenset({0, 1, 2, 3, 4, 5, 20, 21, 22, 23})
VALID_CAUSES = frozenset({
    "OPEN_TIER0",
    "CAUSE_CONGESTION_ONLY",
    "CAUSE_FIRE_HOLDABLE",
    "CAUSE_JOINT_FIRE_AND_CONGESTION",
    "CAUSE_UNHOLDABLE_CUTOFF",
})
VALID_TIERS = frozenset({
    "TIER_0_BASELINE",
    "TIER_1_FOREST",
    "TIER_2_POLICE",
    "JOINT_TIER_1_2",
    "GROUND_INFEASIBLE_TIERS_0_2",
    "TIER_3_HELICOPTER",
    "TIER_3_LOCAL_TRA",
    "PRE_FIRE_EVAC_REQUIRED",
})


# ---------------------------------------------------------------------------
# Minimal self-contained inclusive integer interval helpers
# ---------------------------------------------------------------------------

def _norm(ivs, lo_clip=None, hi_clip=None):
    cleaned = []
    for a, b in ivs or ():
        ai, bi = int(a), int(b)
        if lo_clip is not None and ai < lo_clip:
            ai = lo_clip
        if hi_clip is not None and bi > hi_clip:
            bi = hi_clip
        if ai <= bi:
            cleaned.append((ai, bi))
    if not cleaned:
        return []
    cleaned.sort()
    out = [cleaned[0]]
    for a, b in cleaned[1:]:
        pa, pb = out[-1]
        if a <= pb + 1:
            if b > pb:
                out[-1] = (pa, b)
        else:
            out.append((a, b))
    return out


def _contains(ivs, t):
    if not ivs:
        return False
    idx = bisect_right(ivs, (t, INF)) - 1
    return idx >= 0 and ivs[idx][0] <= t <= ivs[idx][1]


def _subtract_one(piece, blocked):
    a, b = piece
    if a > b:
        return []
    if not blocked:
        return [(a, b)]
    out = []
    cur = a
    idx = bisect_left(blocked, (a, -INF))
    if idx > 0 and blocked[idx - 1][1] >= a:
        idx -= 1
    n = len(blocked)
    while idx < n and cur <= b:
        u, v = blocked[idx]
        if u > b:
            break
        if v < cur:
            idx += 1
            continue
        if u > cur:
            out.append((cur, min(u - 1, b)))
        cur = v + 1
        idx += 1
    if cur <= b:
        out.append((cur, b))
    return out


def _subtract_all(pieces, blocked):
    if not pieces:
        return []
    if not blocked:
        return list(pieces)
    out = []
    for p in pieces:
        out.extend(_subtract_one(p, blocked))
    return out


def _intersect(a_list, b_list):
    i = j = 0
    out = []
    while i < len(a_list) and j < len(b_list):
        lo = max(a_list[i][0], b_list[j][0])
        hi = min(a_list[i][1], b_list[j][1])
        if lo <= hi:
            out.append((lo, hi))
        if a_list[i][1] < b_list[j][1]:
            i += 1
        else:
            j += 1
    return out


def _add_inplace(ivs, piece):
    a, b = piece
    if a > b:
        return
    if not ivs:
        ivs.append((a, b))
        return
    idx = bisect_left(ivs, (a, -INF))
    if idx > 0 and ivs[idx - 1][1] >= a - 1:
        idx -= 1
    nlo, nhi = a, b
    end = idx
    while end < len(ivs) and ivs[end][0] <= nhi + 1:
        nlo = min(nlo, ivs[end][0])
        nhi = max(nhi, ivs[end][1])
        end += 1
    ivs[idx:end] = [(nlo, nhi)]


def _max_below(ivs, t):
    if not ivs or t <= ivs[0][0]:
        return None
    idx = bisect_left(ivs, (t, -INF)) - 1
    if idx < 0:
        return None
    u, v = ivs[idx]
    return v if v < t else t - 1


def _min_above(ivs, t):
    if not ivs or t >= ivs[-1][1]:
        return None
    idx = bisect_right(ivs, (t, INF))
    if idx > 0 and ivs[idx - 1][1] > t:
        return t + 1
    if idx < len(ivs):
        return ivs[idx][0]
    return None


def _delay_ivs(ivs, delta, H):
    if delta <= 0 or not ivs:
        return list(ivs)
    out = []
    for a, b in ivs:
        if a == 0:
            out.append((0, b))
        else:
            na = a + delta
            if na <= b and na <= H:
                out.append((na, min(b, H)))
    return out


def _safe_dwell_starts(vblock, tau_load, H):
    if tau_load < 0 or tau_load > H:
        return []
    base = [(0, H - tau_load)]
    if not vblock:
        return base
    exp = _norm([(u - tau_load, v) for u, v in vblock], 0, H - tau_load)
    return _subtract_all(base, exp)


# ---------------------------------------------------------------------------
# Independent Graph & Reachability Model
# ---------------------------------------------------------------------------

class StandaloneGraph:
    def __init__(
        self,
        gdict,
        holds=None,
        police_corridors_active=None,
        police_factor=1.2,
        use_D_free=False,
        d_td_override=None,
    ):
        self.H = int(gdict["H"])
        self.n_nodes = int(gdict["n_nodes"])
        edges = gdict["edges"]
        self.n_edges = len(edges)
        self.tail = [int(e[0]) for e in edges]
        self.head = [int(e[1]) for e in edges]
        self.D = [int(e[2]) for e in edges]
        if any(d < 0 for d in self.D):
            raise ValueError("All edge travel times D must be >= 0")

        if "D_free" in gdict and gdict["D_free"] is not None:
            self.D_free = [int(x) for x in gdict["D_free"]]
            if len(self.D_free) != self.n_edges:
                raise ValueError("D_free length mismatch")
            if any(df < 0 or df > dc for df, dc in zip(self.D_free, self.D)):
                raise ValueError("Invalid D_free: must satisfy 0 <= D_free[e] <= D[e] for all edges")
            if use_D_free:
                self.D = list(self.D_free)
        else:
            self.D_free = list(self.D)

        # Optional strictly-FIFO integer piecewise-linear time-dependent travel-time profile D_td
        self.has_td = False
        self.td_step_s = 300
        self.td_profiles: dict[int, list[int]] = {}
        td_src = d_td_override if d_td_override is not None else (None if use_D_free else gdict.get("D_td"))
        if td_src is not None:
            step_s = int(td_src["step_s"])
            if step_s <= 0:
                raise ValueError(f"Invalid D_td.step_s={step_s} (must be > 0)")
            exp_knots = (self.H + step_s - 1) // step_s + 1
            raw_profs = td_src.get("profiles", {})
            parsed_profs: dict[int, list[int]] = {}
            for ek, vals_raw in raw_profs.items():
                e_idx = int(ek)
                if not (0 <= e_idx < self.n_edges):
                    raise ValueError(f"D_td edge index {e_idx} out of range [0, {self.n_edges})")
                vals = [int(v) for v in vals_raw]
                if len(vals) != exp_knots:
                    raise ValueError(f"D_td edge {e_idx} knot length {len(vals)} != expected {exp_knots}")
                if any(v < 0 for v in vals):
                    raise ValueError(f"D_td edge {e_idx} contains negative travel time")
                for m_i in range(exp_knots - 1):
                    if vals[m_i + 1] < vals[m_i] - step_s:
                        raise ValueError(
                            f"Non-FIFO D_td profile on edge {e_idx} at knot {m_i}: "
                            f"d[{m_i+1}]={vals[m_i+1]} < d[{m_i}] - step_s = {vals[m_i] - step_s}"
                        )
                parsed_profs[e_idx] = vals
            self.has_td = True
            self.td_step_s = step_s
            self.td_profiles = parsed_profs

        if "length_m" in gdict and gdict["length_m"] is not None:
            self.length_m = [float(x) for x in gdict["length_m"]]
            if len(self.length_m) != self.n_edges:
                raise ValueError("length_m length mismatch")
        else:
            self.length_m = [float(d * 10.0) for d in self.D]

        wt_raw = gdict.get("waitable", [])
        if isinstance(wt_raw, list) and len(wt_raw) == self.n_nodes and all(isinstance(x, bool) for x in wt_raw):
            self.waitable = list(wt_raw)
        else:
            wt_set = {int(v) for v in wt_raw}
            self.waitable = [v in wt_set for v in range(self.n_nodes)]

        self.forbidden = {(int(i), int(j)) for i, j in gdict.get("forbidden", ())}

        B_raw = gdict.get("B", {})
        self.B = [[] for _ in range(self.n_edges)]
        if isinstance(B_raw, dict):
            for k, v in B_raw.items():
                self.B[int(k)] = _norm(v, 0, self.H)
        else:
            for j, v in enumerate(B_raw):
                self.B[j] = _norm(v, 0, self.H)

        W_raw = gdict.get("W", {})
        self.W = [[] for _ in range(self.n_nodes)]
        if isinstance(W_raw, dict):
            for k, v in W_raw.items():
                self.W[int(k)] = _norm(v, 0, self.H)
        else:
            for v_i, v in enumerate(W_raw):
                self.W[v_i] = _norm(v, 0, self.H)

        VB_raw = gdict.get("VBlock", {})
        self.VBlock = [[] for _ in range(self.n_nodes)]
        if isinstance(VB_raw, dict):
            for k, v in VB_raw.items():
                self.VBlock[int(k)] = _norm(v, 0, self.H)
        else:
            for v_i, v in enumerate(VB_raw):
                self.VBlock[v_i] = _norm(v, 0, self.H)

        A_raw = gdict.get("A", {})
        self.A = [[] for _ in range(self.n_edges)]
        if isinstance(A_raw, dict):
            for k, v in A_raw.items():
                self.A[int(k)] = _norm(v, 0, self.H)
        else:
            for j, v in enumerate(A_raw):
                self.A[j] = _norm(v, 0, self.H)

        AN_raw = gdict.get("AN", {})
        self.AN = {int(k): _norm(v, 0, self.H) for k, v in AN_raw.items()}

        self.corridors = {int(k): [int(e) for e in v] for k, v in gdict.get("corridors", {}).items()}
        self.police_corridors = {int(k): [int(e) for e in v] for k, v in gdict.get("police_corridors", {}).items()}
        self.node_coords = {int(k): (float(v[0]), float(v[1])) for k, v in gdict.get("node_coords", {}).items()}
        self.node_fire_arrival_s = {
            int(k): (None if v is None else int(v))
            for k, v in gdict.get("node_fire_arrival_s", {}).items()
        }

        if police_corridors_active and not use_D_free:
            if float(police_factor) < 1.0:
                raise ValueError(f"Invalid police_factor={police_factor} (< 1.0)")
            for pid_raw in police_corridors_active:
                pid = int(pid_raw)
                if pid not in self.police_corridors:
                    raise ValueError(f"Police corridor {pid} not defined in graph.police_corridors")
                for e in self.police_corridors[pid]:
                    target = max(self.D_free[e], int(round(float(police_factor) * self.D_free[e])))
                    self.D[e] = min(self.D[e], target)

        if holds:
            for cid_raw, delta_raw in holds.items():
                cid = int(cid_raw)
                delta = int(delta_raw)
                if delta < 0:
                    raise ValueError(f"Negative corridor hold {delta} for corridor {cid}")
                if delta == 0:
                    continue
                if cid not in self.corridors:
                    raise ValueError(f"Corridor {cid} not defined in graph.corridors")
                for e in self.corridors[cid]:
                    if self.B[e]:
                        self.B[e] = _delay_ivs(self.B[e], delta, self.H)

        self.out = [[] for _ in range(self.n_nodes)]
        self.inc = [[] for _ in range(self.n_nodes)]
        for e in range(self.n_edges):
            self.out[self.tail[e]].append(e)
            self.inc[self.head[e]].append(e)

    def d_at(self, e: int, t: int) -> int:
        if not self.has_td:
            return self.D[e]
        prof = self.td_profiles.get(e)
        if prof is None:
            return self.D[e]
        if t <= 0:
            return prof[0]
        step = self.td_step_s
        idx = t // step
        last = len(prof) - 1
        if idx >= last:
            return prof[last]
        r = t - idx * step
        if r == 0:
            return prof[idx]
        d0 = prof[idx]
        return d0 + (r * (prof[idx + 1] - d0)) // step

    def latest_dep(self, e: int, max_arr_t: int) -> int:
        if not self.has_td:
            dep = max_arr_t - self.D[e]
            return dep if dep >= 0 else -1
        prof = self.td_profiles.get(e)
        if prof is None:
            dep = max_arr_t - self.D[e]
            return dep if dep >= 0 else -1
        if max_arr_t < prof[0]:
            return -1
        hi_cap = min(self.H, max_arr_t)
        if hi_cap + self.d_at(e, hi_cap) <= max_arr_t:
            return hi_cap
        step = self.td_step_s
        last = len(prof) - 1
        lo_k = 0
        hi_k = min(last, hi_cap // step + 1)
        while lo_k < hi_k:
            mid_k = (lo_k + hi_k + 1) // 2
            tk = min(self.H, mid_k * step)
            if tk + prof[mid_k] <= max_arr_t:
                lo_k = mid_k
            else:
                hi_k = mid_k - 1
        lo_t = min(hi_cap, lo_k * step)
        hi_t = min(hi_cap, (lo_k + 1) * step)
        while lo_t < hi_t:
            mid_t = (lo_t + hi_t + 1) // 2
            if mid_t + self.d_at(e, mid_t) <= max_arr_t:
                lo_t = mid_t
            else:
                hi_t = mid_t - 1
        return lo_t if (lo_t + self.d_at(e, lo_t) <= max_arr_t) else -1

    def is_permanent(self):
        H = self.H
        for e in range(self.n_edges):
            d_min = min(self.td_profiles[e]) if (self.has_td and e in self.td_profiles) else self.D[e]
            if self.B[e] and (len(self.B[e]) > 1 or self.B[e][0][1] < H - d_min):
                return False
            if self.A[e] and (len(self.A[e]) > 1 or self.A[e][0][0] != 0):
                return False
        for v in range(self.n_nodes):
            if self.waitable[v] and self.W[v] and (len(self.W[v]) > 1 or self.W[v][0][1] < H - 1):
                return False
            if self.VBlock[v] and (len(self.VBlock[v]) > 1 or self.VBlock[v][0][1] < H):
                return False
        for a in self.AN.values():
            if a and (len(a) > 1 or a[0][0] != 0):
                return False
        return True

    def edge_ok(self, last, j, t):
        if last is not None and (last, j) in self.forbidden:
            return f"forbidden turn ({last} -> {j})"
        dt = self.d_at(j, t)
        if t < 0 or t + dt > self.H:
            return f"edge {j} [{t}, {t + dt}] outside [0, H={self.H}]"
        if _contains(self.B[j], t):
            return f"edge {j} is blocked at start second {t}"
        return None

    def wait_ok(self, v, t):
        if not self.waitable[v]:
            return f"node {v} is not waitable"
        if t < 0 or t + 1 > self.H:
            return f"wait at node {v} [{t}, {t + 1}] outside [0, H={self.H}]"
        if _contains(self.W[v], t):
            return f"wait at node {v} is blocked at second {t}"
        return None


def _check_leg_sequence(
    g: StandaloneGraph,
    start_node: int,
    start_t: int,
    legs,
    *,
    expect_end_node: int | None = None,
    check_shelter_accept: set[int] | None = None,
    initial_last_edge: int | None = None,
    allow_direct_shelter_escape: bool = False,
):
    node = start_node
    t = start_t
    last = initial_last_edge
    admitted = False
    for idx, leg in enumerate(legs):
        if not isinstance(leg, (list, tuple)) or len(leg) != 4:
            return False, f"leg {idx} malformed: {leg!r}", node, t, last
        kind, x, a, b = leg[0], int(leg[1]), int(leg[2]), int(leg[3])
        if a != t:
            return False, f"leg {idx} ({kind} {x}): starts at {a} but current time is {t}", node, t, last
        if kind == "EDGE":
            if not (0 <= x < g.n_edges):
                return False, f"leg {idx}: invalid edge index {x}", node, t, last
            if g.tail[x] != node:
                return False, f"leg {idx}: edge {x} leaves node {g.tail[x]}, vehicle is at {node}", node, t, last
            exp_dt = g.d_at(x, a)
            if b != a + exp_dt:
                return False, f"leg {idx}: edge {x} duration {b - a} != D({a})={exp_dt}", node, t, last
            err = g.edge_ok(last, x, a)
            if err:
                return False, f"leg {idx}: {err}", node, t, last
            node, last, t, admitted = g.head[x], x, b, True
        elif kind == "WAIT":
            if x != node:
                return False, f"leg {idx}: WAIT at node {x} while vehicle at {node}", node, t, last
            if b <= a:
                return False, f"leg {idx}: non-positive wait [{a}, {b}]", node, t, last
            # Check waitability & interval disjointness
            if not g.waitable[node]:
                return False, f"leg {idx}: node {node} is not waitable", node, t, last
            if b > g.H:
                return False, f"leg {idx}: wait ends at {b} > H={g.H}", node, t, last
            if _intersect([(a, b - 1)], g.W[node]):
                return False, f"leg {idx}: wait at node {node} [{a}, {b - 1}] overlaps W", node, t, last
            t, admitted = b, False
        else:
            return False, f"leg {idx}: unknown leg kind {kind!r}", node, t, last

    if expect_end_node is not None and node != expect_end_node:
        return False, f"ended at node {node}, expected {expect_end_node}", node, t, last

    if check_shelter_accept is not None:
        if not legs:
            if node in check_shelter_accept:
                if _contains(g.AN.get(node, []), t):
                    return True, f"origin {node} directly accepted at {t}", node, t, last
                if allow_direct_shelter_escape and not _contains(g.VBlock[node], t) and any(
                    _contains(g.A[inc_e], t) for inc_e in g.inc[node]
                ):
                    return True, f"origin shelter {node} directly safe at {t}", node, t, last
            return False, f"empty inbound legs and node {node} not accepted at {t}", node, t, last
        if not admitted:
            return False, "inbound leg ends with WAIT; shelter acceptance requires arrival over EDGE", node, t, last
        if node not in check_shelter_accept:
            return False, f"inbound leg arrives at node {node} not in task shelters", node, t, last
        if not _contains(g.A[last], t):
            return False, f"arrival over edge {last} at t={t} not in shelter acceptance A[{last}]", node, t, last

    return True, "ok", node, t, last


def verify_round_trip_witness(g: StandaloneGraph, task: dict, witness: dict) -> tuple[bool, str]:
    """Independently validate a full round-trip pickup witness (depot -> village -> load -> shelter)."""
    depot = int(task["depot"])
    depot_ready_t = int(task.get("depot_ready_t", 0))
    village = int(task["village"])
    tau_load = int(task["tau_load"])
    shelters = {int(s) for s in task["shelters"]}

    dep_t = int(witness["depot_depart_t"])
    if dep_t < depot_ready_t or dep_t > g.H:
        return False, f"depot_depart_t={dep_t} outside [{depot_ready_t}, {g.H}]"
    if _contains(g.VBlock[depot], depot_ready_t):
        return False, f"depot {depot} is hazard-blocked at ready time {depot_ready_t}"
    if dep_t > depot_ready_t:
        if not g.waitable[depot]:
            return False, f"depot {depot} is not waitable, cannot delay departure from {depot_ready_t} to {dep_t}"
        if _intersect([(depot_ready_t, dep_t - 1)], g.W[depot]):
            return False, f"pre-departure wait at depot {depot} [{depot_ready_t}, {dep_t - 1}] overlaps W[{depot}]"
    if _contains(g.VBlock[depot], dep_t):
        return False, f"depot {depot} is hazard-blocked at departure {dep_t}"

    # Outbound leg: depot -> village
    ok, msg, end_node, end_t, _ = _check_leg_sequence(
        g, depot, dep_t, witness["outbound_legs"], expect_end_node=village
    )
    if not ok:
        return False, f"outbound failed: {msg}"

    v_arr = int(witness["village_arrive_t"])
    if end_t != v_arr:
        return False, f"outbound ends at {end_t}, witness claims village_arrive_t={v_arr}"

    # Loading dwell [load_start_t, load_end_t] at village
    load_s = int(witness["load_start_t"])
    load_e = int(witness["load_end_t"])
    if load_s != v_arr:
        return False, f"load_start_t={load_s} != village_arrive_t={v_arr}"
    if load_e != load_s + tau_load:
        return False, f"load_end_t={load_e} != load_start_t + tau_load ({load_s + tau_load})"
    if load_e > g.H:
        return False, f"load_end_t={load_e} > H={g.H}"
    if _intersect([(load_s, load_e)], g.VBlock[village]):
        return False, f"loading dwell [{load_s}, {load_e}] overlaps village {village} hazard VBlock"

    # Optional post-loading wait at village before inbound leg
    v_dep = int(witness["village_depart_t"])
    if v_dep < load_e or v_dep > g.H:
        return False, f"village_depart_t={v_dep} outside [{load_e}, {g.H}]"
    if v_dep > load_e:
        if not g.waitable[village]:
            return False, f"post-loading wait [{load_e}, {v_dep}] at non-waitable village {village}"
        if _intersect([(load_e, v_dep - 1)], g.W[village]):
            return False, f"post-loading wait [{load_e}, {v_dep - 1}] overlaps W[{village}]"
    if _contains(g.VBlock[village], v_dep):
        return False, f"village {village} is hazard-blocked at inbound departure {v_dep}"

    # Inbound leg: village -> shelter (fresh turn state after loading stop)
    ok, msg, sh_node, sh_t, _ = _check_leg_sequence(
        g, village, v_dep, witness["inbound_legs"], check_shelter_accept=shelters
    )
    if not ok:
        return False, f"inbound failed: {msg}"

    if int(witness["shelter_node"]) != sh_node:
        return False, f"shelter_node mismatch: got {sh_node}, claimed {witness['shelter_node']}"
    if int(witness["shelter_arrive_t"]) != sh_t:
        return False, f"shelter_arrive_t mismatch: got {sh_t}, claimed {witness['shelter_arrive_t']}"

    return True, f"valid round-trip: depot {depot}@{dep_t} -> village {village}@{v_arr}..load..{v_dep} -> shelter {sh_node}@{sh_t}"


# ---------------------------------------------------------------------------
# Independent Reachability Check for Baseline Infeasibility / Expiry & Minimality
# ---------------------------------------------------------------------------

def _feasible_round_trip_vdep_intervals(g: StandaloneGraph, task: dict) -> list[tuple[int, int]]:
    """Independently compute the exact set of feasible inbound village-departure times t_vdep
    for a round-trip (depot, depot_ready_t) -> village -> tau_load -> shelters in graph g.

    Uses fast exact permanent-blocking scalar pass when M1-M4 hold, and full exact interval
    forward+backward fixed-point passes when reopenings or late openings are present.
    """
    depot = int(task["depot"])
    t0 = int(task.get("depot_ready_t", 0))
    village = int(task["village"])
    tau_load = int(task["tau_load"])
    shelters = {int(s) for s in task["shelters"]}
    H = g.H

    if t0 > H:
        return []

    vb_v_onset = g.VBlock[village][0][0] if g.VBlock[village] else INF
    w_v_onset = g.W[village][0][0] if g.W[village] else INF
    can_use_perm_fast = g.is_permanent() and g.waitable[village] and (w_v_onset >= vb_v_onset - 1)
    if can_use_perm_fast:
        # --- Exact permanent-blocking forward Dijkstra (earliest arrival at each edge/node) ---
        if _contains(g.VBlock[depot], t0):
            return []
        earliest_edge = [INF] * g.n_edges
        earliest_node = [INF] * g.n_nodes
        earliest_node[depot] = t0
        pq = []
        for j in g.out[depot]:
            bj = g.B[j][0][0] if g.B[j] else INF
            arr = t0 + g.d_at(j, t0)
            if t0 < bj and arr <= H:
                earliest_edge[j] = arr
                if arr < earliest_node[g.head[j]]:
                    earliest_node[g.head[j]] = arr
                heapq.heappush(pq, (arr, j))
        while pq:
            t, e = heapq.heappop(pq)
            if t != earliest_edge[e]:
                continue
            u = g.head[e]
            for j in g.out[u]:
                if (e, j) in g.forbidden:
                    continue
                bj = g.B[j][0][0] if g.B[j] else INF
                if t < bj:
                    arr = t + g.d_at(j, t)
                    if arr <= H and arr < earliest_edge[j]:
                        earliest_edge[j] = arr
                        if arr < earliest_node[g.head[j]]:
                            earliest_node[g.head[j]] = arr
                        heapq.heappush(pq, (arr, j))
        t_arr = earliest_node[village]
        if t_arr >= INF:
            return []
        vb_v = g.VBlock[village][0][0] if g.VBlock[village] else INF
        load_end = t_arr + tau_load
        if load_end > H or load_end >= vb_v:
            return []

        # --- Exact permanent-blocking backward max-min pass from task shelters ---
        pred = [[p for p in g.inc[g.tail[j]] if (p, j) not in g.forbidden] for j in range(g.n_edges)]
        lo_b = [g.B[j][0][0] if g.B[j] else INF for j in range(g.n_edges)]
        best_g = [-1] * g.n_edges
        heap = []
        for j in range(g.n_edges):
            if g.head[j] in shelters and g.A[j]:
                hi = g.A[j][0][1]
                best_g[j] = hi
                heapq.heappush(heap, (-hi, j))
        while heap:
            neg_k, j = heapq.heappop(heap)
            k = -neg_k
            if k != best_g[j]:
                continue
            dep_lim = g.latest_dep(j, k)
            if dep_lim < 0:
                continue
            base = min(dep_lim, lo_b[j] - 1)
            if base < 0:
                continue
            for p in pred[j]:
                if base > best_g[p]:
                    best_g[p] = base
                    heapq.heappush(heap, (-base, p))

        max_vdep = -1
        if village in shelters and g.AN.get(village):
            max_vdep = max(max_vdep, g.AN[village][0][1])
        for j in g.out[village]:
            if best_g[j] >= 0:
                dep_lim = g.latest_dep(j, best_g[j])
                if dep_lim >= 0:
                    cand = min(dep_lim, lo_b[j] - 1)
                    if cand > max_vdep:
                        max_vdep = cand
        if vb_v < INF:
            max_vdep = min(max_vdep, vb_v - 1)
        if max_vdep < load_end:
            return []
        return [(load_end, max_vdep)]

    # --- General dynamic graph (with reopenings / late openings / waiting) ---
    # 1. Exact forward interval propagation from (depot, t0)
    # F_edge[e]: arrival times at head(e) over edge e
    # Note: depot departure can be any t >= t0 reachable via valid waiting at depot (or just t0 if not waitable),
    # and departure itself must not be in VBlock[depot] (Wait: depot_depart_t >= t0; can wait BEFORE departing!).
    # In our model, outbound leg starts at depot_depart_t >= t0 with depot_depart_t not in VBlock[depot].
    # Notice: can a van wait at depot before departing if depot is NOT waitable? In our specification,
    # depot_depart_t can be any t >= t0 with t not in VBlock[depot] only if depot allows holding at staging
    # (waitable[depot] or immediate at t0). Let's match exact semantics:
    # Wait at depot before departure is allowed iff depot is waitable (and t not in W[depot]),
    # OR starting directly at t0 (if t0 not in VBlock[depot]).
    F_start = _subtract_all([(t0, H)], g.VBlock[depot]) if g.waitable[depot] else (
        [(t0, t0)] if not _contains(g.VBlock[depot], t0) else []
    )
    # Wait: if depot is waitable, waiting from t0 to dep_t requires [t0, dep_t-1] disjoint from W[depot]
    if g.waitable[depot] and not _contains(g.VBlock[depot], t0):
        w_next = _min_above(g.W[depot], t0 - 1)
        hi_wait = H if w_next is None else w_next
        F_start = _subtract_all([(t0, hi_wait)], g.VBlock[depot])
    elif not _contains(g.VBlock[depot], t0):
        F_start = [(t0, t0)]
    else:
        F_start = []

    F_edge = [[] for _ in range(g.n_edges)]
    F_node = [[] for _ in range(g.n_nodes)]
    for p in F_start:
        _add_inplace(F_node[depot], p)

    succ = [[s for s in g.out[g.head[e]] if (e, s) not in g.forbidden] for e in range(g.n_edges)]
    fheap = []

    def _push_fedge(j, pieces):
        for p in pieces:
            new_p = _subtract_one(p, F_edge[j])
            if not new_p:
                continue
            hv = g.head[j]
            if g.waitable[hv]:
                ext = []
                for a, b in new_p:
                    wn = _min_above(g.W[hv], b - 1)
                    hi2 = H if wn is None else wn
                    ext.extend(_subtract_one((a, max(b, hi2)), F_edge[j]))
                new_p = _subtract_all(_norm(ext, 0, H), F_edge[j])
            for q in new_p:
                _add_inplace(F_edge[j], q)
                _add_inplace(F_node[hv], q)
                heapq.heappush(fheap, (q[0], j, q[0], q[1]))

    for j in g.out[depot]:
        d = g.D[j]
        valid = _subtract_all([(a, min(b, H - d)) for a, b in F_start if a <= H - d], g.B[j])
        if valid:
            _push_fedge(j, [(a + d, b + d) for a, b in valid])

    while fheap:
        _, e, lo, hi = heapq.heappop(fheap)
        for j in succ[e]:
            d = g.D[j]
            if lo > H - d:
                continue
            valid = _subtract_one((lo, min(hi, H - d)), g.B[j])
            if valid:
                _push_fedge(j, [(a + d, b + d) for a, b in valid])

    arr_v = F_node[village]
    if not arr_v:
        return []
    safe_load = _safe_dwell_starts(g.VBlock[village], tau_load, H)
    load_starts = _intersect(arr_v, safe_load)
    if not load_starts:
        return []
    post_load = [(a + tau_load, b + tau_load) for a, b in load_starts]
    if g.waitable[village]:
        ext = []
        for a, b in post_load:
            wn = _min_above(g.W[village], b - 1)
            hi2 = H if wn is None else wn
            ext.append((a, max(b, hi2)))
        post_load = _norm(ext, 0, H)
    post_load = _subtract_all(post_load, g.VBlock[village])
    if not post_load:
        return []

    # 2. Exact backward interval propagation from shelters
    pred = [[p for p in g.inc[g.tail[j]] if (p, j) not in g.forbidden] for j in range(g.n_edges)]
    R = [[] for _ in range(g.n_edges)]
    bheap = []
    A_filt = [g.A[j] if g.head[j] in shelters else [] for j in range(g.n_edges)]
    for j in range(g.n_edges):
        for lo, hi in A_filt[j]:
            heapq.heappush(bheap, (-hi, j, lo, hi))
    while bheap:
        _, j, lo, hi = heapq.heappop(bheap)
        a, b = max(lo - g.D[j], 0), hi - g.D[j]
        if a > b:
            continue
        cand = _subtract_one((a, b), g.B[j])
        if not cand:
            continue
        for s in pred[j]:
            new_p = _subtract_all(cand, R[s])
            if not new_p:
                continue
            hv = g.head[s]
            if g.waitable[hv]:
                ext = []
                for p_lo, p_hi in new_p:
                    w = _max_below(g.W[hv], p_lo)
                    lo2 = 0 if w is None else max(w + 1, 0)
                    ext.extend(_subtract_one((min(p_lo, lo2), p_hi), R[s]))
                new_p = _subtract_all(_norm(ext, 0, H), R[s])
            for p in new_p:
                _add_inplace(R[s], p)
                for q in _subtract_one(p, A_filt[s]):
                    heapq.heappush(bheap, (-q[1], s, q[0], q[1]))

    G_back = [_norm(R[j] + A_filt[j], 0, H) for j in range(g.n_edges)]
    in_feas = []
    for j in g.out[village]:
        for lo, hi in G_back[j]:
            a, b = max(lo - g.D[j], 0), hi - g.D[j]
            if a <= b:
                in_feas.extend(_subtract_one((a, b), g.B[j]))
    in_feas = _norm(in_feas, 0, H)
    if g.waitable[village] and in_feas:
        ext_in = []
        for lo, hi in in_feas:
            w = _max_below(g.W[village], lo)
            lo2 = 0 if w is None else max(w + 1, 0)
            ext_in.append((min(lo, lo2), hi))
        in_feas = _norm(ext_in, 0, H)
    if village in shelters and g.AN.get(village):
        in_feas = _norm(in_feas + g.AN[village], 0, H)
    in_feas = _subtract_all(in_feas, g.VBlock[village])

    return _intersect(post_load, in_feas)


def _compute_backward_escape_table(g: StandaloneGraph, shelters: set[int]):
    """Compute exact backward shelter-escape table on `g` (permanent fast path or general intervals)."""
    H = g.H
    pred = [[p for p in g.inc[g.tail[j]] if (p, j) not in g.forbidden] for j in range(g.n_edges)]
    if g.is_permanent():
        lo_b = [g.B[j][0][0] if g.B[j] else INF for j in range(g.n_edges)]
        best_g = [-1] * g.n_edges
        heap = []
        for j in range(g.n_edges):
            if g.head[j] in shelters and g.A[j]:
                hi = g.A[j][0][1]
                best_g[j] = hi
                heapq.heappush(heap, (-hi, j))
        while heap:
            neg_k, j = heapq.heappop(heap)
            k = -neg_k
            if k != best_g[j]:
                continue
            dep_lim = g.latest_dep(j, k)
            if dep_lim < 0:
                continue
            base = min(dep_lim, lo_b[j] - 1)
            if base < 0:
                continue
            for p in pred[j]:
                if base > best_g[p]:
                    best_g[p] = base
                    heapq.heappush(heap, (-base, p))
        return ("perm", best_g, lo_b)

    R = [[] for _ in range(g.n_edges)]
    bheap = []
    A_filt = [g.A[j] if g.head[j] in shelters else [] for j in range(g.n_edges)]
    for j in range(g.n_edges):
        for lo, hi in A_filt[j]:
            heapq.heappush(bheap, (-hi, j, lo, hi))
    while bheap:
        _, j, lo, hi = heapq.heappop(bheap)
        a, b = max(lo - g.D[j], 0), hi - g.D[j]
        if a > b:
            continue
        cand = _subtract_one((a, b), g.B[j])
        if not cand:
            continue
        for s in pred[j]:
            new_p = _subtract_all(cand, R[s])
            if not new_p:
                continue
            hv = g.head[s]
            if g.waitable[hv]:
                ext = []
                for p_lo, p_hi in new_p:
                    w = _max_below(g.W[hv], p_lo)
                    lo2 = 0 if w is None else max(w + 1, 0)
                    ext.extend(_subtract_one((min(p_lo, lo2), p_hi), R[s]))
                new_p = _subtract_all(_norm(ext, 0, H), R[s])
            for p in new_p:
                _add_inplace(R[s], p)
                for q in _subtract_one(p, A_filt[s]):
                    heapq.heappush(bheap, (-q[1], s, q[0], q[1]))
    G_back = [_norm(R[j] + A_filt[j], 0, H) for j in range(g.n_edges)]
    return ("gen", G_back, None)


def _can_escape_from_state(
    g: StandaloneGraph,
    node: int,
    t: int,
    shelters: set[int],
    last_edge: int | None,
    back_table,
) -> bool:
    """Return True iff a vehicle at `(node, t, last_edge)` has a valid escape route to a task shelter on `g`."""
    if t < 0 or t > g.H or _contains(g.VBlock[node], t):
        return False
    if node in shelters:
        if _contains(g.AN.get(node, []), t) or any(_contains(g.A[inc_e], t) for inc_e in g.inc[node]):
            return True
    mode = back_table[0]
    if mode == "perm":
        best_g, lo_b = back_table[1], back_table[2]
        for j in g.out[node]:
            if last_edge is not None and (last_edge, j) in g.forbidden:
                continue
            if best_g[j] >= 0 and t < lo_b[j] and t + g.d_at(j, t) <= best_g[j]:
                return True
        return False
    G_back = back_table[1]
    in_feas = []
    for j in g.out[node]:
        if last_edge is not None and (last_edge, j) in g.forbidden:
            continue
        for lo, hi in G_back[j]:
            a, b = max(lo - g.D[j], 0), hi - g.D[j]
            if a <= b:
                in_feas.extend(_subtract_one((a, b), g.B[j]))
    in_feas = _norm(in_feas, 0, g.H)
    if g.waitable[node] and in_feas:
        ext_in = []
        for lo, hi in in_feas:
            w = _max_below(g.W[node], lo)
            lo2 = 0 if w is None else max(w + 1, 0)
            ext_in.append((min(lo, lo2), hi))
        in_feas = _norm(ext_in, 0, g.H)
    in_feas = _subtract_all(in_feas, g.VBlock[node])
    return _contains(in_feas, t)


def verify_abort_safety_block(
    g0: StandaloneGraph,
    g_def: StandaloneGraph,
    task: dict,
    witness: dict,
    ab: dict,
) -> tuple[bool, str]:
    """Independently verify optional Part (iv) abort_safety / PNR certification on unheld baseline g0."""
    depot = int(task["depot"])
    village = int(task["village"])
    shelters = {int(s) for s in task["shelters"]}
    dep_t = int(witness["depot_depart_t"])
    v_arr = int(witness["village_arrive_t"])
    load_e = int(witness["load_end_t"])

    # Reconstruct exact outbound checkpoints from the verified defense witness
    out_ckpts: list[tuple[int, int, int | None]] = [(depot, dep_t, None)]
    last_e: int | None = None
    for leg in witness["outbound_legs"]:
        kind, x, a, b = leg[0], int(leg[1]), int(leg[2]), int(leg[3])
        if kind == "EDGE":
            last_e = x
            out_ckpts.append((g_def.head[x], b, last_e))
        elif kind == "WAIT":
            out_ckpts.append((x, b, last_e))
    m = len(out_ckpts) - 1

    phase = ab.get("pnr_phase")
    if phase not in ("full_abort_safe", "loading", "outbound", "immediate_exposure"):
        return False, f"unknown abort_safety pnr_phase={phase!r}"

    pnr_s = ab.get("pnr_abort_hold_s")
    pnr_node = ab.get("pnr_node")
    exp_s = ab.get("entrapment_exposure_s")
    ab_legs = ab.get("abort_witness_legs", [])
    back_table = _compute_backward_escape_table(g0, shelters)

    if phase == "immediate_exposure":
        if pnr_s is not None:
            return False, f"immediate_exposure requires pnr_abort_hold_s=None, got {pnr_s}"
        if int(pnr_node) != depot:
            return False, f"immediate_exposure requires pnr_node={depot}, got {pnr_node}"
        if ab_legs:
            return False, "immediate_exposure must have empty abort_witness_legs"
        if int(exp_s) != max(0, load_e - dep_t):
            return False, f"immediate_exposure entrapment_exposure_s={exp_s} != {max(0, load_e - dep_t)}"
        if _can_escape_from_state(g0, depot, dep_t, shelters, None, back_table):
            return False, f"immediate_exposure claimed, but (depot={depot}, t={dep_t}) IS escapable on unheld g0"
        return True, f"phase=immediate_exposure, pnr_s=None, exposure_s={exp_s}"

    if pnr_s is None:
        return False, f"phase={phase} requires integer pnr_abort_hold_s, got None"
    pnr_t = int(pnr_s)

    if phase == "full_abort_safe":
        if pnr_t != load_e or int(pnr_node) != village or int(exp_s) != 0:
            return False, (
                f"full_abort_safe mismatch: pnr_t={pnr_t} (exp {load_e}), "
                f"pnr_node={pnr_node} (exp {village}), exposure_s={exp_s} (exp 0)"
            )
        for k in range(m + 1):
            uk, tk, lek = out_ckpts[k]
            if not _can_escape_from_state(g0, uk, tk, shelters, None if k == m else lek, back_table):
                return False, f"full_abort_safe failed: outbound checkpoint {k} (node={uk}, t={tk}) not escapable on unheld g0"
        ok_esc, msg_esc, sh_n, sh_t, _ = _check_leg_sequence(
            g0, village, load_e, ab_legs,
            check_shelter_accept=shelters, initial_last_edge=None, allow_direct_shelter_escape=True,
        )
        if not ok_esc:
            return False, f"full_abort_safe abort_witness_legs invalid on unheld g0: {msg_esc}"
    elif phase == "loading":
        if not (v_arr <= pnr_t < load_e) or int(pnr_node) != village:
            return False, f"loading PNR out of range: pnr_t={pnr_t} not in [{v_arr}, {load_e}) or node={pnr_node} != {village}"
        if int(exp_s) != load_e - pnr_t:
            return False, f"loading entrapment_exposure_s={exp_s} != {load_e - pnr_t}"
        for k in range(m + 1):
            uk, tk, lek = out_ckpts[k]
            if not _can_escape_from_state(g0, uk, tk, shelters, None if k == m else lek, back_table):
                return False, f"loading PNR failed: outbound checkpoint {k} (node={uk}, t={tk}) not escapable on unheld g0"
        ok_esc, msg_esc, sh_n, sh_t, _ = _check_leg_sequence(
            g0, village, pnr_t, ab_legs,
            check_shelter_accept=shelters, initial_last_edge=None, allow_direct_shelter_escape=True,
        )
        if not ok_esc:
            return False, f"loading abort_witness_legs invalid on unheld g0: {msg_esc}"
        if _can_escape_from_state(g0, village, pnr_t + 1, shelters, None, back_table):
            return False, f"loading PNR not tight: (village={village}, t={pnr_t + 1}) is STILL escapable on unheld g0"
    else:  # phase == "outbound"
        k_idx = ab.get("pnr_checkpoint_idx")
        if k_idx is None or not (0 <= int(k_idx) < m):
            return False, f"outbound PNR invalid pnr_checkpoint_idx={k_idx} (expected 0..{m - 1})"
        k_idx = int(k_idx)
        uk, tk, lek = out_ckpts[k_idx]
        if int(pnr_node) != uk or pnr_t != tk:
            return False, f"outbound PNR mismatch at idx={k_idx}: got (node={pnr_node}, t={pnr_t}), expected ({uk}, {tk})"
        if int(exp_s) != max(0, load_e - pnr_t):
            return False, f"outbound entrapment_exposure_s={exp_s} != {max(0, load_e - pnr_t)}"
        for j in range(k_idx + 1):
            uj, tj, lej = out_ckpts[j]
            if not _can_escape_from_state(g0, uj, tj, shelters, lej, back_table):
                return False, f"outbound PNR failed: earlier checkpoint {j} (node={uj}, t={tj}) not escapable on unheld g0"
        ok_esc, msg_esc, sh_n, sh_t, _ = _check_leg_sequence(
            g0, uk, tk, ab_legs,
            check_shelter_accept=shelters, initial_last_edge=lek, allow_direct_shelter_escape=True,
        )
        if not ok_esc:
            return False, f"outbound abort_witness_legs invalid on unheld g0: {msg_esc}"
        un, tn, len_nxt = out_ckpts[k_idx + 1]
        if _can_escape_from_state(g0, un, tn, shelters, None if (k_idx + 1) == m else len_nxt, back_table):
            return False, f"outbound PNR not tight: next checkpoint {k_idx + 1} (node={un}, t={tn}) is STILL escapable on unheld g0"

    if ab.get("abort_shelter_node") is not None and int(ab["abort_shelter_node"]) != sh_n:
        return False, f"abort_shelter_node={ab['abort_shelter_node']} != witness shelter {sh_n}"
    if ab.get("abort_shelter_arrive_t") is not None and int(ab["abort_shelter_arrive_t"]) != sh_t:
        return False, f"abort_shelter_arrive_t={ab['abort_shelter_arrive_t']} != witness arrival {sh_t}"
    return True, f"phase={phase}, pnr_s={pnr_t}, exposure_s={exp_s}, escape_shelter={sh_n}@{sh_t}s"


def _haversine_m(c1, c2):
    lon1, lat1 = math.radians(c1[0]), math.radians(c1[1])
    lon2, lat2 = math.radians(c2[0]), math.radians(c2[1])
    dlon = lon2 - lon1
    dlat = lat2 - lat1
    a = math.sin(dlat * 0.5) ** 2 + math.cos(lat1) * math.cos(lat2) * (math.sin(dlon * 0.5) ** 2)
    return 2.0 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def _flight_s(c1, c2, cruise_kmh, use_geodetic):
    dm = _haversine_m(c1, c2) if use_geodetic else math.hypot(c2[0] - c1[0], c2[1] - c1[1])
    if dm <= 1e-6:
        return 0
    return max(1, int(math.ceil(dm / (cruise_kmh * 1000.0 / 3600.0))))


def _node_fa_conservative(g: StandaloneGraph, u: int):
    fa = g.node_fire_arrival_s.get(u)
    if g.VBlock[u]:
        b0 = g.VBlock[u][0][0]
        fa = b0 if fa is None else min(fa, b0)
    return fa


def _standalone_local_tra_exists(g: StandaloneGraph, village: int, candidate_nodes: set[int], max_radius_m: float, walk_speed_ms: float) -> bool:
    """Independently check whether ANY unburned node in `candidate_nodes` is reachable from `village`
    within `max_radius_m` road distance via foot walk (`walk_speed_ms`) OR local shuttle (`g.D`)."""
    fa_v = _node_fa_conservative(g, village)
    if fa_v is not None and fa_v == 0:
        return False
    valid_cands = {u for u in candidate_nodes if 0 <= u < g.n_nodes and _node_fa_conservative(g, u) is None}
    if not valid_cands:
        return False
    if village in valid_cands:
        return True
    B_start = [g.B[e][0][0] if g.B[e] else INF for e in range(g.n_edges)]

    for mode in ("walk", "local_shuttle"):
        labels = {village: [(0.0, 0)]}
        pq = [(0, 0.0, village)]
        while pq:
            t_cur, d_cur, u = heapq.heappop(pq)
            if any(ld <= d_cur + 1e-6 and lt < t_cur for ld, lt in labels.get(u, ())):
                continue
            if u != village and u in valid_cands:
                return True
            fa_u = _node_fa_conservative(g, u)
            if fa_u is not None and t_cur >= fa_u:
                continue
            for e in g.out[u]:
                nd = d_cur + g.length_m[e]
                if nd > max_radius_m + 1e-9:
                    continue
                dt = max(1, int(math.ceil(max(0.0, g.length_m[e]) / walk_speed_ms))) if mode == "walk" else g.D[e]
                nt = t_cur + dt
                if nt > g.H or t_cur >= B_start[e]:
                    continue
                if mode == "walk" and B_start[e] < INF and nt > B_start[e] + g.D[e]:
                    continue
                w = g.head[e]
                fa_w = _node_fa_conservative(g, w)
                if fa_w is not None and nt >= fa_w:
                    continue
                cur_labs = labels.get(w, [])
                if any(ld <= nd + 1e-6 and lt <= nt for ld, lt in cur_labs):
                    continue
                labels[w] = [(ld, lt) for ld, lt in cur_labs if not (nd <= ld + 1e-6 and nt <= lt)] + [(nd, nt)]
                heapq.heappush(pq, (nt, nd, w))
    return False


def verify_full_loop_escalation_block(
    gdict: dict,
    g0: StandaloneGraph,
    base_ivs: list[tuple[int, int]],
    task: dict,
    holds: dict[int, int],
    fl: dict,
) -> tuple[bool, str]:
    """Independently verify optional Part (v) Full-Loop Escalation block:
      - Failure-cause diagnosis consistency against g_cong and g_free
      - Tier 2 Police priority-lane speed restoration and 10-min safety margins
      - Tier 3 Aviation wind/night grounding gate & straight-line sortie timing OR local TRA / pre-fire proof.
    """
    tier = fl.get("resolution_tier")
    if tier not in VALID_TIERS:
        return False, f"unknown resolution_tier={tier!r}"

    village = int(task["village"])
    shelters = {int(s) for s in task["shelters"]}
    details: list[str] = [f"tier={tier}"]

    # 1. Failure-cause diagnosis verification
    diag = fl.get("diagnosis")
    if diag is not None:
        cause = diag.get("cause")
        if cause not in VALID_CAUSES:
            return False, f"unknown diagnosis cause={cause!r}"
        actual_cong = bool(base_ivs)
        if bool(diag.get("feasible_on_g_cong")) != actual_cong:
            return False, f"diagnosis feasible_on_g_cong={diag.get('feasible_on_g_cong')} != actual {actual_cong}"
        g_free = StandaloneGraph(gdict, holds=None, use_D_free=True)
        free_ivs = _feasible_round_trip_vdep_intervals(g_free, task)
        actual_free = bool(free_ivs)
        if bool(diag.get("feasible_on_g_free")) != actual_free:
            return False, f"diagnosis feasible_on_g_free={diag.get('feasible_on_g_free')} != actual {actual_free}"

        if cause == "OPEN_TIER0" and not actual_cong:
            return False, "OPEN_TIER0 claimed but g_cong is infeasible"
        if cause == "CAUSE_CONGESTION_ONLY" and (actual_cong or not actual_free):
            return False, f"CAUSE_CONGESTION_ONLY requires cong=False & free=True, got cong={actual_cong}, free={actual_free}"
        if cause in ("CAUSE_FIRE_HOLDABLE", "CAUSE_JOINT_FIRE_AND_CONGESTION", "CAUSE_UNHOLDABLE_CUTOFF"):
            if actual_cong or actual_free:
                return False, f"{cause} requires cong=False & free=False, got cong={actual_cong}, free={actual_free}"
        if cause == "CAUSE_JOINT_FIRE_AND_CONGESTION" and diag.get("verify_single_agency_infeasible", False):
            # Prove neither Forest holds alone (no Police) nor Police alone (no Forest holds) suffices!
            t2 = fl.get("tier2_police") or {}
            active_pids = [int(p) for p in t2.get("active_police_corridors", [])]
            pf = float(t2.get("emergency_lane_factor", 1.2))
            if not holds or not active_pids:
                return False, "CAUSE_JOINT_FIRE_AND_CONGESTION verification requires non-empty forest holds AND police corridors"
            g_f_only = StandaloneGraph(gdict, holds=holds)
            if _feasible_round_trip_vdep_intervals(g_f_only, task):
                return False, "CAUSE_JOINT_FIRE_AND_CONGESTION failed: Forest holds alone already unlock village on g_cong"
            g_p_only = StandaloneGraph(gdict, holds=None, police_corridors_active=active_pids, police_factor=pf)
            if _feasible_round_trip_vdep_intervals(g_p_only, task):
                return False, "CAUSE_JOINT_FIRE_AND_CONGESTION failed: Police contraflow alone already unlocks village"
        details.append(f"cause={cause}")

    # 2. Tier 2 Police priority-lane consistency
    t2 = fl.get("tier2_police")
    if t2 is not None:
        active_pids = [int(p) for p in t2.get("active_police_corridors", [])]
        pf = float(t2.get("emergency_lane_factor", 1.2))
        if pf < 1.0:
            return False, f"invalid emergency_lane_factor={pf} (< 1.0)"
        buf_s = int(t2.get("police_reach_buffer_s", 600))
        if tier in ("TIER_2_POLICE", "JOINT_TIER_1_2") and not active_pids:
            return False, f"resolution_tier={tier} requires at least one active police corridor"
        if tier == "JOINT_TIER_1_2" and not holds:
            return False, "resolution_tier=JOINT_TIER_1_2 requires non-empty forest corridor_holds"
        if active_pids:
            if "D_free" not in gdict or gdict["D_free"] is None:
                return False, "Tier 2 police verification requires graph.D_free"
            margins = t2.get("corridor_margins", {})
            for pid in active_pids:
                if pid not in g0.police_corridors:
                    return False, f"active police corridor {pid} missing from graph.police_corridors"
                edges_p = g0.police_corridors[pid]
                if not any(
                    min(g0.D[e], max(g0.D_free[e], int(round(pf * g0.D_free[e])))) < g0.D[e]
                    for e in edges_p
                ):
                    return False, f"police corridor {pid} has zero speed restoration (no congested edges)"
                m_info = margins.get(str(pid))
                if m_info is not None:
                    pt = m_info.get("police_travel_s")
                    if pt is None:
                        return False, f"police corridor {pid} unreachable (police_travel_s=None)"
                    pt = int(pt)
                    eb = m_info.get("earliest_block_s")
                    if eb is not None:
                        if int(eb) <= 0 or pt + buf_s > int(eb):
                            return False, f"police corridor {pid} violates 10-min fire margin: {pt}+{buf_s} > {eb}"
                    pdl = m_info.get("peak_deadline_s")
                    if pdl is not None and pt + buf_s > int(pdl):
                        return False, f"police corridor {pid} violates peak deadline: {pt}+{buf_s} > {pdl}"
            details.append(f"police={active_pids}")

    # 2b. Ground Tiers 0-2 Infeasibility Proof verification
    if tier == "GROUND_INFEASIBLE_TIERS_0_2":
        gi = fl.get("ground_infeasibility")
        if not isinstance(gi, dict):
            return False, "GROUND_INFEASIBLE_TIERS_0_2 requires ground_infeasibility block"
        sub = gi.get("sub_reason")
        if sub == "ALREADY_BURNING_AT_T0":
            if not _contains(g0.VBlock[village], 0):
                return False, f"ALREADY_BURNING_AT_T0 claimed, but village {village} is not blocked at t=0"
        elif sub == "DISCONNECTED_ON_CLEAR_GRAPH":
            gdict_clear = dict(gdict)
            gdict_clear["B"] = {}
            gdict_clear["W"] = {}
            gdict_clear["VBlock"] = {}
            g_clr = StandaloneGraph(gdict_clear, holds=None, use_D_free=True)
            if _feasible_round_trip_vdep_intervals(g_clr, task):
                return False, "DISCONNECTED_ON_CLEAR_GRAPH claimed, but village IS feasible on clear graph"
        elif sub == "VILLAGE_BURNS_BEFORE_VAN_LOADING":
            if not g0.VBlock[village]:
                return False, "VILLAGE_BURNS_BEFORE_VAN_LOADING claimed, but village has no VBlock"
            vb0 = g0.VBlock[village][0][0]
            # Shortest unblocked free-flow travel time from depot_ready_t to village
            depot = int(task["depot"])
            t_ready = int(task.get("depot_ready_t", 0))
            tau_load = int(task["tau_load"])
            dist_c = [INF] * g0.n_nodes
            dist_c[depot] = t_ready
            pq_c = [(t_ready, depot)]
            while pq_c:
                tc_u, u_c = heapq.heappop(pq_c)
                if tc_u != dist_c[u_c]:
                    continue
                if u_c == village:
                    break
                for e_c in g0.out[u_c]:
                    nt_c = tc_u + g0.D_free[e_c]
                    w_c = g0.head[e_c]
                    if nt_c < dist_c[w_c]:
                        dist_c[w_c] = nt_c
                        heapq.heappush(pq_c, (nt_c, w_c))
            if dist_c[village] < INF and dist_c[village] + tau_load < vb0:
                return False, (
                    f"VILLAGE_BURNS_BEFORE_VAN_LOADING failed: unblocked arrival+load "
                    f"{dist_c[village] + tau_load} < VBlock={vb0}"
                )
        elif sub == "POLICE_BUFFER_EXCEEDED_ON_CONGESTED_ROUTE":
            # Village feasible on g_free, but infeasible even with ALL admissible Police corridors at factor=1.0
            adm_pids = [int(p) for p in gi.get("admissible_police_corridors", [])]
            if adm_pids:
                g_p_all = StandaloneGraph(gdict, holds=None, police_corridors_active=adm_pids, police_factor=1.0)
                if _feasible_round_trip_vdep_intervals(g_p_all, task):
                    return False, "POLICE_BUFFER_EXCEEDED_ON_CONGESTED_ROUTE failed: admissible police corridors DO unlock village"
        elif sub in ("CREW_UNREACHABLE_BEFORE_FIRE", "EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET", "EXCEEDS_PNR_SAFETY_CAP"):
            # Must already be infeasible on g_free (checked in diagnosis); if upper-bound holds supplied, verify!
            ub_holds = gi.get("upper_bound_infeasible_holds")
            if isinstance(ub_holds, dict) and ub_holds:
                h_ub = {int(k): int(v) for k, v in ub_holds.items()}
                g_ub = StandaloneGraph(gdict, holds=h_ub, use_D_free=True)
                if _feasible_round_trip_vdep_intervals(g_ub, task):
                    return False, f"{sub}: upper_bound_infeasible_holds DID unlock village on g_free"
        else:
            return False, f"unknown ground_infeasibility sub_reason={sub!r}"
        details.append(f"ground_infeas={sub}")

    # 3. Tier 3 Aviation grounding gate & helicopter sortie verification
    t3_av = fl.get("tier3_aviation")
    av_flyable = None
    if t3_av is not None:
        gate = t3_av.get("gate")
        if not isinstance(gate, dict):
            return False, "tier3_aviation missing gate dict"
        w_ms = gate.get("wind_ms")
        w_ceil = float(gate["wind_ceiling_ms"])
        l_hr = int(gate["local_hour"]) % 24
        nvg = bool(gate["nvg_enabled"])
        lz_margin = int(gate.get("lz_margin_s", 300))
        exp_night = l_hr in NIGHT_VFR_HOURS
        if bool(gate.get("is_night")) != exp_night:
            return False, f"aviation gate is_night={gate.get('is_night')} != expected {exp_night} for hour {l_hr}"
        if w_ms is None:
            exp_status = "GROUNDED_MISSING_WEATHER"
        else:
            w_fail = float(w_ms) > w_ceil
            n_fail = exp_night and (not nvg)
            if w_fail and n_fail:
                exp_status = "GROUNDED_HIGH_WIND_AND_NIGHT"
            elif w_fail:
                exp_status = "GROUNDED_HIGH_WIND"
            elif n_fail:
                exp_status = "GROUNDED_NIGHT_VFR"
            else:
                exp_status = "FLYABLE"
        exp_flyable = (exp_status == "FLYABLE")
        if gate.get("status") != exp_status or bool(gate.get("flyable")) != exp_flyable or bool(gate.get("grounded")) != (not exp_flyable):
            return False, (
                f"aviation gate inconsistent: claimed ({gate.get('status')}, flyable={gate.get('flyable')}), "
                f"expected ({exp_status}, flyable={exp_flyable})"
            )
        av_flyable = exp_flyable
        details.append(f"aviation={exp_status}")

        if tier == "TIER_3_HELICOPTER":
            if not exp_flyable:
                return False, f"TIER_3_HELICOPTER claimed while aviation gate is {exp_status}"
            sw = t3_av.get("sortie_witness")
            if not isinstance(sw, dict):
                return False, "TIER_3_HELICOPTER missing sortie_witness"
            use_geo = bool(t3_av.get("use_geodetic", True))
            cruise_kmh = float(t3_av.get("cruise_speed_kmh", 180.0))
            heli_cap = int(t3_av.get("heli_capacity", 6))
            load_dw = int(t3_av.get("load_dwell_s", 480))
            unld_dw = int(t3_av.get("unload_dwell_s", 300))

            s_node = int(sw["start_node"])
            v_node = int(sw["village"])
            sh_node = int(sw["shelter"])
            if v_node != village:
                return False, f"helicopter sortie village={v_node} != task village={village}"
            if sh_node not in shelters:
                return False, f"helicopter sortie shelter={sh_node} not in task shelters"
            res_n = int(sw["residents_transported"])
            if not (1 <= res_n <= heli_cap):
                return False, f"helicopter residents_transported={res_n} outside [1, {heli_cap}]"
            for nd in (s_node, v_node, sh_node):
                if nd not in g0.node_coords:
                    return False, f"helicopter verification requires graph.node_coords[{nd}]"

            exp_fl_out = _flight_s(g0.node_coords[s_node], g0.node_coords[v_node], cruise_kmh, use_geo)
            exp_fl_in = _flight_s(g0.node_coords[v_node], g0.node_coords[sh_node], cruise_kmh, use_geo)
            if int(sw["flight_out_s"]) != exp_fl_out:
                return False, f"helicopter flight_out_s={sw['flight_out_s']} != exact {exp_fl_out}"
            if int(sw["flight_in_s"]) != exp_fl_in:
                return False, f"helicopter flight_in_s={sw['flight_in_s']} != exact {exp_fl_in}"
            dep_s = int(sw["depart_start_t"])
            arr_v = int(sw["arrive_village_t"])
            dep_v = int(sw["depart_village_t"])
            arr_sh = int(sw["arrive_shelter_t"])
            unld_t = int(sw["unload_complete_t"])
            if dep_s < 0 or arr_v != dep_s + exp_fl_out or dep_v != arr_v + load_dw:
                return False, "helicopter outbound / loading timestamps inconsistent"
            if arr_sh != dep_v + exp_fl_in or unld_t != arr_sh + unld_dw or unld_t > g0.H:
                return False, "helicopter inbound / unload timestamps inconsistent or exceed H"

            # LZ fire-arrival safety margin checks (village LZ and shelter LZ)
            fa_v = g0.node_fire_arrival_s.get(v_node)
            if g0.VBlock[v_node]:
                fa_v = g0.VBlock[v_node][0][0] if fa_v is None else min(fa_v, g0.VBlock[v_node][0][0])
            if fa_v is not None:
                if fa_v == 0 or dep_v + lz_margin > fa_v:
                    return False, f"village LZ safety violated: dep_v={dep_v}+margin={lz_margin} > fa_v={fa_v}"
            fa_sh = g0.node_fire_arrival_s.get(sh_node)
            if g0.VBlock[sh_node]:
                fa_sh = g0.VBlock[sh_node][0][0] if fa_sh is None else min(fa_sh, g0.VBlock[sh_node][0][0])
            if fa_sh is not None:
                if fa_sh == 0 or unld_t + lz_margin > fa_sh:
                    return False, f"shelter LZ safety violated: unld_t={unld_t}+margin={lz_margin} > fa_sh={fa_sh}"
            details.append(f"heli_sortie={s_node}->{v_node}@{arr_v}..{dep_v}->{sh_node}@{arr_sh}({res_n}r)")

    # 4. Tier 3 Local TRA / Pre-Fire Evac Required verification
    t3_tra = fl.get("tier3_tra")
    if tier in ("TIER_3_LOCAL_TRA", "PRE_FIRE_EVAC_REQUIRED"):
        if not isinstance(t3_tra, dict):
            return False, f"{tier} requires tier3_tra block"
        max_rad = float(t3_tra.get("max_radius_m", 2000.0))
        walk_spd = float(t3_tra.get("walk_speed_ms", 1.2))
        if tier == "TIER_3_LOCAL_TRA":
            if t3_tra.get("status") != "TRA_CERTIFIED":
                return False, f"TIER_3_LOCAL_TRA requires tier3_tra.status=TRA_CERTIFIED, got {t3_tra.get('status')}"
            mode = t3_tra.get("mode")
            if mode not in ("walk", "local_shuttle"):
                return False, f"invalid TRA mode={mode!r}"
            tra_node = int(t3_tra["tra_node"])
            fa_v0 = _node_fa_conservative(g0, village)
            if fa_v0 is not None and fa_v0 == 0:
                return False, f"village {village} is already burning at t=0; cannot certify TRA egress"
            if _node_fa_conservative(g0, tra_node) is not None:
                return False, f"TRA node {tra_node} is NOT unburned through H"
            legs = t3_tra.get("witness_legs", [])
            cur = village
            t_cur = 0
            tot_dist = 0.0
            B_start = [g0.B[e][0][0] if g0.B[e] else INF for e in range(g0.n_edges)]
            for idx, leg in enumerate(legs):
                if not isinstance(leg, (list, tuple)) or len(leg) != 4 or leg[0] != "EDGE":
                    return False, f"TRA witness leg {idx} malformed: {leg!r}"
                eid, a, b = int(leg[1]), int(leg[2]), int(leg[3])
                if not (0 <= eid < g0.n_edges) or g0.tail[eid] != cur or a != t_cur:
                    return False, f"TRA leg {idx} discontinuity at node={cur}, t={t_cur}"
                exp_dt = max(1, int(math.ceil(max(0.0, g0.length_m[eid]) / walk_spd))) if mode == "walk" else g0.D[eid]
                if b != a + exp_dt or b > g0.H:
                    return False, f"TRA leg {idx} duration {b - a} != expected {exp_dt} (mode={mode})"
                if a >= B_start[eid]:
                    return False, f"TRA leg {idx}: edge {eid} blocked at {B_start[eid]} <= {a}"
                if mode == "walk" and B_start[eid] < INF and b > B_start[eid] + g0.D[eid]:
                    return False, f"TRA walk leg {idx}: walk finishes at {b} past edge fire arrival {B_start[eid] + g0.D[eid]}"
                fa_u = _node_fa_conservative(g0, cur)
                if fa_u is not None and a >= fa_u:
                    return False, f"TRA leg {idx}: origin node {cur} burns at {fa_u} <= {a}"
                nxt = g0.head[eid]
                fa_w = _node_fa_conservative(g0, nxt)
                if fa_w is not None and b >= fa_w:
                    return False, f"TRA leg {idx}: head node {nxt} burns at {fa_w} <= {b}"
                tot_dist += g0.length_m[eid]
                cur = nxt
                t_cur = b
            if cur != tra_node:
                return False, f"TRA witness ends at {cur}, expected {tra_node}"
            if tot_dist > max_rad + 1e-6:
                return False, f"TRA witness road distance {tot_dist:.1f}m exceeds max_radius_m={max_rad:.1f}m"
            if abs(tot_dist - float(t3_tra["road_distance_m"])) > 0.6:
                return False, f"TRA road_distance_m mismatch: computed {tot_dist:.1f} vs claimed {t3_tra['road_distance_m']}"
            if t_cur != int(t3_tra["travel_time_s"]):
                return False, f"TRA travel_time_s mismatch: computed {t_cur} vs claimed {t3_tra['travel_time_s']}"
            details.append(f"tra={tra_node}({mode},{tot_dist:.0f}m,{t_cur}s)")
        else:  # PRE_FIRE_EVAC_REQUIRED
            if t3_tra.get("status") != "PRE_FIRE_EVAC_REQUIRED":
                return False, f"PRE_FIRE_EVAC_REQUIRED requires tier3_tra.status=PRE_FIRE_EVAC_REQUIRED"
            if av_flyable is True:
                # If aviation was flyable, village LZ must be proven infeasible for helicopter pickup!
                fa_v = _node_fa_conservative(g0, village)
                lz_m = int((t3_av.get("gate") or {}).get("lz_margin_s", 300))
                ld_dw = int(t3_av.get("load_dwell_s", 480))
                if fa_v is None:
                    return False, "PRE_FIRE_EVAC_REQUIRED claimed while aviation is FLYABLE and village never burns"
                if fa_v > 0:
                    dep_node = int(task["depot"])
                    use_geo = bool(t3_av.get("use_geodetic", True))
                    ckmh = float(t3_av.get("cruise_speed_kmh", 180.0))
                    if dep_node in g0.node_coords and village in g0.node_coords:
                        min_fl = _flight_s(g0.node_coords[dep_node], g0.node_coords[village], ckmh, use_geo)
                        if min_fl + ld_dw + lz_m <= fa_v:
                            return False, "PRE_FIRE_EVAC_REQUIRED failed: flyable helicopter CAN reach village LZ in time"
            cand_nodes = {int(u) for u in t3_tra.get("candidate_tra_nodes", [])}
            if _standalone_local_tra_exists(g0, village, cand_nodes, max_rad, walk_spd):
                return False, "PRE_FIRE_EVAC_REQUIRED failed: a safe unburned local TRA IS reachable within max_radius_m"
            details.append("pre_fire_evac_proven")

    return True, ", ".join(details)


def verify_exp2_physics_ensemble_block(exp2: dict) -> tuple[bool, str]:
    """Independently verify optional Part (vi) Experiment II CTM queue-spillback,
    smoke-visibility slowdown ring, and chance-constrained stochastic ensemble metadata."""
    if not isinstance(exp2, dict):
        return False, "exp2_physics_ensemble must be a dict"
    parts: list[str] = []

    ctm = exp2.get("ctm_traffic")
    if ctm is not None:
        if not isinstance(ctm, dict):
            return False, "ctm_traffic must be a dict"
        dt_s = int(ctm.get("dt_s", 0))
        setup_s = int(ctm.get("setup_delay_s", -1))
        n_cells = int(ctm.get("n_cells", -1))
        mass_err = float(ctm.get("max_mass_conservation_rel_err", 1.0))
        if dt_s <= 0:
            return False, f"ctm_traffic.dt_s={dt_s} must be > 0"
        if setup_s < 0:
            return False, f"ctm_traffic.setup_delay_s={setup_s} must be >= 0"
        if n_cells < 0:
            return False, f"ctm_traffic.n_cells={n_cells} must be >= 0"
        if mass_err > 1e-6 or mass_err < 0.0:
            return False, f"ctm_traffic mass conservation error {mass_err:.3e} exceeds 1e-6"
        parts.append(f"ctm(cells={n_cells},setup={setup_s}s,mass_err={mass_err:.1e})")

    sm = exp2.get("smoke_ring")
    if sm is not None:
        if not isinstance(sm, dict):
            return False, "smoke_ring must be a dict"
        sf = float(sm.get("smoke_speed_factor", 0.0))
        lead_s = int(sm.get("smoke_lead_s", -1))
        dist_m = float(sm.get("smoke_dist_m", -1.0))
        if not (0.0 < sf <= 1.0):
            return False, f"smoke_ring.smoke_speed_factor={sf} outside (0, 1]"
        if lead_s < 0 or dist_m < 0.0:
            return False, f"smoke_ring lead_s={lead_s} or dist_m={dist_m} negative"
        parts.append(f"smoke(spd={sf:.2f}x,lead={lead_s}s,dist={dist_m:.0f}m)")

    ens = exp2.get("ensemble_certification")
    if ens is not None:
        if not isinstance(ens, dict):
            return False, "ensemble_certification must be a dict"
        nm = int(ens.get("n_members", 0))
        ze_w = int(ens.get("zero_entrapment_worlds", -1))
        cr_w = int(ens.get("crew_reachable_worlds", -1))
        if nm < 1:
            return False, f"ensemble_certification.n_members={nm} must be >= 1"
        if not (0 <= ze_w <= nm):
            return False, f"zero_entrapment_worlds={ze_w} outside [0, {nm}]"
        if not (0 <= cr_w <= nm):
            return False, f"crew_reachable_worlds={cr_w} outside [0, {nm}]"
        if "zero_entrapment_rate" in ens:
            r_cl = float(ens["zero_entrapment_rate"])
            r_ex = ze_w / float(nm)
            if abs(r_cl - r_ex) > 1e-3:
                return False, f"zero_entrapment_rate={r_cl} inconsistent with {ze_w}/{nm}={r_ex:.5f}"
        if "zero_entrapment_ci95" in ens and ens["zero_entrapment_ci95"] is not None:
            lo, hi = [float(x) for x in ens["zero_entrapment_ci95"]]
            r_ex = ze_w / float(nm)
            if not (0.0 <= lo <= r_ex + 1e-4 and r_ex - 1e-4 <= hi <= 1.0 + 1e-9):
                return False, f"zero_entrapment_ci95=[{lo}, {hi}] inconsistent with rate {r_ex:.5f}"
        parts.append(f"ensemble(ZE={ze_w}/{nm},crew={cr_w}/{nm})")

    if not parts:
        return False, "exp2_physics_ensemble block is empty"
    return True, ", ".join(parts)


def verify_certificate(cert: dict, *, check_minimality: bool = True) -> tuple[bool, list[str]]:
    """Verify a complete coupled-defense (or full-loop escalation) certificate dict. Returns (passed, messages)."""
    msgs: list[str] = []
    if cert.get("schema") != "wfg-coupled-defense-cert-v1":
        return False, [f"Unsupported schema: {cert.get('schema')!r}"]

    gdict = cert["graph"]
    task = cert["task"]
    base_claim = cert["baseline_claim"]
    def_claim = cert["defense_claim"]
    fl = cert.get("full_loop_escalation")

    # --- Part (i): Verify baseline infeasibility or exact expiry T_0 ---
    try:
        g0 = StandaloneGraph(gdict, holds=None)
    except ValueError as exc:
        return False, [f"Invalid baseline graph: {exc}"]
    base_ivs = _feasible_round_trip_vdep_intervals(g0, task)
    claimed_base_feas = bool(base_claim["feasible"])

    if not claimed_base_feas:
        if base_ivs:
            return False, [f"Baseline claim says infeasible, but independent check found feasible vdep intervals: {base_ivs[:3]}"]
        msgs.append("PASS (i): Baseline round-trip independently proven infeasible.")
    else:
        T0 = int(base_claim["expires_at_T0"])
        if not base_ivs:
            return False, [f"Baseline claim says feasible expiring at T_0={T0}, but independent check found infeasible."]
        actual_T0 = base_ivs[-1][1]
        if actual_T0 != T0:
            return False, [f"Baseline claim expires_at_T0={T0}, but independent check found exact max T_0={actual_T0}."]
        if base_claim.get("witness_at_T0") is not None:
            ok_w0, msg_w0 = verify_round_trip_witness(g0, task, base_claim["witness_at_T0"])
            if not ok_w0:
                return False, [f"Baseline witness_at_T0 invalid: {msg_w0}"]
            if int(base_claim["witness_at_T0"]["village_depart_t"]) != T0:
                return False, [f"Baseline witness village_depart_t != T_0={T0}"]
        msgs.append(f"PASS (i): Baseline round-trip independently confirmed to expire at exact T_0={T0}s.")

    # Extract optional Tier 2 police contraflow parameters when full_loop_escalation is present
    active_pids: list[int] = []
    police_factor = 1.2
    is_no_ground_witness = False
    is_tier0_baseline = False
    if fl is not None:
        tier = fl.get("resolution_tier")
        is_no_ground_witness = tier in (
            "GROUND_INFEASIBLE_TIERS_0_2",
            "TIER_3_HELICOPTER",
            "TIER_3_LOCAL_TRA",
            "PRE_FIRE_EVAC_REQUIRED",
        )
        is_tier0_baseline = (tier == "TIER_0_BASELINE")
        t2 = fl.get("tier2_police") or {}
        active_pids = [int(p) for p in t2.get("active_police_corridors", [])]
        police_factor = float(t2.get("emergency_lane_factor", 1.2))

    # --- Part (ii): Verify delayed / contraflow graph witness round-trip (or ground-infeasibility) ---
    holds = {int(k): int(v) for k, v in def_claim["corridor_holds"].items()}
    g_def = None
    if is_no_ground_witness:
        if claimed_base_feas:
            return False, [f"Resolution tier={fl.get('resolution_tier')} requires baseline_claim.feasible=False"]
        if def_claim.get("witness_round_trip") is not None:
            return False, [f"Resolution tier={fl.get('resolution_tier')} must have witness_round_trip=None"]
        msgs.append(f"PASS (ii): Ground round-trip absent as claimed ({fl.get('resolution_tier')}).")
    else:
        d_td_def = def_claim.get("D_td_defended")
        try:
            g_def = StandaloneGraph(
                gdict,
                holds=holds,
                police_corridors_active=active_pids or None,
                police_factor=police_factor,
                d_td_override=d_td_def,
            )
        except ValueError as exc:
            return False, [f"Invalid defense/police graph: {exc}"]
        ok_wd, msg_wd = verify_round_trip_witness(g_def, task, def_claim["witness_round_trip"])
        if not ok_wd:
            return False, [f"Defense witness invalid: {msg_wd}"]

        T1 = int(def_claim["witness_round_trip"]["village_depart_t"])
        if def_claim.get("unlocked_departure_T1") is not None:
            claimed_T1 = int(def_claim["unlocked_departure_T1"])
            if T1 != claimed_T1:
                return False, [f"Defense witness village_depart_t={T1} != claimed unlocked_departure_T1={claimed_T1}"]
        if is_tier0_baseline:
            if holds or active_pids:
                return False, ["TIER_0_BASELINE must have empty corridor_holds and empty active_police_corridors"]
            if not claimed_base_feas:
                return False, ["TIER_0_BASELINE requires baseline_claim.feasible=True"]
            T0 = int(base_claim["expires_at_T0"])
            if T1 > T0:
                return False, [f"TIER_0_BASELINE witness departure T1={T1} exceeds baseline expiry T_0={T0}"]
        elif claimed_base_feas:
            T0 = int(base_claim["expires_at_T0"])
            if T1 <= T0:
                return False, [f"Defense witness departure T1={T1} does not improve on baseline T_0={T0}"]

        msgs.append(f"PASS (ii): Delayed graph witness verified ({msg_wd}) under holds={holds}, police={active_pids}.")

        # --- Part (iii): Verify exact 1-second minimality of Delta_t* (if claimed) ---
        if check_minimality and def_claim.get("is_exact_minimal_delta", False) and holds:
            target_min_t = None if not claimed_base_feas else T1
            for cid, delta in sorted(holds.items()):
                if delta <= 0:
                    return False, [f"Non-positive hold {delta} listed in minimal corridor_holds for corridor {cid}"]
                reduced = dict(holds)
                if delta == 1:
                    del reduced[cid]
                else:
                    reduced[cid] = delta - 1
                g_red = StandaloneGraph(
                    gdict,
                    holds=reduced,
                    police_corridors_active=active_pids or None,
                    police_factor=police_factor,
                    d_td_override=d_td_def,
                )
                red_ivs = _feasible_round_trip_vdep_intervals(g_red, task)
                if target_min_t is None:
                    if red_ivs:
                        return False, [
                            f"Minimality failed for corridor {cid}: reducing hold from {delta} to {delta - 1} "
                            f"still leaves round-trip feasible ({red_ivs[:2]})"
                        ]
                else:
                    if red_ivs and red_ivs[-1][1] >= target_min_t:
                        return False, [
                            f"Minimality failed for corridor {cid}: reducing hold from {delta} to {delta - 1} "
                            f"still achieves village_depart_t={red_ivs[-1][1]} >= target {target_min_t}"
                        ]
            msgs.append(f"PASS (iii): Exact 1-second minimality of Delta_t* confirmed for all {len(holds)} held corridor(s).")

        # --- Part (iv): Verify optional abort_safety / Point-of-No-Return (PNR) certification on unheld g0 ---
        if cert.get("abort_safety") is not None:
            g_esc = (
                StandaloneGraph(
                    gdict, holds=None, police_corridors_active=active_pids,
                    police_factor=police_factor, d_td_override=d_td_def,
                )
                if ((active_pids or d_td_def is not None) and cert["abort_safety"].get("escape_graph_mode") == "with_police")
                else g0
            )
            ok_ab, msg_ab = verify_abort_safety_block(
                g_esc, g_def, task, def_claim["witness_round_trip"], cert["abort_safety"]
            )
            if not ok_ab:
                return False, [f"Abort-safety / PNR verification failed: {msg_ab}"]
            msgs.append(f"PASS (iv): Abort-safety / PNR verified on unheld baseline g0 ({msg_ab}).")

    # --- Part (v): Verify optional full_loop_escalation block ---
    if fl is not None:
        ok_fl, msg_fl = verify_full_loop_escalation_block(gdict, g0, base_ivs, task, holds, fl)
        if not ok_fl:
            return False, [f"Full-loop escalation verification failed: {msg_fl}"]
        msgs.append(f"PASS (v): Full-loop escalation verified ({msg_fl}).")

    # --- Part (vi): Verify optional Experiment II CTM / smoke / ensemble metadata ---
    if cert.get("exp2_physics_ensemble") is not None:
        ok_e2, msg_e2 = verify_exp2_physics_ensemble_block(cert["exp2_physics_ensemble"])
        if not ok_e2:
            return False, [f"Exp2 physics/ensemble verification failed: {msg_e2}"]
        msgs.append(f"PASS (vi): Exp2 physics & ensemble verified ({msg_e2}).")

    return True, msgs


def _iter_certs_from_path(p: Path):
    name = p.name.lower()
    if name.endswith(".jsonl.xz"):
        with lzma.open(p, "rt", encoding="utf-8") as fh:
            for idx, line in enumerate(fh, start=1):
                if line.strip():
                    yield f"{p.name}:{idx}", json.loads(line)
    elif name.endswith(".jsonl.gz"):
        with gzip.open(p, "rt", encoding="utf-8") as fh:
            for idx, line in enumerate(fh, start=1):
                if line.strip():
                    yield f"{p.name}:{idx}", json.loads(line)
    elif name.endswith(".jsonl"):
        with p.open("rt", encoding="utf-8") as fh:
            for idx, line in enumerate(fh, start=1):
                if line.strip():
                    yield f"{p.name}:{idx}", json.loads(line)
    else:
        yield p.name, json.loads(p.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser(description="Standalone verifier for coupled corridor defense certificates.")
    ap.add_argument("certificates", nargs="+", help="Path(s) to JSON or JSONL(.gz/.xz) certificate file(s)")
    ap.add_argument("--skip-minimality", action="store_true", help="Skip 1-second minimality perturbation check")
    ap.add_argument("--quiet-corpus", action="store_true", help="Print per-file summary only for JSONL corpora")
    args = ap.parse_args()

    all_ok = True
    for p_str in args.certificates:
        p = Path(p_str)
        is_corpus = any(p.name.lower().endswith(ext) for ext in (".jsonl", ".jsonl.gz", ".jsonl.xz"))
        if is_corpus:
            n_tot = 0
            n_ok = 0
            for label, cert in _iter_certs_from_path(p):
                n_tot += 1
                ok, msgs = verify_certificate(cert, check_minimality=not args.skip_minimality)
                if ok:
                    n_ok += 1
                else:
                    all_ok = False
                    print(f"[INVALID] {label}")
                    for m in msgs:
                        print(f"  {m}")
            status = "VALID" if n_ok == n_tot else "INVALID"
            print(f"[{status}] {p.name} ({n_ok}/{n_tot} certificates verified)")
        else:
            cert = json.loads(p.read_text(encoding="utf-8"))
            ok, msgs = verify_certificate(cert, check_minimality=not args.skip_minimality)
            status = "VALID" if ok else "INVALID"
            print(f"[{status}] {p.name}")
            for m in msgs:
                print(f"  {m}")
            if not ok:
                all_ok = False
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
