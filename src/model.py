"""Core dynamic road network, blocking intervals, corridor representation, and round-trip task models.

Terminology conventions:
- Roads are "blocked" (never "closed" or "cut off").
- Safe intervals are "time intervals" (never "windows").
- Exact integer seconds in [0, H] throughout.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import Iterable

INF_TIME = 1 << 50


# ---------------------------------------------------------------------------
# Closed integer interval-set utilities: sorted disjoint list of (lo, hi)
# ---------------------------------------------------------------------------

def normalize_ivs(ivs: Iterable[tuple[int, int]], lo_clip: int | None = None, hi_clip: int | None = None) -> list[tuple[int, int]]:
    """Normalize an iterable of inclusive integer intervals (lo, hi) into sorted disjoint merged form."""
    cleaned: list[tuple[int, int]] = []
    for a, b in ivs:
        a_i, b_i = int(a), int(b)
        if lo_clip is not None and a_i < lo_clip:
            a_i = lo_clip
        if hi_clip is not None and b_i > hi_clip:
            b_i = hi_clip
        if a_i <= b_i:
            cleaned.append((a_i, b_i))
    if not cleaned:
        return []
    cleaned.sort()
    out: list[tuple[int, int]] = [cleaned[0]]
    for a, b in cleaned[1:]:
        pa, pb = out[-1]
        if a <= pb + 1:
            if b > pb:
                out[-1] = (pa, b)
        else:
            out.append((a, b))
    return out


def contains_iv(ivs: list[tuple[int, int]], t: int) -> bool:
    """Return True iff integer t lies in sorted disjoint interval list ivs."""
    if not ivs:
        return False
    idx = bisect_right(ivs, (t, INF_TIME)) - 1
    if idx < 0:
        return False
    return ivs[idx][0] <= t <= ivs[idx][1]


def subtract_iv(piece: tuple[int, int], blocked: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Return piece [a, b] minus sorted disjoint interval list blocked."""
    a, b = piece
    if a > b:
        return []
    if not blocked:
        return [(a, b)]
    out: list[tuple[int, int]] = []
    cur = a
    # Skip intervals ending strictly before a
    idx = bisect_left(blocked, (a, -INF_TIME))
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


