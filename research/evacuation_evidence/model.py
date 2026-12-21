"""All finite operations on integers or Fractions, inclusive occupancy, fire [F,R)."""

from bisect import bisect_left
from itertools import accumulate
from math import inf


def labels(t, fire):
    return [
        "B" if t[i + 1] < f else "A" if r is not None and t[i] >= r else "C"
        for i, f, r in fire
    ]


def encode(t, m, fire, anchors):
    x = [a - b for a, b in zip(t, m)]
    assert x == sorted(x) and len(x) == len(t) == len(m)
    free = sorted(anchors)
    needs = []

    def condition(i, c, k, side):
        q = bisect_left(x, c)
        a, b = (i, q - 1) if x[i] < c else (q, i)
        v = bisect_left(free, a)
        if v == len(free) or free[v] > b:
            needs.append((b, a, k, side))

    for k, ((i, f, r), z) in enumerate(zip(fire, labels(t, fire))):
        if z != "A":
            condition(i + 1, f - m[i + 1], k, "end")
        if z != "B" and r is not None:
            condition(i, r - m[i], k, "start")
    picks = []
    dual = []
    for b, a, k, side in sorted(needs):
        if not picks or picks[-1] < a:
            picks.append(b)
            dual.append([k, side])
    return picks, dual


def gaps(block):
    a = -inf
    for f, r in sorted(block, key=lambda v: v[0]):
        if f > a:
            yield a, f
        if r is None:
            return
        a = max(a, r)
    yield a, inf


def solve(d, anchors, fire):
    """Return (status, clear witness, contact witness)."""
    n = len(d)
    if (
        not n
        or min(d) < 0
        or 0 not in anchors
        or n not in anchors
        or any(not 0 <= i <= n for i in anchors)
    ):
        return "unknown", None, None
    m = list(accumulate(d, initial=0))
    x = {i: t - m[i] for i, t in anchors.items()}
    if any(x[a] > x[b] for a, b in zip(sorted(x), sorted(x)[1:])):
        return "unknown", None, None
    lo = []
    hi = [0] * (n + 1)
    for i in range(n + 1):
        lo.append(x[i] if i in x else lo[-1])
    for i in reversed(range(n + 1)):
        hi[i] = x[i] if i in x else hi[i + 1]
    bad = None
    hazards = [[] for _ in d]
    for i, f, r in fire:
        if i < 0 or i >= n or (r is not None and f >= r):
            return "unknown", None, None
        hazards[i].append((f, r))
        if (
            bad is None
            and hi[i + 1] + m[i + 1] >= f
            and (r is None or lo[i] + m[i] < r)
        ):
            bad = [v + w for v, w in zip(m, lo[: i + 1] + hi[i + 1 :])]
    if bad is None:
        return "clear", [v + w for v, w in zip(m, lo)], None
    # Each tuple holds a reachable half-open range and a linked predecessor.
    states = [(anchors[0], inf, None)]
    for i, h in enumerate(hazards):
        nxt = []
        for a, b in gaps(h):
            best = inf
            for l, u, trail in states:
                v = anchors.get(i, max(a, l))
                if max(a, l) <= v < min(b, u) and v < best:
                    best, ptr = v, trail
            if best + d[i] < b:
                nxt.append((best + d[i], b, (best, ptr)))
        states = nxt
    for l, u, ptr in states:
        if l <= anchors[n] < u:
            t = [anchors[n]]
            while ptr:
                v, ptr = ptr
                t.append(v)
            return "mixed", t[::-1], bad
    return "forced", None, bad
