"""Unit, invariant, decoupling, and synthetic-graph verification tests for Experiment 10.

Verifies all Gate (G1) invariants and core algorithmic guarantees from
`results_exp10/PROTOCOL_EXP10_DECOUPLED_ROUTER.md`:
  - Strict 3-layer AST decoupling (`src/dynamic_router.py` imports zero Layer 1/2 physics)
  - `EdgeHazardState` `0 <= CIV <= VAN <= ENG <= 1` monotonicity enforcement
  - Adapter interchangeability (`HistoricalOracleAdapter`, `PASS4G4SpottingAdapter`,
    custom `HazardAdapter`, and `WRFSFIREAdapter` schema validation)
  - Route-switch hysteresis (zero flapping under oscillating cost noise; decisive switch
    on real degradation or hard block)
  - Last-exit protection under coarse uncertainty / telemetry blackout (`0` false lockouts,
    maximum survival-margin routing, mandatory `human review` escalation)
  - 2-stage probabilistic emergency-corridor activation gate:
      * Passes on synthetic high-redundancy graph (5 exits) without hurting civilian entrapment
      * Stays OFF on synthetic 2-exit bottleneck (contraflow inbound & thermal-tiering fallback)
      * Automatically releases active reservation when a civilian exit becomes blocked mid-evacuation
  - Hydrodynamic CTM mass conservation (`< 1e-12`) and strict FIFO (`0` violations)
  - Spatial dispersion gain of `(S3)`/`(S4)` over `(S1)`/`(S2)` and deadline-aware rescue (`0` entrapments).
"""
from __future__ import annotations

import ast
import math
import sys
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.data_loader import RealSnapshot, ShelterMeta, VillageMeta
from src.dynamic_router import (
    DynamicEvacuationRouter,
    RouterConfig,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    evaluate_emergency_corridor_gate,
    exact_poisson_binomial_clearance_prob,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
)
from src.fleet import FleetConfig
from src.hazard_interface import (
    EdgeHazardState,
    HazardAdapter,
    HistoricalOracleAdapter,
    PASS4G4SpottingAdapter,
    WRFSFIREAdapter,
    count_monotonicity_violations,
)
from src.model import DynamicGraph, RoundTripTask


# ---------------------------------------------------------------------------
# Synthetic Graph Builders
# ---------------------------------------------------------------------------

