"""F-a core: spread forecasts scored by the leave-by error they cause (PROTOCOL.md).

Read only on the road-lost-first (RLF) tree: graphs, inputs, cell bounds and the vendored deadline field are imported
from /Users/jp/Desktop/wfg-road-lost-first (git 830a119). Nothing here writes outside the caller's output folder.

Pieces
  ObsArchive / Snapshot   observed fire records (VIIRS detections, timed perimeters) and the leakage guard
  forecasts               persistence, fixed dilation buffer (kcf-margin 3.8 km / 5.0 km), 10% wind rule
  leave_by                one backward pass of the vendored field for a blocking dict (as RLF wfgrl.solve.run_one,
                          without certificates and without writing)
  score_pairs / pass mark unsafe share, minutes lost, C-b per-fire score, fire-cluster bootstrap
"""
from __future__ import annotations

import gzip
import json
import math
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

RLF = Path(os.environ.get("FA_RLF_ROOT", "/Users/jp/Desktop/wfg-road-lost-first"))
for p in (str(RLF), str(RLF / "vendor")):
    if p not in sys.path:
        sys.path.insert(0, p)

from wfgrl.common import Lattice, parse_utc, read_csv, transformer  # noqa: E402
from wfgrl.solve import Road, out_nodes_of  # noqa: E402
from wfg_roadlayer import engine  # noqa: E402
from wfg_roadlayer.vendor.deadline_field import core  # noqa: E402
from wfg_roadlayer.vendor.deadline_field import intervals as iv  # noqa: E402

FIRES = ["camp_2018", "creek_2020", "palisades_2025", "eaton_2025"]
SPEED_KMH = 40
ISSUE_STEP_S = 3 * 3600
ISSUE_OFFSET_S = 15 * 60          # first issue = first detection + 15 min (PROTOCOL 3)
LEAD_S = 12 * 3600                # forecast lead and scoring window W (PROTOCOL 3, 5)
BUF_NEAR_M, BUF_FAR_M = 3800.0, 5000.0   # kcf-margin RESULTS.md: 3.8 km for 5 h, 5.0 km for 8 h
BUF_FAR_DELAY_S = 5 * 3600
WIND_FRAC = 0.10                  # Cruz and Alexander 2019, 10% wind speed rule (forward rate of spread)
WIND_FLOOR = 0.10                 # flank/back rate = 10% of the head rate (stated choice, PROTOCOL 4)
WIND_PAST_H = 3                   # wind = mean of the ERA5 hours in [tau - 3 h, tau)
BOOT_N, BOOT_SEED = 10000, 20261208


class LeakageError(RuntimeError):
    pass


# ----------------------------------------------------------------------------------------------- observations
@dataclass
class Record:
    t: float                 # seconds after t0 (observation time: acquisition, or perimeter t_upper)
    kind: str                # "viirs_detection" | perimeter kind
    rid: str
    cells: np.ndarray        # lattice cell ids the record marks burned


@dataclass
class Snapshot:
    """What a forecast issued at tau may see. Built only by ObsArchive.before; check() re-verifies."""
    tau: float
    records: list
    wind: list = field(default_factory=list)   # [(t_s, speed_kmh, dir_from_deg)], all t < tau

    def check(self):
        for r in self.records:
            if not r.t < self.tau:
                raise LeakageError("record %s at %.0f s is not before issue time %.0f s" % (r.rid, r.t, self.tau))
        for w in self.wind:
            if not w[0] < self.tau:
                raise LeakageError("wind hour at %.0f s is not before issue time %.0f s" % (w[0], self.tau))
        return self

    def burned(self):
        """{cell: earliest observation second} over all visible records."""
        self.check()
        out = {}
        for r in self.records:
            for c in r.cells.tolist():
                if c not in out or r.t < out[c]:
                    out[c] = r.t
        return out


class ObsArchive:
    def __init__(self, records, wind=None):
        self.records = sorted(records, key=lambda r: r.t)
        self.wind = sorted(wind or [])

    def before(self, tau):
        snap = Snapshot(tau=float(tau), records=[r for r in self.records if r.t < tau],
                        wind=[w for w in self.wind if w[0] < tau])
        return snap.check()

    def first_time(self):
        return self.records[0].t if self.records else None


# ----------------------------------------------------------------------------------------------- fire loading
@dataclass
class Fire:
    name: str
    t0: object
    lat: Lattice
    road: Road
    H: int
    road_cells: np.ndarray
    road_xy: np.ndarray
    comms: list              # [{"comm_id", "node", "L_E", "L_U"}] filled later
    archive: ObsArchive
    bounds: dict             # cell -> (E_s, U_s) from RLF cell_bounds.csv


