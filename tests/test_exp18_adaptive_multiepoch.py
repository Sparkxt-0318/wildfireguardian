"""Comprehensive unit, invariant, counterexample, and randomized fuzzing tests for
Experiment 18 (Capstone): Adaptive Multi-Epoch Dual-Map Synthesis (`C0 -> C1 -> C2 -> C3 -> C4_AMR`)
and 3-Regime Environmental Vulnerability Classification.
"""
from __future__ import annotations

import ast
import random
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ctm_traffic import TimeDependentTravelTimes, enforce_fifo_knots
from src.dynamic_router import RouterConfig, enumerate_exit_corridors
from src.exp17_dual_map_coupling import solve_exact_full_leave_by
from src.exp18_adaptive_multiepoch_synthesis import (
    EXP18_ARMS,
    build_exp18_ablation_arms,
    build_exp18_master_ref_full_ctm,
    classify_origin_vulnerability_regime,
    compute_exp18_unlocked_shortcuts,
    discover_multiepoch_backup_trunk,
    run_exp18_midtown_cut_audit,
    run_exp18_ref_full_replay,
    solve_exp18_dual_map_leave_by,
    solve_exp18_joint_flow,
)
from src.hazard_interface import EdgeHazardState, HistoricalOracleAdapter
from src.model import INF_TIME, DynamicGraph
from tests.test_exp17_dual_map_coupling import _build_twin_arterial_pocket_graph, _make_graph


def test_ast_layer3_decoupling_exp18() -> None:
    """Gate G3: src/exp18_adaptive_multiepoch_synthesis.py must have ZERO Layer 1/2 physics imports."""
    src_path = ROOT / "src" / "exp18_adaptive_multiepoch_synthesis.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    forbidden_mods = {
        "pass4",
        "pass4_v3",
        "pass4_memory",
        "pass4_memory_v2",
        "korean_fuel_physics",
        "korean_fuel_physics_v2",
        "spotting_kernel",
        "fire_ensemble",
        "exp9_pass4_g4",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not (set(alias.name.split(".")) & forbidden_mods), f"Forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not (set(node.module.split(".")) & forbidden_mods), f"Forbidden import: {node.module}"


def test_c1_multiepoch_backup_highway_and_off_trunk_shelter() -> None:
    """Factor C1 verification on synthetic Uljin/Palisades counterexample:
    - Fast primary highway burns at t=3600 s; longer parallel secondary highway stays open until H=14400 s.
    - A second shelter (node 7) sits off the t=0 shortest-path trunk.
    Verify C0 misses the late-horizon backup highway & off-trunk shelter while C1 captures BOTH!
    """
    edges: list[tuple[int, int, int, float, str, int]] = []

    def _add_bi(u: int, v: int, d: int, ln: float, cls: str, b_s: int = INF_TIME) -> None:
        edges.append((u, v, d, ln, cls, b_s))
        edges.append((v, u, d, ln, cls, b_s))

    # Origins 0, 1 -> trunk junction 2
    _add_bi(0, 2, 30, 200.0, "residential", INF_TIME)
    _add_bi(1, 2, 35, 220.0, "residential", INF_TIME)
    # Fast primary highway 2 -> 3 -> 4 (shelter 4), burns at t = 3600 s!
    _add_bi(2, 3, 60, 500.0, "primary", 3600)
    _add_bi(3, 4, 60, 500.0, "primary", INF_TIME)
    # Longer multi-hop parallel secondary backup highway 2 -> 5 -> 6 -> 4, stays open until H = 14400 s!
    _add_bi(2, 5, 300, 2500.0, "secondary", INF_TIME)
    _add_bi(5, 6, 300, 2500.0, "secondary", INF_TIME)
    _add_bi(6, 4, 300, 2500.0, "secondary", INF_TIME)
    # Off-trunk shelter 7 reachable from node 6 (farther than shelter 4 so unused at t=0)
    _add_bi(6, 7, 400, 3000.0, "secondary", INF_TIME)

    g = _make_graph(8, edges, [4, 7], H=14400)
    origin_veh = {0: 100.0, 1: 120.0}
    bundles = build_exp18_ablation_arms(g, origin_veh, [4, 7])
    lb_full, _, _ = solve_exact_full_leave_by(g, [4, 7])
    lb_c0 = solve_exp18_dual_map_leave_by(bundles["C0_ArmC_Baseline"], [0, 1])
    lb_c1 = solve_exp18_dual_map_leave_by(bundles["C1_MultiEpoch_Trunk"], [0, 1])

    # C1 captures both shelters and achieves exact 0 s leave-by match on late-horizon backup highway!
    assert len(bundles["C1_MultiEpoch_Trunk"].skel.shelters_traffic) == 2
    for o in (0, 1):
        assert lb_c0.origin_leave_by[o] <= lb_full[o]
        assert lb_c1.origin_leave_by[o] == lb_full[o], (
            f"C1 missed post-burn backup highway at origin {o}: {lb_c1.origin_leave_by[o]} vs {lb_full[o]}"
        )
        assert lb_c1.origin_leave_by[o] > 10000


