"""Comprehensive unit, invariant, and randomized fuzzing tests for Experiment 17:
Dual-Map Multi-Resolution Evacuation Architecture (`src/exp17_dual_map_coupling.py`).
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
from src.exp17_dual_map_coupling import (
    ARMS,
    build_all_four_arms,
    build_dual_map_skeleton,
    build_master_ref_full_ctm_network,
    compute_exact_chain_block_s,
    compute_pocket_min_cut_vps,
    run_dual_map_ref_full_replay,
    run_midtown_corridor_cut_audit,
    solve_dual_map_joint_flow,
    solve_dual_map_leave_by,
    solve_exact_full_leave_by,
    solve_joint_te_max_flow,
)
from src.hazard_interface import EdgeHazardState, HistoricalOracleAdapter
from src.model import INF_TIME, DynamicGraph


def _make_graph(
    n_nodes: int,
    edges: list[tuple[int, int, int, float, str, int]],
    shelters: list[int],
    *,
    H: int = 7200,
    vblocks: dict[int, int] | None = None,
    forbidden: set[tuple[int, int]] | None = None,
    add_reverse_uturns: bool = True,
) -> DynamicGraph:
    """Helper building a valid DynamicGraph from `(u, v, D_s, len_m, road_class, B_s)` tuples."""
    E = len(edges)
    tail = [e[0] for e in edges]
    head = [e[1] for e in edges]
    D = [int(e[2]) for e in edges]
    length_m = [float(e[3]) for e in edges]
    classes = [e[4] for e in edges]
    B = [[(int(e[5]), H)] if (e[5] < INF_TIME and e[5] <= H) else [] for e in edges]
    sh_set = set(shelters)
    A = [[(0, H)] if head[i] in sh_set else [] for i in range(E)]
    AN = {s: [(0, H)] for s in sh_set}
    VBlock = [[] for _ in range(n_nodes)]
    if vblocks:
        for u, vb in vblocks.items():
            if vb < INF_TIME and vb <= H:
                VBlock[u] = [(int(vb), H)]

    # Pair reverse edges
    rev: list[int | None] = [None] * E
    pair_idx: dict[tuple[int, int], list[int]] = {}
    for i in range(E):
        pair_idx.setdefault((tail[i], head[i]), []).append(i)
    for i in range(E):
        opp = pair_idx.get((head[i], tail[i]))
        if opp:
            rev[i] = opp[0]

    forb: set[tuple[int, int]] = set(forbidden or ())
    if add_reverse_uturns:
        for i in range(E):
            if rev[i] is not None:
                forb.add((i, rev[i]))

    out_adj: list[list[int]] = [[] for _ in range(n_nodes)]
    inc_adj: list[list[int]] = [[] for _ in range(n_nodes)]
    for i in range(E):
        out_adj[tail[i]].append(i)
        inc_adj[head[i]].append(i)
    pred: list[list[int]] = [[] for _ in range(E)]
    succ: list[list[int]] = [[] for _ in range(E)]
    for i in range(E):
        for p in inc_adj[tail[i]]:
            if (p, i) not in forb:
                pred[i].append(p)
        for s in out_adj[head[i]]:
            if (i, s) not in forb:
                succ[i].append(s)

    g = DynamicGraph.__new__(DynamicGraph)
    g.H = H
    g.n_nodes = n_nodes
    g.tail = tail
    g.head = head
    g.D = D
    g.waitable = [False] * n_nodes
    g.forbidden = forb
    g.B = B
    g.W = [[] for _ in range(n_nodes)]
    g.VBlock = VBlock
    g.A = A
    g.AN = AN
    g.length_m = length_m
    g.reverse_edge = rev
    g.corridor_of_edge = [-1] * E
    g.corridors = {}
    g.node_xy = [(float(i * 100), float((i % 3) * 100)) for i in range(n_nodes)]
    g.edge_names = [f"Road_{i}" for i in range(E)]
    g.edge_classes = classes
    g.source_ways = [None] * E
    g.out = out_adj
    g.inc = inc_adj
    g.pred_edges = pred
    g.succ_edges = succ
    return g


def _build_twin_arterial_pocket_graph(*, trunk_cut_s: int = INF_TIME) -> tuple[DynamicGraph, dict[int, float], list[int]]:
    """Twin-arterial graph with a multi-portal residential pocket bridging p1 (node 2) -> p2 (node 5).

    Topology:
      - Origins 0, 1 feed into Arterial West portal p1 (node 2) via residential feeders.
      - Arterial West trunk: 2 -> 3 -> 4 (primary, 2 lanes) -> shelter 8 (or blocked at trunk_cut_s!).
      - Arterial East trunk: 5 -> 6 -> 7 (primary, 2 lanes) -> shelter 8; also origins 9, 10 feed node 5.
      - Multi-portal residential pocket between p1 (node 2) and p2 (node 5):
        2 -> 11 -> 12 -> 5 (narrow 1-lane residential cut-through, unblocked!).
        Also interior residential origin 11 lives inside the pocket!
    """
    edges: list[tuple[int, int, int, float, str, int]] = []

    def _add_bi(u: int, v: int, d: int, ln: float, cls: str, b_s: int = INF_TIME) -> None:
        edges.append((u, v, d, ln, cls, b_s))
        edges.append((v, u, d, ln, cls, b_s))

    # Origins 0, 1 -> p1 (node 2) via high-capacity collectors feeding into congested West arterial
    _add_bi(0, 2, 40, 250.0, "secondary")
    _add_bi(1, 2, 50, 300.0, "secondary")
    # Origins 9, 10 -> p2 (node 5)
    _add_bi(9, 5, 40, 250.0, "residential")
    _add_bi(10, 5, 50, 300.0, "residential")
    # Arterial West: 2 -> 3 (primary) -> 4 (tertiary bottleneck!) -> 8
    _add_bi(2, 3, 60, 500.0, "primary", trunk_cut_s)
    _add_bi(3, 4, 60, 500.0, "tertiary", INF_TIME)
    _add_bi(4, 8, 60, 500.0, "primary", INF_TIME)
    # Arterial East: 5 -> 6 -> 7 -> 8 (uncongested 2-lane primary, slightly longer free-flow)
    _add_bi(5, 6, 80, 700.0, "primary", INF_TIME)
    _add_bi(6, 7, 80, 700.0, "primary", INF_TIME)
    _add_bi(7, 8, 80, 700.0, "primary", INF_TIME)
    # Cross-arterial trunk north link (long loop, so p1->p2 via trunk exists when unblocked)
    _add_bi(3, 6, 90, 800.0, "secondary", INF_TIME)
    # Multi-portal residential pocket between p1 (2) and p2 (5) via 11 -> 12
    _add_bi(2, 11, 30, 200.0, "residential", INF_TIME)
    _add_bi(11, 12, 30, 200.0, "residential", INF_TIME)
    _add_bi(12, 5, 30, 200.0, "residential", INF_TIME)

    g = _make_graph(13, edges, [8], H=7200)
    origin_veh = {0: 1500.0, 1: 1500.0, 9: 200.0, 10: 200.0, 11: 100.0}
    return g, origin_veh, [8]


def test_ast_layer3_decoupling() -> None:
    """Gate G3: src/exp17_dual_map_coupling.py must have ZERO Layer 1/2 wildfire physics imports."""
    src_path = ROOT / "src" / "exp17_dual_map_coupling.py"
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
                parts = set(alias.name.split("."))
                assert not (parts & forbidden_mods), f"Forbidden Layer 1/2 import: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            parts = set(node.module.split("."))
            assert not (parts & forbidden_mods), f"Forbidden Layer 1/2 import: {node.module}"


def test_exact_pocket_min_cut_and_chain_block_conservation() -> None:
    """Verify exact Dinic internal min-cut capacity and exact chain-shifted fire blocking."""
    # Pocket between portal 0 and portal 4:
    # Parallel residential paths: 0 -> 1 -> 4 (0.24 vps) and 0 -> 2 -> 3 -> 4 (0.18 vps service bottleneck)
    # Plus an unrelated 3rd trunk portal 5 connected 0 -> 5 -> 4 (must NOT be used by internal min-cut!)
    edges = [
        (0, 1, 30, 200.0, "residential", 1000),
        (1, 4, 40, 250.0, "residential", 1000),
        (0, 2, 20, 150.0, "residential", 1000),
        (2, 3, 25, 150.0, "service", 1000),
        (3, 4, 20, 150.0, "residential", 1000),
        (0, 5, 10, 100.0, "primary", INF_TIME),
        (5, 4, 10, 100.0, "primary", INF_TIME),
    ]
    g = _make_graph(6, edges, [4], H=3600)
    trunk_nodes = {0, 4, 5}
    mc = compute_pocket_min_cut_vps(g, list(range(len(edges))), 0, 4, trunk_nodes)
    # Expected: 0.24 (residential) + 0.18 (service) = 0.42 vps, strictly excluding portal 5!
    assert abs(mc - 0.42) < 1.0e-4, f"Expected 0.42 vps, got {mc}"

    # Verify chain-shifted block prevents naive min(B) unsafe overestimate:
    # Path 0 -> 1 (D=30, B=1000) -> 4 (D=40, B=1000): departing at 970 arrives at edge 1 at 1000 (blocked!)
    B_base = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(g.n_edges)]
    V_base = [INF_TIME] * g.n_nodes
    b_chain = compute_exact_chain_block_s(g, (0, 1), B_base, V_base)
    assert b_chain == 970, f"Expected exact chain block 970, got {b_chain}"
    # With intermediate node VBlock[1] = 995: must arrive at 1 before 995 -> depart < 965
    V_base[1] = 995
    assert compute_exact_chain_block_s(g, (0, 1), B_base, V_base) == 965


def test_100_random_graphs_zero_unsafe_overestimates_free_and_td() -> None:
    """Gate G1 Fuzz Test: Across 100 randomized dynamic graphs (with forbidden turns, VBlock,
    and BOTH free-flow and congested FIFO travel-time profiles), verify 0.0% unsafe
    late-departure overestimates (`L_dual(v) <= L_full(v)`) across ALL 4 arms!
    """
    rng = random.Random(17_2026)
    classes_pool = ["primary", "secondary", "tertiary", "residential", "residential", "service"]

    for trial in range(100):
        n_nodes = rng.randint(10, 22)
        H = 3600
        sh_nodes = [n_nodes - 1, n_nodes - 2] if n_nodes >= 12 else [n_nodes - 1]
        orig_nodes = list(range(0, min(5, n_nodes - len(sh_nodes))))
        edges: list[tuple[int, int, int, float, str, int]] = []
        seen_dir: set[tuple[int, int]] = set()

        # Backbone chain ensuring shelter connectivity
        for u in range(n_nodes - 1):
            cls_u = "primary" if u >= 3 else "residential"
            d_u = rng.randint(15, 90)
            b_u = rng.randint(400, 3400) if rng.random() < 0.35 else INF_TIME
            edges.append((u, u + 1, d_u, float(d_u * 8), cls_u, b_u))
            seen_dir.add((u, u + 1))
            if rng.random() < 0.7:
                edges.append((u + 1, u, d_u, float(d_u * 8), cls_u, b_u))
                seen_dir.add((u + 1, u))

        # Random cross-edges & residential pockets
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
        # Inject a few random non-U-turn forbidden turns
        g0 = _make_graph(n_nodes, edges, sh_nodes, H=H, vblocks=vblocks)
        extra_forb: set[tuple[int, int]] = set()
        for e1 in range(g0.n_edges):
            for e2 in g0.out[g0.head[e1]]:
                if rng.random() < 0.08:
                    extra_forb.add((e1, e2))
        g = _make_graph(n_nodes, edges, sh_nodes, H=H, vblocks=vblocks, forbidden=extra_forb)
        origin_veh = {o: float(rng.randint(20, 200)) for o in orig_nodes}

        # Build congested FIFO TimeDependentTravelTimes profile on ~40% of edges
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

        arms = build_all_four_arms(g, origin_veh, sh_nodes)
        for arm, skel in arms.items():
            res_free = solve_dual_map_leave_by(skel, orig_nodes)
            res_td = solve_dual_map_leave_by(skel, orig_nodes, d_td_detail=d_td)
            for v in range(n_nodes):
                assert res_free.node_leave_by[v] <= lb_full_free[v], (
                    f"Trial {trial} {arm} FREE unsafe overestimate at node {v}: "
                    f"dual={res_free.node_leave_by[v]} > full={lb_full_free[v]}"
                )
                assert res_td.node_leave_by[v] <= lb_full_td[v], (
                    f"Trial {trial} {arm} TD unsafe overestimate at node {v}: "
                    f"dual={res_td.node_leave_by[v]} > full={lb_full_td[v]}"
                )


def test_arm0_rural_valley_severance_vs_topological_trunk() -> None:
    """Verify Arm_0_OSM_Tag severs rural tertiary/unclassified exits while Arm_A/B/C preserve 100%."""
    # Valley origins 0, 1 -> secondary road 2->3 -> tertiary bridge 3->4 -> shelter 4
    edges = [
        (0, 2, 30, 200.0, "residential", INF_TIME),
        (1, 2, 30, 200.0, "residential", INF_TIME),
        (2, 3, 60, 500.0, "secondary", INF_TIME),
        (3, 4, 60, 500.0, "tertiary", INF_TIME),
    ]
    g = _make_graph(5, edges, [4], H=3600)
    origin_veh = {0: 50.0, 1: 60.0}
    arms = build_all_four_arms(g, origin_veh, [4])

    assert len(arms["Arm_0_OSM_Tag"].severed_origins_static) == 2
    for arm in ("Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid"):
        assert len(arms[arm].severed_origins_static) == 0
        res = solve_dual_map_leave_by(arms[arm], [0, 1])
        lb_full, _, _ = solve_exact_full_leave_by(g, [4])
        for o in (0, 1):
            assert res.origin_leave_by[o] == lb_full[o]


def test_fire_cut_resilience_and_rat_running_separation() -> None:
    """Core Scientific Contrast on Twin-Arterial Pocket:
    1. Under unburned congestion (S2): Arm_A & Arm_C have ZERO residential rat-running while Arm_B
       diverts arterial overflow into the narrow residential Macro-Shortcut.
    2. Under mid-corridor arterial fire cut (edge 2<->3 blocked at t=0): Arm_A severs West origins
       0 & 1, while BOTH Arm_B and Arm_C unlock the unburned pocket shortcut and recover 100%!
    """
    # Part 1: Unburned arterial congestion (S2) -> rat-running contrast
    g_open, origin_veh, shelters = _build_twin_arterial_pocket_graph(trunk_cut_s=INF_TIME)
    origin_pop = {o: v * 1.8 for o, v in origin_veh.items()}
    corridors = enumerate_exit_corridors(g_open, list(origin_veh.keys()), shelters, max_corridors=6)
    arms_open = build_all_four_arms(g_open, origin_veh, shelters, corridors=corridors)
    assert len(arms_open["Arm_A_Pure_Trunk"].shortcuts) == 0
    assert len(arms_open["Arm_B_Macro_Shortcuts"].shortcuts) >= 1
    assert len(arms_open["Arm_C_Conditional_Hybrid"].shortcuts) == len(arms_open["Arm_B_Macro_Shortcuts"].shortcuts)

    ref_ctm, sc_edges = build_master_ref_full_ctm_network(
        g_open, origin_veh, shelters, corridors, arms_open
    )
    oracle = HistoricalOracleAdapter.from_dynamic_graph(g_open, source_label="synth_open")
    ticks = [float(t) for t in range(0, g_open.H + 1, 300)]
    hz_stream = oracle.evaluate_stream(g_open, ticks)
    cfg = RouterConfig(lag_safety_buffer_s=1800.0, gate_hold_horizon_s=300.0)

    rep_a = run_dual_map_ref_full_replay(
        arms_open["Arm_A_Pure_Trunk"], "Arm_A_Pure_Trunk", g_open, origin_pop, shelters,
        hz_stream, ref_ctm, sc_edges, strategy="S2", corridors=corridors, cfg=cfg,
    )
    rep_b = run_dual_map_ref_full_replay(
        arms_open["Arm_B_Macro_Shortcuts"], "Arm_B_Macro_Shortcuts", g_open, origin_pop, shelters,
        hz_stream, ref_ctm, sc_edges, strategy="S2", corridors=corridors, cfg=cfg,
    )
    rep_c = run_dual_map_ref_full_replay(
        arms_open["Arm_C_Conditional_Hybrid"], "Arm_C_Conditional_Hybrid", g_open, origin_pop, shelters,
        hz_stream, ref_ctm, sc_edges, strategy="S2", corridors=corridors, cfg=cfg,
    )

    # Gate G1 checks on all replays
    for rep in (rep_a, rep_b, rep_c):
        assert rep.sim.max_mass_conservation_rel_err < 1.0e-12
        assert rep.sim.fifo_violations_civ == 0
        assert rep.sim.fifo_violations_van == 0
        assert rep.sim.monotonicity_violations == 0

    # Zero rat-running on Arm_A and Arm_C under unburned congestion; Arm_B diverts into shortcut!
    assert rep_a.cohorts_using_shortcut_ticks == 0
    assert rep_a.shortcut_assigned_veh_h == 0.0
    assert rep_c.shortcut_unlock_ticks_total == 0
    assert rep_c.cohorts_using_shortcut_ticks == 0
    assert rep_c.shortcut_assigned_veh_h == 0.0
    assert rep_b.cohorts_using_shortcut_ticks > 0
    assert rep_b.shortcut_assigned_veh_h > 0.0

    # Part 2: Mid-corridor arterial fire cut blocking 2<->3 at t = 0
    audit = run_midtown_corridor_cut_audit(
        g_open, origin_veh, shelters, arms_open, max_cuts=10, cut_times_s=(0,)
    )
    sum_t0 = audit["by_cut_time"]["t_cut_0s"]["summary_by_arm"]
    assert sum_t0["Arm_A_Pure_Trunk"]["total_false_disconnected_origins"] > 0
    assert sum_t0["Arm_B_Macro_Shortcuts"]["total_false_disconnected_origins"] < sum_t0["Arm_A_Pure_Trunk"]["total_false_disconnected_origins"]
    assert sum_t0["Arm_C_Conditional_Hybrid"]["total_false_disconnected_origins"] == sum_t0["Arm_B_Macro_Shortcuts"]["total_false_disconnected_origins"]
    for arm in ARMS:
        assert sum_t0[arm]["total_unsafe_overestimates"] == 0


def test_joint_flow_and_two_species_replay_mass_conservation() -> None:
    """Verify joint TE max-flow speedup wrapper and two-species background CTM mass conservation."""
    g, origin_veh, shelters = _build_twin_arterial_pocket_graph(trunk_cut_s=INF_TIME)
    origin_pop = {o: v * 1.8 for o, v in origin_veh.items()}
    corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), shelters, max_corridors=6)
    arms = build_all_four_arms(g, origin_veh, shelters, corridors=corridors)

    jf_full = solve_joint_te_max_flow(g, origin_veh, shelters, label="Ref_Full", dt_s=60, H_flow_s=3600)
    jf_a = solve_dual_map_joint_flow(arms["Arm_A_Pure_Trunk"], origin_veh, dt_s=60, H_flow_s=3600)
    assert jf_full.max_clearable_veh > 0.0
    assert jf_a.max_clearable_veh > 0.0
    assert jf_a.n_graph_edges <= jf_full.n_graph_edges

    # Two-species background traffic mass conservation check
    # Pick arterial east path 5->6->7->8
    bg_edges = [
        e for e in range(g.n_edges)
        if (g.tail[e], g.head[e]) in ((5, 6), (6, 7), (7, 8))
    ]
    bg_paths = {bg_edges[0]: bg_edges}
    n_bins = g.H // 300
    bg_inflow = {bg_edges[0]: [600.0] * n_bins}

    ref_ctm, sc_edges = build_master_ref_full_ctm_network(
        g, origin_veh, shelters, corridors, arms,
        extra_monitor_edges=[bg_edges[0]],
        background_corridor_paths=bg_paths,
    )
    oracle = HistoricalOracleAdapter.from_dynamic_graph(g, source_label="synth_bg")
    ticks = [float(t) for t in range(0, g.H + 1, 300)]
    hz_stream = oracle.evaluate_stream(g, ticks)
    rep = run_dual_map_ref_full_replay(
        arms["Arm_C_Conditional_Hybrid"],
        "Arm_C_Conditional_Hybrid",
        g,
        origin_pop,
        shelters,
        hz_stream,
        ref_ctm,
        sc_edges,
        strategy="S3",
        corridors=corridors,
        monitor_edges=[bg_edges[0]],
        background_edge_inflow_vph=bg_inflow,
        background_corridor_paths=bg_paths,
    )
    assert rep.sim.max_mass_conservation_rel_err < 1.0e-12
    assert rep.sim.background_mass_conservation_rel_err < 1.0e-12
    assert rep.sim.background_injected_vehicles > 0.0
    assert rep.sim.fifo_violations_civ == 0
    assert rep.sim.fifo_violations_van == 0
    assert len(rep.sim.edge_timeseries[bg_edges[0]]) == n_bins


def test_real_fire_smoke_lahaina_and_gangneung() -> None:
    """Real-fire verification on Gangneung 2023 and Lahaina 2023:
    - 0 unsafe late-departure overestimates across ALL 4 arms
    - Arm_0_OSM_Tag severs Gangneung (0/5 shelters on motorway..secondary)
    - Arm_A/B/C preserve 100% static connectivity and run single-core coupled tick < 100 ms.
    """
    from scripts.run_exp13_unified_benchmark import load_exp13_fire_bundle
    from src.exp17_dual_map_coupling import benchmark_single_core_coupled_latency

    for fid in ("gangneung_2023", "lahaina_2023"):
        b = load_exp13_fire_bundle(fid)
        snap = b["snap"]
        g = snap.graph
        sh_list = sorted(set(snap.task.shelters))
        occ = float(b["occupancy"])
        origin_veh = {int(o): max(1.0, float(p) / occ) for o, p in b["vpop"].items() if p > 0 and o not in set(sh_list)}
        origins = sorted(origin_veh.keys())
        corridors = enumerate_exit_corridors(g, origins, sh_list, max_corridors=12)
        arms = build_all_four_arms(g, origin_veh, sh_list, depots=[snap.task.depot], corridors=corridors)

        lb_full, _, _ = solve_exact_full_leave_by(g, sh_list)
        for arm, skel in arms.items():
            res = solve_dual_map_leave_by(skel, origins)
            overest = sum(1 for v in range(g.n_nodes) if res.node_leave_by[v] > lb_full[v])
            assert overest == 0, f"{fid} {arm} had {overest} unsafe overestimates!"

        if fid == "gangneung_2023":
            assert len(arms["Arm_0_OSM_Tag"].severed_origins_static) == len(origins)
        for arm in ("Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid"):
            assert len(arms[arm].severed_origins_static) == 0

        # Gate G2 single-core coupled latency check
        hz0 = b["adapters"]["historical_oracle"].evaluate_stream(g, [0.0])[0.0]
        lat = benchmark_single_core_coupled_latency(
            arms["Arm_C_Conditional_Hybrid"], origin_veh, hz0, corridors=corridors, n_repeats=3
        )
        assert lat["coupled_total_median_ms"] < 100.0, f"{fid} Arm_C latency={lat['coupled_total_median_ms']} ms"
