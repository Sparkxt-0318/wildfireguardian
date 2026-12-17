"""Unit, invariance, and input-upgrade tests for PASS-4 v3 (`src/pass4_v3.py`)."""
from __future__ import annotations

import json
import math
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_pass4_v2 import KST, UTC, load_korea_dataset
from scripts.run_exp6_pass4_v3 import (
    CAMP_DEM_PATH,
    EXACT_KMA_STATIONS_LL,
    CampCopernicusDEM,
    KoreaKMAWindV3,
    verify_v3_ast_decoupling,
)
from src.pass4_v3 import (
    DIRECT_IMPINGEMENT_LF_MULT,
    THERMAL_SSD_MULT,
    HazardMechanism,
    HazardMemory,
    PASS4V3Config,
    PassabilityStatus,
    UpstreamFront,
    VehicleClass,
    compute_d_therm_v3,
    evaluate_corridor_tcp,
    evaluate_pass4_v3_from_observations,
    evaluate_pass4_v3_point,
    point_to_ellipses_distance_and_normal,
    propagate_fire_front_upstream,
)


def test_v3_ast_decoupling_no_adv_reach_or_conv_reach():
    res = verify_v3_ast_decoupling(ROOT / "src/pass4_v3.py")
    assert res["pass"] is True, f"AST decoupling failed: {res}"
    assert res["violations"] == []
    assert res["missing"] == []
    cfg = PASS4V3Config()
    assert not hasattr(cfg, "use_directional_advection")
    assert not hasattr(cfg, "advect_horizon_s")


def test_point_to_ellipse_distance_exact_against_dense_boundary():
    # Axis-aligned and rotated ellipses
    centers = np.array([[0.0, 0.0], [100.0, -50.0]], dtype=float)
    a = np.array([200.0, 350.0], dtype=float)
    b = np.array([80.0, 120.0], dtype=float)
    th = math.radians(37.0)
    axis = np.array([[1.0, 0.0], [math.cos(th), math.sin(th)]], dtype=float)
    phi = np.linspace(0.0, 2.0 * math.pi, 20000, endpoint=False)

    for pt in [(300.0, 0.0), (0.0, 200.0), (50.0, 10.0), (250.0, 180.0), (-400.0, -300.0)]:
        d_got, nx, ny = point_to_ellipses_distance_and_normal(pt, centers, a, b, axis, centers)
        for i in range(2):
            bx = centers[i, 0] + a[i] * np.cos(phi) * axis[i, 0] - b[i] * np.sin(phi) * axis[i, 1]
            by = centers[i, 1] + a[i] * np.cos(phi) * axis[i, 1] + b[i] * np.sin(phi) * axis[i, 0]
            rx, ry = pt[0] - centers[i, 0], pt[1] - centers[i, 1]
            p = rx * axis[i, 0] + ry * axis[i, 1]
            q = -rx * axis[i, 1] + ry * axis[i, 0]
            if (p / a[i]) ** 2 + (q / b[i]) ** 2 <= 1.0:
                assert d_got[i] == 0.0
            else:
                d_ref = float(np.min(np.hypot(pt[0] - bx, pt[1] - by)))
                assert math.isclose(d_got[i], d_ref, abs_tol=1e-3), f"pt={pt} i={i} got={d_got[i]} ref={d_ref}"
                assert math.isclose(math.hypot(nx[i], ny[i]), 1.0, abs_tol=1e-9)


def test_fixed_front_wind_decoupling_invariance():
    # Single active source: changing local wind_mps inside evaluate_pass4_v3_point must NOT alter front_dist
    front = propagate_fire_front_upstream(
        np.array([[0.0, 0.0]]), np.array([0.0]), 1800.0,
        mode="wind_ellipse", wind_mps=10.0, wind_from_deg=270.0, fire_radius_m=np.array([100.0]),
    )
    # v_head = 1.0 m/s -> downwind head reaches 100 + 1800 = 1900 m; road at 2050 m -> front_dist = 150.0 m
    ev_calm = evaluate_pass4_v3_point((2050.0, 0.0), 1800.0, front, wind_mps=0.0, wind_from_deg=270.0)
    ev_gale = evaluate_pass4_v3_point((2050.0, 0.0), 1800.0, front, wind_mps=25.0, wind_from_deg=270.0)
    assert math.isclose(ev_calm.min_front_dist_m, 150.0, abs_tol=0.1)
    assert ev_calm.min_front_dist_m == ev_gale.min_front_dist_m
    # Yet Campbell-Butler Delta DOES respond to local wind (1.0 -> 3.0 on flat terrain under extreme)
    assert ev_calm.delta_cb2022 == 1.0
    assert ev_gale.delta_cb2022 == 3.0
    assert ev_gale.p_passable < ev_calm.p_passable