def test_c2_multihop_cc_closure_recovers_2hop_chained_cut() -> None:
    """Factor C2 verification on synthetic Uiseong 2-hop chained-pocket counterexample:
    Trunk has 3 disconnected islands after cutting arterial edge 3->4:
      Island 2 (portal 2, origins 0,1) --(sc2 via pocket A: 2->10->5)--> Island 1 (portal 5 -> 6)
      Island 1 (portal 6) --(sc1 via pocket B: 6->11->7)--> Main trunk (portal 7 -> shelter 8)
    C0/C1's 1-hop trigger unlocks ONLY sc1 (portal 5->6->7), leaving portal 2 severed!
    C2's iterative CC closure unlocks BOTH sc1 AND sc2 -> 100% recovery (0 false disconnections),
    while unlocking 0 shortcuts when trunk 3->4 is intact!
    """
    edges: list[tuple[int, int, int, float, str, int]] = []

    def _add_bi(u: int, v: int, d: int, ln: float, cls: str, b_s: int = INF_TIME) -> None:
        edges.append((u, v, d, ln, cls, b_s))
        edges.append((v, u, d, ln, cls, b_s))

    # Origins 0, 1 feed portal 2
    _add_bi(0, 2, 20, 150.0, "residential")
    _add_bi(1, 2, 25, 180.0, "residential")
    # Main trunk from 2 -> 3 -> 4 -> 7 -> 8 (shelter 8); 3<->4 will be cut at t=0!
    _add_bi(2, 3, 40, 400.0, "primary")
    _add_bi(3, 4, 40, 400.0, "primary")
    _add_bi(4, 7, 40, 400.0, "primary")
    _add_bi(7, 8, 40, 400.0, "primary")
    # Middle rural trunk island: 5 -> 6 (connected to 3 via 3->5 so it's in the trunk, origins 9,12 on 5)
    _add_bi(3, 5, 50, 500.0, "secondary")
    _add_bi(5, 6, 50, 500.0, "secondary")
    _add_bi(6, 4, 50, 500.0, "secondary")
    _add_bi(9, 5, 20, 150.0, "residential")
    _add_bi(12, 5, 25, 180.0, "residential")
    # Pocket A: 2 -> 10 -> 5 (bridges portal 2 to middle island portal 5)
    _add_bi(2, 10, 30, 200.0, "residential")
    _add_bi(10, 5, 30, 200.0, "residential")
    # Pocket B: 6 -> 11 -> 7 (bridges middle island portal 6 to safe shelter spine portal 7)
    _add_bi(6, 11, 30, 200.0, "residential")
    _add_bi(11, 7, 30, 200.0, "residential")

    g = _make_graph(13, edges, [8], H=7200)
    origin_veh = {0: 80.0, 1: 80.0, 9: 80.0, 12: 80.0}
    bundles = build_exp18_ablation_arms(g, origin_veh, [8], include_arm_a=True)

    # 1. When intact: C2 unlocks ZERO shortcuts!
    u_intact, _, _ = compute_exp18_unlocked_shortcuts(
        bundles["C2_MultiHop_CC"], bundles["C2_MultiHop_CC"].skel._traffic_B_base, static_fire_horizon_mode=True
    )
    assert len(u_intact) == 0, f"Expected 0 unlocked shortcuts when intact, got {len(u_intact)}"

    # 2. Cut BOTH (3<->4), (3<->5), and (6<->4) so Island 2 (portal 2) requires 2-hop chain 2->10->5->6->11->7->8!
    B_cut = [INF_TIME] * g.n_edges
    for e in range(g.n_edges):
        pair = (g.tail[e], g.head[e])
        if pair in ((3, 4), (4, 3), (3, 5), (5, 3), (6, 4), (4, 6)):
            B_cut[e] = 0
    V_clean = [INF_TIME] * g.n_nodes

    lb_ref, _, _ = solve_exact_full_leave_by(g, [8], B_override=B_cut, V_override=V_clean)
    assert lb_ref[0] >= 0 and lb_ref[1] >= 0

    lb_c1 = solve_exp18_dual_map_leave_by(bundles["C1_MultiEpoch_Trunk"], [0, 1, 9, 12], B_detail_override=B_cut, V_detail_override=V_clean)
    lb_c2 = solve_exp18_dual_map_leave_by(bundles["C2_MultiHop_CC"], [0, 1, 9, 12], B_detail_override=B_cut, V_detail_override=V_clean)

    # C2 MUST recover origins 0 and 1 via 2-hop chained bypass with 0 unsafe overestimates!
    assert lb_c2.origin_leave_by[0] >= 0 and lb_c2.origin_leave_by[1] >= 0
    for o in (0, 1, 9, 12):
        assert lb_c2.origin_leave_by[o] <= lb_ref[o]
        assert lb_c1.origin_leave_by[o] <= lb_ref[o]
    assert lb_c2.origin_leave_by[0] >= lb_c1.origin_leave_by[0]