def _build_parallel_corridor_graph(
    n_corridors: int,
    *,
    corridor_travel_s: Sequence[int] | None = None,
    corridor_classes: Sequence[str] | None = None,
    corridor_block_s: Mapping[int, int] | None = None,
    H: int = 7200,
    include_reverse: bool = True,
) -> tuple[DynamicGraph, int, list[int], dict[int, list[int]]]:
    """Build a synthetic graph with 1 origin (node 0) connected via `n_corridors`
    strictly edge-disjoint 2-hop corridors to `n_corridors` shelter nodes.

    Returns `(graph, origin_node, shelter_nodes, corr_idx_to_out_edges)`.
    """
    # Node 0: origin
    # For each corridor i in 0..K-1: mid node (1 + 2*i), shelter node (2 + 2*i)
    n_nodes = 1 + 2 * n_corridors
    tail: list[int] = []
    head: list[int] = []
    D: list[int] = []
    length_m: list[float] = []
    edge_names: list[str | None] = []
    edge_classes: list[str | None] = []
    B: list[list[tuple[int, int]]] = []
    node_xy: list[tuple[float, float]] = [(0.0, 0.0)]
    shelters: list[int] = []
    corr_out_edges: dict[int, list[int]] = {}

    for i in range(n_corridors):
        mid = 1 + 2 * i
        sh = 2 + 2 * i
        shelters.append(sh)
        y_off = (i - 0.5 * (n_corridors - 1)) * 1200.0
        node_xy.append((1000.0, y_off))
        node_xy.append((2000.0, y_off))

        t_tot = int(corridor_travel_s[i]) if corridor_travel_s is not None else 200
        d1 = max(1, t_tot // 2)
        d2 = max(1, t_tot - d1)
        cls = corridor_classes[i] if corridor_classes is not None else "primary"
        blk = None if corridor_block_s is None else corridor_block_s.get(i)

        e1 = len(tail)
        tail.append(0); head.append(mid); D.append(d1); length_m.append(1000.0)
        edge_names.append(f"Route_{i}"); edge_classes.append(cls)
        B.append([(blk, H)] if blk is not None else [])

        e2 = len(tail)
        tail.append(mid); head.append(sh); D.append(d2); length_m.append(1000.0)
        edge_names.append(f"Route_{i}"); edge_classes.append(cls)
        B.append([(blk, H)] if blk is not None else [])
        corr_out_edges[i] = [e1, e2]

    rev_edge: list[int | None] = [None] * len(tail)
    if include_reverse:
        n_fwd = len(tail)
        for e in range(n_fwd):
            rv = len(tail)
            tail.append(head[e])
            head.append(tail[e])
            D.append(D[e])
            length_m.append(length_m[e])
            edge_names.append(edge_names[e])
            edge_classes.append(edge_classes[e])
            B.append(list(B[e]))
            rev_edge.append(e)
            rev_edge[e] = rv

    waitable = [False] * n_nodes
    waitable[0] = True
    for s in shelters:
        waitable[s] = True

    A: list[list[tuple[int, int]]] = [[] for _ in range(len(tail))]
    sh_set = set(shelters)
    for e, hv in enumerate(head):
        if hv in sh_set:
            A[e] = [(0, H - 120)]

    g = DynamicGraph(
        H=H,
        n_nodes=n_nodes,
        tail=tail,
        head=head,
        D=D,
        waitable=waitable,
        B=B,
        A=A,
        length_m=length_m,
        reverse_edge=rev_edge,
        node_xy=node_xy,
        edge_names=edge_names,
        edge_classes=edge_classes,
    )
    return g, 0, shelters, corr_out_edges


class _ConstantMapAdapter(HazardAdapter):
    """Minimal custom Layer 2 adapter to verify strict backend interchangeability."""

    adapter_name = "custom_constant_map"

    def __init__(self, state_fn) -> None:
        self._fn = state_fn

    def evaluate_tick(
        self,
        graph: DynamicGraph,
        t_eval_s: float,
        *,
        edge_ids: Sequence[int] | None = None,
    ) -> dict[int, EdgeHazardState]:
        eids = range(graph.n_edges) if edge_ids is None else edge_ids
        return {int(e): self._fn(int(e), float(t_eval_s)) for e in eids}


# ---------------------------------------------------------------------------
# 1. Architecture Decoupling & Layer 2 Contract Tests
# ---------------------------------------------------------------------------

def test_layer3_ast_decoupling_zero_physics_imports() -> None:
    """Layer 3 (`src/dynamic_router.py`) must NEVER import Layer 1/2 physics internals."""
    tree = ast.parse((ROOT / "src" / "dynamic_router.py").read_text(encoding="utf-8"))
    forbidden_modules = {"pass4", "pass4_v3", "pass4_memory", "pass4_memory_v2", "spotting_kernel", "sat_layers", "korean_fuel_physics"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.update(alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.update(node.module.split("."))
    leaked = imported & forbidden_modules
    assert not leaked, f"Layer 3 imported forbidden Layer 1/2 modules: {sorted(leaked)}"


def test_edge_hazard_state_enforces_monotonicity_and_bounds() -> None:
    """EdgeHazardState rejects any CIV <= VAN <= ENG inversion or out-of-range value."""
    good = EdgeHazardState(
        edge_id=0, t_eval_s=0.0,
        p_passable_civ=0.55, p_passable_van=0.80, p_passable_eng=0.95,
        p_spot=0.10, dominant_mechanism="SMOKE_VIS", speed_factor=0.8,
        t_block_est_s=1200.0, telemetry_observed=True,
        requires_human_review=True, avoid_band_civ=True,
    )
    assert count_monotonicity_violations([good]) == 0
    assert not good.is_thermally_passable_for_emergency()

    therm_emg = EdgeHazardState(
        edge_id=1, t_eval_s=0.0,
        p_passable_civ=0.30, p_passable_van=0.65, p_passable_eng=0.88,
        p_spot=0.15, dominant_mechanism="HEAT_RAD", speed_factor=0.0,
        t_block_est_s=0.0, telemetry_observed=True,
        requires_human_review=True, avoid_band_civ=False, q_rad_kw_m2=4.5,
    )
    assert therm_emg.is_thermally_passable_for_emergency()

    with pytest.raises(ValueError, match="Monotonicity violation"):
        EdgeHazardState(
            edge_id=2, t_eval_s=0.0,
            p_passable_civ=0.80, p_passable_van=0.60, p_passable_eng=0.90,
            p_spot=0.0, dominant_mechanism="NONE", speed_factor=1.0,
            t_block_est_s=None, telemetry_observed=True,
            requires_human_review=False, avoid_band_civ=False,
        )

    with pytest.raises(ValueError, match="Monotonicity violation"):
        EdgeHazardState(
            edge_id=3, t_eval_s=0.0,
            p_passable_civ=0.40, p_passable_van=0.85, p_passable_eng=0.70,
            p_spot=0.0, dominant_mechanism="NONE", speed_factor=1.0,
            t_block_est_s=None, telemetry_observed=True,
            requires_human_review=False, avoid_band_civ=False,
        )


def test_wrf_sfire_adapter_stub_schema_and_contract() -> None:
    """WRFSFIREAdapter documents TIGN_G, U10, V10, FGRNHFX and rejects incomplete schemas."""
    spec = WRFSFIREAdapter.schema_spec()
    names = {row["name"] for row in spec}
    assert {"TIGN_G", "U10", "V10", "FGRNHFX"}.issubset(names)

    ok = WRFSFIREAdapter.validate_dataset_schema(["TIGN_G", "U10", "V10", "FGRNHFX", "FXLONG", "FXLAT"])
    assert ok["valid"] is True
    assert ok["missing_required"] == []

    bad = WRFSFIREAdapter.validate_dataset_schema(["TIGN_G", "U10"])
    assert bad["valid"] is False
    assert set(bad["missing_required"]) == {"V10", "FGRNHFX"}

    g, _, _, _ = _build_parallel_corridor_graph(2)
    stub = WRFSFIREAdapter()
    with pytest.raises(NotImplementedError):
        stub.evaluate_tick(g, 0.0)


def test_pass4_g4_spotting_adapter_causality_monotonicity_and_blackout() -> None:
    """PASS4G4SpottingAdapter preserves CIV <= VAN <= ENG, strict causality, and fail-safe blackout."""
    g, _, _, _ = _build_parallel_corridor_graph(3)
    # Include both past and future detections (future at t=5000 must NEVER affect t=600)
    fire_xy = np.array([[800.0, -1000.0], [800.0, -1000.0], [1000.0, 1200.0]], dtype=float)
    fire_t = np.array([0.0, 300.0, 5000.0], dtype=float)
    fire_rad = np.array([375.0, 375.0, 375.0], dtype=float)

    adapter = PASS4G4SpottingAdapter(
        fire_xy, fire_t, fire_radius_m=fire_rad,
        wind_mps=12.0, wind_from_deg=270.0, spatial_cell_m=100.0,
    )
    st = adapter.evaluate_tick(g, 600.0)
    assert len(st) == g.n_edges
    assert count_monotonicity_violations(st) == 0
    assert adapter.sat_stack_code == "M03_0011"
    # Edge near the future-only source at (1000, +1200) must not see the future t=5000 source at t=600
    assert st[4].p_passable_civ > st[0].p_passable_civ

    # Telemetry blackout returns fail-safe unobserved with coarse_uncertainty_only=True & human review
    adapter_bo = PASS4G4SpottingAdapter(
        fire_xy, fire_t, fire_radius_m=fire_rad,
        telemetry_alive_fn=lambda t: False,
    )
    st_bo = adapter_bo.evaluate_tick(g, 600.0)
    assert all((not s.telemetry_observed) and s.requires_human_review and s.coarse_uncertainty_only for s in st_bo.values())
    assert count_monotonicity_violations(st_bo) == 0


# ---------------------------------------------------------------------------
# 2. Route-Switch Hysteresis (No Flapping)
# ---------------------------------------------------------------------------

def test_route_switch_hysteresis_prevents_flapping_but_allows_real_switches() -> None:
    """Alternating +/-5% cost noise must produce 0 route switches; >30% shock or hard block switches."""
    g, orig, shs, c_edges = _build_parallel_corridor_graph(2, corridor_travel_s=[200, 200])
    cfg = RouterConfig(
        n_dispersion_batches=1,  # 1 cohort for clean hysteresis verification
        min_dwell_s=600,
        switch_threshold_frac=0.15,
    )
    router = DynamicEvacuationRouter(g, {orig: 100.0}, shs, strategy="S3", cfg=cfg)
    clear_hz = HistoricalOracleAdapter({}).evaluate_tick(g, 0.0)

    # Initial assignment at t=0
    u0 = router.compute_routing_update(0.0, clear_hz)
    init_route = u0.cohort_routes[(orig, 0)]
    assert init_route in (tuple(c_edges[0]), tuple(c_edges[1]))

    # Oscillate +/-6% live CTM congestion noise across the two corridors every 300 s -> 0 switches!
    total_noise_switches = 0
    for k in range(1, 10):
        t_u = float(k * 300)
        mult = np.ones(g.n_edges, dtype=float)
        if k % 2 == 1:
            for e in c_edges[0]:
                mult[e] = 1.06
            for e in c_edges[1]:
                mult[e] = 0.99
        else:
            for e in c_edges[0]:
                mult[e] = 0.99
            for e in c_edges[1]:
                mult[e] = 1.06
        uk = router.compute_routing_update(t_u, clear_hz, live_ctm_mult=mult)
        total_noise_switches += uk.switches_this_tick
        assert uk.cohort_routes[(orig, 0)] == init_route
    assert total_noise_switches == 0

    # Genuine 3x congestion spike on active corridor after min_dwell_s -> MUST switch!
    mult_big = np.ones(g.n_edges, dtype=float)
    for e in init_route:
        mult_big[e] = 3.0
    u_sw = router.compute_routing_update(3000.0, clear_hz, live_ctm_mult=mult_big)
    assert u_sw.switches_this_tick == 1
    new_route = u_sw.cohort_routes[(orig, 0)]
    assert new_route != init_route

    # Hard block on `new_route` only 100 s later (< min_dwell_s = 600 s) -> MUST bypass hysteresis immediately!
    hz_blk = dict(clear_hz)
    for e in new_route:
        hz_blk[e] = EdgeHazardState(
            edge_id=e, t_eval_s=3100.0,
            p_passable_civ=0.0, p_passable_van=0.0, p_passable_eng=0.0,
            p_spot=0.0, dominant_mechanism="FIRE_ARRIVAL_ORACLE",
            speed_factor=0.0, t_block_est_s=3100.0, telemetry_observed=True,
            requires_human_review=False, avoid_band_civ=False,
            hard_fire_overlap=True, coarse_uncertainty_only=False,
        )
    u_blk = router.compute_routing_update(3100.0, hz_blk)
    assert u_blk.switches_this_tick == 1
    assert u_blk.cohort_routes[(orig, 0)] == init_route


# ---------------------------------------------------------------------------
# 3. Last-Exit Protection Under Coarse Uncertainty (Gate G1)
# ---------------------------------------------------------------------------

def test_last_exit_protection_never_locks_out_under_coarse_uncertainty() -> None:
    """When all exits are coarse-uncertain/unobserved, pick max survival margin + human review."""
    g, orig, shs, c_edges = _build_parallel_corridor_graph(2, corridor_travel_s=[180, 220])
    cfg = RouterConfig(n_dispersion_batches=1)
    router = DynamicEvacuationRouter(g, {orig: 200.0}, shs, strategy="S3", cfg=cfg)

    # Both corridors have p_civ < 0.50 from coarse 2 km satellite footprint,
    # but Corridor 1 has higher survival margin (0.44 vs 0.18).
    hz_coarse: dict[int, EdgeHazardState] = {}
    for e in range(g.n_edges):
        in_c1 = e in c_edges[1]
        p_c = 0.44 if in_c1 else 0.18
        hz_coarse[e] = EdgeHazardState(
            edge_id=e, t_eval_s=300.0,
            p_passable_civ=p_c, p_passable_van=max(p_c, 0.60), p_passable_eng=max(p_c, 0.80),
            p_spot=0.30, dominant_mechanism="SPOTTING", speed_factor=0.5,
            t_block_est_s=300.0, telemetry_observed=True,
            requires_human_review=True, avoid_band_civ=False,
            hard_fire_overlap=False, coarse_uncertainty_only=True,
        )

    rep = router.compute_routing_update(300.0, hz_coarse)
    assert rep.false_last_exit_lockouts == 0
    assert rep.last_exit_protection_count == 1
    assert rep.requires_human_review is True
    # Must select Corridor 1 (higher survival margin 0.44 > 0.18) even though Corridor 0 is shorter!
    assert rep.cohort_routes[(orig, 0)] == tuple(c_edges[1])

    # Also verify total telemetry blackout (`telemetry_observed=False`) never produces a lockout
    hz_blackout = {
        e: EdgeHazardState(
            edge_id=e, t_eval_s=600.0,
            p_passable_civ=0.25, p_passable_van=0.25, p_passable_eng=0.25,
            p_spot=0.0, dominant_mechanism="TELEMETRY_GAP", speed_factor=0.0,
            t_block_est_s=None, telemetry_observed=False,
            requires_human_review=True, avoid_band_civ=False,
            hard_fire_overlap=False, coarse_uncertainty_only=True,
        )
        for e in range(g.n_edges)
    }
    rep_bo = router.compute_routing_update(600.0, hz_blackout)
    assert rep_bo.false_last_exit_lockouts == 0
    assert rep_bo.last_exit_protection_count == 1
    assert rep_bo.requires_human_review is True
    assert len(rep_bo.cohort_routes[(orig, 0)]) > 0


# ---------------------------------------------------------------------------
# 4. 2-Stage Probabilistic Emergency-Corridor Gate & Automatic Release Rule
# ---------------------------------------------------------------------------

def test_exact_poisson_binomial_clearance_prob_analytical() -> None:
    """Verify exact Poisson-binomial DP against closed-form analytical binomial probabilities."""
    # 4 identical corridors, cap=500 each, p=0.90, demand=1000 -> need >= 2 surviving
    # P(Bin(4, 0.9) >= 2) = 1 - P(0) - P(1) = 1 - 0.1^4 - 4*0.9*0.1^3 = 1 - 0.0001 - 0.0036 = 0.9963
    pr = exact_poisson_binomial_clearance_prob([500, 500, 500, 500], [0.90] * 4, 1000.0)
    assert abs(pr - 0.9963) < 1.0e-9

    # Insufficient total capacity -> exact 0.0
    assert exact_poisson_binomial_clearance_prob([400, 400], [1.0, 1.0], 900.0) == 0.0
    # Zero demand -> exact 1.0
    assert exact_poisson_binomial_clearance_prob([100], [0.1], 0.0) == 1.0


def test_two_stage_gate_passes_on_high_redundancy_and_stays_off_on_bottleneck() -> None:
    """Stage B passes on 5-exit redundant graph, stays OFF on 2-exit bottleneck, and auto-releases."""
    # (A) Synthetic 5-exit high-redundancy graph: each primary corridor has Q=0.90 veh/s
    # Over 1800 s -> Cap=1620 veh/corridor; remaining demand = 2500 veh -> 4 exits easily clear >= 0.90!
    g5, orig5, sh5, c_edges5 = _build_parallel_corridor_graph(5, corridor_classes=["primary"] * 5)
    corrs5 = enumerate_exit_corridors(g5, [orig5], sh5, max_corridors=10)
    assert len(corrs5) == 5

    hz5 = HistoricalOracleAdapter({}).evaluate_tick(g5, 0.0)
    dec5 = evaluate_emergency_corridor_gate(
        g5, corrs5, hz5, [orig5], sh5,
        remaining_demand_veh=2500.0, t_eval_s=0.0, rem_evac_interval_s=1800.0,
        gate_threshold=0.90,
    )
    assert dec5.gate_passed is True
    assert dec5.reserved_corridor_id is not None
    assert dec5.remaining_civ_clearance_prob >= 0.90
    assert dec5.viable_civ_corridors_count == 5

    # (B) Synthetic 2-exit bottleneck: each tertiary corridor has Q=0.34 veh/s
    # Over 1800 s -> Cap=612 veh/corridor; demand=900 veh needs BOTH exits -> gate MUST stay OFF!
    g2, orig2, sh2, c_edges2 = _build_parallel_corridor_graph(2, corridor_classes=["tertiary", "tertiary"])
    corrs2 = enumerate_exit_corridors(g2, [orig2], sh2, max_corridors=10)
    assert len(corrs2) == 2

    # Make Corridor 0 thermally blocked for CIV (>2.5 kW/m^2) yet passable for VAN/ENG at t=0?
    # First test both corridors open (tight bottleneck):
    hz2_open = HistoricalOracleAdapter({}).evaluate_tick(g2, 0.0)
    dec2 = evaluate_emergency_corridor_gate(
        g2, corrs2, hz2_open, [orig2], sh2,
        remaining_demand_veh=900.0, t_eval_s=0.0, rem_evac_interval_s=1800.0,
        gate_threshold=0.90,
    )
    assert dec2.gate_passed is False
    assert dec2.reserved_corridor_id is None
    assert len(dec2.reserved_edges) == 0
    # Contraflow inbound lanes MUST still be identified for emergency fallback priority
    assert len(dec2.contraflow_inbound_edges) > 0

    # Also test thermal-tiering fallback when Corridor 1 is >2.5 kW/m^2 (CIV blocked) yet VAN/ENG passable
    hz2_therm = dict(hz2_open)
    for e in c_edges2[1]:
        hz2_therm[e] = EdgeHazardState(
            edge_id=e, t_eval_s=300.0,
            p_passable_civ=0.30, p_passable_van=0.65, p_passable_eng=0.85,
            p_spot=0.10, dominant_mechanism="HEAT_RAD", speed_factor=0.0,
            t_block_est_s=600.0, telemetry_observed=True,
            requires_human_review=True, avoid_band_civ=False, q_rad_kw_m2=4.8,
        )
    dec2_t = evaluate_emergency_corridor_gate(
        g2, corrs2, hz2_therm, [orig2], sh2,
        remaining_demand_veh=500.0, t_eval_s=300.0, rem_evac_interval_s=1800.0,
        gate_threshold=0.90,
    )
    assert dec2_t.gate_passed is False
    assert set(c_edges2[1]).issubset(dec2_t.thermal_emergency_only_edges)

    # (C) Automatic Release Rule mid-evacuation on 3-exit graph:
    # Each corridor clears 612 veh (tertiary, 1800 s). Demand = 1000 veh.
    # At t=0: all 3 open -> reserving 1 leaves 2 exits (1224 >= 1000, p=1.0 >= 0.90) -> PASSES!
    # At t=600: fire blocks one civilian exit -> only 1 civilian exit left (612 < 1000) -> AUTO-RELEASES!
    g3, orig3, sh3, c_edges3 = _build_parallel_corridor_graph(3, corridor_classes=["tertiary"] * 3)
    corrs3 = enumerate_exit_corridors(g3, [orig3], sh3, max_corridors=10)
    assert len(corrs3) == 3
    hz3_t0 = HistoricalOracleAdapter({}).evaluate_tick(g3, 0.0)
    dec3_0 = evaluate_emergency_corridor_gate(
        g3, corrs3, hz3_t0, [orig3], sh3,
        remaining_demand_veh=1000.0, t_eval_s=0.0, rem_evac_interval_s=1800.0,
        gate_threshold=0.90,
    )
    assert dec3_0.gate_passed is True
    res_id = dec3_0.reserved_corridor_id
    assert res_id is not None

    # Pick one NON-reserved civilian corridor and block it mid-evacuation at t=600
    other_c = next(c for c in corrs3 if c.corridor_id != res_id)
    hz3_t600 = dict(hz3_t0)
    for e in other_c.edges:
        hz3_t600[e] = EdgeHazardState(
            edge_id=e, t_eval_s=600.0,
            p_passable_civ=0.0, p_passable_van=0.0, p_passable_eng=0.0,
            p_spot=0.0, dominant_mechanism="FIRE_ARRIVAL_ORACLE", speed_factor=0.0,
            t_block_est_s=600.0, telemetry_observed=True,
            requires_human_review=False, avoid_band_civ=False,
            hard_fire_overlap=True, coarse_uncertainty_only=False,
        )
    dec3_600 = evaluate_emergency_corridor_gate(
        g3, corrs3, hz3_t600, [orig3], sh3,
        remaining_demand_veh=1000.0, t_eval_s=600.0, rem_evac_interval_s=1800.0,
        gate_threshold=0.90,
        prev_reserved_corridor_id=res_id,
        prev_viable_corridor_ids=frozenset(c.corridor_id for c in corrs3),
    )
    assert dec3_600.gate_passed is False
    assert dec3_600.released_previous_reservation is True
    assert dec3_600.release_reason == "civilian_exit_blocked_mid_evacuation"
    assert dec3_600.reserved_corridor_id is None


# ---------------------------------------------------------------------------
# 5. End-to-End CTM Invariants, Routing Gain, Gate Safety & Adapter Swap
# ---------------------------------------------------------------------------

def test_synthetic_end_to_end_s1_to_s4_invariants_dispersion_and_gate_safety() -> None:
    """Verify (G1) mass/FIFO/monotonicity, (G3) S3/S4 gain over S1/S2, and S4 gate safety."""
    # 5-corridor graph:
    # Corridor 0 is shortest (150 s) -> S1 piles 100% onto C0; fire arrives on C0 at t=1500 s!
    # Corridor 1 is 2nd shortest (170 s) -> fire arrives on C1 at t=1800 s (S2 spills onto C1!).
    # Corridors 2, 3, 4 are safe (210, 220, 230 s) -> S3/S4 disperse across safe exits!
    g, orig, shs, _ = _build_parallel_corridor_graph(
        5,
        corridor_travel_s=[150, 170, 210, 220, 230],
        corridor_classes=["primary", "primary", "primary", "primary", "primary"],
        corridor_block_s={0: 1500, 1: 1800},
        H=5400,
    )
    cfg = RouterConfig(
        update_interval_s=300,
        dt_s=15,
        knot_step_s=300,
        mobilization_horizon_s=2400,
        occupancy=2.0,
        evac_clearance_horizon_s=3600,
    )
    origin_pop = {orig: 4000.0}  # 2,000 vehicles
    corrs = enumerate_exit_corridors(g, [orig], shs, max_corridors=10)
    assert len(corrs) == 5
    sctm = build_shared_dynamic_ctm_network(g, {orig: 2000.0}, shs, corrs, dt_s=cfg.dt_s)

    oracle = HistoricalOracleAdapter.from_dynamic_graph(g)
    ticks = list(range(0, g.H + 1, cfg.update_interval_s))
    stream = oracle.evaluate_stream(g, ticks)

    results = {}
    for s in ("S1", "S2", "S3", "S4"):
        r = run_strategy_simulation(
            g, origin_pop, shs, stream,
            strategy=s, adapter_name=oracle.adapter_name,
            corridors=corrs, shared_ctm=sctm, cfg=cfg,
        )
        results[s] = r
        # Gate (G1) hard invariants
        assert r.max_mass_conservation_rel_err < 1.0e-12
        assert r.fifo_violations_civ == 0
        assert r.fifo_violations_van == 0
        assert r.monotonicity_violations == 0
        assert r.false_last_exit_lockouts == 0

    # Exact injected-demand parity across all 4 strategies (no hidden demand drops)
    inj_vals = [results[s].total_injected_vehicles for s in ("S1", "S2", "S3", "S4")]
    assert max(inj_vals) - min(inj_vals) <= 1.0e-6

    # S3 & S4 must beat S1 and S2 on simulated peak queue and entrapment/exposure!
    assert results["S3"].peak_network_queue_vehicles < results["S1"].peak_network_queue_vehicles
    assert results["S3"].total_simulated_entrapped_vehicles < results["S1"].total_simulated_entrapped_vehicles
    assert results["S3"].hazard_exposure_veh_s < results["S2"].hazard_exposure_veh_s
    assert results["S3"].corridor_entropy_bits > results["S1"].corridor_entropy_bits

    # On this high-redundancy graph (3 safe primary corridors, 2000 veh), S4's gate triggers
    # AND must NOT increase simulated civilian entrapment vs S3!
    assert results["S4"].gate_pass_ticks > 0
    assert results["S4"].min_clearance_prob_when_reserved is not None
    assert results["S4"].min_clearance_prob_when_reserved >= 0.90
    assert results["S4"].total_simulated_entrapped_vehicles <= results["S3"].total_simulated_entrapped_vehicles + 1.0e-6


def test_adapter_interchangeability_and_deadline_aware_rescue() -> None:
    """Router runs identically across Oracle, PASS4G4Spotting, and custom adapters + safe VAN rescue."""
    g, orig, shs, _ = _build_parallel_corridor_graph(
        3,
        corridor_travel_s=[180, 210, 240],
        corridor_classes=["secondary", "secondary", "secondary"],
        corridor_block_s={0: 2100},
        H=5400,
    )
    cfg = RouterConfig(update_interval_s=300, mobilization_horizon_s=1800, occupancy=2.0)
    origin_pop = {orig: 1200.0}
    ticks = list(range(0, g.H + 1, cfg.update_interval_s))

    # 3 distinct Layer 2 backends plugged into the EXACT same Layer 3 simulation API
    adapters: list[HazardAdapter] = [
        HistoricalOracleAdapter.from_dynamic_graph(g),
        PASS4G4SpottingAdapter(
            fire_xy=np.array([[900.0, -1200.0]], dtype=float),
            fire_t_s=np.array([0.0], dtype=float),
            wind_mps=8.0,
            wind_from_deg=270.0,
            spatial_cell_m=150.0,
        ),
        _ConstantMapAdapter(
            lambda e, t: EdgeHazardState(
                edge_id=e, t_eval_s=t,
                p_passable_civ=0.92, p_passable_van=0.96, p_passable_eng=0.99,
                p_spot=0.02, dominant_mechanism="NONE", speed_factor=1.0,
                t_block_est_s=None, telemetry_observed=True,
                requires_human_review=False, avoid_band_civ=False,
            )
        ),
    ]

    last_res = None
    last_stream = None
    for ad in adapters:
        stream = ad.evaluate_stream(g, ticks)
        res = run_strategy_simulation(
            g, origin_pop, shs, stream, strategy="S4", adapter_name=ad.adapter_name, cfg=cfg
        )
        assert res.max_mass_conservation_rel_err < 1.0e-12
        assert res.fifo_violations_civ == 0
        assert res.fifo_violations_van == 0
        assert res.monotonicity_violations == 0
        assert res.false_last_exit_lockouts == 0
        last_res = res
        last_stream = stream

    # Verify deadline-aware multi-trip assisted rescue on synthetic snapshot
    assert last_res is not None and last_stream is not None
    vm = {
        orig: VillageMeta(
            node=orig, place_id="P0", name="Origin_0", area="Test",
            demand_residents=24, pop_total=1200.0, residents65=220.0,
            vulnerable=True, lonlat=(0.0, 0.0), xy=(0.0, 0.0), fire_arrival_s=3000,
        )
    }
    sm = {
        s: ShelterMeta(
            node=s, shelter_id=f"S{s}", name=f"Shelter_{s}", capacity=100,
            lonlat=(0.0, 0.0), xy=g.node_xy[s], fire_arrival_s=None,
        )
        for s in shs
    }
    snap = RealSnapshot(
        event="synthetic_test", snapshot_id="syn0", issue_label="t=0",
        data_source="synthetic", graph=g,
        task=RoundTripTask(depot=shs[1], villages=[orig], tau_load=600, depot_ready_t=0, shelters=shs),
        staging_depots=[shs[1]], staging_names={shs[1]: "Staging"},
        village_meta=vm, shelter_meta=sm, fire_head_xy=None,
        human_review_required=False, human_review_reason="test",
    )
    g_van = build_van_passable_graph(g, last_stream, allow_thermal_van_corridors=True)
    rescue = solve_deadline_aware_rescue(
        snap, g_van, last_res.d_td_van,
        fleet_cfg=FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0),
        vulnerability_by_node={orig: {"elderly_65_plus": 220.0, "disability_pop": 140.0, "zero_vehicle_households": 35.0}},
    )
    assert rescue.van_entrapments == 0
    assert rescue.residents_transported == 24
    assert rescue.trips_completed == 3
    assert rescue.elderly_65_plus_covered == 220.0
    assert rescue.disability_pop_covered == 140.0
    assert rescue.zero_veh_hh_covered == 35.0


def test_coarse_2km_goes_footprint_triggers_last_exit_protection_zero_lockouts() -> None:
    """Coarse 2 km geostationary pixel without sub-km confirmation must NEVER lock out last exit."""
    g, orig, shs, _ = _build_parallel_corridor_graph(2, corridor_travel_s=[180, 220])
    # Single coarse 2 km GOES-16 pixel (r = 1000 m) centered near origin covering BOTH exits
    adapter = PASS4G4SpottingAdapter(
        fire_xy=np.array([[200.0, 0.0]], dtype=float),
        fire_t_s=np.array([0.0], dtype=float),
        fire_radius_m=np.array([1000.0], dtype=float),
        wind_mps=10.0,
        wind_from_deg=270.0,
        spatial_cell_m=100.0,
    )
    hz = adapter.evaluate_tick(g, 300.0)
    assert count_monotonicity_violations(hz) == 0
    # Blocked edges under coarse 2 km pixel without sub-km confirmation must be tagged coarse_uncertainty_only
    blk_edges = [s for s in hz.values() if s.p_passable_civ < 0.50]
    assert len(blk_edges) > 0
    assert all(s.coarse_uncertainty_only for s in blk_edges)

    router = DynamicEvacuationRouter(g, {orig: 150.0}, shs, strategy="S3", cfg=RouterConfig(n_dispersion_batches=1))
    rep = router.compute_routing_update(300.0, hz)
    assert rep.false_last_exit_lockouts == 0
    assert rep.last_exit_protection_count == 1
    assert rep.requires_human_review is True
    assert len(rep.cohort_routes[(orig, 0)]) > 0


def test_camp_fire_pilot_summary_and_frozen_files_integrity() -> None:
    """Verify saved Camp Fire 2018 pilot JSON gates & zero edits to frozen paths vs d6c7041."""
    import json
    import subprocess

    proc = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--name-only", "d6c7041"],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode == 0:
        changed = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
        frozen = (
            "src/pass4.py",
            "src/pass4_memory.py",
            "src/pass4_v3.py",
            "src/ctm_traffic.py",
        )
        for fp in frozen:
            assert fp not in changed, f"Frozen file modified vs d6c7041: {fp}"
        assert not any(c.startswith("data_cache/") or c.startswith("results/") for c in changed)

    summ_path = ROOT / "results_exp10" / "camp_fire_2018" / "summary.json"
    if summ_path.exists():
        d = json.loads(summ_path.read_text(encoding="utf-8"))
        assert d["schema_version"] == "exp10.phase1.v1"
        assert d["verification_gates"]["G1_invariants"]["pass"] is True
        assert d["verification_gates"]["G1_invariants"]["fifo_violations_total"] == 0
        assert d["verification_gates"]["G1_invariants"]["max_mass_conservation_rel_err"] < 1.0e-12
        assert d["verification_gates"]["G1_invariants"]["monotonicity_violations_total"] == 0
        assert d["verification_gates"]["G1_invariants"]["false_last_exit_lockouts_total"] == 0
        assert d["verification_gates"]["G1_invariants"]["max_injected_demand_diff_across_strategies"] == 0.0
        assert d["verification_gates"]["G2_runtime_1core"]["pass"] is True
        assert d["verification_gates"]["G2_runtime_1core"]["max_full_graph_routing_update_s"] <= 10.0
        assert d["verification_gates"]["G3_routing_gain"]["pass"] is True