def test_upstream_isotropic_ignores_wind_and_ellipse_swaps_axes_if_needed():
    f0 = propagate_fire_front_upstream(np.array([[0.0, 0.0]]), np.array([0.0]), 1000.0, mode="isotropic", wind_mps=0.0)
    f9 = propagate_fire_front_upstream(np.array([[0.0, 0.0]]), np.array([0.0]), 1000.0, mode="isotropic", wind_mps=99.0)
    assert np.array_equal(f0.centers_xy, f9.centers_xy)
    assert np.array_equal(f0.semi_major_m, f9.semi_major_m)
    assert math.isclose(float(f0.semi_major_m[0]), 187.5 + 0.40 * 1000.0, abs_tol=1e-9)

    f_none = propagate_fire_front_upstream(np.array([[0.0, 0.0]]), np.array([0.0]), 1000.0, mode="none", wind_mps=50.0)
    assert math.isclose(float(f_none.semi_major_m[0]), 187.5, abs_tol=1e-9)

    # Custom flank_ratio > 0.5*(1 + back_ratio) preserves semi_major >= semi_minor
    f_wide = propagate_fire_front_upstream(
        np.array([[0.0, 0.0]]), np.array([0.0]), 1000.0,
        mode="wind_ellipse", wind_mps=10.0, flank_ratio=0.9, back_ratio=0.1,
    )
    assert float(f_wide.semi_major_m[0]) >= float(f_wide.semi_minor_m[0])


def test_debris_post_strictly_unadvected_contact_only():
    # Post-front age = 4000 s (> tau_res=3600 s). Ellipse extends to 100 + 2.0*3600 = 7300 m,
    # covering road at 2000 m, while raw edge distance = 1900 m >> 30 m -> NO DEBRIS_POST!
    ev_adv = evaluate_pass4_v3_from_observations(
        (2000.0, 0.0), 4000.0, np.array([[0.0, 0.0]]), np.array([0.0]),
        local_wind_mps=20.0, local_wind_from_deg=270.0, upstream_mode="wind_ellipse",
        fire_radius_m=np.array([100.0]),
    )
    assert ev_adv.p_debris == 1.0
    assert ev_adv.status == PassabilityStatus.OPEN
    assert not ev_adv.blocked

    # Even during active flaming (age = 1800 s), advection-only reach must keep p_debris == 1.0
    ev_act = evaluate_pass4_v3_from_observations(
        (2000.0, 0.0), 1800.0, np.array([[0.0, 0.0]]), np.array([0.0]),
        local_wind_mps=20.0, local_wind_from_deg=270.0, upstream_mode="wind_ellipse",
        fire_radius_m=np.array([100.0]),
    )
    assert ev_act.p_debris == 1.0

    # True unadvected physical contact (dist=120, r=100 -> 20 m <= 30 m) DOES trigger DEBRIS_POST
    ev_raw = evaluate_pass4_v3_from_observations(
        (120.0, 0.0), 4000.0, np.array([[0.0, 0.0]]), np.array([0.0]),
        local_wind_mps=0.0, local_wind_from_deg=270.0, upstream_mode="none",
        fire_radius_m=np.array([100.0]),
    )
    assert ev_raw.status == PassabilityStatus.POST_FRONT_DEBRIS
    assert ev_raw.dominant_mechanism == HazardMechanism.DEBRIS_POST
    assert ev_raw.p_debris < 0.50
    assert ev_raw.blocked


