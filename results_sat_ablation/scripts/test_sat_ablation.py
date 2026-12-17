#!/usr/bin/env python3
"""Unit and strict-causality verification tests for the 2^4 satellite-layer ablation."""
from __future__ import annotations

import math
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPT_DIR))

from src.pass4_v3 import (
    HazardMechanism,
    PASS4Evaluation,
    PASS4V3Config,
    PassabilityStatus,
    VehicleClass,
    propagate_fire_front_upstream,
)
from sat_layers import (
    L2MoistureLayer,
    L3Sentinel1Layer,
    apply_sar_burn_confirmation,
    detect_l1_mir_tir_anomalies,
    propagate_fire_front_scaled,
    simard_emc_fraction,
)


def test_propagate_scaled_mros_1_matches_pass4_v3() -> None:
    rng = np.random.default_rng(42)
    fxy = rng.uniform(-5000.0, 5000.0, size=(30, 2))
    ft = rng.uniform(0.0, 3600.0, size=30)
    fr = rng.choice([375.0, 1414.21, 2000.0], size=30)
    fe = rng.uniform(100.0, 900.0, size=30)
    for t_eval in (500.0, 1800.0, 3600.0, 7200.0):
        for ws, wd in ((0.0, 0.0), (5.0, 270.0), (15.0, 45.0)):
            ref = propagate_fire_front_upstream(
                fxy, ft, t_eval, mode="wind_ellipse", fire_radius_m=fr, fire_elev_m=fe,
                wind_mps=ws, wind_from_deg=wd, flaming_residence_s=3600.0, use_burnout=True,
            )
            got = propagate_fire_front_scaled(
                fxy, ft, t_eval, fire_radius_m=fr, fire_elev_m=fe,
                wind_mps=ws, wind_from_deg=wd, m_ros=1.0, flaming_residence_s=3600.0,
            )
            assert np.allclose(ref.centers_xy, got.centers_xy, atol=1e-12)
            assert np.allclose(ref.semi_major_m, got.semi_major_m, atol=1e-12)
            assert np.allclose(ref.semi_minor_m, got.semi_minor_m, atol=1e-12)
            assert np.allclose(ref.axis_unit_xy, got.axis_unit_xy, atol=1e-12)


def test_simard_emc_bounds_and_monotonicity() -> None:
    for tc in (-5.0, 10.0, 25.0, 40.0):
        prev = 0.0
        for rh in (2.0, 8.0, 15.0, 35.0, 55.0, 85.0, 99.0):
            v = simard_emc_fraction(tc, rh)
            assert 0.02 <= v <= 0.30
            assert v >= prev - 1e-12
            prev = v
    # Higher temperature dries fuel at fixed RH
    assert simard_emc_fraction(35.0, 20.0) < simard_emc_fraction(10.0, 20.0)


def test_l1_detector_strict_causality() -> None:
    rng = np.random.default_rng(7)
    n_t, ny, nx = 16, 24, 24
    t0 = datetime(2025, 3, 25, 6, 0, tzinfo=timezone.utc).timestamp()
    t_end = np.array([t0 + i * 300.0 for i in range(n_t)], dtype=np.float64)
    lon, lat = np.meshgrid(np.linspace(128.5, 129.0, nx), np.linspace(36.3, 36.7, ny))
    t_tir = (290.0 + rng.normal(0.0, 0.5, size=(n_t, ny, nx))).astype(np.float32)
    t_mir = (292.0 + rng.normal(0.0, 0.5, size=(n_t, ny, nx))).astype(np.float32)
    # Inject a real fire at scan 10
    t_mir[10, 12, 12] = 335.0

    with tempfile.TemporaryDirectory() as td:
        p1 = Path(td) / "orig.npz"
        p2 = Path(td) / "mut.npz"
        np.savez(p1, t_end_utc_s=t_end, t_mir_k=t_mir, t_tir_k=t_tir, lon=lon, lat=lat)
        t_mir_mut = t_mir.copy()
        t_mir_mut[11:] = 395.0  # catastrophic future perturbation
        np.savez(p2, t_end_utc_s=t_end, t_mir_k=t_mir_mut, t_tir_k=t_tir, lon=lon, lat=lat)

        lo1, la1, tu1, _ = detect_l1_mir_tir_anomalies(p1, tz_offset_hours=9.0)
        lo2, la2, tu2, _ = detect_l1_mir_tir_anomalies(p2, tz_offset_hours=9.0)
        t_cut = t_end[10]
        m1 = tu1 <= t_cut
        m2 = tu2 <= t_cut
        assert np.any(m1), "Expected injected fire at scan 10 to trigger"
        assert np.array_equal(lo1[m1], lo2[m2])
        assert np.array_equal(la1[m1], la2[m2])
        assert np.array_equal(tu1[m1], tu2[m2])


