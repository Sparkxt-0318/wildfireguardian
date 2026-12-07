"""Step 5b: screening. Run the backward search on many blocking scenarios derived from the early timeline and
count how many scenarios change the answer for at least one origin (those would need the slow traffic model);
the rest leave every origin's feasible departure set unchanged.

Families (free-speed travel times, no waiting):
  F1 one event shifted: every event, start (and reopening if any) moved by -60..+60 min in 5-min steps
  F2 one extra road blocked: every physical road segment of the network (both directions, sources and exits
     included), blocked from a clock time on, times 11:00..19:15 every 15 min, never reopened
  F3 all events jittered: every event's start and reopening moved independently, uniform in [-30, +30] min
Decision per scenario: "unchanged" (every origin's feasible set identical to the base), "changed"; also
"latest moved >= 60 s" (some origin's latest departure moves by at least a minute, or the set becomes empty).
Writes runs/step5b.json.
"""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wfg.deadline_field import core  # noqa: E402
from lahaina.instance import H, Net, load_events, make_instance, timeline_events, events_to_clock  # noqa: E402


def solve(net, tev):
    fld = core.backward(make_instance(net, events_to_clock(tev)))
    return {n: core.issue_set(fld, o) for n, o in net.origins.items()}


def classify(base, new):
    changed = any(base[n] != new[n] for n in base)
    big = False
    for n in base:
        lb = base[n][-1][1] if base[n] else None
        ln = new[n][-1][1] if new[n] else None
        if (lb is None) != (ln is None) or (lb is not None and abs(lb - ln) >= 60):
            big = True
    return changed, big


def clampev(eid, names, b, r):
    b = max(0, min(H, b))
    if r is not None:
        r = max(0, min(H + 1, r))
        if r <= b:
            return None
    return (eid, names, b, r)


def main(seed=7, n_jitter=5000):
    rng = random.Random(seed)
    net = Net()
    tev = timeline_events(load_events(), "early")
    base = solve(net, tev)
    fams = {}

    def run_family(name, scenarios):
        t = time.perf_counter()
        n = ch = big = 0
        for sc in scenarios:
            c, b = classify(base, solve(net, sc))
            n += 1
            ch += c
            big += b
        dt = time.perf_counter() - t
        fams[name] = {"scenarios": n, "changed": ch, "latest_moved_ge_60s": big, "unchanged": n - ch,
                      "wall_s": dt, "per_minute": n / dt * 60}
        print(name, fams[name])

    def f1():
        for k, (eid, names, b, r) in enumerate(tev):
            for dm in range(-60, 65, 5):
                if dm == 0:
                    continue
                d = dm * 60
                ev = clampev(eid, names, b + d, None if r is None else r + d)
                yield [e for i, e in enumerate(tev) if i != k] + ([ev] if ev else [])

    # physical road segments: unordered node pairs
    segs = {}
    for j, e in enumerate(net.edges):
        key = tuple(sorted((net.tail[j], net.head[j])))
        segs.setdefault(key, []).append(e["name"])

    def f2():
        for key, names in segs.items():
            for b in range(0, H - 900 + 1, 900):
                yield tev + [("X", names, b, None)]

    def f3():
        for _ in range(n_jitter):
            sc = []
            for eid, names, b, r in tev:
                d1 = rng.randint(-1800, 1800)
                d2 = rng.randint(-1800, 1800)
                ev = clampev(eid, names, b + d1 if b > 0 else b, None if r is None else r + d2)
                if ev:
                    sc.append(ev)
            yield sc

    run_family("F1_one_event_shifted", f1())
    run_family("F2_one_extra_road_blocked", f2())
    run_family("F3_all_events_jittered", f3())
    fams["n_segments"] = len(segs)
    (ROOT / "runs" / "step5b.json").write_text(json.dumps(fams, indent=1))


if __name__ == "__main__":
    main()
