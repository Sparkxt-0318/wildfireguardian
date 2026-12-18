"""Unit & Gate Verification Tests for Experiment 11 (`exp11-milp-rescue-and-lag-buffer`).

Covers:
1. Exact time-dependent HiGHS MILP optimality (`solve_td_exact_fleet_milp` vs
   `solve_td_brute_force_multi_trip`) under rising-and-clearing FIFO congestion waves +
   independent edge-by-edge dynamic trip verification (`verify_td_trips_valid`, 0 entrapments).
2. Strict `S4 >= S3` rescue monotonicity under thermal/reserved shortcuts via
   `solve_milp_deadline_rescue` (including a concrete graph where Greedy dips `S4 < S3` while
   MILP stays strictly monotone and `>= Greedy`).
3. Principled two-sided `lag_safety_buffer_s` in Stage A/B (`evaluate_emergency_corridor_gate`):
   blocks both premature positive-lag activation and negative-lag burnout reopening while
   preserving Gangneung-style redundant-network reservation at `lag = 0` and preserving
   default `0.0` Exp 10 backward compatibility.
4. Strict Layer 3 AST decoupling (`src/dynamic_router.py` has zero Layer 1/2 physics imports)
   and frozen-asset integrity vs base commit `2ae1507`.
5. Artifact & hard-gate validation for `results_exp11/*.json` (`G1`, `G2`, `G3`, Part A).
"""
from __future__ import annotations

import ast
import json
import random
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ctm_traffic import TimeDependentTravelTimes, enforce_fifo_knots
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from src.dynamic_router import (
    ExitCorridor,
    RouterConfig,
    __all__ as DR_ALL,
    evaluate_emergency_corridor_gate,
    solve_deadline_aware_rescue,
    solve_milp_deadline_rescue,
)
from src.fleet import FleetConfig
from src.fleet_milp import (
    MILPDispatcherConfig,
    solve_td_brute_force_multi_trip,
    solve_td_exact_fleet_milp,
    verify_td_trips_valid,
)
from src.hazard_interface import EdgeHazardState
from src.model import CorridorInfo, DynamicGraph, RoundTripTask