def test_l2_strict_causality() -> None:
    t_utc = np.array([1000.0, 4600.0, 8200.0], dtype=np.float64)
    lons = np.array([-121.6, -121.5])
    lats = np.array([39.7, 39.8])
    t2m = np.full((2, 2, 3), 25.0, dtype=np.float32)
    rh = np.full((2, 2, 3), 20.0, dtype=np.float32)
    sm = np.full((2, 2, 3), 0.12, dtype=np.float32)
    with tempfile.TemporaryDirectory() as td:
        d1 = Path(td) / "a"; d1.mkdir()
        d2 = Path(td) / "b"; d2.mkdir()
        np.savez(d1 / "l2_era5_hourly.npz", t_utc_s=t_utc, lons=lons, lats=lats, temperature_2m=t2m, relative_humidity_2m=rh, soil_moisture_0_to_7cm=sm)
        t2m2, rh2, sm2 = t2m.copy(), rh.copy(), sm.copy()
        t2m2[:, :, 2] = 5.0; rh2[:, :, 2] = 95.0; sm2[:, :, 2] = 0.45  # mutate future t=8200
        np.savez(d2 / "l2_era5_hourly.npz", t_utc_s=t_utc, lons=lons, lats=lats, temperature_2m=t2m2, relative_humidity_2m=rh2, soil_moisture_0_to_7cm=sm2)
        l2a = L2MoistureLayer(d1)
        l2b = L2MoistureLayer(d2)
        assert l2a.query(-121.55, 39.75, 5000.0) == l2b.query(-121.55, 39.75, 5000.0)
        assert l2a.query(-121.55, 39.75, 8500.0) != l2b.query(-121.55, 39.75, 8500.0)


def test_l3_midfire_strict_causality() -> None:
    bounds = np.array([-121.65, 39.73, -121.60, 39.78], dtype=np.float64)
    vv_pre = np.full((60, 60), 0.15, dtype=np.float32)
    vh_pre = np.full((60, 60), 0.05, dtype=np.float32)
    vv_mid = vv_pre.copy()
    vh_mid = vh_pre * (10.0 ** (-0.5))  # -5 dB drop across scene
    mid_iso = "2018-11-09T14:15:13Z"
    mid_ts = datetime.fromisoformat(mid_iso.replace("Z", "+00:00")).timestamp()
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        np.savez(d / "l3_sentinel1_rtc.npz", bounds=bounds, vv_pre=vv_pre, vh_pre=vh_pre, vv_mid=vv_mid, vh_mid=vh_mid)
        l3 = L3Sentinel1Layer(d, mid_datetime_utc=mid_iso)
        nf0, sb0, _ = l3.query(-121.625, 39.755, mid_ts - 1.0)
        nf1, sb1, bf1 = l3.query(-121.625, 39.755, mid_ts)
        assert not nf0 and not nf1
        assert sb0 is False
        assert sb1 is True and bf1 >= 0.99


def test_sar_burn_confirmation_monotonicity() -> None:
    def _mk(vc: VehicleClass, p: float, obs: bool) -> PASS4Evaluation:
        blk = (not obs) or (p < 0.50)
        return PASS4Evaluation(
            vehicle_class=vc, blocked=blk,
            status=PassabilityStatus.UNKNOWN_UNOBSERVED if not obs else (PassabilityStatus.BLOCKED if blk else PassabilityStatus.OPEN),
            dominant_mechanism=HazardMechanism.NONE,
            speed_factor=0.0 if blk else 1.0,
            p_passable=p, p_blocked=1.0 - p,
            telemetry_observed=obs, requires_human_review=not obs,
            delta_cb2022=1.0, radiant_flux_kw_m2=0.0, visibility_m=10000.0,
            min_front_dist_m=1000.0, active_sources_count=0,
        )

    rng = np.random.default_rng(123)
    for obs in (True, False):
        for _ in range(50):
            ps = sorted(rng.uniform(0.0, 1.0, size=3).tolist())
            ec = apply_sar_burn_confirmation(_mk(VehicleClass.CIV, ps[0], obs), True, VehicleClass.CIV)
            ev = apply_sar_burn_confirmation(_mk(VehicleClass.VAN, ps[1], obs), True, VehicleClass.VAN)
            ee = apply_sar_burn_confirmation(_mk(VehicleClass.ENG, ps[2], obs), True, VehicleClass.ENG)
            assert ec.p_passable <= ev.p_passable + 1e-12
            assert ev.p_passable <= ee.p_passable + 1e-12
            assert (not ee.blocked) or ev.blocked
            assert (not ev.blocked) or ec.blocked
            assert ec.telemetry_observed and ec.blocked


def test_production_defaults_untouched() -> None:
    r = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--quiet", "0aecd34", "--", "src/", "results/", "results_exp6/", "tests/"],
        capture_output=True,
    )
    assert r.returncode == 0, "Production files under src/results/results_exp6/tests were modified!"


if __name__ == "__main__":
    test_propagate_scaled_mros_1_matches_pass4_v3()
    test_simard_emc_bounds_and_monotonicity()
    test_l1_detector_strict_causality()
    test_l2_strict_causality()
    test_l3_midfire_strict_causality()
    test_sar_burn_confirmation_monotonicity()
    test_production_defaults_untouched()
    print("ALL 7 SAT-ABLATION TESTS PASSED")
