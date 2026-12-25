"""Behavior-level verification tests for Sub-Swarm 2: Traffic Realism & Country/Biome Dispatch Registry.

Covers:
  1. AST-pure Layer 3 isolation (zero Layer 1/2 wildfire physics imports).
  2. Real OSM + pre-fire PeMS `ca_meta.csv` per-edge lane overrides, motorway sliver healing,
     and strict zero evaluation-day leakage on cached pre-fire station routine profiles.
  3. Multi-lane throughput & mid-corridor on-ramp / off-ramp exact CTM mass conservation (`<= 1e-12`)
     and zero FIFO violations.
  4. Daganzo asymmetric merge priority & spillback conservation under downstream saturation.
  5. Two-phase DOT/Police contraflow setup-delay transition dynamics (clearing interval +
     linear mobilization ramp + smooth release) and measurable throughput delay vs. instant contraflow.
  6. Multi-modal traffic classes (`CIV_CAR`, `TRANSIT_BUS` 2.5 PCE, `RAIL_SHUTTLE_HUB` headway
     transfer, `EMERGENCY_FIRE_APPARATUS` decoupled counter-flow travel times + physical-blockage
     threshold + lane-width-dependent opposing-lane drag).
  7. Immutable Country/Biome Dispatch Registry (`US_WUI_CANYON`, `KR_MOUNTAIN_PINE`,
     `CA_BOREAL_HIGHWAY`, `AU_EUCALYPTUS_BLACKOUT`) non-contamination, `BiomeContaminationError`,
     conservative leave-by safety, and zero-overhead compiled dispatch.
"""
from __future__ import annotations

import ast
import json
import sys
import time
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.biome_registry import (
    BIOME_REGISTRY,
    COUNTRY_TO_BIOMES,
    BiomeContaminationError,
    BiomeDomainSpec,
    BiomeId,
    BiomeProfile,
    BiomeRoutingParams,
    CountryCode,
    assert_no_cross_country_contamination,
    dispatch_biome_profile,
    get_sw2_latency_treatment,
    resolve_biome_for_fire,
    verify_registry_isolation,
)
from src.dynamic_router import (
    RouterConfig,
    build_shared_dynamic_ctm_network,
    enumerate_exit_corridors,
    run_strategy_simulation,
)
from src.exp17_dual_map_coupling import solve_exact_full_leave_by
from src.exp18_adaptive_multiepoch_synthesis import (
    AdaptiveDualMapRouter,
    build_exp18_ablation_arms,
    solve_exp18_dual_map_leave_by,
)
from src.hazard_interface import EdgeHazardState
from src.model import DynamicGraph, INF_TIME
from src.traffic_realism import (
    AsymmetricMergeConfig,
    ContraflowTransitionSpec,
    CorridorRampProfile,
    EdgeLaneOverrideMap,
    EmergencyApparatusSpec,
    FundamentalDiagramConfig,
    MultiModalFleetSpec,
    RailShuttleHubSpec,
    TrafficClass,
    TrafficRealismConfig,
    TransitBusSpec,
    _excel_serial_to_dt,
    build_apparatus_fifo_travel_times,
    build_edge_lanes_override,
    build_sw2_pems_simulation_inputs,
    simulate_rail_shuttle_transfer_step,
)

DATA_EXP14 = ROOT / "data_exp14"
DATA_EXP15 = ROOT / "data_exp15"
DATA_SW2 = ROOT / "data_sw2_traffic_biome"

FORBIDDEN_LAYER12_IMPORTS = {
    "pass4",
    "pass4_v3",
    "pass4_memory",
    "spotting_kernel",
    "korean_fuel_physics",
    "fire_ensemble",
    "satellite_uncertainty",
    "sat_layers",
}


# ---------------------------------------------------------------------------
# Helpers: Small Deterministic Multi-Corridor Test Graphs
# ---------------------------------------------------------------------------

def _make_corridor_graph(
    *,
    horizon_s: int = 7200,
    n_main_edges: int = 4,
    edge_len_m: float = 1000.0,
    edge_D_s: int = 36,
    road_class: str = "motorway",
    add_side_ramp: bool = False,
) -> DynamicGraph:
    """Build a directed corridor `0 -> 1 -> ... -> n_main_edges` (shelter = n_main_edges)
    plus an optional side ramp `n_main_edges + 1 -> 1` (origin on ramp merging into node 1)."""
    n_nodes = n_main_edges + 1 + (1 if add_side_ramp else 0)
    tail: list[int] = []
    head: list[int] = []
    D: list[int] = []
    length_m: list[float] = []
    edge_classes: list[str | None] = []
    edge_names: list[str | None] = []
    reverse_edge: list[int | None] = []

    # Forward mainline edges 0..n_main_edges-1
    for i in range(n_main_edges):
        tail.append(i)
        head.append(i + 1)
        D.append(edge_D_s)
        length_m.append(edge_len_m)
        edge_classes.append(road_class)
        edge_names.append("Test Freeway NB")
        reverse_edge.append(None)

    # Reverse mainline edges (for contraflow/reverse topology completeness)
    for i in range(n_main_edges):
        fwd_idx = i
        rev_idx = len(tail)
        tail.append(i + 1)
        head.append(i)
        D.append(edge_D_s)
        length_m.append(edge_len_m)
        edge_classes.append(road_class)
        edge_names.append("Test Freeway SB")
        reverse_edge.append(fwd_idx)
        reverse_edge[fwd_idx] = rev_idx

    if add_side_ramp:
        ramp_origin = n_main_edges + 1
        tail.append(ramp_origin)
        head.append(1)
        D.append(60)
        length_m.append(800.0)
        edge_classes.append("tertiary")
        edge_names.append("Test On-Ramp")
        reverse_edge.append(None)

    node_xy = [(float(i) * edge_len_m, 0.0) for i in range(n_main_edges + 1)]
    if add_side_ramp:
        node_xy.append((edge_len_m, -800.0))

    return DynamicGraph(
        H=horizon_s,
        n_nodes=n_nodes,
        tail=tail,
        head=head,
        D=D,
        waitable=[True] * n_nodes,
        reverse_edge=reverse_edge,
        edge_classes=edge_classes,
        edge_names=edge_names,
        length_m=length_m,
        node_xy=node_xy,
    )


def _make_hazard_state(
    edge_id: int,
    t_eval_s: float,
    *,
    blocked: bool = False,
) -> EdgeHazardState:
    if blocked:
        return EdgeHazardState(
            edge_id=edge_id,
            t_eval_s=t_eval_s,
            p_passable_civ=0.0,
            p_passable_van=0.0,
            p_passable_eng=0.0,
            p_spot=0.0,
            speed_factor=0.1,
            dominant_mechanism="direct_flame",
            t_block_est_s=t_eval_s,
            requires_human_review=True,
            avoid_band_civ=True,
            hard_fire_overlap=True,
            telemetry_observed=True,
            coarse_uncertainty_only=False,
        )
    return EdgeHazardState(
        edge_id=edge_id,
        t_eval_s=t_eval_s,
        p_passable_civ=1.0,
        p_passable_van=1.0,
        p_passable_eng=1.0,
        p_spot=0.0,
        speed_factor=1.0,
        dominant_mechanism="none",
        t_block_est_s=None,
        requires_human_review=False,
        avoid_band_civ=False,
        hard_fire_overlap=False,
        telemetry_observed=True,
        coarse_uncertainty_only=False,
    )


