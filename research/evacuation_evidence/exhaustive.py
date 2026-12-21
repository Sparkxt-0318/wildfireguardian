from .model import encode, labels, solve
from collections import Counter
from itertools import product, combinations


def oracle(n, s, options, anchor=False):
    # Generate absolute time traces independently, grouped by observed values.
    paths = [(0, *p, n + s) for p in combinations(range(1, n + s), n - 1)]
    free = [0, n] + ([1] if anchor else [])
    inside = [i for i in range(n) if i not in free]
    masks = [z for size in range(len(inside) + 1) for z in combinations(inside, size)]
    counts = Counter()
    classes = Counter()
    for fire in options:

        def answer(t):
            return tuple(
                "C"
                if any(
                    j >= f and (r is None or j < r) for j in range(t[i], t[i + 1] + 1)
                )
                else ("B" if t[i] < f else "A")
                for i, f, r in fire
            )

        ans = list(map(answer, paths))
        for t, z in zip(paths, ans):
            anchors = {i: t[i] for i in free}
            feasible = [
                (p, v)
                for p, v in zip(paths, ans)
                if all(p[i] == w for i, w in anchors.items())
            ]
            diff = [p for p, v in feasible if v != z]

            def ok(mask):
                return not any(all(t[i] == p[i] for i in mask) for p in diff)

            best = next(k for k in masks if ok(k))
            rec, _ = encode(t, range(n + 1), fire, anchors)
            assert ok(rec) and len(rec) == len(best) and tuple(labels(t, fire)) == z
            counts[len(rec)] += 1
            possible = {"C" in v for p, v in feasible}
            w, a, b = solve([1] * n, anchors, fire)
            assert w == (
                {True: "forced", False: "clear"}[next(iter(possible))]
                if len(possible) == 1
                else "mixed"
            )
            for p, contact in [(a, False), (b, True)]:
                if p:
                    assert (
                        tuple(p) in paths
                        and all(p[i] == v for i, v in anchors.items())
                        and ("C" in answer(p)) == contact
                    )
            classes[w] += 1
    return counts, classes


def run():
    out = {}
    for mode in ["permanent", "finite", "overlap"]:
        C = Counter()
        D = Counter()
        sub = []
        for n in range(2, 6) if mode == "permanent" else range(2, 5):
            for s in range(4):
                if mode == "permanent":
                    opts = (
                        [(i, i + 1 + x, None) for i, x in enumerate(p)]
                        for p in product(range(s + 2), repeat=n - 1)
                    )
                elif mode == "finite":
                    opts = (
                        [(i, *h) for i, h in enumerate(p)]
                        for p in product(
                            [(1, 2), (2, 4), (3, 6), (5, 8), (6, 9), (9, 12)], repeat=n
                        )
                    )
                else:
                    opts = (
                        [
                            (n - 2, j + 1, j + 3),
                            (n - 2, j + 2, j + 4),
                            (n - 2, j + 5, None),
                            (i, j + 2, j + 3),
                        ]
                        for i in range(n)
                        for j in range(n + s + 1)
                    )
                a, b = oracle(n, s, opts, mode == "overlap")
                C.update(a)
                D.update(b)
                sub.append(
                    dict(
                        internal_positions=n - 1,
                        total_delay=s,
                        instances=sum(a.values()),
                        minimum_records=sum(k * v for k, v in a.items()),
                    )
                )
        out[mode] = dict(count=sum(C.values()), records=C, classes=D, disagreements=0)
    return out
