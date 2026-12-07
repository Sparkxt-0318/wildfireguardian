"""Independent route checker for the start-time-dependent model. Standard library only; imports nothing from this
repository. Written from the model definition, following wfg/checker.py (which is unchanged) with the fixed travel
time D replaced by an arrival table.

Instance (plain dict):
  H, waitable, forbidden, B, W, A, IB, AN   as in wfg/checker.py
  edges   [[tail, head], ...]
  arr     [[arr_j(0), ..., arr_j(H)], ...]   arrival second when edge j is started at second t

Route legs: ["EDGE", j, start, end] with end == arr[j][start]; ["WAIT", v, start, end].
"""
from __future__ import annotations

from collections import deque


def _set(ivs):
    out = set()
    for lo, hi in ivs or ():
        out.update(range(int(lo), int(hi) + 1))
    return out


class Model:
    def __init__(self, inst):
        self.H = int(inst["H"])
        self.tail = [int(e[0]) for e in inst["edges"]]
        self.head = [int(e[1]) for e in inst["edges"]]
        self.arr = [list(map(int, a)) for a in inst["arr"]]
        for a in self.arr:
            for t in range(self.H + 1):
                if a[t] < t + 1:
                    raise ValueError("every move must take at least one second")
        self.waitable = {int(v) for v in inst.get("waitable", ())}
        self.forbidden = {(int(i), int(j)) for i, j in inst.get("forbidden", ())}
        self.B = {int(k): _set(v) for k, v in (inst.get("B") or {}).items()}
        self.W = {int(k): _set(v) for k, v in (inst.get("W") or {}).items()}
        self.A = {int(k): _set(v) for k, v in (inst.get("A") or {}).items()}
        self.IB = {int(k): _set(v) for k, v in (inst.get("IB") or {}).items()}
        self.AN = {int(k): _set(v) for k, v in (inst.get("AN") or {}).items()}
        self.out = {}
        for j, u in enumerate(self.tail):
            self.out.setdefault(u, []).append(j)

    def edge_ok(self, last, j, t):
        if last is not None and (last, j) in self.forbidden:
            return "turn forbidden"
        if t > self.H or self.arr[j][t] > self.H:
            return "ends after H"
        if t in self.B.get(j, ()):
            return "edge closed at start"
        return None

    def wait_ok(self, v, t):
        if v not in self.waitable:
            return "not waitable"
        if t + 1 > self.H:
            return "wait ends after H"
        if t in self.W.get(v, ()):
            return "wait closed"
        return None


def check_route(inst, origin, departure, route):
    m = inst if isinstance(inst, Model) else Model(inst)
    o, t = int(origin), int(departure)
    if not 0 <= t <= m.H or t in m.IB.get(o, ()):
        return False, "bad departure"
    if not route:
        return (t in m.AN.get(o, ())), "empty route"
    node, last, admitted = o, None, False
    for leg in route:
        kind, x, a, b = leg[0], int(leg[1]), int(leg[2]), int(leg[3])
        if a != t:
            return False, "leg starts at wrong time"
        if kind == "EDGE":
            if m.tail[x] != node:
                return False, "edge does not leave current node"
            why = m.edge_ok(last, x, a)
            if why:
                return False, why
            if b != m.arr[x][a]:
                return False, "edge end time is not arr[j][start]"
            node, last, t, admitted = m.head[x], x, b, True
        elif kind == "WAIT":
            if x != node or b <= a:
                return False, "bad wait"
            for s in range(a, b):
                why = m.wait_ok(node, s)
                if why:
                    return False, why
            t, admitted = b, False
        else:
            return False, "unknown leg"
    if not admitted or t not in m.A.get(last, ()):
        return False, "not accepted"
    return True, "accepted"


def find_route(inst, origin, departure, *, limit=5_000_000):
    """Exhaustive BFS over (node, last edge, time, admitted); no pruning."""
    m = inst if isinstance(inst, Model) else Model(inst)
    o, t0 = int(origin), int(departure)
    if not 0 <= t0 <= m.H or t0 in m.IB.get(o, ()):
        return None
    if t0 in m.AN.get(o, ()):
        return []
    start = (o, None, t0, False)
    parent = {start: None}
    q = deque([start])
    while q:
        cfg = q.popleft()
        node, last, t, admitted = cfg
        if admitted and t in m.A.get(last, ()):
            legs = []
            while parent[cfg] is not None:
                cfg, leg = parent[cfg]
                legs.append(leg)
            return legs[::-1]
        nxt = []
        for j in m.out.get(node, ()):
            if m.edge_ok(last, j, t) is None:
                a = m.arr[j][t]
                nxt.append(((m.head[j], j, a, True), ["EDGE", j, t, a]))
        if m.wait_ok(node, t) is None:
            nxt.append(((node, last, t + 1, False), ["WAIT", node, t, t + 1]))
        for c, leg in nxt:
            if c not in parent:
                parent[c] = (cfg, leg)
                q.append(c)
                if len(parent) > limit:
                    raise RuntimeError("search space above limit")
    return None


def feasible_set(inst, origin):
    m = inst if isinstance(inst, Model) else Model(inst)
    return [t for t in range(m.H + 1) if find_route(m, origin, t) is not None]
