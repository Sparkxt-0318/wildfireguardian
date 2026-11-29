"""Targeted invariant, oracle, and adversarial verification tests written after Experiment I Part 2
code-level mutation testing exposed 10 test-coverage gaps across core modules.

Each test directly enforces a real mathematical or operational invariant:
1. Reopening interval subtraction on intermediate non-incident inbound edges (solvers).
2. Village hazard VBlock enforcement during assisted loading dwell (solvers).
3. Exact Stage 1 -> Stage 2 pickup-count lock under throughput_first lexicographic MILP (fleet_milp).
4. Exact Stage 0 trapped-village equity priority over higher-throughput open loops (fleet_milp).
5. Post-MILP continuous tail completion hazard & abort-safety validation on fixed-grid runs (fleet_milp).
6. Conservative escape envelope acceleration/early-shift tightening invariant (abort_safety).
7. 10-minute Police arrival safety buffer admissibility filter (traffic_contraflow).
8. Dominating-graph exact multi-trip replay monotonicity preservation (traffic_contraflow).
9. Standalone certificate verifier rejection of forbidden turns in witness routes (verifier).
10. Standalone certificate verifier rejection of fabricated T0 or non-improving T1 <= T0 (verifier).
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.abort_safety import build_conservative_escape_graph, make_abort_trip_filter
from src.certificate import build_coupled_certificate
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from src.fleet import FleetConfig, FleetContext, select_synergy
from src.fleet_milp import MILPDispatcherConfig, _verify_trips_valid_on_graph, solve_exact_fleet_milp
from src.model import INF_TIME, CorridorInfo, DynamicGraph, RoundTripTask
from src.oracle import brute_round_trip_vdep_set
from src.solvers import _baseline_backward_permanent, eval_round_trip_all_villages, solve_p3_parametric
from src.traffic_contraflow import (
    apply_police_contraflow,
    build_congested_graph,
    build_police_corridors,
    estimate_civilian_edge_loads,
    replay_trips_on_dominating_graph,
)
import verify_coupled_certificate as VCC


def test_reopening_intermediate_edge_blocking_subtraction():
    """Verify eval_round_trip_all_villages subtracts transient blocking intervals on intermediate
    inbound edges (not incident to the village) matching pure brute-force BFS."""
    H = 20
    # 0=depot -> 1=village (D=2, open) -> 2=mid (D=2, open) -> 3=shelter (D=2, transiently blocked [5, 11]!)
    # Non-waitable village 1 & mid node 2 force arrival at 2 during [5, 11] to be INFEASIBLE!
    g = DynamicGraph(
        H=H,
        n_nodes=4,
        tail=[0, 1, 2],
        head=[1, 2, 3],
        D=[2, 2, 2],
        waitable=[True, False, False, True],
        B=[[], [], [(5, 11)]],
        A=[[], [], [(0, H)]],
    )
    task = RoundTripTask(depot=0, villages=[1], tau_load=1, depot_ready_t=0, shelters=[3])
    rt = eval_round_trip_all_villages(g, task)[1]
    expanded = {t for a, b in rt for t in range(a, b + 1)}
    brute = brute_round_trip_vdep_set(g, 0, 0, 1, 1, {3})
    assert expanded == brute
    # At vdep=3 -> arrives mid at 5 (blocked on e2 [5,11]!) -> MUST NOT be in expanded!
    assert 3 not in expanded
    assert 9 not in expanded
    # At vdep=10 -> arrives mid at 12 (reopened!) -> arrives shelter at 14 <= 20 -> MUST be feasible!
    assert 10 in expanded


def test_village_dwell_hazard_blocks_loading_permanent_and_general():
    """Verify eval_round_trip_all_villages rejects a village whose hazard VBlock arrives during
    loading dwell even when all incident roads remain unblocked."""
    H = 3000
    # 0=depot -> 1=village (D=400, open) -> 2=shelter (D=400, open)
    # Village 1 itself burns at t=900; van arrives at t=400, tau_load=600 -> load_end=1000 >= 900 -> INFEASIBLE!
    g = DynamicGraph(
        H=H,
        n_nodes=3,
        tail=[0, 1],
        head=[1, 2],
        D=[400, 400],
        waitable=[True, True, True],
        B=[[], []],
        VBlock=[[], [(900, H)], []],
        W=[[], [(899, H)], []],
        A=[[], [(0, H - DWELL_SHELTER_S)]],
    )
    task = RoundTripTask(depot=0, villages=[1], tau_load=600, depot_ready_t=0, shelters=[2])
    assert eval_round_trip_all_villages(g, task)[1] == []
    assert brute_round_trip_vdep_set(g, 0, 0, 1, 600, {2}) == set()


def test_milp_stage1_to_stage2_pickup_lock_preserves_max_pickups():
    """Verify Stage 2 strictly locks Stage 1's optimal pickup count P_star even when sacrificing
    a pickup would increase unique villages served."""
    # F=1 van, C_van=8, tau_load=200, DWELL_SHELTER_S=120, H=2000.
    # Node 0=depot, 1=shelter, 2=near_village (demand=24 -> up to 3 pickups!), 3=far_village (demand=8 -> 1 pickup).
    # Near village round-trip from depot/shelter:
    #   0->2 (100) + load(200) + 2->1 (100) + unload(120) = 520s!
    #   1->2 (100) + load(200) + 2->1 (100) + unload(120) = 520s!
    #   So 3 pickups at near_village finish at 520, 1040, 1560 <= 2000 -> P_star = 3 (1 unique village)!
    # Far village round-trip:
    #   0->3 (550) + load(200) + 3->1 (550) + unload(120) = 1420s!
    #   Visiting far_village + near_village takes 1420 + 520 = 1940 <= 2000 -> 2 pickups, 2 unique villages!
    # Without Stage 1->2 lock (rlb2 == P_star), Stage 2 (W_VILL > max_res) would trade 3 pickups (1 vill)
    # for 2 pickups (2 vills)!!
    H = 2000
    g = DynamicGraph(
        H=H,
        n_nodes=4,
        tail=[0, 2, 1, 0, 3, 1],
        head=[2, 1, 2, 3, 1, 3],
        D=[100, 100, 100, 550, 550, 550],
        waitable=[True] * 4,
        B=[[] for _ in range(6)],
        A=[[(0, H - DWELL_SHELTER_S)] if h == 1 else [] for h in [2, 1, 2, 3, 1, 3]],
        length_m=[1000.0] * 6,
        node_xy=[(0.0, 0.0), (500.0, 0.0), (250.0, 0.0), (5000.0, 0.0)],
    )
    vmeta = {
        2: VillageMeta(2, "v2", "NearHighDem", "S", 24, 240.0, 80.0, False, (0, 0), (250, 0), None),
        3: VillageMeta(3, "v3", "FarSingle", "S", 8, 80.0, 20.0, False, (0, 0), (5000, 0), None),
    }
    smeta = {
        0: ShelterMeta(0, "s0", "Depot", 100, (0, 0), (0, 0), None),
        1: ShelterMeta(1, "s1", "Shelter", 100, (0, 0), (500, 0), None),
    }
    snap = RealSnapshot(
        "syn", "syn_lock", "syn", "syn", g,
        RoundTripTask(0, [2, 3], 200, 0, [1]), [0], {0: "Depot"}, vmeta, smeta, None, False, "syn",
    )
    for sh_con in (False, True):
        hg = solve_p3_parametric(g, snap.task, k=1)
        cfg = FleetConfig(
            F=1, C_van=8, tau_load=200, shelter_constrained=sh_con, K=0,
            crew_reachability_filter=False, dispatcher="milp",
            milp_force_exact_continuous=True, priority_mode="throughput_first",
        )
        ctx = FleetContext(snap, g, hg, cfg, override_threatened_villages=[2, 3])
        assert ctx.baseline_schedule.certified_pickups == 3, (
            f"Stage 1->2 lock broken (sh_con={sh_con}): got {ctx.baseline_schedule.certified_pickups} pickups instead of 3"
        )


def test_milp_stage0_trapped_equity_beats_higher_open_throughput():
    """Verify Stage 0 trapped_equity_first strictly rescues a baseline-trapped village even when
    serving an open nearby village would yield strictly more total pickups."""
    # F=1, H=1600, tau_load=200, DWELL_SHELTER_S=120.
    # Open village 2: 0->2 (100) + 200 + 2->1 (100) + 120 = 520s -> can do 3 pickups (520, 1040, 1560)!
    # Trapped village 3: exit 3->1 blocked at 100s (C0); holding C0 unlocks it, round-trip takes
    #   0->3 (500) + 200 + 3->1 (500) + 120 = 1320s -> only 1 pickup fits in H=1600 (mutually exclusive with >=2 open)!
    H = 1600
    corrs = {0: CorridorInfo(0, "C0", [4], 1, 500.0, 100, 100, defendable=True)}
    g = DynamicGraph(
        H=H,
        n_nodes=4,
        tail=[0, 2, 1, 0, 3, 1],
        head=[2, 1, 2, 3, 1, 3],
        D=[100, 100, 100, 500, 500, 500],
        waitable=[True] * 4,
        B=[[], [], [], [], [(100, H)], []],
        A=[[(0, H - DWELL_SHELTER_S)] if h == 1 else [] for h in [2, 1, 2, 3, 1, 3]],
        length_m=[500.0] * 6,
        corridor_of_edge=[None, None, None, None, 0, None],
        corridors=corrs,
        node_xy=[(0, 0), (500, 0), (250, 0), (4000, 0)],
    )
    vmeta = {
        2: VillageMeta(2, "v2", "OpenFast", "S", 24, 240.0, 80.0, False, (0, 0), (250, 0), None),
        3: VillageMeta(3, "v3", "TrappedSlow", "S", 8, 80.0, 20.0, False, (0, 0), (4000, 0), None),
    }
    smeta = {
        0: ShelterMeta(0, "s0", "Depot", 100, (0, 0), (0, 0), None),
        1: ShelterMeta(1, "s1", "Shelter", 100, (0, 0), (500, 0), None),
    }
    snap = RealSnapshot(
        "syn", "syn_eq", "syn", "syn", g,
        RoundTripTask(0, [2, 3], 200, 0, [1]), [0], {0: "Depot"}, vmeta, smeta, None, False, "syn",
    )
    hg = solve_p3_parametric(g, snap.task, k=1)
    cfg = FleetConfig(
        F=1, C_van=8, tau_load=200, shelter_constrained=False, K=1, max_hold_s=1500,
        crew_reachability_filter=False, dispatcher="milp",
        milp_force_exact_continuous=True, priority_mode="trapped_equity_first",
    )
    ctx = FleetContext(snap, g, hg, cfg, override_threatened_villages=[2, 3])
    assert 3 in ctx.baseline_trapped_villages
    res = select_synergy(ctx)
    assert 3 in res.trapped_villages_rescued, "Stage 0 trapped-equity failed to rescue baseline-trapped village 3!"


def test_tail_completion_enforces_village_hazard_and_abort_safety():
    """Verify _complete_continuous_tail (triggered on fixed-grid >6-village graphs) strictly
    enforces abort_trip_ok_fn on an outbound-checkpoint PNR trap that cannot be pruned upfront
    by village_escape_lb."""
    # 11 nodes: 0=depot, 1=shelter, 2..7 = 6 slow open villages, 8 = fast tail village,
    #           9 = outbound junction jct_u on path 1 -> 9 -> 8!
    # Outbound path from shelter 1 to village 8 goes through junction 9 (1->9 D=50, 9->8 D=50, guarded by held C0 blocking @ 1500s).
    # Village 8 ITSELF has an unheld direct escape 8->1 open through H=3000 (so village_escape_lb[8] = H - 120!).
    # Junction 9's ONLY unheld escape (9->8->1) blocks on unheld g_base at t=1500s!
    # Therefore:
    # - In the fixed-grid MILP (grid_step_s=1200, H=3000), van serves 2 slow villages (2, 3) finishing at tc=2400 (grid),
    #   leaving 600s of continuous-time tail slack [2400, 3000] where slow villages (rt=920s) no longer fit,
    #   while fast village 8 (1->9(50) + 9->8(50) + load(200) + 8->1(50) + unload(120) = 470s) WOULD fit in tail!
    # - At tc=2400, arriving at junction 9 at t=2450 >= 1500 means junction 9 has ZERO unheld escape on g_base ->
    #   ONLY abort_trip_ok_fn inside _complete_continuous_tail catches and rejects this exposed tail trip!
    H = 3000
    n_nodes = 10
    tail, head, D, B, A, c_of_e = [], [], [], [], [], []
    # Direct safe escape 0->1
    tail.append(0); head.append(1); D.append(100); B.append([]); A.append([(0, H - DWELL_SHELTER_S)]); c_of_e.append(None)
    # Slow villages 2..7 (6 villages, demand=8 each): rt = 300 + 200 + 300 + 120 = 920s (rounds to 1200s on grid!)
    for v in range(2, 8):
        tail.extend([0, 1, v]); head.extend([v, v, 1]); D.extend([300, 300, 300])
        B.extend([[], [], []]); A.extend([[], [], [(0, H - DWELL_SHELTER_S)]]); c_of_e.extend([None, None, None])
    # Fast village 8 via junction 9 (ONLY reachable through 9!):
    # 0->9 (D=50), 1->9 (D=50), 9->8 (D=50, held C0 blocks @ 1500s!), 8->1 (D=50, ALWAYS open!)
    e_9_8 = len(tail) + 2
    tail.extend([0, 1, 9, 8]); head.extend([9, 9, 8, 1]); D.extend([50, 50, 50, 50])
    B.extend([[], [], [(1500, H)], []]); A.extend([[], [], [], [(0, H - DWELL_SHELTER_S)]]); c_of_e.extend([None, None, 0, None])

    corrs = {0: CorridorInfo(0, "C0", [e_9_8], 1, 200.0, 1500, 1500, defendable=True)}
    g_base = DynamicGraph(
        H=H, n_nodes=n_nodes, tail=tail, head=head, D=D, waitable=[True] * n_nodes,
        B=B, A=A, length_m=[500.0] * len(tail),
        corridor_of_edge=c_of_e, corridors=corrs, node_xy=[(float(i * 100), 0.0) for i in range(n_nodes)],
    )
    g_def = g_base.apply_defense({0: 2000})  # C0 held to 3500 > H on g_def!
    villages = list(range(2, 9))  # 7 villages > exact_continuous_max_villages=6!
    # Give village 8 demand=24 (up to 3 trips), so after any early trip it STILL has remaining demand in the tail!
    vmeta = {
        v: VillageMeta(v, f"v{v}", f"V{v}", "S", 24 if v == 8 else 8, 80.0, 20.0, False, (0, 0), (v * 100.0, 0.0), None)
        for v in villages
    }
    smeta = {
        0: ShelterMeta(0, "s0", "Depot", 200, (0, 0), (0, 0), None),
        1: ShelterMeta(1, "s1", "Shelter", 200, (0, 0), (100, 0), None),
    }
    snap = RealSnapshot("syn", "syn_tail", "syn", "syn", g_def, RoundTripTask(0, villages, 200, 0, [1]), [0], {0: "Depot"}, vmeta, smeta, None, False, "syn")
    hg = solve_p3_parametric(g_def, snap.task, k=1)
    cfg = FleetConfig(
        F=1, C_van=8, tau_load=200, shelter_constrained=False, K=0,
        crew_reachability_filter=False, dispatcher="milp", milp_grid_step_s=1200,
        milp_force_exact_continuous=False, tail_completion=True,
        abort_safe_filter=True, max_entrapment_exposure_s=0,
    )
    ctx = FleetContext(snap, g_def, hg, cfg, override_threatened_villages=villages)
    abort_ok, v_esc_lb = make_abort_trip_filter(g_base, {1}, villages, max_entrapment_exposure_s=0)
    # Confirm upfront village_escape_lb[8] did NOT prune village 8!
    assert v_esc_lb[8] >= H - DWELL_SHELTER_S - 60
    B_def = [g_def.B[e][0][0] if g_def.B[e] else INF_TIME for e in range(g_def.n_edges)]
    bg = _baseline_backward_permanent(g_def, {1})
    v_lb_all = {v: H - 200 for v in villages}
    trips, _, _, meta = solve_exact_fleet_milp(
        ctx, g_def, B_def, bg, v_lb_all, {},
        cfg_milp=MILPDispatcherConfig(grid_step_s=1200, exact_continuous_max_villages=6),
        abort_trip_ok_fn=abort_ok,
        village_escape_lb=v_esc_lb,
    )
    assert meta["milp_mode"].startswith("exact_grid_")
    assert _verify_trips_valid_on_graph(g_def, B_def, trips)
    for tr in trips:
        # Every single scheduled trip (including tail trips!) MUST satisfy abort_ok (0s exposure on unheld g_base)!
        assert abort_ok(
            tr.start_node, tr.depart_t, tr.outbound_edges, tr.village,
            tr.arrive_village_t, tr.load_end_t, tr.shelter, tr.inbound_edges, tr.arrive_shelter_t
        ), f"Tail scheduled an abort-unsafe trip to village {tr.village} at depart_t={tr.depart_t}!"


def test_conservative_escape_graph_strictly_tightens_accel_and_early_shift():
    """Verify build_conservative_escape_graph strictly tightens blocking onsets by accel_alpha
    and early_shift_s, causing make_abort_trip_filter to reject 2.0x-exposed trips."""
    H = 6000
    g = DynamicGraph(
        H=H, n_nodes=3, tail=[0, 1, 0], head=[1, 2, 2], D=[200, 200, 200],
        waitable=[True] * 3, B=[[], [(2000, H)], []],
        A=[[], [(0, H - DWELL_SHELTER_S)], [(0, H - DWELL_SHELTER_S)]],
        length_m=[500.0] * 3, node_xy=[(0, 0), (500, 0), (1000, 0)],
        edge_names=["e0", "e1", "e2"], reverse_edge=[None] * 3,
    )
    g_env = build_conservative_escape_graph(g, accel_alpha=2.0, early_shift_s=1200, t_now=0)
    # Edge 1 nominal onset=2000 -> min(floor(2000/2.0)=1000, 2000-1200=800) = 800!
    assert g_env.B[1][0][0] == 800, f"Expected conservative onset 800, got {g_env.B[1]}"
    # A trip arriving at village 1 at t=200 and finishing loading at t=900 is safe on nominal (900 < 2000)
    # but MUST be rejected on g_env (900 >= 800)!
    ok_nom, _ = make_abort_trip_filter(g, {2}, [1], max_entrapment_exposure_s=0)
    ok_env, _ = make_abort_trip_filter(g_env, {2}, [1], max_entrapment_exposure_s=0)
    assert ok_nom(0, 0, [(0, 0)], 1, 200, 900, 2, [(1, 900)], 1100) is True
    assert ok_env(0, 0, [(0, 0)], 1, 200, 900, 2, [(1, 900)], 1100) is False


def test_police_corridor_enforces_10min_arrival_safety_buffer():
    """Verify build_police_corridors strictly enforces the 600 s police arrival safety buffer
    before fire onset (rejecting corridors with 0 <= margin < 600 s)."""
    H = 5000
    # 0=depot -> 1 (D=500, open) -> 2 (D=100, fire blocks @ 900s -> margin = 900 - 500 = 400 < 600 -> INADMISSIBLE!)
    # 0=depot -> 3 (D=500, open) -> 4 (D=100, fire blocks @ 1200s -> margin = 1200 - 500 = 700 >= 600 -> ADMISSIBLE!)
    # 2 -> 5=shelter, 4 -> 5=shelter
    g_free = DynamicGraph(
        H=H, n_nodes=6,
        tail=[0, 1, 2, 0, 3, 4],
        head=[1, 2, 5, 3, 4, 5],
        D=[500, 100, 100, 500, 100, 100],
        waitable=[True] * 6,
        B=[[], [(900, H)], [], [], [(1200, H)], []],
        A=[[], [], [(0, H - DWELL_SHELTER_S)], [], [], [(0, H - DWELL_SHELTER_S)]],
        length_m=[5000.0, 1000.0, 1000.0, 5000.0, 1000.0, 1000.0],
        edge_classes=["secondary"] * 6,
        edge_names=["AppA", "TightFireArt", "ExA", "AppB", "SafeFireArt", "ExB"],
        node_xy=[(0, 0), (5000, 0), (6000, 0), (0, 5000), (1000, 5000), (7000, 2500)],
    )
    loads = estimate_civilian_edge_loads(g_free, {1: 2500.0, 3: 2500.0}, [5])
    g_sev, r_sev = build_congested_graph(g_free, loads, stress_level="severe")
    pol_corrs = build_police_corridors(
        g_sev, r_sev.D_free, loads, [0], length_budget_m=1500.0, buffer_s=600,
        peak_congestion_deadline_s=3600, g_approach=g_free,
    )
    by_name = {p.road_names[0]: p for p in pol_corrs.values() if p.road_names}
    assert "TightFireArt" in by_name and "SafeFireArt" in by_name
    assert by_name["TightFireArt"].admissible is False, "Corridor with 400s < 600s fire margin was marked admissible!"
    assert by_name["SafeFireArt"].admissible is True, "Corridor with 700s >= 600s fire margin was marked inadmissible!"


def test_replay_trips_on_dominating_graph_preserves_and_improves_schedule():
    """Verify replay_trips_on_dominating_graph succeeds on a Police-restored dominating graph
    and preserves all pickups while non-increasing arrival times."""
    H = 4000
    g_free = DynamicGraph(
        H=H, n_nodes=3, tail=[0, 1], head=[1, 2], D=[200, 200],
        waitable=[True] * 3, B=[[], []], A=[[], [(0, H - DWELL_SHELTER_S)]],
        length_m=[2000.0, 2000.0], edge_classes=["secondary", "secondary"],
        edge_names=["Art1", "Art2"], node_xy=[(0, 0), (2000, 0), (4000, 0)],
    )
    loads = estimate_civilian_edge_loads(g_free, {1: 2500.0}, [2])
    g_sev, r_sev = build_congested_graph(g_free, loads, stress_level="severe")
    pol_corrs = build_police_corridors(g_sev, r_sev.D_free, loads, [0], length_budget_m=5000.0, buffer_s=600, g_approach=g_free)
    g_pol = apply_police_contraflow(g_sev, r_sev.D_free, pol_corrs, list(pol_corrs.keys()))
    from src.fleet import CertifiedTrip
    t_out = g_sev.D[0]
    t_in = g_sev.D[1]
    tr = CertifiedTrip(
        van_id=0, trip_index=1, start_node=0, depart_t=0, village=1, village_name="V1",
        arrive_village_t=t_out, load_end_t=t_out + 300, depart_village_t=t_out + 300,
        shelter=2, shelter_name="S2", arrive_shelter_t=t_out + 300 + t_in,
        residents_transported=8, outbound_edges=[(0, 0)], inbound_edges=[(1, t_out + 300)],
    )
    rep = replay_trips_on_dominating_graph(g_pol, [tr], tau_load=300)
    assert rep is not None and len(rep) == 1
    assert rep[0].residents_transported == 8
    assert rep[0].arrive_shelter_t <= tr.arrive_shelter_t


def test_verifier_rejects_forbidden_turn_in_witness():
    """Verify verify_coupled_certificate.py rejects a witness route taking a forbidden turn."""
    H = 30
    # 0 -> 1 (e0, D=2) -> 2=village (e1, D=2, FORBIDDEN after e0!)
    # Alternate legal path: 0 -> 3 (e2, D=3) -> 1 (e3, D=2) -> 2 (e1, D=2, legal after e3!)
    # Village 2 -> 4=shelter (e4, D=2, C0 blocks @ 7 -> holds needed for legal path arriving at 7+load 2=9!)
    g = DynamicGraph(
        H=H, n_nodes=5,
        tail=[0, 1, 0, 3, 2],
        head=[1, 2, 3, 1, 4],
        D=[2, 2, 3, 2, 2],
        waitable=[True] * 5,
        forbidden={(0, 1)},
        B=[[], [], [], [], [(8, H)]],
        A=[[], [], [], [], [(0, H)]],
        corridor_of_edge=[None, None, None, None, 0],
        corridors={0: CorridorInfo(0, "C0", [4], 1, 200.0, 8, 8, defendable=True)},
    )
    task = RoundTripTask(depot=0, villages=[2], tau_load=2, depot_ready_t=0, shelters=[4])
    # Legal path arrives at 2 at t=7, load_end=9 >= 8 -> baseline infeasible; hold {0: 2} unlocks!
    cert = build_coupled_certificate(g, task, 2, {0: 2}, is_exact_minimal_delta=True)
    assert VCC.verify_certificate(cert, check_minimality=True)[0] is True

    # Adversarial mutant: replace outbound legs with ILLEGAL forbidden turn e0 -> e1 (0->1->2 arriving t=4)!
    mut = copy.deepcopy(cert)
    mut["defense_claim"]["witness_round_trip"]["outbound_legs"] = [["EDGE", 0, 0, 2], ["EDGE", 1, 2, 4]]
    mut["defense_claim"]["witness_round_trip"]["village_arrive_t"] = 4
    mut["defense_claim"]["witness_round_trip"]["load_start_t"] = 4
    mut["defense_claim"]["witness_round_trip"]["load_end_t"] = 6
    mut["defense_claim"]["witness_round_trip"]["village_depart_t"] = 6
    mut["defense_claim"]["witness_round_trip"]["inbound_legs"] = [["EDGE", 4, 6, 8]]
    mut["defense_claim"]["witness_round_trip"]["shelter_arrive_t"] = 8
    mut["defense_claim"]["unlocked_departure_T1"] = 6
    ok, msgs = VCC.verify_certificate(mut, check_minimality=False)
    assert ok is False, "Verifier accepted a witness route containing a forbidden turn!"
    assert "forbidden turn" in msgs[0].lower()


def test_verifier_rejects_expired_or_nonimproving_leave_by_claims():
    """Verify verify_coupled_certificate.py rejects both a fabricated baseline expires_at_T0
    and a defense witness whose departure T1 <= T0 fails to improve on baseline."""
    H = 30
    # 0 -> 1=village (D=2) -> 2=shelter (D=2, C0 blocks @ 10 -> baseline feasible expiring at exact T0=9!)
    g = DynamicGraph(
        H=H, n_nodes=3, tail=[0, 1], head=[1, 2], D=[2, 2],
        waitable=[True] * 3, B=[[], [(10, H)]], A=[[], [(0, H)]],
        corridor_of_edge=[None, 0],
        corridors={0: CorridorInfo(0, "C0", [1], 1, 200.0, 10, 10, defendable=True)},
    )
    task = RoundTripTask(depot=0, villages=[1], tau_load=2, depot_ready_t=0, shelters=[2])
    # Baseline T0 = 9; holding C0 by 5s extends departure to T1 = 14!
    cert = build_coupled_certificate(g, task, 1, {0: 5}, is_exact_minimal_delta=True, target_vdep=14)
    assert cert["baseline_claim"]["feasible"] is True
    assert cert["baseline_claim"]["expires_at_T0"] == 9
    assert VCC.verify_certificate(cert, check_minimality=True)[0] is True

    # Mutant 1: claim fabricated baseline T0=12 (expired leave-by!) with witness_at_T0=None
    m_t0 = copy.deepcopy(cert)
    m_t0["baseline_claim"]["expires_at_T0"] = 12
    m_t0["baseline_claim"]["witness_at_T0"] = None
    assert VCC.verify_certificate(m_t0, check_minimality=False)[0] is False

    # Mutant 2: defense witness departs at T1=9 == T0 (no improvement over baseline!)
    m_t1 = copy.deepcopy(cert)
    m_t1["defense_claim"]["witness_round_trip"]["village_depart_t"] = 9
    m_t1["defense_claim"]["witness_round_trip"]["inbound_legs"] = [["EDGE", 1, 9, 11]]
    m_t1["defense_claim"]["witness_round_trip"]["shelter_arrive_t"] = 11
    m_t1["defense_claim"]["unlocked_departure_T1"] = 9
    assert VCC.verify_certificate(m_t1, check_minimality=False)[0] is False
