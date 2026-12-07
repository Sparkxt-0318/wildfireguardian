"""R-a core: earliest fire-arrival bounds tightened by a maximum spread rate v.

Physical basis (PROTOCOL.md section 2). If the fire front never moves faster than v, the burned area grows by at most
v * dt in every direction: B(t + dt) is inside B(t) widened by v * dt. So if every burned point at time tau lies inside
a known set P (an observed perimeter, or the ignition point at t0), a point x at planar distance d(x, P) from P cannot
burn before tau + d(x, P) / v. For a road cell (a 375 m square) the cell is reached when any point of it is reached, so
the distance is from the nearest point of the square.

    E'_i = max( E_i,  t0 + d(cell_i, ignition) / v,  max over timed perimeters k with t_k < U_i and cell_i outside P_k
                                                       of  t_k + d(cell_i, P_k) / v )

t_k is the perimeter's earliest possible observation time (t_lower in RLF perimeters.csv), the same time RLF uses for
E. Distances are planar (UTM metres), not along the ground; along-ground distances are longer, so planar distance gives
a smaller, more cautious tightening.

The pairwise form of the gap card, E''_i = max(E_i, max_j (E_j - d_ij / v)), is also computed (pairwise_form). It
assumes |a_i - a_j| <= d_ij / v, which says that once one cell burns every cell within distance d burns within d / v: a
MINIMUM spread rate. A maximum spread rate does not imply it (a fire can stall), so it is reported as a diagnostic
only, never used for a leave-by time. tests/test_tighten.py shows a stalling fire where it is wrong.

No upper-bound tightening (U'_i = min(U_i, U_j + d_ij / v)) is used: it also needs a minimum spread rate.
"""
from __future__ import annotations

import math

import numpy as np
import shapely
from shapely.geometry import Point, box


def kmh_to_mps(v_kmh: float) -> float:
    return v_kmh * 1000.0 / 3600.0


def perimeter_bound(cell_boxes, E_s, U_s, perims, ign_xy, v_mps):
    """Tightened earliest bounds.

    cell_boxes: list of shapely boxes (one per bounded cell); E_s, U_s: arrays of seconds after t0 (t0 = 0);
    perims: list of dicts {"id", "t_s" (earliest observation, seconds after t0; None to skip), "geom"};
    ign_xy: (x, y) of the ignition point, or None; v_mps: maximum spread rate in m/s (> 0).
    Returns (E_new float array, source list) with E_new >= E_s everywhere (never earlier).
    """
    if not (v_mps > 0 and math.isfinite(v_mps)):
        raise ValueError("v must be positive and finite")
    E_s = np.asarray(E_s, dtype=float)
    U_s = np.asarray(U_s, dtype=float)
    boxes = np.asarray(cell_boxes, dtype=object)
    best = E_s.copy()
    src = ["E"] * len(E_s)
    if ign_xy is not None:
        d = shapely.distance(boxes, Point(ign_xy))
        cand = 0.0 + d / v_mps
        for i in np.nonzero(cand > best)[0]:
            best[i] = cand[i]
            src[i] = "ignition"
    for p in perims:
        if p.get("t_s") is None:
            continue
        g = p["geom"]
        shapely.prepare(g)
        hit = shapely.intersects(g, boxes)
        d = shapely.distance(boxes, g)
        cand = p["t_s"] + d / v_mps
        ok = (~hit) & (p["t_s"] < U_s) & (cand > best)
        for i in np.nonzero(ok)[0]:
            best[i] = cand[i]
            src[i] = p["id"]
    return best, src


def pairwise_form(xy, E_s, v_mps, cell_m=375.0):
    """Gap-card form E''_i = max(E_i, max_j (E_j - d_ij / v)), d_ij between cell squares (centre distance minus the
    square's extent along the axis, at least 0). Diagnostic only (assumes a minimum spread rate)."""
    xy = np.asarray(xy, dtype=float)
    E_s = np.asarray(E_s, dtype=float)
    out = E_s.copy()
    for i in range(len(E_s)):
        dx = np.maximum(np.abs(xy[:, 0] - xy[i, 0]) - cell_m, 0.0)
        dy = np.maximum(np.abs(xy[:, 1] - xy[i, 1]) - cell_m, 0.0)
        d = np.hypot(dx, dy)
        out[i] = max(E_s[i], float(np.max(E_s - d / v_mps)))
    return out


def contradictions(E_new, U_s):
    """Cells where the tightened earliest bound is after the latest bound: the windows and v disagree."""
    E_new = np.asarray(E_new, dtype=float)
    U_s = np.asarray(U_s, dtype=float)
    return np.nonzero(E_new > U_s)[0]


def blocking_seconds(E_new, U_s):
    """Integer blocking seconds for the field run: floor(E') (earlier is the cautious side), capped at U (fire was
    observed in the cell by U, so a contradiction cannot push blocking later than the observation)."""
    return [int(min(math.floor(e), u)) for e, u in zip(np.asarray(E_new, float), np.asarray(U_s, dtype=float))]


def cell_box(lat, c):
    return box(*lat.rect(c))
