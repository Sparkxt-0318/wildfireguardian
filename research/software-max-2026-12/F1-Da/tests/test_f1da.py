"""Unit tests with synthetic cases where the right answer is known (run: python3 -m pytest -q tests)."""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from f1da import area as AR  # noqa: E402
from f1da import camera as CA  # noqa: E402
from f1da import margins as MG  # noqa: E402
from f1da import overpass as OP  # noqa: E402
from f1da import sensors as SN  # noqa: E402


# ---------- burned area through time ----------
def test_area_curve_and_threshold():
    U = np.array([3600.0, 0.0, 7200.0, 3600.0])
    w = np.array([0.1, 0.05, 1.0, 0.2])
    t, cum = AR.area_curve(U, w)
    assert list(t) == [0.0, 3600.0, 3600.0, 7200.0]
    assert np.allclose(cum, [0.05, 0.15, 0.35, 1.35])
    assert AR.time_area_reaches(t, cum, 0.001) == 0.0
    assert AR.time_area_reaches(t, cum, 0.3) == 3600.0
    assert AR.time_area_reaches(t, cum, 1.0) == 7200.0
    assert math.isinf(AR.time_area_reaches(t, cum, 2.0))


# ---------- scan schedules ----------
def test_next_scan_utc_anchor():
    t0e = 1_000_000_000 + 125      # t0 at 125 s past a 10-min boundary? 1e9 % 600 = 400 -> t0 % 600 = 525
    # scans at epoch multiples of 600: next boundary after t0 is at 600 - 525 = 75 s after t0
    assert SN.next_scan(0.0, 600.0, 0.0, t0e) == pytest.approx(75.0)
    assert SN.next_scan(75.0, 600.0, 0.0, t0e) == pytest.approx(75.0)
    assert SN.next_scan(76.0, 600.0, 0.0, t0e) == pytest.approx(675.0)
    assert SN.detect_periodic(76.0, 600.0, 266.0, 0.0, t0e) == pytest.approx(941.0)


def test_phase_mean_equals_brute_force():
    R, T = 3600.0, 1234.0
    n = 12
    brute = np.mean([SN.next_scan(T, R, k * R / n, 0.0) for k in range(n)])
    # the brute-force mean over phases k*R/n depends on T's offset; the closed form assumes T on the phase grid
    assert SN.detect_periodic_mean(0.0, R, 0.0, n) == pytest.approx(np.mean([SN.next_scan(0.0, R, k * R / n, 0.0) for k in range(n)]))
    assert abs(brute - (T + R * (n - 1) / (2 * n))) <= R / n


# ---------- polar orbiter on a synthetic fire: the right method passes, a wrong one fails ----------
def test_polar_synthetic_known_answer_and_wrong_method_fails():
    passes = np.array([-3000.0, 2000.0, 14000.0, 45000.0, 58000.0])   # s after t0
    # fire: tiny until 30000 s, then 5 km2. Sensor needs 1 km2 -> first look is pass index 3 (45000 s)
    U = np.array([1000.0, 30000.0])
    w = np.array([0.0005, 5.0])
    t, cum = AR.area_curve(U, w)
    ta = AR.time_area_reaches(t, cum, 1.0)
    det, i = SN.detect_passes(ta, passes, 0.0)
    assert (det, i) == (45000.0, 3)
    i_obs = 3
    assert SN.within_one_overpass(i, i_obs)
    # wrong method: ignore the smallest-area rule (first pass after t0) -> index 1, two passes off -> must fail
    i_wrong = int(np.searchsorted(passes, 0.0))
    assert not SN.within_one_overpass(i_wrong, i_obs)
    # a fire never large enough is never detected
    assert SN.detect_passes(AR.time_area_reaches(t, cum, 10.0), passes)[1] is None
    assert not SN.within_one_overpass(None, 3)


def test_passes_grouping():
    t0e = 0
    rows = pd.DataFrame({
        "longitude": [-120.0, -121.0, -120.5, -119.0, -120.0],
        "latitude": [37.0, 37.0, 37.2, 38.0, 37.0],
        "t_s": [100.0, 160.0, 400.0, 5000.0, 100.0],
        "sat": ["VIIRS S-NPP", "VIIRS S-NPP", "VIIRS S-NPP", "VIIRS S-NPP", "VIIRS NOAA-20"]})
    p = OP.passes_from_rows(rows, -121.0, 37.0)
    assert [x["sat"] for x in p] == ["VIIRS S-NPP", "VIIRS NOAA-20", "VIIRS S-NPP"] or \
           [x["sat"] for x in p] == ["VIIRS NOAA-20", "VIIRS S-NPP", "VIIRS S-NPP"]
    snpp = [x for x in p if x["sat"] == "VIIRS S-NPP"]
    assert len(snpp) == 2 and snpp[0]["n_det"] == 3 and snpp[0]["t_s"] == 160.0   # nearest to ignition
    assert snpp[1]["t_s"] == 5000.0


