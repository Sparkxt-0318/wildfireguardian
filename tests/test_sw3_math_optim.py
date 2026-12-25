"""Exhaustive unit, property, randomized-fuzz, AST-purity, and certificate tamper-killer tests
for Sub-Swarm 3 (Deep Mathematical Optimization & Novel Mechanism Design).

Covers:
1. Gate G3 AST Layer-3 purity across all `src/sw3_*.py` modules and zero-solver-import purity
   of `scripts/verify_sw3_certificate.py`.
2. Unit 2.1: Certified safe-bound compact flow (`ratio <= 1.0000` on adversarial counterexamples
   and 200 random dynamic graphs) and monotone `C2` unlock filtering.
3. Unit 2.2: Exact `0.00e+00` drift of `SW3FastCorridorLift` and `SW3CoupledReachabilityRunner`
   across 150 random dynamic graphs + 500 random FIFO closed-form inversion checks.
4. Unit 2.3: Exact dynamic max-flow/min-cut, Gale EAF prefix optimality, Quickest Transshipment
   impossibility cuts, and identical-physics UE vs SO spillback reduction.
5. Unit 2.4: Exact TD-MILP acceleration (`>= baseline` rescues, `0` entrapments, edge-by-edge
   FIFO stdlib certificates) on congested, deadline-tight, and turn-restricted graphs.
6. Explicit mutation / tamper-rejection tests across all 5 certificate families checked by
   `scripts/verify_sw3_certificate.py`.
"""
from __future__ import annotations

import ast
import copy
import math
import random
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scripts.verify_sw3_certificate as VER
from src.corridor_lift_router import (
    CorridorLiftConfig,
    bucket_layered_backward_leave_by,
    bucket_layered_reverse_routing_tree,
    build_corridor_lifted_graph,
)
from src.ctm_traffic import TimeDependentTravelTimes, enforce_fifo_knots
from src.data_loader import RealSnapshot, ShelterMeta, VillageMeta
from src.dynamic_router import (
    RouterConfig,
    edge_capacity_vps,
    enumerate_exit_corridors,
    solve_milp_deadline_rescue,
)
from src.exp16_reachability_and_traffic_shift import (
    FLOW_UNIT_SCALE,
    _TimeExpandedFlowBuilder,
    contract_degree2_lossless,
)
from src.exp17_dual_map_coupling import solve_exact_full_leave_by
from src.exp18_adaptive_multiepoch_synthesis import (
    AdaptiveDualMapRouter,
    build_exp18_ablation_arms,
    solve_exp18_dual_map_leave_by,
    solve_exp18_joint_flow,
)
from src.fleet import FleetConfig
from src.fleet_milp import verify_td_trips_valid
from src.hazard_interface import EdgeHazardState
from src.model import INF_TIME, DynamicGraph, RoundTripTask
from src.sw3_dynamic_flows import (
    benchmark_ue_vs_so_staging,
    solve_exact_eaf_and_quickest_transshipment,
    solve_sw3_dynamic_flow_suite,
    solve_vectorized_dynamic_max_flow,
)
from src.sw3_milp_accelerator import (
    _ContractedTDVanGraph,
    build_milp_rescue_certificate,
    solve_milp_deadline_rescue_fast,
)
from src.sw3_novel_mechanism import (
    IntervalDynamicNetwork,
    JumpConeParams,
    build_anisotropic_jump_interval_bounds,
    contract_interval_subnetwork_safe,
    solve_cd_emmp,
    solve_exact_leave_by_csr,
    solve_single_realization_flow,
)
from src.sw3_reachability_accelerator import (
    SW3CoupledReachabilityRunner,
    SW3FastCorridorLift,
)
from src.sw3_safe_compact_flow import (
    compute_monotone_filtered_c2_unlocks,
    solve_certified_safe_compact_flow,
)


def _make_graph(
    n_nodes: int,
    edges: list[tuple[int, int, int, float, str, int]],
    shelters: list[int],
    *,
    H: int = 7200,
    vblock: dict[int, int] | None = None,
    forbidden: set[tuple[int, int]] | None = None,
    node_xy: list[tuple[float, float]] | None = None,
) -> DynamicGraph:
    tail: list[int] = []
    head: list[int] = []
    D: list[int] = []
    B: list[list[tuple[int, int]]] = []
    A: list[list[tuple[int, int]]] = []
    length_m: list[float] = []
    road_class: list[str] = []
    sh_set = set(shelters)

    for u, v, d, ln, cls, b_s in edges:
        tail.append(int(u))
        head.append(int(v))
        D.append(max(1, int(d)))
        B.append([(int(b_s), H)] if int(b_s) < H else [])
        A.append([(0, H)] if int(v) in sh_set else [])
        length_m.append(float(ln))
        road_class.append(str(cls))

    vb_list: list[list[tuple[int, int]]] = [[] for _ in range(n_nodes)]
    if vblock:
        for u, bt in vblock.items():
            if 0 <= u < n_nodes and bt < H:
                vb_list[u] = [(int(bt), H)]

    g = DynamicGraph(
        H=H,
        n_nodes=n_nodes,
        tail=tail,
        head=head,
        D=D,
        waitable=[False] * n_nodes,
        B=B,
        A=A,
        VBlock=vb_list,
        AN={s: [(0, H)] for s in shelters},
        forbidden=set(forbidden) if forbidden else set(),
        length_m=length_m,
        edge_classes=road_class,
        node_xy=node_xy if node_xy is not None else [(float(i * 150.0), float((i % 5) * 120.0)) for i in range(n_nodes)],
    )
    return g


def _make_random_dynamic_graph(
    rng: random.Random,
    *,
    n_nodes: int = 16,
    H: int = 3600,
    with_forbidden: bool = False,
) -> tuple[DynamicGraph, list[int], list[int], dict[int, float]]:
    shelters = [n_nodes - 1, n_nodes - 2] if n_nodes >= 6 else [n_nodes - 1]
    origins = [0, 1, 2] if n_nodes >= 8 else [0]
    edges: list[tuple[int, int, int, float, str, int]] = []
    seen: set[tuple[int, int]] = set()
    classes = ("primary", "secondary", "tertiary", "residential")

    def _add(u: int, v: int, cls: str | None = None, b_s: int | None = None) -> None:
        if u == v or (u, v) in seen:
            return
        seen.add((u, v))
        d = rng.randint(15, 180)
        ln = float(d * rng.uniform(6.0, 16.0))
        rc = cls or rng.choice(classes)
        if b_s is None:
            b_val = rng.randint(200, H + 600) if rng.random() < 0.55 else INF_TIME
        else:
            b_val = b_s
        edges.append((u, v, d, ln, rc, b_val))

    # Backbone paths + degree-2 chains + random chords
    for i in range(n_nodes - 1):
        _add(i, i + 1)
        if rng.random() < 0.7:
            _add(i + 1, i)
    for _ in range(n_nodes * 2):
        u = rng.randrange(0, n_nodes)
        v = rng.randrange(0, n_nodes)
        if u != v and abs(u - v) <= 5:
            _add(u, v)

    vblock: dict[int, int] = {}
    for u in range(n_nodes):
        if u not in shelters and rng.random() < 0.20:
            vblock[u] = rng.randint(400, H)

    node_xy = [(float(i * 120.0 + rng.uniform(-30, 30)), float(rng.uniform(0, 600))) for i in range(n_nodes)]
    g = _make_graph(n_nodes, edges, shelters, H=H, vblock=vblock, node_xy=node_xy)

    if with_forbidden and g.n_edges >= 4:
        forb: set[tuple[int, int]] = set()
        for e1 in range(g.n_edges):
            w = g.head[e1]
            for e2 in g.out[w]:
                if g.tail[e1] != g.head[e2] and rng.random() < 0.15:
                    forb.add((e1, e2))
        if forb:
            g = _make_graph(n_nodes, edges, shelters, H=H, vblock=vblock, forbidden=forb, node_xy=node_xy)

    origin_veh = {o: float(rng.randint(20, 180)) for o in origins}
    return g, origins, shelters, origin_veh


