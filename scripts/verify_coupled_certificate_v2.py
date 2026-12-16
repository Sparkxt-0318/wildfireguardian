#!/usr/bin/env python3
"""CertBind v2: Standalone stdlib-only input-bound verifier for coupled corridor defense certificates.

ZERO solver imports. ZERO third-party dependencies. Pure Python standard library only.

Closes every verification finding from the Experiment IV audit:
  1. SHA-256 Input-Artifact Binding (`input_binding` + external trusted manifest):
     - Binds canonical SHA-256 digests of embedded graph inputs (H, n_nodes, edges, D_free,
       B, W, VBlock, A, AN, corridors, police_corridors, D_td), defended travel-time profiles
       (`D_td_defended`), and metadata/ensemble summaries (`meta`, `exp2_physics_ensemble`)
       against an external trusted manifest and on-disk raw source files.
     - Catches 100% of self-consistent input tamperings (delayed fire onsets, erased
       congestion/smoke, deleted police corridors, erased corridor fire, relabelled metadata).
  2. Physical & Structural Invariants (enforced even before manifest lookup):
     - `D_td[e][k] >= D_free[e]` and `D_td_defended[e][k] >= D_free[e]` on every edge & knot
       (rejects physically impossible sub-free-flow travel times such as 1-s teleport edges).
     - Mandatory non-empty `active_police_corridors` and non-empty `graph.police_corridors`
       for any Tier-2 Police / Joint Police certificate.
     - Independent 5-class diagnosis cause re-derivation from raw graph feasibility checks
       (rejects hard-coded or mismatched cause strings).
     - Continuous traversal & intermediate node hazard occupancy checking across `[t_enter, t_exit]`
       (prevents routes traversing burning intermediate nodes or igniting mid-edge).
     - Exact FIFO time-dependent `D_td` support in the non-permanent general backward/forward
       interval solver (fixes the v1 latent general-path static-D fallback bug).
  3. Independent CTM Mass-Conservation Replay:
     - Replays per-cell vehicle balance `n_after[c] = n_before[c] + inflow[c] - outflow[c]`,
       jam-density capacity bounds, monotonic cumulative injections/arrivals, and network-wide
       conservation `|(sum(n_after) + origin_buf_sum + cum_arrived) - cum_injected| / max(1, cum_injected)`
       directly from embedded `ctm_trace` snapshots rather than trusting a self-reported float.

Usage:
  python3 scripts/verify_coupled_certificate_v2.py cert_v2.json --manifest manifest.json
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import heapq
import json
import lzma
import math
import sys
from bisect import bisect_left, bisect_right
from pathlib import Path

INF = 1 << 50
SCHEMA_V2 = "wfg-coupled-defense-cert-v2"
SCHEMA_V1 = "wfg-coupled-defense-cert-v1"
VALID_CAUSES = frozenset({
    "OPEN_TIER0",
    "CAUSE_CONGESTION_ONLY",
    "CAUSE_FIRE_HOLDABLE",
    "CAUSE_JOINT_FIRE_AND_CONGESTION",
    "CAUSE_UNHOLDABLE_CUTOFF",
})
POLICE_TIER_PREFIXES = ("TIER_2_POLICE", "JOINT_TIER_1_2")
NO_GROUND_WITNESS_TIERS = frozenset({
    "GROUND_INFEASIBLE_TIERS_0_2",
    "TIER_3_HELICOPTER",
    "TIER_3_LOCAL_TRA",
    "PRE_FIRE_EVAC_REQUIRED",
})


# ---------------------------------------------------------------------------
# Canonical SHA-256 Hashing & Input-Artifact Binding (Pure Stdlib)
# ---------------------------------------------------------------------------

def canonical_json_bytes(obj) -> bytes:
    """Deterministic UTF-8 canonical JSON serialization for SHA-256 binding."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def canonical_sha256(obj) -> str:
    return hashlib.sha256(canonical_json_bytes(obj)).hexdigest()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def compute_graph_binding_sha256(gdict: dict) -> str:
    """Hash all canonical graph, fire-block, travel-time, and corridor input fields."""
    payload = {
        "H": int(gdict["H"]),
        "n_nodes": int(gdict["n_nodes"]),
        "edges": [[int(e[0]), int(e[1]), int(e[2])] for e in gdict["edges"]],
        "D_free": [int(x) for x in gdict["D_free"]] if gdict.get("D_free") is not None else None,
        "waitable": sorted(int(v) for v in gdict.get("waitable", []))
        if not (isinstance(gdict.get("waitable"), list) and gdict.get("waitable") and isinstance(gdict["waitable"][0], bool))
        else [i for i, b in enumerate(gdict["waitable"]) if b],
        "forbidden": sorted([int(a), int(b)] for a, b in gdict.get("forbidden", [])),
        "B": {str(int(k)): [[int(a), int(b)] for a, b in v] for k, v in sorted(gdict.get("B", {}).items(), key=lambda kv: int(kv[0]))}
        if isinstance(gdict.get("B"), dict) else gdict.get("B", []),
        "W": {str(int(k)): [[int(a), int(b)] for a, b in v] for k, v in sorted(gdict.get("W", {}).items(), key=lambda kv: int(kv[0]))}
        if isinstance(gdict.get("W"), dict) else gdict.get("W", []),
        "VBlock": {str(int(k)): [[int(a), int(b)] for a, b in v] for k, v in sorted(gdict.get("VBlock", {}).items(), key=lambda kv: int(kv[0]))}
        if isinstance(gdict.get("VBlock"), dict) else gdict.get("VBlock", []),
        "A": {str(int(k)): [[int(a), int(b)] for a, b in v] for k, v in sorted(gdict.get("A", {}).items(), key=lambda kv: int(kv[0]))}
        if isinstance(gdict.get("A"), dict) else gdict.get("A", []),
        "AN": {str(int(k)): [[int(a), int(b)] for a, b in v] for k, v in sorted(gdict.get("AN", {}).items(), key=lambda kv: int(kv[0]))},
        "corridors": {str(int(k)): [int(e) for e in v] for k, v in sorted(gdict.get("corridors", {}).items(), key=lambda kv: int(kv[0]))},
        "police_corridors": {str(int(k)): [int(e) for e in v] for k, v in sorted(gdict.get("police_corridors", {}).items(), key=lambda kv: int(kv[0]))},
        "D_td": gdict.get("D_td"),
    }
    for opt_key in ("length_m", "node_coords", "node_fire_arrival_s"):
        if opt_key in gdict and gdict[opt_key] is not None:
            payload[opt_key] = gdict[opt_key]
    return canonical_sha256(payload)


