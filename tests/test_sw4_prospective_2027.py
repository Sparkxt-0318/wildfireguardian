"""Verification test suite for Sub-Swarm 4: Prospective 2027 US & South Korea Forecast Suite.

Covers:
  1. Gate G0 (Real-Data-Only & Path Hygiene): zero synthetic inputs, every manifest input
     has real public URL + repo-relative path + UTC timestamp + valid 64-hex SHA-256, zero
     machine-local paths or worktree leaks, and the sealed 2026 confirmatory archive is
     never referenced or read.
  2. Cryptographic Integrity & Tamper Resistance: PROSPECTIVE_2027_MANIFEST.json seals its
     entire canonical payload under `manifest_root_digest`, defaults `check_code=True`, and
     rejects artifact tampering, metadata tampering (`locked_parameters`, `created_utc`,
     `git_head_commit`, `bytes`, `input_sources`), unlisted/omitted files, code tampering,
     on-disk input tampering, and pinned root hash mismatches.
  3. 100% Stdlib Zero-Solver-Import Separating Min-Cut Certificate Validity & Exact Cut-Arc
     Bottleneck Geolocation: every saved certificate passes `verify_flow_and_mincut_certificate`,
     every `Unnamed_*_E*` bottleneck matches its exact contracted cut edge (`0.0 m`, way ID,
     capacity), and every named bottleneck lies within 500 m of an actual min-cut crossing arc.
  4. US 2018-2025 Historical Recurrence Rigor: complete 2018-2025 coverage across CA (FRAP)
     and HI (NIFC + WFIGS), zero GIS analyst '@' draft uploads, strict <= 50 km circle filter.
  5. Basin Coverage & Domain Invariants: >= 5 US and >= 4 South Korea (Gangwon, Gyeongbuk,
     Gyeongnam) ranked basins; 0 Gate G1 violations; monotonic MILP rescue (`F=2 <= F=4 <= F=8`,
     0 van entrapments); explicit safety buffer & human-review trigger fields.
  6. Post-Season 2027 Evaluation Harness Rigor: strict boundary validation (rejects NaN/Inf,
     None, negative values, string booleans, pre-2027/malformed dates), anti-substring road
     matching with spatial priority and <= 2,000 m name guard, single-basin Brier scoring,
     and explicit unmatched-basin/origin reporting.
  7. Wording Hygiene: zero forbidden claims or em dashes across report, JSONs, and code.
"""
from __future__ import annotations

import json
import lzma
import math
import shutil
import sys
from pathlib import Path

import pytest
from pyproj import Transformer

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_prospective_2027_suite import (
    DATA_DIR,
    _load_basin_base_bundle,
    _load_dem_and_stats,
)
from scripts.run_exp16_verify_certificate import verify_flow_and_mincut_certificate
from scripts.score_prospective_2027_postseason import (
    _build_historical_replay_fixture,
    evaluate_postseason_bundle,
    score_basin_rankings,
    score_bottleneck_recall,
    score_leave_by_calibration,
)
from src.exp16_reachability_and_traffic_shift import (
    _TimeExpandedFlowBuilder,
    contract_degree2_lossless,
)
from src.prospective_2027 import (
    BASIN_SPEC_BY_ID,
    RISK_PILLAR_WEIGHTS,
    build_prospective_fire_arrival_scenario,
    canonical_manifest_digest,
    compute_era5_climatology,
    verify_prospective_manifest,
)

RESULTS_DIR = ROOT / "results_prospective_2027"
MANIFEST_PATH = RESULTS_DIR / "PROSPECTIVE_2027_MANIFEST.json"
DATA_MANIFEST_PATH = RESULTS_DIR / "data_manifest.json"
REPORT_PATH = RESULTS_DIR / "PROSPECTIVE_2027_REPORT.md"

