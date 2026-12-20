"""Experiment 15 Verification Suite: LOFO Wildfire FD Calibration, Routine Background Flow,
Staggered Zone-Order Empirical Hindcast, and Tighter-Capacity Counterfactual Stress Audit.

Avoids `from tests.*` imports so plain `pytest` works regardless of external editable packages.
"""
from __future__ import annotations

import ast
import datetime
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

from scripts.prepare_exp15_inputs import (  # noqa: E402
    CA_FIRES,
    HCM_MOTORWAY_Q_CAP_VPH_LANE,
    build_origin_departure_weights_from_kernel,
)
from src.dynamic_router import (  # noqa: E402
    ExitCorridor,
    RouterConfig,
    build_shared_dynamic_ctm_network,
    run_strategy_simulation,
)
from src.exp9_common import sha256_file  # noqa: E402
from src.hazard_interface import EdgeHazardState  # noqa: E402
from src.model import DynamicGraph  # noqa: E402

DATA_EXP14 = ROOT / "data_exp14"
DATA_EXP15 = ROOT / "data_exp15"
RESULTS_EXP15 = ROOT / "results_exp15"


def _build_two_corridor_freeway_graph(H: int = 7200) -> tuple[DynamicGraph, dict[float, dict[int, EdgeHazardState]]]:
    """Synthetic 2-origin, 2-corridor network (freeway mainline + arterial bypass) for unit tests.

    Nodes:
      0: upstream freeway entry (background through-traffic enters on edge 0: 0 -> 1)
      1: Origin A (on freeway junction)
      2: Origin B (arterial town)
      3: Mid-freeway detector node (edge 1: 1 -> 3, edge 2: 3 -> 5)
      4: Mid-arterial node (edge 3: 1 -> 4, edge 4: 2 -> 4, edge 5: 4 -> 5)
      5: Shelter / downstream freeway exit
    """
    fwd_tail = [0, 1, 3, 1, 2, 4]
    fwd_head = [1, 3, 5, 4, 4, 5]
    tail = fwd_tail + fwd_head
    head = fwd_head + fwd_tail
    E = len(tail)  # 12
    rev = [i + 6 for i in range(6)] + [i for i in range(6)]
    classes = [
        "motorway", "motorway", "motorway", "primary", "primary", "primary",
        "motorway", "motorway", "motorway", "primary", "primary", "primary",
    ]
    D = [30, 30, 30, 45, 45, 45] * 2
    lengths = [850.0, 850.0, 850.0, 900.0, 900.0, 900.0] * 2
    # Fire blocks arterial edge 5 (4 -> 5) at t = 4200 s
    B = [[(4200, H)] if i in (5, 11) else [] for i in range(E)]
    g = DynamicGraph(
        H=H,
        n_nodes=6,
        tail=tail,
        head=head,
        D=D,
        waitable=[True] * 6,
        forbidden=set(),
        B=B,
        W=[[(0, H)] for _ in range(6)],
        VBlock=[[] for _ in range(6)],
        A=[[(0, H - 120)] if h == 5 else [] for h in head],
        AN={5: [(0, H - 120)]},
        length_m=lengths,
        reverse_edge=rev,
        corridor_of_edge=[0] * E,
        edge_classes=classes,
        node_xy=[(0.0, 0.0), (850.0, 0.0), (850.0, 900.0), (1700.0, 0.0), (1700.0, 900.0), (2550.0, 0.0)],
    )
    stream: dict[float, dict[int, EdgeHazardState]] = {}
    for t in range(0, H + 1, 300):
        st_map: dict[int, EdgeHazardState] = {}
        for e in range(E):
            is_art_blk = e in (5, 11) and t >= 4200
            p_c = 0.05 if is_art_blk else 0.99
            p_v = 0.70 if is_art_blk else 0.99
            p_e = 0.85 if is_art_blk else 0.99
            tb = 4200.0 if e in (5, 11) else None
            st_map[e] = EdgeHazardState(
                edge_id=e,
                t_eval_s=float(t),
                p_passable_civ=p_c,
                p_passable_van=p_v,
                p_passable_eng=p_e,
                p_spot=0.0,
                dominant_mechanism="thermal" if is_art_blk else "none",
                speed_factor=0.6 if is_art_blk else 1.0,
                t_block_est_s=tb,
                telemetry_observed=True,
                requires_human_review=False,
                avoid_band_civ=False,
                speed_factor_van=0.9 if is_art_blk else 1.0,
                coarse_uncertainty_only=False,
                hard_fire_overlap=is_art_blk,
            )
        stream[float(t)] = st_map
    return g, stream


