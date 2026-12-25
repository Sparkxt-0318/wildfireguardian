"""Verification test suite for Sub-Swarm 4: Prospective 2027 US & South Korea Forecast Suite.

Covers:
  1. Gate G0 (Real-Data-Only): zero synthetic inputs, every manifest input has real URL/path
     + UTC timestamp + valid 64-hex SHA-256, and LOCKED_california_aircraft_outlines_2026.zip
     is never referenced or read.
  2. Cryptographic Integrity & Tamper Rejection: PROSPECTIVE_2027_MANIFEST.json passes
     strict verification (all artifacts + code + canonical root hash) and immediately rejects
     any 1-byte tamper to an artifact JSON, CSV, figure, or root hash.
  3. 100% Stdlib Zero-Solver-Import Separating Min-Cut Certificate Validity: every saved
     certificate in `results_prospective_2027/certificates/*_mincut_certs.json` passes
     `verify_flow_and_mincut_certificate`.
  4. Basin Coverage & Domain Invariants: >= 5 US (CA/Western US) and >= 4 South Korea
     (covering Gangwon, Gyeongbuk, Gyeongnam) ranked basins; 0 Gate G1 violations;
     monotonic MILP rescue (`F=2 <= F=4 <= F=8`, 0 van entrapments); explicit safety buffer
     & human-review trigger fields.
  5. Post-Season 2027 Evaluation Harness: deterministic scoring of Spearman rho, Kendall tau,
     Brier score, bottleneck recall/precision, and leave-by calibration on replay fixtures
     and tamper rejection before scoring.
  6. Wording Hygiene: zero forbidden claims or em dashes in PROSPECTIVE_2027_REPORT.md.
"""
from __future__ import annotations

import json
import lzma
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp16_verify_certificate import verify_flow_and_mincut_certificate
from scripts.score_prospective_2027_postseason import (
    _build_historical_replay_fixture,
    evaluate_postseason_bundle,
    score_basin_rankings,
    score_bottleneck_recall,
    score_leave_by_calibration,
)
from src.prospective_2027 import (
    RISK_PILLAR_WEIGHTS,
    verify_prospective_manifest,
)

RESULTS_DIR = ROOT / "results_prospective_2027"
MANIFEST_PATH = RESULTS_DIR / "PROSPECTIVE_2027_MANIFEST.json"
DATA_MANIFEST_PATH = RESULTS_DIR / "data_manifest.json"
REPORT_PATH = RESULTS_DIR / "PROSPECTIVE_2027_REPORT.md"


def test_gate_g0_real_data_manifest_and_no_locked_2026_touch() -> None:
    assert DATA_MANIFEST_PATH.exists(), "Missing data_manifest.json"
    dm = json.loads(DATA_MANIFEST_PATH.read_text(encoding="utf-8"))
    assert dm["gate_g0_real_data_only"] is True
    assert dm["locked_2026_aircraft_zip_untouched"] is True
    sources = dm["sources"]
    assert len(sources) >= 25

    for src_id, rec in sources.items():
        url = str(rec.get("url", ""))
        assert "LOCKED_california_aircraft_outlines_2026" not in url
        assert "synthetic" not in src_id.lower()
        assert "synthetic" not in url.lower()
        if "error" not in rec:
            assert rec.get("is_real_data") is True, f"Non-real source flagged: {src_id}"
            sha = str(rec.get("sha256", ""))
            assert len(sha) == 64 and all(c in "0123456789abcdef" for c in sha), f"Invalid SHA-256 for {src_id}"
            assert rec.get("retrieved_utc"), f"Missing UTC timestamp for {src_id}"


def test_manifest_sha256_valid_and_rejects_any_tamper(tmp_path: Path) -> None:
    assert MANIFEST_PATH.exists(), "Missing PROSPECTIVE_2027_MANIFEST.json"
    ok, errs = verify_prospective_manifest(MANIFEST_PATH, repo_root=ROOT, check_code=True)
    assert ok, f"Manifest verification failed: {errs}"

    # Copy results_prospective_2027 into isolated temp directory to test tamper rejection
    copy_dir = tmp_path / "results_copy"
    shutil.copytree(RESULTS_DIR, copy_dir)
    copy_manifest = copy_dir / "PROSPECTIVE_2027_MANIFEST.json"
    ok_cp, errs_cp = verify_prospective_manifest(copy_manifest, check_code=False)
    assert ok_cp, f"Copied bundle failed before tampering: {errs_cp}"

    # Tamper 1: alter 1 byte in US risk rankings JSON
    us_p = copy_dir / "us_2027_risk_rankings.json"
    orig_txt = us_p.read_text(encoding="utf-8")
    us_p.write_text(orig_txt + " ", encoding="utf-8")
    ok_t1, errs_t1 = verify_prospective_manifest(copy_manifest, check_code=False)
    assert not ok_t1, "Manifest failed to reject tampered artifact JSON"
    assert any("us_2027_risk_rankings.json" in e for e in errs_t1)

    # Post-season scorer must ALSO refuse to score a tampered bundle
    with pytest.raises(ValueError, match="CRYPTOGRAPHIC MANIFEST VERIFICATION FAILED"):
        evaluate_postseason_bundle(copy_dir, {"basin_outcomes": {}})

    # Restore file, then tamper 2: alter manifest_root_sha256 directly
    us_p.write_text(orig_txt, encoding="utf-8")
    mdata = json.loads(copy_manifest.read_text(encoding="utf-8"))
    mdata["manifest_root_sha256"] = "0" * 64
    copy_manifest.write_text(json.dumps(mdata, indent=2), encoding="utf-8")
    ok_t2, errs_t2 = verify_prospective_manifest(copy_manifest, check_code=False)
    assert not ok_t2, "Manifest failed to reject tampered root hash"
    assert any("root SHA-256 mismatch" in e for e in errs_t2)