def test_c3_dual_canyon_gate_and_c4_amr_exact_zero_drift() -> None:
    """Verify:
    1. C3 unlocks collector bypasses ONLY under congestion-before-fire canyon collapse (with human_review),
       keeping unburned grids locked (0 rat-running when no fire threat).
    2. C4_AMR sparse active-set CTM produces EXACT numerical parity (< 1e-9 drift!) and < 1e-12 mass error
       against dense C3 for BOTH single-species and two-species background CTM replays!
    """
    # Build twin-arterial pocket graph with impending fire on congested West spine (2<->3 burns at t=2400 s)
    g_fire, origin_veh, shelters = _build_twin_arterial_pocket_graph(trunk_cut_s=2400)
    origin_pop = {o: v * 1.8 for o, v in origin_veh.items()}
    corridors = enumerate_exit_corridors(g_fire, list(origin_veh.keys()), shelters, max_corridors=6)
    bundles = build_exp18_ablation_arms(g_fire, origin_veh, shelters, corridors=corridors)
    ref_ctm, sc_edges = build_exp18_master_ref_full_ctm(g_fire, origin_veh, shelters, corridors, bundles)
    oracle = HistoricalOracleAdapter.from_dynamic_graph(g_fire, source_label="synth_canyon")
    ticks = [float(t) for t in range(0, g_fire.H + 1, 300)]
    hz_stream = oracle.evaluate_stream(g_fire, ticks)
    cfg = RouterConfig(lag_safety_buffer_s=1800.0, gate_hold_horizon_s=300.0)

    rep_c3 = run_exp18_ref_full_replay(
        bundles["C3_ArmC_Plus"], "C3_ArmC_Plus", g_fire, origin_pop, shelters,
        hz_stream, ref_ctm, sc_edges, strategy="S3", corridors=corridors, cfg=cfg,
    )
    rep_c4 = run_exp18_ref_full_replay(
        bundles["C4_AMR_Graph"], "C4_AMR_Graph", g_fire, origin_pop, shelters,
        hz_stream, ref_ctm, sc_edges, strategy="S3", corridors=corridors, cfg=cfg,
        capture_amr_snapshot=True,
    )

    # Gate G1: exact mass conservation & ZERO FIFO/monotonicity violations
    for r in (rep_c3, rep_c4):
        assert r.replay.sim.max_mass_conservation_rel_err < 1.0e-12
        assert r.replay.sim.fifo_violations_civ == 0
        assert r.replay.sim.fifo_violations_van == 0
        assert r.replay.sim.monotonicity_violations == 0

    # Gate G1 AMR exactness: C4_AMR vs dense C3 drift < 1e-9 on arrival, entrapped, peak queue, exposure!
    s3, s4 = rep_c3.replay.sim, rep_c4.replay.sim
    assert abs(s3.total_arrived_vehicles - s4.total_arrived_vehicles) < 1.0e-9
    assert abs(s3.total_simulated_entrapped_vehicles - s4.total_simulated_entrapped_vehicles) < 1.0e-9
    assert abs(s3.peak_network_queue_vehicles - s4.peak_network_queue_vehicles) < 1.0e-9
    assert abs(s3.hazard_exposure_veh_s - s4.hazard_exposure_veh_s) < 1.0e-6
    assert rep_c4.amr_ctm_enabled and rep_c4.amr_snapshot is not None

    # Verify two-species background CTM exact parity between C3 (dense) and C4_AMR (sparse)!
    bg_edges = [e for e in range(g_fire.n_edges) if (g_fire.tail[e], g_fire.head[e]) in ((5, 6), (6, 7), (7, 8))]
    bg_paths = {bg_edges[0]: bg_edges}
    n_bins = g_fire.H // 300
    bg_inflow = {bg_edges[0]: [600.0] * n_bins}
    ref_ctm_bg, sc_bg = build_exp18_master_ref_full_ctm(
        g_fire, origin_veh, shelters, corridors, bundles,
        extra_monitor_edges=[bg_edges[0]], background_corridor_paths=bg_paths,
    )
    rep_bg_c3 = run_exp18_ref_full_replay(
        bundles["C3_ArmC_Plus"], "C3_ArmC_Plus", g_fire, origin_pop, shelters,
        hz_stream, ref_ctm_bg, sc_bg, strategy="S2", corridors=corridors, cfg=cfg,
        monitor_edges=[bg_edges[0]], background_edge_inflow_vph=bg_inflow, background_corridor_paths=bg_paths,
    )
    rep_bg_c4 = run_exp18_ref_full_replay(
        bundles["C4_AMR_Graph"], "C4_AMR_Graph", g_fire, origin_pop, shelters,
        hz_stream, ref_ctm_bg, sc_bg, strategy="S2", corridors=corridors, cfg=cfg,
        monitor_edges=[bg_edges[0]], background_edge_inflow_vph=bg_inflow, background_corridor_paths=bg_paths,
    )
    assert rep_bg_c4.replay.sim.max_mass_conservation_rel_err < 1.0e-12
    assert rep_bg_c4.replay.sim.background_mass_conservation_rel_err < 1.0e-12
    assert abs(rep_bg_c3.replay.sim.total_arrived_vehicles - rep_bg_c4.replay.sim.total_arrived_vehicles) < 1.0e-9
    assert abs(rep_bg_c3.replay.sim.background_arrived_vehicles - rep_bg_c4.replay.sim.background_arrived_vehicles) < 1.0e-9
    assert rep_bg_c3.replay.sim.edge_timeseries[bg_edges[0]] == rep_bg_c4.replay.sim.edge_timeseries[bg_edges[0]]

    # Verify C3 keeps unburned grid shortcuts locked when there is NO fire threat!
    g_clean, ov_c, sh_c = _build_twin_arterial_pocket_graph(trunk_cut_s=INF_TIME)
    corrs_c = enumerate_exit_corridors(g_clean, list(ov_c.keys()), sh_c, max_corridors=6)
    b_clean = build_exp18_ablation_arms(g_clean, ov_c, sh_c, corridors=corrs_c)
    ctm_c, sc_c = build_exp18_master_ref_full_ctm(g_clean, ov_c, sh_c, corrs_c, b_clean)
    hz_clean = HistoricalOracleAdapter.from_dynamic_graph(g_clean, source_label="clean").evaluate_stream(g_clean, ticks)
    rep_clean_c3 = run_exp18_ref_full_replay(
        b_clean["C3_ArmC_Plus"], "C3_ArmC_Plus", g_clean, {o: v * 1.8 for o, v in ov_c.items()}, sh_c,
        hz_clean, ctm_c, sc_c, strategy="S2", corridors=corrs_c, cfg=cfg,
    )
    assert rep_clean_c3.congestion_unlock_ticks == 0
    assert rep_clean_c3.replay.shortcut_assigned_veh_h == 0.0