def subtract_all_ivs(pieces: list[tuple[int, int]], blocked: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Subtract sorted disjoint blocked from sorted disjoint pieces."""
    if not pieces:
        return []
    if not blocked:
        return list(pieces)
    out: list[tuple[int, int]] = []
    for p in pieces:
        out.extend(subtract_iv(p, blocked))
    return out


def intersect_ivs(a_list: list[tuple[int, int]], b_list: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Intersection of two sorted disjoint interval lists."""
    i = j = 0
    na, nb = len(a_list), len(b_list)
    out: list[tuple[int, int]] = []
    while i < na and j < nb:
        lo = a_list[i][0] if a_list[i][0] > b_list[j][0] else b_list[j][0]
        hi = a_list[i][1] if a_list[i][1] < b_list[j][1] else b_list[j][1]
        if lo <= hi:
            out.append((lo, hi))
        if a_list[i][1] < b_list[j][1]:
            i += 1
        else:
            j += 1
    return out


def union_ivs(a_list: list[tuple[int, int]], b_list: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Union of two sorted disjoint interval lists."""
    if not a_list:
        return list(b_list)
    if not b_list:
        return list(a_list)
    return normalize_ivs(a_list + b_list)


def add_iv_inplace(ivs: list[tuple[int, int]], piece: tuple[int, int]) -> None:
    """Insert piece (a, b) into sorted disjoint list ivs in place, merging overlaps/adjacencies."""
    a, b = piece
    if a > b:
        return
    if not ivs:
        ivs.append((a, b))
        return
    # Find first interval that could overlap or touch [a, b] (i.e. hi >= a - 1)
    idx = bisect_left(ivs, (a, -INF_TIME))
    if idx > 0 and ivs[idx - 1][1] >= a - 1:
        idx -= 1
    new_lo, new_hi = a, b
    end = idx
    n = len(ivs)
    while end < n and ivs[end][0] <= new_hi + 1:
        if ivs[end][0] < new_lo:
            new_lo = ivs[end][0]
        if ivs[end][1] > new_hi:
            new_hi = ivs[end][1]
        end += 1
    ivs[idx:end] = [(new_lo, new_hi)]


def max_below_iv(ivs: list[tuple[int, int]], t: int) -> int | None:
    """Largest integer strictly below t contained in sorted disjoint ivs, or None."""
    if not ivs or t <= ivs[0][0]:
        return None
    idx = bisect_left(ivs, (t, -INF_TIME)) - 1
    if idx < 0:
        return None
    u, v = ivs[idx]
    if v < t:
        return v
    # u < t <= v, so t - 1 is in [u, v]
    return t - 1


def min_above_iv(ivs: list[tuple[int, int]], t: int) -> int | None:
    """Smallest integer strictly above t contained in sorted disjoint ivs, or None."""
    if not ivs or t >= ivs[-1][1]:
        return None
    idx = bisect_right(ivs, (t, INF_TIME))
    if idx > 0 and ivs[idx - 1][1] > t:
        return t + 1
    if idx < len(ivs):
        return ivs[idx][0]
    return None


def safe_dwell_starts(vblock: list[tuple[int, int]], tau_load: int, H: int) -> list[tuple[int, int]]:
    """All arrival times t_arr in [0, H - tau_load] where [t_arr, t_arr + tau_load] is disjoint from vblock."""
    if tau_load < 0 or tau_load > H:
        return []
    base = [(0, H - tau_load)]
    if not vblock:
        return base
    expanded = normalize_ivs([(u - tau_load, v) for u, v in vblock], lo_clip=0, hi_clip=H - tau_load)
    return subtract_all_ivs(base, expanded)


def delay_blocking_intervals(
    ivs: list[tuple[int, int]],
    delta: int,
    H: int,
) -> list[tuple[int, int]]:
    """Delay every future blocking onset a > 0 in ivs by delta seconds: [a, b] -> [a + delta, b].

    Onsets at a == 0 represent roads already blocked at issue time and cannot be delayed.
    Preserves strict monotonicity: delta2 >= delta1 => B_{delta2} subseteq B_{delta1}.
    """
    if delta <= 0 or not ivs:
        return list(ivs)
    out: list[tuple[int, int]] = []
    for a, b in ivs:
        if a == 0:
            out.append((0, b))
        else:
            na = a + delta
            if na <= b and na <= H:
                out.append((na, min(b, H)))
    return out


# ---------------------------------------------------------------------------
# Graph, Corridor, and Round-Trip Task Models
# ---------------------------------------------------------------------------

@dataclass
class CorridorInfo:
    corridor_id: int
    name: str
    edges: list[int]                    # directed edge indices belonging to this corridor
    undirected_count: int
    length_m: float
    earliest_block_s: int | None        # min onset > 0 across corridor edges, or 0 if already blocked
    latest_block_s: int | None
    road_names: list[str] = field(default_factory=list)
    road_classes: list[str] = field(default_factory=list)
    defendable: bool = True             # False if already burning at t=0 or zero threatened edges
    strategy: str = ""
    centroid_xy: tuple[float, float] | None = None
    centroid_lonlat: tuple[float, float] | None = None


@dataclass
class DynamicGraph:
    """Time-dynamic directed road graph with blocking time intervals, forbidden turns, and corridors."""
    H: int
    n_nodes: int
    tail: list[int]
    head: list[int]
    D: list[int]
    waitable: list[bool]
    forbidden: set[tuple[int, int]] = field(default_factory=set)
    B: list[list[tuple[int, int]]] = field(default_factory=list)
    W: list[list[tuple[int, int]]] = field(default_factory=list)
    VBlock: list[list[tuple[int, int]]] = field(default_factory=list)
    A: list[list[tuple[int, int]]] = field(default_factory=list)
    AN: dict[int, list[tuple[int, int]]] = field(default_factory=dict)
    length_m: list[float] = field(default_factory=list)
    reverse_edge: list[int | None] = field(default_factory=list)
    corridor_of_edge: list[int | None] = field(default_factory=list)
    corridors: dict[int, CorridorInfo] = field(default_factory=dict)
    node_xy: list[tuple[float, float]] | None = None
    edge_names: list[str | None] | None = None
    edge_classes: list[str | None] | None = None
    source_ways: list[int | None] | None = None

    # Precomputed adjacency
    out: list[list[int]] = field(init=False)
    inc: list[list[int]] = field(init=False)
    pred_edges: list[list[int]] = field(init=False)
    succ_edges: list[list[int]] = field(init=False)

    def __post_init__(self) -> None:
        E = len(self.tail)
        if len(self.head) != E or len(self.D) != E:
            raise ValueError("tail, head, D length mismatch")
        if any(d < 1 for d in self.D):
            raise ValueError("every edge travel time D must be >= 1")
        if len(self.waitable) != self.n_nodes:
            raise ValueError("waitable length must equal n_nodes")

        if not self.B:
            self.B = [[] for _ in range(E)]
        else:
            self.B = [normalize_ivs(b, 0, self.H) for b in self.B]

        if not self.W:
            self.W = [[] for _ in range(self.n_nodes)]
        else:
            self.W = [normalize_ivs(w, 0, self.H) for w in self.W]

        if not self.VBlock:
            self.VBlock = [[] for _ in range(self.n_nodes)]
        else:
            self.VBlock = [normalize_ivs(vb, 0, self.H) for vb in self.VBlock]

        if not self.A:
            self.A = [[] for _ in range(E)]
        else:
            self.A = [normalize_ivs(a, 0, self.H) for a in self.A]

        self.AN = {
            int(v): normalize_ivs(ivs, 0, self.H)
            for v, ivs in self.AN.items()
            if normalize_ivs(ivs, 0, self.H)
        }

        if not self.length_m:
            self.length_m = [float(d * 10.0) for d in self.D]
        if not self.reverse_edge:
            self.reverse_edge = [None] * E
        if not self.corridor_of_edge:
            self.corridor_of_edge = [None] * E

        self.out = [[] for _ in range(self.n_nodes)]
        self.inc = [[] for _ in range(self.n_nodes)]
        for e in range(E):
            self.out[self.tail[e]].append(e)
            self.inc[self.head[e]].append(e)

        forb = self.forbidden
        self.pred_edges = [
            [p for p in self.inc[self.tail[e]] if (p, e) not in forb]
            for e in range(E)
        ]
        self.succ_edges = [
            [s for s in self.out[self.head[e]] if (e, s) not in forb]
            for e in range(E)
        ]

    @property
    def n_edges(self) -> int:
        return len(self.tail)

    def is_permanent_blocking(self) -> bool:
        """Return True iff hypotheses M1-M4 hold (permanent blocking, shelters open from 0)."""
        H = self.H
        for e in range(self.n_edges):
            b = self.B[e]
            if b:
                if len(b) > 1 or b[0][1] < H - self.D[e]:
                    return False
            a = self.A[e]
            if a:
                if len(a) > 1 or a[0][0] != 0:
                    return False
        for v in range(self.n_nodes):
            if self.waitable[v]:
                w = self.W[v]
                if w and (len(w) > 1 or w[0][1] < H - 1):
                    return False
            vb = self.VBlock[v]
            if vb and (len(vb) > 1 or vb[0][1] < H):
                return False
        for a in self.AN.values():
            if a and (len(a) > 1 or a[0][0] != 0):
                return False
        return True

    def edge_permanent_block_start(self, e: int) -> int:
        """Under permanent blocking, return block onset b_e (or INF_TIME if unblocked)."""
        b = self.B[e]
        return b[0][0] if b else INF_TIME

    def with_corridors(
        self,
        corridor_of_edge: list[int | None],
        corridors: dict[int, CorridorInfo],
    ) -> DynamicGraph:
        """Return a shallow clone sharing topology/blocking with a new corridor abstraction."""
        g = DynamicGraph.__new__(DynamicGraph)
        g.H = self.H
        g.n_nodes = self.n_nodes
        g.tail = self.tail
        g.head = self.head
        g.D = self.D
        g.waitable = self.waitable
        g.forbidden = self.forbidden
        g.B = self.B
        g.W = self.W
        g.VBlock = self.VBlock
        g.A = self.A
        g.AN = self.AN
        g.length_m = self.length_m
        g.reverse_edge = self.reverse_edge
        g.corridor_of_edge = corridor_of_edge
        g.corridors = corridors
        g.node_xy = self.node_xy
        g.edge_names = self.edge_names
        g.edge_classes = self.edge_classes
        g.source_ways = self.source_ways
        g.out = self.out
        g.inc = self.inc
        g.pred_edges = self.pred_edges
        g.succ_edges = self.succ_edges
        return g

    def apply_defense(self, holds: dict[int, int]) -> DynamicGraph:
        """Return a graph with specified corridors {cid: delta_s} delayed by delta_s seconds."""
        if not holds:
            return self
        new_B = list(self.B)
        H = self.H
        for cid, delta in holds.items():
            if delta <= 0:
                continue
            cinfo = self.corridors.get(cid)
            if cinfo is not None:
                for e in cinfo.edges:
                    if new_B[e]:
                        new_B[e] = delay_blocking_intervals(new_B[e], delta, H)
            else:
                for e, ec in enumerate(self.corridor_of_edge):
                    if ec == cid and new_B[e]:
                        new_B[e] = delay_blocking_intervals(new_B[e], delta, H)
        g = DynamicGraph.__new__(DynamicGraph)
        g.H = self.H
        g.n_nodes = self.n_nodes
        g.tail = self.tail
        g.head = self.head
        g.D = self.D
        g.waitable = self.waitable
        g.forbidden = self.forbidden
        g.B = new_B
        g.W = self.W
        g.VBlock = self.VBlock
        g.A = self.A
        g.AN = self.AN
        g.length_m = self.length_m
        g.reverse_edge = self.reverse_edge
        g.corridor_of_edge = self.corridor_of_edge
        g.corridors = self.corridors
        g.node_xy = self.node_xy
        g.edge_names = self.edge_names
        g.edge_classes = self.edge_classes
        g.source_ways = self.source_ways
        g.out = self.out
        g.inc = self.inc
        g.pred_edges = self.pred_edges
        g.succ_edges = self.succ_edges
        return g

    def defendable_corridor_ids(self) -> list[int]:
        """Return sorted list of corridor IDs that have at least one edge with a future blocking onset a > 0."""
        out: set[int] = set()
        for e, cid in enumerate(self.corridor_of_edge):
            if cid is None:
                continue
            cinfo = self.corridors.get(cid)
            if cinfo is not None and not cinfo.defendable:
                continue
            if any(a > 0 for a, _ in self.B[e]):
                out.add(cid)
        return sorted(out)


@dataclass
class RoundTripTask:
    """Assisted round-trip pickup query specification."""
    depot: int
    villages: list[int]
    tau_load: int
    depot_ready_t: int = 0
    shelters: list[int] = field(default_factory=list)
    # Optional per-village shelter subset (if None, any shelter encoded in graph.A is accepted)
    village_shelters: dict[int, list[int]] | None = None