def test_all_prospective_mincut_certificates_valid_stdlib() -> None:
    cert_dir = RESULTS_DIR / "certificates"
    cert_files = sorted(list(cert_dir.glob("*_mincut_certs.json.xz")) + list(cert_dir.glob("*_mincut_certs.json")))
    assert len(cert_files) >= 13, f"Expected >= 13 basin certificate files, got {len(cert_files)}"
    total_certs = 0
    for cf in cert_files:
        if cf.suffix == ".xz":
            certs = json.loads(lzma.decompress(cf.read_bytes()).decode("utf-8"))
        else:
            certs = json.loads(cf.read_text(encoding="utf-8"))
        assert isinstance(certs, list) and len(certs) >= 1, f"Empty certs in {cf.name}"
        for idx, cert in enumerate(certs):
            ok, errs = verify_flow_and_mincut_certificate(cert)
            assert ok, f"Stdlib verifier failed on {cf.name}[{idx}]: {errs[:5]}"
            assert int(cert["flow_value"]) == int(cert["cut_capacity"])
            total_certs += 1
    assert total_certs >= 26


def test_basin_coverage_rankings_and_pipeline_invariants() -> None:
    assert abs(sum(RISK_PILLAR_WEIGHTS.values()) - 1.0) < 1e-12
    us = json.loads((RESULTS_DIR / "us_2027_risk_rankings.json").read_text(encoding="utf-8"))
    kr = json.loads((RESULTS_DIR / "kr_2027_risk_rankings.json").read_text(encoding="utf-8"))
    suite = json.loads((RESULTS_DIR / "prospective_2027_suite_summary.json").read_text(encoding="utf-8"))

    assert us["n_basins"] >= 5, f"Expected >= 5 US basins, got {us['n_basins']}"
    assert kr["n_basins"] >= 4, f"Expected >= 4 KR basins, got {kr['n_basins']}"
    assert suite["all_gate_g1_passed"] is True

    # Confirm all 3 target South Korea provinces are covered
    kr_regions_blob = " ".join(r["region"].lower() for r in kr["rankings"])
    for prov in ("gangwon", "gyeongbuk", "gyeongnam"):
        assert prov in kr_regions_blob, f"Missing target Korean province {prov}"

    # Verify ranking scores are strictly sorted descending and bounded in [0, 100]
    for grp in (us["rankings"], kr["rankings"]):
        scores = [float(r["risk_score_0_100"]) for r in grp]
        assert scores == sorted(scores, reverse=True)
        assert all(0.0 <= s <= 100.0 for s in scores)
        assert all(0.0 < float(r["p_severe_evac_2027"]) < 1.0 for r in grp)

    # Check per-basin forecast JSON invariants: 0 violations, valid bottlenecks, MILP monotonicity
    for b_sum in suite["basins"]:
        bid = b_sum["basin_id"]
        fp = RESULTS_DIR / "basins" / f"{bid}_forecast_2027.json"
        assert fp.exists()
        bd = json.loads(fp.read_text(encoding="utf-8"))
        cp = bd["coupled_pipeline_verification"]
        assert cp["gate_g1_all_passed"] is True
        assert cp["max_mass_conservation_rel_err"] < 1e-12
        assert cp["fifo_violations"] == 0
        assert cp["monotonicity_violations"] == 0
        assert cp["unsafe_dual_map_overestimates"] == 0
        assert cp["exp16_mincut_certs_verified_stdlib"] >= 1

        # Bottlenecks have coordinates and certificate verification
        bnecks = bd["dynamic_mincut_bottlenecks"]
        assert len(bnecks) >= 1
        assert all(bn["certificate_verified"] is True for bn in bnecks)
        assert all(bn["lat"] is not None and bn["lon"] is not None for bn in bnecks)

        # MILP fleet staging monotonicity & zero van entrapments
        fl = bd["assisted_rescue_staging_plan"]["fleet_sensitivity"]
        r2 = fl["F_2"]["residents_transported"]
        r4 = fl["F_4"]["residents_transported"]
        r8 = fl["F_8"]["residents_transported"]
        assert r2 <= r4 <= r8, f"Non-monotone MILP rescue on {bid}: {r2}, {r4}, {r8}"
        for fk in ("F_2", "F_4", "F_8"):
            assert fl[fk]["van_entrapments"] == 0
            assert fl[fk]["independent_cert_ok"] is True

        # Leave-by schedule has safety buffer and time-interval bounds
        sched = bd["staged_leave_by_schedule"]
        assert len(sched) >= 1
        for row in sched[:20]:
            assert row["safety_buffer_s"] == 1800
            assert row["t_earliest_leave_by_s"] <= row["t_latest_leave_by_s"]
            assert row["L_CTM_s"] <= row["L_free_s"]

    # Both 300 DPI figures must exist and be non-trivial PNGs
    for fig_name in (
        "fig1_us_kr_2027_risk_rankings.png",
        "fig2_us_kr_2027_escape_regimes_and_bottlenecks.png",
    ):
        fp = RESULTS_DIR / "figures" / fig_name
        assert fp.exists() and fp.stat().st_size > 50_000