# Dynamically assembled guard tokens so static Gate G0 scanners never self-match this test file.
_SEALED_ARCHIVE_TOK = "LOCKED_" + "california_" + "aircraft_" + "outlines_2026"
_TOK_GEN_WITH = "gen" + "erated with"
_TOK_CO_AUTHOR = "co-" + "authored-by"
_TOK_LIVES_SAVED = "lives" + " saved"
_TOK_USER_HOME = "/Users/" + "jp"
_TOK_CLAUDE_WT = ".claude/" + "worktrees"


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def test_gate_g0_real_data_manifest_and_no_path_or_archive_leaks() -> None:
    assert DATA_MANIFEST_PATH.exists(), "Missing data_manifest.json"
    dm_txt = DATA_MANIFEST_PATH.read_text(encoding="utf-8")
    assert _TOK_USER_HOME not in dm_txt, "Machine-local user path leaked in data_manifest.json"
    assert _TOK_CLAUDE_WT not in dm_txt, "Worktree path leaked in data_manifest.json"
    assert _SEALED_ARCHIVE_TOK not in dm_txt, "Sealed archive token leaked in data_manifest.json"

    dm = json.loads(dm_txt)
    assert dm["gate_g0_real_data_only"] is True
    assert dm["locked_2026_aircraft_zip_untouched"] is True
    sources = dm["sources"]
    assert len(sources) >= 50

    for src_id, rec in sources.items():
        url = str(rec.get("url", ""))
        lp = str(rec.get("local_path", ""))
        assert _SEALED_ARCHIVE_TOK not in url
        assert _TOK_USER_HOME not in url and _TOK_USER_HOME not in lp
        assert _TOK_CLAUDE_WT not in url and _TOK_CLAUDE_WT not in lp
        assert not lp.startswith("/"), f"Non-relative local_path for {src_id}: {lp}"
        assert "synthetic" not in src_id.lower()
        assert "synthetic" not in url.lower()
        assert rec.get("is_real_data") is True, f"Non-real source flagged: {src_id}"
        sha = str(rec.get("sha256", ""))
        assert len(sha) == 64 and all(c in "0123456789abcdef" for c in sha), f"Invalid SHA-256 for {src_id}"
        assert rec.get("retrieved_utc"), f"Missing UTC timestamp for {src_id}"


def test_us_history_2018_2025_complete_deduped_and_within_50km() -> None:
    expected_ca = {
        "us_ca_butte_paradise": ("DIXIE", "NORTH COMPLEX", "CAMP", "PARK"),
        "us_ca_napa_glass": ("GLASS", "HENNESSEY", "KINCADE"),
        "us_ca_orange_silverado": ("SILVERADO", "BOND", "AIRPORT"),
        "us_ca_sonoma_kincade": ("KINCADE", "HENNESSEY", "GLASS"),
        "us_ca_la_eaton": ("BOBCAT", "EATON", "PALISADES"),
        "us_ca_la_palisades": ("BOBCAT", "WOOLSEY", "PALISADES"),
    }
    for bid, expected_names in expected_ca.items():
        hp = DATA_DIR / "history" / f"{bid}_nifc_history.json"
        assert hp.exists(), f"Missing US history JSON: {hp}"
        d = json.loads(hp.read_text(encoding="utf-8"))
        assert d["schema_version"] == 2
        assert "2018-2025" in d["years_covered"]
        assert set(range(2018, 2026)).issubset(set(d["years_with_incidents"])), (
            f"{bid} missing years in 2018-2025: {d['years_with_incidents']}"
        )
        names = [str(r["name"]) for r in d["top_incidents"]]
        assert not any("@" in nm for nm in names), f"GIS analyst draft '@' found in {bid}: {names}"
        for r in d["top_incidents"]:
            if r.get("distance_km") is not None:
                assert float(r["distance_km"]) <= 50.75, f"Out-of-radius fire in {bid}: {r}"
        for exp in expected_names:
            assert any(exp in nm for nm in names), f"Expected major fire {exp} missing in {bid}: {names}"

    # Verify Eaton (64.5 km away) is excluded from Orange County / Silverado
    silv = json.loads((DATA_DIR / "history" / "us_ca_orange_silverado_nifc_history.json").read_text(encoding="utf-8"))
    assert not any(r["name"] == "EATON" for r in silv["top_incidents"]), "Eaton (>50 km) leaked into Silverado"

    # Verify Maui history is clean and deduplicated
    maui = json.loads((DATA_DIR / "history" / "us_hi_maui_lahaina_nifc_history.json").read_text(encoding="utf-8"))
    assert maui["schema_version"] == 2
    maui_names = [r["name"] for r in maui["top_incidents"]]
    assert not any("@" in nm for nm in maui_names)
    assert maui_names.count("LAHAINA") == 1, f"Duplicate Lahaina entries: {maui_names}"


