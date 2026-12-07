"""E-a core: order-by time = leave-by time minus a stated departure delay, and where documented order times fall
relative to it (PROTOCOL.md). Pure functions; no file writes. The RLF tree is only read.

Times are integer seconds after the fire's t0 (RLF convention) unless a name ends in _utc.
"""
from __future__ import annotations

import csv
import math
import os
import random
import sys
from datetime import datetime, timedelta, timezone

RLF = os.environ.get("WFG_RLF", "/Users/jp/Desktop/wfg-road-lost-first")
A4_ORDERS = os.environ.get("WFG_A4_ORDERS", "/Users/jp/Desktop/wfg-software-max/work/A4/order_times.csv")

# PROTOCOL section 5: the departure-delay sweep (minutes), fixed before any result. Assumptions, not observations.
DELAY_SWEEP_MIN = [0, 30, 60, 90, 120, 180]
PASS_DELAY_MIN = 60          # PROTOCOL section 7: pass mark is evaluated at this delay
PASS_SHARE = 0.25            # ... for at least this share of communities
STAGE_IMMEDIATE_H = 5        # baseline B2: roadlayer 'immediate' stage, order at A - 5 h
BOOT_N = 10000
BOOT_SEED = 20261208
TEST_FIRES = ["camp_2018", "palisades_2025", "eaton_2025"]

# PROTOCOL section 4: matching of documented orders to communities. Keyed by (fire, zone_or_place text in A4's
# table). Values: ("place", census_place, side) with side in {None, "east_of_lake", "west_of_lake"};
# ("fire_level", None, None): the fire's first documented order, a lower bound on every community's order time;
# ("unmatched", reason, None).
MATCH_RULES = {
    ("Camp 2018", "Pulga"): ("place", "Pulga CDP", None),
    ("Camp 2018", "East of Pentz Rd zones 3 8 14 and north of Hwy 70"):
        ("unmatched", "zone numbers and road-bounded area; no zone geometry on disk", None),
    ("Camp 2018", "All of Paradise"): ("place", "Paradise town", None),
    ("Camp 2018", "Paradise zones 3 2 7 8 13 14 Morgan Ridge Lower Pentz"):
        ("unmatched", "zone numbers; no zone geometry on disk", None),
    ("Camp 2018", "Steiffer Rd to town limits zones 2 1 4 5 12 11"):
        ("unmatched", "zone numbers; no zone geometry on disk", None),
    ("Camp 2018", "Paradise (first order east side)"):
        ("unmatched", "secondary summary, source not opened directly (A4 note)", None),
    ("Palisades 2025", "Merrimac Rd west to Canyon Blvd south to PCH"): ("fire_level", None, None),
    ("Palisades 2025", "entire Palisades area"):
        ("unmatched", "request, and 'Palisades area' is not a Census place; superseded by the fire-level bound", None),
    ("Palisades 2025", "first order (fire-level)"):
        ("sensitivity", "secondary source (Jiang 2026 Table A1); 12:00 vs agency 12:07; reported as sensitivity", None),
    ("Eaton 2025", "first order (fire-level)"): ("fire_level", None, None),
    ("Eaton 2025", "East Altadena (east of Lake Ave)"): ("place", "Altadena CDP", "east_of_lake"),
    ("Eaton 2025", "West Altadena (west of Lake Ave)"): ("place", "Altadena CDP", "west_of_lake"),
}
FIRE_KEY = {"Camp 2018": "camp_2018", "Palisades 2025": "palisades_2025", "Eaton 2025": "eaton_2025"}
LAKE_AVE_NAME = "North Lake Avenue"


# ---------------------------------------------------------------- time helpers
def parse_utc(s):
    s = s.strip().replace("Z", "+00:00")
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def parse_a4_utc(s):
    """A4 writes '2018-11-08 14:55Z'."""
    return datetime.strptime(s.strip(), "%Y-%m-%d %H:%MZ").replace(tzinfo=timezone.utc)


def secs_after(t0, t):
    return int(round((t - t0).total_seconds()))


def to_utc(t0, s):
    return t0 + timedelta(seconds=s)