def _load_random_fleet_snapshot_helper():
    import importlib.util

    spec = importlib.util.spec_from_file_location("_wfg_test_fleet_milp", ROOT / "tests" / "test_fleet_milp.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._make_random_fleet_snapshot


_make_random_fleet_snapshot = _load_random_fleet_snapshot_helper()


def _make_rising_clearing_fifo_td(
    g: DynamicGraph, rng: random.Random, step_s: int = 300, prob: float = 0.70
) -> TimeDependentTravelTimes:
    """Build strictly FIFO time-dependent travel times with non-monotone congestion waves
    (travel duration rises at rush hour and later drops back to free-flow)."""
    H = g.H
    n_k = H // step_s + 1
    profiles: dict[int, list[int]] = {}
    for e in range(g.n_edges):
        if rng.random() < prob:
            d0 = max(1, int(g.D[e]))
            peak_k = rng.randint(1, max(1, n_k - 2))
            mult = rng.uniform(1.4, 2.8)
            raw = [
                int(round(d0 * (1.0 + (mult - 1.0) * max(0.0, 1.0 - abs(k - peak_k) / 2.0))))
                for k in range(n_k)
            ]
            profiles[e] = enforce_fifo_knots(raw, step_s, min_val=d0)
    return TimeDependentTravelTimes(D_base=list(g.D), H=H, step_s=step_s, profiles=profiles)


def _make_relaxation_pair(
    g: DynamicGraph, d_td: TimeDependentTravelTimes, rng: random.Random
) -> tuple[DynamicGraph, TimeDependentTravelTimes]:
    """Create a strictly more favorable `(g_s4, d_td_s4)` representing S4 thermal/reserved
    emergency shortcuts (`B_s4 >= B_s3`, `d_td_s4 <= d_td_s3`, strictly FIFO)."""
    H = g.H
    new_B = []
    for e in range(g.n_edges):
        if g.B[e] and rng.random() < 0.45:
            b0 = g.B[e][0][0]
            b_new = min(H + 1, b0 + rng.randint(200, 700))
            new_B.append([(b_new, H)] if b_new <= H else [])
        else:
            new_B.append(list(g.B[e]))

    g4 = DynamicGraph(
        H=g.H,
        n_nodes=g.n_nodes,
        tail=list(g.tail),
        head=list(g.head),
        D=list(g.D),
        waitable=list(g.waitable),
        forbidden=set(g.forbidden),
        B=new_B,
        W=[list(w) for w in g.W],
        VBlock=[list(vb) for vb in g.VBlock],
        A=[list(a) for a in g.A],
        AN={k: list(v) for k, v in g.AN.items()},
        length_m=list(g.length_m),
        reverse_edge=list(g.reverse_edge),
        corridor_of_edge=list(g.corridor_of_edge),
        corridors=dict(g.corridors),
        node_xy=list(g.node_xy) if g.node_xy else None,
        edge_names=list(g.edge_names) if g.edge_names else None,
        edge_classes=list(g.edge_classes) if g.edge_classes else None,
        source_ways=list(g.source_ways) if g.source_ways else None,
    )

    new_profiles: dict[int, list[int]] = {}
    for e, prof in d_td.profiles.items():
        d0 = max(1, int(g.D[e]))
        if rng.random() < 0.50:
            raw = [max(d0, int(round(d0 + 0.55 * (val - d0)))) for val in prof]
            new_profiles[e] = enforce_fifo_knots(raw, d_td.step_s, min_val=d0)
        else:
            new_profiles[e] = list(prof)
    d4 = TimeDependentTravelTimes(D_base=list(g.D), H=H, step_s=d_td.step_s, profiles=new_profiles)
    return g4, d4


def test_td_milp_exact_optimality_vs_brute_force() -> None:
    """Exact continuous-time TD MILP matches exhaustive brute force on 15 random FIFO graphs
    with rising-and-clearing congestion waves and achieves 0 entrapments."""
    for seed in range(15):
        rng = random.Random(2026 + seed)
        F = 1 if seed < 10 else 2
        H = 2400
        tau = 200
        snap = _make_random_fleet_snapshot(
            rng, n_villages=rng.randint(3, 5), n_shelters=2, n_corridors=2, H=H, tau_load=tau, max_demand=14
        )
        g = snap.graph
        d_td = _make_rising_clearing_fifo_td(g, rng, step_s=300)
        fcfg = FleetConfig(F=F, C_van=8, tau_load=tau, shelter_constrained=False, K=0)

        bf = solve_td_brute_force_multi_trip(snap, g, d_td, fcfg)
        trips, served_vs, res_tot, meta = solve_td_exact_fleet_milp(
            snap,
            g,
            d_td,
            fcfg,
            cfg_milp=MILPDispatcherConfig(force_exact_continuous=True),
            enforce_residents_monotonicity=False,
        )
        assert meta["verified_valid"] is True
        ok_v, errs = verify_td_trips_valid(
            g,
            d_td,
            trips,
            tau_load=tau,
            C_van=8,
            depot_by_van={i: snap.task.depot for i in range(F)},
            depot_ready_t=snap.task.depot_ready_t,
            village_demands={v: snap.village_meta[v].demand_residents for v in snap.task.villages},
        )
        assert ok_v, f"seed={seed}: trip verification failed: {errs}"
        assert (len(trips), len(served_vs), res_tot) == bf[:3], (
            f"seed={seed} F={F}: MILP={(len(trips), len(served_vs), res_tot)} != BF={bf[:3]}"
        )


def test_td_milp_strict_s4_monotonicity_and_beats_greedy() -> None:
    """Across 20 random (S3, S4) relaxation pairs with FIFO time-dependent congestion,
    `solve_milp_deadline_rescue` guarantees `S4 >= S3`, `MILP >= Greedy`, and `0` entrapments."""
    for seed in range(20):
        rng = random.Random(4096 + seed)
        F = 2
        H = 3600
        tau = 200
        snap = _make_random_fleet_snapshot(
            rng, n_villages=rng.randint(4, 6), n_shelters=2, n_corridors=2, H=H, tau_load=tau, max_demand=16
        )
        g3 = snap.graph
        d3 = _make_rising_clearing_fifo_td(g3, rng, step_s=300)
        g4, d4 = _make_relaxation_pair(g3, d3, rng)
        fcfg = FleetConfig(F=F, C_van=8, tau_load=tau, shelter_constrained=False, K=0)

        gr3 = solve_deadline_aware_rescue(snap, g3, d3, fleet_cfg=fcfg)
        gr4 = solve_deadline_aware_rescue(snap, g4, d4, fleet_cfg=fcfg)

        m3 = solve_milp_deadline_rescue(
            snap, g3, d3, fleet_cfg=fcfg, cfg_milp=MILPDispatcherConfig(force_exact_continuous=True)
        )
        m4 = solve_milp_deadline_rescue(
            snap,
            g4,
            d4,
            fleet_cfg=fcfg,
            baseline_incumbent=m3.certified_trips,
            cfg_milp=MILPDispatcherConfig(force_exact_continuous=True),
        )

        assert m3.van_entrapments == 0
        assert m4.van_entrapments == 0
        assert m3.milp_meta.get("independent_cert_ok") is True
        assert m4.milp_meta.get("independent_cert_ok") is True
        # Strict monotonicity S4 >= S3
        assert m4.residents_transported >= m3.residents_transported, (
            f"seed={seed}: MILP S4={m4.residents_transported} < S3={m3.residents_transported}"
        )
        # Under exact continuous-time DDD lexicographic objective (pickups -> unique origins -> residents),
        # MILP dominates or matches Greedy whenever all Greedy trips satisfy +DWELL <= H.
        if all(tr.arrive_shelter_t + DWELL_SHELTER_S <= H for tr in gr3.trips):
            assert (m3.trips_completed, m3.vulnerable_origins_served, m3.residents_transported) >= (
                gr3.trips_completed, gr3.vulnerable_origins_served, gr3.residents_transported
            )
        if all(tr.arrive_shelter_t + DWELL_SHELTER_S <= H for tr in gr4.trips):
            assert (m4.trips_completed, m4.vulnerable_origins_served, m4.residents_transported) >= (
                gr4.trips_completed, gr4.vulnerable_origins_served, gr4.residents_transported
            )


def test_td_milp_eliminates_explicit_greedy_dip_witness() -> None:
    """Explicit witness where opening an S4 thermal shortcut causes greedy urgency dispatch
    to dip (`S4 < S3`), while exact TD MILP remains strictly monotone (`S4 >= S3`)."""
    H = 2600
    tau = 200
    # Nodes: 0=depot/shelter, 1=V_near (dem=16, unthreatened), 2=V_trap (dem=8, early deadline)
    # In S3, V_trap is blocked before van can reach it, so greedy serves V_near twice (16 residents).
    # In S4, V_trap's thermal corridor opens briefly with a long detour (850s each way), luring greedy's
    # 10x threatened-urgency score onto 1 slow trip (8 residents) instead of 2 trips to V_near (16 residents)!
    tail = [0, 1, 0, 2]
    head = [1, 0, 2, 0]
    D = [250, 250, 900, 900]
    B_s3 = [[], [], [(100, H)], [(100, H)]]
    B_s4 = [[], [], [(1500, H)], [(1500, H)]]
    A = [[], [(0, H)], [], [(0, H)]]
    AN = {0: [(0, H)]}
    W = [[(0, H)] for _ in range(3)]
    VB = [[] for _ in range(3)]
    g3 = DynamicGraph(
        H=H, n_nodes=3, tail=tail, head=head, D=D, waitable=[True]*3, forbidden=set(),
        B=B_s3, W=W, VBlock=VB, A=A, AN=AN, length_m=[2500.0, 2500.0, 9000.0, 9000.0],
        reverse_edge=[1, 0, 3, 2], corridor_of_edge=[0, 0, 1, 1],
    )
    g4 = DynamicGraph(
        H=H, n_nodes=3, tail=tail, head=head, D=D, waitable=[True]*3, forbidden=set(),
        B=B_s4, W=W, VBlock=VB, A=A, AN=AN, length_m=[2500.0, 2500.0, 9000.0, 9000.0],
        reverse_edge=[1, 0, 3, 2], corridor_of_edge=[0, 0, 1, 1],
    )
    d3 = TimeDependentTravelTimes(D_base=list(D), H=H, step_s=300, profiles={})
    d4 = TimeDependentTravelTimes(D_base=list(D), H=H, step_s=300, profiles={})

    vmeta = {
        1: VillageMeta(1, "V_near", "Near", "Syn", 16, 40.0, 5.0, False, (0.0, 0.0), (100.0, 0.0), None),
        2: VillageMeta(2, "V_trap", "Trap", "Syn", 8, 40.0, 5.0, False, (0.0, 0.0), (900.0, 0.0), 1500),
    }
    smeta = {0: ShelterMeta(0, "S0", "Shelter0", 1000, (0.0, 0.0), (0.0, 0.0), None)}
    task = RoundTripTask(depot=0, depot_ready_t=0, villages=[1, 2], shelters=[0], tau_load=tau)
    snap = RealSnapshot(
        event="synthetic_dip_witness",
        snapshot_id="syn_dip",
        issue_label="syn_dip",
        data_source="synthetic",
        graph=g3,
        task=task,
        staging_depots=[0],
        staging_names={0: "Depot0"},
        village_meta=vmeta,
        shelter_meta=smeta,
        fire_head_xy=(900.0, 0.0),
        human_review_required=False,
        human_review_reason="synthetic",
    )
    fcfg = FleetConfig(F=1, C_van=8, tau_load=tau, shelter_constrained=False, K=0)

    gr3 = solve_deadline_aware_rescue(snap, g3, d3, fleet_cfg=fcfg)
    gr4 = solve_deadline_aware_rescue(snap, g4, d4, fleet_cfg=fcfg)
    assert gr3.residents_transported == 16
    assert gr4.residents_transported == 8  # Greedy non-monotone dip (-8)!

    m3 = solve_milp_deadline_rescue(
        snap, g3, d3, fleet_cfg=fcfg, cfg_milp=MILPDispatcherConfig(force_exact_continuous=True)
    )
    m4 = solve_milp_deadline_rescue(
        snap, g4, d4, fleet_cfg=fcfg, baseline_incumbent=m3.certified_trips,
        cfg_milp=MILPDispatcherConfig(force_exact_continuous=True),
    )
    assert m3.residents_transported == 16
    assert m4.residents_transported == 16  # Strictly monotone: dip completely eliminated!
    assert m3.van_entrapments == 0 and m4.van_entrapments == 0


def _make_five_corridor_gate_graph() -> tuple[DynamicGraph, list[ExitCorridor], np.ndarray]:
    """Synthetic Gangneung-style redundant 5-corridor graph (1 origin -> 5 parallel exit roads -> 1 shelter)."""
    # Node 0 = origin, Node 1 = shelter; 5 parallel directed edges (0..4) + 5 reverse (5..9)
    tail = [0, 0, 0, 0, 0, 1, 1, 1, 1, 1]
    head = [1, 1, 1, 1, 1, 0, 0, 0, 0, 0]
    D = [120] * 10
    H = 14400
    g = DynamicGraph(
        H=H, n_nodes=2, tail=tail, head=head, D=D, waitable=[True, True], forbidden=set(),
        B=[[] for _ in range(10)], W=[[(0, H)], [(0, H)]], VBlock=[[], []],
        A=[[(0, H)] if h == 1 else [] for h in head], AN={1: [(0, H)]},
        length_m=[1500.0] * 10,
        reverse_edge=[5, 6, 7, 8, 9, 0, 1, 2, 3, 4],
        corridor_of_edge=[0, 1, 2, 3, 4, 0, 1, 2, 3, 4],
        edge_classes=["primary"] * 10,
    )
    corridors = [
        ExitCorridor(
            corridor_id=i,
            name=f"Corridor_{i}",
            edges=(i,),
            reverse_edges=(i + 5,),
            origin_node=0,
            shelter_node=1,
            length_m=1500.0,
            free_flow_s=120,
            bottleneck_cap_vps=0.50,  # 1800 veh/h per corridor
        )
        for i in range(5)
    ]
    base_disallowed = np.zeros(10, dtype=bool)
    return g, corridors, base_disallowed


def test_lag_safety_buffer_stage_ab_behavior_and_gangneung_preservation() -> None:
    """Verify two-sided `lag_safety_buffer_s` blocks premature positive-lag activation and
    negative-lag burnout reopening while preserving redundant-network reservation at lag=0."""
    # Backward-compatible RouterConfig defaults
    cfg_default = RouterConfig()
    assert cfg_default.lag_safety_buffer_s == 0.0
    assert cfg_default.survival_margin_discount == 0.0
    assert cfg_default.strict_in_network_demand is None
    assert "solve_milp_deadline_rescue" in DR_ALL

    g, corridors, base_disallowed = _make_five_corridor_gate_graph()

    def _mk_state(eid: int, t: float, p_civ: float = 0.99, tb: float | None = None) -> EdgeHazardState:
        return EdgeHazardState(
            edge_id=eid,
            t_eval_s=t,
            p_passable_civ=p_civ,
            p_passable_van=0.99,
            p_passable_eng=0.99,
            p_spot=0.0,
            dominant_mechanism="none",
            speed_factor=1.0,
            t_block_est_s=tb,
            telemetry_observed=True,
            requires_human_review=False,
            avoid_band_civ=(0.50 <= p_civ < 0.70),
            speed_factor_van=1.0,
            coarse_uncertainty_only=False,
        )

    # Case 1: Positive-lag over-optimistic t_block_est_s (4 corridors block in 1200s, 1 stays open).
    # Unbuffered (0s) thinks 4 corridors have 1200s open window -> clears 1500 veh -> opens gate!
    # Buffered (1800s) subtracts 1800s -> t_blk_eff = 2400 - 1800 = 600 <= t_eval(1200) -> excludes all 4 -> gate DENIED!
    hz_pos = {
        e: _mk_state(e, 1200.0, p_civ=0.98, tb=(2400.0 if (e % 5) < 4 else None))
        for e in range(10)
    }
    dec_unbuf = evaluate_emergency_corridor_gate(
        g, corridors, hz_pos, [0], [1],
        remaining_demand_veh=1500.0, t_eval_s=1200.0, rem_evac_interval_s=1200.0,
        base_blocked_mask=base_disallowed, lag_safety_buffer_s=0.0,
    )
    dec_buf30 = evaluate_emergency_corridor_gate(
        g, corridors, hz_pos, [0], [1],
        remaining_demand_veh=1500.0, t_eval_s=1200.0, rem_evac_interval_s=1200.0,
        base_blocked_mask=base_disallowed, lag_safety_buffer_s=1800.0,
    )
    assert dec_unbuf.gate_passed is True
    assert dec_buf30.gate_passed is False

    # Case 2: Negative-lag premature burnout reopening (corridors 0..3 were blocked at t=1800s,
    # early-shifted feed claims clear at t=2400s, dt_since_blk = 600s <= 1800s buffer).
    hz_neg = {e: _mk_state(e, 2400.0, p_civ=0.99, tb=None) for e in range(10)}
    last_blk = {0: 1800.0, 1: 1800.0, 2: 1800.0, 3: 1800.0}
    dec_neg_unbuf = evaluate_emergency_corridor_gate(
        g, corridors, hz_neg, [0], [1],
        remaining_demand_veh=1500.0, t_eval_s=2400.0, rem_evac_interval_s=1200.0,
        base_blocked_mask=base_disallowed, lag_safety_buffer_s=0.0,
        corridor_last_blocked_t=last_blk,
    )
    dec_neg_buf30 = evaluate_emergency_corridor_gate(
        g, corridors, hz_neg, [0], [1],
        remaining_demand_veh=1500.0, t_eval_s=2400.0, rem_evac_interval_s=1200.0,
        base_blocked_mask=base_disallowed, lag_safety_buffer_s=1800.0,
        corridor_last_blocked_t=last_blk,
    )
    assert dec_neg_unbuf.gate_passed is True
    assert dec_neg_buf30.gate_passed is False

    # Case 3: Gangneung-style redundant 5-corridor network at lag=0 (all 5 corridors open, no imminent block)
    # Buffered (1800s) PRESERVES legitimate emergency reservation!
    hz_gang = {e: _mk_state(e, 1200.0, p_civ=0.99, tb=None) for e in range(10)}
    dec_gang_buf30 = evaluate_emergency_corridor_gate(
        g, corridors, hz_gang, [0], [1],
        remaining_demand_veh=1500.0, t_eval_s=1200.0, rem_evac_interval_s=1200.0,
        base_blocked_mask=base_disallowed, lag_safety_buffer_s=1800.0,
    )
    assert dec_gang_buf30.gate_passed is True
    assert dec_gang_buf30.remaining_civ_clearance_prob >= 0.90


def test_layer3_ast_decoupling_and_exp11_frozen_assets() -> None:
    """`src/dynamic_router.py` retains zero Layer 1/2 physics imports, and zero frozen assets
    were modified relative to Exp 10 Phase 2 base commit `2ae1507`."""
    tree = ast.parse((ROOT / "src" / "dynamic_router.py").read_text(encoding="utf-8"))
    forbidden = ("pass4", "pass4_v3", "pass4_memory", "spotting_kernel", "korean_fuel_physics", "sat_layers")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for fb in forbidden:
                    assert fb not in alias.name, f"Forbidden import in Layer 3: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            for fb in forbidden:
                assert fb not in node.module, f"Forbidden from-import in Layer 3: {node.module}"

    frozen = [
        "src/pass4.py",
        "src/pass4_memory.py",
        "src/pass4_v3.py",
        "src/ctm_traffic.py",
        "src/hazard_interface.py",
        "data_cache",
        "results",
        "results_exp10",
    ]
    proc = subprocess.run(
        ["git", "diff", "--name-only", "2ae1507", "--", *frozen],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "", f"Frozen Exp 11 assets were modified: {proc.stdout}"


def test_exp11_artifacts_and_hard_gates() -> None:
    """Validate committed Exp 11 Part A & Part B JSON artifacts against frozen hard gates."""
    p_unbuf = ROOT / "results_exp11" / "lag_diagnostic_unbuffered.json"
    p_sum = ROOT / "results_exp11" / "lag_diagnostic_summary.json"
    p_milp = ROOT / "results_exp11" / "milp_rescue_6fire_summary.json"

    if p_unbuf.exists():
        du = json.loads(p_unbuf.read_text(encoding="utf-8"))
        au = du["aggregate_by_buffer"]["unbuffered_0m"]
        assert au["total_cases"] == 72
        assert au["all_invariants_ok"] is True

    if p_sum.exists():
        ds = json.loads(p_sum.read_text(encoding="utf-8"))
        for bn in ("unbuffered_0m", "demand_fix_0m", "buf_15m", "buf_30m", "buf_60m_conf"):
            assert ds["aggregate_by_buffer"][bn]["all_invariants_ok"] is True
            assert ds["aggregate_by_buffer"][bn]["total_cases"] == 72
        # buf_30m eliminates all strict S4 > S3 civilian entrapment regressions across all 72 cases
        b30 = ds["aggregate_by_buffer"]["buf_30m"]
        assert b30["strict_s4_gt_s3_entrapment_cases"] == 0
        assert b30["max_s4_minus_s3_entrapment_veh"] <= 1.0e-6
        # buf_30m preserves Gangneung 2023 lag=0 Oracle reservation 100% (83/96 ticks)
        assert b30["gangneung_lag0_preservation"]["historical_oracle"]["gate_pass_ticks"] == 83
        # buf_60m_conf achieves 0 prem_any and 0 prem_peak across full [-30m, +60m] sweep
        b60 = ds["aggregate_by_buffer"]["buf_60m_conf"]
        assert b60["total_premature_ticks_any"] == 0
        assert b60["total_premature_peak_ticks_chosen"] == 0
        assert b60["strict_s4_gt_s3_entrapment_cases"] == 0

    if p_milp.exists():
        dm = json.loads(p_milp.read_text(encoding="utf-8"))
        ag = dm["aggregate_gates"]
        assert ag["total_pairs"] == 12
        assert ag["G1_all_pass"] is True
        assert ag["G2_all_pass"] is True
        assert ag["milp_s4_lt_s3_dip_pairs"] == 0
        assert ag["G3_all_pass"] is True
        assert ag["milp_1core_max_wall_s"] <= 10.0


def test_universal_stage_ab_mathematical_invariants() -> None:
    """Verify universal graph-topological and mid-transit CTM invariants of Stage A/B buffering
    across multi-basin cuts, post-mobilization in-network vehicles, edge-level burnout cooldowns,
    responder burnout cooldowns, and replanning hold horizons (`gate_hold_horizon_s`)."""
    from src.dynamic_router import DynamicEvacuationRouter, run_strategy_simulation

    def _st(
        eid: int,
        t: float,
        *,
        p_civ: float = 0.99,
        p_van: float | None = None,
        p_eng: float | None = None,
        tb: float | None = None,
    ) -> EdgeHazardState:
        pv = max(p_civ, 0.99 if p_van is None else p_van)
        pe = max(pv, 0.99 if p_eng is None else p_eng)
        return EdgeHazardState(
            edge_id=eid,
            t_eval_s=t,
            p_passable_civ=p_civ,
            p_passable_van=pv,
            p_passable_eng=pe,
            p_spot=0.0,
            dominant_mechanism="none",
            speed_factor=1.0,
            t_block_est_s=tb,
            telemetry_observed=True,
            requires_human_review=False,
            avoid_band_civ=(0.50 <= p_civ < 0.70),
            speed_factor_van=1.0,
            coarse_uncertainty_only=False,
        )

    # Build a 2-basin disconnected-core network sharing Shelter 2:
    # - Basin A (origin 0 -> junction 3):
    #     edge 0: 0 -> 3 (feeder stem, non-corridor)
    #     edge 1: 3 -> 2 (Corridor 0: high-cap arterial 0.80 vps, safe)
    #     edge 2: 3 -> 2 (Corridor 1: secondary 0.40 vps, imminent block at t=1800)
    #     edge 3: 3 -> 2 (unenumerated local backroad bridge, imminent block at t=1800)
    # - Basin B (origin 1 -> Shelter 2):
    #     edges 4, 5, 6: 1 -> 2 (Corridors 2, 3, 4: three redundant safe arterials 0.60 vps)
    # Reverse edges 7..13 (for contraflow / undirected disjointness)
    fwd_tail = [0, 3, 3, 3, 1, 1, 1]
    fwd_head = [3, 2, 2, 2, 2, 2, 2]
    tail = fwd_tail + fwd_head
    head = fwd_head + fwd_tail
    E = len(tail)  # 14
    H = 7200
    rev = [i + 7 for i in range(7)] + [i for i in range(7)]
    classes = [
        "secondary", "motorway", "secondary", "tertiary", "primary", "primary", "primary",
        "secondary", "motorway", "secondary", "tertiary", "primary", "primary", "primary",
    ]
    g = DynamicGraph(
        H=H,
        n_nodes=4,
        tail=tail,
        head=head,
        D=[60] * E,
        waitable=[True] * 4,
        forbidden=set(),
        B=[[(1800, H)] if i in (2, 3) else [] for i in range(E)],
        W=[[(0, H)] for _ in range(4)],
        VBlock=[[] for _ in range(4)],
        A=[[(0, H)] if h == 2 else [] for h in head],
        AN={2: [(0, H)]},
        length_m=[800.0] * E,
        reverse_edge=rev,
        corridor_of_edge=[0] * E,
        edge_classes=classes,
    )
    corridors = [
        ExitCorridor(0, "BasinA_Main_C0", (1,), (8,), 3, 2, 800.0, 60, 0.80),
        ExitCorridor(1, "BasinA_Threat_C1", (2,), (9,), 3, 2, 800.0, 60, 0.40),
        ExitCorridor(2, "BasinB_Hwy_C2", (4,), (11,), 1, 2, 800.0, 60, 0.60),
        ExitCorridor(3, "BasinB_Hwy_C3", (5,), (12,), 1, 2, 800.0, 60, 0.60),
        ExitCorridor(4, "BasinB_Hwy_C4", (6,), (13,), 1, 2, 800.0, 60, 0.60),
    ]
    no_blk = np.zeros(E, dtype=bool)

    # 1. Hole 1 (Multi-basin buffered cut + unenumerated burning backroad bridge):
    # At t = 1200s, Corridor 1 (edge 2) AND unenumerated backroad (edge 3) predict t_blk = 1800s
    # (only 600s margin < 1800s safety buffer), while Basin B's C2/C3/C4 easily clear global demand (500 veh).
    # Unbuffered tie-breaker picks C0 (highest bottleneck_cap_vps = 0.80), stranding Basin A onto C1/edge3!
    # Buffered (1800s) MUST close both C1 and unenumerated edge 3 in Stage B connectivity, VETO C0,
    # and safely reserve one of Basin B's genuinely redundant highways {C2, C3, C4}!
    hz_mb = {
        e: _st(e, 1200.0, p_civ=(0.95 if e in (2, 3) else 1.0), tb=(1800.0 if e in (2, 3) else None))
        for e in range(E)
    }
    dec_mb_unbuf = evaluate_emergency_corridor_gate(
        g, corridors, hz_mb, [0, 1], [2],
        remaining_demand_veh=500.0, t_eval_s=1200.0, rem_evac_interval_s=3600.0,
        base_blocked_mask=no_blk, lag_safety_buffer_s=0.0,
    )
    dec_mb_buf = evaluate_emergency_corridor_gate(
        g, corridors, hz_mb, [0, 1], [2],
        remaining_demand_veh=500.0, t_eval_s=1200.0, rem_evac_interval_s=3600.0,
        base_blocked_mask=no_blk, lag_safety_buffer_s=1800.0,
    )
    assert dec_mb_unbuf.reserved_corridor_id == 0
    assert dec_mb_buf.gate_passed is True
    assert dec_mb_buf.reserved_corridor_id in (2, 3, 4)

    # Also verify Trap 3: even if Basin A's own feeder stem (edge 0) is within the 1800s threat zone,
    # corr_buf_blk still protects Basin A from losing its sole viable trunk C0!
    hz_feeder_threat = dict(hz_mb)
    hz_feeder_threat[0] = _st(0, 1200.0, p_civ=0.85, tb=2400.0)
    dec_feeder_buf = evaluate_emergency_corridor_gate(
        g, corridors, hz_feeder_threat, [0, 1], [2],
        remaining_demand_veh=500.0, t_eval_s=1200.0, rem_evac_interval_s=3600.0,
        base_blocked_mask=no_blk, lag_safety_buffer_s=1800.0,
    )
    assert dec_feeder_buf.reserved_corridor_id in (2, 3, 4)

    # 2. Hole 2 (Post-mobilization active_origins == [] mid-transit CTM vehicle protection):
    # Suppose departure waves completed (active_origins = []), 120 vehicles remain at junction 3
    # (in_network_occupied_nodes = [3]), and edges 2 & 3 are already blocked (or buffered-nonviable).
    # Stage B must NEVER vacuously pass all([]) == True to reserve C0 and trap junction 3!
    dec_midtransit = evaluate_emergency_corridor_gate(
        g, corridors, hz_mb, [], [2],
        remaining_demand_veh=120.0, t_eval_s=4200.0, rem_evac_interval_s=1800.0,
        base_blocked_mask=no_blk, lag_safety_buffer_s=1800.0,
        in_network_occupied_nodes=[3],
    )
    # Note: at t=4200, tb=1800 <= 4200 so edges 2,3 are buffered-blocked while C0,C2,C3,C4 are viable;
    # node 3 must NOT lose C0, so Stage B selects from Basin B {2, 3, 4}.
    assert dec_midtransit.gate_passed is True
    assert dec_midtransit.reserved_corridor_id in (2, 3, 4)

    # Divided-motorway internal-node exemption check:
    # On the 5-corridor redundant graph, vehicles already driving inside Corridor 0
    # (`occupied_nodes_by_corridor={0: [0]}`) do NOT falsely deadlock Corridor 0 from transitioning
    # to reserved when upstream origins can use Corridors 1..4.
    g5, corr5, blk5 = _make_five_corridor_gate_graph()
    hz5_open = {e: _st(e, 3900.0, p_civ=0.99, tb=None) for e in range(10)}
    dec_motorway = evaluate_emergency_corridor_gate(
        g5, corr5, hz5_open, [], [1],
        remaining_demand_veh=300.0, t_eval_s=3900.0, rem_evac_interval_s=1800.0,
        base_blocked_mask=blk5, lag_safety_buffer_s=1800.0,
        occupied_nodes_by_corridor={0: [0]},
    )
    assert dec_motorway.gate_passed is True

    # 3. Hole 3 (Graph-edge burnout cooldown, responder burnout cooldown, & hold_horizon_s):
    # (a) Non-corridor edge burnout cooldown on edge 3 + corridor edge 2 blocked at t=2000, tested at t=2400:
    hz_reopen = {e: _st(e, 2400.0, p_civ=0.99, tb=None) for e in range(E)}
    dec_edge_cd = evaluate_emergency_corridor_gate(
        g, corridors, hz_reopen, [0, 1], [2],
        remaining_demand_veh=500.0, t_eval_s=2400.0, rem_evac_interval_s=3600.0,
        base_blocked_mask=no_blk, lag_safety_buffer_s=1800.0,
        edge_last_blocked_t={2: 2000.0, 3: 2000.0},
    )
    assert dec_edge_cd.reserved_corridor_id in (2, 3, 4)

    # (b) Responder burnout cooldown disqualifies C2 (edge 4) & its contraflow reverse (edge 11)
    # and thermal emergency shortcut (edge 2) when emergency-blocked within buf_s:
    hz_emg = dict(hz_reopen)
    hz_emg[2] = _st(2, 2400.0, p_civ=0.20, p_van=0.85, p_eng=0.90, tb=2000.0)
    dec_emg_cd = evaluate_emergency_corridor_gate(
        g, corridors, hz_emg, [0, 1], [2],
        remaining_demand_veh=500.0, t_eval_s=2400.0, rem_evac_interval_s=3600.0,
        base_blocked_mask=no_blk, lag_safety_buffer_s=1800.0,
        edge_last_blocked_t={2: 2000.0, 3: 2000.0, 4: 100.0},
        edge_last_emg_blocked_t={2: 2000.0, 4: 2000.0, 11: 2000.0},
    )
    assert dec_emg_cd.reserved_corridor_id in (3, 4)
    assert 11 not in dec_emg_cd.contraflow_inbound_edges
    assert 2 not in dec_emg_cd.thermal_emergency_only_edges

    # (c) Replanning hold_horizon_s = 300.0 commitment check:
    # At t = 1200, corridors 0..3 have t_blk = 3200 -> t_blk - 1800 = 1400 > 1200 (passes point-in-time),
    # but 1400 <= 1200 + 300 = 1500 (fails 300s epoch-end hold commitment!).
    hz_hold = {
        e: _st(e, 1200.0, p_civ=0.99, tb=(3200.0 if (e % 5) < 4 else None))
        for e in range(10)
    }
    dec_pt = evaluate_emergency_corridor_gate(
        g5, corr5, hz_hold, [0], [1],
        remaining_demand_veh=200.0, t_eval_s=1200.0, rem_evac_interval_s=1800.0,
        base_blocked_mask=blk5, lag_safety_buffer_s=1800.0, hold_horizon_s=0.0,
    )
    dec_hold = evaluate_emergency_corridor_gate(
        g5, corr5, hz_hold, [0], [1],
        remaining_demand_veh=200.0, t_eval_s=1200.0, rem_evac_interval_s=1800.0,
        base_blocked_mask=blk5, lag_safety_buffer_s=1800.0, hold_horizon_s=300.0,
    )
    assert dec_pt.gate_passed is True
    assert dec_hold.gate_passed is False

    # (d) End-to-end DynamicEvacuationRouter & run_strategy_simulation check across H=7200s (>3600s):
    cfg_hard = RouterConfig(lag_safety_buffer_s=1800.0, gate_hold_horizon_s=300.0)
    assert cfg_hard.effective_strict_in_network_demand is True
    router_s4 = DynamicEvacuationRouter(g, {0: 300.0, 1: 600.0}, [2], strategy="S4", corridors=corridors, cfg=cfg_hard)
    # Tick 1 at t=1800: edges 2 and 3 burn -> recorded in _edge_last_blocked_t; Tick 2 at t=2400: premature burnout reopen
    hz_t1800 = {
        e: _st(e, 1800.0, p_civ=(0.10 if e in (2, 3) else 0.99), tb=(1800.0 if e in (2, 3) else None))
        for e in range(E)
    }
    _ = router_s4.compute_routing_update(1800.0, hz_t1800)
    rep_t2400 = router_s4.compute_routing_update(2400.0, hz_reopen)
    assert rep_t2400.gate_decision is not None
    assert rep_t2400.gate_decision.reserved_corridor_id in (2, 3, 4)

    stream = {
        float(t): {
            e: _st(
                e,
                float(t),
                p_civ=(0.10 if (e in (2, 3) and t >= 1800) else 0.99),
                tb=(2700.0 if e in (2, 3) else None),  # +900s lagged forecast vs true block at 1800s!
            )
            for e in range(E)
        }
        for t in range(0, H + 1, 300)
    }
    res_s3 = run_strategy_simulation(
        g, {0: 720.0, 1: 1440.0}, [2], stream, strategy="S3", corridors=corridors, cfg=cfg_hard
    )
    res_s4 = run_strategy_simulation(
        g, {0: 720.0, 1: 1440.0}, [2], stream, strategy="S4", corridors=corridors, cfg=cfg_hard
    )
    assert res_s3.max_mass_conservation_rel_err < 1.0e-12
    assert res_s4.max_mass_conservation_rel_err < 1.0e-12
    assert res_s4.fifo_violations_civ == 0 and res_s4.fifo_violations_van == 0
    assert res_s4.monotonicity_violations == 0
    assert res_s4.total_simulated_entrapped_vehicles <= res_s3.total_simulated_entrapped_vehicles + 1.0e-6

