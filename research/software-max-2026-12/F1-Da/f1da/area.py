"""Burned area through time from the observed timing (RLF rule, every 375 m cell of the final perimeter).

The road-lost-first (RLF) timing code (wfgrl/timing.py, PROTOCOL section 5) gives each ROAD cell an earliest bound E
and a latest bound U. Here the same rule is applied, unchanged, to EVERY cell of the fire's 375 m lattice that
intersects the final perimeter (not only road cells):
  U = earliest of: upper time of any timed perimeter covering the cell; any FIRMS detection in the cell (optional);
      any report point in the cell (with RLF's event hold-out); else the final perimeter time.
  E = latest of t0 and the lower time of any perimeter that does NOT cover the cell while being earlier than U.
Each cell is weighted by the area of its intersection with the final perimeter (km2).
Burned area at time t:  A_U(t) = sum of weights with U <= t  (cells certainly burned by t: the slow bound)
                        A_E(t) = sum of weights with E <= t  (cells possibly burned by t: the fast bound)
Nothing is written into RLF. Only read-only helpers are imported from it.
"""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path

import numpy as np

RLF = Path(os.environ.get("RLF_ROOT", "/Users/jp/Desktop/wfg-road-lost-first"))
for p in (str(RLF), str(RLF / "vendor")):
    if p not in sys.path:
        sys.path.insert(0, p)


def build_cells(fire: str, use_firms_detections: bool = True, use_feds: bool = True):
    """Return dict with arrays cx, cy (metric), w_km2, E_s, U_s (seconds after t0) and meta."""
    import shapely
    from shapely.geometry import box
    from shapely.ops import transform as shp_transform
    from wfgrl.common import Lattice, fire_dir, parse_utc, read_csv, transformer
    from wfgrl.tiger import final_perimeter
    from wfgrl.timing import HOLD_M, HOLD_S, _geom, load_graph, scored_event_candidates

    fj, perim_ll = final_perimeter(fire)
    t0 = parse_utc(fj["t0_utc"])
    t_final = parse_utc(fj["final_perimeter"]["time_utc"])
    epsg = int(fj["metric_epsg"])
    fwd = transformer(4326, epsg)
    perim = shp_transform(fwd.transform, perim_ll)
    g = load_graph(fire)
    gr = g["grid"]
    lat = Lattice(gr["x0"], gr["y0"], gr["width"], gr["height"], gr["resolution"])
    res = lat.res
    minx, miny, maxx, maxy = perim.bounds
    c0, r0 = lat.col_row(minx, miny)
    c1, r1 = lat.col_row(maxx, maxy)
    cand = []
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            cand.append((r, c))
    boxes = np.array([box(lat.x0 + c * res, lat.y0 + r * res, lat.x0 + (c + 1) * res, lat.y0 + (r + 1) * res)
                      for r, c in cand], dtype=object)
    shapely.prepare(perim)
    inside = shapely.intersects(perim, boxes)
    boxes = boxes[inside]
    cand = [rc for rc, k in zip(cand, inside) if k]
    w = shapely.area(shapely.intersection(perim, boxes)) / 1e6
    n = len(cand)
    key = {rc: i for i, rc in enumerate(cand)}
    big = float("inf")
    U = np.full(n, big)
    U_kind = np.array(["final_perimeter"] * n, dtype=object)
    inp = fire_dir(fire) / "inputs"
    perims = []
    if (inp / "perimeters.csv").exists():
        for r in read_csv(inp / "perimeters.csv"):
            if not use_feds and r["perim_id"].startswith("feds_"):
                continue
            gp = _geom(inp / "perimeters" / (r["perim_id"] + ".geojson"), fwd)
            shapely.prepare(gp)
            hit = shapely.intersects(gp, boxes)
            tu = (parse_utc(r["t_upper_utc"]) - t0).total_seconds() if r.get("t_upper_utc") else None
            tl = (parse_utc(r["t_lower_utc"]) - t0).total_seconds() if r.get("t_lower_utc") else None
            perims.append((r["perim_id"], r["kind"], tu, tl, hit))
    for pid, kind, tu, tl, hit in perims:
        if tu is None:
            continue
        m = hit & (tu < U)
        U[m] = tu
        U_kind[m] = kind
    tf = (t_final - t0).total_seconds()

    def cell_index(x, y):
        c, r = lat.col_row(x, y)
        return key.get((r, c))

    n_det = 0
    if use_firms_detections and (inp / "detections.csv").exists():
        for r in read_csv(inp / "detections.csv"):
            t = (parse_utc(r["acq_utc"]) - t0).total_seconds()
            if t < 0 or t > tf:
                continue
            i = cell_index(*fwd.transform(float(r["lon"]), float(r["lat"])))
            if i is None:
                continue
            n_det += 1
            if t < U[i]:
                U[i] = t
                U_kind[i] = "viirs_detection"
    evs = scored_event_candidates(fire)
    ev_xy = [(fwd.transform(float(e["lon"]), float(e["lat"])), (parse_utc(e["t_utc"]) - t0).total_seconds())
             for e in evs]
    n_pts = 0
    if (inp / "points.csv").exists():
        for r in read_csv(inp / "points.csv"):
            if not (r.get("t_utc") or "").strip() or not (r.get("lon") or "").strip():
                continue
            t = (parse_utc(r["t_utc"]) - t0).total_seconds()
            x, y = fwd.transform(float(r["lon"]), float(r["lat"]))
            if any(math.hypot(ex - x, ey - y) <= HOLD_M and abs(et - t) <= HOLD_S for (ex, ey), et in ev_xy):
                continue
            i = cell_index(x, y)
            if i is None:
                continue
            n_pts += 1
            t = max(t, 0.0)
            if t < U[i]:
                U[i] = t
                U_kind[i] = "report_point"
    U = np.where(np.isinf(U), tf, U)
    E = np.zeros(n)
    for pid, kind, tu, tl, hit in perims:
        if tl is None:
            continue
        m = (~hit) & (tl < U) & (tl > E)
        E[m] = tl
    cx = np.array([lat.x0 + (c + 0.5) * res for r, c in cand])
    cy = np.array([lat.y0 + (r + 0.5) * res for r, c in cand])
    return {"fire": fire, "t0_utc": fj["t0_utc"], "epsg": epsg, "cx": cx, "cy": cy, "w_km2": w, "E_s": E, "U_s": U,
            "U_kind": U_kind, "meta": {"cells": n, "area_km2": float(w.sum()), "detections_used": n_det,
                                       "points_used": n_pts, "use_firms_detections": use_firms_detections,
                                       "use_feds": use_feds, "perimeters_used": len(perims)}}


def area_curve(bound_s: np.ndarray, w_km2: np.ndarray):
    """Step function: sorted times and cumulative area (km2) reached at each time."""
    o = np.argsort(bound_s, kind="stable")
    return bound_s[o], np.cumsum(w_km2[o])


def time_area_reaches(times: np.ndarray, cum: np.ndarray, a_min: float) -> float:
    """Earliest t with A(t) >= a_min (inf if never)."""
    i = int(np.searchsorted(cum, a_min - 1e-12, side="left"))
    return float(times[i]) if i < len(times) else float("inf")