def _clear_hazard_stream(g: DynamicGraph, dt_tick_s: int = 300) -> dict[float, dict[int, EdgeHazardState]]:
    stream: dict[float, dict[int, EdgeHazardState]] = {}
    for t in range(0, g.H + 1, dt_tick_s):
        tf = float(t)
        stream[tf] = {e: _make_hazard_state(e, tf, blocked=False) for e in range(g.n_edges)}
    return stream


# ---------------------------------------------------------------------------
# 1. AST Layer-3 Purity & Provenance / Zero-Leakage Checks
# ---------------------------------------------------------------------------

def test_sw2_modules_are_ast_pure_layer3() -> None:
    for rel in (
        "src/traffic_realism.py",
        "src/biome_registry.py",
        "src/dynamic_router.py",
        "src/exp18_adaptive_multiepoch_synthesis.py",
    ):
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.update(alias.name.split("."))
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.update(node.module.split("."))
        bad = imported & FORBIDDEN_LAYER12_IMPORTS
        assert not bad, f"{rel} violated Layer 3 AST purity with imports: {bad}"


def test_real_silverado_osm_pems_lane_override_and_zero_leakage() -> None:
    g_raw = json.loads((DATA_EXP14 / "silverado_2020/graph.json").read_text(encoding="utf-8"))
    det_snap = json.loads((DATA_EXP14 / "silverado_2020/detectors_snapped.json").read_text(encoding="utf-8"))
    routine_bg = json.loads((DATA_EXP15 / "silverado_2020/routine_background_flow.json").read_text(encoding="utf-8"))

    lane_map = build_edge_lanes_override(
        g_raw,
        det_snap,
        routine_bg,
        include_non_motorway_osm=True,
        mainline_lane_source="osm_smoothed_with_pems_floor",
        heal_motorway_artifacts=True,
    )
    assert lane_map.zero_eval_day_leakage is True
    assert lane_map.n_edges_overridden > 1000

    # Every Silverado I-5 PeMS detector mainline edge must exceed the frozen 3.0-lane proxy
    det_lanes = [lane_map.edge_lanes[int(m["edge_idx"])] for m in det_snap["matched"]]
    assert min(det_lanes) >= 4.0
    assert max(det_lanes) >= 6.0

    # Verify zero evaluation-day leakage across all 3 real CA pre-fire routine profiles
    for fid in ("kincade_2019", "glass_2020", "silverado_2020"):
        prof = json.loads((DATA_SW2 / f"{fid}_prefire_station_routines.json").read_text(encoding="utf-8"))
        pems = json.loads((DATA_EXP14 / f"{fid}/pems_parsed.json").read_text(encoding="utf-8"))
        ev_date = prof["eval_date_local"]
        days = prof["routine_days_used"]
        assert prof["zero_eval_day_leakage_verified"] is True
        assert len(days) >= 2
        assert all(d < ev_date for d in days), f"{fid} routine days {days} leaked >= {ev_date}"
        assert set(days).isdisjoint(set(pems["all_evac_days"])), f"{fid} routine days intersect evac days"


# ---------------------------------------------------------------------------
# 2. Multi-Lane Override & Mid-Corridor Ramp Mass Conservation
# ---------------------------------------------------------------------------

def test_multilane_override_and_mid_corridor_ramps_conserve_mass() -> None:
    g = _make_corridor_graph(horizon_s=5400, n_main_edges=4, road_class="motorway")
    vpop = {0: 4000.0}
    shelters = [4]
    cfg = RouterConfig(dt_s=15, update_interval_s=300, mobilization_horizon_s=3600, occupancy=2.0)
    corridors = enumerate_exit_corridors(g, [0], shelters, max_corridors=2)
    stream = _clear_hazard_stream(g)

    n_bins = g.H // 300
    ramp_prof = CorridorRampProfile(
        upstream_inflow_vph={0: tuple([7800.0] * n_bins)},
        mainline_corridor_paths={0: (0, 1, 2, 3)},
        mid_onramp_inflow_vph={1: tuple([1800.0] * n_bins)},
        mid_offramp_exit_frac={2: tuple([0.20] * n_bins)},
    )
    lane_6 = EdgeLaneOverrideMap(edge_lanes={0: 6.0, 1: 6.0, 2: 6.0, 3: 6.0}, n_edges_overridden=4)
    tr_6 = TrafficRealismConfig(
        edge_lanes=lane_6,
        ramp_profile=ramp_prof,
        fundamental_diagram=FundamentalDiagramConfig(
            bp_rho_frac=0.55, crit_slowdown_mult=1.0, enable_multilane_hov_cap=True, hov_min_lanes=5.0, multilane_hov_max_mult=3.2
        ),
    )

    # Compare default 3-lane proxy vs. 6-lane override under real 7,800+ vph urban freeway demand
    sctm_3 = build_shared_dynamic_ctm_network(
        g, {0: 2000.0}, shelters, corridors, dt_s=cfg.dt_s, background_corridor_paths={0: [0, 1, 2, 3]}
    )
    res_3 = run_strategy_simulation(
        g, vpop, shelters, stream, strategy="S2", adapter_name="t_3ln", corridors=corridors, shared_ctm=sctm_3,
        cfg=cfg, monitor_edges=[0, 1, 2, 3],
        background_edge_inflow_vph={0: [7800.0] * n_bins}, background_corridor_paths={0: [0, 1, 2, 3]},
    )

    sctm_6 = build_shared_dynamic_ctm_network(
        g, {0: 2000.0}, shelters, corridors, dt_s=cfg.dt_s,
        background_corridor_paths=ramp_prof.combined_corridor_paths(), traffic_realism=tr_6,
    )
    res_6 = run_strategy_simulation(
        g, vpop, shelters, stream, strategy="S2", adapter_name="t_6ln", corridors=corridors, shared_ctm=sctm_6,
        cfg=cfg, monitor_edges=[0, 1, 2, 3],
        background_edge_inflow_vph=ramp_prof.combined_background_inflow_vph(),
        background_corridor_paths=ramp_prof.combined_corridor_paths(),
        traffic_realism=tr_6,
    )

    assert res_6.max_mass_conservation_rel_err <= 1.0e-12
    assert res_6.background_mass_conservation_rel_err <= 1.0e-12
    assert res_6.fifo_violations_civ == 0
    assert res_6.fifo_violations_van == 0
    assert res_6.background_injected_vehicles > res_3.background_injected_vehicles * 1.15
    # 6-lane urban freeway must deliver higher throughput and lower peak congestion than 3-lane bottleneck
    assert res_6.background_arrived_vehicles > res_3.background_arrived_vehicles * 1.25
    assert res_6.arrival_rate >= res_3.arrival_rate
    assert res_6.mean_peak_multiplier_loaded < res_3.mean_peak_multiplier_loaded


# ---------------------------------------------------------------------------
# 3. Daganzo Asymmetric Merge Priority & Spillback Conservation
# ---------------------------------------------------------------------------