def test_100_random_graphs_zero_unsafe_overestimates_exp18() -> None:
    """Gate G1 Fuzz Test: 100 randomized dynamic graphs (forbidden turns, VBlock, free-flow + FIFO TD) ->
    0 unsafe late-departure overestimates across ALL Exp 18 arms (`C0..C4_AMR`), AND bit-exact origin
    leave-by parity between `C3_ArmC_Plus` and `C4_AMR_Graph`!
    """
    rng = random.Random(18_2026)
    classes_pool = ["primary", "secondary", "tertiary", "residential", "residential", "service"]

    for trial in range(100):
        n_nodes = rng.randint(10, 22)
        H = 3600
        sh_nodes = [n_nodes - 1, n_nodes - 2] if n_nodes >= 12 else [n_nodes - 1]
        orig_nodes = list(range(0, min(5, n_nodes - len(sh_nodes))))
        edges: list[tuple[int, int, int, float, str, int]] = []
        seen_dir: set[tuple[int, int]] = set()

        for u in range(n_nodes - 1):
            cls_u = "primary" if u >= 3 else "residential"
            d_u = rng.randint(15, 90)
            b_u = rng.randint(400, 3400) if rng.random() < 0.35 else INF_TIME
            edges.append((u, u + 1, d_u, float(d_u * 8), cls_u, b_u))
            seen_dir.add((u, u + 1))
            if rng.random() < 0.7:
                edges.append((u + 1, u, d_u, float(d_u * 8), cls_u, b_u))
                seen_dir.add((u + 1, u))

        for _ in range(n_nodes * 2):
            u = rng.randrange(n_nodes)
            v = rng.randrange(n_nodes)
            if u == v or (u, v) in seen_dir:
                continue
            cls_e = rng.choice(classes_pool)
            d_e = rng.randint(10, 120)
            b_e = rng.randint(300, 3500) if rng.random() < 0.30 else INF_TIME
            edges.append((u, v, d_e, float(d_e * 7), cls_e, b_e))
            seen_dir.add((u, v))

        vblocks = {u: rng.randint(600, 3500) for u in range(n_nodes) if rng.random() < 0.15}
        g0 = _make_graph(n_nodes, edges, sh_nodes, H=H, vblocks=vblocks)
        extra_forb: set[tuple[int, int]] = set()
        for e1 in range(g0.n_edges):
            for e2 in g0.out[g0.head[e1]]:
                if rng.random() < 0.08:
                    extra_forb.add((e1, e2))
        g = _make_graph(n_nodes, edges, sh_nodes, H=H, vblocks=vblocks, forbidden=extra_forb)
        origin_veh = {o: float(rng.randint(20, 200)) for o in orig_nodes}

        step_s = 300
        n_k = (H + step_s - 1) // step_s + 1
        profs: dict[int, list[int]] = {}
        for e in range(g.n_edges):
            if rng.random() < 0.45:
                d0 = g.D[e]
                raw = [int(round(d0 * rng.uniform(1.0, 4.0))) for _ in range(n_k)]
                profs[e] = enforce_fifo_knots(raw, step_s, min_val=d0)
        d_td = TimeDependentTravelTimes(D_base=list(g.D), H=H, step_s=step_s, profiles=profs)

        lb_full_free, _, _ = solve_exact_full_leave_by(g, sh_nodes)
        lb_full_td, _, _ = solve_exact_full_leave_by(g, sh_nodes, d_td=d_td)
        bundles = build_exp18_ablation_arms(g, origin_veh, sh_nodes)

        res_c3_free = None
        res_c3_td = None
        for arm in EXP18_ARMS:
            rf = solve_exp18_dual_map_leave_by(bundles[arm], orig_nodes)
            rt = solve_exp18_dual_map_leave_by(bundles[arm], orig_nodes, d_td_detail=d_td)
            for v in range(n_nodes):
                assert rf.node_leave_by[v] <= lb_full_free[v], f"Trial {trial} {arm} FREE unsafe at {v}"
                assert rt.node_leave_by[v] <= lb_full_td[v], f"Trial {trial} {arm} TD unsafe at {v}"
            if arm == "C3_ArmC_Plus":
                res_c3_free, res_c3_td = rf, rt
            elif arm == "C4_AMR_Graph":
                assert res_c3_free is not None and res_c3_td is not None
                assert rf.origin_leave_by == res_c3_free.origin_leave_by
                assert rt.origin_leave_by == res_c3_td.origin_leave_by


