"""Start-time-dependent extension of the backward deadline field (wfg/deadline_field/core.py, unchanged).

Model change: an edge j started at second t arrives at arr[j][t] (an integer), with
    arr[j][t] >= t + 1          (every move takes at least one second)
    arr[j][t] <= arr[j][t + 1]  (FIFO: leaving later never means arriving earlier).
Everything else (B, W, A, IB, AN, forbidden turns, waiting) is as in core.Instance. With arr[j][t] = t + D[j] the
model is the original one.

Why the field stays exact. The set equation becomes
    R[s] = U_{j: tail j = head s, (s, j) allowed} ( pre_j(G[j]) minus B[j] )  [u waiting closure at head s]
    pre_j(X) = { t in [0, H] : arr[j][t] in X },   G[j] = R[j] u A[j].
Because arr[j] is nondecreasing, the preimage of one interval [lo, hi] is one interval [first t with arr >= lo,
last t with arr <= hi] (two binary searches), so interval sets stay closed under the update and the worklist of
core.backward carries over with the shift replaced by the preimage. Because arr[j][t] >= t + 1, the time-expanded
graph is acyclic, so the equation has exactly one solution (induction on t from H down); check_fixed_point_td
verifies that the stored sets satisfy it.
"""
from __future__ import annotations

import bisect
import heapq
from dataclasses import dataclass, field

from wfg.deadline_field import intervals as iv


@dataclass
class TDInstance:
    H: int
    n_nodes: int
    tail: list
    head: list
    arr: list                      # per edge: list of H + 1 ints, arr[j][t] for t = 0..H
    waitable: list
    forbidden: set = field(default_factory=set)
    B: list = None
    W: list = None
    A: list = None
    IB: dict = field(default_factory=dict)
    AN: dict = field(default_factory=dict)

    def __post_init__(self):
        E = len(self.tail)
        if self.B is None:
            self.B = [[] for _ in range(E)]
        if self.W is None:
            self.W = [[] for _ in range(self.n_nodes)]
        if self.A is None:
            self.A = [[] for _ in range(E)]
        for j, a in enumerate(self.arr):
            if len(a) != self.H + 1:
                raise ValueError("arr[%d] must have H + 1 entries" % j)
            for t in range(self.H + 1):
                if a[t] < t + 1:
                    raise ValueError("arr[%d][%d] = %d < t + 1" % (j, t, a[t]))
                if t and a[t] < a[t - 1]:
                    raise ValueError("arr[%d] is not FIFO at t = %d" % (j, t))
        self.out = [[] for _ in range(self.n_nodes)]
        self.inc = [[] for _ in range(self.n_nodes)]
        for j in range(E):
            self.out[self.tail[j]].append(j)
            self.inc[self.head[j]].append(j)
        self.B = [iv.normalize(b) for b in self.B]
        self.W = [iv.normalize(w) for w in self.W]
        self.A = [[(max(lo, 0), min(hi, self.H)) for lo, hi in iv.normalize(a) if lo <= self.H and hi >= 0]
                  for a in self.A]
        self.AN = {int(n): [(max(lo, 0), min(hi, self.H)) for lo, hi in iv.normalize(a) if lo <= self.H and hi >= 0]
                   for n, a in self.AN.items()}


def preimage(a, piece, H):
    """{t in [0, H] : lo <= a[t] <= hi} for nondecreasing a; one interval or None."""
    lo, hi = piece
    t0 = bisect.bisect_left(a, lo)
    t1 = bisect.bisect_right(a, hi) - 1
    t1 = min(t1, H)
    if t0 > t1:
        return None
    return (t0, t1)


def _wait_close(piece, Wv):
    lo, hi = piece
    w = iv.max_below(Wv, lo)
    lo2 = 0 if w is None else max(w + 1, 0)
    return (min(lo, lo2), hi)


@dataclass
class TDField:
    inst: TDInstance
    R: list
    G: list
    stats: dict