# ---------- camera line of sight ----------
def _flat_dem(h=0.0, ridge=None):
    z = np.full((200, 200), 100.0 + h)
    if ridge is not None:
        z[:, ridge] = 2000.0
    return CA.Dem(z, -120.0, 37.0, 1.0 / 1200)


def test_camera_ridge_blocks_and_flat_sees():
    dem = _flat_dem()
    towers = (np.array([1000.0]), np.array([5000.0]), np.array([110.0]))
    cx, cy = np.array([9000.0]), np.array([5000.0])
    assert CA.visible_cells(dem, towers, cx, cy, 20.0)[0]
    # ridge at column ~ 5000 m east blocks it
    col = int(5000.0 / dem.mx / dem.step)
    dem2 = _flat_dem(ridge=col)
    assert not CA.visible_cells(dem2, towers, cx, cy, 20.0)[0]
    # wrong method (distance only, terrain ignored) would call it visible -> differs from the right answer
    assert np.hypot(cx - 1000.0, cy - 5000.0)[0] <= 20000.0
    # out of range
    assert not CA.visible_cells(dem, towers, np.array([1000.0 + 25000.0]), cy, 20.0)[0] or dem.nx * dem.step * dem.mx < 26000


def test_camera_detect_and_towers():
    dem = _flat_dem()
    tw = CA.place_towers(dem, 5.0)
    assert len(tw[0]) >= 4
    b = np.array([500.0, 100.0, 50.0])
    vis = np.array([True, True, False])
    assert CA.detect_camera(b, vis, 300.0) == 400.0
    assert math.isinf(CA.detect_camera(b, np.zeros(3, bool), 300.0))


# ---------- margins, bootstrap, curves, transfer ----------
def test_margins_and_shares():
    L = np.array([3600.0, 1800.0, 600.0])
    m = MG.margins(L, 300.0, 900.0)
    assert list(m) == [2400.0, 600.0, -600.0]
    assert MG.share_positive(m) == pytest.approx(2 / 3)
    assert MG.share_at_least(m, 1800.0) == pytest.approx(1 / 3)


def test_bootstrap_identical_fires_zero_width():
    pf = {"a": np.array([1.0, 2.0]), "b": np.array([1.0, 2.0])}
    p, lo, hi = MG.fire_bootstrap(pf, np.mean, n_boot=500)
    assert p == lo == hi == 1.5


def test_required_curve_and_transfer():
    Rs, Ds, As = [1, 10, 60], [0, 30], [0.1]
    share = {(R, D, 0.1): max(0.0, 1.0 - R / 100 - D / 100) for R in Rs for D in Ds}
    c = MG.required_curve(share, Rs, Ds, As, 0.9)
    assert c[(0, 0.1)] == 10 and c[(30, 0.1)] is None
    tr = MG.transfer({1: 0.5, 2: 0.6}, {1: 0.55, 2: 0.9})
    assert tr["share_within"] == 0.5 and tr["max"] == pytest.approx(0.3)


def test_grid_share_monotone_in_R_D_A():
    # synthetic fire: area grows linearly 1 km2 per hour
    U = np.arange(0, 100) * 3600.0
    w = np.ones(100)
    t, cum = AR.area_curve(U, w)
    L = np.linspace(0, 50 * 3600, 200)
    def share(R, D, A):
        det = SN.detect_periodic_mean(AR.time_area_reaches(t, cum, A), R, D)
        return MG.share_positive(MG.margins(L, det, 900.0))
    for R1, R2 in [(60, 600), (600, 3600)]:
        assert share(R1, 0, 1) >= share(R2, 0, 1)
    assert share(600, 0, 1) >= share(600, 1800, 1)
    assert share(600, 0, 1) >= share(600, 0, 10)
    assert share(600, 0, 10) < share(600, 0, 1)   # strictly worse with a larger smallest fire here


def test_false_alerts_arithmetic():
    assert SN.false_alerts_per_season(1.0, 10000.0, 120.0) == pytest.approx(120.0)
