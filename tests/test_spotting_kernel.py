"""Unit, physics-invariance, coupling, and runtime tests for `src/spotting_kernel.py`."""
from __future__ import annotations

import ast
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.pass4_v3 import (
    PASS4V3Config,
    PassabilityStatus,
    UpstreamFront,
    VehicleClass,
    evaluate_pass4_v3_from_observations,
    evaluate_pass4_v3_point,
)
from src.spotting_kernel import (
    FUEL_CLASSES,
    SpottingConfig,
    albini_1983_dmax_m,
    compute_p_ign_base,
    couple_pass4_v3_with_spotting,
    ellis_2015_p_ign,
    evaluate_spotting_batch,
    evaluate_spotting_point,
    sardoy_mu,
    schroeder_1969_p_ign,
    simard_1968_emc_pct,
    simulate_max_spot_distribution_m,
    speer_kappa,
    speer_survival,
)

FORBIDDEN_ADVECTION_NAMES = frozenset({
    "adv_reach",
    "use_directional_advection",
    "advect_horizon_s",
    "propagate_fire_front_upstream",
    "conv_reach",
})


def test_no_internal_advection_or_scipy_dependency():
    src_text = (ROOT / "src/spotting_kernel.py").read_text(encoding="utf-8")
    tree = ast.parse(src_text)
    used_names: set[str] = set()
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used_names.add(node.id)
        elif isinstance(node, ast.Attribute):
            used_names.add(node.attr)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
    assert used_names.isdisjoint(FORBIDDEN_ADVECTION_NAMES)
    assert "scipy" not in imports
    assert "sklearn" not in imports


def test_strict_causality_raises_on_future_observations():
    fire_xy = np.array([[0.0, 0.0], [100.0, 0.0]], dtype=float)
    fire_t_s = np.array([100.0, 500.0], dtype=float)
    road_xy = np.array([[600.0, 0.0]], dtype=float)

    with pytest.raises(ValueError, match="Non-causal"):
        evaluate_spotting_batch(
            road_xy, 400.0, fire_xy, fire_t_s, wind_mps=10.0, wind_from_deg=270.0
        )

    with pytest.raises(ValueError, match="Non-causal"):
        evaluate_spotting_point(
            (600.0, 0.0), 400.0, fire_xy, fire_t_s, wind_mps=10.0, wind_from_deg=270.0
        )

    # Non-strict mode filters future observation and matches manually sliced causal input
    r_filt = evaluate_spotting_batch(
        road_xy, 400.0, fire_xy, fire_t_s, wind_mps=10.0, wind_from_deg=270.0, strict_causality=False
    )
    r_only = evaluate_spotting_batch(
        road_xy, 400.0, fire_xy[:1], fire_t_s[:1], wind_mps=10.0, wind_from_deg=270.0
    )
    assert np.isclose(r_filt.p_spot[0], r_only.p_spot[0], rtol=0.0, atol=1.0e-15)
    assert r_filt.active_sources_count == 1

    # Exact equality t_s == t_eval_s is causal and permitted
    r_eq = evaluate_spotting_point(
        (600.0, 0.0), 500.0, fire_xy, fire_t_s, wind_mps=10.0, wind_from_deg=270.0
    )
    assert r_eq.active_sources_count == 2


@pytest.mark.parametrize("kernel", ["sardoy_lognormal", "speer_exponential"])
def test_downwind_gt_crosswind_gt_upwind_at_equal_distance(kernel: str):
    # Wind FROM west (270 deg) -> blows TO east (+x)
    fire_xy = np.array([[0.0, 0.0]], dtype=float)
    fire_t_s = np.array([0.0], dtype=float)
    cfg = SpottingConfig(kernel=kernel, ember_flux_n0=1.0e-8, kappa_theta_max=6.0)
    for d in (300.0, 800.0, 2000.0):
        pts = np.array([
            [d, 0.0],    # downwind
            [0.0, d],    # crosswind north
            [0.0, -d],   # crosswind south
            [-d, 0.0],   # upwind
        ], dtype=float)
        res = evaluate_spotting_batch(
            pts, 600.0, fire_xy, fire_t_s, wind_mps=12.0, wind_from_deg=270.0, cfg=cfg
        )
        p_dn, p_cn, p_cs, p_up = res.p_spot
        assert p_dn > p_cn > p_up > 0.0, f"{kernel} d={d}: {(p_dn, p_cn, p_up)}"
        assert res.expected_landings[0] > res.expected_landings[1] > res.expected_landings[3] > 0.0
        assert math.isclose(p_cn, p_cs, rel_tol=1.0e-12, abs_tol=1.0e-15)