def backward_td(inst: TDInstance) -> TDField:
    E = len(inst.tail)
    R = [[] for _ in range(E)]
    pred = [[i for i in inst.inc[inst.tail[j]] if (i, j) not in inst.forbidden] for j in range(E)]
    heap = []
    pushes = pops = 0
    for j in range(E):
        for lo, hi in inst.A[j]:
            heapq.heappush(heap, (-hi, j, lo, hi))
            pushes += 1
    while heap:
        _, j, lo, hi = heapq.heappop(heap)
        pops += 1
        p = preimage(inst.arr[j], (lo, hi), inst.H)
        if p is None:
            continue
        cand = iv.subtract(p, inst.B[j])
        if not cand:
            continue
        for s in pred[j]:
            new = iv.subtract_all(cand, R[s])
            if not new:
                continue
            hv = inst.head[s]
            if inst.waitable[hv]:
                ext = []
                for q in new:
                    ext.extend(iv.subtract(_wait_close(q, inst.W[hv]), R[s]))
                new = iv.subtract_all(iv.normalize(ext), R[s])
            for q in new:
                iv.add(R[s], q)
            for q in new:
                for r in iv.subtract(q, inst.A[s]):
                    heapq.heappush(heap, (-r[1], s, r[0], r[1]))
                    pushes += 1
    G = [iv.normalize(R[j] + inst.A[j]) for j in range(E)]
    return TDField(inst, R, G, {"pushes": pushes, "pops": pops, "pieces": sum(len(r) for r in R)})


def _pre_set(inst, j, X):
    out = []
    for piece in X:
        p = preimage(inst.arr[j], piece, inst.H)
        if p is not None:
            out.extend(iv.subtract(p, inst.B[j]))
    return out


def issue_core_td(fld: TDField, o: int):
    inst = fld.inst
    X = []
    for j in inst.out[o]:
        X.extend(_pre_set(inst, j, fld.G[j]))
    X = iv.normalize(X)
    if inst.waitable[o]:
        X = iv.normalize([_wait_close(p, inst.W[o]) for p in X])
    return iv.normalize(X + inst.AN.get(o, []))


def issue_set_td(fld: TDField, o: int):
    return iv.subtract_all(issue_core_td(fld, o), iv.normalize(fld.inst.IB.get(o, [])))


def check_fixed_point_td(fld: TDField):
    inst = fld.inst
    for s in range(len(inst.tail)):
        hv = inst.head[s]
        rhs = []
        for j in inst.out[hv]:
            if (s, j) in inst.forbidden:
                continue
            rhs.extend(_pre_set(inst, j, fld.G[j]))
        if inst.waitable[hv]:
            for lo, hi in fld.R[s]:
                a, b = max(lo - 1, 0), hi - 1
                if a <= b:
                    rhs.extend(iv.subtract((a, b), inst.W[hv]))
        rhs = iv.normalize(rhs)
        if rhs != fld.R[s]:
            raise AssertionError("fixed point violated at state %d" % s)
        if fld.G[s] != iv.normalize(fld.R[s] + inst.A[s]):
            raise AssertionError("G != R u A at state %d" % s)
    return len(inst.tail)


def witness_td(fld: TDField, o: int, t: int):
    """Earliest-arrival accepted journey from o departing at t inside the field (Dijkstra on time; every pushed
    state can complete). Returns (arrival, legs) or None."""
    inst = fld.inst
    if iv.contains(iv.normalize(inst.IB.get(o, [])), t):
        return None
    if iv.contains(inst.AN.get(o, []), t):
        return t, []
    core = issue_core_td(fld, o)
    if not iv.contains(core, t):
        return None
    ISSUE = -1
    start = (ISSUE, t, False)
    heap = [(t, 0, start)]
    parent = {start: None}
    seq = 1
    while heap:
        time, _, st = heapq.heappop(heap)
        s, _, admitted = st
        if admitted and iv.contains(inst.A[s], time):
            legs = []
            cur = st
            while parent[cur] is not None:
                prev, leg = parent[cur]
                legs.append(leg)
                cur = prev
            return time, legs[::-1]
        node = o if s == ISSUE else inst.head[s]
        for j in inst.out[node]:
            if s != ISSUE and (s, j) in inst.forbidden:
                continue
            a = inst.arr[j][time]
            if a > inst.H or iv.contains(inst.B[j], time) or not iv.contains(fld.G[j], a):
                continue
            key = (j, a, True)
            if key not in parent:
                parent[key] = (st, ("EDGE", j, time, a))
                heapq.heappush(heap, (a, seq, key)); seq += 1
        if inst.waitable[node] and time + 1 <= inst.H and not iv.contains(inst.W[node], time):
            nxt = core if s == ISSUE else fld.R[s]
            if iv.contains(nxt, time + 1):
                key = (s, time + 1, False)
                if key not in parent:
                    parent[key] = (st, ("WAIT", node, time, time + 1))
                    heapq.heappush(heap, (time + 1, seq, key)); seq += 1
    raise AssertionError("field says feasible but no witness found")
