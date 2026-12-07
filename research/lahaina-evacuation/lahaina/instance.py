"""Build solver instances for the Lahaina road network of Lu et al. (arXiv 2603.29055v2) from
data/network.json (their roads, converted by tools/extract_network.py) and data/blocking_events.csv
(road blockings rebuilt from published reports).

Time: integer seconds after 11:00 HST on 8 Aug 2023; horizon H = 30600 s (19:30).

Timelines
  early  each event starts at its earliest supported time and ends at its latest supported reopening
         (more blocked); events marked "early only" are included.
  late   each event starts at its latest supported time and ends at its earliest supported reopening
         (less blocked); "early only" events are left out.
  paper  their network sequence: an edge is blocked while it is absent from the active network, except that a
         road present in PM Base is not blocked during the AM networks (AM networks cover a smaller area; their
         absence there is model scope, not a blockage).

Edge blocking: a road blocked over clock interval [b, r) cannot be started at any second t whose drive
[t, t + D] meets [b, r), i.e. start seconds [b - D, r - 1]; a blocking with no reopening is [b - D, H].
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
H = 30600
T0_CLOCK = 11 * 3600
MPH = 0.44704

ORIGIN_EXCLUDE_FLAG = "am_special_source"


def clock_to_s(hhmm: str) -> int:
    h, m = hhmm.strip().split(":")
    return int(h) * 3600 + int(m) * 60 - T0_CLOCK


def s_to_clock(s: int) -> str:
    c = T0_CLOCK + int(s)
    return "%02d:%02d:%02d" % (c // 3600, (c % 3600) // 60, c % 60)


def load_network():
    return json.loads((ROOT / "data" / "network.json").read_text())


def load_events():
    with open(ROOT / "data" / "blocking_events.csv", newline="") as f:
        return list(csv.DictReader(f))


def travel_ticks(edge, speed_factor=1.0):
    v = edge["speed_mph"] * MPH * speed_factor
    return max(1, math.ceil(edge["length_m"] / v))


class Net:
    """Union graph with integer ids."""

    def __init__(self, net=None):
        net = net or load_network()
        self.raw = net
        self.node_names = list(net["nodes"])
        self.nid = {n: i for i, n in enumerate(self.node_names)}
        self.edges = net["edges"]
        self.ename = [e["name"] for e in self.edges]
        self.eid = {n: j for j, n in enumerate(self.ename)}
        assert len(self.eid) == len(self.edges), "edge names must be unique"
        self.tail = [self.nid[e["tail"]] for e in self.edges]
        self.head = [self.nid[e["head"]] for e in self.edges]
        self.D = [travel_ticks(e) for e in self.edges]
        self.exit_edges = [j for j, e in enumerate(self.edges) if e["kind"] == "exit"]
        self.origin_edges = [j for j, e in enumerate(self.edges)
                             if e["kind"] == "source" and not e.get(ORIGIN_EXCLUDE_FLAG)]
        self.origins = {self.edges[j]["name"]: self.tail[j] for j in self.origin_edges}
        self.junction = [not (n.startswith("src:") or n.startswith("exit:")) for n in self.node_names]
        self.networks = net["networks"]


def timeline_events(events, timeline: str):
    """[(id, [edge names], b, r or None)] clock seconds for a source-based timeline ('early' or 'late')."""
    out = []
    for ev in events:
        used = ev["used"].strip()
        if used.startswith("no"):
            continue
        if timeline == "late" and used == "early only":
            continue
        if timeline == "early":
            b, r = ev["start_early"], ev["end_early_timeline"]
        else:
            b, r = ev["start_late"], ev["end_late_timeline"]
        if not b:
            continue
        names = [n.strip() for n in ev["edges"].split("|") if n.strip()]
        out.append((ev["id"], names, clock_to_s(b), clock_to_s(r) if r else None))
    return out


def events_to_clock(tev):
    out = {}
    for eid, names, b, r in tev:
        for name in names:
            out.setdefault(name, []).append((b, r, eid))
    return out


def event_intervals(events, timeline: str):
    """{edge name: [(b, r_or_None, id), ...]} clock seconds for a source-based timeline."""
    return events_to_clock(timeline_events(events, timeline))


def paper_intervals(net: Net):
    """{edge name: [(b, r), ...]} from their network sequence (see module doc)."""
    out = {}
    nets = net.networks
    for e in net.edges:
        pres = set(e["present_in"])
        blocked = []
        for k, nw in enumerate(nets):
            a = int(nw["start_s_after_1100"])
            b = int(nw["end_s_after_1100"]) if k < len(nets) - 1 else H + 1
            is_am = nw["name"].startswith("AM")
            if nw["name"] in pres:
                continue
            if is_am and "PM Base" in pres:
                continue
            blocked.append((a, b))
        # merge adjacent
        merged = []
        for a, b in blocked:
            if merged and merged[-1][1] >= a:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))
            else:
                merged.append((a, b))
        if merged:
            out[e["name"]] = [(a, (None if b > H else b), "paper") for a, b in merged]
    return out


def blocked_start_sets(net: Net, clock_iv, D=None):
    """Per edge: list of start-second intervals [b - D, r - 1] (or [b - D, H])."""
    D = D or net.D
    B = [[] for _ in net.edges]
    for name, ivs in clock_iv.items():
        j = net.eid[name]
        for b, r, _ in ivs:
            lo = b - D[j]
            hi = H if r is None else r - 1
            if hi >= max(lo, 0):
                B[j].append((max(lo, 0), hi))
    return B


def timeline_clock(net: Net, timeline: str, events=None):
    if timeline == "paper":
        return paper_intervals(net)
    return event_intervals(events if events is not None else load_events(), timeline)


def make_instance(net: Net, clock_iv, *, wait=False, D=None):
    """Instance for wfg.deadline_field.core (and the same data as a checker dict)."""
    from wfg.deadline_field.core import Instance
    D = list(D or net.D)
    B = blocked_start_sets(net, clock_iv, D)
    A = [[(0, H)] if j in set(net.exit_edges) else [] for j in range(len(net.edges))]
    waitable = [bool(wait and net.junction[v]) for v in range(len(net.node_names))]
    return Instance(H=H, n_nodes=len(net.node_names), tail=list(net.tail), head=list(net.head), D=D,
                    waitable=waitable, B=B, A=A)


def checker_dict(inst):
    return {
        "H": inst.H,
        "edges": [[inst.tail[j], inst.head[j], inst.D[j]] for j in range(len(inst.tail))],
        "waitable": [v for v in range(inst.n_nodes) if inst.waitable[v]],
        "forbidden": [list(p) for p in inst.forbidden],
        "B": {j: [list(p) for p in b] for j, b in enumerate(inst.B) if b},
        "W": {v: [list(p) for p in w] for v, w in enumerate(inst.W) if w},
        "A": {j: [list(p) for p in a] for j, a in enumerate(inst.A) if a},
        "IB": {}, "AN": {},
    }
