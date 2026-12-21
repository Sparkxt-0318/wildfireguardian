"""Unit and integrity tests for Experiment 9 real-data traffic & multi-fire grounding."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import numpy as np
import pytest

from src.ctm_traffic import (
    PERSONS_PER_EVAC_VEHICLE,
    TimeDependentTravelTimes,
    build_ctm_network,
    run_ctm_simulation,
)
from src.exp9_common import (
    DATA_EXP9,
    REQUIRED_SUMMARY_KEYS,
    RESULTS_EXP9,
    ROOT,
    scaled_village_pop_for_occupancy,
    verify_td_strict_fifo,
)
from src.exp9_pass4_g4 import (
    G4Params,
    Q_CRIT_G4_PHYSICAL_KW_M2,
    evaluate_pass4_v3_mode,
    tilted_wide_radiant_flux_vec,
)
from src.model import DynamicGraph
from src.pass4 import solid_flame_radiant_flux_vec
from src.pass4_v3 import PASS4V3Config, VehicleClass, propagate_fire_front_upstream
from src.real_demographics_us import map_census_to_origins

ALL_FIRES: tuple[str, ...] = (
    "camp_fire_2018",
    "palisades_2025",
    "eaton_2025",
    "uiseong_yeongdeok_2025",
    "uljin_samcheok_2022",
    "gangneung_2023",
)
US_REAL_FIRES = {"camp_fire_2018", "palisades_2025", "eaton_2025"}
ALL_REAL_DEMO_FIRES = US_REAL_FIRES | {"uiseong_yeongdeok_2025"}
PUBLISHED_SUMMARY_FIRES = {"uljin_samcheok_2022", "gangneung_2023"}
FROZEN_PATHS = (
    "src/pass4.py",
    "src/pass4_memory.py",
    "src/data_loader.py",
    "src/ctm_traffic.py",
    "src/pass4_v3.py",
)
FROZEN_PREFIXES = ("data_cache/", "results/")


def _load_summary(fire_id: str) -> dict:
    p = RESULTS_EXP9 / fire_id / "summary.json"
    assert p.exists(), f"Missing Exp 9 summary: {p}"
    return json.loads(p.read_text(encoding="utf-8"))


@pytest.mark.parametrize("fire_id", ALL_FIRES)
def test_summary_schema_consistency(fire_id: str) -> None:
    d = _load_summary(fire_id)
    assert d["schema_version"] == "exp9.v1"
    assert d["fire_id"] == fire_id
    for key in REQUIRED_SUMMARY_KEYS:
        assert key in d, f"{fire_id}: missing required top-level key {key!r}"
    assert d["region"] in ("CA", "KR")
    assert "model output" in d["model_output_disclaimer"].lower()
    prov = d["data_provenance"]
    assert isinstance(prov["real_inputs"], list) and len(prov["real_inputs"]) >= 1
    assert isinstance(prov["proxy_or_modeled_inputs"], list)
    assert isinstance(prov["gated_or_missing_in_needs"], list)
    assert isinstance(d["limitations"], list) and len(d["limitations"]) >= 1
    net = d["network_stats"]
    assert net["n_nodes"] > 0 and net["n_edges"] > 0
    assert net["n_origins"] > 0 and net["n_shelters"] > 0
    assert len(net["key_corridors_found"]) >= 1


@pytest.mark.parametrize("fire_id", ALL_FIRES)
def test_demographics_non_proxy_and_conserved(fire_id: str) -> None:
    demo = _load_summary(fire_id)["demographics"]
    proxy_pop = float(demo["proxy_total_pop"])
    real_pop = float(demo["real_total_pop"])
    assert proxy_pop > 0.0
    assert real_pop > 0.0
    assert abs(real_pop - proxy_pop) > 1.0, f"{fire_id}: demand matches flat proxy ({proxy_pop})"
    assert float(demo["conservation_rel_err"]) < 1.0e-12

    if fire_id in ALL_REAL_DEMO_FIRES:
        assert demo["is_real_data"] is True
        r65 = float(demo["elderly_65_plus"])
        assert 0.0 < r65 < real_pop
    if fire_id in US_REAL_FIRES:
        assert float(demo["disability_pop"]) > 0.0
        assert float(demo["occupied_households"]) > 0.0
        assert 0.0 <= float(demo["zero_vehicle_households"]) < float(demo["occupied_households"])
    if fire_id in PUBLISHED_SUMMARY_FIRES:
        assert demo["is_real_data"] is False
        assert demo.get("status") == "published_summary_pending_kosis_csv"


def test_camp_fire_census_mapping_artifact() -> None:
    p = DATA_EXP9 / "camp_fire_2018" / "butte_camp_demographics_mapped.json"
    assert p.exists()
    d = json.loads(p.read_text(encoding="utf-8"))
    m = d["mapping_2018_acs"]
    assert m["n_origins_input"] == 147
    assert m["n_origins_matched"] == 147
    assert m["n_origins_unmatched"] == 0
    assert m["n_occupied_tracts"] == 14
    tot = m["totals"]
    assert round(tot["pop_total"]) == 67967
    assert round(tot["elderly_65_plus"]) == 16162
    assert round(tot["disability_pop"]) == 13268
    assert round(tot["zero_vehicle_households"]) == 1704
    assert round(tot["occupied_households"]) == 27816
    assert tot["conservation_rel_err"] < 1.0e-12
    assert d["postfire_2020_decennial_ref"]["pop100_total"] == 38595
    assert len(m["per_origin"]) == 147
    assert all(v["pop_total"] > 0.0 and v["demand_residents"] >= 2 for v in m["per_origin"].values())


def test_map_census_to_origins_synthetic_conservation() -> None:
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"GEOID": "06000000100", "NAME": "Tract 1", "POP100": 900, "HU100": 400},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]],
                },
            },
            {
                "type": "Feature",
                "properties": {"GEOID": "06000000200", "NAME": "Tract 2", "POP100": 333, "HU100": 100},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[1.0, 0.0], [2.0, 0.0], [2.0, 1.0], [1.0, 1.0], [1.0, 0.0]]],
                },
            },
            {
                "type": "Feature",
                "properties": {"GEOID": "06000000300", "NAME": "Tract 3 (empty)", "POP100": 0, "HU100": 0},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[2.0, 0.0], [3.0, 0.0], [3.0, 1.0], [2.0, 1.0], [2.0, 0.0]]],
                },
            },
        ],
    }
    acs = {
        "06000000100": {
            "name": "Tract 1", "pop_total": 1000, "elderly_65_plus": 250,
            "disability_pop": 150, "zero_vehicle_households": 40, "occupied_households": 400,
        },
        "06000000200": {
            "name": "Tract 2", "pop_total": 333, "elderly_65_plus": 77,
            "disability_pop": 55, "zero_vehicle_households": 10, "occupied_households": 100,
        },
        "06000000300": {
            "name": "Tract 3", "pop_total": 0, "elderly_65_plus": 0,
            "disability_pop": 0, "zero_vehicle_households": 0, "occupied_households": 0,
        },
    }
    origins = [
        {"id": "o1", "lon": 0.2, "lat": 0.2},
        {"id": "o2", "lon": 0.5, "lat": 0.5},
        {"id": "o3", "lon": 0.8, "lat": 0.8},
        {"id": "o4", "lon": 1.2, "lat": 0.4},
        {"id": "o5", "lon": 1.7, "lat": 0.6},
        {"id": "o6_empty", "lon": 2.5, "lat": 0.5},
        {"id": "o7_far", "lon": 9.0, "lat": 9.0},
    ]
    res = map_census_to_origins(origins, geojson, acs, max_nearest_deg=0.01)
    assert res["n_origins_matched"] == 6
    assert res["n_origins_unmatched"] == 1
    assert res["unmatched_origin_ids"] == ["o7_far"]
    tot = res["totals"]
    assert tot["conservation_rel_err"] < 1.0e-12
    assert abs(tot["pop_total"] - 1333.0) < 1.0e-9
    assert abs(tot["elderly_65_plus"] - 327.0) < 1.0e-9
    assert abs(tot["disability_pop"] - 205.0) < 1.0e-9
    assert abs(tot["zero_vehicle_households"] - 50.0) < 1.0e-9
    assert res["per_origin"]["o6_empty"]["demand_residents"] == 0
    assert res["per_origin"]["o1"]["demand_residents"] >= 2


@pytest.mark.parametrize("fire_id", ALL_FIRES)
def test_ctm_mass_conservation_and_fifo_in_summaries(fire_id: str) -> None:
    ctm = _load_summary(fire_id)["ctm_calibration"]
    assert float(ctm["max_mass_conservation_rel_err_all"]) < 1.0e-12
    assert ctm["all_strictly_fifo"] is True
    sweep = ctm["sweep"]
    assert len(sweep) == 12, f"{fire_id}: expected 12 (t_mob, occ) sweep runs, got {len(sweep)}"
    for run in [ctm["proxy_baseline"]] + sweep:
        assert float(run["max_mass_conservation_rel_err"]) < 1.0e-12
        assert run["strict_fifo_ok"] is True
        assert int(run["fifo_violations"]) == 0
        assert float(run["total_demand_vehicles"]) > 0.0
        assert float(run["max_travel_time_multiplier"]) >= 1.0
        for cname, cdata in run.get("corridors", {}).items():
            if cdata.get("n_edges", 0) > 0:
                assert cdata.get("path_fifo_ok", True) is True, f"{fire_id}/{cname} failed FIFO"
                assert float(cdata["peak_multiplier"]) >= 1.0
    # Verify camp_fire_2018 is the only fire with numeric NIST travel-time benchmarks
    bc = ctm["best_config"]
    if fire_id == "camp_fire_2018":
        assert bc["travel_time_score"]["n_matched"] == 5
        assert bc["travel_time_score"]["rmse_min"] < ctm["proxy_baseline"]["travel_time_score"]["rmse_min"]
        assert bc["travel_time_score"]["mae_min"] < ctm["proxy_baseline"]["travel_time_score"]["mae_min"]
    else:
        assert bc.get("travel_time_mae_min") is None
        assert bc.get("travel_time_rmse_min") is None


def test_occupancy_scaling_and_live_ctm_fifo() -> None:
    pop = {0: 220.0, 1: 440.0, 2: 0.0}
    scaled = scaled_village_pop_for_occupancy(pop, 1.8)
    assert 2 not in scaled
    assert abs(scaled[0] / PERSONS_PER_EVAC_VEHICLE - 220.0 / 1.8) < 1.0e-12
    assert abs(scaled[1] / PERSONS_PER_EVAC_VEHICLE - 440.0 / 1.8) < 1.0e-12
    with pytest.raises(ValueError):
        scaled_village_pop_for_occupancy(pop, 0.0)

    # 3-node corridor 0 -> 1 -> 2, H = 3600 s
    g = DynamicGraph(
        H=3600,
        n_nodes=3,
        tail=[0, 1],
        head=[1, 2],
        D=[60, 60],
        waitable=[True, False, True],
        forbidden=set(),
        B=[[], []],
        W=[[], [], []],
        VBlock=[[], [], []],
        A=[[], [(0, 3600)]],
        length_m=[1000.0, 1000.0],
        edge_classes=["primary", "primary"],
    )
    net = build_ctm_network(g, {0: 1800.0}, [2], dt_s=15)
    res = run_ctm_simulation(g, net, mobilization_horizon_s=1800, setup_delay_s=0, knot_step_s=300)
    assert res.max_mass_conservation_rel_err < 1.0e-12
    ok, viol = verify_td_strict_fifo(res.d_td, sample_stride_s=15)
    assert ok and viol == 0

    # __post_init__ repairs non-FIFO knots, and verify_td_strict_fifo catches post-hoc violation
    repaired_td = TimeDependentTravelTimes(D_base=[100], H=600, step_s=300, profiles={0: [600, 100, 100]})
    assert repaired_td.profiles[0] == [600, 300, 100]
    assert verify_td_strict_fifo(repaired_td, sample_stride_s=60) == (True, 0)
    repaired_td.profiles[0] = [600, 100, 100]
    ok_bad, viol_bad = verify_td_strict_fifo(repaired_td, sample_stride_s=60)
    assert (not ok_bad) and viol_bad == 1


def test_g4_params_flux_dominance_and_monotonicity() -> None:
    gp = G4Params()
    assert gp.q_crit_civ_kw_m2 == Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.CIV] == 2.5
    assert gp.q_crit_van_kw_m2 == 7.0
    assert gp.q_crit_eng_kw_m2 == 12.5
    with pytest.raises(ValueError):
        G4Params(q_crit_civ_kw_m2=8.0, q_crit_van_kw_m2=7.0, q_crit_eng_kw_m2=12.5)
    with pytest.raises(ValueError):
        G4Params(q_crit_civ_kw_m2=0.0)
    with pytest.raises(ValueError):
        G4Params(p_passable_avoid_threshold=0.40)

    d = np.array([10.0, 30.0, 80.0, 150.0, 300.0])
    lf = np.full_like(d, 20.0)
    wf = np.full_like(d, 100.0)
    for tilt_val in (0.0, 15.0, 30.0, 45.0):
        q_vert = solid_flame_radiant_flux_vec(d, lf, wf)
        q_tilt = tilted_wide_radiant_flux_vec(d, lf, wf, np.full_like(d, tilt_val))
        assert np.all(q_tilt >= q_vert - 1.0e-12)

    front = propagate_fire_front_upstream(
        np.array([[0.0, 0.0]]), np.array([0.0]), 60.0, mode="none",
        fire_radius_m=np.array([100.0]), wind_mps=15.0, wind_from_deg=270.0,
    )
    cfg = PASS4V3Config(vh_default_m=4.0, use_slope_wind=True)
    for dist_x in (200.0, 350.0, 600.0):
        for mode in ("legacy", "g4"):
            evals = [
                evaluate_pass4_v3_mode(
                    (dist_x, 0.0), 60.0, front, mode=mode,
                    wind_mps=15.0, wind_from_deg=270.0, vehicle_class=vc, base_cfg=cfg,
                )
                for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG)
            ]
            assert evals[0].p_passable <= evals[1].p_passable + 1.0e-12
            assert evals[1].p_passable <= evals[2].p_passable + 1.0e-12
        e_leg = evaluate_pass4_v3_mode((dist_x, 0.0), 60.0, front, mode="legacy", wind_mps=15.0, wind_from_deg=270.0, base_cfg=cfg)
        e_g4 = evaluate_pass4_v3_mode((dist_x, 0.0), 60.0, front, mode="g4", wind_mps=15.0, wind_from_deg=270.0, base_cfg=cfg)
        assert e_g4.radiant_flux_kw_m2 >= e_leg.radiant_flux_kw_m2


@pytest.mark.parametrize("fire_id", ALL_FIRES)
def test_pass4_summary_monotonicity_and_no_unblock_flips(fire_id: str) -> None:
    p4 = _load_summary(fire_id)["pass4_v3_comparison"]
    for mode_key in ("legacy", "g4_physical"):
        b_civ = p4[mode_key]["CIV"]["blocked_count"]
        b_van = p4[mode_key]["VAN"]["blocked_count"]
        b_eng = p4[mode_key]["ENG"]["blocked_count"]
        assert b_civ >= b_van >= b_eng, f"{fire_id}/{mode_key}: non-monotonic blocked counts {(b_civ, b_van, b_eng)}"
    for vc in ("CIV", "VAN", "ENG"):
        assert p4["deltas"][vc]["flips_blocked_to_open"] == 0, f"{fire_id}/{vc}: unexpected blocked->open flip under G4"
        assert p4["deltas"][vc]["blocked_diff"] == (
            p4["g4_physical"][vc]["blocked_count"] - p4["legacy"][vc]["blocked_count"]
        )


def test_camp_overlay_non_mutating_if_cache_present() -> None:
    meta_p = ROOT / "data_cache" / "paradise_meta.json"
    if not meta_p.exists():
        pytest.skip("data_cache/paradise_meta.json not present in worktree")
    from src.data_loader import load_camp_fire_snapshot
    from src.real_demographics_us import apply_census_overlay_to_snapshot

    snap0 = load_camp_fire_snapshot("08:00", H=8 * 3600, tau_load=600)
    orig_pops = {k: v.pop_total for k, v in snap0.village_meta.items()}
    mapped_json = json.loads((DATA_EXP9 / "camp_fire_2018" / "butte_camp_demographics_mapped.json").read_text(encoding="utf-8"))
    snap_new, vpop = apply_census_overlay_to_snapshot(snap0, mapped_json["mapping_2018_acs"])
    # Original snapshot must not be mutated
    assert {k: v.pop_total for k, v in snap0.village_meta.items()} == orig_pops
    assert abs(sum(v.pop_total for v in snap_new.village_meta.values()) - 67967.0) < 1.0
    assert abs(sum(vpop.values()) - 67967.0) < 1.0


def test_report_protocol_needs_and_terminology() -> None:
    assert (RESULTS_EXP9 / "PROTOCOL_EXP9_REAL_DATA_GROUNDING.md").exists()
    report_p = RESULTS_EXP9 / "EXP9_REAL_DATA_REPORT.md"
    assert report_p.exists()
    text = report_p.read_text(encoding="utf-8")
    # Every fire must be covered
    for label in ("Camp Fire 2018", "Palisades", "Eaton", "Uiseong", "Uljin", "Gangneung"):
        assert label in text, f"Report missing {label}"
    # Strip inline code, fenced code, and quoted strings before checking prose terminology
    stripped = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    stripped = re.sub(r"`[^`]*`", "", stripped)
    stripped = re.sub(r'"[^"]*"', "", stripped)
    assert not re.search(r"\bclosed\b", stripped, flags=re.IGNORECASE), "Found forbidden word 'closed' in report prose"
    assert not re.search(r"\bcut off\b", stripped, flags=re.IGNORECASE), "Found forbidden phrase 'cut off' in report prose"
    assert not re.search(r"\bwindow\b", stripped, flags=re.IGNORECASE), "Found forbidden word 'window' in report prose"

    needs = (ROOT / "NEEDS.md").read_text(encoding="utf-8")
    for token in ("CENSUS_API_KEY", "pems.dot.ca.gov", "EX_API_KEY", "ITS_API_KEY", "KMA_APIHUB_AUTH_KEY", "KOSIS_API_KEY"):
        assert token in needs, f"NEEDS.md missing {token}"


def test_frozen_files_unmodified_vs_base() -> None:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--name-only", "0aecd34"],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        pytest.skip("Git base commit 0aecd34 not reachable in this checkout")
    changed = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
    for fp in FROZEN_PATHS:
        if fp == "src/pass4_v3.py":
            # src/pass4_v3.py added opt-in G4 radiant-heat controls in 97c2d8e (merged at 2ae1507);
            # verify zero diffs since 97c2d8e and untouched legacy defaults.
            proc_g4 = subprocess.run(
                ["git", "-C", str(ROOT), "diff", "--name-only", "97c2d8e", "--", fp],
                capture_output=True, text=True, check=False,
            )
            if proc_g4.returncode == 0:
                assert proc_g4.stdout.strip() == "", f"Frozen file modified vs 97c2d8e: {fp}"
            cfg_def = PASS4V3Config()
            assert cfg_def.q_crit_civ_kw_m2 is None
            assert cfg_def.q_crit_van_kw_m2 is None
            assert cfg_def.q_crit_eng_kw_m2 is None
            assert cfg_def.use_tilted_wide_flame is False
            assert cfg_def.p_passable_avoid_threshold == cfg_def.p_passable_block_threshold
        else:
            assert fp not in changed, f"Frozen file modified: {fp}"
    for pfx in FROZEN_PREFIXES:
        assert not any(c.startswith(pfx) for c in changed), f"Frozen directory modified: {pfx}"