def test_d_therm_v3_omits_conv_reach_and_preserves_monotonicity():
    for ssd in (0.0, 10.0, 120.0, 360.0, 1200.0):
        for lf in (1.0, 5.0, 20.0, 100.0):
            for vc in VehicleClass:
                got = float(compute_d_therm_v3(ssd, lf, vc))
                exp = max(DIRECT_IMPINGEMENT_LF_MULT * lf, ssd * THERMAL_SSD_MULT[vc])
                assert math.isclose(got, exp, abs_tol=1e-12)

    # Class monotonicity CIV <= VAN <= ENG
    front = propagate_fire_front_upstream(
        np.array([[0.0, 0.0]]), np.array([0.0]), 600.0, mode="isotropic", fire_radius_m=np.array([100.0]),
    )
    for d in (50.0, 200.0, 400.0, 800.0, 1500.0):
        ps = [
            evaluate_pass4_v3_point((d, 0.0), 600.0, front, wind_mps=10.0, wind_from_deg=270.0, vehicle_class=vc).p_passable
            for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG)
        ]
        assert ps[0] <= ps[1] + 1e-12 <= ps[2] + 2e-12


def test_v3_telemetry_guards_causality_and_hazard_memory():
    f_empty = UpstreamFront.empty(1000.0)
    ev = evaluate_pass4_v3_point((100.0, 0.0), 1000.0, f_empty, wind_mps=5.0, wind_from_deg=270.0)
    assert ev.status == PassabilityStatus.UNKNOWN_UNOBSERVED
    assert ev.dominant_mechanism == HazardMechanism.TELEMETRY_GAP
    assert ev.blocked and ev.requires_human_review and (not ev.telemetry_observed)

    # Future-only input dropped by upstream -> UNKNOWN_UNOBSERVED
    f_fut = propagate_fire_front_upstream(np.array([[0.0, 0.0]]), np.array([1200.0]), 1000.0, mode="none")
    ev_fut = evaluate_pass4_v3_point((100.0, 0.0), 1000.0, f_fut, wind_mps=5.0, wind_from_deg=270.0)
    assert ev_fut.status == PassabilityStatus.UNKNOWN_UNOBSERVED

    # Timestamp mismatch raises ValueError
    with pytest.raises(ValueError, match="mismatch"):
        evaluate_pass4_v3_point((100.0, 0.0), 999.0, f_empty, wind_mps=5.0, wind_from_deg=270.0)

    # Non-causal raw_fire_t_s inside manually constructed UpstreamFront raises ValueError
    bad_front = UpstreamFront(
        mode="external", t_eval_s=1000.0,
        centers_xy=np.zeros((1, 2)), semi_major_m=np.array([10.0]), semi_minor_m=np.array([10.0]),
        axis_unit_xy=np.array([[1.0, 0.0]]), raw_fire_xy=np.zeros((1, 2)),
        raw_fire_t_s=np.array([1001.0]), raw_fire_radius_m=np.array([10.0]),
    )
    with pytest.raises(ValueError, match="Non-causal"):
        evaluate_pass4_v3_point((100.0, 0.0), 1000.0, bad_front, wind_mps=5.0, wind_from_deg=270.0)

    # HazardMemory integration: live hazard -> blackout -> PERSISTENT_HAZARD (never silent OPEN)
    cfg = PASS4V3Config()
    mem = HazardMemory(cfg.to_v2_compat_config())
    f_live = propagate_fire_front_upstream(np.array([[0.0, 0.0]]), np.array([0.0]), 100.0, mode="none", fire_radius_m=np.array([50.0]))
    e1 = evaluate_pass4_v3_point((80.0, 0.0), 100.0, f_live, wind_mps=5.0, wind_from_deg=270.0, telemetry_last_update_s=100.0, cfg=cfg)
    assert mem.update("seg0", 100.0, e1, telemetry_last_update_s=100.0).blocked
    e2 = evaluate_pass4_v3_point((80.0, 0.0), 3000.0, UpstreamFront.empty(3000.0), wind_mps=5.0, wind_from_deg=270.0, telemetry_last_update_s=100.0, telemetry_alive=False, cfg=cfg)
    e2m = mem.update("seg0", 3000.0, e2, telemetry_last_update_s=100.0)
    assert e2m.status == PassabilityStatus.PERSISTENT_HAZARD and e2m.blocked and e2m.requires_human_review