@pytest.mark.parametrize("kernel", ["sardoy_lognormal", "speer_exponential"])
def test_kernel_2d_normalization_and_calm_wind_isotropy(kernel: str):
    # Integrate expected landings / emitted embers over a fine polar grid -> ~1.0
    cfg = SpottingConfig(kernel=kernel, ember_flux_n0=1.0e-4, use_burnout=False)
    r_edges = np.geomspace(25.0, 15000.0, 220)
    r_mid = 0.5 * (r_edges[:-1] + r_edges[1:])
    dr = np.diff(r_edges)
    n_th = 72
    dth = 2.0 * math.pi / n_th
    thetas = np.linspace(0.0, 2.0 * math.pi, n_th, endpoint=False)
    rr, tt = np.meshgrid(r_mid, thetas, indexing="ij")
    area = (rr * dr[:, None] * dth).ravel()
    pts = np.column_stack([(rr * np.cos(tt)).ravel(), (rr * np.sin(tt)).ravel()])
    res = evaluate_spotting_batch(
        pts,
        0.0,
        np.array([[0.0, 0.0]]),
        np.array([0.0]),
        wind_mps=10.0,
        wind_from_deg=225.0,
        dt_s=100.0,
        cell_area_m2=area,
        fire_area_m2=1000.0,
        fire_intensity_kw_m=10000.0,
        cfg=cfg,
    )
    total_emitted = cfg.ember_flux_n0 * 1000.0 * 100.0
    mass = float(np.sum(res.expected_landings) / total_emitted)
    assert 0.90 <= mass <= 1.02, f"{kernel} integrated mass={mass}"

    # Calm wind U=0 is isotropic
    ring = np.array([[500.0, 0.0], [0.0, 500.0], [-500.0, 0.0], [0.0, -500.0]])
    calm = evaluate_spotting_batch(
        ring, 0.0, np.array([[0.0, 0.0]]), np.array([0.0]), wind_mps=0.0, wind_from_deg=137.0, cfg=cfg
    )
    assert np.allclose(calm.expected_landings, calm.expected_landings[0], rtol=1.0e-12)


@pytest.mark.parametrize("kernel", ["sardoy_lognormal", "speer_exponential"])
@pytest.mark.parametrize("ign_model", ["schroeder", "ellis"])
def test_monotonicity_in_wind_area_intensity_and_fmc(kernel: str, ign_model: str):
    fire_xy = np.array([[0.0, 0.0]], dtype=float)
    fire_t_s = np.array([0.0], dtype=float)
    cfg = SpottingConfig(kernel=kernel, ignition_model=ign_model, ember_flux_n0=1.0e-8)
    # Downwind spotting regime (r = 1200 m > median/scale distance)
    pt = (1200.0, 0.0)

    # 1. Increasing wind speed U -> non-decreasing (strictly increasing) P_spot
    winds = [2.0, 5.0, 10.0, 16.0, 24.0]
    p_w = [
        evaluate_spotting_point(pt, 300.0, fire_xy, fire_t_s, wind_mps=w, wind_from_deg=270.0, cfg=cfg).p_spot
        for w in winds
    ]
    assert all(p_w[i + 1] > p_w[i] for i in range(len(p_w) - 1)), f"{kernel}/{ign_model} p_w={p_w}"

    # 2. Increasing fire area A_s -> strictly increasing P_spot
    areas = [1e4, 5e4, 2e5, 8e5]
    p_a = [
        evaluate_spotting_point(
            pt, 300.0, fire_xy, fire_t_s, wind_mps=12.0, wind_from_deg=270.0, fire_area_m2=a, cfg=cfg
        ).p_spot
        for a in areas
    ]
    assert all(p_a[i + 1] > p_a[i] for i in range(len(p_a) - 1)), f"{kernel}/{ign_model} p_a={p_a}"

    # 3. Increasing fireline intensity I -> strictly increasing P_spot
    intens = [1000.0, 5000.0, 15000.0, 45000.0]
    p_i = [
        evaluate_spotting_point(
            pt, 300.0, fire_xy, fire_t_s, wind_mps=12.0, wind_from_deg=270.0, fire_intensity_kw_m=ib, cfg=cfg
        ).p_spot
        for ib in intens
    ]
    assert all(p_i[i + 1] > p_i[i] for i in range(len(p_i) - 1)), f"{kernel}/{ign_model} p_i={p_i}"

    # 4. Increasing dead FMC -> strictly decreasing P_spot (below M_x = 25%)
    fmcs = [2.0, 5.0, 10.0, 15.0, 20.0]
    p_m = [
        evaluate_spotting_point(
            pt, 300.0, fire_xy, fire_t_s, wind_mps=12.0, wind_from_deg=270.0, fmc_dead_pct=m, cfg=cfg
        ).p_spot
        for m in fmcs
    ]
    assert all(p_m[i + 1] < p_m[i] for i in range(len(p_m) - 1)), f"{kernel}/{ign_model} p_m={p_m}"

    # 5. Also verify Speer survival is strictly increasing in U at all r > 0
    if kernel == "speer_exponential":
        kappas = speer_kappa(np.array(winds), 10000.0, cfg)
        assert np.all(np.diff(kappas) < 0.0)
        for r in (50.0, 500.0, 5000.0):
            surv = speer_survival(r, kappas)
            assert np.all(np.diff(surv) > 0.0)


