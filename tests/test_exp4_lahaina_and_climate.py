"""Unit & invariant tests for Experiment IV (3-Biome Real-Event Validation & CMIP6 Climate Stress):
  1. Lahaina 2023 real OSM graph integrity, named coastal corridors, & strict temporal progression.
  2. Lahaina Dynamic CTM hydrodynamic mass conservation (< 1e-6) & coastal bottleneck gridlock.
  3. Climate-amplification monotonicity across ALL 3 real biomes (Uiseong, Camp Fire, Lahaina)
     over the full 7-step sensitivity ladder (HIST -> SSP2-4.5 low/central/high -> SSP5-8.5 low/central/high).
  4. Literature scenario parameter ordering & Climate-Adaptation Resilience Recovery arithmetic.
  5. 100% standalone zero-solver-import verification (`verify_coupled_certificate.py`) across
     all exported Experiment IV certificates (`exp4__lahaina__*.json` & `exp4__climate__*.json`).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import verify_coupled_certificate as VCC
from src.climate_stress import (
    CLIMATE_SCENARIOS,
    ORDERED_SCENARIO_IDS,
    compute_adaptation_resilience_recovery,
    verify_climate_monotonicity,
)
from src.ctm_traffic import build_snapshot_ctm
from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.lahaina_loader import load_lahaina_snapshot
from src.model import INF_TIME
from src.solvers import eval_round_trip_all_villages
from src.traffic_contraflow import build_police_corridors, build_snapshot_congestion


def test_lahaina_real_osm_corridors_and_temporal_progression():
    """Lahaina 2023 loader must expose real named West Maui evacuation corridors, unburned
    safe shelters, and strictly monotonic fire progression from 15:00 -> 15:20 -> 15:40 HST."""
    s1500 = load_lahaina_snapshot("15:00", tau_load=600)
    s1520 = load_lahaina_snapshot("15:20", tau_load=600)
    s1540 = load_lahaina_snapshot("15:40", tau_load=600)

    g0 = s1500.graph
    assert g0.n_nodes >= 2000
    assert g0.n_edges >= 5000
    assert len(s1500.task.villages) >= 35
    assert len(s1500.task.shelters) >= 10
    assert len(s1500.staging_depots) >= 2

    # All required real Lahaina evacuation corridors must be present in the OSM graph
    all_names = {nm.lower() for nm in (g0.edge_names or []) if nm}
    for required_road in (
        "honoapiilani",
        "lahaina bypass",
        "keawe",
        "papalaua",
        "front st",
        "lahainaluna",
    ):
        assert any(required_road in nm for nm in all_names), f"Missing real OSM corridor matching {required_road!r}"

    # All safe shelters must be unburned across all 3 replay snapshots
    for snap in (s1500, s1520, s1540):
        for sh in snap.task.shelters:
            assert not snap.graph.VBlock[sh], f"Shelter {sh} unexpectedly burned in {snap.snapshot_id}"

    # Strict temporal monotonicity: 15:00 -> 15:20 -> 15:40 HST never delays fire blocking or increases leave-by
    rt0 = eval_round_trip_all_villages(s1500.graph, s1500.task)
    rt1 = eval_round_trip_all_villages(s1520.graph, s1520.task)
    rt2 = eval_round_trip_all_villages(s1540.graph, s1540.task)

    for e in range(g0.n_edges):
        b0 = s1500.graph.B[e][0][0] if s1500.graph.B[e] else INF_TIME
        b1 = s1520.graph.B[e][0][0] if s1520.graph.B[e] else INF_TIME
        b2 = s1540.graph.B[e][0][0] if s1540.graph.B[e] else INF_TIME
        assert b2 <= b1 <= b0, f"Non-monotonic edge {e} arrival across 15:00->15:20->15:40: {b0}, {b1}, {b2}"

    for v in s1500.task.villages:
        lb0 = rt0[v][-1][1] if rt0[v] else -1
        lb1 = rt1[v][-1][1] if rt1[v] else -1
        lb2 = rt2[v][-1][1] if rt2[v] else -1
        assert lb2 <= lb1 <= lb0, f"Non-monotonic leave-by for village {v}: {lb0}, {lb1}, {lb2}"


def test_lahaina_ctm_mass_conservation_and_coastal_gridlock():
    """Dynamic CTM on Lahaina 15:00 HST must conserve vehicle mass to < 1e-6 (machine
    precision) and naturally reproduce coastal bottleneck congestion & spillback on
    Honoapiilani Highway and Lahaina Bypass."""
    snap = load_lahaina_snapshot("15:00", tau_load=600)
    snap_sev, cres = build_snapshot_congestion(snap, stress_level="severe")
    pcorrs = build_police_corridors(
        snap_sev.graph, cres.D_free, cres.edge_loads, snap.staging_depots, g_approach=snap.graph,
    )
    adm_pids = [
        pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
        if p.admissible
    ][:2]

    ctm_net, ctm_base = build_snapshot_ctm(snap, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=0)
    _, ctm_pol = build_snapshot_ctm(
        snap, police_corridors=pcorrs, active_police_pids=adm_pids, setup_delay_s=600, ctm_net=ctm_net,
    )

    assert ctm_base.n_cells > 50
    assert ctm_base.total_demand_vehicles > 3000.0
    assert ctm_base.max_mass_conservation_rel_err < 1e-6
    assert ctm_pol.max_mass_conservation_rel_err < 1e-6
    assert ctm_base.spillback_junction_steps > 1000
    assert ctm_base.peak_network_queue_vehicles > 1000.0

    # Verify Honoapiilani Highway & Lahaina Bypass naturally experience severe CTM congestion
    g = snap.graph
    for road_sub in ("honoapiilani", "lahaina bypass"):
        edges = [e for e in range(g.n_edges) if g.edge_names[e] and road_sub in g.edge_names[e].lower()]
        cells = {ctm_net.edge_to_cell[e] for e in edges if e in ctm_net.edge_to_cell}
        assert cells, f"No CTM cells loaded on {road_sub}"
        peak_rho = max(ctm_base.cell_peak_density_ratio[c] for c in cells)
        assert peak_rho >= 0.75, f"Expected heavy coastal queue on {road_sub}, got peak_rho={peak_rho:.3f}"


def test_climate_amplification_monotonicity_all_three_biomes():
    """Higher CMIP6 climate warming across the 7-step sensitivity ladder (HIST -> SSP2-4.5
    low/central/high -> SSP5-8.5 low/central/high) must strictly preserve or shrink leave-by
    with ZERO monotonicity violations across all 3 real wildfire biomes."""
    snaps = [
        load_uiseong_andong_snapshot("2025-03-25T03:00:00+00:00", source="fire_discs", tau_load=600),
        load_camp_fire_snapshot("08:00", tau_load=600),
        load_lahaina_snapshot("15:00", tau_load=600),
    ]
    for snap in snaps:
        res = verify_climate_monotonicity(snap)
        assert res["total_monotonicity_violations"] == 0, (
            f"Climate monotonicity violated on {snap.snapshot_id}: {res}"
        )
        assert res["edge_checks"] > 0 and res["village_free_checks"] > 0 and res["village_cong_checks"] > 0


def test_climate_scenario_specs_and_recovery_metrics():
    """Climate scenario parameters must satisfy strict physical warming ordering, and
    adaptation resilience recovery metrics must compute exact percentages."""
    h = CLIMATE_SCENARIOS["HIST"]
    s2 = CLIMATE_SCENARIOS["SSP2_45_2050"]
    s5 = CLIMATE_SCENARIOS["SSP5_85_2090"]

    assert list(ORDERED_SCENARIO_IDS) == ["HIST", "SSP2_45_2050", "SSP5_85_2090"]
    assert h.delta_temp_c < s2.delta_temp_c < s5.delta_temp_c
    assert h.spread_scale("high") < s2.spread_scale("low") < s2.spread_scale("central") < s2.spread_scale("high")
    assert s2.spread_scale("high") < s5.spread_scale("low") < s5.spread_scale("central") < s5.spread_scale("high")
    assert h.spot_dist_range_m("central")[1] == 2000.0
    assert s2.spot_dist_range_m("central")[1] == 2400.0
    assert s5.spot_dist_range_m("central")[1] == 2800.0
    assert h.smoke_speed_factor > s2.smoke_speed_factor > s5.smoke_speed_factor > 0.0

    rec = compute_adaptation_resilience_recovery(
        ent_static_hist=10, ent_static_warm=25, ent_adapted_warm=0,
        res_static_hist=500.0, res_static_warm=420.0,
        res_adapted_hist=510.0, res_adapted_warm=490.0,
    )
    assert rec["climate_entrapment_surge_static"] == 15
    assert rec["warm_entrapment_eliminated_pct"] == 100.0
    assert rec["climate_surge_eliminated_pct"] == 100.0
    assert rec["adapted_net_resident_gain_vs_static_warm"] == 70.0


def test_exp4_all_exported_certificates_independently_valid():
    """Every exported Experiment IV certificate (`exp4__lahaina__*.json` and
    `exp4__climate__*.json`) must pass zero-solver-import standalone verification."""
    cert_dir = ROOT / "results" / "certificates"
    lahaina_certs = sorted(cert_dir.glob("exp4__lahaina__*.json"))
    climate_certs = sorted(cert_dir.glob("exp4__climate__*.json"))
    if not lahaina_certs and not climate_certs:
        pytest.skip("Experiment IV certificates not yet generated")

    assert len(lahaina_certs) >= 18, f"Expected >= 18 Lahaina certificates, found {len(lahaina_certs)}"
    assert len(climate_certs) >= 12, f"Expected >= 12 Climate certificates, found {len(climate_certs)}"

    for cp in lahaina_certs + climate_certs:
        cert = json.loads(cp.read_text(encoding="utf-8"))
        ok, msgs = VCC.verify_certificate(cert, check_minimality=True)
        assert ok, f"Certificate {cp.name} failed standalone verification: {msgs}"