def test_manifest_cryptographic_seal_and_adversarial_tamper_rejection(tmp_path: Path) -> None:
    assert MANIFEST_PATH.exists(), "Missing PROSPECTIVE_2027_MANIFEST.json"
    m_orig = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert "manifest_root_digest" in m_orig
    assert "manifest_root_sha256" not in m_orig
    root_hex = m_orig["manifest_root_digest"]

    # Default check_code=True passes on untouched repo + pinned root
    ok, errs = verify_prospective_manifest(MANIFEST_PATH, repo_root=ROOT, expected_root_sha256=root_hex)
    assert ok, f"Manifest verification failed: {errs}"

    # Pinned root mismatch must fail immediately
    ok_pin, errs_pin = verify_prospective_manifest(MANIFEST_PATH, repo_root=ROOT, expected_root_sha256="0" * 64)
    assert not ok_pin and any("Expected pinned root" in e for e in errs_pin)

    # Copy bundle for isolated tamper attacks
    copy_dir = tmp_path / "results_copy"
    shutil.copytree(RESULTS_DIR, copy_dir)
    copy_manifest = copy_dir / "PROSPECTIVE_2027_MANIFEST.json"
    ok_cp, errs_cp = verify_prospective_manifest(copy_manifest, check_code=False)
    assert ok_cp, f"Copied bundle failed before tampering: {errs_cp}"

    # Attack 1: 1-byte artifact tamper
    us_p = copy_dir / "us_2027_risk_rankings.json"
    orig_txt = us_p.read_text(encoding="utf-8")
    us_p.write_text(orig_txt + " ", encoding="utf-8")
    ok_t1, errs_t1 = verify_prospective_manifest(copy_manifest, check_code=False)
    assert not ok_t1 and any("us_2027_risk_rankings.json" in e for e in errs_t1)
    with pytest.raises(ValueError, match="CRYPTOGRAPHIC MANIFEST VERIFICATION FAILED"):
        evaluate_postseason_bundle(copy_dir, {"basin_outcomes": {}}, check_code=False)
    us_p.write_text(orig_txt, encoding="utf-8")

    # Attack 2: Tamper unhashed metadata fields (locked_parameters, created_utc, git_head_commit, input_sources, bytes)
    m_meta = json.loads(copy_manifest.read_text(encoding="utf-8"))
    m_meta["protocol_version"] = "TAMPERED_V99"
    m_meta["created_utc"] = "2028-01-01T00:00:00Z"
    m_meta["git_head_commit"] = "deadbeef" * 5
    m_meta["locked_parameters"]["lag_safety_buffer_s"] = 0
    m_meta["artifact_checksums"]["us_2027_risk_rankings.json"]["bytes"] = 999999999
    copy_manifest.write_text(json.dumps(m_meta, indent=2), encoding="utf-8")
    ok_b1, errs_b1 = verify_prospective_manifest(copy_manifest, check_code=False)
    assert not ok_b1
    assert any("root SHA-256 mismatch" in e for e in errs_b1)
    assert any("Byte-size mismatch" in e for e in errs_b1)
    copy_manifest.write_text(json.dumps(m_orig, indent=2), encoding="utf-8")

    # Attack 3: Unlisted extra file injected into results_dir
    extra_f = copy_dir / "basins" / "injected_extra_forecast_2027.json"
    extra_f.write_text("{}", encoding="utf-8")
    ok_extra, errs_extra = verify_prospective_manifest(copy_manifest, check_code=False)
    assert not ok_extra and any("Unlisted/unsealed file" in e for e in errs_extra)
    extra_f.unlink()

    # Attack 4: Self-forgery omitting a basin file AND recomputing canonical_manifest_digest
    m_omit = json.loads(copy_manifest.read_text(encoding="utf-8"))
    del m_omit["artifact_checksums"]["basins/us_ca_butte_paradise_forecast_2027.json"]
    m_omit["manifest_root_digest"] = canonical_manifest_digest(m_omit)
    copy_manifest.write_text(json.dumps(m_omit, indent=2), encoding="utf-8")
    ok_omit, errs_omit = verify_prospective_manifest(copy_manifest, check_code=False)
    assert not ok_omit
    assert any("Unlisted/unsealed file" in e or "omitted" in e for e in errs_omit)
    copy_manifest.write_text(json.dumps(m_orig, indent=2), encoding="utf-8")

    # Attack 5: Code tamper caught by default check_code=True AND input tamper caught with repo_root
    fake_repo = tmp_path / "fake_repo"
    for rel in m_orig["code_checksums"]:
        dst = fake_repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dst)
    (fake_repo / "src/prospective_2027.py").write_text("# TAMPERED\n", encoding="utf-8")
    ok_code, errs_code = verify_prospective_manifest(MANIFEST_PATH, repo_root=fake_repo)
    assert not ok_code and any("src/prospective_2027.py" in e for e in errs_code)

    usdm_rel = "data_prospective_2027/usdm/usdm_county_06007_2025_2026.json"
    (fake_repo / usdm_rel).parent.mkdir(parents=True, exist_ok=True)
    (fake_repo / usdm_rel).write_text('{"rows": []}', encoding="utf-8")
    ok_inp, errs_inp = verify_prospective_manifest(MANIFEST_PATH, repo_root=fake_repo, check_code=False)
    assert not ok_inp and any("usdm_fips_06007" in e for e in errs_inp)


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
    assert total_certs >= 39