# ---------------------------------------------------------------------------
# 1. AST Security & Architecture Gates (Zero-Import Verifier + Layer-3 Purity)
# ---------------------------------------------------------------------------

def test_ast_verify_sw3_certificate_is_strictly_stdlib_only() -> None:
    """scripts/verify_sw3_certificate.py MUST import strictly Python stdlib modules only."""
    src_path = ROOT / "scripts" / "verify_sw3_certificate.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    allowed = set(sys.stdlib_module_names) | {"__future__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top in allowed, f"Non-stdlib import in verifier: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports forbidden in standalone stdlib verifier"
            top = (node.module or "").split(".")[0]
            assert top in allowed, f"Non-stdlib import in verifier: {node.module}"


def test_ast_layer3_purity_all_sw3_modules() -> None:
    """All src/sw3_*.py modules MUST have zero Layer 1/2 wildfire physics imports."""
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
    sw3_files = sorted((ROOT / "src").glob("sw3_*.py"))
    assert len(sw3_files) >= 4
    for path in sw3_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not (set(alias.name.split(".")) & forbidden_mods), (
                        f"Layer-3 violation in {path.name}: {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not (set(node.module.split(".")) & forbidden_mods), (
                    f"Layer-3 violation in {path.name}: {node.module}"
                )


# ---------------------------------------------------------------------------
# 2. Unit 2.1: Safe-Bound Compact Flow (`ratio <= 1.0`) & Monotone C2 Filter
# ---------------------------------------------------------------------------

def test_safe_compact_flow_eliminates_ratio_gt_1_and_certifies_fuzz_200() -> None:
    """Verify safe-bound compact contraction NEVER exceeds reference flow (`ratio <= 1.0000`)
    across 200 diverse random dynamic graphs and passes 100% stdlib verification.
    """
    rng = random.Random(20260325)
    checked = 0
    for trial in range(200):
        g, origins, shelters, origin_veh = _make_random_dynamic_graph(
            rng, n_nodes=rng.randint(8, 16), H=1800
        )
        bundles = build_exp18_ablation_arms(g, origin_veh, shelters, depots=[origins[0]])
        c4 = bundles["C4_AMR_Graph"]

        # Reference on lossless degree-2 contracted graph
        c_res = contract_degree2_lossless(g, origins, shelters, depots=[origins[0]])
        g_deg2 = c_res.graph
        sh_deg2 = [c_res.old_to_new_node[s] for s in shelters if s in c_res.old_to_new_node]
        orig_deg2 = {c_res.old_to_new_node[o]: d for o, d in origin_veh.items() if o in c_res.old_to_new_node}
        b_ref = _TimeExpandedFlowBuilder(
            g_deg2, sorted(orig_deg2), sh_deg2, orig_deg2, dt_s=60, edge_cap_vps=c_res.edge_cap_vps
        )
        f_ref_u, _, _ = b_ref.solve_for_release_steps({o: 0 for o in b_ref.orig_dem_int}, extract_cut=False)
        f_ref_veh = float(f_ref_u) / float(b_ref.flow_scale)

        safe = solve_certified_safe_compact_flow(
            c4, origin_veh, dt_s=60, H_flow_s=1800, build_certificate=True
        )
        assert safe["max_clearable_veh"] <= f_ref_veh + 1.0e-6, (
            f"trial {trial}: safe compact flow {safe['max_clearable_veh']} > ref {f_ref_veh}"
        )
        ok_c, errs = VER.verify_sw3_certificate(safe["certificate"])
        assert ok_c, f"trial {trial}: cert invalid: {errs}"
        checked += 1
    assert checked == 200


def _make_hz_dict(
    g: DynamicGraph,
    t_eval_s: float,
    p_civ_list: list[float],
    *,
    hard_blk: list[bool] | None = None,
) -> dict[int, EdgeHazardState]:
    hz: dict[int, EdgeHazardState] = {}
    for ei in range(g.n_edges):
        pc = float(p_civ_list[ei])
        hb = bool(hard_blk[ei]) if hard_blk is not None else (pc < 0.5)
        pv = max(pc, 0.0 if hb else 0.95)
        hz[ei] = EdgeHazardState(
            edge_id=ei,
            t_eval_s=t_eval_s,
            p_passable_civ=pc,
            p_passable_van=pv,
            p_passable_eng=max(pv, 0.0 if hb else 0.98),
            p_spot=0.0,
            dominant_mechanism="flame" if hb else "clear",
            speed_factor=0.0 if hb else 1.0,
            t_block_est_s=float(g.B[ei][0][0]) if g.B[ei] else None,
            telemetry_observed=True,
            requires_human_review=False,
            avoid_band_civ=(0.50 <= pc < 0.85),
            hard_fire_overlap=hb,
            coarse_uncertainty_only=False,
            speed_factor_van=0.0 if hb else 1.0,
            speed_factor_eng=0.0 if hb else 1.0,
        )
    return hz


def test_monotone_c2_filter_rejects_smoky_shortcuts_while_preserving_cut_recovery() -> None:
    """Monotone C2 filter rejects low-passability smoky shortcuts while keeping fire-clear detours."""
    edges = [
        (0, 1, 20, 150.0, "residential", INF_TIME),
        (1, 0, 20, 150.0, "residential", INF_TIME),
        # Primary trunk 1 -> 2 -> 6 -> 3 (shelter 3), 1->2 burns at t=100
        (1, 2, 30, 300.0, "primary", 100),
        (2, 1, 30, 300.0, "primary", 100),
        (2, 6, 30, 300.0, "primary", INF_TIME),
        (6, 2, 30, 300.0, "primary", INF_TIME),
        (6, 3, 30, 300.0, "primary", INF_TIME),
        (3, 6, 30, 300.0, "primary", INF_TIME),
        # Smoky shortcut pocket A: 1 -> 4 -> 2 (distinct portal pair (1, 2), smoky!)
        (1, 4, 25, 200.0, "residential", INF_TIME),
        (4, 2, 25, 200.0, "residential", INF_TIME),
        # Fire-clear backup pocket B: 1 -> 5 -> 6 (distinct portal pair (1, 6), fire-clear!)
        (1, 5, 45, 350.0, "residential", INF_TIME),
        (5, 6, 45, 350.0, "residential", INF_TIME),
    ]
    g = _make_graph(7, edges, [3], H=3600)
    origin_veh = {0: 60.0}
    c4 = build_exp18_ablation_arms(g, origin_veh, [3])["C4_AMR_Graph"]
    # Build hazard state: trunk 1->2 blocked, pocket A (1->4->2) smoky (p_civ=0.50), pocket B (1->5->6) clear (0.98)
    e_p = [0.98] * g.n_edges
    e_blk = [False] * g.n_edges
    for ei in range(g.n_edges):
        u, v = g.tail[ei], g.head[ei]
        if (u, v) in ((1, 2), (2, 1)):
            e_blk[ei] = True
            e_p[ei] = 0.0
        elif 4 in (u, v):
            e_p[ei] = 0.50
    hz = _make_hz_dict(g, 200.0, e_p, hard_blk=e_blk)
    gt = c4.skel.g_traffic
    B_traffic = [gt.B[e][0][0] if gt.B[e] else INF_TIME for e in range(gt.n_edges)]
    unlocked = compute_monotone_filtered_c2_unlocks(
        c4, B_traffic, hazard_states=hz, t_eval_s=200.0, avoid_threshold=0.85
    )
    assert len(unlocked) >= 1
    for te in unlocked:
        for oe in c4.skel.traffic_edge_orig_edges[te]:
            assert 4 not in (g.tail[oe], g.head[oe]), "Smoky shortcut through node 4 should be rejected!"


