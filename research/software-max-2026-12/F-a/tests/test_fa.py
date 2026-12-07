"""F-a unit tests: synthetic cases with known answers, the leakage guard, the pass mark.

    cd F-a && PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tests
"""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fa_core as fa  # noqa: E402

RES = 375.0
SEC_PER_EDGE = math.ceil(RES / (40 * 1000 / 3600))  # 34 s at 40 km/h


def line_road(ncells=8):
    """Nodes 0..n-1 on a 1-row lattice, node i at the centre of cell i, two-way edges i<->i+1. The edge i->i+1 runs
    through cells i (first half) and i+1 (second half). Node 0 = community, last node = the only out node."""
    nodes = [{"id": "n%d" % i, "x": (i + 0.5) * RES, "y": 0.5 * RES} for i in range(ncells)]
    edges = []
    for i in range(ncells - 1):
        for u, v in ((i, i + 1), (i + 1, i)):
            edges.append({"id": "e%d_%d" % (u, v), "u": "n%d" % u, "v": "n%d" % v, "length_m": RES,
                          "segments": [{"cell": u, "end": "1/2"}, {"cell": v, "end": 1}],
                          "source_way": "w", "reverse_edge": None, "name": "line"})
    g = {"grid": {"x0": 0.0, "y0": 0.0, "width": ncells, "height": 1, "resolution": RES}, "nodes": nodes, "edges": edges}
    road = fa.Road(g, 40, [ncells - 1])
    lat = fa.Lattice(0.0, 0.0, ncells, 1, RES)
    cells = np.arange(ncells, dtype=np.int64)
    xy = np.array([lat.centre(int(c)) for c in cells])
    return road, lat, cells, xy


H = 100000
T_BLOCK = 20000   # observed: cell 3 blocks at 20,000 s


def L_of(road, close):
    return fa.leave_by(road, close, H, [0])[0]


def test_reference_leave_by_is_before_block():
    road, *_ = line_road()
    L = L_of(road, {3: T_BLOCK})
    # from node 0 the vehicle reaches cell 3 (entered half-way along edge 2->3) about 2.5 edges after leaving
    assert L is not None and T_BLOCK - 4 * SEC_PER_EDGE < L < T_BLOCK
    assert L_of(road, {}) > T_BLOCK        # no blocking: departure possible up to near the horizon


def test_known_unsafe_forecast_is_flagged_and_persistence_unsafe():
    road, lat, cells, xy = line_road()
    L_ref = L_of(road, {3: T_BLOCK})
    tau = T_BLOCK - 3 * 3600
    late = L_of(road, {3: T_BLOCK + 3600})          # forecast arrival one hour late: known unsafe
    s = fa.score_pair(late, L_ref, tau)
    assert s["unsafe"] == 1 and s["lost_min"] == 0 and s["over_min"] == pytest.approx(60.0, abs=0.1)
    pers = L_of(road, {})                            # persistence: no new burn
    sp = fa.score_pair(pers, L_ref, tau)
    assert sp["unsafe"] == 1 and sp["lost_min"] == 0
    exact = L_of(road, {3: T_BLOCK})                 # a perfect forecast: safe, no minutes lost
    se = fa.score_pair(exact, L_ref, tau)
    assert se["unsafe"] == 0 and se["lost_min"] == 0
    early = L_of(road, {3: T_BLOCK - 3600})          # one hour early: safe, 60 min lost
    sx = fa.score_pair(early, L_ref, tau)
    assert sx["unsafe"] == 0 and sx["lost_min"] == pytest.approx(60.0, abs=0.1)


def test_scoring_window_and_lost_at_issue():
    assert fa.score_pair(None, None, 0) is None
    assert fa.score_pair(5, 100, 100) is None                    # L_ref == tau: already lost at issue
    assert fa.score_pair(5, 100 + fa.LEAD_S + 1, 100) is None    # beyond the window
    s = fa.score_pair(None, 100 + 600, 100)                      # forecast says no departure: acted on at tau
    assert s["unsafe"] == 0 and s["lost_min"] == pytest.approx(10.0)


def test_buffer_forecast_on_synthetic_fire():
    road, lat, cells, xy = line_road()
    # one detection in cell 7 (2,625 m from cell 0) at 1,000 s; issue at 5,000 s
    arch = fa.ObsArchive([fa.Record(1000.0, "viirs_detection", "d1", np.array([7]))])
    snap = arch.before(5000)
    blk = fa.fc_buffer(snap, cells, xy, lat)
    assert blk[7] == 1000 and all(blk[c] == 5000 for c in range(7))   # all within 3.8 km -> blocked at tau
    blk2 = fa.fc_buffer(snap, cells, xy, lat, near=1000.0, far=2000.0)
    assert blk2[6] == 5000 and blk2[5] == 5000 and blk2[3] == 5000 + fa.BUF_FAR_DELAY_S and 1 not in blk2
    assert fa.fc_persistence(snap, cells, xy, lat) == {7: 1000}