def test_default_backward_compatibility_bit_exact() -> None:
    """RouterConfig defaults and unconfigured simulation calls remain 100% bit-exact with Exp 13/14."""
    cfg_def = RouterConfig()
    assert cfg_def.lag_safety_buffer_s == 0.0
    assert cfg_def.survival_margin_discount == 0.0
    assert cfg_def.gate_hold_horizon_s == 0.0
    assert cfg_def.strict_in_network_demand is None
    assert cfg_def.mobilization_horizon_s == 3600
    assert cfg_def.occupancy == 1.8
    assert cfg_def.n_dispersion_batches == 6
    assert cfg_def.gate_prob_threshold == 0.90

    g, stream = _build_two_corridor_freeway_graph()
    origin_pop = {1: 5400.0, 2: 3600.0}
    cfg = RouterConfig(lag_safety_buffer_s=1800.0, gate_hold_horizon_s=300.0)
    corrs = [
        ExitCorridor(0, "Freeway_C0", (1, 2), (7, 8), 1, 5, 1700.0, 60, 1.65),
        ExitCorridor(1, "Arterial_C1", (3, 5), (9, 11), 1, 5, 1800.0, 90, 0.90),
    ]
    sctm_a = build_shared_dynamic_ctm_network(g, {1: 3000.0, 2: 2000.0}, [5], corrs, extra_monitor_edges=[1, 2])
    sctm_b = build_shared_dynamic_ctm_network(
        g, {1: 3000.0, 2: 2000.0}, [5], corrs, extra_monitor_edges=[1, 2], background_corridor_paths=None
    )
    assert len(sctm_a.cells) == len(sctm_b.cells)

    for strat in ("S1", "S2", "S3", "S4"):
        r_a = run_strategy_simulation(
            g, origin_pop, [5], stream, strategy=strat, corridors=corrs, shared_ctm=sctm_a, cfg=cfg, monitor_edges=[1, 2]
        )
        r_b = run_strategy_simulation(
            g, origin_pop, [5], stream, strategy=strat, corridors=corrs, shared_ctm=sctm_b, cfg=cfg, monitor_edges=[1, 2],
            capacity_scale=1.0,
            free_flow_speed_scale=1.0,
            per_origin_departure_weights=None,
            background_edge_inflow_vph=None,
            background_corridor_paths=None,
        )
        assert r_a.total_arrived_vehicles == r_b.total_arrived_vehicles
        assert r_a.total_simulated_entrapped_vehicles == r_b.total_simulated_entrapped_vehicles
        assert r_a.peak_network_queue_vehicles == r_b.peak_network_queue_vehicles
        assert r_a.max_mass_conservation_rel_err == r_b.max_mass_conservation_rel_err
        assert r_a.max_mass_conservation_rel_err < 1.0e-12
        assert r_a.edge_timeseries == r_b.edge_timeseries
        assert r_a.d_td_civ.profiles == r_b.d_td_civ.profiles
        assert r_a.d_td_van.profiles == r_b.d_td_van.profiles