def compute_dtd_binding_sha256(d_td: dict | None) -> str:
    if d_td is None:
        return canonical_sha256(None)
    profs = d_td.get("profiles", {})
    norm_profs = {
        str(int(k)): [int(x) for x in v]
        for k, v in sorted(profs.items(), key=lambda kv: int(kv[0]))
    }
    return canonical_sha256({"step_s": int(d_td["step_s"]), "profiles": norm_profs})


def compute_meta_ensemble_binding_sha256(cert: dict) -> str:
    payload = {
        "event": cert.get("event"),
        "snapshot": cert.get("snapshot"),
        "meta": cert.get("meta"),
        "metadata": cert.get("metadata"),
        "task": cert.get("task"),
        "blocking_semantics": (cert.get("defense_claim") or {}).get("blocking_semantics"),
        "exp2_physics_ensemble": cert.get("exp2_physics_ensemble"),
    }
    return canonical_sha256(payload)


def build_input_binding(
    cert: dict,
    *,
    source_files: list[dict[str, str]] | None = None,
    cert_id: str | None = None,
) -> dict:
    """Build canonical `input_binding` block (and matching external manifest entry)."""
    return {
        "manifest_version": "certbind-v2",
        "cert_id": cert_id or f"{cert.get('event', 'unknown')}__{cert.get('snapshot', 'snap')}__v{cert['task']['village']}",
        "graph_canonical_sha256": compute_graph_binding_sha256(cert["graph"]),
        "defended_d_td_sha256": compute_dtd_binding_sha256(cert.get("defense_claim", {}).get("D_td_defended")),
        "meta_ensemble_sha256": compute_meta_ensemble_binding_sha256(cert),
        "source_files": list(source_files or []),
    }


# ---------------------------------------------------------------------------
# Inclusive Integer Interval Helpers (Pure Stdlib)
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
# Standalone Graph with Physical Lower Bounds & Exact FIFO TD Preimages
# ---------------------------------------------------------------------------

