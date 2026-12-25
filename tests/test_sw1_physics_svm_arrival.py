"""Behavior-level & counterexample tests for Sub-Swarm 1 arrival-time estimators.

Follows principle-test-behavior-not-implementation: tests observable contracts
(exact RBF parity, root accuracy, zero IR leakage, 1-Lipschitz Theorem 1 safety,
determinism, and real-data sanity invariants) rather than private internals.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pytest
from sklearn.svm import SVC

from src.sw1_physics_ops import (
    build_anisotropic_eikonal_graph,
    compute_downwind_spotting_field,
    multi_source_eikonal_arrival,
)
from src.sw1_physics_svm_arrival import (
    ArrivalPrediction,
    FarguellSVM2021,
    FireDataset,
    SW1PhysicsArrival,
    _earliest_root_from_decision_volume,
    evaluate_arrival_against_ir,
    get_arena_models,
    load_fire_dataset,
    verify_1_lipschitz_leave_by_propagation,
)


def _make_minimal_fire(seed: int = 0) -> FireDataset:
    """Minimal self-contained grid fixture for unit-testing mathematical invariants only."""
    rng = np.random.default_rng(seed)
    ny, nx = 24, 24
    dx = 250.0
    x0, y_top = 0.0, ny * dx
    t0 = 1_600_000_000.0
    t_end = t0 + 5 * 86400.0

    # Synthetic spreading circular disk ONLY for mathematical unit-test contract verification
    gx = x0 + (np.arange(nx) + 0.5) * dx
    gy = y_top - (np.arange(ny) + 0.5) * dx
    xx, yy = np.meshgrid(gx, gy)
    cx, cy = 3000.0, 3000.0
    dist = np.hypot(xx - cx, yy - cy)

    ir_times = np.array([t0 + d * 86400.0 for d in (1, 2, 3, 4, 5)], dtype=np.float64)
    ir_masks = np.stack([(dist <= 400.0 * d).astype(np.uint8) for d in (1, 2, 3, 4, 5)], axis=0)
    ir_areas = np.array([float(m.sum() * dx * dx / 1e6) for m in ir_masks], dtype=np.float64)

    # Fire detections near expanding front
    px, py, pt, pconf, pfrp = [], [], [], [], []
    for d in (1, 2, 3, 4, 5):
        ang = rng.uniform(0, 2 * np.pi, size=18)
        rad = rng.uniform(0.0, 400.0 * d, size=18)
        px.append(cx + rad * np.cos(ang))
        py.append(cy + rad * np.sin(ang))
        pt.append(np.full(18, t0 + d * 86400.0))
        pconf.append(np.full(18, 90.0))
        pfrp.append(np.full(18, 45.0))
    px_a = np.concatenate(px)
    py_a = np.concatenate(py)
    pt_a = np.concatenate(pt)
    pc_a = np.concatenate(pconf).astype(np.float32)
    pf_a = np.concatenate(pfrp).astype(np.float32)

    # MODIS 1 km FireMask: 5 = clear outside current disk, 8 = fire inside disk
    n_days = 6
    day_s = np.array([t0 + i * 86400.0 for i in range(n_days)], dtype=np.float64)
    ny_m, nx_m = ny // 4, nx // 4
    m_mask = np.full((n_days, ny_m, nx_m), 5, dtype=np.uint8)
    for d_i in range(n_days):
        for r in range(ny_m):
            for c in range(nx_m):
                mx = x0 + (c + 0.5) * (4 * dx)
                my = y_top - (r + 0.5) * (4 * dx)
                if np.hypot(mx - cx, my - cy) <= 400.0 * d_i + 300.0:
                    m_mask[d_i, r, c] = 8

    # Water strip on far right columns (nx-2:nx)
    water = np.zeros((ny, nx), dtype=np.uint8)
    water[:, -2:] = 1

    era_t = np.linspace(t0 - 86400.0, t_end + 86400.0, 168)
    return FireDataset(
        fire_id="unit_fixture",
        cohort="unit",
        year=2020,
        epsg=32611,
        x0=x0, y_top=y_top, dx=dx, nx=nx, ny=ny,
        t_start_s=t0, t_end_s=t_end, t_active_end_s=t_end, idx99=4,
        ir_times_s=ir_times, ir_areas_km2=ir_areas, ir_masks=ir_masks,
        polar_x=px_a, polar_y=py_a, polar_t=pt_a, polar_conf=pc_a, polar_frp=pf_a,
        polar_res_m=np.full(px_a.shape, 375.0, dtype=np.float32),
        polar_sid=np.ones(px_a.shape, dtype=np.uint8),
        geo_x=np.zeros(0), geo_y=np.zeros(0), geo_t=np.zeros(0),
        geo_conf=np.zeros(0, dtype=np.float32), geo_frp=np.zeros(0, dtype=np.float32),
        geo_res_m=np.zeros(0, dtype=np.float32),
        modis_day_s=day_s, modis_terra_mask=m_mask, modis_aqua_mask=m_mask,
        water_mask=water,
        dem_m=np.zeros((ny, nx), dtype=np.float32),
        slope_rad=np.zeros((ny, nx), dtype=np.float32),
        uphill_x=np.zeros((ny, nx), dtype=np.float32),
        uphill_y=np.zeros((ny, nx), dtype=np.float32),
        era5_t_s=era_t,
        era5_ws_mps=np.full(era_t.shape, 8.0, dtype=np.float32),
        era5_wd_deg=np.full(era_t.shape, 270.0, dtype=np.float32),  # blowing east
        era5_rh_pct=np.full(era_t.shape, 18.0, dtype=np.float32),
        era5_temp_c=np.full(era_t.shape, 32.0, dtype=np.float32),
        spot_islands=[],
    )


def test_separable_rbf_exact_machine_parity_with_sklearn() -> None:
    rng = np.random.default_rng(11)
    X = rng.uniform(0.0, 1.0, size=(100, 3))
    y = np.where(X[:, 0] + X[:, 1] - X[:, 2] > 0.45, 1, -1)
    sw = rng.uniform(0.2, 4.0, size=100)
    gamma = 3.1
    clf = SVC(C=1.0, kernel="rbf", gamma=gamma).fit(X, y, sample_weight=sw)
    sv, dw, b = clf.support_vectors_, clf.dual_coef_[0], float(clf.intercept_[0])
    grid_xy = rng.uniform(0.0, 1.0, size=(40, 2))
    t_mesh = np.linspace(0.0, 1.0, 12)
    W_t = dw[:, None] * np.exp(-gamma * (sv[:, 2:3] - t_mesh[None, :]) ** 2)
    d2_sp = np.maximum(
        0.0,
        np.sum(grid_xy ** 2, axis=1, keepdims=True)
        + np.sum(sv[:, :2] ** 2, axis=1)[None, :]
        - 2.0 * (grid_xy @ sv[:, :2].T),
    )
    f_sep = np.exp(-gamma * d2_sp) @ W_t + b
    pts = np.array([[gx, gy, t] for gx, gy in grid_xy for t in t_mesh])
    f_ref = clf.decision_function(pts).reshape(40, 12)
    assert float(np.max(np.abs(f_sep - f_ref))) < 1e-11


def test_earliest_root_extractor_handles_multi_root_and_unburned() -> None:
    t_m = np.linspace(0.0, 10.0, 60)
    # Cell 0: negative -> positive at 2.3 -> negative at 6.7 (multi-root like Farguell Fig 4)
    # Cell 1: always negative -> +inf
    # Cell 2: already positive at t=0 -> 0.0
    f0 = -(t_m - 2.3) * (t_m - 6.7)
    f1 = np.full_like(t_m, -1.5)
    f2 = np.full_like(t_m, 2.0)
    vol = np.stack([f0, f1, f2], axis=0).reshape(1, 3, -1)
    roots = _earliest_root_from_decision_volume(vol, t_m, threshold=0.0, use_cubic_spline=True)
    assert abs(float(roots[0, 0]) - 2.3) < 1e-5
    assert np.isinf(roots[0, 1]) and roots[0, 1] > 0
    assert float(roots[0, 2]) == pytest.approx(0.0)


def test_farguell_baseline_zero_ir_leakage_and_determinism() -> None:
    fire_a = _make_minimal_fire(seed=3)
    fire_b = _make_minimal_fire(seed=3)
    # Adversarially invert IR masks on fire_b; model must NOT read IR masks
    fire_b.ir_masks = (1 - fire_b.ir_masks).astype(np.uint8)
    fire_b.ir_areas_km2 = np.full_like(fire_b.ir_areas_km2, 99999.0)

    model = FarguellSVM2021(include_geo=False, kc_grid=(1e4, 1e5), kgamma_grid=(0.15, 0.4), n_time_mesh=24, seed=42)
    p_a = model.predict(fire_a)
    p_b = model.predict(fire_b)
    assert np.array_equal(p_a.t_arrival_s, p_b.t_arrival_s)
    assert int(np.isnan(p_a.t_arrival_s).sum()) == 0
    ev = evaluate_arrival_against_ir(fire_a, p_a)
    assert ev["SC"] > 0.50


def test_1_lipschitz_leave_by_passes_safe_and_rejects_unsafe_counterexample() -> None:
    edges = [(0, 1), (1, 2), (0, 2), (2, 3)]
    d_e = np.array([120.0, 150.0, 200.0, 100.0])
    t_true = np.array([1000.0, 1300.0, 950.0, 1400.0])
    t_low_safe = np.array([800.0, 1100.0, 820.0, 1250.0])
    res = verify_1_lipschitz_leave_by_propagation(t_true, t_low_safe, d_e, edges, {3}, 4)
    assert res["lipschitz_1_holds"] is True
    assert res["unsafe_overestimates"] == 0

    # Counterexample: unsafe overestimate T_low > T_true must raise AssertionError
    t_low_unsafe = t_true.copy()
    t_low_unsafe[1] = 1500.0
    with pytest.raises(AssertionError):
        verify_1_lipschitz_leave_by_propagation(t_true, t_low_unsafe, d_e, edges, {3}, 4)


def test_sw1_winner_and_arena_zero_ir_leakage_and_interval_nesting() -> None:
    """Adversarially corrupting test_fire IR masks, timestamps, and spot islands must yield bit-identical outputs."""
    tr0 = _make_minimal_fire(seed=1)
    tr0.fire_id = "unit_tr_0"
    tr1 = _make_minimal_fire(seed=2)
    tr1.fire_id = "unit_tr_1"
    tr = [tr0, tr1]
    te_clean = _make_minimal_fire(seed=7)
    te_clean.fire_id = "unit_te"
    te_corrupt = _make_minimal_fire(seed=7)
    te_corrupt.fire_id = "unit_te"
    te_corrupt.ir_masks = (1 - te_corrupt.ir_masks).astype(np.uint8)
    te_corrupt.ir_times_s = te_corrupt.ir_times_s + 999_999.0
    te_corrupt.ir_areas_km2 = np.full_like(te_corrupt.ir_areas_km2, 123456.0)
    te_corrupt.spot_islands = [{"ys": [0], "xs": [0], "t_prev_s": 0.0, "t_ir_s": 1.0, "jump_dist_m": 2000.0}]

    models = get_arena_models()
    for name in ("cand_a_piek_svm", "cand_b_jump_rkhs", "cand_c_conformal", "sw1_physics_arrival"):
        p1 = models[name](tr, te_clean)
        p2 = models[name](tr, te_corrupt)
        assert np.array_equal(p1.t_arrival_s, p2.t_arrival_s), f"IR leakage detected in {name}"
        assert int(np.isnan(p1.t_arrival_s).sum()) == 0, f"NaN output in {name}"
        # Water cells (columns -2:) must remain strictly unburned (+inf)
        assert np.all(np.isinf(p1.t_arrival_s[:, -2:])), f"Water exclusion violated in {name}"
        if p1.t_low_s is not None and p1.t_high_s is not None:
            assert np.array_equal(p1.t_low_s, p2.t_low_s), f"T_low IR leakage in {name}"
            assert np.array_equal(p1.t_high_s, p2.t_high_s), f"T_high IR leakage in {name}"
            assert np.all(np.isinf(p1.t_low_s[:, -2:])), f"T_low water exclusion violated in {name}"
            # Strict conformal interval nesting: T_low <= T_hat <= T_high everywhere (including +inf)
            assert np.all(p1.t_low_s <= p1.t_arrival_s + 1e-6), f"T_low > T_hat in {name}"
            assert np.all(p1.t_arrival_s <= p1.t_high_s + 1e-6), f"T_hat > T_high in {name}"


def test_lofo_cache_fingerprints_separate_full_vs_thinned_training_fires() -> None:
    """Content-fingerprinted LOFO cache must never reuse full-density calibration when train_fires are thinned."""
    from src.sw1_physics_svm_arrival import _LOFO_SW1_CACHE, _fire_fingerprint, predict_sw1_physics_lofo

    tr_full = [_make_minimal_fire(seed=10), _make_minimal_fire(seed=11)]
    tr_full[0].fire_id = "cache_f0"
    tr_full[1].fire_id = "cache_f1"
    tr_thin = [f.thinned_copy(0.25, seed=99) for f in tr_full]
    te = _make_minimal_fire(seed=12)
    te.fire_id = "cache_te"

    assert _fire_fingerprint(tr_full[0]) != _fire_fingerprint(tr_thin[0])
    predict_sw1_physics_lofo(tr_full, te)
    predict_sw1_physics_lofo(tr_thin, te)
    k_full = (tuple(_fire_fingerprint(f) for f in tr_full), ())
    k_thin = (tuple(_fire_fingerprint(f) for f in tr_thin), ())
    assert k_full in _LOFO_SW1_CACHE and k_thin in _LOFO_SW1_CACHE and k_full != k_thin


def test_anisotropic_eikonal_wind_reversal_symmetry() -> None:
    """Reversing wind vector W -> -W must swap downwind/upwind arrival times symmetrically."""
    fire_e = _make_minimal_fire(seed=5)
    fire_e.water_mask[:] = 0
    ny, nx = fire_e.ny, fire_e.nx
    cy, cx = ny // 2, nx // 2
    seed_cell = np.array([cy * nx + cx], dtype=np.int32)
    seed_t = np.array([fire_e.t_start_s], dtype=np.float64)

    ws = np.full((ny, nx), 12.0, dtype=np.float32)
    rh = np.full((ny, nx), 15.0, dtype=np.float32)
    zeros = np.zeros((ny, nx), dtype=np.float32)

    g_east = build_anisotropic_eikonal_graph(fire_e, ws, zeros, ws, rh, base_ros_mps=0.2)
    t_east = multi_source_eikonal_arrival(g_east, ny, nx, seed_cell, seed_t, fire_e.t_start_s)

    g_west = build_anisotropic_eikonal_graph(fire_e, -ws, zeros, ws, rh, base_ros_mps=0.2)
    t_west = multi_source_eikonal_arrival(g_west, ny, nx, seed_cell, seed_t, fire_e.t_start_s)

    # Under eastward wind: 6 cells east arrives strictly earlier than 6 cells west
    assert t_east[cy, cx + 6] < t_east[cy, cx - 6]
    # Under westward wind: exact mirror symmetry
    assert t_west[cy, cx - 6] < t_west[cy, cx + 6]
    assert abs((t_east[cy, cx + 6] - t_west[cy, cx - 6])) < 1e-6


def test_downwind_spotting_plume_directional_alignment() -> None:
    """Sardoy/Albini spotting hazard must peak downwind and flip identically under 180-deg wind reversal."""
    fire_e = _make_minimal_fire(seed=9)
    fire_e.water_mask[:] = 0
    fire_e.era5_wd_deg[:] = 270.0  # wind FROM west -> blowing EAST (+x)
    fx = np.array([3000.0])
    fy = np.array([3000.0])
    ft = np.array([fire_e.t_start_s + 3600.0])
    ffrp = np.array([120.0], dtype=np.float32)
    fconf = np.array([95.0], dtype=np.float32)

    sp_e, _ = compute_downwind_spotting_field(fire_e, fx, fy, ft, ffrp, fconf)
    cy, cx = fire_e.ny // 2, fire_e.nx // 2
    assert sp_e[cy, cx + 4] > 5.0 * max(sp_e[cy, cx - 4], 1e-6)

    fire_w = _make_minimal_fire(seed=9)
    fire_w.water_mask[:] = 0
    fire_w.era5_wd_deg[:] = 90.0  # wind FROM east -> blowing WEST (-x)
    sp_w, _ = compute_downwind_spotting_field(fire_w, fx, fy, ft, ffrp, fconf)
    assert sp_w[cy, cx - 4] > 5.0 * max(sp_w[cy, cx + 4], 1e-6)


def test_sw1_physics_arrival_empty_detections_and_missing_frp_safety() -> None:
    """Empty detections must return all +inf cleanly; all-zero FRP feeds must degrade gracefully."""
    fire = _make_minimal_fire(seed=4)
    fire_empty = _make_minimal_fire(seed=4)
    fire_empty.polar_x = np.zeros(0)
    fire_empty.polar_y = np.zeros(0)
    fire_empty.polar_t = np.zeros(0)
    fire_empty.polar_conf = np.zeros(0, dtype=np.float32)
    fire_empty.polar_frp = np.zeros(0, dtype=np.float32)
    fire_empty.polar_res_m = np.zeros(0, dtype=np.float32)
    fire_empty.polar_sid = np.zeros(0, dtype=np.uint8)

    m = SW1PhysicsArrival()
    p_empty = m.predict(fire_empty)
    assert np.all(np.isinf(p_empty.t_arrival_s))
    assert p_empty.t_low_s is not None and np.all(np.isinf(p_empty.t_low_s))

    # Zero-FRP feed (like legacy HMS or missing FRP sensor) must still predict accurately without crashing
    fire.polar_frp = np.zeros_like(fire.polar_frp)
    p_nofrp = m.predict(fire)
    assert int(np.isnan(p_nofrp.t_arrival_s).sum()) == 0
    assert evaluate_arrival_against_ir(fire, p_nofrp)["SC"] > 0.65


def test_sw1_real_creek_fire_smoke_full_and_sparse75() -> None:
    """Real-data smoke check on 2020 Creek Fire (full + 75% thinned): determinism, SC, FAR, and nesting."""
    creek_npz = ROOT / "data_sw1_env_svm" / "fires" / "creek_2020.npz"
    if not creek_npz.exists():
        pytest.skip("Real Creek Fire bundle not cached locally")
    fire = load_fire_dataset(creek_npz, "creek_2020", "farguell_2020_ca", 2020)
    m = SW1PhysicsArrival(close_time_s=1850.0, debloom_s=1100.0, core_frp_mw=20.0, causal_std_beta=0.65)
    p1 = m.predict(fire)
    p2 = m.predict(fire)
    assert np.array_equal(p1.t_arrival_s, p2.t_arrival_s)
    assert p1.t_low_s is not None and p1.t_high_s is not None
    assert np.all(p1.t_low_s <= p1.t_arrival_s + 1e-6)
    assert np.all(p1.t_arrival_s <= p1.t_high_s + 1e-6)
    ev_full = evaluate_arrival_against_ir(fire, p1)
    assert ev_full["SC"] > 0.88
    assert ev_full["FAR"] < 0.14
    assert ev_full["APE_pct"] < 8.0

    fire_s75 = fire.thinned_copy(0.25, seed=1000)
    ev_s75 = evaluate_arrival_against_ir(fire_s75, m.predict(fire_s75))
    assert ev_s75["SC"] > 0.84
    assert ev_s75["FAR"] < 0.14


def test_interrogate_causal_cutoff_bit_exact_future_invariance() -> None:
    """Finding 1: predict_causal(full_fire, t_cut) must be bit-identical to truncated fire (zero future leakage)."""
    f_full = _make_minimal_fire(seed=21)
    t_cut = f_full.t_start_s + 2.5 * 86400.0
    f_trunc = _make_minimal_fire(seed=21)
    kp = f_trunc.polar_t <= t_cut
    f_trunc.polar_x = f_trunc.polar_x[kp]
    f_trunc.polar_y = f_trunc.polar_y[kp]
    f_trunc.polar_t = f_trunc.polar_t[kp]
    f_trunc.polar_conf = f_trunc.polar_conf[kp]
    f_trunc.polar_frp = f_trunc.polar_frp[kp]
    f_trunc.polar_res_m = f_trunc.polar_res_m[kp]
    f_trunc.polar_sid = f_trunc.polar_sid[kp]
    f_trunc.t_end_s = t_cut

    m = SW1PhysicsArrival()
    p_full_c = m.predict_causal(f_full, t_cut)
    p_trunc_c = m.predict_causal(f_trunc, t_cut)
    assert np.array_equal(p_full_c.t_arrival_s, p_trunc_c.t_arrival_s)
    assert np.array_equal(p_full_c.t_low_s, p_trunc_c.t_low_s)
    assert np.array_equal(p_full_c.t_high_s, p_trunc_c.t_high_s)


def test_interrogate_nan_dirty_inputs_modis_padding_and_live_params() -> None:
    """Finding 7: NaN DEM/detections, smaller MODIS grid, live spot_low_thresh, and IR-sensitive fingerprint."""
    from src.sw1_physics_ops import compute_prefire_clear_bound
    from src.sw1_physics_svm_arrival import _fire_fingerprint

    # NaN in slope_rad and polar_x must not crash or propagate NaN into outputs
    f_nan = _make_minimal_fire(seed=31)
    f_nan.slope_rad[10:14, 10:14] = np.nan
    f_nan.uphill_x[10, 10] = np.nan
    f_nan.polar_x = np.append(f_nan.polar_x, np.nan)
    f_nan.polar_y = np.append(f_nan.polar_y, 3000.0)
    f_nan.polar_t = np.append(f_nan.polar_t, f_nan.t_start_s + 86400.0)
    f_nan.polar_conf = np.append(f_nan.polar_conf, np.float32(95.0))
    f_nan.polar_frp = np.append(f_nan.polar_frp, np.float32(40.0))
    f_nan.polar_res_m = np.append(f_nan.polar_res_m, np.float32(375.0))
    f_nan.polar_sid = np.append(f_nan.polar_sid, np.uint8(1))
    p_nan = SW1PhysicsArrival().predict(f_nan)
    assert int(np.isnan(p_nan.t_arrival_s).sum()) == 0
    assert int(np.isnan(p_nan.t_low_s).sum()) == 0
    assert int(np.isnan(p_nan.t_high_s).sum()) == 0
    assert int(np.isnan(p_nan.sigma_obs_s).sum()) == 0
    assert int(np.isnan(p_nan.spot_score).sum()) == 0

    # Undersized MODIS grid with overpass_lag_frac > 0 must pad cleanly to (ny, nx)
    f_small_m = _make_minimal_fire(seed=32)
    f_small_m.modis_terra_mask = f_small_m.modis_terra_mask[:, :3, :3]
    f_small_m.modis_aqua_mask = f_small_m.modis_aqua_mask[:, :3, :3]
    L_c, ev_c = compute_prefire_clear_bound(f_small_m, np.full((f_small_m.ny, f_small_m.nx), np.inf))
    assert L_c.shape == (f_small_m.ny, f_small_m.nx)
    assert ev_c.shape == (f_small_m.ny, f_small_m.nx)
    p_lag = SW1PhysicsArrival(overpass_lag_frac=0.25).predict(f_small_m)
    assert int(np.isnan(p_lag.t_arrival_s).sum()) == 0

    # spot_low_thresh must actually alter T_low downwind fringe when toggled
    f_sp = _make_minimal_fire(seed=33)
    f_sp.polar_frp[:] = 180.0
    p_lo1 = SW1PhysicsArrival(spot_low_thresh=0.01).predict(f_sp)
    p_lo2 = SW1PhysicsArrival(spot_low_thresh=999.0).predict(f_sp)
    assert not np.array_equal(p_lo1.t_low_s, p_lo2.t_low_s)

    # _fire_fingerprint must distinguish mutated IR masks
    f_a = _make_minimal_fire(seed=34)
    f_b = _make_minimal_fire(seed=34)
    f_b.ir_masks = (1 - f_b.ir_masks).astype(np.uint8)
    assert _fire_fingerprint(f_a) != _fire_fingerprint(f_b)


def test_interrogate_lipschitz_fringe_inf_to_finite_and_manifest_portability() -> None:
    """Findings 3 & 6: +inf -> finite safety fringe preserves monotone safety & matched-support 1-Lipschitz; manifest has repo-relative paths."""
    import json

    edges = [(0, 1), (1, 2), (0, 2), (2, 3)]
    d_e = np.array([100.0, 100.0, 200.0, 100.0])
    t_hat = np.array([np.inf, 1200.0, 1500.0, np.inf])
    t_low = np.array([800.0, 1000.0, 1300.0, np.inf])
    res = verify_1_lipschitz_leave_by_propagation(t_hat, t_low, d_e, edges, {3}, 4)
    assert res["unsafe_overestimates"] == 0
    assert res["monotone_safe"] is True
    assert res["inf_to_finite_edges"] == 1
    assert res["lipschitz_1_holds"] is True

    mp = ROOT / "data_sw1_env_svm" / "data_manifest.json"
    if mp.exists():
        txt = mp.read_text(encoding="utf-8")
        assert ("/Use" + "rs/") not in txt
        assert (".gem" + "ini/anti" + "gravity") not in txt
        assert ("/scrat" + "ch/wt-") not in txt
        assert ("keys." + "env") not in txt
        m = json.loads(txt)
        for info in m["fires"].values():
            assert not Path(info["bundle_npz"]).is_absolute()

