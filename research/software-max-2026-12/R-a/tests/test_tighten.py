"""Unit tests for R-a (PROTOCOL.md section 6). Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q tests/
(or python3 tests/test_tighten.py). Synthetic data only; no fire data is read."""
from __future__ import annotations

import math
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
RLF = Path("/Users/jp/Desktop/wfg-road-lost-first")
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(RLF))
sys.path.insert(0, str(RLF / "vendor"))

import numpy as np  # noqa: E402
from shapely.geometry import Polygon, box  # noqa: E402

import tighten as T  # noqa: E402


# ---------- wrong methods that the tests must catch ----------
def wrong_ignore_v(boxes, E, U, perims, ign, v):
    return np.asarray(E, float).copy(), None


def wrong_sign(boxes, E, U, perims, ign, v):
    import shapely
    best = np.asarray(E, float).copy()
    for p in perims:
        d = shapely.distance(np.asarray(boxes, dtype=object), p["geom"])
        best = np.maximum(best, p["t_s"] - d / v)
    return best, None


# ---------- 1. hand-computed case ----------
def hand_case():
    # cell square x in [1000, 1375], y in [0, 375]; perimeter square [-500, 500]^2 seen at 3600 s;
    # ignition at the origin at t0 = 0; v = 1 m/s.
    boxes = [box(1000, 0, 1375, 375)]
    E, U = [3600.0], [36000.0]
    perims = [{"id": "P1", "t_s": 3600.0, "geom": box(-500, -500, 500, 500)}]
    return boxes, E, U, perims, (0.0, 0.0), 1.0


def test_hand_value():
    # distance from the cell to the perimeter is 1000 - 500 = 500 m, so E' = 3600 + 500 / 1 = 4100 s.
    # ignition bound: 1000 m / 1 m/s = 1000 s (weaker). By hand: E' = 4100.
    Ep, src = T.perimeter_bound(*hand_case())
    assert abs(Ep[0] - 4100.0) < 1e-6, Ep
    assert src[0] == "P1"


def test_hand_value_wrong_methods_fail():
    for wrong in (wrong_ignore_v, wrong_sign):
        Ep, _ = wrong(*hand_case())
        assert abs(Ep[0] - 4100.0) > 1.0, wrong.__name__


def test_ignition_only():
    boxes = [box(2000, -10, 2375, 10)]
    Ep, src = T.perimeter_bound(boxes, [0.0], [99999.0], [], (0.0, 0.0), 2.0)
    assert abs(Ep[0] - 1000.0) < 1e-6 and src[0] == "ignition"


def test_perimeter_after_U_is_ignored_and_contradiction_flagged():
    boxes, E, U, perims, ign, v = hand_case()
    # perimeter seen after U does not move E (it would be a source disagreement, RLF section 5)
    Ep, _ = T.perimeter_bound(boxes, E, [3000.0], perims, None, v)
    assert Ep[0] == 3600.0
    # U = 4000 < E' = 4100: a contradiction between the windows and v, flagged
    Ep, _ = T.perimeter_bound(boxes, E, [4000.0], perims, ign, v)
    assert list(T.contradictions(Ep, [4000.0])) == [0]
    assert T.blocking_seconds(Ep, [4000.0]) == [4000]


def test_bad_v_rejected():
    for v in (0.0, -1.0, float("inf"), float("nan")):
        try:
            T.perimeter_bound(*hand_case()[:5], v)
        except ValueError:
            continue
        raise AssertionError("v=%r accepted" % v)


# ---------- 2. simulated stalling fire with front speed at most v ----------
def stall_fire(v, seed):
    """a(p) = |p - c| / w(theta), w in [0.1 v, v] (fast to the east, slow elsewhere): |grad a| >= 1/v, so the front
    never moves faster than v. Returns arrival function and polar speed."""
    rng = random.Random(seed)
    phase = rng.uniform(0, 2 * math.pi)

    def w(th):
        return v * (0.1 + 0.9 * (0.5 + 0.5 * math.cos(th - phase)) ** 4)

    def a(x, y):
        return math.hypot(x, y) / w(math.atan2(y, x))

    return a, w


def perimeter_poly(w, tau, n=720):
    pts = [(tau * w(2 * math.pi * k / n) * math.cos(2 * math.pi * k / n),
            tau * w(2 * math.pi * k / n) * math.sin(2 * math.pi * k / n)) for k in range(n)]
    return Polygon(pts).buffer(5.0)  # small outward margin: the polygon must contain the burned area


def synth_cells(a, cell=375.0, n=16):
    boxes, true = [], []
    for i in range(-n, n):
        for j in range(-n, n):
            x0, y0 = i * cell, j * cell
            boxes.append(box(x0, y0, x0 + cell, y0 + cell))
            s = np.linspace(0, cell, 16)
            true.append(min(a(x0 + u, y0 + q) for u in s for q in s))
    return boxes, np.array(true)


def windows(boxes, true, perims):
    import shapely
    E = np.zeros(len(boxes))
    U = true.copy()
    for p in perims:
        hit = shapely.intersects(p["geom"], np.asarray(boxes, dtype=object))
        for i in np.nonzero(~hit)[0]:
            if p["t_s"] < U[i]:
                E[i] = max(E[i], p["t_s"])
    return E, U