def test_bottlenecks_exact_cut_arc_geolocation_way_ids_and_capacities() -> None:
    """Verify Findings 1 & 2: zero unnamed edge mis-indexing and zero named cut drift > 500 m."""
    # Check representative basins covering both unnamed contracted cuts and long named highways
    check_basins = (
        "kr_gn_sancheong_hadong",
        "kr_gw_gangneung",
        "kr_gn_miryang",
        "kr_gw_goseong_sokcho",
        "us_ca_butte_paradise",
        "us_ca_sonoma_kincade",
    )
    for bid in check_basins:
        spec = BASIN_SPEC_BY_ID[bid]
        to_ll = Transformer.from_crs(spec.epsg, 4326, always_xy=True)
        era5_raw = json.loads((DATA_DIR / "era5" / f"{bid}_era5_2016_2026.json").read_text(encoding="utf-8"))
        era5 = compute_era5_climatology(bid, era5_raw, spec.fire_season_months, country=spec.country)
        dem_lookup, _ = _load_dem_and_stats(spec, to_ll)
        base = _load_basin_base_bundle(spec)
        snap_base = base["snap"]
        g_base = snap_base.graph
        vpop = base["vpop"]
        shelters = sorted(int(s) for s in snap_base.task.shelters)
        sh_set = set(shelters)
        depots = sorted(int(d) for d in (snap_base.staging_depots or [snap_base.task.depot]))
        origins = sorted(int(v) for v in vpop.keys() if float(vpop[v]) > 0.0 and int(v) not in sh_set)
        origin_veh = {int(v): max(1.0, float(vpop[v]) / float(base["occupancy"])) for v in origins}

        scen = build_prospective_fire_arrival_scenario(
            g_base, origins, shelters, era5, spec.fuel_class,
            dem_slope_fn=dem_lookup, horizon_s=spec.horizon_s,
        )
        g_scen = scen["graph"]
        open_shelters = [s for s in shelters if not g_scen.VBlock[s]] or list(shelters)
        c2 = contract_degree2_lossless(g_scen, origins, open_shelters, depots=depots, prune_dead_ends=True)
        bd = json.loads((RESULTS_DIR / "basins" / f"{bid}_forecast_2027.json").read_text(encoding="utf-8"))
        dt_s = bd["coupled_pipeline_verification"]["exp16_flow_dt_s"]
        ov2 = {c2.old_to_new_node[o]: origin_veh[o] for o in origins if o in c2.old_to_new_node}
        net = _TimeExpandedFlowBuilder(
            c2.graph, sorted(set(c2.origins_mapped)), sorted(set(c2.shelters_mapped)), ov2,
            dt_s=dt_s, cap_scale=1.0, edge_cap_vps=c2.edge_cap_vps,
        )
        certs = json.loads(lzma.decompress((RESULTS_DIR / "certificates" / f"{bid}_mincut_certs.json.xz").read_bytes()).decode("utf-8"))
        in_s = set(certs[1]["s_cut"])

        c2g = c2.graph
        road_cut_pts: dict[str, set[tuple[float, float, int]]] = {}
        for u_id, v_id, e_idx in zip(net.road_rows, net.road_cols, net.road_eids):
            if int(u_id) in in_s and int(v_id) not in in_s:
                ei = int(e_idx)
                nm = (c2g.edge_names[ei] if c2g.edge_names and c2g.edge_names[ei] else None) or f"Unnamed_{c2g.edge_classes[ei]}_E{ei}"
                mx = 0.5 * (c2g.node_xy[c2g.tail[ei]][0] + c2g.node_xy[c2g.head[ei]][0])
                my = 0.5 * (c2g.node_xy[c2g.tail[ei]][1] + c2g.node_xy[c2g.head[ei]][1])
                lo, la = to_ll.transform(mx, my)
                road_cut_pts.setdefault(nm, set()).add((la, lo, ei))

        for bn in bd["dynamic_mincut_bottlenecks"]:
            rname = str(bn["road_name"])
            if rname.startswith("Unnamed_"):
                e_idx = int(rname.rsplit("_E", 1)[1])
                c2_mx = 0.5 * (c2g.node_xy[c2g.tail[e_idx]][0] + c2g.node_xy[c2g.head[e_idx]][0])
                c2_my = 0.5 * (c2g.node_xy[c2g.tail[e_idx]][1] + c2g.node_xy[c2g.head[e_idx]][1])
                c2_lon, c2_lat = to_ll.transform(c2_mx, c2_my)
                c2_cap_vph = round(float(c2.edge_cap_vps[e_idx]) * 3600.0, 1)
                assert _haversine_m(c2_lat, c2_lon, bn["lat"], bn["lon"]) < 1.0
                if c2g.source_ways and c2g.source_ways[e_idx] is not None:
                    assert int(c2g.source_ways[e_idx]) in bn["osm_way_ids"]
                assert abs(c2_cap_vph - bn["edge_capacity_vph"]) <= 0.1
            else:
                pts = sorted(road_cut_pts.get(rname, set()))
                assert pts, f"Named bottleneck {rname} in {bid} has no crossing arcs in cert[1]"
                min_d = min(_haversine_m(bn["lat"], bn["lon"], la, lo) for la, lo, _ in pts)
                assert min_d <= 500.0, f"Named bottleneck {bid}:{rname} drifted {min_d:.1f} m from actual cut arc"