def lattice_cells_of_geom(lat, geom):
    import shapely
    from shapely.geometry import box
    minx, miny, maxx, maxy = geom.bounds
    c0, r0 = lat.col_row(minx, miny)
    c1, r1 = lat.col_row(maxx, maxy)
    c0, r0 = max(c0, 0), max(r0, 0)
    c1, r1 = min(c1, lat.W - 1), min(r1, lat.H - 1)
    if c1 < c0 or r1 < r0:
        return np.zeros(0, dtype=np.int64)
    ids, boxes = [], []
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            ids.append(r * lat.W + c)
            boxes.append(box(*lat.rect(r * lat.W + c)))
    shapely.prepare(geom)
    hit = shapely.intersects(geom, np.array(boxes, dtype=object))
    return np.array(ids, dtype=np.int64)[hit]


def load_fire(name, with_wind=True, cache=None):
    import shapely  # noqa: F401
    from shapely.geometry import shape
    from shapely.ops import transform as shp_transform, unary_union
    from shapely.validation import make_valid
    from wfgrl.tiger import final_perimeter
    from wfgrl.timing import road_cells as rlf_road_cells
    fd = RLF / "fires" / name
    fj, perim_ll = final_perimeter(name)
    t0 = parse_utc(fj["t0_utc"])
    fwd = transformer(4326, int(fj["metric_epsg"]))
    g = json.loads(gzip.decompress((RLF / "scratch" / name / "graph.json.gz").read_bytes()))
    gr = g["grid"]
    lat = Lattice(gr["x0"], gr["y0"], gr["width"], gr["height"], gr["resolution"])
    perim = shp_transform(fwd.transform, perim_ll)
    road = Road(g, SPEED_KMH, out_nodes_of(g, perim))
    timing = json.loads((fd / "out/timing.json").read_text())
    H = int(timing["H_s"])
    rc = np.array(rlf_road_cells(g, lat), dtype=np.int64)
    rxy = np.array([lat.centre(int(c)) for c in rc])
    recs = []
    t_final = parse_utc(fj["final_perimeter"]["time_utc"])
    for r in read_csv(fd / "inputs/detections.csv"):
        t = parse_utc(r["acq_utc"])
        if t < t0 or t > t_final:
            continue
        x, y = fwd.transform(float(r["lon"]), float(r["lat"]))
        try:
            c = lat.cell(x, y)
        except ValueError:
            continue
        recs.append(Record((t - t0).total_seconds(), "viirs_detection", r["det_id"], np.array([c], dtype=np.int64)))
    pc = fd / "inputs/perimeters.csv"
    if pc.exists():
        for r in read_csv(pc):
            if not r.get("t_upper_utc"):
                continue
            gj = json.loads((fd / "inputs/perimeters" / (r["perim_id"] + ".geojson")).read_text())
            feats = gj["features"] if gj.get("type") == "FeatureCollection" else [gj]
            geom = shp_transform(fwd.transform, unary_union([make_valid(shape(f["geometry"])) for f in feats
                                                             if f.get("geometry")]))
            t = (parse_utc(r["t_upper_utc"]) - t0).total_seconds()
            recs.append(Record(t, r["kind"], r["perim_id"], lattice_cells_of_geom(lat, geom)))
    wind = load_wind(name, t0, cache) if with_wind else []
    bounds = {int(r["cell"]): (int(r["E_s"]), int(r["U_s"])) for r in read_csv(fd / "out/cell_bounds.csv")}
    comms = []
    for r in read_csv(RLF / "results/communities.csv"):
        if r["fire"] == name:
            comms.append({"comm_id": r["comm_id"], "node": int(r["entry_node"]),
                          "rlf_L_U40": r["L_s_U40"], "rlf_L_E40": r["L_s_E40"]})
    if not comms:  # smoke fire outside the pooled table (lahaina_2023): reached blocks with an entry node
        for r in read_csv(fd / "out/communities_entry.csv"):
            if r["status"] == "reached" and r.get("number") == "ok" and r.get("node"):
                comms.append({"comm_id": r["comm_id"], "node": int(r["node"]), "rlf_L_U40": "", "rlf_L_E40": ""})
    return Fire(name, t0, lat, road, H, rc, rxy, comms, ObsArchive(recs, wind), bounds)


def load_wind(name, t0, cache=None):
    cache = Path(cache or "/Users/jp/Desktop/wfg-software-max/cache/F-a")
    p = cache / ("era5_%s.json" % name)
    if not p.exists():
        return []
    j = json.loads(p.read_text())
    from datetime import datetime, timezone
    out = []
    for t, s, d in zip(j["hourly"]["time"], j["hourly"]["wind_speed_10m"], j["hourly"]["wind_direction_10m"]):
        if s is None or d is None:
            continue
        tt = datetime.fromisoformat(t).replace(tzinfo=timezone.utc)
        out.append(((tt - t0).total_seconds(), float(s), float(d)))
    return out


