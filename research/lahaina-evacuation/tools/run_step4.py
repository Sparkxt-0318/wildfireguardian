"""Step 4: which blocked road matters most.

For each blocking event (a road or road group from data/blocking_events.csv), one at a time:
  * kept open longer: its start moved later by 10, 30, 60 minutes (an event that ends before the new start
    disappears);
  * for events blocked from the start of the horizon with a stated reopening (gates, south exits): reopened
    10, 30, 60 minutes earlier (reported separately);
  * reverse: its start moved 30 minutes earlier (clipped at 11:00).
Measure: total feasible departure time over all origins (sum of the measures of the feasible departure sets),
gained or lost against the timeline, and the number of origins whose set changes.
Main variant (no waiting), early and late timelines. Writes runs/step4.json and runs/step4_ranking.csv.
"""
from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wfg.deadline_field import core, intervals as iv  # noqa: E402
from lahaina.instance import (H, Net, load_events, make_instance, timeline_events, events_to_clock,  # noqa: E402
                              s_to_clock)

DELTAS = [600, 1800, 3600]


def feas(net, tev):
    inst = make_instance(net, events_to_clock(tev))
    fld = core.backward(inst)
    return {n: core.issue_set(fld, o) for n, o in net.origins.items()}


def compare(base, new):
    gain = 0
    n_gain = n_loss = 0
    dL = 0
    for n in base:
        d = iv.measure(new[n]) - iv.measure(base[n])
        gain += d
        n_gain += d > 0
        n_loss += d < 0
        Lb = base[n][-1][1] if base[n] else None
        Ln = new[n][-1][1] if new[n] else None
        if Lb is not None and Ln is not None:
            dL += Ln - Lb
    return {"total_s": gain, "origins_gain": n_gain, "origins_lose": n_loss, "sum_latest_change_s": dL}


def shifted(tev, k, b=None, r="keep"):
    out = []
    for i, (eid, names, b0, r0) in enumerate(tev):
        if i == k:
            nb = b0 if b is None else b
            nr = r0 if r == "keep" else r
            if nr is not None and nb >= nr:
                continue  # event disappears
            out.append((eid, names, nb, nr))
        else:
            out.append((eid, names, b0, r0))
    return out


def main():
    net = Net()
    events = load_events()
    meta = {e["id"]: e for e in events}
    res = {}
    rows = []
    n_solves = 0
    t0 = time.perf_counter()
    for tl in ["early", "late"]:
        tev = timeline_events(events, tl)
        base = feas(net, tev)
        n_solves += 1
        res[tl] = {"base_total_s": sum(iv.measure(s) for s in base.values()), "events": {}}
        for k, (eid, names, b, r) in enumerate(tev):
            ent = {"road": meta[eid]["road"], "start_s": b, "end_s": r,
                   "start_clock": s_to_clock(b), "end_clock": s_to_clock(r) if r is not None else None,
                   "open_longer": {}, "reopen_earlier": {}}
            for d in DELTAS:
                ent["open_longer"][d] = compare(base, feas(net, shifted(tev, k, b=b + d)))
                n_solves += 1
                if b <= 0 and r is not None:
                    ent["reopen_earlier"][d] = compare(base, feas(net, shifted(tev, k, r=max(0, r - d))))
                    n_solves += 1
            ent["block_earlier_30"] = compare(base, feas(net, shifted(tev, k, b=max(0, b - 1800))))
            n_solves += 1
            res[tl]["events"][eid] = ent
            rows.append({"timeline": tl, "event": eid, "road": meta[eid]["road"],
                         "blocked_from": s_to_clock(b)[:5], "until": s_to_clock(r)[:5] if r is not None else "",
                         **{"open+%d_min" % (d // 60): round(ent["open_longer"][d]["total_s"] / 60, 2) for d in DELTAS},
                         **{"open+%d_origins" % (d // 60): ent["open_longer"][d]["origins_gain"] for d in DELTAS},
                         **{"reopen-%d_min" % (d // 60): (round(ent["reopen_earlier"][d]["total_s"] / 60, 2)
                                                          if d in ent["reopen_earlier"] else "") for d in DELTAS},
                         **{"reopen-%d_origins" % (d // 60): (ent["reopen_earlier"][d]["origins_gain"]
                                                              if d in ent["reopen_earlier"] else "") for d in DELTAS},
                         "block-30_min": round(ent["block_earlier_30"]["total_s"] / 60, 2),
                         "block-30_origins": ent["block_earlier_30"]["origins_lose"]})
    wall = time.perf_counter() - t0
    res["n_solves"] = n_solves
    res["wall_s"] = wall
    (ROOT / "runs" / "step4.json").write_text(json.dumps(res, indent=1))
    with open(ROOT / "runs" / "step4_ranking.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print("solves", n_solves, "wall %.2fs" % wall)
    for tl in ["early", "late"]:
        print("==", tl, "base total departure time %.1f h" % (res[tl]["base_total_s"] / 3600))
        evs = res[tl]["events"]
        rank = sorted(evs, key=lambda e: -evs[e]["open_longer"][1800]["total_s"])
        for e in rank:
            x = evs[e]
            print("%-4s %-60s %s  +10:%6.1f(%2d) +30:%6.1f(%2d) +60:%6.1f(%2d) | reopen-30:%s | block-30:%7.1f(%2d)" % (
                e, x["road"][:60], x["start_clock"][:5],
                *[v for d in DELTAS for v in (x["open_longer"][d]["total_s"] / 60, x["open_longer"][d]["origins_gain"])],
                ("%6.1f(%2d)" % (x["reopen_earlier"][1800]["total_s"] / 60, x["reopen_earlier"][1800]["origins_gain"])
                 if x["reopen_earlier"] else "    -    "),
                x["block_earlier_30"]["total_s"] / 60, x["block_earlier_30"]["origins_lose"]))


if __name__ == "__main__":
    main()
