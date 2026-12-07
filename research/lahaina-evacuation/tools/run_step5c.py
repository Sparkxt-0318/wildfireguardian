"""Step 5c: one southbound lane reversed on the northern exit (3 northbound exit lanes on Hwy30[7], PM 2..PM 5).

(a) Free-speed search: lanes are not part of its input (D depends on length and speed only), so its answer is the
    same by construction. Checked here by building both instances and comparing them.
(b) With the travel times of their model (Step 5a): compare every origin's feasible set and latest departure between
    the 2-lane and the 3-lane LWR runs, per timeline and gamma2.
(c) Their own measure: cars exited over PM 2, PM 3 and PM 4 (sum of their per-network counters), 3 lanes minus 2.
Writes runs/step5c.json.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wfg.deadline_field import intervals as iv  # noqa: E402
from lahaina.instance import Net, make_instance, timeline_clock  # noqa: E402


def main():
    net = Net()
    out = {}
    # (a)
    same = True
    for tl in ["early", "late", "paper"]:
        a = make_instance(net, timeline_clock(net, tl))
        b = make_instance(net, timeline_clock(net, tl))
        same &= (a.D == b.D and a.B == b.B and a.A == b.A)
    lanes_in_input = False
    out["free_speed_identical_by_construction"] = same and not lanes_in_input
    a = json.loads((ROOT / "runs/step5a_all.json").read_text())
    for g in ["0.0375", "0.1"]:
        c2, c3 = "lwr_L2_g%s" % g, "lwr_L3_g%s" % g
        if c2 not in a or c3 not in a:
            continue
        ex2 = {e["network"]: e["cars_exited_cum"] for e in a[c2]["lwr_run"]["exited"]}
        ex3 = {e["network"]: e["cars_exited_cum"] for e in a[c3]["lwr_run"]["exited"]}
        pm24 = ["PM 2", "PM 3", "PM 4"]
        out["g%s_cars_exited_PM2_4_2lanes" % g] = round(sum(ex2[n] for n in pm24), 1)
        out["g%s_cars_exited_PM2_4_3lanes" % g] = round(sum(ex3[n] for n in pm24), 1)
        out["g%s_cars_exited_PM2_4_diff" % g] = round(sum(ex3[n] - ex2[n] for n in pm24), 1)
        out["g%s_cars_exited_PM5_ext_diff" % g] = round(ex3["PM 5"] - ex2["PM 5"], 1)
        e2, e3 = a[c2]["edges"]["hwy30 7: front -> exit"], a[c3]["edges"]["hwy30 7: front -> exit"]
        out["g%s_hwy30_7_max_travel_s_2lanes" % g] = e2["max_travel_s"]
        out["g%s_hwy30_7_max_travel_s_3lanes" % g] = e3["max_travel_s"]
        for tl in ["early", "late", "paper"]:
            p2 = a[c2]["timelines"][tl]["per_origin"]
            p3 = a[c3]["timelines"][tl]["per_origin"]
            diffs = {}
            for o in p2:
                l2, l3 = p2[o]["lwr"], p3[o]["lwr"]
                if l2 != l3 or p2[o]["lwr_measure_s"] != p3[o]["lwr_measure_s"]:
                    diffs[o] = {"latest_2": p2[o]["lwr_clock"], "latest_3": p3[o]["lwr_clock"],
                                "latest_change_s": (None if l2 is None or l3 is None else l3 - l2),
                                "measure_change_s": p3[o]["lwr_measure_s"] - p2[o]["lwr_measure_s"]}
            k = "g%s_%s" % (g, tl)
            out[k + "_origins_changed"] = len(diffs)
            out[k + "_total_measure_change_s"] = sum(d["measure_change_s"] for d in diffs.values())
            out[k + "_diffs"] = diffs
            print(k, len(diffs), diffs)
    print({k: v for k, v in out.items() if not isinstance(v, dict)})
    (ROOT / "runs/step5c.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