def test_lfm_receptivity_mask_is_strictly_binary_not_multiplicative():
    fire_xy = np.array([[0.0, 0.0]], dtype=float)
    fire_t_s = np.array([0.0], dtype=float)
    cfg = SpottingConfig(ember_flux_n0=1.0e-3)

    # Varying LFM strictly below extinction (120%) must NOT change P_ign or P_spot
    r_none = evaluate_spotting_point((400.0, 0.0), 100.0, fire_xy, fire_t_s, wind_mps=10.0, wind_from_deg=270.0, lfm_pct=None, cfg=cfg)
    r_60 = evaluate_spotting_point((400.0, 0.0), 100.0, fire_xy, fire_t_s, wind_mps=10.0, wind_from_deg=270.0, lfm_pct=60.0, cfg=cfg)
    r_119 = evaluate_spotting_point((400.0, 0.0), 100.0, fire_xy, fire_t_s, wind_mps=10.0, wind_from_deg=270.0, lfm_pct=119.9, cfg=cfg)
    assert r_none.p_spot > 0.0
    assert r_none.p_spot == r_60.p_spot == r_119.p_spot
    assert r_none.p_ign_base == r_60.p_ign_base == r_119.p_ign_base

    # Above extinction -> exactly 0.0
    r_wet = evaluate_spotting_point((400.0, 0.0), 100.0, fire_xy, fire_t_s, wind_mps=10.0, wind_from_deg=270.0, lfm_pct=120.1, cfg=cfg)
    assert r_wet.p_ign_base == 0.0 and r_wet.p_spot == 0.0

    # Non-receptive surface (e.g., water/rock/asphalt) -> exactly 0.0
    r_nr = evaluate_spotting_point((400.0, 0.0), 100.0, fire_xy, fire_t_s, wind_mps=10.0, wind_from_deg=270.0, is_receptive_fuel=False, cfg=cfg)
    assert r_nr.p_ign_base == 0.0 and r_nr.p_spot == 0.0

    # Dead FMC >= M_x -> exactly 0.0
    r_dmx = evaluate_spotting_point((400.0, 0.0), 100.0, fire_xy, fire_t_s, wind_mps=10.0, wind_from_deg=270.0, fmc_dead_pct=25.0, fuel_class="fine_dead_default", cfg=cfg)
    assert r_dmx.p_ign_base == 0.0 and r_dmx.p_spot == 0.0