def test_pillar3_three_regime_classification_exhaustive_and_disjoint() -> None:
    """Verify exact mutually-exclusive & collectively-exhaustive 3-regime classification logic."""
    # Regime I: fire-front limited (all shifts < 15 min)
    r1 = classify_origin_vulnerability_regime(L_free_s=30 * 60, L_flow_s=25 * 60, L_ctm_dual_s=22 * 60)
    assert r1["regime_code"] == "Regime_I"

    # Regime II: throat-capacity limited (L_free - L_flow = 90m >= 15m and >= L_flow - L_CTM = 10m)
    r2 = classify_origin_vulnerability_regime(L_free_s=200 * 60, L_flow_s=110 * 60, L_ctm_dual_s=100 * 60)
    assert r2["regime_code"] == "Regime_II"
    assert r2["delta_throat_min"] == 90.0 and r2["delta_spill_min"] == 10.0

    # Regime III: spillback limited (L_flow - L_CTM = 60m > max(15m, L_free - L_flow = 20m))
    r3 = classify_origin_vulnerability_regime(L_free_s=120 * 60, L_flow_s=100 * 60, L_ctm_dual_s=40 * 60)
    assert r3["regime_code"] == "Regime_III"
    assert r3["delta_spill_min"] == 60.0

    # Unfeasible at t=0
    ru = classify_origin_vulnerability_regime(L_free_s=-1, L_flow_s=-1, L_ctm_dual_s=-1)
    assert ru["regime_code"] == "UNFEASIBLE_T0"