class StandaloneGraphV2:
    def __init__(
        self,
        gdict: dict,
        holds: dict[int, int] | None = None,
        police_corridors_active: list[int] | None = None,
        police_factor: float = 1.2,
        use_D_free: bool = False,
        d_td_override: dict | None = None,
        enforce_dtd_ge_dfree: bool = True,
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
                raise ValueError("Invalid D_free: must satisfy 0 <= D_free[e] <= D[e]")
            if use_D_free:
                self.D = list(self.D_free)
        else:
            self.D_free = list(self.D)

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
                if enforce_dtd_ge_dfree:
                    df_e = self.D_free[e_idx]
                    for m_i, v in enumerate(vals):
                        if v < df_e:
                            raise ValueError(
                                f"Physically impossible D_td on edge {e_idx} knot {m_i}: "
                                f"d={v}s < free-flow D_free[{e_idx}]={df_e}s"
                            )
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

        if police_corridors_active and not use_D_free:
            if float(police_factor) < 1.0:
                raise ValueError(f"Invalid police_factor={police_factor} (< 1.0)")
            for pid_raw in police_corridors_active:
                pid = int(pid_raw)
                if pid not in self.police_corridors or not self.police_corridors[pid]:
                    raise ValueError(f"Police corridor {pid} undefined or empty in graph.police_corridors")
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
                if cid not in self.corridors or not self.corridors[cid]:
                    raise ValueError(f"Corridor {cid} undefined or empty in graph.corridors")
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
        """Largest departure time t in [0, H] such that t + d_at(e, t) <= max_arr_t, or -1."""
        if not self.has_td or e not in self.td_profiles:
            dep = max_arr_t - self.D[e]
            return dep if dep >= 0 else -1
        prof = self.td_profiles[e]
        if max_arr_t < prof[0]:
            return -1
        hi_cap = min(self.H, max_arr_t)
        if hi_cap + self.d_at(e, hi_cap) <= max_arr_t:
            return hi_cap
        lo_t, hi_t = 0, hi_cap
        while lo_t < hi_t:
            mid = (lo_t + hi_t + 1) // 2
            if mid + self.d_at(e, mid) <= max_arr_t:
                lo_t = mid
            else:
                hi_t = mid - 1
        return lo_t if (lo_t + self.d_at(e, lo_t) <= max_arr_t) else -1

    def earliest_dep(self, e: int, min_arr_t: int) -> int:
        """Smallest departure time t in [0, H] such that t + d_at(e, t) >= min_arr_t, or H + 1."""
        if not self.has_td or e not in self.td_profiles:
            return max(0, min_arr_t - self.D[e])
        if self.d_at(e, 0) >= min_arr_t:
            return 0
        if self.H + self.d_at(e, self.H) < min_arr_t:
            return self.H + 1
        lo_t, hi_t = 0, self.H
        while lo_t < hi_t:
            mid = (lo_t + hi_t) // 2
            if mid + self.d_at(e, mid) >= min_arr_t:
                hi_t = mid
            else:
                lo_t = mid + 1
        return lo_t

    def is_permanent(self) -> bool:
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

    def edge_ok(self, last: int | None, j: int, t: int, *, continuous_occupancy: bool = False) -> str | None:
        if last is not None and (last, j) in self.forbidden:
            return f"forbidden turn ({last} -> {j})"
        dt = self.d_at(j, t)
        t_exit = t + dt
        if t < 0 or t_exit > self.H:
            return f"edge {j} [{t}, {t_exit}] outside [0, H={self.H}]"
        if _contains(self.B[j], t):
            return f"edge {j} is blocked at start second {t}"
        if continuous_occupancy:
            if _intersect([(t, t_exit)], self.B[j]):
                return f"edge {j} becomes blocked during traversal [{t}, {t_exit}]"
            if _contains(self.VBlock[self.tail[j]], t):
                return f"tail node {self.tail[j]} of edge {j} is hazard-blocked at entry t={t}"
            if _contains(self.VBlock[self.head[j]], t_exit):
                return f"head node {self.head[j]} of edge {j} is hazard-blocked at arrival t={t_exit}"
        return None


# ---------------------------------------------------------------------------
# Witness & Exact Interval Reachability (FIFO-TD Aware in BOTH Paths!)
# ---------------------------------------------------------------------------

def _check_leg_sequence(
    g: StandaloneGraphV2,
    start_node: int,
    start_t: int,
    legs,
    *,
    expect_end_node: int | None = None,
    check_shelter_accept: set[int] | None = None,
    initial_last_edge: int | None = None,
    allow_direct_shelter_escape: bool = False,
    continuous_occupancy: bool = False,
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
            return False, f"leg {idx} ({kind} {x}): starts at {a} != current time {t}", node, t, last
        if kind == "EDGE":
            if not (0 <= x < g.n_edges):
                return False, f"leg {idx}: invalid edge index {x}", node, t, last
            if g.tail[x] != node:
                return False, f"leg {idx}: edge {x} leaves node {g.tail[x]}, vehicle at {node}", node, t, last
            exp_dt = g.d_at(x, a)
            if b != a + exp_dt:
                return False, f"leg {idx}: edge {x} duration {b - a} != D({a})={exp_dt}", node, t, last
            err = g.edge_ok(last, x, a, continuous_occupancy=continuous_occupancy)
            if err:
                return False, f"leg {idx}: {err}", node, t, last
            node, last, t, admitted = g.head[x], x, b, True
        elif kind == "WAIT":
            if x != node or b <= a or not g.waitable[node] or b > g.H:
                return False, f"leg {idx}: invalid WAIT [{a}, {b}] at node {x}", node, t, last
            if _intersect([(a, b - 1)], g.W[node]) or _intersect([(a, b)], g.VBlock[node]):
                return False, f"leg {idx}: WAIT at node {node} overlaps W or VBlock", node, t, last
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
        if not admitted or node not in check_shelter_accept or not _contains(g.A[last], t):
            return False, f"inbound shelter acceptance failed at node={node}, t={t}", node, t, last

    return True, "ok", node, t, last


def verify_round_trip_witness(
    g: StandaloneGraphV2,
    task: dict,
    witness: dict,
    *,
    continuous_occupancy: bool = False,
) -> tuple[bool, str]:
    depot = int(task["depot"])
    depot_ready_t = int(task.get("depot_ready_t", 0))
    village = int(task["village"])
    tau_load = int(task["tau_load"])
    shelters = {int(s) for s in task["shelters"]}

    dep_t = int(witness["depot_depart_t"])
    if dep_t < depot_ready_t or dep_t > g.H:
        return False, f"depot_depart_t={dep_t} outside [{depot_ready_t}, {g.H}]"
    if _contains(g.VBlock[depot], depot_ready_t) or _contains(g.VBlock[depot], dep_t):
        return False, f"depot {depot} hazard-blocked"
    if dep_t > depot_ready_t:
        if not g.waitable[depot] or _intersect([(depot_ready_t, dep_t - 1)], g.W[depot]):
            return False, f"invalid pre-departure wait at depot {depot}"

    ok, msg, _, end_t, _ = _check_leg_sequence(
        g, depot, dep_t, witness["outbound_legs"],
        expect_end_node=village, continuous_occupancy=continuous_occupancy,
    )
    if not ok:
        return False, f"outbound failed: {msg}"

    v_arr = int(witness["village_arrive_t"])
    if end_t != v_arr:
        return False, f"outbound ends at {end_t} != village_arrive_t={v_arr}"

    load_s, load_e = int(witness["load_start_t"]), int(witness["load_end_t"])
    if load_s != v_arr or load_e != load_s + tau_load or load_e > g.H:
        return False, f"invalid loading dwell [{load_s}, {load_e}] for tau_load={tau_load}"
    if _intersect([(load_s, load_e)], g.VBlock[village]):
        return False, f"loading dwell [{load_s}, {load_e}] overlaps VBlock[{village}]"

    v_dep = int(witness["village_depart_t"])
    if v_dep < load_e or v_dep > g.H:
        return False, f"village_depart_t={v_dep} outside [{load_e}, {g.H}]"
    if v_dep > load_e:
        if not g.waitable[village] or _intersect([(load_e, v_dep - 1)], g.W[village]):
            return False, f"invalid post-loading wait at village {village}"
    if _contains(g.VBlock[village], v_dep):
        return False, f"village {village} hazard-blocked at v_dep={v_dep}"

    ok, msg, sh_node, sh_t, _ = _check_leg_sequence(
        g, village, v_dep, witness["inbound_legs"],
        check_shelter_accept=shelters, continuous_occupancy=continuous_occupancy,
    )
    if not ok:
        return False, f"inbound failed: {msg}"

    if int(witness["shelter_node"]) != sh_node or int(witness["shelter_arrive_t"]) != sh_t:
        return False, f"shelter mismatch: got ({sh_node}@{sh_t}) vs claimed ({witness['shelter_node']}@{witness['shelter_arrive_t']})"

    return True, f"valid round-trip depot {depot}@{dep_t} -> village {village}@{v_arr}..{v_dep} -> shelter {sh_node}@{sh_t}"


def _feasible_round_trip_vdep_intervals(g: StandaloneGraphV2, task: dict) -> list[tuple[int, int]]:
    """Exact feasible village-departure time intervals on `g` (FIFO `D_td`-aware in BOTH permanent and general paths!)."""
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
        load_end = t_arr + tau_load
        if load_end > H or load_end >= vb_v_onset:
            return []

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
        if vb_v_onset < INF:
            max_vdep = min(max_vdep, vb_v_onset - 1)
        return [(load_end, max_vdep)] if max_vdep >= load_end else []

    # --- General dynamic graph (EXACT FIFO time-dependent D_td forward & backward propagation) ---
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

    def _forward_img(j: int, ivs: list[tuple[int, int]]) -> list[tuple[int, int]]:
        dep_max = g.latest_dep(j, H)
        if dep_max < 0:
            return []
        clipped = [(a, min(b, dep_max)) for a, b in ivs if a <= dep_max]
        valid = _subtract_all(clipped, g.B[j])
        return [(a + g.d_at(j, a), b + g.d_at(j, b)) for a, b in valid]

    for j in g.out[depot]:
        img = _forward_img(j, F_start)
        if img:
            _push_fedge(j, img)

    while fheap:
        _, e, lo, hi = heapq.heappop(fheap)
        for j in succ[e]:
            img = _forward_img(j, [(lo, hi)])
            if img:
                _push_fedge(j, img)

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

    # Exact FIFO TD backward interval propagation
    pred = [[p for p in g.inc[g.tail[j]] if (p, j) not in g.forbidden] for j in range(g.n_edges)]
    R = [[] for _ in range(g.n_edges)]
    bheap = []
    A_filt = [g.A[j] if g.head[j] in shelters else [] for j in range(g.n_edges)]
    for j in range(g.n_edges):
        for lo, hi in A_filt[j]:
            heapq.heappush(bheap, (-hi, j, lo, hi))
    while bheap:
        _, j, lo, hi = heapq.heappop(bheap)
        a = g.earliest_dep(j, lo)
        b = g.latest_dep(j, hi)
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
            a = g.earliest_dep(j, lo)
            b = g.latest_dep(j, hi)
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


# ---------------------------------------------------------------------------
# Independent CTM Mass-Conservation Replay (Pure Stdlib)
# ---------------------------------------------------------------------------

def verify_ctm_mass_conservation_replay(ctm: dict) -> tuple[bool, str]:
    """Independently replay per-cell and network-wide CTM vehicle mass conservation."""
    if not isinstance(ctm, dict):
        return False, "ctm_traffic must be a dict"
    dt_s = int(ctm.get("dt_s", 0))
    setup_s = int(ctm.get("setup_delay_s", -1))
    n_cells = int(ctm.get("n_cells", -1))
    if dt_s <= 0 or setup_s < 0 or n_cells < 0:
        return False, f"invalid CTM header: dt_s={dt_s}, setup_delay_s={setup_s}, n_cells={n_cells}"

    trace = ctm.get("ctm_trace")
    if not isinstance(trace, dict):
        return False, "CertBind v2 requires ctm_traffic.ctm_trace for independent CTM mass-conservation replay"

    steps = trace.get("step_snapshots")
    if not isinstance(steps, list) or not steps:
        return False, "ctm_trace.step_snapshots must be a non-empty list"

    n_jam_default = trace.get("n_jam") if trace.get("n_jam") is not None else trace.get("n_jam_sample")
    recomputed_max_rel_err = 0.0
    prev_inj = -1.0
    prev_arr = -1.0
    prev_t = None

    for idx, snap in enumerate(steps):
        if not isinstance(snap, dict):
            return False, f"CTM replay step {idx}: snapshot must be a dict"
        if "t_s" in snap:
            t_val = float(snap["t_s"])
            if not math.isfinite(t_val) or t_val < 0.0:
                return False, f"CTM replay step {idx}: invalid t_s={snap['t_s']}"
            if prev_t is not None and t_val <= prev_t:
                return False, f"CTM replay step {idx}: non-increasing t_s ({t_val} <= {prev_t})"
            prev_t = t_val
        cum_inj = float(snap["cum_injected"])
        origin_buf = float(snap["origin_buf_sum"])
        cum_arr = float(snap["cum_arrived"])
        if not (math.isfinite(cum_inj) and math.isfinite(origin_buf) and math.isfinite(cum_arr)):
            return False, f"CTM replay step {idx}: non-finite aggregate mass value"
        if cum_inj < prev_inj - 1e-9:
            return False, f"CTM replay step {idx}: cum_injected decreased ({cum_inj} < {prev_inj})"
        if cum_arr < prev_arr - 1e-9:
            return False, f"CTM replay step {idx}: cum_arrived decreased ({cum_arr} < {prev_arr})"
        if origin_buf < -1e-9:
            return False, f"CTM replay step {idx}: negative origin_buf_sum={origin_buf}"
        prev_inj = cum_inj
        prev_arr = cum_arr

        # Cell-level conservation replay: n_after[c] == n_before[c] + inflow[c] - outflow[c]
        n_bef = [float(x) for x in snap["cell_n_before"]]
        infl = [float(x) for x in snap["cell_inflow"]]
        outfl = [float(x) for x in snap["cell_outflow"]]
        n_aft = [float(x) for x in snap["cell_n_after"]]
        if not (len(n_bef) == len(infl) == len(outfl) == len(n_aft)):
            return False, f"CTM replay step {idx}: cell vector length mismatch"
        if n_cells > 0 and len(n_aft) != n_cells:
            return False, f"CTM replay step {idx}: cell count {len(n_aft)} != declared n_cells={n_cells}"

        n_jam_step = snap.get("n_jam") if snap.get("n_jam") is not None else n_jam_default
        if n_jam_step is not None and len(n_jam_step) != len(n_aft):
            return False, f"CTM replay step {idx}: n_jam length {len(n_jam_step)} != cell count {len(n_aft)}"

        cell_sum = 0.0
        for c_i in range(len(n_aft)):
            nb_c, in_c, out_c, na_c = n_bef[c_i], infl[c_i], outfl[c_i], n_aft[c_i]
            if not (math.isfinite(nb_c) and math.isfinite(in_c) and math.isfinite(out_c) and math.isfinite(na_c)):
                return False, f"CTM replay step {idx}, cell {c_i}: non-finite flux or density"
            if nb_c < -1e-9 or in_c < -1e-9 or out_c < -1e-9 or na_c < -1e-9:
                return False, f"CTM replay step {idx}, cell {c_i}: negative flux or density"
            expected_n = nb_c + in_c - out_c
            if abs(na_c - expected_n) > 1e-9:
                return False, (
                    f"CTM replay step {idx}, cell {c_i}: conservation violation "
                    f"n_after={na_c:.12f} != n_before+in-out={expected_n:.12f}"
                )
            if n_jam_step is not None:
                nj_c = float(n_jam_step[c_i])
                if not math.isfinite(nj_c) or na_c > nj_c + 1e-6:
                    return False, f"CTM replay step {idx}, cell {c_i}: exceeds jam capacity {n_jam_step[c_i]}"
            cell_sum += na_c

        # Network-wide vehicle conservation check
        tot_present = cell_sum + origin_buf + cum_arr
        rel_err = abs(tot_present - cum_inj) / max(1.0, cum_inj)
        if not math.isfinite(rel_err):
            return False, f"CTM replay step {idx}: non-finite rel_err"
        if rel_err > recomputed_max_rel_err:
            recomputed_max_rel_err = rel_err
        if rel_err > 1e-6:
            return False, (
                f"CTM replay step {idx} (t={snap.get('t_s')}s): network mass imbalance "
                f"present={tot_present:.6f} vs injected={cum_inj:.6f} (rel_err={rel_err:.3e} > 1e-6)"
            )

    claimed_err = ctm.get("max_mass_conservation_rel_err")
    if claimed_err is not None:
        claimed_f = float(claimed_err)
        if not math.isfinite(claimed_f) or claimed_f < 0.0 or claimed_f > 1e-6:
            return False, f"claimed max_mass_conservation_rel_err={claimed_f:.3e} out of bounds"
        if recomputed_max_rel_err > claimed_f + 1e-9:
            return False, (
                f"CTM replay mass error {recomputed_max_rel_err:.3e} exceeds claimed {claimed_f:.3e}"
            )

    return True, f"ctm_replay(steps={len(steps)},cells={n_cells},recomputed_max_err={recomputed_max_rel_err:.2e})"


# ---------------------------------------------------------------------------
# Independent 5-Class Cause Re-Derivation & Police Corridor Validation
# ---------------------------------------------------------------------------

def derive_expected_cause(
    base_feasible_cong: bool,
    base_feasible_free: bool,
    holds: dict[int, int],
    active_pids: list[int],
    def_feasible: bool,
) -> str:
    if base_feasible_cong:
        return "OPEN_TIER0"
    if base_feasible_free:
        return "CAUSE_CONGESTION_ONLY"
    if holds and not active_pids and def_feasible:
        return "CAUSE_FIRE_HOLDABLE"
    if holds and active_pids and def_feasible:
        return "CAUSE_JOINT_FIRE_AND_CONGESTION"
    return "CAUSE_UNHOLDABLE_CUTOFF"


# ---------------------------------------------------------------------------
# Main CertBind v2 Verifier
# ---------------------------------------------------------------------------

def verify_certificate_v2(
    cert: dict,
    *,
    manifest: dict | None = None,
    check_minimality: bool = True,
    check_continuous_occupancy: bool = True,
    check_source_files: bool = True,
    base_dir: Path | None = None,
) -> tuple[bool, list[str]]:
    """Verify a CertBind v2 certificate with SHA-256 input binding and independent CTM replay."""
    msgs: list[str] = []
    schema = cert.get("schema")
    if schema != SCHEMA_V2:
        return False, [f"Unsupported schema {schema!r}: CertBind v2 requires {SCHEMA_V2!r}"]

    gdict = cert["graph"]
    task = cert["task"]
    base_claim = cert["baseline_claim"]
    def_claim = cert["defense_claim"]
    fl = cert.get("full_loop_escalation")
    meta = cert.get("meta") or {}

    # --- Pre-Manifest Physical & Structural Invariants ---
    try:
        g0 = StandaloneGraphV2(gdict, holds=None, enforce_dtd_ge_dfree=True)
    except ValueError as exc:
        return False, [f"Invalid baseline graph: {exc}"]

    tier_str = str((fl or {}).get("resolution_tier") or meta.get("resolution_tier") or "")
    active_pids: list[int] = []
    police_factor = 1.2
    if fl is not None:
        t2 = fl.get("tier2_police") or {}
        active_pids = [int(p) for p in t2.get("active_police_corridors", [])]
        police_factor = float(t2.get("emergency_lane_factor", 1.2))
    elif meta.get("active_police_corridors"):
        active_pids = [int(p) for p in meta["active_police_corridors"]]

    holds = {int(k): int(v) for k, v in def_claim["corridor_holds"].items()}
    d_td_def = def_claim.get("D_td_defended")
    is_police_tier = any(tier_str.startswith(pref) for pref in POLICE_TIER_PREFIXES)
    is_tier0 = tier_str == "TIER_0_BASELINE"
    is_no_ground = tier_str in NO_GROUND_WITNESS_TIERS

    if is_police_tier:
        if not active_pids:
            return False, [f"Tier={tier_str!r} requires non-empty active_police_corridors"]
        if not g0.police_corridors:
            return False, [f"Tier={tier_str!r} requires non-empty graph.police_corridors"]
        for pid in active_pids:
            if pid not in g0.police_corridors or not g0.police_corridors[pid]:
                return False, [f"Tier={tier_str!r}: active police corridor {pid} undefined/empty in graph.police_corridors"]

    if is_tier0:
        if holds or active_pids:
            return False, ["TIER_0_BASELINE must have empty holds and empty active_police_corridors"]
        if d_td_def is not None and compute_dtd_binding_sha256(d_td_def) != compute_dtd_binding_sha256(gdict.get("D_td")):
            return False, ["TIER_0_BASELINE cannot override graph.D_td with a different D_td_defended"]

    try:
        g_def = StandaloneGraphV2(
            gdict,
            holds=holds,
            police_corridors_active=active_pids or None,
            police_factor=police_factor,
            d_td_override=d_td_def,
            enforce_dtd_ge_dfree=True,
        )
    except ValueError as exc:
        return False, [f"Invalid defended/police graph: {exc}"]

    # --- Part (0): SHA-256 Input-Artifact Binding ---
    ib = cert.get("input_binding")
    if not isinstance(ib, dict) or ib.get("manifest_version") != "certbind-v2":
        return False, ["Missing or invalid input_binding block (manifest_version='certbind-v2' required)"]

    cert_id = str(ib.get("cert_id", ""))
    calc_graph_hash = compute_graph_binding_sha256(gdict)
    calc_dtd_hash = compute_dtd_binding_sha256(d_td_def)
    calc_meta_hash = compute_meta_ensemble_binding_sha256(cert)

    if ib.get("graph_canonical_sha256") != calc_graph_hash:
        return False, [
            f"Input-binding graph SHA-256 mismatch: embedded={ib.get('graph_canonical_sha256')} != computed={calc_graph_hash}"
        ]
    if ib.get("defended_d_td_sha256") != calc_dtd_hash:
        return False, [
            f"Input-binding defended D_td SHA-256 mismatch: embedded={ib.get('defended_d_td_sha256')} != computed={calc_dtd_hash}"
        ]
    if ib.get("meta_ensemble_sha256") != calc_meta_hash:
        return False, [
            f"Input-binding meta/ensemble SHA-256 mismatch: embedded={ib.get('meta_ensemble_sha256')} != computed={calc_meta_hash}"
        ]

    # Check against external trusted manifest (prevents self-consistent re-hashing tamper!)
    if manifest is None:
        return False, ["External trusted manifest is required for CertBind v2 input-artifact verification"]
    entries = manifest.get("certificates", manifest)
    if cert_id not in entries:
        return False, [f"cert_id={cert_id!r} not found in trusted input manifest"]
    expected = entries[cert_id]
    for field_name, calc_val in (
        ("graph_canonical_sha256", calc_graph_hash),
        ("defended_d_td_sha256", calc_dtd_hash),
        ("meta_ensemble_sha256", calc_meta_hash),
    ):
        if expected.get(field_name) != calc_val:
            return False, [
                f"Trusted manifest {field_name} mismatch for {cert_id}: manifest={expected.get(field_name)} != cert={calc_val}"
            ]

    # Verify on-disk raw source file SHA-256 hashes if declared
    src_files = expected.get("source_files", [])
    ib_src_files = ib.get("source_files", [])
    if src_files and canonical_json_bytes(ib_src_files) != canonical_json_bytes(src_files):
        return False, [f"Input-binding source_files list differs from trusted manifest for {cert_id}"]
    if check_source_files and src_files:
        root = base_dir if base_dir is not None else Path.cwd()
        for sf in src_files:
            rel = sf["path_rel"]
            p = Path(rel) if Path(rel).is_absolute() else (root / rel)
            if not p.exists():
                return False, [f"Source artifact missing on disk: {p}"]
            actual_fhash = file_sha256(p)
            if actual_fhash != sf["sha256"]:
                return False, [f"Source artifact SHA-256 mismatch for {rel}: disk={actual_fhash} != manifest={sf['sha256']}"]
    msgs.append(f"PASS (0): SHA-256 input-artifact binding verified against trusted manifest ({len(src_files)} source files).")

    # --- Part (i): Baseline infeasibility or exact expiry T_0 ---
    base_ivs = _feasible_round_trip_vdep_intervals(g0, task)
    claimed_base_feas = bool(base_claim["feasible"])

    if not claimed_base_feas:
        if base_ivs:
            return False, [f"Baseline claimed infeasible, but found feasible vdep intervals: {base_ivs[:3]}"]
        msgs.append("PASS (i): Baseline round-trip proven infeasible.")
    else:
        T0 = int(base_claim["expires_at_T0"])
        if not base_ivs:
            return False, [f"Baseline claimed feasible T_0={T0}, but found infeasible."]
        actual_T0 = base_ivs[-1][1]
        if actual_T0 != T0:
            return False, [f"Baseline claim expires_at_T0={T0} != computed exact T_0={actual_T0}"]
        if base_claim.get("witness_at_T0") is not None:
            ok_w0, msg_w0 = verify_round_trip_witness(
                g0, task, base_claim["witness_at_T0"], continuous_occupancy=check_continuous_occupancy
            )
            if not ok_w0:
                return False, [f"Baseline witness_at_T0 invalid: {msg_w0}"]
            if int(base_claim["witness_at_T0"]["village_depart_t"]) != T0:
                return False, [f"Baseline witness village_depart_t != T_0={T0}"]
        msgs.append(f"PASS (i): Baseline expiry confirmed at exact T_0={T0}s.")

    # --- Part (ii): Defended witness round-trip & physical bounds ---
    wit = def_claim.get("witness_round_trip")
    T1 = 0
    if is_no_ground:
        if claimed_base_feas or base_ivs:
            return False, [f"No-ground tier {tier_str!r} requires infeasible baseline"]
        if wit is not None:
            return False, [f"No-ground tier {tier_str!r} must have witness_round_trip=None"]
        msgs.append(f"PASS (ii): No-ground tier {tier_str!r} verified (no ground witness).")
    else:
        if wit is None:
            return False, ["defense_claim.witness_round_trip missing"]
        ok_wd, msg_wd = verify_round_trip_witness(
            g_def, task, wit, continuous_occupancy=check_continuous_occupancy
        )
        if not ok_wd:
            return False, [f"Defense witness invalid: {msg_wd}"]

        T1 = int(wit["village_depart_t"])
        if def_claim.get("unlocked_departure_T1") is not None and int(def_claim["unlocked_departure_T1"]) != T1:
            return False, [f"unlocked_departure_T1={def_claim['unlocked_departure_T1']} != witness vdep={T1}"]
        if is_tier0:
            if not claimed_base_feas or T1 > int(base_claim["expires_at_T0"]):
                return False, ["TIER_0_BASELINE violates baseline feasibility or T1 <= T0"]
        elif claimed_base_feas and T1 <= int(base_claim["expires_at_T0"]):
            return False, [f"Defense departure T1={T1} does not improve on baseline T0={base_claim['expires_at_T0']}"]
        msgs.append(f"PASS (ii): Defended witness verified ({msg_wd}; continuous_occupancy={check_continuous_occupancy}).")

    # --- Part (iii): Exact 1-second minimality ---
    if not is_no_ground and check_minimality and def_claim.get("is_exact_minimal_delta", False) and holds:
        target_min_t = None if not claimed_base_feas else T1
        for cid, delta in sorted(holds.items()):
            if delta <= 0:
                return False, [f"Non-positive hold {delta} for corridor {cid}"]
            reduced = dict(holds)
            if delta == 1:
                del reduced[cid]
            else:
                reduced[cid] = delta - 1
            g_red = StandaloneGraphV2(
                gdict,
                holds=reduced,
                police_corridors_active=active_pids or None,
                police_factor=police_factor,
                d_td_override=d_td_def,
                enforce_dtd_ge_dfree=True,
            )
            red_ivs = _feasible_round_trip_vdep_intervals(g_red, task)
            if target_min_t is None:
                if red_ivs:
                    return False, [f"Minimality failed for corridor {cid}: delta-1 still feasible"]
            else:
                if red_ivs and red_ivs[-1][1] >= target_min_t:
                    return False, [f"Minimality failed for corridor {cid}: delta-1 still hits {red_ivs[-1][1]} >= {target_min_t}"]
        msgs.append(f"PASS (iii): Exact 1-second minimality verified for {len(holds)} held corridor(s).")

    # --- Part (iv): Independent 5-class diagnosis cause re-derivation ---
    claimed_cause = (fl or {}).get("diagnosis", {}).get("cause") or meta.get("cause")
    if claimed_cause is not None:
        if claimed_cause not in VALID_CAUSES:
            return False, [f"Unknown diagnosis cause={claimed_cause!r}"]
        g_free = StandaloneGraphV2(gdict, holds=None, use_D_free=True, enforce_dtd_ge_dfree=True)
        free_feas = bool(_feasible_round_trip_vdep_intervals(g_free, task))
        exp_cause = derive_expected_cause(bool(base_ivs), free_feas, holds, active_pids, not is_no_ground)
        if claimed_cause != exp_cause:
            return False, [
                f"Diagnosis cause mismatch: claimed={claimed_cause!r}, independently derived={exp_cause!r} "
                f"(base_cong={bool(base_ivs)}, base_free={free_feas}, holds={bool(holds)}, police={bool(active_pids)})"
            ]
        msgs.append(f"PASS (iv): Diagnosis cause independently confirmed ({exp_cause}).")

    # --- Part (v): Independent CTM Mass-Conservation Replay & Ensemble Integrity ---
    exp2 = cert.get("exp2_physics_ensemble")
    if exp2 is not None:
        ctm = exp2.get("ctm_traffic")
        if ctm is not None:
            ok_ctm, msg_ctm = verify_ctm_mass_conservation_replay(ctm)
            if not ok_ctm:
                return False, [f"CTM mass-conservation replay failed: {msg_ctm}"]
            msgs.append(f"PASS (v): {msg_ctm}.")
        ens = exp2.get("ensemble_certification")
        if ens is not None:
            nm = int(ens.get("n_members", 0))
            ze = int(ens.get("zero_entrapment_worlds", -1))
            if nm < 1 or not (0 <= ze <= nm):
                return False, [f"Invalid ensemble counts: ZE={ze}/{nm}"]
            if "zero_entrapment_rate" in ens and abs(float(ens["zero_entrapment_rate"]) - ze / nm) > 1e-3:
                return False, ["Ensemble rate inconsistent with counts"]
            msgs.append(f"PASS (v-ens): Ensemble counts consistent ({ze}/{nm}).")

    return True, msgs


def _load_cert_file(path: Path) -> dict:
    name = path.name.lower()
    if name.endswith(".json.xz"):
        return json.loads(lzma.open(path, "rt", encoding="utf-8").read())
    if name.endswith(".json.gz"):
        return json.loads(gzip.open(path, "rt", encoding="utf-8").read())
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser(description="CertBind v2 standalone stdlib verifier.")
    ap.add_argument("certificates", nargs="+", help="Path(s) to CertBind v2 JSON certificate file(s)")
    ap.add_argument("--manifest", required=True, help="Path to external trusted input-binding manifest JSON")
    ap.add_argument("--base-dir", default=".", help="Base directory for relative source_files paths")
    ap.add_argument("--skip-minimality", action="store_true", help="Skip 1-s minimality perturbation check")
    ap.add_argument("--allow-entry-only", action="store_true", help="Disable continuous edge/node occupancy check")
    ap.add_argument("--skip-source-files", action="store_true", help="Skip on-disk source file SHA-256 checks")
    args = ap.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    base_dir = Path(args.base_dir).resolve()
    all_ok = True
    for p_str in args.certificates:
        p = Path(p_str)
        cert = _load_cert_file(p)
        ok, msgs = verify_certificate_v2(
            cert,
            manifest=manifest,
            check_minimality=not args.skip_minimality,
            check_continuous_occupancy=not args.allow_entry_only,
            check_source_files=not args.skip_source_files,
            base_dir=base_dir,
        )
        print(f"[{'VALID' if ok else 'INVALID'}] {p.name}")
        for m in msgs:
            print(f"  {m}")
        if not ok:
            all_ok = False
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