def test_daganzo_asymmetric_merge_prioritizes_mainline_and_conserves_spillback() -> None:
    g = _make_corridor_graph(horizon_s=1800, n_main_edges=3, road_class="motorway", add_side_ramp=True)
    # Origin 0 on motorway mainline (edge 0 -> node 1), origin 4 on tertiary ramp (edge 6 -> node 1),
    # both merging into downstream edge 1 (constrained to 1.5 lanes = 2970 vph -> saturated for full horizon!).
    vpop = {0: 7200.0, 4: 7200.0}
    shelters = [3]
    cfg = RouterConfig(dt_s=15, update_interval_s=300, mobilization_horizon_s=1500, occupancy=2.0)
    corridors = enumerate_exit_corridors(g, [0, 4], shelters, max_corridors=2)
    stream = _clear_hazard_stream(g)

    # Cap downstream edge 1 at 1.5 lanes so node 1 is a genuine saturated Daganzo merge bottleneck
    lanes_bn = EdgeLaneOverrideMap(edge_lanes={0: 3.0, 1: 1.5, 2: 3.0, 6: 2.0}, n_edges_overridden=4)
    tr_sym = TrafficRealismConfig(edge_lanes=lanes_bn)
    tr_asym = TrafficRealismConfig(
        edge_lanes=lanes_bn,
        asymmetric_merge=AsymmetricMergeConfig(mainline_priority_mult=2.2, arterial_priority_mult=1.0, ramp_priority_mult=0.4),
    )

    sctm_sym = build_shared_dynamic_ctm_network(
        g, {0: 3600.0, 4: 3600.0}, shelters, corridors, dt_s=cfg.dt_s, traffic_realism=tr_sym
    )
    res_sym = run_strategy_simulation(
        g, vpop, shelters, stream, strategy="S2", adapter_name="sym", corridors=corridors, shared_ctm=sctm_sym,
        cfg=cfg, monitor_edges=[0, 1, 6], traffic_realism=tr_sym,
    )

    sctm_asym = build_shared_dynamic_ctm_network(
        g, {0: 3600.0, 4: 3600.0}, shelters, corridors, dt_s=cfg.dt_s, traffic_realism=tr_asym
    )
    res_asym = run_strategy_simulation(
        g, vpop, shelters, stream, strategy="S2", adapter_name="asym", corridors=corridors, shared_ctm=sctm_asym,
        cfg=cfg, monitor_edges=[0, 1, 6], traffic_realism=tr_asym,
    )

    assert res_asym.max_mass_conservation_rel_err <= 1.0e-12
    assert res_asym.fifo_violations_civ == 0
    # Under downstream merge saturation, asymmetric merge grants higher throughput & lower queue to mainline (edge 0)
    # while holding back the merging ramp (edge 6) in conserved upstream spillback queue!
    main_flow_sym = sum(r["flow_vph_total"] for r in res_sym.edge_timeseries[0])
    main_flow_asym = sum(r["flow_vph_total"] for r in res_asym.edge_timeseries[0])
    ramp_flow_sym = sum(r["flow_vph_total"] for r in res_sym.edge_timeseries[6])
    ramp_flow_asym = sum(r["flow_vph_total"] for r in res_asym.edge_timeseries[6])
    main_q_sym = max(r["queue_veh"] for r in res_sym.edge_timeseries[0])
    main_q_asym = max(r["queue_veh"] for r in res_asym.edge_timeseries[0])
    ramp_q_sym = max(r["queue_veh"] for r in res_sym.edge_timeseries[6])
    ramp_q_asym = max(r["queue_veh"] for r in res_asym.edge_timeseries[6])
    assert main_flow_asym > main_flow_sym
    assert ramp_flow_asym < ramp_flow_sym
    assert main_q_asym < main_q_sym
    assert ramp_q_asym > ramp_q_sym


# ---------------------------------------------------------------------------
# 4. Two-Phase Contraflow Setup-Delay Transition Dynamics
# ---------------------------------------------------------------------------

def test_contraflow_setup_delay_dynamics_and_throughput_impact() -> None:
    spec = ContraflowTransitionSpec(
        clearing_delay_s=600.0,
        ramp_duration_s=600.0,
        capacity_gain_frac=0.65,
        clearing_staging_drag=0.95,
        release_ramp_s=300.0,
    )
    # Analytic 4-phase verification
    assert spec.capacity_multiplier(100.0, 300.0) == pytest.approx(1.0)
    assert spec.capacity_multiplier(500.0, 300.0) == pytest.approx(0.95)
    assert spec.capacity_multiplier(1200.0, 300.0) == pytest.approx(0.95 + 0.5 * (1.65 - 0.95))
    assert spec.capacity_multiplier(1800.0, 300.0) == pytest.approx(1.65)
    assert spec.capacity_multiplier(2150.0, 300.0, t_release_s=2000.0) == pytest.approx(1.325)
    assert spec.capacity_multiplier(2400.0, 300.0, t_release_s=2000.0) == pytest.approx(1.0)

    # End-to-end CTM test: delayed setup vs instant zero-delay contraflow on saturated 2-lane arterial
    g = _make_corridor_graph(horizon_s=2700, n_main_edges=3, road_class="primary")
    vpop = {0: 6000.0}
    shelters = [3]
    cfg = RouterConfig(dt_s=15, update_interval_s=300, mobilization_horizon_s=1800, occupancy=2.0)
    corridors = enumerate_exit_corridors(g, [0], shelters, max_corridors=2)
    stream = _clear_hazard_stream(g)

    sched = {0: (0.0, None), 1: (0.0, None), 2: (0.0, None)}
    cf_instant = ContraflowTransitionSpec(
        clearing_delay_s=0.0, ramp_duration_s=0.0, capacity_gain_frac=0.65, scheduled_edge_activations=sched
    )
    cf_delayed = ContraflowTransitionSpec(
        clearing_delay_s=900.0, ramp_duration_s=900.0, capacity_gain_frac=0.65, scheduled_edge_activations=sched
    )

    sctm = build_shared_dynamic_ctm_network(g, {0: 3000.0}, shelters, corridors, dt_s=cfg.dt_s)
    res_inst = run_strategy_simulation(
        g, vpop, shelters, stream, strategy="S2", adapter_name="cf_inst", corridors=corridors, shared_ctm=sctm,
        cfg=cfg, traffic_realism=TrafficRealismConfig(contraflow_transition=cf_instant),
    )
    res_del = run_strategy_simulation(
        g, vpop, shelters, stream, strategy="S2", adapter_name="cf_del", corridors=corridors, shared_ctm=sctm,
        cfg=cfg, traffic_realism=TrafficRealismConfig(contraflow_transition=cf_delayed),
    )

    assert res_del.max_mass_conservation_rel_err <= 1.0e-12
    assert res_del.fifo_violations_civ == 0
    assert res_del.multimodal_telemetry is not None
    assert res_del.multimodal_telemetry.contraflow_ramp_active_cell_steps > 0
    assert res_del.multimodal_telemetry.contraflow_peak_mult_observed > 1.5
    # Setup clearing + mobilization ramp must clear fewer evacuees in 45 min than instant contraflow
    assert res_del.arrival_rate < res_inst.arrival_rate


# ---------------------------------------------------------------------------
# 5. Multi-Modal Traffic Classes (CIV_CAR, TRANSIT_BUS, RAIL_SHUTTLE_HUB, APPARATUS)
# ---------------------------------------------------------------------------