# ---------------------------------------------------------------- the order-by rule
def order_by(L_s, delay_min):
    """Order-by second = leave-by second minus the departure delay. People told at the order-by time who leave
    delay_min later still leave at the leave-by time."""
    if L_s is None:
        return None
    return L_s - int(round(delay_min * 60))


def order_by_interval(L_E, L_U, delay_min):
    """Order-by as a time interval over the E/U bounds: [L_E - d, L_U - d]. L_E <= L_U (RLF: L only grows when any
    blocking time grows)."""
    lo, hi = order_by(L_E, delay_min), order_by(L_U, delay_min)
    if lo > hi:
        raise ValueError("L_E > L_U: %s > %s" % (L_E, L_U))
    return lo, hi


def delay_term_exceeds_width(L_E, L_U, delay_min):
    """Pass-mark unit: does the delay term move order-by by more than the E/U width (L_U - L_E)?"""
    return delay_min * 60 > (L_U - L_E)


def classify(T, lo, hi):
    """Where a documented order second T falls relative to the order-by interval [lo, hi]."""
    if T > hi:
        return "after"     # documented order later than the whole order-by interval
    if T < lo:
        return "before"    # documented order earlier than the whole interval
    return "inside"


def classify_bound(T_bound, lo, hi):
    """T_bound is a lower bound on the community's order time (fire-level first order or a request)."""
    if T_bound > hi:
        return "after"     # the real order was at or after T_bound, so after the whole interval
    return "undetermined"


def flip_delay_min(T, L):
    """Delay (minutes) at which order-by(L, d) equals T: d* = (L - T)/60. For d > d*, order-by is before T."""
    return (L - T) / 60.0


# ---------------------------------------------------------------- matching (PROTOCOL section 4)
def nearest_northing_x(lake_nodes, y):
    """x of the Lake Avenue graph node whose northing is nearest to y (ties: smaller x)."""
    best = min(lake_nodes, key=lambda p: (abs(p[1] - y), p[0]))
    return best[0]


def match_community(rule, comm, lake_nodes=None):
    """rule = MATCH_RULES value; comm has 'place', 'x', 'y'. True if the order applies to the community."""
    kind, place, side = rule
    if kind == "fire_level":
        return True
    if kind != "place":
        return False
    if comm["place"] != place:
        return False
    if side is None:
        return True
    xl = nearest_northing_x(lake_nodes, comm["y"])
    if side == "east_of_lake":
        return comm["x"] > xl
    if side == "west_of_lake":
        return comm["x"] < xl
    raise ValueError(side)


def order_kind(row):
    """'bound' for requests (the order came at or after the request), else 'order'."""
    return "bound" if "request" in row["order_type"].lower() else "order"


def load_orders(path=A4_ORDERS):
    out = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            fire = FIRE_KEY.get(r["fire"])
            key = (r["fire"], r["zone_or_place"])
            if fire is None:
                out.append({"row": r, "fire": None, "rule": ("out_of_scope",
                            "fire not in the test set (PROTOCOL section 2)", None), "T_utc": None})
                continue
            rule = MATCH_RULES.get(key)
            if rule is None:
                rule = ("unmatched", "no rule written in PROTOCOL section 4", None)
            out.append({"row": r, "fire": fire, "rule": rule,
                        "T_utc": parse_a4_utc(r["utc"]) if r["utc"].strip() else None})
    return out


# ---------------------------------------------------------------- pass mark and bootstrap
def share_exceeding(comms, delay_min):
    n = len(comms)
    k = sum(1 for c in comms if delay_term_exceeds_width(c["L_E"], c["L_U"], delay_min))
    return k, n, (k / n if n else float("nan"))


def boot_by_fire(comms, delay_min, n=BOOT_N, seed=BOOT_SEED):
    """Fire-cluster bootstrap of the pooled share: resample fires with replacement, pool their communities."""
    by = {}
    for c in comms:
        by.setdefault(c["fire"], []).append(c)
    fires = sorted(by)
    per = {f: (sum(1 for c in by[f] if delay_term_exceeds_width(c["L_E"], c["L_U"], delay_min)), len(by[f]))
           for f in fires}
    rng = random.Random(seed)
    vals = []
    for _ in range(n):
        k = m = 0
        for _ in fires:
            f = fires[rng.randrange(len(fires))]
            k += per[f][0]
            m += per[f][1]
        vals.append(k / m if m else float("nan"))
    vals.sort()
    return {"lo95": vals[int(0.025 * n)], "hi95": vals[int(math.ceil(0.975 * n)) - 1], "n_draws": n, "seed": seed,
            "fires": fires}