def test_optin_wildfire_fd_per_origin_waves_and_background_invariants() -> None:
    """Simultaneous capacity_scale, free_flow_speed_scale, per_origin waves, and background inflow
    preserve mass conservation < 1e-12 (evacuee, background, combined), 0 FIFO, and exact demand conservation."""
    g, stream = _build_two_corridor_freeway_graph()
    origin_pop = {1: 7200.0, 2: 5400.0}
    cfg = RouterConfig(lag_safety_buffer_s=1800.0, gate_hold_horizon_s=300.0)
    corrs = [
        ExitCorridor(0, "Freeway_C0", (1, 2), (7, 8), 1, 5, 1700.0, 60, 1.65),
        ExitCorridor(1, "Arterial_C1", (3, 5), (9, 11), 1, 5, 1800.0, 90, 0.90),
    ]
    bg_paths = {0: [0, 1, 2]}
    n_bins = g.H // cfg.knot_step_s
    bg_inflow = {0: [1800.0] * n_bins}  # 1,800 vph steady background along freeway 0 -> 1 -> 3 -> 5

    n_steps = g.H // cfg.dt_s
    carr_k = json.loads((DATA_EXP15 / "carr_2018_departure_kernel.json").read_text(encoding="utf-8"))
    per_orig_w = {
        1: build_origin_departure_weights_from_kernel(n_steps, cfg.dt_s, 0.0, carr_k),
        2: build_origin_departure_weights_from_kernel(n_steps, cfg.dt_s, 2700.0, carr_k),
    }

    sctm_bg = build_shared_dynamic_ctm_network(
        g, {1: 4000.0, 2: 3000.0}, [5], corrs,
        extra_monitor_edges=[1, 2], background_corridor_paths=bg_paths,
    )

    # Compare baseline capacity (1.0) vs tighter wildfire capacity (0.65) + background + waves
    r_s1_base = run_strategy_simulation(
        g, origin_pop, [5], stream, strategy="S1", corridors=corrs, shared_ctm=sctm_bg, cfg=cfg,
        monitor_edges=[1, 2], capacity_scale=1.0,
    )
    r_s1_tight = run_strategy_simulation(
        g, origin_pop, [5], stream, strategy="S1", corridors=corrs, shared_ctm=sctm_bg, cfg=cfg,
        monitor_edges=[1, 2], capacity_scale=0.65,
    )
    assert r_s1_tight.peak_network_queue_vehicles >= r_s1_base.peak_network_queue_vehicles
    assert r_s1_tight.max_mass_conservation_rel_err < 1.0e-12
    assert r_s1_tight.fifo_violations_civ == 0 and r_s1_tight.fifo_violations_van == 0

    for strat in ("S1", "S2", "S3", "S4"):
        r = run_strategy_simulation(
            g, origin_pop, [5], stream, strategy=strat, corridors=corrs, shared_ctm=sctm_bg, cfg=cfg,
            monitor_edges=[1, 2],
            capacity_scale=0.72,
            free_flow_speed_scale=0.985,
            per_origin_departure_weights=per_orig_w,
            background_edge_inflow_vph=bg_inflow,
            background_corridor_paths=bg_paths,
        )
        assert r.total_demand_vehicles == r_s1_base.total_demand_vehicles
        assert r.max_mass_conservation_rel_err < 1.0e-12
        assert r.background_mass_conservation_rel_err < 1.0e-12
        assert r.background_injected_vehicles > 3000.0  # ~1800 vph * 2 h = 3600 veh
        assert r.background_arrived_vehicles > 2500.0
        assert r.fifo_violations_civ == 0
        assert r.fifo_violations_van == 0
        assert r.monotonicity_violations == 0
        assert r.false_last_exit_lockouts == 0
        # Detector edge 1 should observe combined evacuee + background flow
        assert any(pt["flow_vph_total"] > 1000.0 for pt in r.edge_timeseries[1])