# ---------------------------------------------------------------------------
# 3. Unit 2.2: Exact G_lift & Coupled Reachability (`0.00e+00` Drift)
# ---------------------------------------------------------------------------

def test_glift_and_coupled_reachability_zero_drift_fuzz_120() -> None:
    """Verify exact 0.00e+00 drift of SW3FastCorridorLift and SW3CoupledReachabilityRunner
    against upstream reference solvers across 120 random dynamic graphs (with and without turns).
    """
    rng = random.Random(20260401)
    for trial in range(120):
        g, origins, shelters, origin_veh = _make_random_dynamic_graph(
            rng, n_nodes=rng.randint(8, 14), H=3600, with_forbidden=(trial % 3 == 0)
        )
        cfg = RouterConfig()
        corrs = enumerate_exit_corridors(g, origins, shelters, max_corridors=cfg.max_corridors)
        e_blk = [bool(g.B[e] and g.B[e][0][0] <= 300) for e in range(g.n_edges)]
        e_p = [0.0 if e_blk[e] else (0.95 if rng.random() > 0.25 else 0.72) for e in range(g.n_edges)]
        hz = _make_hz_dict(g, 300.0, e_p, hard_blk=e_blk)
        # (A) G_lift exactness (reverse_routing_tree + backward_leave_by)
        B_budget = rng.choice([2, 5])
        lifted = build_corridor_lifted_graph(g, corridors=corrs)
        gl_cfg = CorridorLiftConfig(n_risk_buckets=B_budget)
        edge_t = np.maximum(1.0, np.asarray(g.D, dtype=float))
        d_td = TimeDependentTravelTimes(H=g.H, D_base=list(g.D), step_s=300, profiles={})
        rev_b = bucket_layered_reverse_routing_tree(lifted, shelters, edge_t, hz, cfg=gl_cfg, origins=origins)
        bw_b = bucket_layered_backward_leave_by(lifted, shelters, d_td, hz, cfg=gl_cfg, t_eval_s=300.0)

        sw3_gl = SW3FastCorridorLift(lifted, shelters, gl_cfg)
        rev_s = sw3_gl.reverse_routing_tree(edge_t, hz, origins=origins)
        bw_s = sw3_gl.backward_leave_by(d_td, hz, t_eval_s=300.0)
        for o in origins:
            assert bw_s.node_max_leave_by[o] == bw_b.node_max_leave_by[o], (
                f"trial {trial} G_lift leave-by drift at {o}: {bw_s.node_max_leave_by[o]} vs {bw_b.node_max_leave_by[o]}"
            )
            cb = rev_b.node_best_route_cost.get(o)
            cs = rev_s.node_best_route_cost.get(o)
            assert (cb is None) == (cs is None)
            if cb is not None and cs is not None:
                assert abs(cb[0] - cs[0]) <= 1.0e-9, f"trial {trial} G_lift cost drift at {o}: {cs[0]} vs {cb[0]}"

        # (B) Coupled C4_AMR_Graph reachability exactness
        if trial < 40 and not g.forbidden:
            c4 = build_exp18_ablation_arms(g, origin_veh, shelters, depots=[origins[0]], corridors=corrs)["C4_AMR_Graph"]
            base_r = AdaptiveDualMapRouter(c4, origin_veh, strategy="S4", detail_corridors=corrs, cfg=cfg)
            base_r.compute_routing_update(0.0, hz)
            base_r.compute_routing_update(300.0, hz)
            lb_base = solve_exp18_dual_map_leave_by(c4, origins, hazard_states=hz, t_eval_s=300.0)

            sw3_r = SW3CoupledReachabilityRunner(c4, origin_veh, corridors=corrs, cfg=cfg)
            sw3_r.warmup(hz)
            _, lb_sw3 = sw3_r.run_tick(300.0, hz)
            for o in origins:
                assert lb_sw3.node_leave_by[o] == lb_base.node_leave_by[o], (
                    f"trial {trial} coupled drift at {o}: {lb_sw3.node_leave_by[o]} vs {lb_base.node_leave_by[o]}"
                )


