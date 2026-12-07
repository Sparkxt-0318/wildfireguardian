"""Exactness test of the start-time-dependent solver (wfg/td_core.py) against exhaustive search
(wfg/checker_td.py find_route, BFS without pruning), on random time-dependent networks.

Per network: random directed graph (3..8 nodes, 3..16 edges, self-loops excluded), horizon H in 20..70, a random FIFO
arrival table per edge (travel time 1..7 s drawn per start second, made FIFO by a running maximum of arrival),
random blocked start intervals (some edges reopen), random acceptance intervals on 1..3 edges, random waitable nodes
with random wait-blocked seconds, random forbidden turns, random origin-blocked seconds. For every node as origin:
the solver's feasible departure set must equal the exhaustive set second by second; the fixed-point certificate
must hold; the earliest-arrival witness at every feasible second must pass checker_td.check_route.
A second check: with constant travel times, td_core must give the same sets as the original core.backward.
Writes runs/td_random_test.json.
"""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "wfg"))
import checker_td  # noqa: E402
from wfg import td_core  # noqa: E402
from wfg.deadline_field import core, intervals as iv  # noqa: E402


def rand_ivs(rng, H, k, maxlen):
    out = []
    for _ in range(k):
        a = rng.randrange(0, H + 1)
        out.append((a, min(H, a + rng.randrange(0, maxlen + 1))))
    return iv.normalize(out)


def rand_instance(rng, constant=False):
    n = rng.randint(3, 8)
    E = rng.randint(3, 16)
    H = rng.randint(20, 70)
    tail, head = [], []
    while len(tail) < E:
        u, v = rng.randrange(n), rng.randrange(n)
        if u != v:
            tail.append(u)
            head.append(v)
    arr, D = [], []
    for j in range(E):
        if constant:
            d = rng.randint(1, 7)
            D.append(d)
            arr.append([t + d for t in range(H + 1)])
        else:
            a, m = [], 0
            for t in range(H + 1):
                m = max(m, t + rng.randint(1, 7))
                a.append(m)
            arr.append(a)
    B = [rand_ivs(rng, H, rng.randint(0, 3), H // 3) if rng.random() < 0.6 else [] for _ in range(E)]
    A = [[] for _ in range(E)]
    for j in rng.sample(range(E), rng.randint(1, min(3, E))):
        A[j] = rand_ivs(rng, H, rng.randint(1, 2), H) or [(0, H)]
    waitable = [rng.random() < 0.4 for _ in range(n)]
    W = [rand_ivs(rng, H, rng.randint(0, 2), H // 4) if waitable[v] else [] for v in range(n)]
    forbidden = set()
    for i in range(E):
        for j in range(E):
            if head[i] == tail[j] and rng.random() < 0.15:
                forbidden.add((i, j))
    IB = {v: rand_ivs(rng, H, 1, H // 5) for v in range(n) if rng.random() < 0.2}
    return dict(n=n, E=E, H=H, tail=tail, head=head, arr=arr, D=D, B=B, A=A, waitable=waitable, W=W,
                forbidden=forbidden, IB=IB)


def to_checker(d):
    return {"H": d["H"], "edges": [[d["tail"][j], d["head"][j]] for j in range(d["E"])], "arr": d["arr"],
            "waitable": [v for v in range(d["n"]) if d["waitable"][v]],
            "forbidden": [list(p) for p in d["forbidden"]],
            "B": {j: b for j, b in enumerate(d["B"]) if b}, "W": {v: w for v, w in enumerate(d["W"]) if w},
            "A": {j: a for j, a in enumerate(d["A"]) if a}, "IB": d["IB"], "AN": {}}


def main(n_networks=2500, seed=20261204):
    rng = random.Random(seed)
    t0 = time.time()
    stats = {"networks": 0, "origins": 0, "seconds_compared": 0, "mismatches": 0, "witness_checked": 0,
             "witness_invalid": 0, "fixed_point_ok": 0, "nonempty_sets": 0, "multi_interval_sets": 0,
             "constant_vs_core_networks": 0, "constant_vs_core_mismatch": 0}
    first_bad = None
    for k in range(n_networks):
        d = rand_instance(rng)
        inst = td_core.TDInstance(H=d["H"], n_nodes=d["n"], tail=d["tail"], head=d["head"], arr=d["arr"],
                                  waitable=d["waitable"], forbidden=set(d["forbidden"]), B=d["B"], W=d["W"],
                                  A=d["A"], IB=d["IB"])
        fld = td_core.backward_td(inst)
        td_core.check_fixed_point_td(fld)
        stats["fixed_point_ok"] += 1
        m = checker_td.Model(to_checker(d))
        for o in range(d["n"]):
            S = td_core.issue_set_td(fld, o)
            ex = iv.from_set(set(checker_td.feasible_set(m, o)))
            stats["origins"] += 1
            stats["seconds_compared"] += d["H"] + 1
            stats["nonempty_sets"] += bool(S)
            stats["multi_interval_sets"] += len(S) > 1
            if S != ex:
                stats["mismatches"] += 1
                if first_bad is None:
                    first_bad = {"network": k, "origin": o, "solver": S, "exhaustive": ex}
            for lo, hi in S:
                for t in range(lo, hi + 1):
                    w = td_core.witness_td(fld, o, t)
                    ok, _ = checker_td.check_route(m, o, t, [list(x) for x in w[1]])
                    stats["witness_checked"] += 1
                    stats["witness_invalid"] += not ok
        stats["networks"] += 1
    # constant travel times: td_core must reproduce the original solver
    for k in range(500):
        d = rand_instance(rng, constant=True)
        kw = dict(H=d["H"], n_nodes=d["n"], tail=d["tail"], head=d["head"], waitable=d["waitable"],
                  forbidden=set(d["forbidden"]), B=d["B"], W=d["W"], A=d["A"], IB=d["IB"])
        f1 = td_core.backward_td(td_core.TDInstance(arr=d["arr"], **kw))
        f0 = core.backward(core.Instance(D=d["D"], **kw))
        stats["constant_vs_core_networks"] += 1
        for o in range(d["n"]):
            if td_core.issue_set_td(f1, o) != core.issue_set(f0, o):
                stats["constant_vs_core_mismatch"] += 1
    stats["wall_s"] = time.time() - t0
    stats["seed"] = seed
    stats["first_mismatch"] = first_bad
    (ROOT / "runs" / "td_random_test.json").write_text(json.dumps(stats, indent=1))
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
