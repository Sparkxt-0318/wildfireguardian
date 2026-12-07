"""Unit and audit-consistency tests for narrowed Experiment V (Parts 4a-4d)."""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.run_exp5_fuel_physics_audit import generate_audit_markdown  # noqa: E402
from src import korean_fuel_physics as kfp  # noqa: E402


def _quadrature_planar_vf(d_m: float, height_m: float, width_m: float, zr_m: float, n: int = 96) -> float:
    """Direct 2-D Gauss-Legendre numerical integration of the exact planar diffuse view factor."""
    xi, wi = np.polynomial.legendre.leggauss(n)
    xs = 0.5 * width_m * xi  # [-W/2, +W/2]
    wx = 0.5 * width_m * wi
    zs = 0.5 * height_m * (xi + 1.0)  # [0, H]
    wz = 0.5 * height_m * wi
    X, Z = np.meshgrid(xs, zs, indexing="ij")
    WX, WZ = np.meshgrid(wx, wz, indexing="ij")
    r2 = d_m ** 2 + X ** 2 + (Z - zr_m) ** 2
    integrand = (d_m ** 2) / (math.pi * (r2 ** 2))
    return float(np.sum(WX * WZ * integrand))


@pytest.mark.parametrize(
    "d_m,h_m,w_m,zr_m",
    [
        (10.0, 5.0, 20.0, 1.5),
        (30.0, 15.0, 20.0, 1.5),
        (25.0, 20.0, 375.0, 1.0),
        (5.0, 2.5, 8.75, 1.0),
        (100.0, 30.0, 375.0, 1.5),
    ],
)
def test_planar_view_factor_matches_2d_gauss_quadrature(d_m: float, h_m: float, w_m: float, zr_m: float) -> None:
    vf_analytic = kfp.planar_view_factor(d_m, h_m, w_m, receiver_height_m=zr_m)
    vf_numeric = _quadrature_planar_vf(d_m, h_m, w_m, zr_m)
    assert abs(vf_analytic - vf_numeric) < 1e-6


def test_butler_cohen_radiative_benchmark() -> None:
    bm = kfp.verify_butler_cohen_benchmark()
    assert bm["passed_5pct_prop_rule"] is True
    assert bm["max_rel_err_prop_vs_4L"] < 0.02
    assert abs(bm["emissive_power_1200K_kw_m2"] - 117.58) < 0.02
    for row in bm["rows"]:
        assert 3.9 <= row["prop_3p5L_d7_over_L"] <= 4.1
        assert row["long375m_d7_m"] > row["fixed20m_d7_m"]


def test_opened_usfs_manual_numerical_checks() -> None:
    # Scott & Reinhardt (2001, Fig. 4 caption p. 14): CBH=3 m, FMC=100% -> I_0 ~ 875 kW/m, L_f ~ 1.7 m
    i0 = kfp.van_wagner_crown_initiation_kw_m(3.0, 100.0)
    assert abs(i0 - 875.2) < 1.0
    assert abs(kfp.byram_flame_length_m(i0) - 1.75) < 0.05

    # Rothermel (1991, p. 11) & Andrews & Rothermel (1982, Table 1):
    # I = 1,000 Btu/ft/s = 3,461.5 kW/m -> Byram ~11 ft (3.35 m), Thomas ~20 ft (6.10 m)
    lf_byr = kfp.byram_flame_length_m(kfp.I_DIRECT_ATTACK_USFS_KW_M)
    lf_tho = kfp.thomas_crown_flame_length_m(kfp.I_DIRECT_ATTACK_USFS_KW_M)
    assert abs(lf_byr - 11.0 * 0.3048) < 0.15
    assert abs(lf_tho - 20.0 * 0.3048) < 0.05

    # Rothermel (1972, Eq. 29 p. 26) moisture damping boundary & monotonicity
    assert abs(kfp.rothermel_moisture_damping(0.0, 0.30) - 1.0) < 1e-12
    assert abs(kfp.rothermel_moisture_damping(0.30, 0.30) - 0.0) < 1e-12
    m6 = kfp.rothermel_moisture_spread_multiplier(0.06, m_x=0.35)
    m10 = kfp.rothermel_moisture_spread_multiplier(0.10, m_x=0.35)
    m15 = kfp.rothermel_moisture_spread_multiplier(0.15, m_x=0.35)
    assert m6 > m10 > m15 > 0.0
    assert abs(m10 - 1.0) < 1e-12


