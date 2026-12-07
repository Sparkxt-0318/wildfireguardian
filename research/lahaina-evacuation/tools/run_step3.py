"""Step 3: backward search from the exits on the Lahaina network for each blocking timeline.

For every timeline (early, late, paper) and movement variant (no waiting = main; waiting at junctions; no U-turns):
  * backward() from wfg/deadline_field/core.py (copy of the user's solver, unchanged)
  * certificate: check_fixed_point (solver module) and an independent recomputation of every origin's
    feasible set by the worklist of wfg/verify_certificate.py
  * per origin: feasible departure intervals, latest departure L, earliest-arrival route at L (witness),
    exit reached; witness checked by wfg/checker.py check_route
  * exhaustive comparison: wfg/checker.py find_route (BFS, no pruning) at every interval end, one second past
    every end, and at random seconds
Writes runs/step3.json and runs/step3_origins.csv.
"""
from __future__ import annotations

import csv
import json
import random
import resource
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "wfg"))

import checker  # noqa: E402
from wfg.deadline_field import core, intervals as iv  # noqa: E402
from lahaina.instance import H, Net, make_instance, timeline_clock, checker_dict, s_to_clock  # noqa: E402
from lahaina import indep  # noqa: E402


def uturn_pairs(net):
    return {(i, j) for i in range(len(net.edges)) for j in range(len(net.edges))
            if net.tail[i] == net.head[j] and net.head[i] == net.tail[j]}


def solve(net, clock, variant):
    inst = make_instance(net, clock, wait=(variant == "wait"))
    if variant == "no_uturn":
        inst.forbidden = uturn_pairs(net)
    t = time.perf_counter()
    fld = core.backward(inst)
    sets = {name: core.issue_set(fld, o) for name, o in net.origins.items()}
    dt = time.perf_counter() - t
    return inst, fld, sets, dt


def route_names(net, legs):
    out = []
    for kind, x, a, b in legs:
        out.append(net.ename[x] if kind == "EDGE" else "wait@%s %ds" % (net.node_names[x], b - a))
    return out


def run(seed=1, n_random=20):
    rng = random.Random(seed)
    net = Net()
    results = {"H": H, "t0": "11:00 HST", "variants": {}}
    rows = []
    for tl in ["early", "late", "paper"]:
        clock = timeline_clock(net, tl)
        for variant in ["no_wait", "wait", "no_uturn"]:
            inst, fld, sets, dt = solve(net, clock, variant)
            # timing over repeats
            reps = 200
            t = time.perf_counter()
            for _ in range(reps):
                f2 = core.backward(inst)
                for o in net.origins.values():
                    core.issue_set(f2, o)
            per_run = (time.perf_counter() - t) / reps
            tracemalloc.start()
            f3 = core.backward(inst)
            for o in net.origins.values():
                core.issue_set(f3, o)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            n_states = core.check_fixed_point(fld)
            ind = indep.recompute(inst, net.exit_edges, net.origins)
            indep_ok = all(ind[n] == sets[n] for n in sets)
            m = checker.Model(checker_dict(inst))
            n_exh = n_exh_agree = 0
            exh_time = 0.0
            n_wit = n_wit_ok = 0
            per_origin = {}
            for name, o in net.origins.items():
                S = sets[name]
                L = S[-1][1] if S else None
                wit = core.witness(fld, o, L) if L is not None else None
                ex = None
                if wit is not None:
                    arr, legs = wit
                    ok, why = checker.check_route(m, o, L, [list(l) for l in legs])
                    n_wit += 1
                    n_wit_ok += ok
                    ex = net.ename[legs[-1][1]]
                # witness at every interval start too
                for lo, hi in S:
                    w = core.witness(fld, o, lo)
                    ok, _ = checker.check_route(m, o, lo, [list(l) for l in w[1]])
                    n_wit += 1
                    n_wit_ok += ok
                probes = set()
                for lo, hi in S:
                    probes.update({lo, hi, lo - 1, hi + 1})
                probes.update(rng.randrange(0, H + 1) for _ in range(n_random))
                probes = sorted(p for p in probes if 0 <= p <= H)
                for p in probes:
                    t = time.perf_counter()
                    r = checker.find_route(m, o, p, limit=50_000_000)
                    exh_time += time.perf_counter() - t
                    n_exh += 1
                    n_exh_agree += (r is not None) == iv.contains(S, p)
                per_origin[name] = {
                    "intervals_s": S,
                    "intervals_clock": [[s_to_clock(a), s_to_clock(b)] for a, b in S],
                    "feasible_s": iv.measure(S),
                    "latest_s": L,
                    "latest_clock": s_to_clock(L) if L is not None else None,
                    "exit": ex,
                    "arrival_s": wit[0] if wit else None,
                    "route": route_names(net, wit[1]) if wit else None,
                }
                rows.append({"timeline": tl, "variant": variant, "origin": name,
                             "n_intervals": len(S),
                             "intervals": "; ".join("%s-%s" % (s_to_clock(a), s_to_clock(b)) for a, b in S),
                             "latest": s_to_clock(L) if L is not None else "",
                             "latest_s": "" if L is None else L,
                             "exit": ex or "", "route_edges": len(wit[1]) if wit else ""})
            results["variants"]["%s/%s" % (tl, variant)] = {
                "timeline": tl, "variant": variant,
                "solve_s_first": dt, "solve_s_mean_of_%d" % reps: per_run,
                "peak_tracemalloc_bytes": peak,
                "pushes": fld.stats["pushes"], "pieces": fld.stats["pieces"],
                "fixed_point_states_checked": n_states,
                "independent_recompute_equal": indep_ok,
                "witness_checked": n_wit, "witness_valid": n_wit_ok,
                "exhaustive_probes": n_exh, "exhaustive_agree": n_exh_agree,
                "exhaustive_seconds": exh_time,
                "origins": per_origin,
            }
            v = results["variants"]["%s/%s" % (tl, variant)]
            print("%-6s %-9s solve %.2f ms  states %d  indep %s  witness %d/%d  exhaustive %d/%d (%.1fs)" % (
                tl, variant, per_run * 1e3, n_states, indep_ok, n_wit_ok, n_wit, n_exh_agree, n_exh, exh_time))
    results["max_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    (ROOT / "runs").mkdir(exist_ok=True)
    (ROOT / "runs" / "step3.json").write_text(json.dumps(results, indent=1))
    with open(ROOT / "runs" / "step3_origins.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    run()