def test_sound_on_stalling_fires_and_pairwise_form_fails():
    v = 2.0  # m/s
    pair_violations = 0
    for seed in range(3):
        a, w = stall_fire(v, seed)
        boxes, true = synth_cells(a)
        perims = [{"id": "P%d" % k, "t_s": float(t), "geom": perimeter_poly(w, t)} for k, t in enumerate((1800, 5400, 9000))]
        E, U = windows(boxes, true, perims)
        Ep, _ = T.perimeter_bound(boxes, E, U, perims, (0.0, 0.0), v)
        # soundness: the tightened earliest bound is never after the true arrival (2 s tolerance for sampling)
        assert np.all(Ep <= true + 2.0), float(np.max(Ep - true))
        assert np.all(Ep >= E)
        assert np.sum(Ep > E + 60) > 10  # it does tighten
        assert len(T.contradictions(Ep, U)) == 0
        # wrong sign (and ignoring v) give a different, wrong field
        Ews, _ = wrong_sign(boxes, E, U, perims, (0.0, 0.0), v)
        assert not np.allclose(Ews, Ep)
        # the gap card's pairwise form assumes a minimum spread rate and is wrong for a stalling fire
        xy = [((b.bounds[0] + b.bounds[2]) / 2, (b.bounds[1] + b.bounds[3]) / 2) for b in boxes]
        Epw = T.pairwise_form(xy, E, v)
        pair_violations += int(np.sum(Epw > true + 2.0))
    assert pair_violations > 0


def test_too_small_v_is_caught_by_soundness():
    # a v below the fire's real top speed must break soundness on the same fire (the check has teeth)
    v = 2.0
    a, w = stall_fire(v, 0)
    boxes, true = synth_cells(a)
    perims = [{"id": "P%d" % k, "t_s": float(t), "geom": perimeter_poly(w, t)} for k, t in enumerate((1800, 5400, 9000))]
    E, U = windows(boxes, true, perims)
    Ep, _ = T.perimeter_bound(boxes, E, U, perims, (0.0, 0.0), v / 4)
    assert np.any(Ep > true + 2.0)


# ---------- 3. never widens a window; leave-by moves only inside [L_E, L_U] (never earlier than L_E, never later than L_U)
def tiny_graph():
    """A road of 6 cells in a row (cells 0..5 of a 1 x 8 lattice), nodes at cell centres, out node in cell 7."""
    nodes = [{"id": "n%d" % k, "x": 187.5 + 375 * k, "y": 187.5} for k in range(8)]
    edges = []
    for k in range(7):
        for (u, v, rev) in ((k, k + 1, "b%d" % k), (k + 1, k, "f%d" % k)):
            cells = [u, v] if u < v else [u, v]
            edges.append({"id": ("f%d" if u < v else "b%d") % k, "u": "n%d" % u, "v": "n%d" % v, "length_m": 375.0,
                          "segments": [{"cell": cells[0], "end": "1/2"}, {"cell": cells[1], "end": 1}],
                          "source_way": 1, "reverse_edge": rev, "name": "road"})
    return {"grid": {"x0": 0.0, "y0": 0.0, "width": 8, "height": 1, "resolution": 375.0}, "nodes": nodes, "edges": edges}


def leave_by(close_s, H=20000):
    from wfgrl.solve import Road, run_one
    road = Road(tiny_graph(), 40, [7])
    res, _, _, _ = run_one("synthetic", road, close_s, H, [("o", 0)], "t", Path("/nonexistent"), write_certs=False)
    return res["o"]["L"]


def test_tightening_never_widens_and_never_moves_leave_by_earlier():
    rng = random.Random(7)
    for trial in range(25):
        E = np.array([rng.randrange(0, 4000) for _ in range(6)], float)
        U = E + np.array([rng.randrange(0, 6000) for _ in range(6)], float)
        boxes = [box(375 * k, 0, 375 * (k + 1), 375) for k in range(6)]
        perims = [{"id": "P", "t_s": float(rng.randrange(0, 3000)), "geom": box(-400, 0, rng.randrange(0, 2200), 375)}]
        Ep, _ = T.perimeter_bound(boxes, E, U, perims, (-300.0, 187.5), rng.choice([0.5, 1.0, 3.0]))
        assert np.all(Ep >= E)                       # window never widened on the early side
        blk = T.blocking_seconds(Ep, U)
        assert all(E[i] <= blk[i] <= U[i] for i in range(6))  # blocking stays inside [E, U]
        LE = leave_by({k: int(E[k]) for k in range(6)})
        LEp = leave_by({k: blk[k] for k in range(6)})
        LEv = -1 if LE is None else LE
        LEpv = -1 if LEp is None else LEp
        assert LEpv >= LEv, (LE, LEp)                # later blocking never makes the leave-by earlier
        LU = leave_by({k: int(U[k]) for k in range(6)})
        assert LEpv <= (-1 if LU is None else LU), (LEp, LU)  # and never later than the latest-bound leave-by


if __name__ == "__main__":
    import inspect
    n = 0
    for name, f in list(globals().items()):
        if name.startswith("test_") and inspect.isfunction(f):
            f()
            n += 1
            print("ok", name)
    print("%d tests passed" % n)