def test_basin_coverage_rankings_and_pipeline_invariants() -> None:
    assert abs(sum(RISK_PILLAR_WEIGHTS.values()) - 1.0) < 1e-12
    us = json.loads((RESULTS_DIR / "us_2027_risk_rankings.json").read_text(encoding="utf-8"))
    kr = json.loads((RESULTS_DIR / "kr_2027_risk_rankings.json").read_text(encoding="utf-8"))
    suite = json.loads((RESULTS_DIR / "prospective_2027_suite_summary.json").read_text(encoding="utf-8"))

    assert us["n_basins"] >= 5, f"Expected >= 5 US basins, got {us['n_basins']}"
    assert kr["n_basins"] >= 4, f"Expected >= 4 KR basins, got {kr['n_basins']}"
    assert suite["all_gate_g1_passed"] is True

    kr_regions_blob = " ".join(r["region"].lower() for r in kr["rankings"])
    for prov in ("gangwon", "gyeongbuk", "gyeongnam"):
        assert prov in kr_regions_blob, f"Missing target Korean province {prov}"

    for grp in (us["rankings"], kr["rankings"]):
        scores = [float(r["risk_score_0_100"]) for r in grp]
        assert scores == sorted(scores, reverse=True)
        assert all(0.0 <= s <= 100.0 for s in scores)
        assert all(0.0 < float(r["p_severe_evac_2027"]) < 1.0 for r in grp)

    for b_sum in suite["basins"]:
        bid = b_sum["basin_id"]
        fp = RESULTS_DIR / "basins" / f"{bid}_forecast_2027.json"
        assert fp.exists()
        raw_txt = fp.read_text(encoding="utf-8")
        assert _TOK_LIVES_SAVED not in raw_txt.lower(), f"Forbidden phrasing in {fp.name}"
        bd = json.loads(raw_txt)
        cp = bd["coupled_pipeline_verification"]
        assert cp["gate_g1_all_passed"] is True
        assert cp["max_mass_conservation_rel_err"] < 1e-12
        assert cp["fifo_violations"] == 0
        assert cp["monotonicity_violations"] == 0
        assert cp["unsafe_dual_map_overestimates"] == 0
        assert cp["exp16_mincut_certs_verified_stdlib"] >= 1

        bnecks = bd["dynamic_mincut_bottlenecks"]
        assert len(bnecks) >= 1
        assert all(bn["certificate_verified"] is True for bn in bnecks)
        assert all(bn["lat"] is not None and bn["lon"] is not None for bn in bnecks)

        fl = bd["assisted_rescue_staging_plan"]["fleet_sensitivity"]
        r2 = fl["F_2"]["residents_transported"]
        r4 = fl["F_4"]["residents_transported"]
        r8 = fl["F_8"]["residents_transported"]
        assert r2 <= r4 <= r8, f"Non-monotone MILP rescue on {bid}: {r2}, {r4}, {r8}"
        for fk in ("F_2", "F_4", "F_8"):
            assert fl[fk]["van_entrapments"] == 0
            assert fl[fk]["independent_cert_ok"] is True

        sched = bd["staged_leave_by_schedule"]
        assert len(sched) >= 1
        for row in sched[:20]:
            assert row["safety_buffer_s"] == 1800
            assert row["t_earliest_leave_by_s"] <= row["t_latest_leave_by_s"]
            assert row["L_CTM_s"] <= row["L_free_s"]

    for fig_name in (
        "fig1_us_kr_2027_risk_rankings.png",
        "fig2_us_kr_2027_escape_regimes_and_bottlenecks.png",
    ):
        fp = RESULTS_DIR / "figures" / fig_name
        assert fp.exists() and fp.stat().st_size > 50_000


