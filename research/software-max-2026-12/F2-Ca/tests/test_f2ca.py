"""Unit tests for F2-Ca. Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q tests  (from the build folder)."""
import csv
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from f2ca import core  # noqa: E402


# ---------------------------------------------------------------- budget: synthetic case with a known answer
def test_budget_known_shares():
    n = 10
    dms = {"detection": core.dm_departure(n, [3600.0, -3600.0]),     # +-60 min, as a pure shift
           "forecast": core.dm_departure(n, [7200.0, -7200.0])}      # +-120 min
    b = core.budget(dms)
    assert b["forecast"]["share_ms"] == pytest.approx(0.8)
    assert b["detection"]["share_ms"] == pytest.approx(0.2)
    assert b["forecast"]["rms_min"] == pytest.approx(120.0)
    assert core.top_layer(b) == "forecast"


def _variance_only_budget(dms):
    """A WRONG method: it scores each layer by the variance of its margin change, so a layer whose error is a fixed
    bias counts as zero."""
    v = {k: float(np.var(x)) for k, x in dms.items()}
    return max(v, key=v.get)


def test_wrong_method_fails_on_bias_layer():
    n = 20
    dms = {"blocking": np.full((n, 1), -6000.0),                    # every community loses 100 min, no spread
           "departure": core.dm_departure(n, [-1800.0, 1800.0])}    # +-30 min
    assert core.top_layer(core.budget(dms)) == "blocking"            # right answer
    assert _variance_only_budget(dms) == "departure"                 # the wrong method picks the wrong layer


# ---------------------------------------------------------------- clipping and margins
def test_forecast_clipped_at_t0():
    d = core.dm_forecast(np.array([600.0, 5000.0]), [-1200.0, 300.0])
    assert d[0].tolist() == [-600.0, 300.0]
    assert d[1].tolist() == [-1200.0, 300.0]


def test_detection_clipped_at_t0():
    d = core.dm_detection(3, 600.0, [-1200.0, 600.0])
    assert d[0].tolist() == [600.0, -600.0]       # earlier detection gains at most 600 s; later loses 600 s
    assert d.shape == (3, 2)


def test_margin_lost_counts_zero():
    assert core.margin(None, 100.0, d0_s=0, alert_s=0) == -100.0
    assert core.margin(7200, 1800.0) == 7200 - core.D0_MIN * 60 - 1800 - core.ALERT_S


# ---------------------------------------------------------------- neighbour rule
def test_neighbour_close_known():
    # 4 x 3 grid (width 4): source cell 5 (row 1, col 1) at t=100; cell 7 (row 1, col 3) at t=50
    out = core.neighbour_close({5: 100, 7: 50}, width=4)
    assert out[0] == 100 and out[8] == 100 and out[10] == 50
    assert out[6] == 50          # neighbour of both: the earlier time wins
    assert 3 in out and out[3] == 50
    assert 4 in out and out[4] == 100
    # no wrap from column 3 to column 0 of the next row
    assert 8 not in {c for c, t in core.neighbour_close({7: 50}, width=4).items()}
    r = core.neighbour_close({5: 100}, width=4, cells=[0, 11])
    assert r == {0: 100}


def test_neighbour_rule_never_later():
    rng = np.random.default_rng(1)
    close = {int(c): int(t) for c, t in zip(rng.choice(400, 60, replace=False), rng.integers(0, 10000, 60))}
    nb = core.neighbour_close(close, width=20)
    assert all(nb[c] <= t for c, t in close.items())


# ---------------------------------------------------------------- leakage guard
def test_forecast_errors_exclude_scored_fire(tmp_path):
    p = tmp_path / "pairs.csv"
    with open(p, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["fire", "forecast", "ref", "over_min", "lost_min"])
        w.writeheader()
        w.writerow({"fire": "camp_2018", "forecast": "wind10", "ref": "U", "over_min": 999, "lost_min": 0})
        w.writerow({"fire": "eaton_2025", "forecast": "wind10", "ref": "U", "over_min": 0, "lost_min": 10})
        w.writerow({"fire": "eaton_2025", "forecast": "buffer", "ref": "U", "over_min": 5, "lost_min": 0})
        w.writerow({"fire": "creek_2020", "forecast": "wind10", "ref": "E", "over_min": 5, "lost_min": 0})
    e, fires = core.forecast_errors("camp_2018", "wind10", "U", path=p)
    assert fires == ["eaton_2025"]
    assert e.tolist() == [-600.0]


def test_detection_errors_exclude_scored_fire():
    d = core.detection_errors("camp_2018")
    assert "camp_2018" not in d and len(d) >= 1


def test_pass_mark():
    assert core.pass_mark({"camp_2018": "forecast", "palisades_2025": "forecast", "eaton_2025": "forecast"}) == "PASS"
    assert core.pass_mark({"camp_2018": "forecast", "palisades_2025": "blocking", "eaton_2025": "forecast"}) == "FAIL"
    assert core.pass_mark({"camp_2018": "forecast", "palisades_2025": None, "eaton_2025": "forecast"}) == "NOT RUN"


# ---------------------------------------------------------------- vendored solver on a synthetic road
def _tiny_graph():
    # cells: width 10, res 375. A (cell 0) -> B (cell 1) -> OUT (cell 2), each edge 400 m.
    nodes = [{"id": "A", "x": 100.0, "y": 100.0}, {"id": "B", "x": 500.0, "y": 100.0},
             {"id": "O", "x": 900.0, "y": 100.0}]
    edges = [{"id": "e0", "u": "A", "v": "B", "length_m": 400.0, "segments": [{"cell": 0, "end": 0.5},
                                                                             {"cell": 1, "end": 1}],
              "source_way": 1, "reverse_edge": None},
             {"id": "e1", "u": "B", "v": "O", "length_m": 400.0, "segments": [{"cell": 1, "end": 0.5},
                                                                             {"cell": 2, "end": 1}],
              "source_way": 1, "reverse_edge": None}]
    return {"grid": {"x0": 0.0, "y0": 0.0, "width": 10, "height": 3, "resolution": 375.0}, "nodes": nodes,
            "edges": edges}


def test_solver_known_case():
    from f2ca import solver
    from wfgrl.solve import Road
    road = Road(_tiny_graph(), 40, [2])
    H = 10000
    L = solver.fa.leave_by(road, {2: 1000}, H, [0])[0]
    assert L is not None and 900 <= L < 1000              # about 1000 - 54 s of travel to cell 2
    assert solver.fa.leave_by(road, {2: 0}, H, [0])[0] is None
    # a fire next to the road (cell 12, row 1 col 2) blocks nothing under the contact rule, but blocks cells 1, 2, 3
    # under the neighbour rule
    contact = solver.fa.leave_by(road, {12: 500}, H, [0])[0]
    nb = core.neighbour_close({12: 500}, width=10, cells=[0, 1, 2])
    assert nb == {1: 500, 2: 500}
    alt = solver.fa.leave_by(road, nb, H, [0])[0]
    assert contact is not None and alt is not None and alt < contact
    assert 400 <= alt < 500