def test_lofo_strict_non_leakage_and_manifest_integrity() -> None:
    """Verify strict LOFO non-leakage, zero eval-day leakage in routine flows, 64/64 path coverage,
    Carr departure kernel normalization, and SHA-256 manifest verification."""
    lofo = json.loads((DATA_EXP15 / "lofo_fundamental_diagram.json").read_text(encoding="utf-8"))
    raw_fds = {
        fid: json.loads((DATA_EXP14 / fid / "pems_parsed.json").read_text(encoding="utf-8"))["fundamental_diagram"]
        for fid in CA_FIRES
    }

    for target in CA_FIRES:
        rec = lofo["lofo_by_target_fire"][target]
        assert rec["zero_target_evac_data_leakage"] is True
        assert target not in rec["train_fires"]
        assert set(rec["train_fires"]) == set(CA_FIRES) - {target}
        others = rec["train_fires"]
        exp_cap = float(np.mean([raw_fds[g]["evacuation"]["q_p99_vph_lane"] / HCM_MOTORWAY_Q_CAP_VPH_LANE for g in others]))
        exp_spd = float(
            np.mean([
                raw_fds[g]["evacuation"]["free_flow_v_k_lt_10_kmh"] / raw_fds[g]["routine"]["free_flow_v_k_lt_10_kmh"]
                for g in others
            ])
        )
        assert math.isclose(rec["cap_scale_lofo"], exp_cap, abs_tol=1.0e-5)
        assert math.isclose(rec["speed_scale_lofo"], exp_spd, abs_tol=1.0e-5)

    total_visited = 0
    carr_k = json.loads((DATA_EXP15 / "carr_2018_departure_kernel.json").read_text(encoding="utf-8"))
    for t_ord in (0, 3600, 9000, 16440, 27000, 34200, 36000):
        w = build_origin_departure_weights_from_kernel(2880, 15, float(t_ord), carr_k)
        assert len(w) == 2880
        assert np.all(np.isfinite(w)) and np.all(w >= 0.0)
        assert math.isclose(float(w.sum()), 1.0, abs_tol=1.0e-12)

    for fid in CA_FIRES:
        pems = json.loads((DATA_EXP14 / fid / "pems_parsed.json").read_text(encoding="utf-8"))
        bg = json.loads((DATA_EXP15 / fid / "routine_background_flow.json").read_text(encoding="utf-8"))
        zm = json.loads((DATA_EXP15 / fid / "zone_mobilization.json").read_text(encoding="utf-8"))
        ev_date = bg["eval_date_local"]
        ev_dow = datetime.date.fromisoformat(ev_date).weekday()
        r_days = bg["routine_days_used"]
        assert len(r_days) >= 2
        assert all(d < ev_date for d in r_days)
        assert all(datetime.date.fromisoformat(d).weekday() == ev_dow for d in r_days)
        assert set(r_days).isdisjoint(set(pems["all_evac_days"]))
        dn, ds = bg["directions"]["N"], bg["directions"]["S"]
        assert set(dn["mainline_corridor_edge_indices"]).isdisjoint(set(ds["mainline_corridor_edge_indices"]))
        total_visited += int(dn["n_stations_visited"]) + int(ds["n_stations_visited"])
        assert zm["zero_pems_peak_fitting"] is True
        assert zm["n_origins_assigned"] > 0

    assert total_visited == 64

    manifest = json.loads((DATA_EXP15 / "exp15_manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["exp15_artifacts"]) == 8
    for rel_p, meta in manifest["exp15_artifacts"].items():
        p = ROOT / rel_p
        assert p.exists()
        assert sha256_file(p) == meta["sha256"]


def test_layer3_ast_decoupling_and_frozen_paths() -> None:
    """Verify zero Layer 1/2 wildfire-physics AST imports in Layer 3 and zero frozen-path diffs."""
    forbidden_tokens = (
        "pass4",
        "spotting_kernel",
        "korean_fuel_physics",
        "fire_ensemble",
        "satellite_uncertainty",
        "sat_layers",
    )
    for rel_mod in ("src/dynamic_router.py", "src/corridor_lift_router.py"):
        tree = ast.parse((ROOT / rel_mod).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    for tok in forbidden_tokens:
                        assert tok not in alias.name, f"Forbidden Layer 1/2 import {alias.name} in {rel_mod}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                for tok in forbidden_tokens:
                    assert tok not in node.module, f"Forbidden Layer 1/2 import {node.module} in {rel_mod}"

    if (ROOT / ".git").exists():
        frozen_2ae = [
            "src/pass4.py",
            "src/pass4_memory.py",
            "src/pass4_v3.py",
            "src/ctm_traffic.py",
            "src/hazard_interface.py",
            "data_cache",
            "results",
            "results_exp10",
        ]
        diff_2ae = subprocess.check_output(["git", "diff", "--name-only", "2ae1507", "--", *frozen_2ae], cwd=ROOT, text=True).strip()
        assert diff_2ae == "", f"Frozen paths modified vs 2ae1507: {diff_2ae}"
        diff_ab8 = subprocess.check_output(
            ["git", "diff", "--name-only", "ab8c840", "--", "results_exp13", "results_exp14"], cwd=ROOT, text=True
        ).strip()
        assert diff_ab8 == "", f"Frozen Exp 13/14 results modified vs ab8c840: {diff_ab8}"


def test_exp15_gates_g1_g2_g3_g4_and_report_hygiene() -> None:
    """Verify all committed Experiment 15 artifacts pass Gates G1-G4 and report wording/em-dash rules."""
    sum_p = RESULTS_EXP15 / "all_exp15_summary.json"
    if not sum_p.exists():
        pytest.skip("Experiment 15 Phase B summary not generated yet")

    summary = json.loads(sum_p.read_text(encoding="utf-8"))
    gates = summary["gates"]
    assert gates["G1_invariants"]["pass"] is True
    assert gates["G1_invariants"]["max_mass_conservation_rel_err"] < 1.0e-12
    assert gates["G1_invariants"]["max_background_mass_conservation_rel_err"] < 1.0e-12
    assert gates["G1_invariants"]["fifo_violations_total"] == 0
    assert gates["G1_invariants"]["monotonicity_violations_total"] == 0
    assert gates["G1_invariants"]["false_last_exit_lockouts_total"] == 0
    assert gates["G1_invariants"]["van_entrapments_total"] == 0
    assert gates["G1_invariants"]["milp_edge_certified_passed"] == gates["G1_invariants"]["milp_edge_certified_total"]

    assert gates["G2_1core_latency"]["pass"] is True
    assert gates["G2_1core_latency"]["max_s4_update_s"] <= 10.0
    assert gates["G2_1core_latency"]["max_glift_reverse_s"] <= 1.0

    assert gates["G3_safety_and_milp_dominance"]["pass"] is True
    assert gates["G3_safety_and_milp_dominance"]["lag_shift_S4_le_S3_passed"] == gates["G3_safety_and_milp_dominance"]["lag_shift_S4_le_S3_total"]
    assert gates["G3_safety_and_milp_dominance"]["milp_S4_ge_S3_passed"] == gates["G3_safety_and_milp_dominance"]["milp_S4_ge_S3_total"]
    assert gates["G3_safety_and_milp_dominance"]["milp_ge_greedy_F4_passed"] == gates["G3_safety_and_milp_dominance"]["milp_ge_greedy_F4_total"]

    assert gates["G4_unfiltered_64_station_reporting"]["pass"] is True
    assert gates["all_gates_pass"] is True

    for fid in CA_FIRES:
        fsum = json.loads((RESULTS_EXP15 / fid / "summary.json").read_text(encoding="utf-8"))
        for stage in ("A0_baseline", "A1_lofo_wildfire_fd", "A2_lofo_fd_plus_routine_bg", "A3_full_physical_hindcast"):
            for strat in ("S1", "S2"):
                ev = fsum["track1_ablation_ladder"][stage][strat]
                assert ev["max_mass_conservation_rel_err"] < 1.0e-12
                assert ev["background_mass_conservation_rel_err"] < 1.0e-12
                assert ev["fifo_violations_civ"] == 0 and ev["fifo_violations_van"] == 0

    report_p = RESULTS_EXP15 / "EXP15_WILDFIRE_FD_AND_STAGED_HINDCAST_REPORT.md"
    if report_p.exists():
        txt = report_p.read_text(encoding="utf-8")
        assert "\u2014" not in txt, "Em dash found in Exp 15 report"
        assert "cut off" not in txt.lower(), "Forbidden phrase 'cut off' found in Exp 15 report"
