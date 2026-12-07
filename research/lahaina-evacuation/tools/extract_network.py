"""Step 1: convert the Lahaina network of Lu, Tan, Xue, Koniges, Bertozzi (arXiv 2603.29055v2; code
github.com/alexxue99/Traffic-Simulation, third_party/Traffic-Simulation, unchanged) into one directed graph.

Their code builds eight networks that follow each other in time (AM Base, AM 2, AM 3, PM Base, PM 2..PM 5). Every
network is a deep copy of one of two master networks (AM, PM) with roads removed. This script imports their setup
functions unchanged, takes the union of the roads of all eight networks, and places every road between two
geographic junctions. PM junctions are the node set; every AM junction is identified with the PM junction that
shares the most road names with it (printed below and recorded in data/network.json). Source roads get a new tail
node "src:<road>", exit roads a new head node "exit:<road>".

Output: data/network.json
"""
import json
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TS = os.path.join(ROOT, "third_party", "Traffic-Simulation")
sys.path.insert(0, TS)
os.chdir(TS)

from am_networks_setup import setup_am_networks  # noqa: E402
from pm_networks_setup import setup_pm_networks  # noqa: E402

GAMMA = 0.0375
NAMES = ["AM Base", "AM 2", "AM 3", "PM Base", "PM 2", "PM 3", "PM 4", "PM 5"]
# simulated steps per network in their phase-2..4 scripts (phase4_experiment.py `nts`), dt = 0.1 s
NTS = [87000, 33600, 20400, 18600, 37800, 4200, 6600, 13800]
MI = 1609.344

am = setup_am_networks(GAMMA)
pm = setup_pm_networks(GAMMA, GAMMA)
nets = list(am) + list(pm)

# --- PM junction topology: union over the five PM networks (k3 is dropped from PM 2..5 by their code) ----------
pm_j = {}
for n in pm:
    for j in n.junctions:
        d = pm_j.setdefault(j.name, {"in": [], "out": []})
        for r in j.roads_in:
            if r.name not in d["in"]:
                d["in"].append(r.name)
        for r in j.roads_out:
            if r.name not in d["out"]:
                d["out"].append(r.name)
# k3 (bypass -> keawe) exists only in PM Base; it is in pm[0]
# --- AM junctions: map to PM junction sharing most road names ---------------------------------------------------
am_map = {}
for n in am:
    for j in n.junctions:
        names_in = {r.name for r in j.roads_in}
        names_out = {r.name for r in j.roads_out}
        best, score = None, -1
        for pn, d in pm_j.items():
            s = len(names_in & set(d["in"])) + len(names_out & set(d["out"]))
            if s > score:
                best, score = pn, s
        prev = am_map.get(j.name)
        if prev and prev[0] != best:
            raise SystemExit("AM junction %s maps to two PM junctions" % j.name)
        am_map[j.name] = (best, score)

# --- roads: attributes, presence per network, endpoints ----------------------------------------------------------
roads = {}
for k, n in enumerate(nets):
    for r in n.roads:
        e = roads.setdefault(r.name, {
            "name": r.name,
            "length_mi": float(r.length),
            "speed_mph": round(float(r.free_flow_speed) * 3600, 6),
            "lanes": int(r.lanes),
            "cap_veh_per_h_per_lane": round(float(r.cap) * 3600, 6),
            "is_exit_road": bool(r.is_exit_road),
            "present_in": [],
            "tail": None, "head": None,
        })
        if NAMES[k] not in e["present_in"]:
            e["present_in"].append(NAMES[k])
        if r.is_exit_road:
            e["is_exit_road"] = True
        for j in n.junctions:
            jn = am_map[j.name][0] if k < 3 else j.name
            if any(x.name == r.name for x in j.roads_out):
                if e["tail"] not in (None, jn):
                    raise SystemExit("road %s has two tails: %s %s" % (r.name, e["tail"], jn))
                e["tail"] = jn
            if any(x.name == r.name for x in j.roads_in):
                if e["head"] not in (None, jn):
                    raise SystemExit("road %s has two heads: %s %s" % (r.name, e["head"], jn))
                e["head"] = jn

for e in roads.values():
    if e["tail"] is None:
        e["tail"] = "src:" + e["name"]
        e["kind"] = "source"
    if e["head"] is None:
        e["head"] = "exit:" + e["name"]
        e["kind"] = "exit"
    e.setdefault("kind", "road")
    e["length_m"] = round(e["length_mi"] * MI, 3)

# AM-only special sources stand for the part of town south of Lahainaluna Rd, which the PM networks model as
# roads; they are kept in the file but flagged, and not used as origins (see NETWORK.md, choice C2).
AM_SPECIAL = {"hwy30 source -> lahainaluna", "front source -> lahainaluna", "wainee source -> lahainaluna"}
for e in roads.values():
    e["am_special_source"] = e["name"] in AM_SPECIAL

nodes = sorted({e["tail"] for e in roads.values()} | {e["head"] for e in roads.values()})
out = {
    "source": "third_party/Traffic-Simulation (commit in third_party/README.md), gamma=%.4f, gamma2=%.4f" % (GAMMA, GAMMA),
    "networks": [{"name": NAMES[k], "steps": NTS[k], "dt_s": 0.1, "start_s_after_1100": sum(NTS[:k]) / 10,
                  "end_s_after_1100": sum(NTS[:k + 1]) / 10, "n_roads": len(nets[k].roads),
                  "n_junctions": len(nets[k].junctions)} for k in range(8)],
    "am_junction_to_pm_junction": {a: b for a, (b, s) in sorted(am_map.items())},
    "nodes": nodes,
    "edges": sorted(roads.values(), key=lambda e: e["name"]),
}
os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
with open(os.path.join(ROOT, "data", "network.json"), "w") as f:
    json.dump(out, f, indent=1)
print("nodes", len(nodes), "edges", len(roads))
print("kinds", Counter(e["kind"] for e in roads.values()))
print("am->pm", {a: b for a, (b, s) in sorted(am_map.items())})
for k in range(8):
    print(NAMES[k], "roads", len(nets[k].roads), "junctions", len(nets[k].junctions))