def test_schroeder_temperature_term_and_korean_pine_uncertainty_band():
    # Higher fuel temperature lowers Q_ig and increases Schroeder P_ign
    p_cold = float(schroeder_1969_p_ign(6.0, 5.0))
    p_warm = float(schroeder_1969_p_ign(6.0, 35.0))
    assert 0.2 < p_cold < p_warm < 0.9

    # Simard EMC increases with RH and decreases with temperature
    assert float(simard_1968_emc_pct(25.0, 15.0)) < float(simard_1968_emc_pct(25.0, 75.0))
    assert float(simard_1968_emc_pct(35.0, 20.0)) < float(simard_1968_emc_pct(10.0, 20.0))

    # Korean pine explicitly flagged unvalidated with wide band
    kp = FUEL_CLASSES["korean_pinus_densiflora"]
    assert kp.is_validated is False
    assert kp.p_ign_mult_lo < 0.6 and kp.p_ign_mult_hi > 1.4

    # Uncertainty quantiles are strictly ordered q05 <= p_spot <= q95 (or q05 <= q50 <= q95)
    res = evaluate_spotting_point(
        (700.0, 0.0),
        300.0,
        np.array([[0.0, 0.0]]),
        np.array([0.0]),
        wind_mps=12.0,
        wind_from_deg=270.0,
        fuel_class="korean_pinus_densiflora",
        compute_uncertainty=True,
        cfg=SpottingConfig(ember_flux_n0=1.0e-8),
    )
    assert res.p_spot_q05 is not None and res.p_spot_q50 is not None and res.p_spot_q95 is not None
    assert 0.0 <= res.p_spot_q05 <= res.p_spot_q50 <= res.p_spot_q95 <= 1.0
    assert res.p_spot_q95 - res.p_spot_q05 > 0.0


def test_distance_tail_sanity_storey_2020_and_page_2019():
    # Storey et al. (2020a) SE Australia: mean max ~0.9 km, 95th pct ~3.9 km (n~13 spots/fire)
    cfg = SpottingConfig(kernel="sardoy_lognormal", mu_0=5.35, sigma=0.88)
    stats = simulate_max_spot_distribution_m(cfg, n_fires=3000, mean_spots_per_fire=13.0, seed=42)
    assert 400.0 <= stats["mean_m"] <= 2000.0, f"Storey mean max check failed: {stats}"
    assert 1500.0 <= stats["p95_m"] <= 7500.0, f"Storey p95 max check failed: {stats}"

    # Page et al. (2019): max spotting distance increases with fire growth/intensity x wind
    stats_low = simulate_max_spot_distribution_m(
        cfg, n_fires=1500, mean_spots_per_fire=6.0, wind_mps_range=(3.0, 7.0), intensity_kw_m_range=(1500.0, 4000.0), seed=7
    )
    stats_high = simulate_max_spot_distribution_m(
        cfg, n_fires=1500, mean_spots_per_fire=25.0, wind_mps_range=(14.0, 24.0), intensity_kw_m_range=(15000.0, 50000.0), seed=7
    )
    assert stats_high["mean_m"] > 2.0 * stats_low["mean_m"]
    assert stats_high["p95_m"] > 2.0 * stats_low["p95_m"]

    # Albini (1983) surface-fire D_max matches firelab/behave spot.cpp reference table (I=10 MW/m, H=10 m)
    assert abs(float(albini_1983_dmax_m(10.0, 10000.0, 10.0)) - 961.0) < 15.0
    assert abs(float(albini_1983_dmax_m(20.0, 10000.0, 10.0)) - 1465.0) < 15.0
    assert float(albini_1983_dmax_m(0.0, 10000.0, 10.0)) == 0.0


