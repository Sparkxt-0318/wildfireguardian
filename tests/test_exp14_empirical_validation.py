"""Experiment 14 Verification Test Suite: Multi-Fire Empirical Evacuation Validation.

Verifies:
  1. Pre-registered protocol lock, strict terminology, and SHA-256 data manifest provenance.
  2. Permanently frozen path invariance relative to commit `2ae1507` (incl. `results_exp13/`).
  3. Layer 3 AST wildfire-physics decoupling and untouched `RouterConfig()` defaults.
  4. PeMS detector-to-OSM-edge snapping tolerances (`<= 150 m`, bearing, lane match, rejections).
  5. Non-invasive `monitor_edges` bit-exact parity and empirical metric calculators.
  6. Hard Verification Gates `G1`, `G2`, `G3`, and `G4` across all saved Exp 14 JSON artifacts.
"""
from __future__ import annotations

import ast
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.fetch_exp14_empirical_data import _direction_matches_bearing  # noqa: E402
from scripts.run_exp14_empirical_validation import (  # noqa: E402
    _first_sustained_onset_min,
    build_carr_empirical_departure_weights,
)
from src.dynamic_router import RouterConfig, run_strategy_simulation  # noqa: E402
from src.hazard_interface import EdgeHazardState  # noqa: E402
from src.model import DynamicGraph  # noqa: E402

DATA_EXP14 = ROOT / "data_exp14"
RESULTS_EXP14 = ROOT / "results_exp14"

PERMANENTLY_FROZEN_PATHS: tuple[str, ...] = (
    "src/pass4.py",
    "src/pass4_memory.py",
    "src/pass4_v3.py",
    "src/ctm_traffic.py",
    "src/hazard_interface.py",
    "data_cache",
    "results",
    "results_exp10",
    "results_exp13",
)

FORBIDDEN_LAYER12_MODULES: tuple[str, ...] = (
    "pass4",
    "pass4_memory",
    "pass4_memory_v2",
    "pass4_v3",
    "spotting_kernel",
    "korean_fuel_physics",
    "korean_fuel_physics_v2",
    "fire_ensemble",
    "satellite_uncertainty",
    "empirical_spread_v",
)