def test_wind_rule_is_directional():
    road, lat, cells, xy = line_road(ncells=9)
    # fire in the middle cell 4; wind FROM the west (270 deg) at 36 km/h -> head 1 m/s toward the east
    wind = [(float(t), 36.0, 270.0) for t in range(0, 10000, 3600)]
    arch = fa.ObsArchive([fa.Record(100.0, "viirs_detection", "d", np.array([4]))], wind)
    snap = arch.before(9000)
    sp, d_from = fa.wind_at(snap)
    assert sp == pytest.approx(36.0) and d_from == pytest.approx(270.0, abs=1e-6)
    blk = fa.fc_wind(snap, cells, xy, lat)
    tau = 9000
    assert blk[5] - tau == pytest.approx(RES / 1.0, abs=1)            # downwind: 375 m at 1 m/s
    assert 3 not in blk or blk[3] - tau == pytest.approx(RES / 0.1, abs=1)   # upwind: floor 0.1 m/s
    assert blk[8] - tau < (blk.get(0, 10 ** 9) - tau)


def test_leakage_guard_rejects_future_records():
    recs = [fa.Record(100.0, "viirs_detection", "past", np.array([1])),
            fa.Record(5000.0, "viirs_detection", "at_tau", np.array([2])),
            fa.Record(9000.0, "viirs_detection", "future", np.array([3]))]
    arch = fa.ObsArchive(recs, [(4000.0, 10.0, 90.0), (5000.0, 99.0, 90.0)])
    snap = arch.before(5000)
    assert [r.rid for r in snap.records] == ["past"]            # strictly before tau
    assert [w[0] for w in snap.wind] == [4000.0]
    leaky = fa.Snapshot(tau=5000.0, records=recs)
    with pytest.raises(fa.LeakageError):
        leaky.check()
    with pytest.raises(fa.LeakageError):
        leaky.burned()
    road, lat, cells, xy = line_road()
    for f in fa.FORECASTS.values():                              # every forecast refuses a leaky snapshot
        with pytest.raises(fa.LeakageError):
            f(leaky, cells, xy, lat)
    with pytest.raises(fa.LeakageError):
        fa.Snapshot(tau=5000.0, records=[], wind=[(6000.0, 1.0, 1.0)]).check()


def _rows(fire, n, n_unsafe, lost_each, avail_each):
    return [{"fire": fire, "unsafe": int(i < n_unsafe), "lost_min": lost_each, "avail_min": avail_each}
            for i in range(n)]


def test_pass_mark_forecast_wins_as_constructed():
    fires = ["a", "b", "c", "d"]
    P = sum((_rows(f, 100, 100, 0.0, 300.0) for f in fires), [])        # persistence: all unsafe, 0 lost
    F = sum((_rows(f, 100, 10, 60.0, 300.0) for f in fires), [])        # forecast: 10% unsafe, 60 of 300 min lost
    b = fa.cluster_boot_diff(F, P, fires, n=2000)
    m = fa.pass_mark(b, leave_now_lost=300.0, persistence_lost=0.0)
    assert b["diff"] == pytest.approx(-0.9) and b["diff_ci"][1] < 0
    assert m["primary_pass"] and not m["card_literal_pass"]           # the card's literal rule is degenerate


def test_pass_mark_persistence_wins_as_constructed():
    fires = ["a", "b", "c", "d"]
    P = sum((_rows(f, 100, 100, 0.0, 300.0) for f in fires), [])
    over = sum((_rows(f, 100, 0, 200.0, 300.0) for f in fires), [])     # always safe but loses 2/3 of the time
    m = fa.pass_mark(fa.cluster_boot_diff(over, P, fires, n=2000), 300.0, 0.0)
    assert m["a_unsafe_lower"] and not m["b_time_cost"] and not m["primary_pass"]
    # unsafe share lower on 3 fires but much higher on a large fourth: the interval must not exclude 0
    mixed = (sum((_rows(f, 20, 0, 10.0, 300.0) for f in ["a", "b", "c"]), []) + _rows("d", 1000, 1000, 0.0, 300.0))
    Pm = sum((_rows(f, 20, 10, 0.0, 300.0) for f in ["a", "b", "c"]), []) + _rows("d", 1000, 900, 0.0, 300.0)
    bm = fa.cluster_boot_diff(mixed, Pm, fires, n=2000)
    assert bm["diff_ci"][1] >= 0 and not fa.pass_mark(bm, 300.0, 0.0)["primary_pass"]


def test_bootstrap_seed_is_fixed():
    fires = ["a", "b", "c", "d"]
    F = sum((_rows(f, 10 + i, i, 1.0, 10.0) for i, f in enumerate(fires)), [])
    P = sum((_rows(f, 10 + i, 5, 0.0, 10.0) for i, f in enumerate(fires)), [])
    assert fa.cluster_boot_diff(F, P, fires) == fa.cluster_boot_diff(F, P, fires)


def test_issue_grid():
    t = fa.issue_times(1000, 1000 + 15 * 60 + 3 * 3600 * 2 + 1)
    assert t == [1000 + 900, 1000 + 900 + 10800, 1000 + 900 + 21600]