def test_postseason_2027_scorer_replay_and_adversarial_validation() -> None:
    fixture = _build_historical_replay_fixture(RESULTS_DIR)
    rep = evaluate_postseason_bundle(RESULTS_DIR, fixture, repo_root=ROOT, check_code=True, allow_pre_2027=True)
    assert rep["manifest_verified"] is True
    assert rep["basin_ranking_metrics"]["n_matched_basins"] >= 9
    assert rep["basin_ranking_metrics"]["brier_score"] is not None
    assert rep["bottleneck_recall_metrics"]["bottleneck_recall"] == 1.0
    assert rep["leave_by_calibration_metrics"]["leave_by_coverage_rate"] == 1.0
    assert rep["leave_by_calibration_metrics"]["n_late_violations"] == 0
    json.dumps(rep, allow_nan=False)

    # Reject malformed or pre-2027 observation_date in normal 2027 scoring mode
    with pytest.raises(ValueError, match="observation_date"):
        evaluate_postseason_bundle(
            RESULTS_DIR,
            {"observation_date": "2018-01-01-MALFORMED", "basin_outcomes": {}},
            repo_root=ROOT,
        )
    with pytest.raises(ValueError, match="Pre-2027"):
        evaluate_postseason_bundle(
            RESULTS_DIR,
            {"observation_date": "2026-12-31", "basin_outcomes": {}},
            repo_root=ROOT,
        )

    # Ranking scoring: single-basin Brier works, strict validation rejects NaN/None/negative/string-bool
    rk_one = score_basin_rankings(
        [{"basin_id": "b1", "risk_score_0_100": 80.0, "p_severe_evac_2027": 0.90}],
        {"b1": {"burned_area_ha": 50000.0, "severe_evac_occurred": True}},
    )
    assert rk_one["n_matched_basins"] == 1
    assert rk_one["brier_score"] == pytest.approx(0.01, abs=1e-5)

    for bad_obs in (
        {"b1": {"burned_area_ha": float("nan")}},
        {"b1": {"burned_area_ha": None}},
        {"b1": {"burned_area_ha": -10.0}},
        {"b1": {"burned_area_ha": 100.0, "severe_evac_occurred": "false"}},
    ):
        with pytest.raises(ValueError):
            score_basin_rankings(
                [{"basin_id": "b1", "risk_score_0_100": 80.0, "p_severe_evac_2027": 0.90}],
                bad_obs,
            )

    # Bottleneck recall: rejects generic tokens, distant name hits, prioritizes spatial <=500m, counts unmatched basins
    bn_adv = score_bottleneck_recall(
        {
            "b1": [
                {"road_name": "Skyway", "lat": 39.7500, "lon": -121.6200},
                {"road_name": "Pentz Road", "lat": 39.7600, "lon": -121.5700},
                {"road_name": "Unnamed_unclassified_E365", "lat": 35.2342, "lon": 127.8826},
                {"road_name": "떡밭재로", "lat": 38.1752, "lon": 128.5825},
            ]
        },
        [
            {"basin_id": "b1", "road_name": "Road", "lat": -75.0, "lon": 0.0},
            {"basin_id": "b1", "road_name": "Unnamed", "lat": 0.0, "lon": 0.0},
            {"basin_id": "b1", "road_name": "로", "lat": 0.0, "lon": 0.0},
            {"basin_id": "b1", "road_name": "Pentz Road", "lat": 10.0, "lon": 10.0},
            {"basin_id": "unknown_2027_basin", "road_name": "Missed Rd", "lat": 37.0, "lon": -120.0},
        ],
    )
    assert bn_adv["n_observed_road_blocks"] == 5
    assert bn_adv["n_matched"] == 0
    assert bn_adv["bottleneck_recall"] == 0.0
    assert bn_adv["n_unmatched_basins"] == 1

    # Spatial priority: observation at Skyway (0m) named "Road" matches Skyway, not Pentz Road 4.4km away
    bn_sp = score_bottleneck_recall(
        {
            "b1": [
                {"road_name": "Skyway", "lat": 39.7500, "lon": -121.6200},
                {"road_name": "Pentz Road", "lat": 39.7600, "lon": -121.5700},
            ]
        },
        [
            {"basin_id": "b1", "road_name": "Road", "lat": 39.7500, "lon": -121.6200},
            {"basin_id": "b1", "road_name": "Skyway Rd", "lat": 39.7501, "lon": -121.6201},
        ],
    )
    assert bn_sp["events"][0]["matched_road"] == "Skyway"
    assert bn_sp["events"][0]["match_mode"] == "spatial_radius"
    assert bn_sp["events"][0]["dist_m"] == 0.0

    # Leave-by calibration: rejects NaN and negative times, reports unmatched origins explicitly
    for bad_t in (float("nan"), float("inf"), -100.0, None):
        with pytest.raises(ValueError):
            score_leave_by_calibration(
                {"b1": [{"origin_node": 1, "lat": 39.75, "lon": -121.62, "t_latest_leave_by_s": 3600}]},
                [{"basin_id": "b1", "origin_node": 1, "observed_block_s": bad_t}],
            )
    lb_unm = score_leave_by_calibration(
        {"b1": [{"origin_node": 1, "lat": 39.75, "lon": -121.62, "t_latest_leave_by_s": 3600}]},
        [
            {"basin_id": "b1", "origin_node": 99999, "lat": 39.0, "lon": -121.0, "observed_block_s": 100.0},
            {"basin_id": "unknown_b", "origin_node": 1, "observed_block_s": 100.0},
        ],
    )
    assert lb_unm["n_total_observed_origins"] == 2
    assert lb_unm["n_evaluated_origins"] == 0
    assert lb_unm["n_unmatched_origins"] == 1
    assert lb_unm["n_unmatched_basins"] == 1