def test_multimodal_classes_conservation_and_apparatus_decoupling() -> None:
    g = _make_corridor_graph(horizon_s=5400, n_main_edges=3, road_class="secondary")
    vpop = {0: 7000.0}  # Heavy demand to jam 1.5-lane secondary corridor
    shelters = [3]
    cfg = RouterConfig(dt_s=15, update_interval_s=300, mobilization_horizon_s=2400, occupancy=2.0)
    corridors = enumerate_exit_corridors(g, [0], shelters, max_corridors=2)

    # Edge 2 suffers total physical blockage (hard_fire_overlap) after t = 3600s
    stream = _clear_hazard_stream(g)
    for t_s, st_map in stream.items():
        if t_s >= 3600.0:
            st_map[2] = _make_hazard_state(2, t_s, blocked=True)

    bus_spec = TransitBusSpec(hub_demand_buses={0: 25.0}, pce=2.5, pax_per_bus=40.0, mobilization_horizon_s=1800.0)
    rail_spec = RailShuttleHubSpec(hub_nodes=(3,), transfer_cap_pax_per_h=3600.0, headway_s=600)
    app_spec = EmergencyApparatusSpec(counterflow_active_windows={0: (0.0, 3600.0), 1: (0.0, 3600.0)})
    mm_spec = MultiModalFleetSpec(transit_bus=bus_spec, rail_shuttle=rail_spec, emergency_apparatus=app_spec)

    # Verify lane-width-dependent opposing apparatus capacity drag
    assert app_spec.opposing_capacity_factor(2.0) < app_spec.opposing_capacity_factor(3.0)
    assert app_spec.opposing_capacity_factor(3.0) < app_spec.opposing_capacity_factor(6.0)

    # Verify standalone rail shuttle transfer conservation
    w_rem, boarded = simulate_rail_shuttle_transfer_step(100.0, 250.0, t_cur_s=600, dt_s=15, spec=rail_spec)
    assert abs((w_rem + boarded) - 350.0) <= 1.0e-12
    assert boarded > 0.0

    sctm = build_shared_dynamic_ctm_network(g, {0: 3500.0}, shelters, corridors, dt_s=cfg.dt_s)
    res_mm = run_strategy_simulation(
        g, vpop, shelters, stream, strategy="S2", adapter_name="mm_test", corridors=corridors, shared_ctm=sctm,
        cfg=cfg, traffic_realism=TrafficRealismConfig(multimodal=mm_spec),
    )

    assert res_mm.max_mass_conservation_rel_err <= 1.0e-12
    assert res_mm.fifo_violations_civ == 0
    tel = res_mm.multimodal_telemetry
    assert tel is not None
    assert tel.bus_injected == pytest.approx(25.0, abs=1.0e-6)
    assert tel.bus_arrived > 0.0
    assert tel.bus_mass_conservation_rel_err <= 1.0e-12
    assert tel.bus_pax_arrived == pytest.approx(tel.bus_arrived * 40.0, rel=1.0e-6)
    assert tel.rail_pax_arrived_at_hubs > 0.0
    assert tel.rail_pax_boarded > 0.0
    assert tel.rail_mass_conservation_rel_err <= 1.0e-12
    assert tel.apparatus_counterflow_drag_cell_steps > 0
    assert tel.fifo_violations_apparatus == 0
    assert tel.d_td_apparatus is not None

    # Apparatus decoupled from civilian jam crawl during counterflow (t=1500s on jammed edge 0)
    civ_tt_jam = res_mm.d_td_civ.travel_time(0, 1500)
    app_tt_jam = tel.d_td_apparatus.travel_time(0, 1500)
    assert civ_tt_jam > g.D[0] * 1.5
    assert app_tt_jam < civ_tt_jam

    # Under total physical blockage (edge 2 at t=3900s), apparatus ALSO slows to blocked crawl!
    app_tt_clear = tel.d_td_apparatus.travel_time(2, 600)
    app_tt_blocked = tel.d_td_apparatus.travel_time(2, 3900)
    assert app_tt_blocked >= g.D[2] * 10
    assert app_tt_blocked > app_tt_clear * 5

    # Verify TrafficClass enum contains all 4 required modalities
    assert {tc.value for tc in TrafficClass} == {
        "CIV_CAR",
        "TRANSIT_BUS",
        "RAIL_SHUTTLE_HUB",
        "EMERGENCY_FIRE_APPARATUS",
    }


def test_intermediate_non_shelter_rail_hub_preserves_cell_boundary_and_conservation() -> None:
    # Short 150 m edges where cell contraction would merge nodes 0->1->2->3 unless rail hub node 2 breaks the chain
    g = _make_corridor_graph(horizon_s=3600, n_main_edges=3, edge_len_m=150.0, edge_D_s=10, road_class="primary")
    vpop = {0: 600.0}
    shelters = [3]
    cfg = RouterConfig(dt_s=15, update_interval_s=300, mobilization_horizon_s=1800, occupancy=2.0)
    corridors = enumerate_exit_corridors(g, [0], shelters, max_corridors=2)
    stream = _clear_hazard_stream(g)

    bus_spec = TransitBusSpec(hub_demand_buses={0: 10.0}, pce=2.5, pax_per_bus=40.0, mobilization_horizon_s=900.0)
    rail_spec = RailShuttleHubSpec(hub_nodes=(2,), transfer_cap_pax_per_h=3600.0, headway_s=300)
    tr_cfg = TrafficRealismConfig(multimodal=MultiModalFleetSpec(transit_bus=bus_spec, rail_shuttle=rail_spec))

    sctm = build_shared_dynamic_ctm_network(
        g, {0: 300.0}, shelters, corridors, dt_s=cfg.dt_s, traffic_realism=tr_cfg
    )
    assert any(c.end_node == 2 for c in sctm.cells), "CTM contraction merged past non-shelter rail hub node 2"
    res = run_strategy_simulation(
        g, vpop, shelters, stream, strategy="S2", adapter_name="mid_rail", corridors=corridors, shared_ctm=sctm,
        cfg=cfg, traffic_realism=tr_cfg,
    )
    tel = res.multimodal_telemetry
    assert tel is not None
    assert tel.bus_arrived == pytest.approx(10.0, abs=1.0e-6)
    assert tel.rail_pax_arrived_at_hubs == pytest.approx(400.0, abs=1.0e-4)
    assert tel.rail_pax_boarded > 0.0
    assert tel.rail_mass_conservation_rel_err <= 1.0e-12
    assert res.max_mass_conservation_rel_err <= 1.0e-12


# ---------------------------------------------------------------------------
# 6. Country/Biome Dispatch Registry Isolation, Safety & Zero-Overhead Check
# ---------------------------------------------------------------------------

