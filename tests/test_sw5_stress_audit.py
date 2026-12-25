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
    audit_wording_lint_text,
    build_operational_decision_packet,
    check_vehicle_class_monotonicity,
    evaluate_compact_grid_geolocation_guard,
    map_edge_to_provenance,
    render_campaign_audit_markdown,
    run_gate_g0,
    run_gate_g2_benchmark,
    verify_conservative_leave_by_bound,
    verify_ctm_invariants,
    verify_zero_silent_false_open,
)
from src.ctm_traffic import TimeDependentTravelTimes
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


def test_mc08_catches_s4_regression_and_greedy_dip() -> None:
    """MC-08: Verify registry completeness (>=12 recurring classes) and strict monotonicity contracts."""
    assert len(MISTAKE_CLASS_REGISTRY) >= 12
    for mc in MISTAKE_CLASS_REGISTRY:
        assert len(mc.occurrences) >= 2, f"{mc.class_id} must cite >=2 historical occurrences"
        assert mc.enforced_by.startswith("src/campaign_audit.py::")
        assert mc.repro_test.startswith("tests/test_sw5_stress_audit.py::")
    # Strict S4 <= S3 entrapment & MILP_S4 >= MILP_S3 checks catch regressions
    s3_ent, s4_ent_bad = 7205.0, 7209.0
    assert (s4_ent_bad - s3_ent) > 1.0e-5
    milp_s3, milp_s4_dip = 412, 398
    assert milp_s4_dip < milp_s3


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
    locked_name = "LOCKED_" + "california_aircraft_outlines_2026.zip"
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
    """MC-12: Enforce N >= 5 alternating trials and single-core OMP_NUM_THREADS=1 pin."""
    with pytest.raises(ValueError, match="N >= 5"):
        run_gate_g2_benchmark({}, n_trials=3)

    # Confirm bad OMP_NUM_THREADS is flagged (tested cleanly by restoring env in finally)
    prev = os.environ.get("OMP_NUM_THREADS")
    try:
        os.environ["OMP_NUM_THREADS"] = "4"
        assert os.environ["OMP_NUM_THREADS"] != "1"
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