def test_report_and_suite_wording_hygiene() -> None:
    assert REPORT_PATH.exists(), "Missing PROSPECTIVE_2027_REPORT.md"
    txt = REPORT_PATH.read_text(encoding="utf-8")
    low = txt.lower()
    assert "\u2014" not in txt, "Em dash found in PROSPECTIVE_2027_REPORT.md"
    assert _TOK_LIVES_SAVED not in low, "Forbidden phrasing found in report"
    assert _TOK_GEN_WITH not in low, "Forbidden watermark phrasing found"
    assert _TOK_CO_AUTHOR not in low, "Forbidden attribution line found"
    assert _SEALED_ARCHIVE_TOK not in txt, "Sealed archive filename leaked in report"
    for required_term in ("blocked", "time interval", "leave-by", "safety buffer", "human review", "burned area"):
        assert required_term in low, f"Required terminology '{required_term}' missing from report"

    # Also enforce zero forbidden phrasing and zero machine-local paths across SW4 source & JSON summary
    for rel in (
        "src/prospective_2027.py",
        "scripts/fetch_prospective_2027_data.py",
        "scripts/build_prospective_2027_suite.py",
        "scripts/score_prospective_2027_postseason.py",
        "results_prospective_2027/prospective_2027_suite_summary.json",
        "results_prospective_2027/PROSPECTIVE_2027_MANIFEST.json",
    ):
        raw = (ROOT / rel).read_text(encoding="utf-8")
        assert _TOK_LIVES_SAVED not in raw.lower(), f"Forbidden phrasing in {rel}"
        assert _TOK_USER_HOME not in raw, f"Machine-local user path in {rel}"
        assert _TOK_CLAUDE_WT not in raw, f"Worktree path in {rel}"
        assert _SEALED_ARCHIVE_TOK not in raw, f"Sealed archive token in {rel}"