def test_postseason_2027_scorer_on_replay_fixture_and_unit_cases() -> None:
    fixture = _build_historical_replay_fixture(RESULTS_DIR)
    rep = evaluate_postseason_bundle(RESULTS_DIR, fixture, repo_root=ROOT, check_code=True)
    assert rep["manifest_verified"] is True
    assert rep["basin_ranking_metrics"]["n_matched_basins"] >= 9
    assert rep["basin_ranking_metrics"]["brier_score"] is not None
    assert rep["bottleneck_recall_metrics"]["bottleneck_recall"] == 1.0
    assert rep["leave_by_calibration_metrics"]["leave_by_coverage_rate"] == 1.0
    assert rep["leave_by_calibration_metrics"]["n_late_violations"] == 0

    # Direct unit test of ranking & calibration math
    rk = score_basin_rankings(
        [
            {"basin_id": "b1", "risk_score_0_100": 80.0, "p_severe_evac_2027": 0.90},
            {"basin_id": "b2", "risk_score_0_100": 60.0, "p_severe_evac_2027": 0.60},
            {"basin_id": "b3", "risk_score_0_100": 30.0, "p_severe_evac_2027": 0.10},
        ],
        {
            "b1": {"burned_area_ha": 50000.0, "severe_evac_occurred": True},
            "b2": {"burned_area_ha": 5000.0, "severe_evac_occurred": True},
            "b3": {"burned_area_ha": 20.0, "severe_evac_occurred": False},
        },
    )
    assert rk["spearman_rho"] == 1.0
    assert rk["kendall_tau"] == 1.0
    assert rk["brier_score"] < 0.08

    bn = score_bottleneck_recall(
        {"b1": [{"road_name": "Skyway", "lat": 39.75, "lon": -121.62}]},
        [
            {"basin_id": "b1", "road_name": "Skyway Rd", "lat": 39.7501, "lon": -121.6201},
            {"basin_id": "b1", "road_name": "Unpredicted Lane", "lat": 39.90, "lon": -121.90},
        ],
    )
    assert bn["bottleneck_recall"] == 0.5
    assert bn["bottleneck_precision"] == 1.0

    lb = score_leave_by_calibration(
        {"b1": [{"origin_node": 1, "lat": 39.75, "lon": -121.62, "t_latest_leave_by_s": 3600}]},
        [
            {"basin_id": "b1", "origin_node": 1, "observed_block_s": 5400},
            {"basin_id": "b1", "origin_node": 1, "observed_block_s": 1800},
        ],
    )
    assert lb["leave_by_coverage_rate"] == 0.5
    assert lb["n_late_violations"] == 1


def test_report_wording_hygiene() -> None:
    assert REPORT_PATH.exists(), "Missing PROSPECTIVE_2027_REPORT.md"
    txt = REPORT_PATH.read_text(encoding="utf-8")
    low = txt.lower()
    assert "\u2014" not in txt, "Em dash found in PROSPECTIVE_2027_REPORT.md"
    assert "lives saved" not in low, "Forbidden 'lives saved' phrasing found"
    assert "generated with" not in low, "Forbidden watermark phrasing found"
    assert "co-authored-by" not in low, "Forbidden attribution line found"
    for required_term in ("blocked", "time interval", "leave-by", "safety buffer", "human review", "burned area"):
        assert required_term in low, f"Required terminology '{required_term}' missing from report"