def pass_mark(share):
    return share >= PASS_SHARE


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return None
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


# ---------------------------------------------------------------- RLF access (read only)
def rlf_paths():
    for p in (RLF, os.path.join(RLF, "vendor")):
        if p not in sys.path:
            sys.path.insert(0, p)


def load_rlf_communities(fire, path=None):
    """Rows of RLF results/communities.csv for one fire, with x, y (fire's metric CRS) from inputs/communities.csv.
    L_E, L_U: leave-by seconds at 40 km/h; a community lost at the start in a run gets L = 0 (t0) and a flag."""
    import json
    rlf_paths()
    from wfgrl.common import transformer
    path = path or os.path.join(RLF, "results/communities.csv")
    fj = json.load(open(os.path.join(RLF, "fires", fire, "inputs/fire.json")))
    fwd = transformer(4326, int(fj["metric_epsg"]))
    ll = {r["comm_id"]: r for r in csv.DictReader(open(os.path.join(RLF, "fires", fire, "inputs/communities.csv")))}
    out = []
    for r in csv.DictReader(open(path)):
        if r["fire"] != fire:
            continue
        x, y = fwd.transform(float(ll[r["comm_id"]]["lon"]), float(ll[r["comm_id"]]["lat"]))

        def L(side):
            lost = r["lost_at_start_%s40" % side] == "1" or r["L_s_%s40" % side] == ""
            return (0 if lost else int(r["L_s_%s40" % side])), lost

        LE, lostE = L("E")
        LU, lostU = L("U")
        A_E = int(r["A_s_E40"]) if r["A_s_E40"] != "" else None
        A_U = int(r["A_s_U40"]) if r["A_s_U40"] != "" else None
        out.append({"fire": fire, "comm_id": r["comm_id"], "place": r["place"], "pop": int(r["pop"] or 0),
                    "entry_node": int(r["entry_node"]), "x": x, "y": y, "L_E": LE, "L_U": LU,
                    "lost_E": lostE, "lost_U": lostU, "A_E": A_E, "A_U": A_U})
    return out, parse_utc(fj["t0_utc"])


def lake_nodes_of(fire):
    import gzip
    import json
    g = json.loads(gzip.decompress(open(os.path.join(RLF, "scratch", fire, "graph.json.gz"), "rb").read()))
    idx = {n["id"]: n for n in g["nodes"]}
    pts = set()
    for e in g["edges"]:
        if (e.get("name") or "") == LAKE_AVE_NAME:
            for k in ("u", "v"):
                pts.add((idx[e[k]]["x"], idx[e[k]]["y"]))
    return sorted(pts)


def recompute_leave_by(fire, nodes, sides=("E", "U"), speed=40):
    """Leave-by seconds per entry node, recomputed with the vendored backward search exactly as RLF wfgrl.pipeline.solve
    builds it, without writing anything (run_one with write_certs=False)."""
    import json
    rlf_paths()
    from wfgrl.pipeline import _ctx, bounds
    from wfgrl.solve import Road, out_nodes_of, run_one
    fj, perim, fwd, g = _ctx(fire)
    H = int(json.load(open(os.path.join(RLF, "fires", fire, "out/timing.json")))["H_s"])
    out = out_nodes_of(g, perim)
    cb = bounds(fire)
    res = {}
    origins = [("n%d" % o, o) for o in sorted(set(nodes))]
    for side in sides:
        close_s = {c: int(r[side + "_s"]) for c, r in cb.items()}
        road = Road(g, speed, out)
        r, _, _, _ = run_one(fire, road, close_s, H, origins, side + str(speed), None, write_certs=False)
        res[side] = {o: r["n%d" % o]["L"] for _, o in origins}
    return res
