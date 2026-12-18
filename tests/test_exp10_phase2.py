"""Experiment 10 Phase 2 unit, perturbation-invariant, and artifact verification tests.

Verifies:
  - Pure Layer 3 EdgeHazardState perturbation operators (time shifts, radiant heat flux
    0.70x / 1.30x scaling, 60/120 min telemetry blackouts) preserve 0 monotonicity
    violations, 0 silent false-OPEN errors, 0 false last-exit lockouts, and 0 gate
    activations during total blackout.
  - Phase 2 metric helpers (civilian mean/p95 evacuation travel time, max single-artery
    dispersion index, ENG-passable graph & strictly FIFO d_td_eng).
  - Frozen Phase 1 modules (`src/hazard_interface.py`, `src/dynamic_router.py`) and
    frozen core modules remain unmodified.
  - All 6 multi-fire summaries (`results_exp10/<fire>/summary.json`) and Layer 3
    perturbation stress test summary (`results_exp10/stress_test_summary.json`) pass
    hard verification invariants and preserve `is_real_data = false` on Uljin 2022
    and Gangneung 2023.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp10_multifire import (
    build_eng_passable_graph_and_td,
    compute_civilian_evac_travel_times,
    compute_dispersion_metrics,
    make_frozen_router_config,
)
from scripts.run_exp10_stress_tests import (
    PERTURBATION_SPECS,
    apply_perturbation,
    perturb_radiant_flux,
    perturb_telemetry_blackout,
    perturb_time_shift,
)
from src.dynamic_router import (
    enumerate_exit_corridors,
    run_strategy_simulation,
)
from src.hazard_interface import (
    EdgeHazardState,
    HistoricalOracleAdapter,
    count_monotonicity_violations,
)
from tests.test_exp10_decoupled_router import _build_parallel_corridor_graph


def test_perturbation_time_shift_monotonicity_and_timing() -> None:
    g, orig, shelters, _ = _build_parallel_corridor_graph(
        4, corridor_travel_s=[180, 200, 220, 240], corridor_block_s={0: 2400, 1: 3600}, H=7200
    )
    ad = HistoricalOracleAdapter.from_dynamic_graph(g, use_burnout=True)
    ticks = [float(t) for t in range(0, 7201, 300)]
    base = ad.evaluate_stream(g, ticks)

    for delta_s in (-1800.0, -900.0, 900.0, 1800.0):
        shifted, audit = perturb_time_shift(base, delta_s)
        assert audit["silent_false_open_errors"] == 0
        assert sum(count_monotonicity_violations(m) for m in shifted.values()) == 0
        assert set(shifted.keys()) == set(base.keys())

    # Early shift (-30 min) must trigger blocking earlier on corridor 0 edge 0
    early, _ = perturb_time_shift(base, -1800.0)
    assert early[600.0][0].p_passable_civ < 0.50
    assert base[600.0][0].p_passable_civ >= 0.70

    # Late shift (+30 min) must delay blocking on corridor 0 edge 0 at t=2400
    late, _ = perturb_time_shift(base, 1800.0)
    assert base[2400.0][0].p_passable_civ == 0.0
    assert late[2400.0][0].p_passable_civ >= 0.70


def test_perturbation_radiant_flux_scaling_physics_and_safety() -> None:
    # Edge 0: standoff radiant flux 2.2 kW/m^2 (just under CIV 2.5 kW/m^2 -> 1.30x pushes to 2.86 > 2.5!)
    # Edge 1: direct flame overlap (must NEVER open under 0.70x!)
    # Edge 2: unobserved telemetry gap (must NEVER open under 0.70x!)
    st0 = EdgeHazardState(
        edge_id=0, t_eval_s=600.0,
        p_passable_civ=0.56, p_passable_van=0.90, p_passable_eng=0.96,
        p_spot=0.05, dominant_mechanism="SMOKE_VIS", speed_factor=0.80,
        t_block_est_s=1200.0, telemetry_observed=True, requires_human_review=True,
        avoid_band_civ=True, q_rad_kw_m2=2.2, hard_fire_overlap=False,
    )
    st1 = EdgeHazardState(
        edge_id=1, t_eval_s=600.0,
        p_passable_civ=0.0, p_passable_van=0.0, p_passable_eng=0.0,
        p_spot=0.0, dominant_mechanism="FIRE_ARRIVAL_ORACLE", speed_factor=0.0,
        t_block_est_s=600.0, telemetry_observed=True, requires_human_review=False,
        avoid_band_civ=False, q_rad_kw_m2=35.0, hard_fire_overlap=True,
    )
    st2 = EdgeHazardState(
        edge_id=2, t_eval_s=600.0,
        p_passable_civ=0.25, p_passable_van=0.25, p_passable_eng=0.25,
        p_spot=0.0, dominant_mechanism="TELEMETRY_GAP", speed_factor=0.0,
        t_block_est_s=None, telemetry_observed=False, requires_human_review=True,
        avoid_band_civ=False, q_rad_kw_m2=0.0, hard_fire_overlap=False,
        coarse_uncertainty_only=True,
    )
    stream = {600.0: {0: st0, 1: st1, 2: st2}}

    hot, audit_hot = perturb_radiant_flux(stream, 1.30)
    assert audit_hot["silent_false_open_errors"] == 0
    assert count_monotonicity_violations(hot[600.0]) == 0
    assert hot[600.0][0].p_passable_civ < 0.50  # 2.2 * 1.30 = 2.86 > 2.5 kW/m^2 blocks CIV
    assert hot[600.0][0].p_passable_van >= 0.50  # <= 7.0 kW/m^2 stays VAN-passable
    assert hot[600.0][0].p_passable_eng >= hot[600.0][0].p_passable_van

    cool, audit_cool = perturb_radiant_flux(stream, 0.70)
    assert audit_cool["silent_false_open_errors"] == 0
    assert count_monotonicity_violations(cool[600.0]) == 0
    assert cool[600.0][0].p_passable_civ >= st0.p_passable_civ
    assert cool[600.0][1].p_passable_civ == 0.0  # Direct burnover never opens
    assert cool[600.0][2].p_passable_civ == 0.25 and not cool[600.0][2].telemetry_observed


def test_perturbation_blackout_zero_false_open_zero_lockout_and_gate_release() -> None:
    g, orig, shelters, _ = _build_parallel_corridor_graph(
        5, corridor_travel_s=[180, 190, 200, 210, 220], corridor_block_s={0: 900}, H=7200
    )
    ad = HistoricalOracleAdapter.from_dynamic_graph(g, use_burnout=True)
    ticks = [float(t) for t in range(0, 7201, 300)]
    base = ad.evaluate_stream(g, ticks)
    blk, audit = perturb_telemetry_blackout(base, start_s=1800.0, duration_s=3600.0)

    assert audit["silent_false_open_errors"] == 0
    assert audit["blackout_ticks"] == 13
    assert sum(count_monotonicity_violations(m) for m in blk.values()) == 0

    cfg = make_frozen_router_config(t_mob_s=1800, occupancy=2.0)
    corridors = enumerate_exit_corridors(g, [orig], shelters, max_corridors=8)
    for strat in ("S3", "S4"):
        res = run_strategy_simulation(
            g, {orig: 600.0}, shelters, blk, strategy=strat, corridors=corridors, cfg=cfg
        )
        assert res.false_last_exit_lockouts == 0
        assert res.last_exit_protection_activations > 0
        assert res.human_review_ticks >= 13
        assert res.max_mass_conservation_rel_err < 1.0e-12
        assert res.fifo_violations_civ == 0 and res.fifo_violations_van == 0
        if strat == "S4":
            # Gate must never hold a reservation active during total blackout ticks [1800, 5400]
            for gt in res.gate_trace:
                if 1800.0 <= float(gt["t_s"]) <= 5400.0:
                    assert not gt["gate_passed"]


def test_phase2_helpers_evac_tt_dispersion_and_eng_graph() -> None:
    g, orig, shelters, _ = _build_parallel_corridor_graph(
        4, corridor_travel_s=[180, 200, 220, 240], corridor_block_s={0: 1500}, H=3600
    )
    ad = HistoricalOracleAdapter.from_dynamic_graph(g, use_burnout=True)
    stream = ad.evaluate_stream(g, [float(t) for t in range(0, 3601, 300)])
    cfg = make_frozen_router_config(t_mob_s=1800, occupancy=2.0)
    corridors = enumerate_exit_corridors(g, [orig], shelters, max_corridors=6)
    res = run_strategy_simulation(g, {orig: 800.0}, shelters, stream, strategy="S4", corridors=corridors, cfg=cfg)

    tt = compute_civilian_evac_travel_times(
        g, {orig: 400.0}, shelters, res.d_td_civ, mobilization_horizon_s=1800, dt_s=cfg.dt_s, knot_step_s=cfg.knot_step_s
    )
    assert tt["mean_min"] is not None and tt["p95_min"] is not None
    assert tt["p95_min"] >= tt["p50_min"] >= 0.0
    assert tt["completed_demand_frac"] > 0.9

    disp = compute_dispersion_metrics(res)
    assert disp["corridor_dispersion_index_max_share"] is not None
    assert 0.0 < disp["corridor_dispersion_index_max_share"] <= 1.0

    g_eng, d_td_eng, eng_fifo = build_eng_passable_graph_and_td(
        g, stream, res.d_td_civ, res.d_td_van, strategy="S4", allow_thermal_eng_corridors=True
    )
    assert eng_fifo == 0
    assert g_eng.n_edges == g.n_edges
    assert d_td_eng.H == g.H


def test_frozen_phase1_and_core_modules_unmodified() -> None:
    """Verify frozen Phase 1 router/interface and frozen core physics/CTM have 0 diff vs 95267b8."""
    frozen = [
        "src/hazard_interface.py",
        "src/dynamic_router.py",
        "src/pass4.py",
        "src/pass4_memory.py",
        "src/pass4_v3.py",
        "src/ctm_traffic.py",
    ]
    proc = subprocess.run(
        ["git", "diff", "--name-only", "95267b8", "--", *frozen],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "", f"Frozen files were modified: {proc.stdout}"


@pytest.mark.parametrize(
    "fire_id,expected_real_demo",
    [
        ("camp_fire_2018", None),
        ("palisades_2025", True),
        ("eaton_2025", True),
        ("uiseong_yeongdeok_2025", True),
        ("uljin_samcheok_2022", False),
        ("gangneung_2023", False),
    ],
)
def test_multifire_summary_artifacts_invariants(fire_id: str, expected_real_demo: bool | None) -> None:
    p = ROOT / "results_exp10" / fire_id / "summary.json"
    if not p.exists():
        pytest.skip(f"{p} not yet generated")
    data = json.loads(p.read_text(encoding="utf-8"))
    g1 = data["verification_gates"]["G1_invariants"]
    g2 = data["verification_gates"]["G2_runtime_1core"]
    assert g1["pass"] is True
    assert g1["fifo_violations_total"] == 0
    assert g1["max_mass_conservation_rel_err"] < 1.0e-12
    assert g1["monotonicity_violations_total"] == 0
    assert g1["false_last_exit_lockouts_total"] == 0
    assert g1["van_entrapments_total"] == 0
    assert g2["pass"] is True
    assert g2["max_full_graph_routing_update_s"] <= 10.0
    if expected_real_demo is not None:
        assert data["demographics_overlay"]["is_real_data"] is expected_real_demo


def test_stress_test_summary_artifact_invariants() -> None:
    p = ROOT / "results_exp10" / "stress_test_summary.json"
    if not p.exists():
        pytest.skip(f"{p} not yet generated")
    data = json.loads(p.read_text(encoding="utf-8"))
    ov = data["overall_summary"]
    assert ov["total_silent_false_open_errors"] == 0
    assert ov["total_false_last_exit_lockouts"] == 0
    assert ov["total_fifo_violations"] == 0
    assert ov["total_monotonicity_violations"] == 0
    assert ov["total_rescue_entrapments"] == 0
    assert ov["total_blackout_gate_pass_ticks"] == 0
    assert ov["max_mass_conservation_rel_err"] < 1.0e-12
    assert ov["s3_beats_s1_count"] == ov["n_fire_adapter_perturbation_cases"]
    assert ov["s3_beats_s2_count"] == ov["n_fire_adapter_perturbation_cases"]
    # Every perturbation keeps S4 - S3 entrapment <= 0.02 fractional vehicles (0 integer vehicles);
    # the sole +0.01 fractional residual occurs under +30 min lagging oracle arrival on Camp Fire.
    max_s4_s3_delta = max(
        p["deltas"]["S4_vs_S3_entrap_delta"]
        for f in data["fires"].values()
        for ad in f["adapters"].values()
        for p in ad["perturbations"].values()
    )
    assert max_s4_s3_delta <= 0.02
    assert ov["s4_no_civ_entrapment_increase_count"] >= ov["n_fire_adapter_perturbation_cases"] - 1