def test_biome_registry_isolation_immutability_and_zero_contamination() -> None:
    audit = verify_registry_isolation()
    assert audit["n_profiles"] == 4
    assert audit["n_countries"] == 4
    assert audit["zero_cross_country_contamination"] is True

    us = dispatch_biome_profile(BiomeId.US_WUI_CANYON, country_code=CountryCode.US)
    kr = dispatch_biome_profile(BiomeId.KR_MOUNTAIN_PINE, country_code=CountryCode.KR)
    ca = dispatch_biome_profile(BiomeId.CA_BOREAL_HIGHWAY, country_code=CountryCode.CA)
    au = dispatch_biome_profile(BiomeId.AU_EUCALYPTUS_BLACKOUT, country_code=CountryCode.AU)

    # Strict domain fidelity & zero cross-country leakage
    assert us.domain.us_genasys_zone_staging is True and us.routing.shadow_evac_multiplier == pytest.approx(1.1902)
    assert kr.domain.kr_steep_pine_ridge_gt20deg is True and kr.domain.kr_elderly_nondriving_fleet_priority is True
    assert kr.domain.us_genasys_zone_staging is False and kr.routing.shadow_evac_multiplier == pytest.approx(1.0)
    assert ca.domain.ca_boreal_tourist_surge is True and ca.routing.use_single_spine_canyon_gate is False
    assert au.domain.au_cool_change_wind_reversal_guard is True and au.routing.blackout_persistence_s == 5400
    assert au.domain.wind_reversal_deg_trigger == pytest.approx(90.0)

    # Cross-country mismatches MUST raise BiomeContaminationError
    with pytest.raises(BiomeContaminationError):
        dispatch_biome_profile(BiomeId.US_WUI_CANYON, country_code=CountryCode.KR)
    with pytest.raises(BiomeContaminationError):
        dispatch_biome_profile(BiomeId.KR_MOUNTAIN_PINE, country_code=CountryCode.US)
    with pytest.raises(BiomeContaminationError):
        resolve_biome_for_fire("uiseong_yeongdeok_2025", expected_country="US")
    with pytest.raises(BiomeContaminationError):
        resolve_biome_for_fire("camp_fire_2018", expected_country="AU")
    with pytest.raises(BiomeContaminationError):
        assert_no_cross_country_contamination(us, expected_country="CA", fire_id="jasper_2024")

    # Immutability: registry mapping and slotted frozen profiles cannot be mutated at runtime
    with pytest.raises(TypeError):
        BIOME_REGISTRY[BiomeId.US_WUI_CANYON] = kr  # type: ignore[index]
    with pytest.raises(TypeError):
        COUNTRY_TO_BIOMES[CountryCode.US] = ()  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        us.routing.shadow_evac_multiplier = 99.0  # type: ignore[misc]

    # O(1) compiled dispatch speed: 10,000 lookups must finish well under 50 ms
    t0 = time.perf_counter()
    for _ in range(10_000):
        _ = dispatch_biome_profile(BiomeId.US_WUI_CANYON, country_code=CountryCode.US)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0, f"10k biome dispatches took {elapsed_ms:.2f} ms (expected < 50 ms)"


def test_biome_registry_adapter_preserves_g1_leave_by_conservatism() -> None:
    g = _make_corridor_graph(horizon_s=7200, n_main_edges=4, road_class="primary")
    # Fire blocks edge 2 at t = 4200s
    g.B[2] = [(4200, INF_TIME)]
    origin_veh = {0: 300.0, 1: 200.0}
    shelters = [4]
    corridors = enumerate_exit_corridors(g, [0, 1], shelters, max_corridors=2)
    bundles = build_exp18_ablation_arms(g, origin_veh, shelters, corridors=corridors)
    c4 = bundles["C4_AMR_Graph"]
    lb_ref, _, _ = solve_exact_full_leave_by(g, shelters)
    hz0 = _clear_hazard_stream(g)[0.0]

    for bid in BiomeId:
        prof = dispatch_biome_profile(bid)
        router = AdaptiveDualMapRouter(
            c4, origin_veh, strategy="S4", detail_corridors=corridors, biome_profile=prof
        )
        assert router.biome_isolation_tag == prof.isolation_tag
        assert router.bundle.arm_cfg.jam_mult_threshold == pytest.approx(prof.routing.jam_mult_threshold)
        assert router.bundle.arm_cfg.collector_min_cap_vps == pytest.approx(prof.routing.collector_min_cap_vps)
        assert router.bundle.arm_cfg.use_dual_canyon_gate is prof.routing.use_single_spine_canyon_gate
        rep = router.compute_routing_update(0.0, hz0)
        assert len(rep["cohort_routes"]) > 0
        lb = solve_exp18_dual_map_leave_by(
            router.bundle,
            [0, 1],
            hazard_states=hz0,
            t_eval_s=0.0,
            conservative_portal_margin_s=prof.routing.conservative_portal_margin_s,
        )
        for o in (0, 1):
            assert lb.origin_leave_by[o] <= lb_ref[o], f"{bid} produced unsafe leave-by overestimate on origin {o}"


# ---------------------------------------------------------------------------
# 7. Permanent Regression Tests for Interrogate Findings 1-11
# ---------------------------------------------------------------------------

def test_finding1_excel_serial_minute_rounding_prevents_bin_drops() -> None:
    import datetime

    # 2020-10-12 09:14:59.999999 must round to 09:15:00 rather than truncating to 09:14
    dt_exact = datetime.datetime(2020, 10, 12, 9, 15, 0)
    ser_exact = (dt_exact - datetime.datetime(1899, 12, 30)).total_seconds() / 86400.0
    for eps in (-1.0e-10, -1.0e-9, -1.0e-8, 0.0, 1.0e-9):
        dt_out = _excel_serial_to_dt(ser_exact + eps)
        assert dt_out == dt_exact, f"eps={eps} produced {dt_out} instead of {dt_exact}"
    # Verify all 3 regenerated routine files contain strictly valid 5-min bins and non-zero routine profiles
    for fid in ("kincade_2019", "glass_2020", "silverado_2020"):
        prof = json.loads((DATA_SW2 / f"{fid}_prefire_station_routines.json").read_text(encoding="utf-8"))
        assert len(prof["stations"]) >= 18
        for st in prof["stations"].values():
            assert len(st["routine_flow_vph_total_5min"]) == len(prof["tods_local"])


def test_finding2_default_contraflow_transition_never_regresses_s4_above_s3() -> None:
    g = DynamicGraph(
        H=1800,
        n_nodes=4,
        tail=[0, 1, 2, 1, 2, 3],
        head=[1, 2, 3, 0, 1, 2],
        D=[40] * 6,
        length_m=[1000.0] * 6,
        waitable=[True] * 4,
        reverse_edge=[3, 4, 5, 0, 1, 2],
        edge_classes=["primary"] * 6,
        edge_names=["Main"] * 6,
        node_xy=[(0.0, 0.0), (1000.0, 0.0), (2000.0, 0.0), (3000.0, 0.0)],
    )
    for e in (0, 1, 2):
        g.B[e] = [(900, INF_TIME)]
    stream = {
        float(t): {
            e: _make_hazard_state(e, float(t), blocked=(e < 3 and t >= 900))
            for e in range(6)
        }
        for t in range(0, 1801, 150)
    }
    corrs = enumerate_exit_corridors(g, [0], [3], max_corridors=2)
    cfg = RouterConfig(dt_s=15, update_interval_s=300, mobilization_horizon_s=900, occupancy=2.0)
    sctm = build_shared_dynamic_ctm_network(g, {0: 2500.0}, [3], corrs, dt_s=15)

    cf_def = ContraflowTransitionSpec()
    assert cf_def.clearing_staging_drag == pytest.approx(1.0)
    for cf_spec in (cf_def, ContraflowTransitionSpec(clearing_staging_drag=0.90)):
        tr = TrafficRealismConfig(contraflow_transition=cf_spec)
        r3 = run_strategy_simulation(g, {0: 5000.0}, [3], stream, strategy="S3", corridors=corrs, shared_ctm=sctm, cfg=cfg, traffic_realism=tr)
        r4 = run_strategy_simulation(g, {0: 5000.0}, [3], stream, strategy="S4", corridors=corrs, shared_ctm=sctm, cfg=cfg, traffic_realism=tr)
        assert r4.total_simulated_entrapped_vehicles <= r3.total_simulated_entrapped_vehicles + 1.0e-6