def test_korea_exact_kma_assigns_cheongsong_276_and_gust_fallback():
    kma = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)
    kor = load_korea_dataset()
    t_18 = datetime(2025, 3, 25, 18, 0, tzinfo=KST).astimezone(UTC).timestamp()
    by_id = {c["id"]: c for c in kor["corridors"]}
    for rid in ("RD9", "RD10"):
        stns = [kma.at(t_18, p["xy"], mode="sustained")[2] for p in by_id[rid]["points"]]
        assert all(s == 276 for s in stns), f"{rid} expected 100% Cheongsong 276, got {set(stns)}"
    # At 18:00 KST Cheongsong 276 has ws=8.7, gst_ws=19.0
    xy9 = by_id["RD9"]["points"][0]["xy"]
    ws_s, _, stn_s = kma.at(t_18, xy9, mode="sustained")
    ws_g, _, stn_g = kma.at(t_18, xy9, mode="gust")
    assert stn_s == 276 and stn_g == 276
    assert math.isclose(ws_s, 8.7, abs_tol=1e-6)
    assert math.isclose(ws_g, 19.0, abs_tol=1e-6)
    # At 06:00 KST Cheongsong 276 has gst_ws=-9.0 -> falls back to ws=0.4
    t_06 = datetime(2025, 3, 25, 6, 0, tzinfo=KST).astimezone(UTC).timestamp()
    ws_06s, wd_06s, _ = kma.at(t_06, xy9, mode="sustained")
    ws_06g, wd_06g, _ = kma.at(t_06, xy9, mode="gust")
    assert ws_06g == ws_06s and wd_06g == wd_06s
    # During Cheongsong 276 outage (22:00 KST), falls back to nearest live station (not 276)
    t_22 = datetime(2025, 3, 25, 22, 0, tzinfo=KST).astimezone(UTC).timestamp()
    _, _, stn_22 = kma.at(t_22, xy9, mode="sustained")
    assert stn_22 != 276 and stn_22 in (136, 277, 278)


def test_camp_copernicus_dem_and_frozen_v2_unmodified():
    assert CAMP_DEM_PATH.exists()
    dem = CampCopernicusDEM(CAMP_DEM_PATH)
    par_el, par_slp = dem.elev_and_slope_pct_ll(-121.6219, 39.7596)
    assert par_el is not None and 500.0 <= par_el <= 580.0
    assert 0.0 <= par_slp <= 120.0
    assert dem.miss_count == 0
    # Out-of-bounds returns None safely
    assert dem.elev_m(0.0, 0.0) is None

    # Confirm frozen v2 module & results are untouched vs commit 1d709b3
    diff = subprocess.check_output(
        ["git", "diff", "--name-only", "1d709b3", "--", "src/pass4.py", "src/pass4_memory.py",
         "results_exp6/exp6_pass4_v2_results.json", "results_exp6/PROTOCOL_EXP6_PASS4_V2.md"],
        cwd=ROOT, text=True,
    ).strip()
    assert diff == "", f"Frozen v2 files modified: {diff}"


def test_pass4_v3_saved_results_present_and_consistent():
    out = ROOT / "results_exp6/exp6_pass4_v3_results.json"
    if not out.exists():
        pytest.skip("Run scripts/run_exp6_pass4_v3.py first")
    res = json.loads(out.read_text(encoding="utf-8"))
    inv = res["v3_1_invariants"]
    # All PASS-4 v3 core decoupling & invariant checks pass
    assert inv["ast"]["pass"] is True
    assert inv["fixed_front_dist_invariance"] is True
    assert inv["no_advection_only_debris"] is True
    assert inv["d_therm_max_err"] == 0.0
    assert inv["unobserved_guard_ok"] is True
    # Zero raw PASS-4 v3 class-monotonicity violations across all benchmarks
    assert all(r["class_monotonicity_violations"] == 0 for r in res["camp_fire"]["strict_500m_60m"].values())
    assert all(r["class_monotonicity_violations"] == 0 for r in res["korea"]["full_disc_runs"].values())
    assert all(r["mono_viol"] == 0 for r in res["korea"]["viirs_sub500"]["runs"].values())
    # Blackout smoke check: 0 silent false-OPEN, 0 burnout-cap violations;
    # frozen HazardMemory exhibits 1 Mode-2 cell-tick inversion (x3 durations = 3)
    blk = res["blackout_smoke_check"]
    assert blk["total_silent_false_open"] == 0
    assert blk["total_cap_violations"] == 0
    assert blk["total_mono_violations"] == 3
    assert res["determinism"]["pass"] is True
    assert res["camp_fire"]["dem"]["total_misses"] == 0
    assert res["korea"]["station_assignment_audit"]["exact_kma_unique_loc_116"].get("276", 0) > 0
    assert res["korea"]["station_assignment_audit"]["exact_kma_unique_exp_279"].get("276", 0) > 0