# ----------------------------------------------------------------------------------------------- forecasts
# Each forecast: f(snapshot, road_cells, road_xy, lat) -> {cell: blocking second}. Observed-burned road cells are
# blocked at their observation time by every forecast (shared state); forecasts differ only in new blocking >= tau.

def _observed_block(snap, road_cells):
    burned = snap.burned()
    rset = set(road_cells.tolist())
    return {c: int(math.floor(t)) for c, t in burned.items() if c in rset}, burned


def fc_persistence(snap, road_cells, road_xy, lat):
    blk, _ = _observed_block(snap, road_cells)
    return blk


def _min_dist(road_xy, src_xy, chunk=2048):
    out = np.full(len(road_xy), np.inf)
    if len(src_xy) == 0:
        return out
    for i in range(0, len(road_xy), chunk):
        d = road_xy[i:i + chunk, None, :] - src_xy[None, :, :]
        out[i:i + chunk] = np.sqrt((d ** 2).sum(-1)).min(1)
    return out


def fc_buffer(snap, road_cells, road_xy, lat, near=BUF_NEAR_M, far=BUF_FAR_M, far_delay=BUF_FAR_DELAY_S):
    blk, burned = _observed_block(snap, road_cells)
    if not burned:
        return blk
    src = np.array([lat.centre(c) for c in burned])
    d = _min_dist(road_xy, src)
    tau = int(math.ceil(snap.tau))
    for c, dd in zip(road_cells.tolist(), d):
        if c in blk:
            continue
        if dd <= near:
            blk[c] = tau
        elif dd <= far:
            blk[c] = tau + far_delay
    return blk


def wind_at(snap):
    """Mean wind over the visible ERA5 hours in [tau - 3 h, tau): (speed km/h, direction FROM in degrees)."""
    ws = [w for w in snap.wind if w[0] >= snap.tau - WIND_PAST_H * 3600]
    if not ws:
        return None
    sp = np.mean([w[1] for w in ws])
    # vector mean of the direction the wind blows TOWARD
    to = np.radians([(w[2] + 180.0) % 360.0 for w in ws])
    u = np.mean([w[1] * math.sin(a) for w, a in zip(ws, to)])
    v = np.mean([w[1] * math.cos(a) for w, a in zip(ws, to)])
    d_from = (math.degrees(math.atan2(u, v)) + 180.0) % 360.0
    return float(sp), float(d_from)


def fc_wind(snap, road_cells, road_xy, lat, lead=LEAD_S, chunk=1024):
    blk, burned = _observed_block(snap, road_cells)
    w = wind_at(snap)
    if not burned or w is None:
        return blk
    speed_kmh, d_from = w
    head = WIND_FRAC * speed_kmh / 3.6           # m/s
    if head <= 0:
        return blk
    floor = WIND_FLOOR * head
    to = math.radians((d_from + 180.0) % 360.0)
    ux, uy = math.sin(to), math.cos(to)          # unit vector downwind (x east, y north)
    src = np.array([lat.centre(c) for c in burned])
    tau = int(math.ceil(snap.tau))
    mask = np.array([c not in blk for c in road_cells.tolist()])
    idx = np.nonzero(mask)[0]
    best = np.full(len(idx), np.inf)
    for i in range(0, len(idx), chunk):
        sub = road_xy[idx[i:i + chunk]]
        dx = sub[:, None, 0] - src[None, :, 0]
        dy = sub[:, None, 1] - src[None, :, 1]
        dist = np.sqrt(dx * dx + dy * dy)
        cosphi = np.where(dist > 0, (dx * ux + dy * uy) / np.maximum(dist, 1e-9), 1.0)
        rate = np.maximum(head * cosphi, floor)
        best[i:i + chunk] = (dist / rate).min(1)
    for k, tt in zip(idx.tolist(), best.tolist()):
        if tt <= lead:
            blk[int(road_cells[k])] = tau + int(math.ceil(tt))
    return blk


FORECASTS = {"persistence": fc_persistence, "buffer": fc_buffer, "wind10": fc_wind}