def test_finding3_non_shelter_rail_hub_never_creates_fake_civilian_sink() -> None:
    g = DynamicGraph(
        H=1800,
        n_nodes=5,
        tail=[0, 1, 1, 0, 4],
        head=[1, 2, 3, 4, 2],
        D=[40, 40, 10, 80, 80],
        length_m=[800.0, 800.0, 200.0, 1600.0, 1600.0],
        waitable=[True] * 5,
        reverse_edge=[None] * 5,
        edge_classes=["primary"] * 5,
        edge_names=["Fast1", "FastToShelter", "DeadEndRailHub", "Alt1", "AltToShelter"],
        node_xy=[(0.0, 0.0), (800.0, 0.0), (1600.0, 0.0), (800.0, 200.0), (800.0, -800.0)],
    )
    g.B[1] = [(150, INF_TIME)]
    g.B[0] = [(600, INF_TIME)]
    stream = {
        float(t): {
            e: _make_hazard_state(e, float(t), blocked=((e == 1 and t >= 150) or (e == 0 and t >= 600)))
            for e in range(5)
        }
        for t in range(0, 1801, 150)
    }
    corrs = enumerate_exit_corridors(g, [0], [2], max_corridors=4)
    cfg = RouterConfig(dt_s=15, update_interval_s=150, mobilization_horizon_s=600, occupancy=2.0)
    tr = TrafficRealismConfig(
        multimodal=MultiModalFleetSpec(
            transit_bus=TransitBusSpec(hub_demand_buses={0: 2.0}, pce=2.5, pax_per_bus=40.0, mobilization_horizon_s=600.0),
            rail_shuttle=RailShuttleHubSpec(hub_nodes=(3,), transfer_cap_pax_per_h=3600.0, headway_s=300),
        )
    )
    sctm_no = build_shared_dynamic_ctm_network(g, {0: 1500.0}, [2], corrs, dt_s=15)
    sctm_mm = build_shared_dynamic_ctm_network(g, {0: 1500.0}, [2], corrs, dt_s=15, traffic_realism=tr)
    c_rail = sctm_mm.cells[sctm_mm.edge_to_cell[2]]
    assert c_rail.is_sink is False

    r0 = run_strategy_simulation(g, {0: 3000.0}, [2], stream, strategy="S2", corridors=corrs, shared_ctm=sctm_no, cfg=cfg)
    r1 = run_strategy_simulation(
        g, {0: 3000.0}, [2], stream, strategy="S2", corridors=corrs, shared_ctm=sctm_mm, cfg=cfg,
        monitor_edges=[2], traffic_realism=tr,
    )
    assert r1.total_arrived_vehicles == pytest.approx(r0.total_arrived_vehicles, abs=1.0e-6)
    assert r1.total_simulated_entrapped_vehicles == pytest.approx(r0.total_simulated_entrapped_vehicles, abs=1.0e-6)
    assert sum(row["flow_vph_total"] for row in r1.edge_timeseries[2]) == pytest.approx(0.0, abs=1.0e-6)
    assert r1.multimodal_telemetry is not None
    assert r1.multimodal_telemetry.rail_pax_arrived_at_hubs > 0.0
    assert r1.multimodal_telemetry.rail_mass_conservation_rel_err <= 1.0e-12


def test_finding4_apparatus_drag_deduplicates_per_contracted_cell() -> None:
    g = DynamicGraph(
        H=1800,
        n_nodes=5,
        tail=[0, 1, 2, 3],
        head=[1, 2, 3, 4],
        D=[6] * 4,
        length_m=[100.0] * 4,
        waitable=[True] * 5,
        reverse_edge=[None] * 4,
        edge_classes=["secondary"] * 4,
        edge_names=["Seg"] * 4,
        node_xy=[(i * 100.0, 0.0) for i in range(5)],
    )
    stream = _clear_hazard_stream(g)
    corrs = enumerate_exit_corridors(g, [0], [4], max_corridors=2)
    cfg = RouterConfig(dt_s=15, update_interval_s=300, mobilization_horizon_s=900, occupancy=2.0)
    sctm = build_shared_dynamic_ctm_network(g, {0: 3000.0}, [4], corrs, dt_s=15)
    assert len(sctm.cells[0].edges) == 4

    app1 = EmergencyApparatusSpec(counterflow_active_windows={0: (0.0, 1800.0)})
    app4 = EmergencyApparatusSpec(counterflow_active_windows={e: (0.0, 1800.0) for e in range(4)})
    r1 = run_strategy_simulation(
        g, {0: 6000.0}, [4], stream, strategy="S2", corridors=corrs, shared_ctm=sctm, cfg=cfg,
        monitor_edges=[0], traffic_realism=TrafficRealismConfig(multimodal=MultiModalFleetSpec(emergency_apparatus=app1)),
    )
    r4 = run_strategy_simulation(
        g, {0: 6000.0}, [4], stream, strategy="S2", corridors=corrs, shared_ctm=sctm, cfg=cfg,
        monitor_edges=[0], traffic_realism=TrafficRealismConfig(multimodal=MultiModalFleetSpec(emergency_apparatus=app4)),
    )
    assert r1.multimodal_telemetry is not None and r4.multimodal_telemetry is not None
    assert r4.multimodal_telemetry.apparatus_counterflow_drag_cell_steps == 120
    assert r4.multimodal_telemetry.apparatus_counterflow_drag_cell_steps == r1.multimodal_telemetry.apparatus_counterflow_drag_cell_steps
    f1 = max(row["flow_vph_total"] for row in r1.edge_timeseries[0])
    f4 = max(row["flow_vph_total"] for row in r4.edge_timeseries[0])
    assert f4 == pytest.approx(f1, abs=1.0e-6)
    assert f4 == pytest.approx(1620.0, abs=1.0)


def test_finding5_contraflow_reactivation_resets_clearing_and_ramp() -> None:
    g = DynamicGraph(
        H=3600,
        n_nodes=4,
        tail=[0, 1, 2, 1, 2, 3],
        head=[1, 2, 3, 0, 1, 2],
        D=[40] * 6,
        length_m=[1000.0] * 6,
        waitable=[True] * 4,
        reverse_edge=[3, 4, 5, 0, 1, 2],
        edge_classes=["primary"] * 6,
        edge_names=["Main"] * 6,
        node_xy=[(0.0, 0.0), (1000.0, 0.0), (2000.0, 0.0), (3000.0, 0.0)],
    )
    stream = {
        float(t): {
            e: _make_hazard_state(e, float(t), blocked=(e >= 3 and 1200 <= t <= 2100))
            for e in range(6)
        }
        for t in range(0, 3601, 300)
    }
    corrs = enumerate_exit_corridors(g, [0], [3], max_corridors=2)
    cfg = RouterConfig(dt_s=15, update_interval_s=300, mobilization_horizon_s=3600, occupancy=2.0)
    cf = ContraflowTransitionSpec(
        clearing_delay_s=600.0, ramp_duration_s=600.0, capacity_gain_frac=0.65,
        clearing_staging_drag=0.95, release_ramp_s=300.0,
    )
    r = run_strategy_simulation(
        g, {0: 12000.0}, [3], stream, strategy="S4", corridors=corrs, cfg=cfg,
        monitor_edges=[0], traffic_realism=TrafficRealismConfig(contraflow_transition=cf),
    )
    by_t = {row["t_s"]: row["flow_vph_total"] for row in r.edge_timeseries[0]}
    # After release (t=1200..2100) and reactivation at t=2400, clearing delay runs t=2400..3000 (not 5346 vph!)
    assert by_t[2400.0] == pytest.approx(3078.0, abs=10.0)
    assert by_t[2700.0] == pytest.approx(3078.0, abs=10.0)
    # Then linear ramp rises during t=3000..3600
    assert by_t[3000.0] > by_t[2700.0] + 100.0
    assert by_t[3300.0] > by_t[3000.0] + 500.0


