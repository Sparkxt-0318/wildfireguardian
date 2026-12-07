"""Step 5a/5c: rerun Step 3 with the per-road travel times of their LWR model as functions of clock time.

Input: runs/lwr_L<lanes>_g<gamma2>/travel_times.json (tools/run_lwr.py). For every edge of the union graph:
  tau(t)  probe travel time, linearly interpolated between probe entries (every 10 s) while the road is in the active
          network; free-speed travel time where no probe exists (road not in the active network, or probe not finished
          before 19:30)
  arr(t)  = t + max(1, ceil(tau(t)))  then FIFO-adjusted: arr(t) = max over s <= t of arr(s) (a vehicle that would
          arrive earlier by leaving later is given the later arrival; the size of this adjustment is reported)
Blocking start sets: a road blocked over [b, r) cannot be started at t when [t, arr(t)] meets [b, r).
Solver: wfg/td_core.py; certificates: check_fixed_point_td, witness checked by wfg/checker_td.py, exhaustive BFS
(checker_td.find_route) at every interval end and one second past it. Writes runs/step5a.json (main configuration)
and runs/step5a_all.json (all LWR configurations, incl. 3 exit lanes = Step 5c).
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "wfg"))
import checker_td  # noqa: E402
from wfg import td_core  # noqa: E402
from wfg.deadline_field import core, intervals as iv  # noqa: E402
from lahaina.instance import H, Net, make_instance, timeline_clock, s_to_clock  # noqa: E402

PROBE_EVERY = 10


def active_end(net, e):
    """Last clock second of the contiguous run of networks containing the road (PM 5 runs to H)."""
    end = None
    for k, nw in enumerate(net.networks):
        if nw["name"] in e["present_in"]:
            end = H if k == len(net.networks) - 1 else int(nw["end_s_after_1100"])
    return end


def arrival_tables(net, tt):
    """Raw arrival per entry second. Where the probe data cover t: interpolated probe time. After the last probe
    that finished, while the road is still in the network up to 19:30: the probes did not reach the end of the road
    before 19:30, so the arrival is beyond the horizon (H + 1). If the road left the network (probes dropped at the
    switch), the last finished travel time is carried on to the switch. Elsewhere (road not in the active network):
    free-speed D."""
    arr, adj = [], {}
    for j, e in enumerate(net.edges):
        D = net.D[j]
        tau = [None] * (H + 1)
        beyond = [False] * (H + 1)
        pts = sorted(tt.get(e["name"], []))
        for (t0, a), (t1, b) in zip(pts, pts[1:]):
            if t1 - t0 > PROBE_EVERY + 1e-6:
                continue  # road not in the network in between
            lo, hi = int(math.ceil(t0)), int(math.floor(t1))
            for t in range(max(lo, 0), min(hi, H) + 1):
                w = (t - t0) / (t1 - t0)
                tau[t] = a + w * (b - a)
        n_beyond = n_carried = 0
        if pts:
            t_last, b_last = pts[-1]
            end = active_end(net, e)
            for t in range(int(math.floor(t_last)) + 1, (end if end is not None else -1) + 1):
                if t > H:
                    break
                if end == H:
                    beyond[t] = True
                    n_beyond += 1
                else:
                    tau[t] = b_last
                    n_carried += 1
        raw = [H + 1 if beyond[t] else t + (max(1, math.ceil(tau[t] - 1e-6)) if tau[t] is not None else D)
               for t in range(H + 1)]
        raw = [max(r, t + 1) for t, r in enumerate(raw)]
        fixed, m, n_adj, max_adj = [], 0, 0, 0
        for t, a in enumerate(raw):
            if a < m:
                n_adj += 1
                max_adj = max(max_adj, m - a)
            m = max(m, a)
            fixed.append(m)
        arr.append(fixed)
        adj[e["name"]] = {"seconds_adjusted": n_adj, "max_adjust_s": max_adj,
                          "entry_seconds_not_arriving_by_1930": n_beyond, "entry_seconds_carried_to_switch": n_carried,
                          "max_travel_s": max(fixed[t] - t for t in range(H + 1) if fixed[t] <= H) if any(
                              fixed[t] <= H for t in range(H + 1)) else None, "free_s": D,
                          "seconds_slower_than_free": sum(1 for t in range(H + 1) if fixed[t] - t > D)}
    return arr, adj


def td_blocked(net, clock, arr):
    B = [[] for _ in net.edges]
    for name, ivs in clock.items():
        j = net.eid[name]
        a = arr[j]
        for b, r, _ in ivs:
            hi = H if r is None else min(H, r - 1)
            # first t with arr(t) >= b (arr nondecreasing)
            lo_t, hi_t = 0, H + 1
            while lo_t < hi_t:
                mid = (lo_t + hi_t) // 2
                if a[mid] >= b:
                    hi_t = mid
                else:
                    lo_t = mid + 1
            if lo_t <= hi:
                B[j].append((lo_t, hi))
    return B


def td_instance(net, clock, arr):
    A = [[(0, H)] if j in set(net.exit_edges) else [] for j in range(len(net.edges))]
    return td_core.TDInstance(H=H, n_nodes=len(net.node_names), tail=list(net.tail), head=list(net.head), arr=arr,
                              waitable=[False] * len(net.node_names), B=td_blocked(net, clock, arr), A=A)


def checker_dict_td(inst):
    return {"H": inst.H, "edges": [[inst.tail[j], inst.head[j]] for j in range(len(inst.tail))], "arr": inst.arr,
            "waitable": [], "forbidden": [], "B": {j: b for j, b in enumerate(inst.B) if b}, "W": {},
            "A": {j: a for j, a in enumerate(inst.A) if a}, "IB": {}, "AN": {}}


def solve_td(net, clock, arr, verify=True):
    inst = td_instance(net, clock, arr)
    t = time.perf_counter()
    fld = td_core.backward_td(inst)
    sets = {n: td_core.issue_set_td(fld, o) for n, o in net.origins.items()}
    dt = time.perf_counter() - t
    ver = {}
    if verify:
        ver["fixed_point_states"] = td_core.check_fixed_point_td(fld)
        m = checker_td.Model(checker_dict_td(inst))
        nw = okw = ne = oke = 0
        for n, o in net.origins.items():
            for lo, hi in sets[n]:
                for t0 in (lo, hi):
                    w = td_core.witness_td(fld, o, t0)
                    ok, _ = checker_td.check_route(m, o, t0, [list(x) for x in w[1]])
                    nw += 1
                    okw += ok
                for p in (lo - 1, lo, hi, hi + 1):
                    if 0 <= p <= H:
                        r = checker_td.find_route(m, o, p, limit=50_000_000)
                        ne += 1
                        oke += (r is not None) == iv.contains(sets[n], p)
            if not sets[n]:
                for p in (0, H // 2):
                    ne += 1
                    oke += checker_td.find_route(m, o, p, limit=50_000_000) is None
        ver.update({"witness_checked": nw, "witness_valid": okw, "exhaustive_probes": ne, "exhaustive_agree": oke})
    return inst, fld, sets, dt, ver


def latest(S):
    return S[-1][1] if S else None


def main():
    net = Net()
    cfgs = sorted(p.name for p in (ROOT / "runs").glob("lwr_L*_g*") if (p / "travel_times.json").exists())
    allres = {}
    for cfg in cfgs:
        tt = json.loads((ROOT / "runs" / cfg / "travel_times.json").read_text())
        run = json.loads((ROOT / "runs" / cfg / "run.json").read_text())
        arr, adj = arrival_tables(net, tt)
        raw_v, raw_max, raw_edges = 0, 0.0, set()
        for rn, pts in tt.items():
            m = -1.0
            for t0, b in sorted(pts):
                if t0 + b < m - 1e-9:
                    raw_v += 1
                    raw_max = max(raw_max, m - t0 - b)
                    raw_edges.add(rn)
                m = max(m, t0 + b)
        res = {"lwr_run": run, "probe_raw_fifo": {"violations": raw_v, "max_s": round(raw_max, 1),
                                                   "edges": len(raw_edges), "probes": sum(len(v) for v in tt.values())},
               "fifo": {"edges_adjusted": sum(1 for a in adj.values() if a["seconds_adjusted"]),
                                        "edges_with_entries_not_arriving_by_1930": sum(
                                            1 for a in adj.values() if a["entry_seconds_not_arriving_by_1930"]),
                                        "seconds_adjusted": sum(a["seconds_adjusted"] for a in adj.values()),
                                        "max_adjust_s": max(a["max_adjust_s"] for a in adj.values())},
               "edges": adj, "timelines": {}}
        for tl in ["early", "late", "paper"]:
            clock = timeline_clock(net, tl)
            fr = core.backward(make_instance(net, clock))
            free = {n: core.issue_set(fr, o) for n, o in net.origins.items()}
            # free-speed through the time-dependent solver must equal the original solver
            arr_free = [[t + net.D[j] for t in range(H + 1)] for j in range(len(net.edges))]
            _, _, free_td, _, _ = solve_td(net, clock, arr_free, verify=False)
            inst, fld, sets, dt, ver = solve_td(net, clock, arr)
            per = {}
            for n in net.origins:
                lf, ll = latest(free[n]), latest(sets[n])
                per[n] = {"free": lf, "lwr": ll, "free_clock": s_to_clock(lf) if lf is not None else None,
                          "lwr_clock": s_to_clock(ll) if ll is not None else None,
                          "change_s": (ll - lf) if (lf is not None and ll is not None) else None,
                          "free_measure_s": iv.measure(free[n]), "lwr_measure_s": iv.measure(sets[n]),
                          "lwr_intervals": [[s_to_clock(a), s_to_clock(b)] for a, b in sets[n]]}
            res["timelines"][tl] = {"solve_s": dt, "verify": ver,
                                    "free_td_equals_core": all(free_td[n] == free[n] for n in free),
                                    "per_origin": per}
            ch = [p["change_s"] for p in per.values() if p["change_s"] is not None]
            print("%-16s %-5s solve %.1f ms  fp %s  wit %d/%d  exh %d/%d  free==core %s  latest change: min %s max %s, "
                  "origins changed %d/%d" % (
                      cfg, tl, dt * 1e3, ver["fixed_point_states"], ver["witness_valid"], ver["witness_checked"],
                      ver["exhaustive_agree"], ver["exhaustive_probes"], res["timelines"][tl]["free_td_equals_core"],
                      min(ch) if ch else None, max(ch) if ch else None, sum(1 for c in ch if c), len(ch)))
        print("   FIFO adjustment: %s" % res["fifo"])
        allres[cfg] = res
    (ROOT / "runs" / "step5a_all.json").write_text(json.dumps(allres, indent=1))
    main_cfg = "lwr_L2_g0.0375"
    if main_cfg in allres:
        r = allres[main_cfg]["timelines"]["early"]
        (ROOT / "runs" / "step5a.json").write_text(json.dumps(
            {"config": main_cfg, "timeline": "early", "gamma2": 0.0375, "per_origin": r["per_origin"]}, indent=1))


if __name__ == "__main__":
    main()