# ----------------------------------------------------------------------------------------------- leave-by
def leave_by(road, close_s, H, nodes):
    """Latest feasible departure second per origin node (None = no departure from t0 on), as wfgrl.solve.run_one
    computes L, with no certificate and no file written."""
    inst = engine.build_instance(road, close_s, H)
    acc = engine.accept(road, close_s, road.sink, H, 0)
    inst.A = [[] for _ in range(len(inst.tail))]
    for j in road.inc_by_node.get(road.sink, []):
        inst.A[j] = list(acc)
    inst.AN, inst.IB = {}, {}
    inst.A = [[(max(lo, 0), min(hi, inst.H)) for lo, hi in iv.normalize(a) if lo <= inst.H and hi >= 0] for a in inst.A]
    fld = core.backward(inst)
    out = {}
    for o in nodes:
        inst.IB = {o: engine.origin_closure(road, close_s, o, H)}
        S = core.issue_set(fld, o)
        if S and (len(S) != 1 or S[0][0] != 0):
            raise AssertionError("feasible set of node %s is not a prefix" % o)
        out[o] = S[-1][1] if S else None
    return out


def reference_close(fire, side):
    k = 0 if side == "E" else 1
    return {c: b[k] for c, b in fire.bounds.items()}


# ----------------------------------------------------------------------------------------------- scoring
def issue_times(first_det_s, last_s, step=ISSUE_STEP_S, offset=ISSUE_OFFSET_S):
    out, t = [], first_det_s + offset
    while t < last_s:
        out.append(t)
        t += step
    return out


def score_pair(L_f, L_ref, tau, window=LEAD_S):
    """One community at one issue time against one reference leave-by. Returns None if not scored (the reference
    leave-by is not in (tau, tau + window]). L_f None or < tau is acted on at tau."""
    if L_ref is None or not (tau < L_ref <= tau + window):
        return None
    eff = tau if (L_f is None or L_f < tau) else L_f
    unsafe = eff > L_ref
    return {"unsafe": int(unsafe), "unsafe5": int(eff > L_ref + 300),
            "lost_min": max(0.0, (L_ref - eff) / 60.0),
            "over_min": max(0.0, (min(eff, tau + window) - L_ref) / 60.0),
            "avail_min": (L_ref - tau) / 60.0}


def pooled(rows, fires=None):
    rs = [r for r in rows if fires is None or r["fire"] in fires]
    n = len(rs)
    if n == 0:
        return {"n": 0, "unsafe": float("nan"), "lost": float("nan"), "avail": float("nan")}
    return {"n": n, "unsafe": sum(r["unsafe"] for r in rs) / n, "lost": sum(r["lost_min"] for r in rs) / n,
            "avail": sum(r["avail_min"] for r in rs) / n}


def per_fire_sums(rows):
    """fire -> (n, unsafe count, lost sum, avail sum)."""
    s = {}
    for r in rows:
        a = s.setdefault(r["fire"], [0, 0, 0.0, 0.0])
        a[0] += 1
        a[1] += r["unsafe"]
        a[2] += r["lost_min"]
        a[3] += r["avail_min"]
    return s


def cluster_boot_diff(rows_f, rows_p, fires, n=BOOT_N, seed=BOOT_SEED):
    """Fire-cluster bootstrap of pooled unsafe share (forecast minus persistence) over the same fires; also the
    forecast's pooled mean minutes lost. Returns point estimates and 95% percentile intervals."""
    sf, sp = per_fire_sums(rows_f), per_fire_sums(rows_p)
    fires = [f for f in fires if f in sf and f in sp]
    rng = np.random.default_rng(seed)
    A = np.array([sf[f] for f in fires], dtype=float)
    B = np.array([sp[f] for f in fires], dtype=float)
    d = np.empty(n)
    lost = np.empty(n)
    for i in range(n):
        k = rng.integers(0, len(fires), len(fires))
        a, b = A[k].sum(0), B[k].sum(0)
        d[i] = a[1] / a[0] - b[1] / b[0]
        lost[i] = a[2] / a[0]
    a, b = A.sum(0), B.sum(0)
    return {"diff": a[1] / a[0] - b[1] / b[0], "diff_ci": [float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5))],
            "lost": a[2] / a[0], "lost_ci": [float(np.percentile(lost, 2.5)), float(np.percentile(lost, 97.5))],
            "fires": fires}


def pass_mark(boot, leave_now_lost, persistence_lost):
    """PROTOCOL 6. Primary: (a) unsafe-share difference CI upper bound < 0; (b) pooled mean minutes lost <= 0.5 x
    the leave-at-issue rule's. Card's literal rule reported too: (a) and lost <= 1.5 x persistence's."""
    a = boot["diff_ci"][1] < 0
    b = boot["lost"] <= 0.5 * leave_now_lost
    lit = a and boot["lost"] <= 1.5 * persistence_lost
    return {"a_unsafe_lower": bool(a), "b_time_cost": bool(b), "primary_pass": bool(a and b), "card_literal_pass": bool(lit)}
