"""Verification tests for post-merge cleanup (G4 delegation, M03 default stack, L1* pixel dedup)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import exp9_pass4_g4, pass4_v3
from src.pass4 import VehicleClass
from src.pass4_v3 import PASS4V3Config, evaluate_pass4_v3_point, propagate_fire_front_upstream


def _load_sat_layers():
    path = ROOT / "results_sat_ablation" / "scripts" / "sat_layers.py"
    spec = importlib.util.spec_from_file_location("sat_layers_cleanup_test", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_exp9_pass4_g4_delegates_canonically_to_pass4_v3() -> None:
    assert exp9_pass4_g4.Q_CRIT_G4_PHYSICAL_KW_M2 is pass4_v3.Q_CRIT_G4_PHYSICAL_KW_M2
    assert exp9_pass4_g4.tilted_wide_radiant_flux_vec is pass4_v3.tilted_wide_radiant_flux_vec
    assert exp9_pass4_g4.G4_ASYMMETRIC_AVOID_P_THRESHOLD == pass4_v3.G4_ASYMMETRIC_AVOID_P_THRESHOLD

    fire_xy = np.array([[0.0, 0.0], [50.0, 20.0]], dtype=float)
    fire_t = np.array([0.0, 300.0], dtype=float)
    front = propagate_fire_front_upstream(fire_xy, fire_t, t_eval_s=600.0, wind_mps=12.0, wind_from_deg=270.0)

    for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG):
        ev_direct = evaluate_pass4_v3_point(
            road_xy=(180.0, 0.0),
            t_eval_s=600.0,
            front=front,
            wind_mps=12.0,
            wind_from_deg=270.0,
            vehicle_class=vc,
            cfg=PASS4V3Config.g4_asymmetric_physical(vh_default_m=4.0),
        )
        ev_wrapped = exp9_pass4_g4.evaluate_pass4_v3_mode(
            road_xy=(180.0, 0.0),
            t_eval_s=600.0,
            front=front,
            mode="g4",
            wind_mps=12.0,
            wind_from_deg=270.0,
            vehicle_class=vc,
            base_cfg=PASS4V3Config(vh_default_m=4.0),
        )
        assert ev_wrapped == ev_direct


def test_default_production_sat_stack_is_m03() -> None:
    sat = _load_sat_layers()
    assert sat.DEFAULT_PRODUCTION_SAT_MASK == 0b0011
    assert sat.mask_to_code(sat.DEFAULT_PRODUCTION_SAT_MASK) == "M03_0011"
    assert sat.mask_to_flags(sat.DEFAULT_PRODUCTION_SAT_MASK) == {
        "L1": True,
        "L2": True,
        "L3": False,
        "L4": False,
    }
    assert sat.OPTIONAL_OUTAGE_FALLBACK_LAYER == "L3"
    assert sat.DEFERRED_SAT_LAYERS == ("L4",)


def test_l1_temporal_pixel_deduplication_is_causal_and_keeps_latest() -> None:
    sat = _load_sat_layers()
    # Simulate 3 burning pixels scanned every 120 s across 50 scans (plus 1 future scan)
    base_pts = [(1000.0, 2000.0), (3000.0, 2000.0), (5000.0, 4000.0)]
    xy_list, t_list, rad_list, elev_list = [], [], [], []
    for k in range(51):
        ts = float(k * 120)
        for px, py in base_pts:
            xy_list.append([px, py])
            t_list.append(ts)
            rad_list.append(1000.0 if k < 49 else 1200.0)
            elev_list.append(250.0)

    xy = np.array(xy_list, dtype=float)
    t_s = np.array(t_list, dtype=float)
    rad = np.array(rad_list, dtype=float)
    elev = np.array(elev_list, dtype=float)

    t_eval = 49.0 * 120.0  # excludes k=50 (future)
    # Raw slice keeps all 50 * 3 = 150 detections
    raw_xy, raw_t, _, _ = sat.causal_slice_fast(xy, t_s, rad, elev, t_eval, max_age_s=14400.0)
    assert len(raw_t) == 150

    # Dedup slice collapses to 3 unique pixels with latest causal timestamp and max radius
    d_xy, d_t, d_rad, d_el = sat.causal_slice_dedup(xy, t_s, rad, elev, t_eval, max_age_s=14400.0)
    assert len(d_t) == 3
    assert np.all(d_t == t_eval)
    assert np.all(d_rad == 1200.0)
    assert d_el is not None and len(d_el) == 3
    assert np.all(d_t <= t_eval)


if __name__ == "__main__":
    test_exp9_pass4_g4_delegates_canonically_to_pass4_v3()
    test_default_production_sat_stack_is_m03()
    test_l1_temporal_pixel_deduplication_is_causal_and_keeps_latest()
    print("ALL 3 POST-MERGE CLEANUP TESTS PASSED")