def test_finding6_ramp_profile_autounpack_rail_park_and_ride_and_no_dead_fields() -> None:
    g = _make_corridor_graph(horizon_s=3600, n_main_edges=4, road_class="motorway")
    stream = _clear_hazard_stream(g)
    corrs = enumerate_exit_corridors(g, [0], [4], max_corridors=2)
    cfg = RouterConfig(dt_s=15, update_interval_s=300, mobilization_horizon_s=1800, occupancy=2.0)
    n_bins = g.H // 300
    ramp = CorridorRampProfile(
        upstream_inflow_vph={0: (5000.0,) * n_bins},
        mainline_corridor_paths={0: (0, 1, 2, 3)},
        mid_onramp_inflow_vph={1: (1500.0,) * n_bins},
        mid_offramp_exit_frac={2: (0.25,) * n_bins},
    )
    r_alone = run_strategy_simulation(
        g, {0: 2000.0}, [4], stream, strategy="S2", corridors=corrs, cfg=cfg,
        traffic_realism=TrafficRealismConfig(ramp_profile=ramp),
    )
    r_manual = run_strategy_simulation(
        g, {0: 2000.0}, [4], stream, strategy="S2", corridors=corrs, cfg=cfg,
        background_edge_inflow_vph=ramp.combined_background_inflow_vph(),
        background_corridor_paths=ramp.combined_corridor_paths(),
        traffic_realism=TrafficRealismConfig(ramp_profile=ramp),
    )
    assert r_alone.background_injected_vehicles == pytest.approx(r_manual.background_injected_vehicles, abs=1.0e-6)
    assert r_alone.background_injected_vehicles > 6000.0
    assert r_alone.background_mass_conservation_rel_err <= 1.0e-12

    # Rail shuttle works cleanly without transit_bus via direct park-and-ride at shelter hub
    r_rail = run_strategy_simulation(
        g, {0: 2000.0}, [4], stream, strategy="S2", corridors=corrs, cfg=cfg,
        traffic_realism=TrafficRealismConfig(
            multimodal=MultiModalFleetSpec(rail_shuttle=RailShuttleHubSpec(hub_nodes=(4,), transfer_cap_pax_per_h=3600.0, headway_s=600))
        ),
    )
    assert r_rail.multimodal_telemetry is not None
    assert r_rail.multimodal_telemetry.rail_pax_arrived_at_hubs == pytest.approx(2000.0, abs=1.0e-4)
    assert r_rail.multimodal_telemetry.rail_pax_boarded > 0.0
    assert r_rail.multimodal_telemetry.rail_mass_conservation_rel_err <= 1.0e-12

    # Non-shelter rail hub with transit_bus=None fails loudly rather than silently returning 0.0
    with pytest.raises(ValueError, match="park-and-ride"):
        run_strategy_simulation(
            g, {0: 2000.0}, [4], stream, strategy="S2", corridors=corrs, cfg=cfg,
            traffic_realism=TrafficRealismConfig(
                multimodal=MultiModalFleetSpec(rail_shuttle=RailShuttleHubSpec(hub_nodes=(2,), transfer_cap_pax_per_h=3600.0, headway_s=600))
            ),
        )

    # Dead no-op fields are removed from the API
    with pytest.raises(TypeError):
        TransitBusSpec(hub_demand_buses={0: 1.0}, hub_loading_priority_mult=2.0)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        RailShuttleHubSpec(hub_nodes=(4,), pax_per_feeder_bus=40.0)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        EmergencyApparatusSpec(pce=3.0)  # type: ignore[call-arg]


def test_finding7_fd_monotonicity_and_boundary_validation_reject_nan_and_nonpositive() -> None:
    # Non-monotonic FD config is rejected at construction
    with pytest.raises(ValueError, match="monotonicity"):
        FundamentalDiagramConfig(
            bp_rho_frac=0.55, crit_slowdown_mult=2.2, enable_multilane_hov_cap=True,
            hov_min_lanes=5.0, multilane_hov_max_mult=1.8,
        )
    # NaN / non-positive / out-of-range inputs rejected at construction
    with pytest.raises(ValueError):
        AsymmetricMergeConfig(mainline_priority_mult=float("nan"))
    with pytest.raises(ValueError):
        AsymmetricMergeConfig(ramp_priority_mult=float("inf"))
    with pytest.raises(ValueError):
        TransitBusSpec(hub_demand_buses={0: 10.0}, pce=0.0)
    with pytest.raises(ValueError):
        TransitBusSpec(hub_demand_buses={0: float("nan")})
    with pytest.raises(ValueError):
        RailShuttleHubSpec(hub_nodes=(1,), transfer_cap_pax_per_h=0.0)
    with pytest.raises(ValueError):
        RailShuttleHubSpec(hub_nodes=(1,), headway_s=0)
    with pytest.raises(ValueError):
        EmergencyApparatusSpec(shoulder_speed_factor=float("nan"))
    with pytest.raises(ValueError):
        ContraflowTransitionSpec(clearing_delay_s=float("nan"))
    with pytest.raises(ValueError):
        EdgeLaneOverrideMap(edge_lanes={0: 0.0})
    with pytest.raises(ValueError):
        BiomeRoutingParams(
            shadow_evac_multiplier=float("nan"), default_occupancy=2.0, mobilization_horizon_s=3600,
            use_single_spine_canyon_gate=True, jam_mult_threshold=2.5, collector_min_cap_vps=0.24,
            conservative_portal_margin_s=0, capacity_scale_default=1.0, free_flow_speed_scale_default=1.0,
            blackout_persistence_s=0, contraflow_clearing_delay_s=0.0, contraflow_ramp_duration_s=0.0,
            contraflow_capacity_gain_frac=0.5,
        )

    # Valid FD config has strictly non-increasing speed as density rises
    g = _make_corridor_graph(horizon_s=1800, n_main_edges=2, road_class="motorway")
    stream = _clear_hazard_stream(g)
    corrs = enumerate_exit_corridors(g, [0], [2], max_corridors=2)
    fd_valid = FundamentalDiagramConfig(
        bp_rho_frac=0.55, crit_slowdown_mult=1.25, enable_multilane_hov_cap=True,
        hov_min_lanes=5.0, multilane_hov_max_mult=2.5,
    )
    cfg = RouterConfig(dt_s=15, update_interval_s=300, knot_step_s=15, mobilization_horizon_s=1800, occupancy=1.0)
    n_steps = g.H // cfg.dt_s
    r = run_strategy_simulation(
        g, {0: 1500.0}, [2], stream, strategy="S2", corridors=corrs, cfg=cfg,
        departure_weights_override=[1.0 / n_steps] * n_steps, monitor_edges=[0],
        traffic_realism=TrafficRealismConfig(
            edge_lanes=EdgeLaneOverrideMap(edge_lanes={0: 6.0, 1: 1.0}, n_edges_overridden=2),
            fundamental_diagram=fd_valid,
        ),
    )
    pts = [(x["rho"], x["speed_kmh"]) for x in r.edge_timeseries[0]]
    for (rho_a, v_a), (rho_b, v_b) in zip(pts, pts[1:]):
        if rho_b > rho_a + 1.0e-6:
            assert v_b <= v_a + 1.0e-6, f"Non-monotonic FD speed jump: rho {rho_a}->{rho_b}, v {v_a}->{v_b}"