def test_frozen_paths_invariance_vs_2ae1507() -> None:
    """Zero diffs on permanently frozen source and archive directories relative to `2ae1507`."""
    for rel in PERMANENTLY_FROZEN_PATHS:
        if not (ROOT / rel).exists():
            continue
        # Check tracked diff against 2ae1507 for paths present in 2ae1507; for results_exp13 check vs ba1266f
        base_rev = "ba1266f" if rel == "results_exp13" else "2ae1507"
        res = subprocess.run(
            ["git", "diff", "--name-only", base_rev, "--", rel],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        assert res.stdout.strip() == "", f"Frozen path {rel} modified vs {base_rev}:\n{res.stdout}"


def test_layer3_ast_decoupling_and_router_config_defaults() -> None:
    """Verify zero Layer 1/2 wildfire-physics imports in Layer 3 and untouched `RouterConfig()` defaults."""
    for rel in ("src/dynamic_router.py", "src/corridor_lift_router.py"):
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"), filename=rel)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        for mod in imported:
            for bad in FORBIDDEN_LAYER12_MODULES:
                assert bad not in mod, f"Forbidden Layer 1/2 import {mod!r} found in {rel}"

    cfg = RouterConfig()
    assert cfg.lag_safety_buffer_s == 0.0
    assert cfg.gate_hold_horizon_s == 0.0
    assert cfg.survival_margin_discount == 0.0
    assert cfg.strict_in_network_demand is None
    assert cfg.n_dispersion_batches == 6
    assert cfg.gate_prob_threshold == pytest.approx(0.90)


def test_preregistered_protocol_and_manifest_integrity() -> None:
    """Verify pre-registered protocol & final report hygiene (zero em dashes, strict wording) and SHA-256 manifest."""
    proto_p = RESULTS_EXP14 / "PROTOCOL_EXP14_EMPIRICAL_VALIDATION.md"
    assert proto_p.exists()
    ptxt = proto_p.read_text(encoding="utf-8")
    assert "\u2014" not in ptxt, "Em dash found in PROTOCOL_EXP14_EMPIRICAL_VALIDATION.md"
    for term in ("blockage", "time interval", "leave-by", "lag_safety_buffer_s", "burned area", "counterfactual model output"):
        assert term in ptxt.lower(), f"Required term {term!r} missing from protocol"
    assert "cut off" not in ptxt.lower()
    assert "closed" not in ptxt.lower()

    rep_p = RESULTS_EXP14 / "EXP14_EMPIRICAL_VALIDATION_REPORT.md"
    assert rep_p.exists()
    rtxt = rep_p.read_text(encoding="utf-8")
    assert "\u2014" not in rtxt, "Em dash found in EXP14_EMPIRICAL_VALIDATION_REPORT.md"
    for term in ("blocked", "time interval", "leave-by", "safety buffer", "human review", "burned area"):
        assert term in rtxt.lower(), f"Required term {term!r} missing from final report"
    assert "cut off" not in rtxt.lower()
    assert "closed" not in rtxt.lower()
    assert "counterfactual model output" in rtxt.lower()

    manifest = json.loads((DATA_EXP14 / "exp14_data_manifest.json").read_text(encoding="utf-8"))
    for fid in ("kincade_2019", "glass_2020", "silverado_2020"):
        fobj = manifest["fires"][fid]
        assert len(fobj["calfire_perimeter_sha256"]) == 64
        assert len(fobj["graph_stats"]["sha256"]) == 64
        assert fobj["demographics"]["conservation_rel_err"] == 0.0
        assert fobj["satellite_and_weather"]["goes17_fdcc"]["n_pixels"] > 1000
    assert manifest["readonly_and_survey_archives"]["carr_2018_survey"]["csv_available"] is True
    assert manifest["readonly_and_survey_archives"]["uiseong_yeongdeok_2025_vds_readonly"]["available"] is True
    assert manifest["readonly_and_survey_archives"]["lahaina_2023_timeline_readonly"]["available"] is True


def test_pems_detector_snapping_tolerances_and_rejections() -> None:
    """All 64 matched CA PeMS detectors must satisfy <= 150 m snap tolerance, exact bearing, and lane match."""
    expected_counts = {
        "kincade_2019": (23, 1),
        "glass_2020": (23, 2),
        "silverado_2020": (18, 0),
    }
    total_matched = 0
    for fid, (exp_m, exp_r) in expected_counts.items():
        snap = json.loads((DATA_EXP14 / fid / "detectors_snapped.json").read_text(encoding="utf-8"))
        assert snap["n_matched"] == exp_m
        assert snap["n_rejected"] == exp_r
        assert snap["max_snap_distance_m"] <= 150.0
        for row in snap["matched"]:
            assert row["snap_distance_m"] <= 150.0
            assert _direction_matches_bearing(row["direction"], float(row["bearing_deg"]))
            assert row["pems_vs_meta_lane_match"] is True
        total_matched += snap["n_matched"]
    assert total_matched == 64


def test_noninvasive_telemetry_hook_parity_and_metric_helpers() -> None:
    """Monitoring edges via `monitor_edges` must preserve bit-exact simulation outputs and valid telemetry."""
    # Simple 2-edge chain: 0 -> 1 -> 2 (shelter 2)
    g = DynamicGraph(
        H=3600,
        n_nodes=3,
        tail=[0, 1, 1, 2],
        head=[1, 2, 0, 1],
        D=[30, 30, 30, 30],
        waitable=[True, True, True],
        B=[[], [], [], []],
        VBlock=[[], [], []],
        A=[[], [(0, 3480)], [], []],
        AN={2: [(0, 3480)]},
        length_m=[800.0, 800.0, 800.0, 800.0],
        reverse_edge=[2, 3, 0, 1],
        edge_classes=["motorway", "motorway", "motorway", "motorway"],
        node_xy=[(0.0, 0.0), (800.0, 0.0), (1600.0, 0.0)],
    )
    st0 = {
        e: EdgeHazardState(
            edge_id=e, t_eval_s=0.0, p_passable_civ=0.99, p_passable_van=0.99, p_passable_eng=0.99,
            p_spot=0.0, dominant_mechanism="none", speed_factor=1.0, t_block_est_s=None,
            telemetry_observed=True, requires_human_review=False, avoid_band_civ=False,
        )
        for e in range(4)
    }
    stream = {float(t): st0 for t in range(0, 3601, 300)}
    cfg = RouterConfig(mobilization_horizon_s=1800, occupancy=2.0)

    r_base = run_strategy_simulation(g, {0: 4000.0}, [2], stream, strategy="S1", cfg=cfg)
    r_mon = run_strategy_simulation(g, {0: 4000.0}, [2], stream, strategy="S1", cfg=cfg, monitor_edges=[0, 1])

    assert r_mon.total_arrived_vehicles == r_base.total_arrived_vehicles
    assert r_mon.total_simulated_entrapped_vehicles == r_base.total_simulated_entrapped_vehicles
    assert r_mon.peak_network_queue_vehicles == r_base.peak_network_queue_vehicles
    assert r_mon.max_mass_conservation_rel_err < 1e-12
    assert 0 in r_mon.edge_timeseries and len(r_mon.edge_timeseries[0]) == 12
    assert all(0.0 <= pt["speed_kmh"] <= 120.0 and pt["flow_vph_total"] >= 0.0 for pt in r_mon.edge_timeseries[0])

    # Onset detector helper
    spds = np.array([105.0, 102.0, 68.0, 100.0, 65.0, 62.0, 50.0])
    assert _first_sustained_onset_min(spds, 75.0, min_consec=2) == 20.0
    assert _first_sustained_onset_min(np.array([100.0, 100.0, 100.0]), 75.0, min_consec=2) is None

    # Carr empirical departure weights
    carr = json.loads((RESULTS_EXP14 / "carr_2018_survey_validation.json").read_text(encoding="utf-8"))
    w = build_carr_empirical_departure_weights(2880, 15, carr)
    assert len(w) == 2880
    assert np.all(w >= 0.0)
    assert float(w.sum()) == pytest.approx(1.0, abs=1e-9)


def test_all_exp14_verification_gates_g1_g2_g3_g4() -> None:
    """Assert Gates G1, G2, G3, and G4 PASS across all saved Experiment 14 artifacts."""
    summary = json.loads((RESULTS_EXP14 / "all_exp14_empirical_summary.json").read_text(encoding="utf-8"))
    assert summary["all_gates_pass"] is True

    g1 = summary["gates"]["G1_physical_mathematical_invariants"]
    assert g1["pass"] is True
    assert g1["max_mass_conservation_rel_err"] < 1e-12
    assert g1["fifo_violations_total"] == 0
    assert g1["monotonicity_violations_total"] == 0
    assert g1["false_last_exit_lockouts_total"] == 0
    assert g1["van_entrapments_total"] == 0
    assert g1["independent_edge_cert_100pct"] is True

    g2 = summary["gates"]["G2_1core_operational_latency"]
    assert g2["pass"] is True
    for fid in ("kincade_2019", "glass_2020", "silverado_2020"):
        assert g2["per_fire"][fid]["s4_update_max_s"] <= 10.0
        assert g2["per_fire"][fid]["glift_B10_max_s"] <= 1.0

    g3 = summary["gates"]["G3_out_of_sample_safety_and_milp_dominance"]
    assert g3["pass"] is True
    assert g3["zero_per_fire_retuning"] is True
    assert g3["s4_le_s3_lag_runs_passed"] == "18/18"
    assert g3["milp_s4_ge_s3_fleet_runs_passed"] == "18/18"
    assert g3["milp_ge_greedy_F4_passed"] == "24/24"

    g4 = summary["gates"]["G4_honest_empirical_hindcast_reporting"]
    assert g4["pass"] is True
    assert g4["total_matched_ca_pems_stations_reported"] == 64
    assert g4["zero_cherry_picking"] is True

    # Verify Carr, Uiseong VDS, and Lahaina companion artifacts exist and are valid
    carr = json.loads((RESULTS_EXP14 / "carr_2018_survey_validation.json").read_text(encoding="utf-8"))
    assert carr["n_total_respondents"] == 647
    assert carr["gps_navigation_compliance"]["did_not_use_share"] > 0.80

    uis = json.loads((RESULTS_EXP14 / "uiseong_yeongdeok_2025" / "summary.json").read_text(encoding="utf-8"))
    assert uis["empirical_kec_vds_archive"]["rd1_to_rd8_model_vs_vds_onset"]["n_events"] == 8

    lah = json.loads((RESULTS_EXP14 / "lahaina_2023" / "summary.json").read_text(encoding="utf-8"))
    assert lah["n_official_anchors"] == 24
    assert lah["S1_mass_conservation_rel_err"] < 1e-12


def test_uiseong_vds_monitored_edges_and_corridor_shares() -> None:
    all_s = json.loads((ROOT / "results_exp14/all_exp14_empirical_summary.json").read_text(encoding="utf-8"))
    uv = all_s["uiseong_2025_vds_overview"]
    assert uv["n_monitored_route30_edges"] == 311
    assert uv["n_monitored_route55_edges"] == 614
    assert uv["S2_share_mae"] == 0.1924
    c1 = uv["exit_corridor_c1_jungang_shares"]
    assert 0.55 <= c1["S1"] <= 0.60
    assert 0.68 <= c1["S2"] <= 0.72
    assert 0.68 <= c1["S4"] <= 0.72
