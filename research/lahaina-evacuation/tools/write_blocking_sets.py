"""Write the blocking sets as time intervals, per edge and timeline: data/blocking_sets.csv.
Columns: timeline, edge, events, blocked clock interval(s) [from, until) HST, start-second set given to the solver
(seconds after 11:00, closed intervals), free-speed travel time D (s)."""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lahaina.instance import H, Net, timeline_clock, blocked_start_sets, s_to_clock  # noqa: E402

net = Net()
rows = []
for tl in ["early", "late", "paper"]:
    clock = timeline_clock(net, tl)
    B = blocked_start_sets(net, clock)
    for name in sorted(clock, key=lambda n: net.eid[n]):
        j = net.eid[name]
        rows.append({"timeline": tl, "edge": name, "events": "|".join(sorted({e for _, _, e in clock[name]})),
                     "blocked_clock": "; ".join("[%s, %s)" % (s_to_clock(b)[:5], "19:30 (end)" if r is None else s_to_clock(r)[:5])
                                                for b, r, _ in sorted(clock[name], key=lambda x: x[0])),
                     "start_seconds_blocked": "; ".join("[%d, %d]" % p for p in sorted(B[j])),
                     "D_free_s": net.D[j]})
with open(ROOT / "data" / "blocking_sets.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
for tl in ["early", "late", "paper"]:
    print(tl, sum(1 for r in rows if r["timeline"] == tl), "edges")