def test_finding8_default_full_realism_disables_unsourced_hov_cap() -> None:
    lofo_all = json.loads((DATA_EXP15 / "lofo_fundamental_diagram.json").read_text(encoding="utf-8"))
    for fid in ("kincade_2019", "glass_2020", "silverado_2020"):
        det_snap = json.loads((DATA_EXP14 / f"{fid}/detectors_snapped.json").read_text(encoding="utf-8"))
        routine_bg = json.loads((DATA_EXP15 / f"{fid}/routine_background_flow.json").read_text(encoding="utf-8"))
        zone_mob = json.loads((DATA_EXP15 / f"{fid}/zone_mobilization.json").read_text(encoding="utf-8"))
        ov = build_sw2_pems_simulation_inputs(
            fire_id=fid,
            variant="full_realism",
            bundle={"detectors_snapped": det_snap},
            lofo_rec=lofo_all["lofo_by_target_fire"][fid],
            routine_bg=routine_bg,
            zone_mob=zone_mob,
            cfg=RouterConfig(),
        )
        tr_cfg: TrafficRealismConfig = ov["sim_kwargs"]["traffic_realism"]
        assert tr_cfg.fundamental_diagram is None or tr_cfg.fundamental_diagram.enable_multilane_hov_cap is False
        assert tr_cfg.contraflow_transition is not None
        assert tr_cfg.contraflow_transition.clearing_staging_drag == pytest.approx(1.0)


def test_finding9_biome_contamination_bypasses_all_blocked() -> None:
    us = dispatch_biome_profile(BiomeId.US_WUI_CANYON, country_code=CountryCode.US)
    kr = dispatch_biome_profile(BiomeId.KR_MOUNTAIN_PINE, country_code=CountryCode.KR)

    # Bypass 1: Forged KR profile with US_WUI_CANYON biome_id / US protocol / PeMS / Carr 1.1902 / camp_fire_2018
    with pytest.raises(BiomeContaminationError):
        BiomeProfile(
            biome_id=BiomeId.US_WUI_CANYON,
            country_code=CountryCode.KR,
            display_name="Forged1",
            isolation_tag="KR::US_WUI_CANYON",
            routing=us.routing,
            domain=BiomeDomainSpec("US_SHERIFF_GENASYS_ZONES", "Caltrans_PeMS_5min", "chaparral", 25.0, 120.0, 800.0),
            contraflow_spec=us.contraflow_spec,
            canonical_fire_ids=("camp_fire_2018",),
        )

    # Bypass 2: Forged KR_MOUNTAIN_PINE carrying US domain flags & Carr 1.1902
    with pytest.raises(BiomeContaminationError):
        BiomeProfile(
            biome_id=BiomeId.KR_MOUNTAIN_PINE,
            country_code=CountryCode.KR,
            display_name="Forged2",
            isolation_tag="KR::KR_MOUNTAIN_PINE",
            routing=us.routing,
            domain=us.domain,
            contraflow_spec=us.contraflow_spec,
            canonical_fire_ids=("uiseong_yeongdeok_2025",),
        )

    # Bypass 3: Forged KR profile carrying only Carr 1.1902 shadow_evac_multiplier
    with pytest.raises(BiomeContaminationError):
        BiomeProfile(
            biome_id=BiomeId.KR_MOUNTAIN_PINE,
            country_code=CountryCode.KR,
            display_name="ForgedCarr",
            isolation_tag="KR::KR_MOUNTAIN_PINE",
            routing=us.routing,
            domain=kr.domain,
            contraflow_spec=kr.contraflow_spec,
            canonical_fire_ids=("uiseong_yeongdeok_2025",),
        )

    # Bypass 4: Forged KR profile carrying a US canonical fire ID
    with pytest.raises(BiomeContaminationError):
        BiomeProfile(
            biome_id=BiomeId.KR_MOUNTAIN_PINE,
            country_code=CountryCode.KR,
            display_name="ForgedFire",
            isolation_tag="KR::KR_MOUNTAIN_PINE",
            routing=kr.routing,
            domain=kr.domain,
            contraflow_spec=kr.contraflow_spec,
            canonical_fire_ids=("camp_fire_2018",),
        )

    # Bypass 5: Duck-typed fake profile passed directly to AdaptiveDualMapRouter
    g = _make_corridor_graph(horizon_s=3600, n_main_edges=2, road_class="primary")
    corrs = enumerate_exit_corridors(g, [0], [2], max_corridors=2)
    c4 = build_exp18_ablation_arms(g, {0: 300.0}, [2], corridors=corrs)["C4_AMR_Graph"]
    fake_profile = type("FakeProfile", (), {"country_code": CountryCode.KR, "routing": us.routing, "isolation_tag": "KR::FAKE", "contraflow_spec": us.contraflow_spec})()
    with pytest.raises(BiomeContaminationError):
        AdaptiveDualMapRouter(c4, {0: 300.0}, strategy="S4", biome_profile=fake_profile)


def test_finding10_get_sw2_latency_treatment_returns_compiled_bundle() -> None:
    g = _make_corridor_graph(horizon_s=7200, n_main_edges=4, road_class="primary")
    origin_veh = {0: 300.0}
    shelters = [4]
    corrs = enumerate_exit_corridors(g, [0], shelters, max_corridors=2)
    c4 = build_exp18_ablation_arms(g, origin_veh, shelters, corridors=corrs)["C4_AMR_Graph"]
    ts = get_sw2_latency_treatment(
        fire_id="jasper_2024",
        variant="registry_only",
        bundle=c4,
        origin_veh=origin_veh,
        corridors=corrs,
        cfg=RouterConfig(),
    )
    assert ts["biome_id"] == "CA_BOREAL_HIGHWAY"
    assert ts["bundle"] is ts["router"].bundle
    assert ts["bundle"].arm_cfg.use_dual_canyon_gate is False
    assert ts["bundle"].arm_cfg.jam_mult_threshold == pytest.approx(3.0)
    assert ts["bundle"].arm_cfg.collector_min_cap_vps == pytest.approx(0.30)
    assert ts["leave_by_kwargs"] == {"conservative_portal_margin_s": 300}


def test_finding11_data_manifest_clean_paths_and_hashes() -> None:
    import hashlib

    raw_txt = (DATA_SW2 / "data_manifest.json").read_text(encoding="utf-8")
    assert "closure-run" not in raw_txt.lower()
    manifest = json.loads(raw_txt)
    for entry in manifest["inputs"]:
        for key in ("path", "resolved_path"):
            p_val = entry[key]
            assert not Path(p_val).is_absolute(), f"Manifest {key} must not be an absolute local path: {p_val}"
            assert "brain/" not in p_val.lower(), f"Leaked scratch path in {key}: {p_val}"
        rp = entry["resolved_path"]
        if not rp.startswith("external_readonly:"):
            p = ROOT / rp
            assert p.exists(), f"Manifest entry missing on disk: {rp}"
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            assert h == entry["sha256"], f"SHA-256 mismatch on {rp}: manifest={entry['sha256']} actual={h}"
            assert p.stat().st_size == entry["bytes"], f"Byte size mismatch on {rp}"