def test_opened_korean_field_data_reproduction() -> None:
    # Won et al. (2006, Table 8 p. 315) Uiseong-gun surface fuel loads (catching p. 305 abstract 1.01 typo)
    pin = kfp.KOREAN_FUEL_STANDS["PINUS_DENSIFLORA"]
    mix = kfp.KOREAN_FUEL_STANDS["MIXED_STAND"]
    oak = kfp.KOREAN_FUEL_STANDS["QUERCUS_BROADLEAF"]
    assert pin.w_s_bounds_kg_m2 == (0.765, 0.862, 1.099)
    assert mix.w_s("central") == 0.917
    assert oak.w_s("central") == 1.101  # Table 8 p. 315: 11.01 t/ha (NOT abstract print typo 1.01 t/ha)

    # Song et al. (2026, Tables 1 & 3) national mean DBH=18.1 cm, 1392 trees/ha, TH=11.1, CBH=5.2 -> CL=5.9 m
    w_tree_05 = kfp.song2026_crown_fuel_tree_kg(18.1, include_05_to_10_cm=False)
    w_stand_05 = w_tree_05 * 1392.0 / 10000.0
    cbd_05 = w_stand_05 / (11.1 - 5.2)
    assert abs(w_stand_05 - pin.w_c("central")) < 0.002
    assert abs(cbd_05 - pin.cbd("central")) < 0.002


def test_stand_radiation_physical_monotonicity() -> None:
    for sid in kfp.ORDERED_STAND_IDS:
        r_lo = kfp.evaluate_stand_fire_and_radiation(sid, 0.06, 0.50, bound="low")
        r_md = kfp.evaluate_stand_fire_and_radiation(sid, 0.06, 0.50, bound="central")
        r_hi = kfp.evaluate_stand_fire_and_radiation(sid, 0.06, 0.50, bound="high")
        assert r_lo.i_byram_kw_m <= r_md.i_byram_kw_m <= r_hi.i_byram_kw_m
        assert r_md.q_10m_kw_m2 > r_md.q_30m_kw_m2 > r_md.q_100m_kw_m2 > 0.0
        assert r_md.d_safe_crew_7kw_m > r_md.d_safe_van_12kw_m

        # Flame temperature monotonicity across opened bounds (1078, 1200, 1400 K)
        t_lo = kfp.evaluate_stand_fire_and_radiation(sid, 0.06, 0.50, flame_temp_k=kfp.FLAME_TEMP_LOW_K)
        t_hi = kfp.evaluate_stand_fire_and_radiation(sid, 0.06, 0.50, flame_temp_k=kfp.FLAME_TEMP_HIGH_K)
        assert t_lo.d_safe_crew_7kw_m < r_md.d_safe_crew_7kw_m < t_hi.d_safe_crew_7kw_m


def test_citation_hygiene_and_audit_doc_sync() -> None:
    src_text = (ROOT / "src" / "korean_fuel_physics.py").read_text(encoding="utf-8")
    # Vague / unverified citations flagged in Correction Note 4b must not exist in code
    for forbidden in (
        "Yoon, S.-H.",
        "Kim et al. (2020",
        "J. Korean Soc. Hazard Mitig.",
        "NIFoS Korean Fuel Models",
        "Agee & Skinner",
        "AS 3959",
    ):
        assert forbidden not in src_text

    # Unsourced constant Q_VAN_CRIT_KW_M2 must be explicitly tagged UNSOURCED
    assert "Q_VAN_CRIT_KW_M2 = 12.0" in src_text
    assert "UNSOURCED" in [ln for ln in src_text.splitlines() if "Q_VAN_CRIT_KW_M2 = 12.0" in ln][0]

    # Narrowed scope boundary: no invented src/nifos_adapter.py
    assert not (ROOT / "src" / "nifos_adapter.py").exists()

    # Audit document must match deterministic generator byte-for-byte (line numbers in sync!)
    audit_path = ROOT / "EXPERIMENT_V_FUEL_PHYSICS_AUDIT.md"
    assert audit_path.exists()
    assert audit_path.read_text(encoding="utf-8") == generate_audit_markdown()

    # REFERENCES_CHECK.md must list 12 opened sources with valid 64-hex SHA-256 hashes
    ref_text = (ROOT / "REFERENCES_CHECK.md").read_text(encoding="utf-8")
    shas = re.findall(r"`([0-9a-f]{64})`", ref_text)
    assert len(shas) == 12
    assert (ROOT / "NEEDS.md").exists()
