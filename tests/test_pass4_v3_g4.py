"""Unit and physics-invariance tests for opt-in PASS-4 v3 G4 radiant-heat mode."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.pass4_v3 import (
    G4_ASYMMETRIC_AVOID_P_THRESHOLD,
    P_PASSABLE_BLOCK_THRESHOLD,
    Q_CRIT_G4_PHYSICAL_KW_M2,
    Q_CRIT_KW_M2,
    PASS4V3Config,
    PassabilityStatus,
    VehicleClass,
    evaluate_pass4_v3_point,
    propagate_fire_front_upstream,
    solid_flame_radiant_flux_vec,
    tilted_wide_radiant_flux_vec,
)

FORBIDDEN_V3_EVAL_NAMES = frozenset({
    "adv_reach",
    "use_directional_advection",
    "advect_horizon_s",
    "conv_reach",
    "CONV_REACH_MULT",
    "CONVECTIVE_ATTACH_LF_MULT",
})


def test_g4_preserves_v3_ast_decoupling():
    import ast

    tree = ast.parse((ROOT / "src/pass4_v3.py").read_text(encoding="utf-8"))
    targets = {"PASS4V3Config", "evaluate_pass4_v3_point", "compute_d_therm_v3"}
    found: set[str] = set()
    violations: list[tuple[str, str]] = []
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef)) and node.name in targets:
            found.add(node.name)
            for sub in ast.walk(node):
                if isinstance(sub, ast.Name) and sub.id in FORBIDDEN_V3_EVAL_NAMES:
                    violations.append((node.name, sub.id))
                elif isinstance(sub, ast.Attribute) and sub.attr in FORBIDDEN_V3_EVAL_NAMES:
                    violations.append((node.name, sub.attr))
    assert found == targets
    assert violations == [], f"AST decoupling violations: {violations}"


def test_default_config_preserves_legacy_behavior_bit_for_bit():
    cfg_default = PASS4V3Config()
    assert cfg_default.use_tilted_wide_flame is False
    assert cfg_default.q_crit_for(VehicleClass.CIV) == Q_CRIT_KW_M2[VehicleClass.CIV]
    assert cfg_default.q_crit_for(VehicleClass.VAN) == Q_CRIT_KW_M2[VehicleClass.VAN]
    assert cfg_default.q_crit_for(VehicleClass.ENG) == Q_CRIT_KW_M2[VehicleClass.ENG]
    assert cfg_default.p_passable_avoid_threshold == P_PASSABLE_BLOCK_THRESHOLD

    cfg_explicit_legacy = PASS4V3Config(
        q_crit_civ_kw_m2=Q_CRIT_KW_M2[VehicleClass.CIV],
        q_crit_van_kw_m2=Q_CRIT_KW_M2[VehicleClass.VAN],
        q_crit_eng_kw_m2=Q_CRIT_KW_M2[VehicleClass.ENG],
        use_tilted_wide_flame=False,
        p_passable_avoid_threshold=P_PASSABLE_BLOCK_THRESHOLD,
    )
    front = propagate_fire_front_upstream(
        np.array([[0.0, 0.0]]), np.array([0.0]), 300.0,
        mode="none", fire_radius_m=np.array([50.0]),
    )
    for d in (80.0, 150.0, 250.0, 450.0):
        for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG):
            e0 = evaluate_pass4_v3_point(
                (d, 0.0), 300.0, front, wind_mps=12.0, wind_from_deg=270.0,
                vehicle_class=vc, cfg=cfg_default,
            )
            e1 = evaluate_pass4_v3_point(
                (d, 0.0), 300.0, front, wind_mps=12.0, wind_from_deg=270.0,
                vehicle_class=vc, cfg=cfg_explicit_legacy,
            )
            assert e0 == e1


def test_g4_config_validation_and_preset():
    cfg_g4 = PASS4V3Config.g4_asymmetric_physical()
    assert cfg_g4.use_tilted_wide_flame is True
    assert cfg_g4.q_crit_for(VehicleClass.CIV) == Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.CIV] == 2.5
    assert cfg_g4.q_crit_for(VehicleClass.VAN) == Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.VAN] == 7.0
    assert cfg_g4.q_crit_for(VehicleClass.ENG) == Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.ENG] == 12.5
    assert cfg_g4.p_passable_avoid_threshold == G4_ASYMMETRIC_AVOID_P_THRESHOLD == 0.70

    with pytest.raises(ValueError, match="CIV <= VAN <= ENG"):
        PASS4V3Config(q_crit_civ_kw_m2=10.0, q_crit_van_kw_m2=7.0, q_crit_eng_kw_m2=12.5)
    with pytest.raises(ValueError, match="CIV <= VAN <= ENG"):
        PASS4V3Config(q_crit_civ_kw_m2=0.0)
    with pytest.raises(ValueError, match="p_passable_avoid_threshold"):
        PASS4V3Config(p_passable_block_threshold=0.50, p_passable_avoid_threshold=0.40)


def test_tilted_wide_flux_dominates_vertical_planar_flux():
    d = np.array([15.0, 30.0, 60.0, 120.0, 250.0], dtype=float)
    lf = np.array([6.0, 10.0, 15.0, 20.0, 25.0], dtype=float)
    wf_g4 = np.maximum(100.0, 5.0 * lf)
    wf_legacy = np.maximum(20.0, 3.5 * lf)
    tilt = np.array([25.0, 30.0, 35.0, 40.0, 45.0], dtype=float)

    q_vert_same_w = solid_flame_radiant_flux_vec(d, lf, wf_g4, flame_temp_k=1200.0, emissivity=0.94)
    q_vert_legacy = solid_flame_radiant_flux_vec(d, lf, wf_legacy, flame_temp_k=1200.0, emissivity=0.94)
    q_tilt = tilted_wide_radiant_flux_vec(d, lf, wf_g4, tilt_deg=tilt, flame_temp_k=1200.0, emissivity=0.94)
    assert np.all(q_tilt >= q_vert_same_w - 1e-12)
    assert np.all(q_tilt > q_vert_legacy)

    # Near-field tilt strictly increases flux even at identical front width
    q_near_v = solid_flame_radiant_flux_vec(np.array([10.0]), np.array([15.0]), np.array([100.0]), flame_temp_k=1200.0, emissivity=0.94)
    q_near_t = tilted_wide_radiant_flux_vec(np.array([10.0]), np.array([15.0]), np.array([100.0]), tilt_deg=np.array([30.0]), flame_temp_k=1200.0, emissivity=0.94)
    assert float(q_near_t[0]) > float(q_near_v[0])

    # Zero tilt matches vertical planar flux identically
    q_zero = tilted_wide_radiant_flux_vec(d, lf, wf_g4, tilt_deg=np.zeros_like(tilt), flame_temp_k=1200.0, emissivity=0.94)
    assert np.allclose(q_zero, q_vert_same_w, atol=1e-12)


def test_g4_strict_class_monotonicity_across_regimes():
    front = propagate_fire_front_upstream(
        np.array([[0.0, 0.0]]), np.array([0.0]), 300.0,
        mode="none", fire_radius_m=np.array([40.0]),
    )
    for vh, is_crown in ((4.0, False), (15.0, True)):
        cfg_g4 = PASS4V3Config.g4_asymmetric_physical(vh_default_m=vh, is_crown_fire=is_crown)
        for wind in (0.0, 10.0, 28.5):
            for slope in (0.0, 25.0):
                for d in (60.0, 120.0, 200.0, 350.0, 600.0):
                    ps = [
                        evaluate_pass4_v3_point(
                            (d, 0.0), 300.0, front,
                            wind_mps=wind, wind_from_deg=270.0,
                            road_slope_pct=slope, vehicle_class=vc, cfg=cfg_g4,
                        ).p_passable
                        for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG)
                    ]
                    assert ps[0] <= ps[1] + 1e-12 <= ps[2] + 2e-12, (
                        f"Monotonicity violated for vh={vh}, wind={wind}, slope={slope}, d={d}: {ps}"
                    )


def test_g4_catches_low_canopy_radiant_heat_false_negative():
    # Low-canopy high-wind surface fire (Lahaina-like regime: VH=4m, wind=28.5 m/s, smoke off to isolate thermal)
    front = propagate_fire_front_upstream(
        np.array([[0.0, 0.0]]), np.array([0.0]), 300.0,
        mode="none", fire_radius_m=np.array([40.0]),
    )
    cfg_g0 = PASS4V3Config(vh_default_m=4.0, is_crown_fire=False, use_smoke=False)
    cfg_g4 = PASS4V3Config.g4_asymmetric_physical(vh_default_m=4.0, is_crown_fire=False, use_smoke=False)

    # At front_dist = 120 m (road at x = 160 m):
    # G0 SSD = 8 * 4 * 3 = 96 m (< 120 m) and narrow vertical flux is well below 7.0 kW/m^2 -> G0 misses it (OPEN)
    # G4 tilted-wide flux + 2.5 kW/m^2 CIV limit hard-blocks the radiant hazard.
    e0 = evaluate_pass4_v3_point(
        (160.0, 0.0), 300.0, front, wind_mps=28.5, wind_from_deg=270.0,
        vehicle_class=VehicleClass.CIV, cfg=cfg_g0,
    )
    e4 = evaluate_pass4_v3_point(
        (160.0, 0.0), 300.0, front, wind_mps=28.5, wind_from_deg=270.0,
        vehicle_class=VehicleClass.CIV, cfg=cfg_g4,
    )
    assert e0.blocked is False
    assert e4.radiant_flux_kw_m2 > e0.radiant_flux_kw_m2
    assert e4.p_passable < e0.p_passable
    assert e4.blocked is True

    # At front_dist = 130 m (road at x = 170 m):
    # G0 is comfortably open (p=0.743), while G4 flags the asymmetric [0.50, 0.70) avoidance band.
    e4_avoid = evaluate_pass4_v3_point(
        (170.0, 0.0), 300.0, front, wind_mps=28.5, wind_from_deg=270.0,
        vehicle_class=VehicleClass.CIV, cfg=cfg_g4,
    )
    assert e4_avoid.blocked is False
    assert 0.50 <= e4_avoid.p_passable < 0.70
    assert e4_avoid.requires_human_review is True


def test_g4_asymmetric_avoidance_band_flags_review_without_hard_blocking():
    # Verify there exists a physical standoff distance where G4 keeps blocked=False (last-exit reachability)
    # while p_passable is in [0.50, 0.70) and requires_human_review=True, and further out review clears.
    front = propagate_fire_front_upstream(
        np.array([[0.0, 0.0]]), np.array([0.0]), 300.0,
        mode="none", fire_radius_m=np.array([40.0]),
    )
    cfg_g4 = PASS4V3Config.g4_asymmetric_physical(vh_default_m=4.0, is_crown_fire=False, use_smoke=False)

    in_avoid_band = []
    clearly_open = []
    for d in np.linspace(120.0, 600.0, 97):
        ev = evaluate_pass4_v3_point(
            (float(d), 0.0), 300.0, front, wind_mps=28.5, wind_from_deg=270.0,
            vehicle_class=VehicleClass.CIV, cfg=cfg_g4,
        )
        if 0.50 <= ev.p_passable < 0.70:
            assert ev.blocked is False
            assert ev.requires_human_review is True
            assert ev.status == PassabilityStatus.OPEN
            in_avoid_band.append(ev)
        elif ev.p_passable > 0.70:
            assert ev.blocked is False
            assert ev.requires_human_review is False
            clearly_open.append(ev)

    assert len(in_avoid_band) > 0, "Expected standoff band with 0.50 <= p_passable < 0.70"
    assert len(clearly_open) > 0, "Expected far-field standoff band with p_passable > 0.70"