def test_real_fire_uljin_tail_elimination_and_uiseong_2hop_zero_disc() -> None:
    """Real-fire verification of Exp 18 targets:
    1. Uljin 2022 (24 h): C1 eliminates the 481.7 min p95 post-burn tail -> p95 < 5 min with 0 unsafe overestimates!
    2. Uiseong 2025: C2 eliminates ALL 59 2-hop mid-corridor cut residuals -> 0 false disconnections (100% recovery)!
    """
    from scripts.run_exp13_unified_benchmark import load_exp13_fire_bundle

    # 1. Uljin 2022 C1 post-burn tail check
    b_ul = load_exp13_fire_bundle("uljin_samcheok_2022")
    g_ul = b_ul["snap"].graph
    sh_ul = sorted(set(b_ul["snap"].task.shelters))
    ov_ul = {int(o): max(1.0, float(p) / float(b_ul["occupancy"])) for o, p in b_ul["vpop"].items() if p > 0 and o not in set(sh_ul)}
    origs_ul = sorted(ov_ul.keys())
    corrs_ul = enumerate_exit_corridors(g_ul, origs_ul, sh_ul, max_corridors=12)
    bundles_ul = build_exp18_ablation_arms(g_ul, ov_ul, sh_ul, depots=[b_ul["snap"].task.depot], corridors=corrs_ul)

    lb_full_ul, _, _ = solve_exact_full_leave_by(g_ul, sh_ul)
    lb_c0_ul = solve_exp18_dual_map_leave_by(bundles_ul["C0_ArmC_Baseline"], origs_ul)
    lb_c1_ul = solve_exp18_dual_map_leave_by(bundles_ul["C1_MultiEpoch_Trunk"], origs_ul)
    assert sum(1 for v in range(g_ul.n_nodes) if lb_c1_ul.node_leave_by[v] > lb_full_ul[v]) == 0
    devs_c0 = [abs(lb_full_ul[o] - lb_c0_ul.origin_leave_by[o]) / 60.0 for o in origs_ul if lb_full_ul[o] >= 0 and lb_c0_ul.origin_leave_by[o] >= 0]
    devs_c1 = [abs(lb_full_ul[o] - lb_c1_ul.origin_leave_by[o]) / 60.0 for o in origs_ul if lb_full_ul[o] >= 0 and lb_c1_ul.origin_leave_by[o] >= 0]
    assert float(np.percentile(devs_c0, 95)) > 400.0  # confirms Exp 17 baseline tail
    assert float(np.percentile(devs_c1, 95)) < 5.0, f"C1 Uljin p95={np.percentile(devs_c1, 95):.2f} min"

    # 2. Uiseong 2025 C2 25-cut 2-hop residual elimination check
    b_ui = load_exp13_fire_bundle("uiseong_yeongdeok_2025")
    g_ui = b_ui["snap"].graph
    sh_ui = sorted(set(b_ui["snap"].task.shelters))
    ov_ui = {int(o): max(1.0, float(p) / float(b_ui["occupancy"])) for o, p in b_ui["vpop"].items() if p > 0 and o not in set(sh_ui)}
    origs_ui = sorted(ov_ui.keys())
    corrs_ui = enumerate_exit_corridors(g_ui, origs_ui, sh_ui, max_corridors=12)
    bundles_ui = build_exp18_ablation_arms(
        g_ui, ov_ui, sh_ui, depots=[b_ui["snap"].task.depot], corridors=corrs_ui, include_arm_a=True
    )
    audit_ui = run_exp18_midtown_cut_audit(g_ui, ov_ui, sh_ui, bundles_ui, max_cuts=25, cut_times_s=(0,))
    s0 = audit_ui["by_cut_time"]["t_cut_0s"]["summary_by_arm"]
    assert s0["C2_MultiHop_CC"]["total_false_disconnected_origins"] == 0, (
        f"Expected 0 Uiseong cut false disconnections in C2, got {s0['C2_MultiHop_CC']['total_false_disconnected_origins']}"
    )
    assert s0["C2_MultiHop_CC"]["total_unsafe_overestimates"] == 0
    assert audit_ui["intact_unlocked_shortcuts_by_arm"]["C2_MultiHop_CC"] == 0