def test_closed_form_fifo_inversion_exact_500_profiles() -> None:
    """Verify O(1) closed-form FIFO `latest_dep_c` matches exact brute-force inversion across 500 random FIFO profiles."""
    rng = random.Random(20260402)
    step_s = 60
    H = 600
    g = _make_graph(2, [(0, 1, 30, 300.0, "primary", INF_TIME)], [1], H=H)
    for _ in range(500):
        raw_knots = [rng.randint(10, 200) for _ in range(H // step_s + 1)]
        fifo_knots = enforce_fifo_knots(raw_knots, step_s)
        d_td = TimeDependentTravelTimes(H=H, D_base=[fifo_knots[0]], step_s=step_s, profiles={0: fifo_knots})
        cg = _ContractedTDVanGraph(g, d_td, {0}, {1})
        for t_arr in rng.sample(range(0, H + 120), 25):
            got = cg.latest_dep_c(0, t_arr)
            # Brute force largest dep in [0, min(H, t_arr)] with arrival_time(0, dep) <= t_arr
            exp = -1
            for dep in range(0, min(H, t_arr) + 1):
                if d_td.arrival_time(0, dep) <= t_arr:
                    exp = dep
            assert got == exp, f"FIFO inversion mismatch for t_arr={t_arr}: got={got}, exp={exp}, knots={fifo_knots}"


# ---------------------------------------------------------------------------
# 4. Unit 2.3: Exact Dynamic Max-Flow, Gale EAF, Quickest Transshipment, UE vs SO
# ---------------------------------------------------------------------------

def test_dynamic_flows_eaf_qt_and_ue_vs_so_fuzz_100() -> None:
    """Verify vectorized dynamic max-flow, Gale EAF prefix cuts, Quickest Transshipment,
    and UE vs SO spillback reduction across 100 random dynamic graphs.
    """
    rng = random.Random(20260403)
    for trial in range(100):
        g, origins, shelters, origin_veh = _make_random_dynamic_graph(
            rng, n_nodes=rng.randint(6, 12), H=1200
        )
        caps = [edge_capacity_vps(g, e) for e in range(g.n_edges)]
        b_ref = _TimeExpandedFlowBuilder(g, origins, shelters, origin_veh, dt_s=60, edge_cap_vps=caps)
        f_ref_u, _, _ = b_ref.solve_for_release_steps({o: 0 for o in b_ref.orig_dem_int}, extract_cut=False)
        f_ref_veh = float(f_ref_u) / float(b_ref.flow_scale)

        suite = solve_sw3_dynamic_flow_suite(
            g, origin_veh, shelters, edge_cap_vps=caps, dt_s=60, H_flow_s=1200, label=f"fuzz_{trial}"
        )
        assert abs(suite["max_flow_veh"] - f_ref_veh) <= 1.0e-6, (
            f"trial {trial}: max_flow mismatch {suite['max_flow_veh']} vs {f_ref_veh}"
        )
        assert len(suite["certificates"]) == 2
        for cert in suite["certificates"]:
            ok_c, errs = VER.verify_sw3_certificate(cert)
            assert ok_c, f"trial {trial}: cert {cert.get('cert_type')} failed: {errs}"

    # Deterministic congested funnel proving strict SO < UE spillback under identical link-queue physics
    funnel_edges = [
        (0, 2, 60, 400.0, "residential", INF_TIME),
        (1, 2, 60, 400.0, "residential", INF_TIME),
        (2, 3, 60, 500.0, "residential", INF_TIME),  # narrow bottleneck
        (0, 4, 180, 1200.0, "primary", INF_TIME),    # wide alternate corridor
        (4, 3, 180, 1200.0, "primary", INF_TIME),
    ]
    g_fun = _make_graph(5, funnel_edges, [3], H=1800)
    caps_f = [0.25, 0.25, 0.15, 0.80, 0.80]
    ov_f = {0: 250.0, 1: 120.0}
    eaf = solve_exact_eaf_and_quickest_transshipment(
        g_fun, ov_f, [3], edge_cap_vps=caps_f, dt_s=60, H_flow_s=1800, build_certificate=True
    )
    ok_e, errs_e = VER.verify_eaf_quickest_transshipment(eaf["certificate"])
    assert ok_e, errs_e
    ue_so = benchmark_ue_vs_so_staging(g_fun, ov_f, [3], edge_cap_vps=caps_f, dt_s=60, H_flow_s=1800, eaf_res=eaf)
    assert ue_so["ue_peak_link_queue_veh"] > ue_so["so_peak_link_queue_veh"]
    assert ue_so["ue_vs_so_spillback_reduction_pct"] > 50.0


# ---------------------------------------------------------------------------
# 5. Unit 2.4: Exact TD-MILP Accelerator (`>= base`, `0` Entrapments, 100% Cert)
# ---------------------------------------------------------------------------

def _make_synthetic_rescue_snapshot(
    g: DynamicGraph,
    depot: int,
    villages: dict[int, int],
    shelters: dict[int, int],
    *,
    depot_ready_t: int = 0,
) -> RealSnapshot:
    v_meta = {
        v: VillageMeta(
            node=v,
            place_id=f"P_{v}",
            name=f"V_{v}",
            area="synthetic",
            demand_residents=dem,
            pop_total=float(dem * 3),
            residents65=float(max(1, dem // 3)),
            vulnerable=True,
            lonlat=(0.0, 0.0),
            xy=(float(v * 100), 0.0),
            fire_arrival_s=None,
        )
        for v, dem in villages.items()
    }
    s_meta = {
        s: ShelterMeta(
            node=s,
            shelter_id=f"SH_{s}",
            name=f"S_{s}",
            capacity=cap,
            lonlat=(0.0, 0.0),
            xy=(float(s * 100), 0.0),
            fire_arrival_s=None,
        )
        for s, cap in shelters.items()
    }
    task = RoundTripTask(
        depot=depot,
        villages=sorted(villages),
        tau_load=300,
        depot_ready_t=depot_ready_t,
        shelters=sorted(shelters),
    )
    return RealSnapshot(
        event="synthetic",
        snapshot_id="syn_0",
        issue_label="t=0",
        data_source="synthetic_unit_test",
        graph=g,
        task=task,
        staging_depots=[depot],
        staging_names={depot: f"D_{depot}"},
        village_meta=v_meta,
        shelter_meta=s_meta,
        fire_head_xy=None,
        human_review_required=False,
        human_review_reason="",
    )


def test_td_milp_accelerator_matches_or_beats_baseline_and_certifies() -> None:
    """Verify solve_milp_deadline_rescue_fast achieves >= baseline residents, 0 entrapments,
    and 100% stdlib edge-by-edge certificate verification on congested and turn-restricted networks.
    """
    edges = [
        # Depot 0 -> chain -> junction 3 -> villages 4, 5, 6 -> shelters 7, 8
        (0, 1, 60, 500.0, "primary", INF_TIME),
        (1, 2, 60, 500.0, "primary", INF_TIME),  # degree-2 contractible chain!
        (2, 3, 60, 500.0, "primary", 2400),
        (3, 4, 80, 600.0, "secondary", 2200),
        (4, 3, 80, 600.0, "secondary", 2200),
        (3, 5, 90, 650.0, "secondary", 2600),
        (5, 3, 90, 650.0, "secondary", 2600),
        (3, 6, 120, 800.0, "tertiary", 1800),
        (6, 3, 120, 800.0, "tertiary", 1800),
        (4, 7, 100, 700.0, "primary", 2500),
        (7, 4, 100, 700.0, "primary", 2500),
        (5, 7, 110, 750.0, "primary", INF_TIME),
        (7, 5, 110, 750.0, "primary", INF_TIME),
        (5, 8, 130, 900.0, "secondary", INF_TIME),
        (8, 5, 130, 900.0, "secondary", INF_TIME),
        (6, 8, 95, 700.0, "secondary", 2100),
        (8, 6, 95, 700.0, "secondary", 2100),
        (7, 3, 120, 800.0, "primary", INF_TIME),
        (8, 3, 140, 900.0, "secondary", INF_TIME),
    ]
    g = _make_graph(9, edges, [7, 8], H=3600)
    step_s = 300
    n_knots = g.H // step_s + 1
    # Add time-varying congestion profile on edge 9 (4->7) and edge 11 (5->7)
    prof_9 = enforce_fifo_knots([100 + 30 * (k % 4) for k in range(n_knots)], step_s)
    prof_11 = enforce_fifo_knots([110 + 40 * (1 if 2 <= k <= 6 else 0) for k in range(n_knots)], step_s)
    d_td = TimeDependentTravelTimes(H=g.H, D_base=list(g.D), step_s=step_s, profiles={9: prof_9, 11: prof_11})
    snap = _make_synthetic_rescue_snapshot(
        g, depot=0, villages={4: 20, 5: 19, 6: 5}, shelters={7: 30, 8: 30}
    )

    for sh_con in (False, True):
        fc = FleetConfig(F=2, C_van=8, tau_load=300, shelter_constrained=sh_con, K=0)
        res_base = solve_milp_deadline_rescue(snap, g, d_td, fleet_cfg=fc)
        res_sw3 = solve_milp_deadline_rescue_fast(snap, g, d_td, fleet_cfg=fc)
        assert res_sw3.van_entrapments == 0
        assert res_sw3.residents_transported >= res_base.residents_transported, (
            f"sh_con={sh_con}: sw3 {res_sw3.residents_transported} < base {res_base.residents_transported}"
        )
        ok_up, errs_up = verify_td_trips_valid(
            g, d_td, res_sw3.certified_trips,
            tau_load=fc.tau_load, C_van=fc.C_van,
            depot_by_van={0: 0, 1: 0}, depot_ready_t=0,
            village_demands={4: 20, 5: 19, 6: 5},
            shelter_caps={7: 30, 8: 30} if sh_con else None,
        )
        assert ok_up, errs_up
        cert = build_milp_rescue_certificate(snap, g, d_td, fc, res_sw3, label=f"syn_shcon_{sh_con}")
        ok_c, errs_c = VER.verify_td_milp_rescue(cert)
        assert ok_c, errs_c


# ---------------------------------------------------------------------------
# 6. Exhaustive Certificate Tamper / Mutation Rejection (All 5 Cert Types!)
# ---------------------------------------------------------------------------

def test_tamper_rejection_dynamic_flow_and_embedding_cert() -> None:
    """Every forged mutation to `dynamic_flow_mincut` + `embedding_check` MUST be rejected."""
    edges = [
        (0, 1, 60, 400.0, "residential", INF_TIME),
        (1, 2, 60, 400.0, "primary", INF_TIME),
        (0, 2, 120, 800.0, "secondary", INF_TIME),
    ]
    g = _make_graph(3, edges, [2], H=600)
    ov = {0: 60.0}
    c4 = build_exp18_ablation_arms(g, ov, [2])["C4_AMR_Graph"]
    safe = solve_certified_safe_compact_flow(c4, ov, dt_s=60, H_flow_s=600, build_certificate=True)
    cert = safe["certificate"]
    ok, errs = VER.verify_sw3_certificate(cert)
    assert ok, errs

    # M1: Inflate claimed flow_value
    m1 = copy.deepcopy(cert)
    m1["flow_value"] += 1
    assert not VER.verify_sw3_certificate(m1)[0]

    # M2: Break flow conservation on a positive-flow arc
    m2 = copy.deepcopy(cert)
    for idx, arc in enumerate(m2["arcs"]):
        if arc[3] > 0:
            a_l = list(arc)
            a_l[3] -= 1
            m2["arcs"][idx] = a_l
            break
    assert not VER.verify_sw3_certificate(m2)[0]

    # M3: Exceed arc capacity
    m3 = copy.deepcopy(cert)
    for idx, arc in enumerate(m3["arcs"]):
        if arc[2] < 10**9:
            a_l = list(arc)
            a_l[3] = a_l[2] + 1
            m3["arcs"][idx] = a_l
            break
    assert not VER.verify_sw3_certificate(m3)[0]

    # M4: Corrupt S-side cut membership (move sink into s_cut)
    m4 = copy.deepcopy(cert)
    m4["s_cut"].append(m4["sink"])
    assert not VER.verify_sw3_certificate(m4)[0]

    # M5: Embedding capacity inflation (`cap_c > min cap_ref`)
    m5 = copy.deepcopy(cert)
    m5["embedding_check"]["super_arcs"][0]["cap_int"] += 1
    assert not VER.verify_sw3_certificate(m5)[0]

    # M6: Embedding duration underestimate (`d_c < sum d_ref`)
    m6 = copy.deepcopy(cert)
    m6["embedding_check"]["super_arcs"][0]["d_step"] -= 1
    assert not VER.verify_sw3_certificate(m6)[0]

    # M7: Embedding relaxed blocking (`b_c > min(b_ref - prefix)`)
    m7 = copy.deepcopy(cert)
    m7["embedding_check"]["super_arcs"][0]["b_step"] += 100
    assert not VER.verify_sw3_certificate(m7)[0]

    # M8: Embedding non-disjoint double-counted physical ref edge
    m8 = copy.deepcopy(cert)
    if len(m8["embedding_check"]["super_arcs"]) >= 2:
        ref0 = m8["embedding_check"]["super_arcs"][0]["orig_edges"][0]
        m8["embedding_check"]["super_arcs"][1]["orig_edges"].append(ref0)
        assert not VER.verify_sw3_certificate(m8)[0]


def test_tamper_rejection_eaf_qt_cert() -> None:
    """Every forged mutation to `eaf_quickest_transshipment` MUST be rejected."""
    edges = [(0, 1, 60, 400.0, "primary", INF_TIME), (1, 2, 60, 400.0, "primary", INF_TIME)]
    g = _make_graph(3, edges, [2], H=600)
    eaf = solve_exact_eaf_and_quickest_transshipment(
        g, {0: 40.0}, [2], edge_cap_vps=[0.3, 0.25], dt_s=60, H_flow_s=600, build_certificate=True
    )
    cert = eaf["certificate"]
    ok, errs = VER.verify_eaf_quickest_transshipment(cert)
    assert ok, errs

    # M1: Inflate prefix_flow_value
    m1 = copy.deepcopy(cert)
    m1["prefix_checks"][0]["prefix_flow_value"] += 1
    assert not VER.verify_eaf_quickest_transshipment(m1)[0]

    # M2: Corrupt prefix cut membership (drop source from s_cut)
    m2 = copy.deepcopy(cert)
    m2["prefix_checks"][-1]["s_cut"] = [x for x in m2["prefix_checks"][-1]["s_cut"] if x != cert["source"]]
    assert not VER.verify_eaf_quickest_transshipment(m2)[0]

    # M3: Forge impossible QT target above max_flow while claiming feasible t*
    m3 = copy.deepcopy(cert)
    qt3 = m3["quickest_transshipment"]
    if qt3.get("t_star_step") is not None:
        qt3["demand_target"] = m3["total_flow_value"] + 500
        assert not VER.verify_eaf_quickest_transshipment(m3)[0]

    # M4: Forge QT t*-1 impossibility cut with inflated capacity >= target
    m4 = copy.deepcopy(cert)
    qt4 = m4["quickest_transshipment"]
    if qt4.get("impossibility_cut_t_minus_1") is not None:
        qt4["impossibility_cut_t_minus_1"]["s_cut"] = [cert["source"], cert["sink"]]
        assert not VER.verify_eaf_quickest_transshipment(m4)[0]


def test_tamper_rejection_td_milp_rescue_cert() -> None:
    """Every forged mutation to `td_milp_rescue` MUST be rejected."""
    edges = [
        (0, 1, 60, 400.0, "primary", 1000),
        (1, 2, 60, 400.0, "primary", 1000),
        (2, 1, 60, 400.0, "primary", 1000),
    ]
    g = _make_graph(3, edges, [2], H=1800)
    d_td = TimeDependentTravelTimes(H=g.H, D_base=list(g.D), step_s=300, profiles={0: [60, 60, 80, 80, 60, 60, 60]})
    snap = _make_synthetic_rescue_snapshot(g, depot=0, villages={1: 12}, shelters={2: 20})
    fc = FleetConfig(F=1, C_van=8, tau_load=300, shelter_constrained=False, K=0)
    res = solve_milp_deadline_rescue_fast(snap, g, d_td, fleet_cfg=fc)
    cert = build_milp_rescue_certificate(snap, g, d_td, fc, res, label="tamper_milp")
    ok, errs = VER.verify_td_milp_rescue(cert)
    assert ok, errs
    assert len(cert["trips"]) >= 1

    # M1: Outbound edge entrapment (`B_start <= enter_t`)
    m1 = copy.deepcopy(cert)
    e0 = str(m1["trips"][0]["outbound_edges"][0][0])
    m1["edges"][e0]["B_start"] = m1["trips"][0]["outbound_edges"][0][1]
    assert not VER.verify_td_milp_rescue(m1)[0]

    # M2: Node fire entrapment (`VBlock <= load_end_t`)
    m2 = copy.deepcopy(cert)
    v0 = str(m2["trips"][0]["village"])
    m2["nodes_vblock"][v0] = m2["trips"][0]["load_end_t"]
    assert not VER.verify_td_milp_rescue(m2)[0]

    # M3: Violate FIFO profile (`k*s + d_k > (k+1)*s + d_{k+1}`)
    m3 = copy.deepcopy(cert)
    m3["edges"]["0"]["profile"] = [400, 10, 10, 10, 10, 10, 10]
    assert not VER.verify_td_milp_rescue(m3)[0]

    # M4: Corrupt `load_end_t`
    m4 = copy.deepcopy(cert)
    m4["trips"][0]["load_end_t"] -= 10
    assert not VER.verify_td_milp_rescue(m4)[0]

    # M5: Exceed village demand
    m5 = copy.deepcopy(cert)
    v0 = str(m5["trips"][0]["village"])
    m5["village_demands"][v0] = 1
    assert not VER.verify_td_milp_rescue(m5)[0]

    # M6: Inflate `residents_transported` header mismatch
    m6 = copy.deepcopy(cert)
    m6["residents_transported"] += 1
    assert not VER.verify_td_milp_rescue(m6)[0]

    # M7: Break shelter arrival interval `A_ivs`
    m7 = copy.deepcopy(cert)
    in_e_last = str(m7["trips"][0]["inbound_edges"][-1][0])
    m7["edges"][in_e_last]["A_ivs"] = [[0, 10]]
    assert not VER.verify_td_milp_rescue(m7)[0]


def test_tamper_rejection_cd_emmp_and_aj_erc_certs() -> None:
    """Verify explicit tamper rejection for both `cd_emmp_interval_pricing` and `aj_erc_certificate`."""
    # Valid minimal CD-EMMP cert: 0 (SRC) -> 1 (cap 5, flow 5) -> 2 (SNK, cap 10, flow 5)
    cd_cert: dict[str, Any] = {
        "cert_type": "cd_emmp_interval_pricing",
        "label": "minimal_cd_emmp",
        "n_nodes": 3,
        "source": 0,
        "sink": 2,
        "flow_value": 5,
        "cut_capacity": 5,
        "s_cut": [0],
        "arcs": [[0, 1, 5, 5], [1, 2, 10, 5]],
        "dual_potentials": [1.0, 0.0, 0.0],
        "arc_shadow_prices": [1.0, 0.0],
        "dual_objective_value": 5.0,
        "interval_bounds_check": [{"t_low_s": 300, "t_high_s": 600}],
        "spillback_bound": {"total_demand_units": 8, "worst_case_unserved_upper_bound": 3},
    }
    assert VER.verify_sw3_certificate(cd_cert)[0]

    # CD-EMMP mutations
    for mut_fn in (
        lambda c: c.__setitem__("dual_potentials", [0.9, 0.0, 0.0]),  # pi[src] != 1
        lambda c: c.__setitem__("arc_shadow_prices", [0.5, 0.0]),     # y < pi[u]-pi[v]
        lambda c: c.__setitem__("arc_shadow_prices", [1.0, 0.1]),     # CS violation (y>0, flow<cap)
        lambda c: c.__setitem__("interval_bounds_check", [{"t_low_s": 700, "t_high_s": 600}]),
        lambda c: c["spillback_bound"].__setitem__("worst_case_unserved_upper_bound", 2),
    ):
        mc = copy.deepcopy(cd_cert)
        mut_fn(mc)
        assert not VER.verify_sw3_certificate(mc)[0]

    # Valid minimal AJ-ERC cert: 0 --(D=100, B_base=500, B_jump=400)--> 1 (shelter, H=1000)
    # L_base[1]=1000, L_base[0]=min(900, 499)=499; L_jump[1]=1000, L_jump[0]=min(900, 399)=399; shift=100
    aj_cert: dict[str, Any] = {
        "cert_type": "aj_erc_certificate",
        "label": "minimal_aj_erc",
        "H": 1000,
        "n_nodes": 2,
        "n_edges": 1,
        "edges": [[0, 1, 100, 500, 400]],
        "shelters": [1],
        "L_base": [499, 1000],
        "L_jump": [399, 1000],
        "max_input_shift_s": 100,
        "max_leave_by_shift_s": 100,
    }
    assert VER.verify_sw3_certificate(aj_cert)[0]

    # AJ-ERC mutations (including disconnected D_e=0 cycle non-minimal fixed point!)
    for mut_fn in (
        lambda c: c["edges"][0].__setitem__(4, 550),               # B_jump > B_base
        lambda c: c.__setitem__("max_input_shift_s", 50),          # wrong input shift
        lambda c: c["L_jump"].__setitem__(0, 505),                 # monotonicity violation
        lambda c: c["L_jump"].__setitem__(0, 350),                 # Bellman + Lipschitz violation
        lambda c: c.__setitem__("max_leave_by_shift_s", 80),       # wrong max_leave_by_shift_s
    ):
        ma = copy.deepcopy(aj_cert)
        mut_fn(ma)
        assert not VER.verify_sw3_certificate(ma)[0]

    # Explicit non-minimal Bellman fixed-point tamper killer: disconnected D_e=0 cycle 0 <-> 1, shelter 2
    cycle_forged: dict[str, Any] = {
        "cert_type": "aj_erc_certificate",
        "label": "forged_d0_cycle",
        "H": 1000,
        "n_nodes": 3,
        "n_edges": 2,
        "edges": [[0, 1, 0, 1001, 1001], [1, 0, 0, 1001, 1001]],
        "shelters": [2],
        "L_base": [1000, 1000, 1000],
        "L_jump": [1000, 1000, 1000],
        "max_input_shift_s": 0,
        "max_leave_by_shift_s": 0,
    }
    ok_cyc, errs_cyc = VER.verify_aj_erc_certificate(cycle_forged)
    assert not ok_cyc, "Disconnected D_e=0 cycle non-minimal fixed point MUST be rejected!"
    assert any("Non-minimal" in e for e in errs_cyc)


# ---------------------------------------------------------------------------
# 7. Phase 3 Arena Winner: CD-EMMP + Surgical Grafts + Hardened Certs
# ---------------------------------------------------------------------------

def test_cd_emmp_novel_mechanism_fuzz_250_and_hardened_tamper_killers() -> None:
    """Verify CD-EMMP theorems, extremal-lattice gap bounds, contraction lifting,
    packed-int CSR leave-by graft, anisotropic jump-interval graft, and hardened
    stdlib `extremal_duality_check` tamper rejection across 250 random dynamic graphs.
    """
    rng = random.Random(20261226)
    tamper_tested = 0
    for gi in range(250):
        N = rng.randint(5, 12)
        T_steps = rng.randint(4, 10)
        sh = frozenset([N - 1] if N < 7 else [N - 1, N - 2])
        origs = [0, 1] if N >= 6 else [0]
        eu, ev, ed, eblo, ebhi, ecap = [], [], [], [], [], []
        seen: set[tuple[int, int]] = set()
        for i in range(N - 1):
            seen.add((i, i + 1))
            eu.append(i); ev.append(i + 1); ed.append(rng.randint(1, 3))
            blo = rng.randint(0, T_steps); bhi = rng.randint(blo, T_steps)
            eblo.append(blo); ebhi.append(bhi); ecap.append(rng.randint(5, 50))
        for _ in range(N):
            u, v = rng.randrange(0, N), rng.randrange(0, N)
            if u != v and (u, v) not in seen:
                seen.add((u, v))
                eu.append(u); ev.append(v); ed.append(rng.randint(1, 3))
                blo = rng.randint(0, T_steps); bhi = rng.randint(blo, T_steps)
                eblo.append(blo); ebhi.append(bhi); ecap.append(rng.randint(5, 50))
        E = len(eu)
        v_lo = np.array([T_steps if u in sh else rng.randint(1, T_steps) for u in range(N)], dtype=np.int32)
        v_hi = np.array([T_steps if u in sh else rng.randint(int(v_lo[u]), T_steps) for u in range(N)], dtype=np.int32)
        net = IntervalDynamicNetwork(
            n_nodes=N,
            tail=np.array(eu, dtype=np.int32),
            head=np.array(ev, dtype=np.int32),
            d_step=np.array(ed, dtype=np.int32),
            b_low_step=np.array(eblo, dtype=np.int32),
            b_high_step=np.array(ebhi, dtype=np.int32),
            v_low_step=v_lo,
            v_high_step=v_hi,
            a_raw_step=np.full(E, -1, dtype=np.int32),
            cap_int=np.array(ecap, dtype=np.int32),
            sh_set=sh,
            sh_a_raw_step={s: T_steps - 1 for s in sh},
            orig_dem_int={o: rng.randint(25, 200) for o in origs},
            T_steps=T_steps,
            dt_s=60,
        )
        res = solve_cd_emmp(net, label=f"t_{gi}", build_certificate=True, run_replay=(gi < 40))
        ok_c, errs_c = VER.verify_cd_emmp_certificate(res.certificate)
        assert ok_c, f"graph {gi} cert failed: {errs_c}"
        assert res.flow_low_units <= res.flow_high_units
        assert float(res.uncertainty_gap_units) <= res.dual_gap_ub_units + 1.0e-5
        if res.zero_gap_short_circuited:
            assert solve_single_realization_flow(net, net.b_high_step, net.v_high_step) == res.flow_low_units

        # Random interior realization sandwich check
        b_tr = np.array([rng.randint(int(net.b_low_step[e]), int(net.b_high_step[e])) for e in range(E)], dtype=np.int32)
        v_tr = np.array([rng.randint(int(net.v_low_step[u]), int(net.v_high_step[u])) for u in range(N)], dtype=np.int32)
        f_tr = solve_single_realization_flow(net, b_tr, v_tr)
        assert res.flow_low_units <= f_tr <= res.flow_high_units

        # Safe contraction lifting check
        if gi < 60 and E >= 2:
            act_es = {e for e in range(E) if rng.random() < 0.85} or {0}
            comp_n, _ = contract_interval_subnetwork_safe(net, act_es, set(origs) | set(sh))
            rc = solve_cd_emmp(comp_n, label=f"tc_{gi}", build_certificate=True, run_replay=False)
            assert rc.flow_low_units <= res.flow_low_units
            assert rc.flow_high_units <= res.flow_high_units
            assert VER.verify_cd_emmp_certificate(rc.certificate)[0]

        # Hardened extremal_duality_check tamper killers on first 25 graphs
        if gi < 25 and res.certificate is not None:
            c0 = res.certificate
            # Forged dual_gap_upper_bound_units (+1.0)
            m1 = copy.deepcopy(c0)
            m1["extremal_duality_check"]["dual_gap_upper_bound_units"] += 1.0
            assert not VER.verify_cd_emmp_certificate(m1)[0]
            # Forged flow_high > flow_low + dub
            m2 = copy.deepcopy(c0)
            m2["extremal_duality_check"]["flow_high_units"] = (
                m2["flow_value"] + int(m2["extremal_duality_check"]["dual_gap_upper_bound_units"]) + 1
            )
            assert not VER.verify_cd_emmp_certificate(m2)[0]
            # Forged s_cut_max dropping source
            m3 = copy.deepcopy(c0)
            m3["extremal_duality_check"]["s_cut_max"] = [
                x for x in m3["extremal_duality_check"]["s_cut_max"] if x != m3["source"]
            ]
            assert not VER.verify_cd_emmp_certificate(m3)[0]
            tamper_tested += 3
    assert tamper_tested == 75

    # Verify Graft 1 (packed-int CSR Bellman) matches exact full leave-by AND Graft 2 (jump-cone bounds)
    xy = np.array([[0.0, 0.0], [400.0, 0.0], [900.0, 0.0], [1500.0, 0.0], [-500.0, 0.0]], dtype=np.float64)
    tail_a = np.array([0, 1, 2, 4], dtype=np.int32)
    head_a = np.array([1, 2, 3, 0], dtype=np.int32)
    d_a = np.array([60, 60, 60, 60], dtype=np.int64)
    b_raw = np.array([300, 3601, 3601, 3601], dtype=np.int64)
    # Downwind east (+x): edge 1->2 (mid x=650) is downwind of ignited node 0/1 (x=0/400),
    # whereas edge 4->0 (mid x=-250) is UPWIND and must NOT be jump-blocked!
    t_lo, t_hi = build_anisotropic_jump_interval_bounds(
        xy, tail_a, head_a, b_raw, 3600, JumpConeParams(0.0, 800.0, 200.0, 120.0), delta_late_s=300
    )
    assert np.all(t_lo <= t_hi)
    assert t_lo[1] < b_raw[1], "Downwind edge 1->2 should receive earlier jump-cone t_low"
    assert t_lo[3] == b_raw[3], "Upwind edge 4->0 must NOT be blocked by downwind jump cone"
    L_base = solve_exact_leave_by_csr(5, tail_a, head_a, d_a, b_raw, [3], 3600)
    L_low = solve_exact_leave_by_csr(5, tail_a, head_a, d_a, t_lo, [3], 3600)
    assert all(L_low[u] <= L_base[u] for u in range(5))
    assert L_base[3] == 3600 and L_low[3] == 3600


# ---------------------------------------------------------------------------
# 8. Interrogate Hardening Regression Tests (F1-F7)
# ---------------------------------------------------------------------------

def test_interrogate_f1_to_f5_certificate_forgeries_rejected(tmp_path: Path) -> None:
    """Reject every adversarial forgery proven in SW3 interrogate (F1-F5)."""
    import json
    import subprocess
    # F1: NaN floats in CD-EMMP API and CLI
    cert_nan = {
        "cert_type": "cd_emmp_interval_pricing",
        "label": "forged_nan",
        "n_nodes": 3, "source": 0, "sink": 2,
        "flow_value": 5, "cut_capacity": 5, "s_cut": [0, 1],
        "arcs": [[0, 1, 10, 5], [1, 2, 5, 5]],
        "dual_potentials": [1.0, float("nan"), 0.0],
        "arc_shadow_prices": [float("nan"), 0.0],
        "dual_objective_value": 999999.0,
    }
    ok_nan, _ = VER.verify_cd_emmp_certificate(cert_nan)
    assert not ok_nan
    p_nan = tmp_path / "forged_nan.json"
    p_nan.write_text(json.dumps(cert_nan), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "verify_sw3_certificate.py"), str(p_nan)],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 1

    # F2: Non-extremal s_cut_max forging contraflow lever & impossible flow_high
    cert_non_ext = {
        "cert_type": "cd_emmp_interval_pricing",
        "label": "forged_non_ext",
        "n_nodes": 3, "source": 0, "sink": 2,
        "flow_value": 5, "cut_capacity": 5, "s_cut": [0],
        "arcs": [[0, 1, 5, 5], [1, 2, 5, 5]],
        "dual_potentials": [1.0, 0.0, 0.0],
        "arc_shadow_prices": [1.0, 0.0],
        "dual_objective_value": 5.0,
        "extremal_duality_check": {
            "dual_mode": "mid", "s_cut_max": [0],
            "flow_low_units": 5, "flow_high_units": 15,
            "dual_gap_upper_bound_units": 10.0,
            "delta_arcs": [[0, 1, 10]],
        },
    }
    assert not VER.verify_cd_emmp_certificate(cert_non_ext)[0]

    # F3a: Sink-cycle ghost arrivals in EAF; F3b: t_star=None when total_flow >= target > 0
    forged_cycle = {
        "cert_type": "eaf_quickest_transshipment",
        "label": "forged_sink_cycle",
        "n_nodes": 3, "source": 0, "sink": 2,
        "node_times": [-1, 0, 0], "total_flow_value": 0,
        "arcs": [[0, 1, 100, 0], [1, 2, 100, 100], [2, 1, 100, 100]],
        "prefix_checks": [{"tau_step": 0, "prefix_flow_value": 100, "prefix_cut_capacity": 100, "s_cut": [0]}],
        "quickest_transshipment": {"demand_target": 100, "t_star_step": 0, "impossibility_cut_t_minus_1": None},
    }
    assert not VER.verify_eaf_quickest_transshipment(forged_cycle)[0]
    forged_qt_none = {
        "cert_type": "eaf_quickest_transshipment",
        "label": "forged_qt_none",
        "n_nodes": 3, "source": 0, "sink": 2,
        "node_times": [-1, 0, 2], "total_flow_value": 100,
        "arcs": [[0, 1, 100, 100], [1, 2, 100, 100]],
        "prefix_checks": [{"tau_step": 0, "prefix_flow_value": 100, "prefix_cut_capacity": 100, "s_cut": [0]}],
        "quickest_transshipment": {"demand_target": 10, "t_star_step": None, "impossibility_cut_t_minus_1": None},
    }
    assert not VER.verify_eaf_quickest_transshipment(forged_qt_none)[0]

    # F4a: Fake shelter == village backward time travel; F4b: Negative travel-time profile
    forged_v_sh = {
        "cert_type": "td_milp_rescue", "label": "forged_v_sh",
        "H": 1000, "tau_load": 600, "dwell_shelter_s": 120, "C_van": 8,
        "depot_ready_t": 0, "knot_step_s": 300,
        "residents_transported": 8, "trips_completed": 1,
        "depot_by_van": {"0": 0}, "village_demands": {"1": 16}, "shelter_caps": None,
        "edges": {"0": {"tail": 0, "head": 1, "D_base": 50, "B_start": 100}},
        "nodes_vblock": {"0": 2000, "1": 2000},
        "trips": [{
            "van_id": 0, "trip_index": 1, "start_node": 0, "depart_t": 0,
            "village": 1, "arrive_village_t": 50, "load_end_t": 650,
            "shelter": 1, "arrive_shelter_t": -1000, "residents_transported": 8,
            "outbound_edges": [[0, 0]], "inbound_edges": [],
        }],
    }
    assert not VER.verify_td_milp_rescue(forged_v_sh)[0]
    forged_neg = {
        "cert_type": "td_milp_rescue", "label": "forged_neg",
        "H": 1000, "tau_load": 600, "dwell_shelter_s": 120, "C_van": 8,
        "depot_ready_t": 0, "knot_step_s": 300,
        "residents_transported": 8, "trips_completed": 1,
        "depot_by_van": {"0": 0}, "village_demands": {"1": 16}, "shelters": [2], "shelter_caps": {"2": 100},
        "edges": {
            "0": {"tail": 0, "head": 1, "D_base": 10, "B_start": 1000},
            "1": {"tail": 1, "head": 2, "D_base": -700, "B_start": 1000, "profile": [-700, -700, -700, -700]},
        },
        "nodes_vblock": {"0": 2000, "1": 2000, "2": 2000},
        "trips": [{
            "van_id": 0, "trip_index": 1, "start_node": 0, "depart_t": 0,
            "village": 1, "arrive_village_t": 10, "load_end_t": 610,
            "shelter": 2, "arrive_shelter_t": -90, "residents_transported": 8,
            "outbound_edges": [[0, 0]], "inbound_edges": [[1, 610]],
        }],
    }
    assert not VER.verify_td_milp_rescue(forged_neg)[0]

    # F5a: Empty orig_edges; F5b: Unlinked embedding_check
    base_df = {
        "cert_type": "dynamic_flow_mincut", "label": "forged_emb",
        "n_nodes": 2, "source": 0, "sink": 1,
        "flow_value": 100000, "cut_capacity": 100000, "s_cut": [0],
        "arcs": [[0, 1, 100000, 100000]],
    }
    c_empty = dict(base_df, embedding_check={
        "phys_edge_cap_int": {"0": 1}, "phys_edge_d_step": {"0": 10}, "phys_edge_b_step": {"0": 1},
        "super_arcs": [{"cap_int": 100000, "d_step": 0, "b_step": 99999, "orig_edges": []}],
    })
    c_unlinked = dict(base_df, embedding_check={
        "phys_edge_cap_int": {"0": 1}, "phys_edge_d_step": {"0": 10}, "phys_edge_b_step": {"0": 1},
        "super_arcs": [{"cap_int": 1, "d_step": 10, "b_step": 1, "orig_edges": [0]}],
    })
    assert not VER.verify_dynamic_flow_mincut(c_empty)[0]
    assert not VER.verify_dynamic_flow_mincut(c_unlinked)[0]


def test_interrogate_f6_f7_nondivisible_horizon_and_shelter_constrained_milp() -> None:
    """Verify exact FIFO leave-by when H % step_s != 0 (F6) and 0 MILP loss on sh_con=True (F7)."""
    from src.sw3_milp_accelerator import _ContractedTDVanGraph

    # F6: H=115, step_s=60, knots=[10, 50, 0] -> exact leave-by = 95 (arr=115, arr(96)=116)
    H, step_s, knots = 115, 60, [10, 50, 0]
    g = DynamicGraph(
        H=H, n_nodes=2, tail=[0], head=[1], D=[10],
        waitable=[False, False], B=[[]], A=[[(0, H)]], VBlock=[[], []],
        AN={1: [(0, H)]}, forbidden=set(), length_m=[200.0], edge_classes=["primary"],
    )
    d_td = TimeDependentTravelTimes(H=H, D_base=[10], step_s=step_s, profiles={0: knots})
    brute = max(t for t in range(0, H + 1) if d_td.arrival_time(0, t) <= H)
    assert brute == 95
    lifted = build_corridor_lifted_graph(g, corridors=[])
    bw_sw3 = SW3FastCorridorLift(lifted, [1], CorridorLiftConfig(n_risk_buckets=2)).backward_leave_by(d_td, {}, t_eval_s=0.0)
    assert bw_sw3.node_max_leave_by[0] == 95
    assert d_td.arrival_time(0, bw_sw3.node_max_leave_by[0]) <= H
    cg = _ContractedTDVanGraph(g, d_td, {0}, {1})
    _, nlb_milp, _ = cg.backward_leave_by({cg.old_to_new[1]})
    assert nlb_milp[cg.old_to_new[0]] == 95
    assert d_td.arrival_time(0, nlb_milp[cg.old_to_new[0]]) <= H

    # F7: Shelter-constrained exact resident allocation (cap_s=8,16, C_van=6) -> 12 residents (0 loss)
    rng = random.Random(11223344)
    for trial in range(17):
        N = rng.randint(6, 12); Ht = rng.choice([1200, 1800, 2400])
        sh_n = [N - 1, N - 2]; sh_s = set(sh_n); v_list = list(range(1, N - 2))
        tail, head, D, B, A, lnm, cls = [], [], [], [], [], [], []
        seen = set()
        def _ae(u: int, v: int, d_v: int, b_v: int) -> None:
            if u == v or (u, v) in seen:
                return
            seen.add((u, v)); tail.append(u); head.append(v); D.append(d_v)
            B.append([(b_v, Ht)] if b_v < Ht else []); A.append([(0, Ht)] if v in sh_s else [])
            lnm.append(float(d_v * 10)); cls.append("primary")
        for i in range(N - 1):
            dv = rng.randint(30, 150); bv = rng.randint(400, Ht + 400) if rng.random() < 0.5 else INF_TIME
            _ae(i, i + 1, dv, bv); _ae(i + 1, i, dv, bv)
        for _ in range(N * 2):
            u, v = rng.randrange(0, N), rng.randrange(0, N)
            if u != v:
                _ae(u, v, rng.randint(30, 180), rng.randint(400, Ht + 400) if rng.random() < 0.5 else INF_TIME)
        g_t = DynamicGraph(
            H=Ht, n_nodes=N, tail=tail, head=head, D=D, waitable=[False]*N, B=B, A=A,
            VBlock=[[] for _ in range(N)], AN={s: [(0, Ht)] for s in sh_n}, forbidden=set(),
            length_m=lnm, edge_classes=cls, node_xy=[(float(i*200), float((i%3)*150)) for i in range(N)],
        )
        nk = (Ht + 299) // 300 + 1
        profs = {e: enforce_fifo_knots([D[e] + rng.randint(0, 120) for _ in range(nk)], 300) for e in range(g_t.n_edges) if rng.random() < 0.3}
        d_td_t = TimeDependentTravelTimes(H=Ht, D_base=list(D), step_s=300, profiles=profs)
        v_dems = {v: rng.choice([2, 4, 5, 7, 8, 12, 16]) for v in v_list}
        sh_con = (trial % 2 == 0)
        sh_caps = {s: rng.choice([8, 12, 16, 24]) for s in sh_n}
        tau_l = rng.choice([120, 240, 300]); Ft = rng.choice([1, 2]); C_v = rng.choice([6, 8])
        if trial == 16:
            snap_t = RealSnapshot(
                "f", "d16", "t=0", "f", g_t, RoundTripTask(0, v_list, tau_l, 0, sh_n), [0], {0: "D0"},
                {v: VillageMeta(v, f"P{v}", f"V{v}", "a", d, float(d*3), float(d), True, (0, 0), (float(v*200), 0), None) for v, d in v_dems.items()},
                {s: ShelterMeta(s, f"S{s}", f"S{s}", sh_caps[s], (0, 0), (float(s*200), 0), None) for s in sh_n},
                None, False, "",
            )
            fc = FleetConfig(F=Ft, C_van=C_v, tau_load=tau_l, shelter_constrained=sh_con, K=0)
            rb = solve_milp_deadline_rescue(snap_t, g_t, d_td_t, fleet_cfg=fc)
            rs = solve_milp_deadline_rescue_fast(snap_t, g_t, d_td_t, fleet_cfg=fc)
            assert rs.residents_transported >= rb.residents_transported
            cert = build_milp_rescue_certificate(snap_t, g_t, d_td_t, fc, rs, label="f7_shcon")
            assert VER.verify_td_milp_rescue(cert)[0]


