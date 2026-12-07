"""Unit tests for E-a (PROTOCOL.md section 8). Synthetic cases with known answers; a wrong sign or a missing delay
must fail. Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q tests (from the E-a folder), or python3 tests/test_ea.py.
"""
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import ea_core as ea  # noqa: E402

# synthetic communities with known answers: (L_E, L_U) seconds after t0, delay minutes, expected order-by interval
KNOWN = [
    ((10000, 10000), 60, (6400, 6400)),
    ((7200, 9000), 30, (5400, 7200)),
    ((3600, 3600), 0, (3600, 3600)),
    ((20000, 30000), 180, (9200, 19200)),
]


def known_answer_ok(order_by_fn):
    """True iff order_by_fn reproduces every known order-by interval."""
    for (le, lu), d, exp in KNOWN:
        if (order_by_fn(le, d), order_by_fn(lu, d)) != exp:
            return False
    return True


def test_order_by_known_answers():
    assert known_answer_ok(ea.order_by)
    for (le, lu), d, exp in KNOWN:
        assert ea.order_by_interval(le, lu, d) == exp


def test_wrong_sign_fails():
    assert not known_answer_ok(lambda L, d: L + int(round(d * 60)))


def test_missing_delay_fails():
    assert not known_answer_ok(lambda L, d: L)


def test_minutes_not_seconds():
    assert not known_answer_ok(lambda L, d: L - d)


def test_interval_order_checked():
    try:
        ea.order_by_interval(9000, 7200, 0)
    except ValueError:
        return
    raise AssertionError("L_E > L_U must raise")


def test_pass_mark_unit():
    widths_min = [0, 30, 59, 61, 120]
    comms = [{"fire": "f", "L_E": 1000, "L_U": 1000 + w * 60} for w in widths_min]
    k, n, s = ea.share_exceeding(comms, 60)
    assert (k, n) == (3, 5) and abs(s - 0.6) < 1e-12
    assert ea.pass_mark(s)
    # a method that ignores the delay (delay 0) must not report the same share
    assert ea.share_exceeding(comms, 0)[0] == 0
    # exactly equal width is not 'more than'
    assert not ea.delay_term_exceeds_width(0, 3600, 60)
    assert not ea.pass_mark(0.24) and ea.pass_mark(0.25)


def test_classify():
    lo, hi = ea.order_by_interval(7200, 9000, 60)  # [3600, 5400]
    assert ea.classify(6000, lo, hi) == "after"
    assert ea.classify(3000, lo, hi) == "before"
    assert ea.classify(4000, lo, hi) == "inside"
    assert ea.classify_bound(6000, lo, hi) == "after"
    assert ea.classify_bound(4000, lo, hi) == "undetermined"
    assert ea.classify_bound(1000, lo, hi) == "undetermined"
    # sign of the flip delay: order at T=4000, L=7200 -> order-by before T once d > 53.33 min
    d = ea.flip_delay_min(4000, 7200)
    assert abs(d - 3200 / 60) < 1e-9
    assert ea.order_by(7200, d + 1) < 4000 < ea.order_by(7200, d - 1)


def test_more_delay_moves_earlier():
    assert ea.order_by(10000, 90) < ea.order_by(10000, 30) < ea.order_by(10000, 0) == 10000


def test_matching():
    lake = [(1000.0, y) for y in range(0, 10001, 100)]
    east = {"place": "Altadena CDP", "x": 1500.0, "y": 5050.0}
    west = {"place": "Altadena CDP", "x": 500.0, "y": 5050.0}
    other = {"place": "Pasadena city", "x": 1500.0, "y": 5050.0}
    r_e = ("place", "Altadena CDP", "east_of_lake")
    r_w = ("place", "Altadena CDP", "west_of_lake")
    assert ea.match_community(r_e, east, lake) and not ea.match_community(r_e, west, lake)
    assert ea.match_community(r_w, west, lake) and not ea.match_community(r_w, east, lake)
    assert not ea.match_community(r_e, other, lake)
    assert ea.match_community(("fire_level", None, None), other, lake)
    assert not ea.match_community(("unmatched", "x", None), east, lake)
    assert ea.match_community(("place", "Paradise town", None), {"place": "Paradise town", "x": 0, "y": 0})


def test_order_table_rules_complete():
    orders = ea.load_orders()
    for o in orders:
        if o["fire"] in ea.TEST_FIRES:
            assert o["rule"][1] != "no rule written in PROTOCOL section 4", o["row"]["zone_or_place"]
    assert any(o["rule"][0] == "out_of_scope" for o in orders)  # Lahaina, Uiseong, Creek rows


def test_time_conversion():
    t0 = datetime(2018, 11, 8, 14, 20, tzinfo=timezone.utc)
    assert ea.secs_after(t0, ea.parse_a4_utc("2018-11-08 16:02Z")) == 6120
    assert ea.to_utc(t0, 6120) == datetime(2018, 11, 8, 16, 2, tzinfo=timezone.utc)


def test_bootstrap_degenerate():
    comms = [{"fire": f, "L_E": 0, "L_U": w} for f in ("a", "b", "c") for w in (0, 10 ** 6)]
    b = ea.boot_by_fire(comms, 60, n=2000)
    assert b["lo95"] == b["hi95"] == 0.5


def test_synthetic_road_leave_by():
    """A 3-node line road through the vendored backward search: the leave-by time must sit just before the blocking
    of the middle cell, grow when blocking is later, and order-by must be exactly L - d."""
    ea.rlf_paths()
    from wfgrl.solve import Road, run_one
    g = {"grid": {"x0": 0.0, "y0": 0.0, "width": 3, "height": 1, "resolution": 375.0},
         "nodes": [{"id": "a", "x": 187.5, "y": 187.5}, {"id": "b", "x": 562.5, "y": 187.5},
                   {"id": "c", "x": 937.5, "y": 187.5}],
         "edges": [{"id": "ab", "u": "a", "v": "b", "length_m": 375.0, "source_way": 1, "reverse_edge": None,
                    "segments": [{"cell": 0, "end": "1/2"}, {"cell": 1, "end": 1}]},
                   {"id": "bc", "u": "b", "v": "c", "length_m": 375.0, "source_way": 1, "reverse_edge": None,
                    "segments": [{"cell": 1, "end": "1/2"}, {"cell": 2, "end": 1}]}]}
    H = 20000
    Ls = []
    for B in (5000, 8000):
        road = Road(g, 40, [2])
        res, _, _, _ = run_one(None, road, {1: B}, H, [("a", 0)], "t", None, write_certs=False)
        L = res["a"]["L"]
        # time a->leave cell 1 = 375 m / (40 km/h) * 1.5 = 50.6 s; L within a few seconds of B - 51
        assert B - 60 <= L < B - 45, (B, L)
        Ls.append(L)
        assert ea.order_by(L, 60) == L - 3600
    assert Ls[1] - Ls[0] == 3000


if __name__ == "__main__":
    n = 0
    for k, v in list(globals().items()):
        if k.startswith("test_"):
            v()
            n += 1
    print("%d tests passed" % n)
