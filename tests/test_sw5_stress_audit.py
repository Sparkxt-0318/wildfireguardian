"""Past-mistake reproduction tests and structural gate checks for Sub-Swarm 5.

Every recurring mistake class (MC-01 through MC-12) and every Incident-Commander
operational realism criterion (IC-1 through IC-5) is tested by injecting a real
reproduced past mistake and proving the gate FAILS on the faulty artifact while
PASSING on the clean/remediated artifact.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from unittest.mock import patch

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.campaign_audit import (
    ALLOWED_BLOCKAGE_PROVENANCE,
    EXPECTED_COMMIT_AUTHOR,
    MISTAKE_CLASS_REGISTRY,
    BlockedRoadEntry,
    HumanReviewReason,
    LeaveByInterval,
    OperationalDecisionPacket,
    RoadBlockageProvenance,
    audit_data_manifests,
    audit_firefighter_realism,
    audit_frozen_paths,
    audit_git_hygiene,
    audit_layer3_ast_purity,
    audit_locked_archive_guard,
    audit_wording_lint,
    audit_wording_lint_text,
    build_operational_decision_packet,
    check_vehicle_class_monotonicity,
    evaluate_compact_grid_geolocation_guard,
    map_edge_to_provenance,
    render_campaign_audit_markdown,
    run_axis1_sensor_blackouts,
    run_axis2_arrival_lag_sweeps,
    run_axis3_compact_grid_drift,
    run_axis4_partial_compliance,
    run_axis5_mid_corridor_sudden_blockages,
    run_axis6_contraflow_setup_delays,
    run_axis7_cross_country_ood_transfer,
    run_gate_g0,
    run_gate_g2_benchmark,
    run_gate_g3_pytest,
    run_gate_g5_determinism_and_signoff,
    verify_conservative_leave_by_bound,
    verify_ctm_invariants,
    verify_s4_and_milp_monotonicity,
    verify_zero_silent_false_open,
)
from src.ctm_traffic import TimeDependentTravelTimes
from src.dynamic_router import RouterConfig, build_shared_dynamic_ctm_network, enumerate_exit_corridors
from src.exp18_adaptive_multiepoch_synthesis import AdaptiveDualMapRouter, build_exp18_ablation_arms
from src.hazard_interface import EdgeHazardState
from src.model import INF_TIME, DynamicGraph
from src.pass4 import HazardMechanism, PASS4Evaluation, PassabilityStatus, VehicleClass
from src.pass4_memory import HazardMemory
from src.pass4_memory_v2 import HazardMemoryV2
from src.pass4_v3 import PASS4V3Config


def _git_init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "mini_repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Siyeong Park"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "noreply@example.com"], check=True)
    (repo / "src").mkdir()
    (repo / "src" / "ctm_traffic.py").write_text("# frozen baseline\n", encoding="utf-8")
    (repo / "README.md").write_text("# Clean baseline\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "Base commit"], check=True)
    return repo


def _make_dummy_pass4_eval(
    vc: VehicleClass,
    p_passable: float,
    *,
    blocked: bool | None = None,
    status: PassabilityStatus | None = None,
    telemetry_observed: bool = True,
    requires_human_review: bool = False,
    mech: HazardMechanism = HazardMechanism.HEAT_RAD,
) -> PASS4Evaluation:
    is_blk = (p_passable < 0.50) if blocked is None else blocked
    st = status or (PassabilityStatus.BLOCKED if is_blk else PassabilityStatus.OPEN)
    return PASS4Evaluation(
        vehicle_class=vc,
        blocked=is_blk,
        status=st,
        dominant_mechanism=mech,
        speed_factor=0.0 if is_blk else 1.0,
        p_passable=p_passable,
        p_blocked=1.0 - p_passable,
        telemetry_observed=telemetry_observed,
        requires_human_review=requires_human_review,
        delta_cb2022=1.0,
        radiant_flux_kw_m2=10.0 if is_blk else 0.0,
        visibility_m=1000.0,
        min_front_dist_m=25.0 if is_blk else 500.0,
        active_sources_count=1 if is_blk else 0,
        p_thermal=p_passable,
        p_smoke=1.0,
        p_debris=1.0,
    )


def test_mc01_wording_lint_catches_past_overclaims_without_disclaimer_fp() -> None:
    """MC-01: Catch real past overclaims (82a8f14 / EXP17 em dashes) with 0 disclaimer false positives."""
    bad_text = "\n".join(
        [
            "Our coupled evacuation router demonstrates 412 lives saved on Lahaina.",
            "Honoapiilani Hwy is closed at 15:20 HST and the evacuation window shrinks.",
            "This is the first framework to couple CTM with MILP.",
            "Fast single-core routing \u2014 under 30 ms per tick.",
            "Flames cut off roads in upper Paradise.",
        ]
    )
    errs = audit_wording_lint_text(bad_text, "bad_report.md")
    assert len(errs) >= 5, f"Expected >=5 wording violations, got: {errs}"
    assert any("lives saved" in e for e in errs)
    assert any("blocked" in e for e in errs)
    assert any("time interval" in e for e in errs)
    assert any("em dash" in e for e in errs)
    assert any("to my knowledge" in e for e in errs)

    # Real clean disclaimers & quoted rules MUST produce 0 false positives
    good_text = "\n".join(
        [
            "All simulation outputs are model outputs on reconstructed fire timing in simulated scenarios.",
            "No real-world lives saved are claimed.",
            "Roads are blocked in the model; safe periods are time intervals with a safety buffer.",
            "On March 2025 Korea, the model flagged 6 of 14 officially closed road-hours.",
            "To my knowledge, this is the first framework combining these three layers.",
            'Never write "lives saved" or "evacuation window" in prose.',
            "```python",
            "# em dash inside fenced code block \u2014 ignored",
            "```",
        ]
    )
    assert audit_wording_lint_text(good_text, "good_report.md") == []


def test_mc02_git_hygiene_catches_wrong_author_and_watermark_leak(tmp_path: Path) -> None:
    """MC-02: Reproduce 7be8487 wrong author and forbidden watermark token leak."""
    repo = _git_init_repo(tmp_path)
    base_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()

    # Commit with wrong author + watermark line
    (repo / "notes.md").write_text("Clean note\n" + "Generated" + " with AI\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "notes.md"], check=True)
    bad_msg = "Test commit\n\n" + "Co-" + "Authored-By: Bot <bot@example.com>"
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "commit",
            "-q",
            "--author=Sparkxt-0318 <siyeong0318@gmail.com>",
            "-m",
            bad_msg,
        ],
        check=True,
    )

    res = audit_git_hygiene(repo, base_ref=base_sha)
    assert not res.passed
    assert any("Sparkxt-0318" in v for v in res.violations)
    assert any("Authored-By" in v for v in res.violations)
    assert any("Generated" in v for v in res.violations)

    # Clean repo with correct author passes
    repo_ok = _git_init_repo(tmp_path / "clean")
    base_ok = subprocess.run(
        ["git", "-C", str(repo_ok), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    (repo_ok / "ok.md").write_text("Clean additive note.\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_ok), "add", "ok.md"], check=True)
    subprocess.run(
        ["git", "-C", str(repo_ok), "commit", "-q", f"--author={EXPECTED_COMMIT_AUTHOR}", "-m", "Clean additive commit"],
        check=True,
    )
    assert audit_git_hygiene(repo_ok, base_ref=base_ok).passed


def test_mc03_frozen_path_guard_catches_frozen_edit(tmp_path: Path) -> None:
    """MC-03: Reproduce frozen-file drift (073a292 / 11e4212) and prove single-source guard blocks it."""
    repo = _git_init_repo(tmp_path)
    base_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()

    # Clean additive file passes
    (repo / "src" / "new_module.py").write_text("x = 1\n", encoding="utf-8")
    assert audit_frozen_paths(repo, base_ref=base_sha).passed

    # Touching frozen src/ctm_traffic.py fails immediately
    (repo / "src" / "ctm_traffic.py").write_text("# illegal edit\n", encoding="utf-8")
    res = audit_frozen_paths(repo, base_ref=base_sha)
    assert not res.passed
    assert any("src/ctm_traffic.py" in v for v in res.violations)


def test_mc04_blackout_guard_catches_silent_false_open() -> None:
    """MC-04: Reproduce Mode 1 / Mode 2 blackout silent false-OPEN (EXP6_PASS4_V2) and prove detection."""
    silent_fo_edge = EdgeHazardState(
        edge_id=101,
        t_eval_s=3600.0,
        p_passable_civ=1.0,
        p_passable_van=1.0,
        p_passable_eng=1.0,
        p_spot=0.0,
        dominant_mechanism=HazardMechanism.NONE.value,
        speed_factor=1.0,
        t_block_est_s=None,
        telemetry_observed=False,
        requires_human_review=False,
        avoid_band_civ=False,
    )
    errs = verify_zero_silent_false_open([silent_fo_edge])
    assert len(errs) >= 2
    assert any("silent false-OPEN" in e for e in errs)
    assert any("requires_human_review" in e for e in errs)

    # Proper fail-safe TELEMETRY_GAP state passes cleanly
    safe_gap_edge = EdgeHazardState(
        edge_id=101,
        t_eval_s=3600.0,
        p_passable_civ=0.25,
        p_passable_van=0.25,
        p_passable_eng=0.25,
        p_spot=0.0,
        dominant_mechanism=HazardMechanism.TELEMETRY_GAP.value,
        speed_factor=0.0,
        t_block_est_s=None,
        telemetry_observed=False,
        requires_human_review=True,
        avoid_band_civ=False,
    )
    assert verify_zero_silent_false_open([safe_gap_edge]) == []


def test_mc05_monotonicity_check_fails_on_reproduced_frozen_pass4_memory_inversion() -> None:
    """MC-05: Reproduce REAL historical frozen src/pass4_memory.py inversion (yeongdeok_2025:2510 @ 19:10 KST).

    On frozen HazardMemory: pre-latched CIV/VAN hit stalled-heartbeat Branch 2 returning
    0.20/0.22 while unlatched ENG enters Branch 1 returning 0.03643 -> CIV > ENG inversion!
    Prove check_vehicle_class_monotonicity FAILS on frozen HazardMemory and PASSES on HazardMemoryV2.
    """
    cfg_v3 = PASS4V3Config()
    raw_t0 = {
        VehicleClass.CIV: _make_dummy_pass4_eval(VehicleClass.CIV, 0.20, blocked=True),
        VehicleClass.VAN: _make_dummy_pass4_eval(VehicleClass.VAN, 0.22, blocked=True),
        VehicleClass.ENG: _make_dummy_pass4_eval(VehicleClass.ENG, 0.92, blocked=False, mech=HazardMechanism.NONE),
    }
    raw_t1 = {
        VehicleClass.CIV: _make_dummy_pass4_eval(VehicleClass.CIV, 0.00156, blocked=True),
        VehicleClass.VAN: _make_dummy_pass4_eval(VehicleClass.VAN, 0.00600, blocked=True),
        VehicleClass.ENG: _make_dummy_pass4_eval(VehicleClass.ENG, 0.03643, blocked=True),
    }

    # 1. Run frozen HazardMemory -> reproduces real historical inversion CIV=0.20, VAN=0.22 > ENG=0.03643
    frozen_mem = HazardMemory(cfg_v3.to_v2_compat_config())
    for vc, ev in raw_t0.items():
        frozen_mem.update("yeongdeok_2025:2510", 0.0, ev, telemetry_last_update_s=0.0)
    frozen_t1 = {
        vc: frozen_mem.update("yeongdeok_2025:2510", 600.0, ev, telemetry_last_update_s=0.0)
        for vc, ev in raw_t1.items()
    }
    inv_errs = check_vehicle_class_monotonicity(frozen_t1)
    assert len(inv_errs) >= 1, (
        f"Expected frozen HazardMemory to reproduce yeongdeok_2025:2510 inversion, got {frozen_t1}"
    )

    # 2. Run remediated HazardMemoryV2 -> monotone lattice projection eliminates inversion
    v2_mem = HazardMemoryV2(cfg_v3)
    v2_mem.update_all_classes("yeongdeok_2025:2510", 0.0, raw_t0, telemetry_last_update_s=0.0)
    v2_t1 = v2_mem.update_all_classes("yeongdeok_2025:2510", 600.0, raw_t1, telemetry_last_update_s=0.0)
    assert check_vehicle_class_monotonicity(v2_t1) == []
    assert v2_t1[VehicleClass.CIV].p_passable <= v2_t1[VehicleClass.VAN].p_passable <= v2_t1[VehicleClass.ENG].p_passable


def test_mc06_compact_map_overestimate_and_compact_grid_drift_caught() -> None:
    """MC-06: Catch compact-map bound > 1.0 unsafe overestimate and compact-grid +-1.5 km drift."""
    # Naive shortcut overestimates leave-by (1800 s vs exact 1500 s -> bound ratio 1.20 > 1.0)
    chk_bad = verify_conservative_leave_by_bound({0: 1800, 1: 1200}, {0: 1500, 1: 1200})
    assert not chk_bad["passed"]
    assert chk_bad["unsafe_count"] == 1
    assert chk_bad["max_overestimate_s"] == 300
    assert chk_bad["max_bound_ratio"] == pytest.approx(1.2)

    # Conservative bound passes
    chk_ok = verify_conservative_leave_by_bound({0: 1450, 1: 1200}, {0: 1500, 1: 1200})
    assert chk_ok["passed"]
    assert chk_ok["unsafe_count"] == 0

    # Compact 3 km urban grid (Gangneung scale) MUST trigger human review under +-1.5 km drift
    g_compact = DynamicGraph(
        H=3600,
        n_nodes=4,
        tail=[],
        head=[],
        D=[],
        waitable=[True] * 4,
        node_xy=[(0.0, 0.0), (3000.0, 0.0), (0.0, 2800.0), (3000.0, 2800.0)],
    )
    guard_compact = evaluate_compact_grid_geolocation_guard(g_compact, geolocation_uncertainty_m=1500.0)
    assert guard_compact["requires_human_review"] is True
    assert guard_compact["reason_code"] == HumanReviewReason.COMPACT_GRID_GEOLOCATION_AMBIGUITY.value

    # Wide 30 km regional grid does not trip compact-grid ambiguity at 1.5 km
    g_wide = DynamicGraph(
        H=3600,
        n_nodes=4,
        tail=[],
        head=[],
        D=[],
        waitable=[True] * 4,
        node_xy=[(0.0, 0.0), (30000.0, 0.0), (0.0, 25000.0), (30000.0, 25000.0)],
    )
    guard_wide = evaluate_compact_grid_geolocation_guard(g_wide, geolocation_uncertainty_m=1500.0)
    assert guard_wide["requires_human_review"] is False


def test_mc07_ctm_invariants_catch_mass_drift_and_fifo_violation() -> None:
    """MC-07: Catch CTM mass drift, silent vehicle drops (Exp 10 8,064 drop), and non-FIFO knots."""
    non_fifo_td = TimeDependentTravelTimes(
        D_base=[60],
        H=600,
        step_s=300,
        profiles={0: [60, 60, 60]},
    )
    # Inject post-construction / deserialized FIFO corruption (arrival drops 1000 -> 400)
    non_fifo_td.profiles[0] = [1000, 100, 100]
    bad_sim = {
        "max_mass_conservation_rel_err": 2.5e-6,
        "fifo_violations_civ": 1,
        "fifo_violations_van": 0,
        "monotonicity_violations": 0,
        "false_last_exit_lockouts": 0,
        "total_injected_vehicles": 28409.0,
        "d_td": non_fifo_td,
    }
    errs = verify_ctm_invariants(bad_sim, expected_injected_vehicles=36473.0)
    assert any("mass conservation drift" in e for e in errs)
    assert any("FIFO violations" in e for e in errs)
    assert any("non-FIFO profile" in e for e in errs)
    assert any("Injected vehicle mismatch" in e for e in errs)


def _make_mini_fire_context(fire_id: str = "camp_fire_2018") -> dict:
    """Build a tiny real 4-node DynamicGraph + C4_AMR_Graph context for fast behavioral G2/G5 tests."""
    g = DynamicGraph(
        H=7200,
        n_nodes=4,
        tail=[0, 1, 0, 2],
        head=[1, 3, 2, 3],
        D=[120, 120, 180, 180],
        waitable=[True, True, True, True],
        B=[[(3600, INF_TIME)], [(4200, INF_TIME)], [(5400, INF_TIME)], [(6000, INF_TIME)]],
        VBlock=[[(3600, INF_TIME)], [(4200, INF_TIME)], [(5400, INF_TIME)], []],
        node_xy=[(0.0, 0.0), (1000.0, 0.0), (0.0, 1000.0), (20000.0, 20000.0)],
    )
    shelters = [3]
    origin_veh = {0: 40.0, 1: 20.0}
    origin_pop = {0: 72.0, 1: 36.0}
    cfg = RouterConfig(mobilization_horizon_s=1800, occupancy=1.8, lag_safety_buffer_s=1800.0, gate_hold_horizon_s=300.0)
    corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), shelters, max_corridors=4)
    sctm = build_shared_dynamic_ctm_network(g, origin_veh, shelters, corridors, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m)
    arms = build_exp18_ablation_arms(g, origin_veh, shelters, depots=[3], corridors=corridors, include_arm_a=True)
    return {
        "fire_id": fire_id,
        "graph": g,
        "origin_veh": origin_veh,
        "origin_pop": origin_pop,
        "origin_fire_s": {0: 3600, 1: 4200},
        "shelters": shelters,
        "cfg": cfg,
        "corridors": corridors,
        "sctm": sctm,
        "arms": arms,
        "c4_bundle": arms["C4_AMR_Graph"],
    }


def test_mc08_catches_s4_regression_and_greedy_dip() -> None:
    """MC-08: Verify registry completeness (>=12 recurring classes) and real S4/MILP monotonicity checker."""
    assert len(MISTAKE_CLASS_REGISTRY) >= 12
    for mc in MISTAKE_CLASS_REGISTRY:
        assert len(mc.occurrences) >= 2, f"{mc.class_id} must cite >=2 historical occurrences"
        assert mc.enforced_by.startswith("src/campaign_audit.py::")
        assert mc.repro_test.startswith("tests/test_sw5_stress_audit.py::")

    # Real checker fails on S4 > S3 entrapment regression AND on MILP_S4 < MILP_S3 dip
    bad_errs = verify_s4_and_milp_monotonicity(
        7205.0, 7209.0, milp_s3_transported=412, milp_s4_transported=398, context_label="camp_test"
    )
    assert len(bad_errs) == 2
    assert any("S4 entrapment" in e for e in bad_errs)
    assert any("MILP rescue monotonicity" in e for e in bad_errs)

    # Non-finite values are also rejected
    nan_errs = verify_s4_and_milp_monotonicity(float("nan"), 0.0)
    assert any("non-finite" in e for e in nan_errs)

    # Strictly monotone S4 <= S3 and MILP_S4 >= MILP_S3 passes cleanly
    assert verify_s4_and_milp_monotonicity(7205.0, 7205.0, milp_s3_transported=412, milp_s4_transported=420) == []


def test_mc09_manifest_audit_catches_sha256_tamper_and_missing_url(tmp_path: Path) -> None:
    """MC-09: Catch tampered artifact bytes (SHA-256 mismatch) and missing/placeholder source URLs."""
    data_file = tmp_path / "sample_fire.json"
    data_file.write_bytes(b'{"fire": "camp_2018", "ok": true}\n')
    good_sha = hashlib.sha256(data_file.read_bytes()).hexdigest()

    # 1. Missing source URL fails
    m_no_url = tmp_path / "bad_manifest.json"
    m_no_url.write_text(
        json.dumps({"source": "TBD", "artifact": {"path": str(data_file), "sha256": good_sha}}),
        encoding="utf-8",
    )
    res_no_url = audit_data_manifests(tmp_path, manifest_paths=[m_no_url])
    assert not res_no_url.passed
    assert any("source/URL provenance" in v for v in res_no_url.violations)

    # 2. Valid URL + tampered bytes fails SHA-256 check
    m_valid = tmp_path / "data_manifest.json"
    m_valid.write_text(
        json.dumps(
            {
                "url": "https://www.census.gov/data/developers/data-sets/acs-5year.html",
                "artifact": {"path": str(data_file), "sha256": good_sha},
            }
        ),
        encoding="utf-8",
    )
    assert audit_data_manifests(tmp_path, manifest_paths=[m_valid]).passed

    data_file.write_bytes(b'{"fire": "camp_2018", "ok": false}\n')  # 1-field tamper
    res_tamper = audit_data_manifests(tmp_path, manifest_paths=[m_valid])
    assert not res_tamper.passed
    assert any("SHA-256 mismatch" in v for v in res_tamper.violations)


def test_mc10_locked_archive_guard_catches_forbidden_zip_reference(tmp_path: Path) -> None:
    """MC-10: Prove sealed evaluation archive reference is caught immediately."""
    bad_py = tmp_path / "leak_script.py"
    locked_name = "LOCKED_" + "california_" + "aircraft_" + "outlines_2026.zip"
    bad_py.write_text(f'import zipfile\nz = zipfile.ZipFile("{locked_name}")\n', encoding="utf-8")
    res = audit_locked_archive_guard(tmp_path, extra_files=[bad_py], scan_all_code=False)
    assert not res.passed
    assert any("sealed evaluation archive" in v for v in res.violations)

    # Clean repository passes
    assert audit_locked_archive_guard(ROOT, base_ref="84a796e").passed


def test_mc11_layer3_ast_purity_catches_physics_import(tmp_path: Path) -> None:
    """MC-11: Prove Layer 3 AST lint catches illegal physics imports and passes on all real Layer 3 modules."""
    bad_l3 = tmp_path / "leaky_router.py"
    bad_l3.write_text("from src.pass4_v3 import evaluate_pass4_v3_point\n", encoding="utf-8")
    res_bad = audit_layer3_ast_purity(tmp_path, module_paths=[bad_l3])
    assert not res_bad.passed
    assert any("pass4_v3" in v for v in res_bad.violations)

    assert audit_layer3_ast_purity(ROOT).passed


def test_mc12_benchmark_guard_enforces_alternating_trials_and_work_count() -> None:
    """MC-12: Invoke run_gate_g2_benchmark directly to enforce N>=5, OMP=1, Q4/Q7 work, and memory cap."""
    with pytest.raises(ValueError, match="N >= 5"):
        run_gate_g2_benchmark({}, n_trials=3)

    # Empty fire_contexts fails cleanly without ValueError crash
    res_empty = run_gate_g2_benchmark({}, n_trials=5)
    assert not res_empty.passed
    assert any("fire context" in v for v in res_empty.violations)

    mini_ctx = {"camp_fire_2018": _make_mini_fire_context()}

    # Bad OMP_NUM_THREADS is caught by run_gate_g2_benchmark itself
    prev = os.environ.get("OMP_NUM_THREADS")
    try:
        os.environ["OMP_NUM_THREADS"] = "4"
        res_omp = run_gate_g2_benchmark(mini_ctx, n_trials=5)
        assert not res_omp.passed
        assert any("OMP_NUM_THREADS" in v for v in res_omp.violations)

        # Restore single-core pin for candidate Q4/Q7 and memory checks
        os.environ["OMP_NUM_THREADS"] = "1"

        # No-op candidate returning {} fails with error_count > 0 and candidate_work_count == 0
        res_noop = run_gate_g2_benchmark(mini_ctx, n_trials=5, candidate_wrapper_fn=lambda c, hz, t: {})
        assert not res_noop.passed
        assert res_noop.metrics["error_count"] >= 5
        assert res_noop.metrics["candidate_work_count"] == 0

        # 25 MB memory-allocating candidate under 10 MB cap fails candidate tracemalloc guard
        def _leaky_cand(c, hz, t):
            _buf = bytearray(25 * 1024 * 1024)
            return {"bytes": len(_buf)}

        res_mem = run_gate_g2_benchmark(
            mini_ctx, n_trials=5, max_peak_memory_mb=10.0, candidate_wrapper_fn=_leaky_cand
        )
        assert not res_mem.passed
        assert res_mem.metrics["candidate_peak_memory_mb"] >= 20.0
        assert any("Candidate tracemalloc peak memory" in v for v in res_mem.violations)

        # No-op Side A router returning {} fails with work_count == 0 and error_count >= 5
        with patch.object(AdaptiveDualMapRouter, "compute_routing_update", lambda self, t, hz: {}):
            res_noop_a = run_gate_g2_benchmark(mini_ctx, n_trials=5)
            assert not res_noop_a.passed
            assert res_noop_a.metrics["error_count"] >= 5
            assert res_noop_a.metrics["work_count"] == 0
    finally:
        if prev is None:
            os.environ.pop("OMP_NUM_THREADS", None)
        else:
            os.environ["OMP_NUM_THREADS"] = prev


def test_firefighter_operational_realism_audit_rejects_bad_packets_and_accepts_valid_packet() -> None:
    """Gate G4: Reject bare floats, missing reason codes, bad provenance, false-OPEN, and >100 ms ticks."""
    bad_packet = {
        "fire_id": "camp_fire_2018",
        "timezone_name": "",
        "leave_by_intervals": [1800.0, 2400.0],  # bare opaque floats!
        "blocked_roads": [
            {
                "edge_id": 7,
                "road_name": "Skyway",
                "status": "OPEN",  # silent false-OPEN!
                "provenance": "UNKNOWN_BAD_CODE",  # invalid provenance!
                "p_passable_civ": 0.10,
                "p_passable_van": 0.20,
                "p_passable_eng": 0.50,
                "telemetry_observed": False,
            }
        ],
        "silent_false_open_count": 1,
        "requires_human_review": True,
        "human_review_reasons": [],  # missing reason code!
        "tick_runtime_ms": 142.5,  # > 100 ms!
    }
    res_bad = audit_firefighter_realism(bad_packet)
    assert not res_bad.passed
    assert any("IC-1" in v for v in res_bad.violations)
    assert any("IC-2" in v for v in res_bad.violations)
    assert any("IC-3" in v for v in res_bad.violations)
    assert any("IC-4" in v for v in res_bad.violations)
    assert any("IC-5" in v for v in res_bad.violations)

    # Build a valid Incident-Commander packet via build_operational_decision_packet -> PASS
    g_small = DynamicGraph(
        H=7200,
        n_nodes=2,
        tail=[0],
        head=[1],
        D=[60],
        waitable=[True, True],
        B=[[(3600, INF_TIME)]],
        node_xy=[(0.0, 0.0), (15000.0, 15000.0)],
    )
    hz = {
        0: EdgeHazardState(
            edge_id=0,
            t_eval_s=1800.0,
            p_passable_civ=0.12,
            p_passable_van=0.65,
            p_passable_eng=0.90,
            p_spot=0.10,
            dominant_mechanism=HazardMechanism.HEAT_RAD.value,
            speed_factor=0.0,
            t_block_est_s=1800.0,
            telemetry_observed=True,
            requires_human_review=False,
            avoid_band_civ=False,
            q_rad_kw_m2=14.0,
            hard_fire_overlap=True,
        )
    }
    pkt = build_operational_decision_packet(
        "camp_fire_2018",
        g_small,
        {0: 5400},
        hz,
        t_eval_s=1800.0,
        tick_runtime_ms=18.4,
        calibration_region="US",
    )
    res_ok = audit_firefighter_realism(pkt)
    assert res_ok.passed, f"Valid IC packet failed: {res_ok.violations}"
    assert pkt.leave_by_intervals[0].timezone_name == "America/Los_Angeles"
    assert pkt.blocked_roads[0].provenance == RoadBlockageProvenance.RADIANT_HEAT.value
    assert pkt.blocked_roads[0].provenance in ALLOWED_BLOCKAGE_PROVENANCE

    # Verify canonical provenance mapping for spotting & congestion queue
    spot_edge = EdgeHazardState(
        edge_id=2,
        t_eval_s=1800.0,
        p_passable_civ=0.20,
        p_passable_van=0.40,
        p_passable_eng=0.80,
        p_spot=0.85,
        dominant_mechanism=HazardMechanism.NONE.value,
        speed_factor=0.0,
        t_block_est_s=1800.0,
        telemetry_observed=True,
        requires_human_review=True,
        avoid_band_civ=False,
    )
    assert map_edge_to_provenance(spot_edge) == RoadBlockageProvenance.SPOT_EMBER
    clear_jammed = EdgeHazardState(
        edge_id=3,
        t_eval_s=1800.0,
        p_passable_civ=1.0,
        p_passable_van=1.0,
        p_passable_eng=1.0,
        p_spot=0.0,
        dominant_mechanism=HazardMechanism.NONE.value,
        speed_factor=1.0,
        t_block_est_s=None,
        telemetry_observed=True,
        requires_human_review=False,
        avoid_band_civ=False,
    )
    assert map_edge_to_provenance(clear_jammed, congestion_mult=3.2) == RoadBlockageProvenance.CONGESTION_QUEUE


def test_rendered_markdown_report_passes_wording_lint_zero_violations() -> None:
    """Rendered Markdown audit report must have 0 em dashes and 0 wording violations."""
    dummy_gate = {
        "gate_id": "G0",
        "name": "Stub",
        "passed": True,
        "summary": "Clean.",
        "violations": [],
        "metrics": {"axes": {}, "per_fire": {}, "profile_limiters": [], "packet_audits": {}, "raw_84a796e_native_gaps": {}},
    }
    report = {
        "schema_version": "wfg.campaign_audit.v1",
        "generated_utc": "2026-12-25T00:00:00Z",
        "disclaimer": "All simulation metrics are model outputs on reconstructed fire timing in simulated scenarios.",
        "repo_root": str(ROOT),
        "branch": "campaign27/sw5-stress-audit-harness",
        "head_sha": "84a796e",
        "base_ref": "84a796e",
        "total_wall_s": 1.0,
        "overall_passed": True,
        "gates": {gid: {**dummy_gate, "gate_id": gid} for gid in ("G0", "G1", "G2", "G3", "G4", "G5")},
        "mistake_class_registry": [
            {
                "class_id": mc.class_id,
                "title": mc.title,
                "enforcement_level": mc.enforcement_level,
                "why_not_higher": mc.why_not_higher,
                "enforced_by": mc.enforced_by,
                "repro_test": mc.repro_test,
            }
            for mc in MISTAKE_CLASS_REGISTRY
        ],
    }
    md = render_campaign_audit_markdown(report)
    assert audit_wording_lint_text(md, "SW5_AUDIT_REPORT.md") == []


def test_g0_on_current_worktree_passes() -> None:
    """Gate G0 on this worktree against base 84a796e must pass cleanly."""
    res = run_gate_g0(ROOT, base_ref="84a796e", check_working_tree=True)
    assert res.passed, f"Gate G0 failed on worktree: {res.violations}"


# ---------------------------------------------------------------------------
# Regression Tests Closing Every Adversary 1 & Adversary 2 Finding
# ---------------------------------------------------------------------------

def test_g0_fail_closed_on_invalid_base_ref(tmp_path: Path) -> None:
    repo = _git_init_repo(tmp_path)
    res = run_gate_g0(repo, base_ref="nonexistent_ref_xyz999", check_working_tree=False)
    assert not res.passed
    assert any("Invalid git base_ref" in v for v in res.violations)


def test_g0_1_catches_git_mv_rename_and_hazard_interface_data_loader(tmp_path: Path) -> None:
    repo = _git_init_repo(tmp_path)
    (repo / "src" / "hazard_interface.py").write_text("# frozen\n", encoding="utf-8")
    (repo / "src" / "data_loader.py").write_text("# frozen\n", encoding="utf-8")
    (repo / "results").mkdir()
    (repo / "results" / "frozen_out.json").write_text("{}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "Add frozen baselines"], check=True)
    base_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()

    subprocess.run(["git", "-C", str(repo), "mv", "src/ctm_traffic.py", "src/ctm_moved.py"], check=True)
    subprocess.run(["git", "-C", str(repo), "mv", "results/frozen_out.json", "moved.json"], check=True)
    (repo / "src" / "hazard_interface.py").write_text("# edited\n", encoding="utf-8")
    (repo / "src" / "data_loader.py").write_text("# edited\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "Rename and edit frozen"], check=True)

    res = audit_frozen_paths(repo, base_ref=base_sha)
    assert not res.passed
    for expected in ("src/ctm_traffic.py", "results/frozen_out.json", "src/hazard_interface.py", "src/data_loader.py"):
        assert any(expected in v for v in res.violations), f"Missed {expected} in {res.violations}"


def test_g0_2_catches_working_tree_merge_commit_and_committer_leaks(tmp_path: Path) -> None:
    # 1. Working-tree staged + untracked watermarks
    r1 = _git_init_repo(tmp_path / "wt")
    b1 = subprocess.run(["git", "-C", str(r1), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    tok_gen = "Generated" + " with " + "Claude" + " Code"
    (r1 / "src" / "staged.py").write_text(f"# {tok_gen}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(r1), "add", "src/staged.py"], check=True)
    (r1 / "untracked.md").write_text(f"{tok_gen}\n", encoding="utf-8")
    res_wt = audit_git_hygiene(r1, base_ref=b1, check_working_tree=True)
    assert not res_wt.passed
    assert any("[staged]" in v for v in res_wt.violations)
    assert any("[untracked]" in v for v in res_wt.violations)

    # 2. Merge commit + committer identity leak
    r2 = _git_init_repo(tmp_path / "merge")
    b2 = subprocess.run(["git", "-C", str(r2), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run(["git", "-C", str(r2), "checkout", "-q", "-b", "side"], check=True)
    (r2 / "a.txt").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(r2), "add", "a.txt"], check=True)
    subprocess.run(["git", "-C", str(r2), "commit", "-q", "-m", "Side"], check=True)
    subprocess.run(["git", "-C", str(r2), "checkout", "-q", "-"], check=True)
    (r2 / "b.txt").write_text("b\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(r2), "add", "b.txt"], check=True)
    subprocess.run(["git", "-C", str(r2), "commit", "-q", "-m", "Main"], check=True)
    bad_committer_name = "Claude" + " Code"
    bad_committer_email = "noreply@" + "anthropic" + ".com"
    env_m = dict(
        os.environ,
        GIT_AUTHOR_NAME="Siyeong Park",
        GIT_AUTHOR_EMAIL="noreply@example.com",
        GIT_COMMITTER_NAME=bad_committer_name,
        GIT_COMMITTER_EMAIL=bad_committer_email,
    )
    subprocess.run(
        ["git", "-C", str(r2), "merge", "-q", "--no-ff", "side", "-m", "Merge side"],
        env=env_m,
        check=True,
    )
    res_m = audit_git_hygiene(r2, base_ref=b2)
    assert not res_m.passed
    assert any("committer" in v for v in res_m.violations)


def test_g0_3_wording_lint_closes_bypasses_and_is_diff_aware(tmp_path: Path) -> None:
    bypasses = [
        "Honoapiilani Hwy is closed at 15:20 HST.",
        "The closed road will be closed at 09:00; Keawe St is cut off.",
        "Modeled roads are closed (unlike historical road closures).",
        "With no contraflow delay, our model achieves 412 lives saved.",
        "Evacuees have a narrow 30-minute window before fire arrival.",
        "Our model achieves 412 lives\nsaved before the evacuation\nwindow closes and roads are\nclosed.",
        'Our model achieved "412 lives saved" while roads stayed "closed" in the "evacuation window".',
        "```inline```\n412 lives saved \u2014 roads are closed during the evacuation window.",
        "Fast single-core routing---under 30 ms per tick.",
    ]
    for sample in bypasses:
        errs = audit_wording_lint_text(sample, "sample.md")
        assert len(errs) >= 1, f"Wording bypass slipped past lint: {sample!r}"

    # Diff-aware on modified existing files: old untouched em dash passes, new clean append passes, uppercase .MD fails
    repo = _git_init_repo(tmp_path)
    (repo / "EXISTING.md").write_text("Old legacy line \u2014 untouched.\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "EXISTING.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "Add legacy doc"], check=True)
    base_sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    (repo / "EXISTING.md").write_text("Old legacy line \u2014 untouched.\n\nClean new time interval section.\n", encoding="utf-8")
    assert audit_wording_lint(repo, base_ref=base_sha).passed

    (repo / "REPORT.MD").write_text("Fast routing---under 30 ms.\n", encoding="utf-8")
    res_upper = audit_wording_lint(repo, base_ref=base_sha)
    assert not res_upper.passed
    assert any("REPORT.MD" in v for v in res_upper.violations)


def test_g0_4_manifest_catches_unresolved_null_sha_and_synthetic_urls(tmp_path: Path) -> None:
    art = tmp_path / "sample.json"
    art.write_text('{"ok": true}\n', encoding="utf-8")
    good_sha = hashlib.sha256(art.read_bytes()).hexdigest()
    fake_sha = "0" * 64

    # 1. filename key + example.com synthetic URL
    m1 = tmp_path / "m1_manifest.json"
    m1.write_text(json.dumps({"url": "https://example.com/synthetic", "a": {"filename": "sample.json", "sha256": fake_sha}}), encoding="utf-8")
    assert not audit_data_manifests(tmp_path, manifest_paths=[m1]).passed

    # 2. Dict-keyed relative file + synthetic source
    m2 = tmp_path / "m2_manifest.json"
    m2.write_text(json.dumps({"source": "synthetic_generator", "files": {"sample.json": {"sha256": fake_sha}}}), encoding="utf-8")
    assert not audit_data_manifests(tmp_path, manifest_paths=[m2]).passed

    # 3. Unresolved SHA (no file path) fails closed
    m3 = tmp_path / "m3_manifest.json"
    m3.write_text(json.dumps({"url": "https://www.census.gov/data.html", "orphan_sha256": good_sha}), encoding="utf-8")
    res_m3 = audit_data_manifests(tmp_path, manifest_paths=[m3])
    assert not res_m3.passed
    assert res_m3.metrics["unresolved_sha_count"] == 1

    # 4. Null SHA + localhost URL fails
    m4 = tmp_path / "m4_manifest.json"
    m4.write_text(
        json.dumps(
            {
                "items": [
                    {"url": "http://localhost/fake", "path": str(art), "sha256": good_sha},
                    {"url": "https://www.census.gov/data.html", "path": str(art), "sha256": None},
                ]
            }
        ),
        encoding="utf-8",
    )
    assert not audit_data_manifests(tmp_path, manifest_paths=[m4]).passed


def test_g0_5_locked_archive_guard_catches_lowercase_glob_concat_tests_ipynb(tmp_path: Path) -> None:
    repo = _git_init_repo(tmp_path)
    base_sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    (repo / "tests").mkdir()
    tail_tok = "aircraft_" + "outlines_2026"
    (repo / "src" / "a.py").write_text(f'p = "locked_california_{tail_tok}.zip"\n', encoding="utf-8")
    (repo / "src" / "b.py").write_text('import glob; glob.glob("LOCKED_" + "*.zip")\n'.replace('" + "', ""), encoding="utf-8")
    (repo / "src" / "c.py").write_text(f'p = "LOCKED_" + "california_{tail_tok}.zip"\n', encoding="utf-8")
    (repo / "tests" / "test_x.py").write_text(f'p = "LOCKED_california_{tail_tok}.zip"\n', encoding="utf-8")
    (repo / "nb.ipynb").write_text(f'{{"cells":[{{"source":["LOCKED_california_{tail_tok}.zip"]}}]}}\n', encoding="utf-8")
    res = audit_locked_archive_guard(repo, base_ref=base_sha)
    assert not res.passed
    assert res.metrics["sealed_archive_violations"] >= 5


def test_g0_6_layer3_ast_catches_relative_alias_and_new_router_module(tmp_path: Path) -> None:
    repo = _git_init_repo(tmp_path)
    (repo / "src" / "dynamic_router.py").write_text(
        "from . import pass4_v3\nfrom src import pass4\nfrom src.sat_layers import x\n",
        encoding="utf-8",
    )
    (repo / "src" / "custom_layer3_router.py").write_text("from src.satellite_uncertainty import u\n", encoding="utf-8")
    res = audit_layer3_ast_purity(repo)
    assert not res.passed
    assert res.metrics["ast_violations"] >= 4


def test_cross_worktree_cli_isolation_fails_on_broken_candidate_repo(tmp_path: Path) -> None:
    cand = _git_init_repo(tmp_path / "broken_cand")
    (cand / "src" / "__init__.py").write_text("", encoding="utf-8")
    (cand / "src" / "dynamic_router.py").write_text("raise RuntimeError('BROKEN CANDIDATE ROUTER')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(cand), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(cand), "commit", "-q", "-m", "Break router"], check=True)
    base_sha = subprocess.run(["git", "-C", str(cand), "rev-parse", "HEAD~1"], capture_output=True, text=True, check=True).stdout.strip()

    out_json = tmp_path / "broken_audit.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "wfg_campaign_gate.py"),
            "--base-ref",
            base_sha,
            "--target-repo",
            str(cand),
            "--fires",
            "gangneung_2023",
            "--out-json",
            str(out_json),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    rep = json.loads(out_json.read_text(encoding="utf-8"))
    assert rep["overall_passed"] is False
    assert rep["gates"]["G1"]["passed"] is False
    assert rep["gates"]["G2"]["passed"] is False
    assert rep["gates"]["G4"]["passed"] is False
    assert rep["gates"]["G5"]["passed"] is False


def test_g3_pytest_defaults_to_candidate_tests_dir(tmp_path: Path) -> None:
    cand = _git_init_repo(tmp_path / "cand_tests")
    (cand / "tests").mkdir()
    (cand / "tests" / "test_candidate_ok.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    res = run_gate_g3_pytest(cand, skip_pytest=False)
    assert res.passed, f"Expected candidate tests/ to pass: {res.violations}"
    assert res.metrics["targets"] == ["tests"]


def test_g1_axes_fail_when_zero_required_fires_executed() -> None:
    empty: dict = {}
    assert not run_axis1_sensor_blackouts(empty, durations_min=(60,)).passed
    assert not run_axis2_arrival_lag_sweeps(empty, lags_min=(0,)).passed
    assert not run_axis3_compact_grid_drift(empty).passed
    assert not run_axis4_partial_compliance(empty, compliance_fracs=(0.5,)).passed
    assert not run_axis5_mid_corridor_sudden_blockages(empty).passed
    assert not run_axis6_contraflow_setup_delays(empty, setup_delays_s=(0,)).passed
    assert not run_axis7_cross_country_ood_transfer(empty).passed


def test_verify_ctm_invariants_catches_d_td_civ_and_d_td_van_corruption() -> None:
    bad_civ = TimeDependentTravelTimes(D_base=[60], H=600, step_s=300, profiles={0: [60, 60, 60]})
    bad_van = TimeDependentTravelTimes(D_base=[60], H=600, step_s=300, profiles={0: [60, 60, 60]})
    bad_civ.profiles[0] = [1000, 100, 100]
    bad_van.profiles[0] = [1000, 100, 100]
    sim = {"max_mass_conservation_rel_err": 0.0, "d_td_civ": bad_civ, "d_td_van": bad_van}
    errs = verify_ctm_invariants(sim)
    assert any("d_td_civ" in e for e in errs)
    assert any("d_td_van" in e for e in errs)


def test_axis2_lag_bound_fails_when_lag_exceeds_safety_buffer() -> None:
    mini = _make_mini_fire_context("gangneung_2023")
    res = run_axis2_arrival_lag_sweeps({"gangneung_2023": mini}, lags_min=(180,))
    assert not res.passed
    assert res.metrics["unsafe_leave_by_count"] > 0


def test_g4_builder_and_auditor_edge_cases_and_bypass_closures() -> None:
    g = DynamicGraph(
        H=7200, n_nodes=2, tail=[0], head=[1], D=[60], waitable=[True, True],
        B=[[(3600, INF_TIME)]], node_xy=[(0.0, 0.0), (20000.0, 20000.0)],
    )
    # 1. INF_TIME does not raise OverflowError and emits OPEN_HORIZON
    pkt_inf = build_operational_decision_packet("camp_fire_2018", g, {0: INF_TIME}, {}, t_eval_s=1800.0, tick_runtime_ms=5.0)
    assert pkt_inf.leave_by_intervals[0].status == "OPEN_HORIZON"
    assert audit_firefighter_realism(pkt_inf).passed

    # 2. Overdue leave-by (lb < t_eval) is BLOCKED_NOW, not DEPART_IMMEDIATELY
    pkt_od = build_operational_decision_packet("camp_fire_2018", g, {0: 600}, {}, t_eval_s=3600.0, tick_runtime_ms=5.0)
    assert pkt_od.leave_by_intervals[0].status == "BLOCKED_NOW"

    # 3. VAN/ENG blackout silent false-OPEN counted and rejected
    hz_van_fo = {
        0: EdgeHazardState(
            edge_id=0, t_eval_s=1800.0, p_passable_civ=0.25, p_passable_van=1.0, p_passable_eng=1.0,
            p_spot=0.0, dominant_mechanism=HazardMechanism.TELEMETRY_GAP.value, speed_factor=0.0,
            t_block_est_s=None, telemetry_observed=False, requires_human_review=True, avoid_band_civ=False,
        )
    }
    pkt_fo = build_operational_decision_packet("camp_fire_2018", g, {0: 5400}, hz_van_fo, t_eval_s=1800.0, tick_runtime_ms=5.0)
    assert pkt_fo.silent_false_open_count == 1
    assert not audit_firefighter_realism(pkt_fo).passed

    # 4. Unknown fire_id fails G4 cleanly unless explicit timezone/issue_utc provided
    pkt_unk = build_operational_decision_packet("creek_2020", g, {0: 5400}, {}, t_eval_s=1800.0, tick_runtime_ms=5.0)
    assert pkt_unk.timezone_name == ""
    assert not audit_firefighter_realism(pkt_unk).passed
    pkt_explicit = build_operational_decision_packet(
        "creek_2020", g, {0: 5400}, {}, t_eval_s=1800.0, tick_runtime_ms=5.0,
        timezone_name="America/Los_Angeles", issue_utc="2020-09-05T00:00:00Z", fire_region="US",
    )
    assert audit_firefighter_realism(pkt_explicit).passed

    # 5. Auditor handles None silent_false_open_count without TypeError and blocks status smuggling / wrong types
    res_none = audit_firefighter_realism(
        {
            "fire_id": "camp_fire_2018",
            "timezone_name": "America/Los_Angeles",
            "leave_by_intervals": [],
            "silent_false_open_count": None,
            "requires_human_review": False,
            "human_review_reasons": ["TELEMETRY_GAP"],
            "tick_runtime_ms": -5.0,
            "blocked_roads": [
                {
                    "edge_id": 7,
                    "road_name": "Skyway",
                    "status": "PASSABLE",
                    "provenance": "TELEMETRY_GAP",
                    "p_passable_civ": 1.0,
                    "telemetry_observed": "False",
                }
            ],
        }
    )
    assert not res_none.passed
    assert any("silent_false_open_count" in v for v in res_none.violations)
    assert any("negative tick_runtime_ms" in v for v in res_none.violations)
    assert any("invalid/smuggled status" in v for v in res_none.violations)
    assert any("contradictory" in v for v in res_none.violations)


def test_g5_catches_nondeterministic_router_and_empty_contexts() -> None:
    res_empty = run_gate_g5_determinism_and_signoff({}, ())
    assert not res_empty.passed

    mini = _make_mini_fire_context("lahaina_2023")
    calls = {"n": 0}
    orig = AdaptiveDualMapRouter.compute_routing_update

    def _nondet(self, *args, **kwargs):
        out = orig(self, *args, **kwargs)
        calls["n"] += 1
        out["switches"] = calls["n"]
        return out

    with patch.object(AdaptiveDualMapRouter, "compute_routing_update", _nondet):
        res_nd = run_gate_g5_determinism_and_signoff({"lahaina_2023": mini}, ())
    assert not res_nd.passed
    assert res_nd.metrics["router_bit_exact"] is False


def test_g02_catches_ephemeral_harness_scratch_path_leak(tmp_path: Path) -> None:
    repo = _git_init_repo(tmp_path)
    base_sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    leaked_path = "/" + "Users/jp/." + "gem" + "ini/anti" + "gravity/brain/x/scra" + "tch/wt" + "-sw2/file.json"
    (repo / "manifest.json").write_text(json.dumps({"resolved_path": leaked_path}), encoding="utf-8")
    res = audit_git_hygiene(repo, base_ref=base_sha, check_working_tree=True)
    assert not res.passed
    assert any("forbidden attribution token" in v for v in res.violations)