def test_pass4_v3_coupling_exact_civ_van_eng_monotonicity():
    rng = np.random.default_rng(123)
    v3_cfg = PASS4V3Config()
    sp_cfg = SpottingConfig(ember_flux_n0=5.0e-8)
    fire_xy = np.array([[0.0, 0.0], [150.0, 200.0], [-100.0, 150.0]], dtype=float)
    fire_t_s = np.array([0.0, 300.0, 600.0], dtype=float)

    for _ in range(150):
        rx = float(rng.uniform(-400.0, 3000.0))
        ry = float(rng.uniform(-1000.0, 1000.0))
        t_eval = float(rng.uniform(600.0, 5000.0))
        ws = float(rng.uniform(0.0, 25.0))
        wd = float(rng.uniform(0.0, 360.0))
        fmc = float(rng.uniform(2.0, 28.0))
        sp = evaluate_spotting_point(
            (rx, ry), t_eval, fire_xy, fire_t_s,
            wind_mps=ws, wind_from_deg=wd, fmc_dead_pct=fmc,
            compute_uncertainty=True, cfg=sp_cfg,
        )
        evs = {}
        for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG):
            base = evaluate_pass4_v3_from_observations(
                (rx, ry), t_eval, fire_xy, fire_t_s,
                local_wind_mps=ws, local_wind_from_deg=wd,
                upstream_mode="none", vehicle_class=vc, cfg=v3_cfg,
            )
            evs[vc.name] = couple_pass4_v3_with_spotting(
                base, sp.p_spot, p_spot_q05=sp.p_spot_q05, p_spot_q95=sp.p_spot_q95
            )
        pc, pv, pe = evs["CIV"].p_passable_total, evs["VAN"].p_passable_total, evs["ENG"].p_passable_total
        assert pc <= pv + 1.0e-12 and pv <= pe + 1.0e-12
        # Exact multiplicative formula check
        assert math.isclose(pc, evs["CIV"].p_passable_v3 * (1.0 - sp.p_spot), abs_tol=1.0e-12)
        # Blocked monotonicity: ENG blocked => VAN blocked => CIV blocked
        if evs["ENG"].blocked:
            assert evs["VAN"].blocked and evs["CIV"].blocked
        if evs["VAN"].blocked:
            assert evs["CIV"].blocked
        # Speed monotonicity
        assert evs["CIV"].speed_factor <= evs["VAN"].speed_factor + 1.0e-12
        assert evs["VAN"].speed_factor <= evs["ENG"].speed_factor + 1.0e-12

    # Unobserved telemetry stays UNKNOWN_UNOBSERVED and blocked with human review
    empty_front = UpstreamFront.empty(1000.0)
    unobs_base = evaluate_pass4_v3_point((500.0, 0.0), 1000.0, empty_front, wind_mps=10.0, wind_from_deg=270.0)
    coupled_unobs = couple_pass4_v3_with_spotting(unobs_base, 0.25)
    assert coupled_unobs.blocked is True
    assert coupled_unobs.status == PassabilityStatus.UNKNOWN_UNOBSERVED
    assert coupled_unobs.requires_human_review is True


def test_single_core_runtime_43826_edges_under_10s():
    """Hard Gate (c): 43,826 edges (Uiseong-Andong scale) <= 10.0 s on 1 CPU core."""
    env = dict(os.environ)
    for k in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        env[k] = "1"
    code = f"""
import sys, time, numpy as np
sys.path.insert(0, {str(ROOT)!r})
from src.spotting_kernel import SpottingConfig, evaluate_spotting_batch
rng = np.random.default_rng(0)
road_xy = rng.uniform(0.0, 27000.0, size=(43826, 2))
fire_xy = rng.uniform(5000.0, 18000.0, size=(400, 2))
fire_t = rng.uniform(0.0, 3600.0, size=(400,))
cfg = SpottingConfig(kernel="sardoy_lognormal", max_range_m=None)
# Warmup
_ = evaluate_spotting_batch(road_xy[:1000], 3600.0, fire_xy, fire_t, wind_mps=12.0, wind_from_deg=270.0, cfg=cfg)
t0 = time.perf_counter()
res = evaluate_spotting_batch(road_xy, 3600.0, fire_xy, fire_t, wind_mps=12.0, wind_from_deg=270.0, compute_uncertainty=False, cfg=cfg)
dt_det = time.perf_counter() - t0
t1 = time.perf_counter()
res_uq = evaluate_spotting_batch(road_xy, 3600.0, fire_xy, fire_t, wind_mps=12.0, wind_from_deg=270.0, compute_uncertainty=True, cfg=cfg)
dt_uq = time.perf_counter() - t1
assert res.p_spot.shape == (43826,) and np.all(np.isfinite(res.p_spot))
assert res_uq.p_spot_q95.shape == (43826,)
print(f"{{dt_det:.4f}} {{dt_uq:.4f}}")
"""
    proc = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    dt_det, dt_uq = map(float, proc.stdout.strip().split())
    assert dt_det <= 10.0, f"1-core runtime (no UQ) exceeded 10.0 s: {dt_det:.3f} s"
    assert dt_uq <= 10.0, f"1-core runtime (with UQ) exceeded 10.0 s: {dt_uq:.3f} s"
