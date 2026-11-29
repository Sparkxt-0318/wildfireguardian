"""Unit & verification tests for Experiment II:
1. Macroscopic CTM exact mass conservation (< 1e-9) and backward queue spillback across junctions.
2. Strict integer FIFO travel-time consistency and exact inverse latest_dep_for_arrival.
3. Realistic Police contraflow setup-delay monotonicity (0s <= 600s <= 1200s <= no-police).
4. Exact FIFO time-dependent round-trip & 1-second minimal hold verification vs brute-force.
5. 25-member stochastic fire ensemble bit-for-bit RNG reproducibility & smoke-ring PNR tightening.
6. Standalone stdlib verify_coupled_certificate.py validation & adversarial mutant rejection for
   D_td, smoke-ring PNR, and Part (vi) exp2_physics_ensemble metadata.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import verify_coupled_certificate as VCC
from src.ctm_traffic import (
    EscapeOracleTD,
    TimeDependentTravelTimes,
    analyze_trip_abort_safety_td,
    build_ctm_network,
    enforce_fifo_knots,
    eval_td_round_trip_all_villages,
    exact_min_td_hold_for_corridors,
    is_strictly_fifo_knots,
    reconstruct_td_round_trip_witness,
    run_ctm_simulation,
    solve_p3_prefix_td,
)
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from src.fire_ensemble import (
    compute_smoke_ring_start_by_edge,
    generate_fire_ensemble,
    wilson_ci95,
)
from src.model import CorridorInfo, DynamicGraph, RoundTripTask
from src.traffic_contraflow import PoliceCorridorInfo


def _make_merge_diverge_graph(*, block_exit_b_at: int | None = 1800) -> tuple[DynamicGraph, dict[int, float], list[int]]:
    """Small directed arterial network with BOTH a merge (0,1 -> 2) and a diverge (2 -> 3 -> 4, 2 -> 5 -> 6)
    into two shelters (4, 6), with realistic 400 m segments and heavy evacuation demand."""
    # Nodes: 0 (orig A), 1 (orig B), 2 (merge/diverge junc), 3 (branch 1 mid), 4 (shelter 1), 5 (branch 2 mid), 6 (shelter 2)
    coords = [
        (0.0, 400.0), (0.0, -400.0), (500.0, 0.0),
        (1000.0, 300.0), (1500.0, 300.0),
        (1000.0, -300.0), (1500.0, -300.0),
    ]
    # Undirected bidirectional edges for realism
    pairs = [(0, 2), (1, 2), (2, 3), (3, 4), (2, 5), (5, 6)]
    tail, head, D, lm, rev, ecls = [], [], [], [], [], []
    for u, v in pairs:
        e1 = len(tail)
        tail.append(u); head.append(v); D.append(40); lm.append(500.0); ecls.append("tertiary")
        e2 = len(tail)
        tail.append(v); head.append(u); D.append(40); lm.append(500.0); ecls.append("tertiary")
        rev.extend([e2, e1])

    H = 7200
    B = [[] for _ in range(len(tail))]
    if block_exit_b_at is not None:
        # Fire blocks branch 2 downstream link (5 -> 6, edge index 10) at block_exit_b_at!
        B[10] = [(block_exit_b_at, H)]
        B[11] = [(block_exit_b_at, H)]

    shelters = [4, 6]
    sh_set = set(shelters)
    waitable = [True] * 7
    W = [[] for _ in range(7)]
    VBlock = [[] for _ in range(7)]
    A = [[(0, H - DWELL_SHELTER_S)] if head[e] in sh_set else [] for e in range(len(tail))]
    g = DynamicGraph(
        H=H, n_nodes=7, tail=tail, head=head, D=D, waitable=waitable,
        forbidden=set(), B=B, W=W, VBlock=VBlock, A=A,
        length_m=lm, reverse_edge=rev, node_xy=coords, edge_classes=ecls,
    )
    # Heavy population from villages 0 and 1 (3,000 each -> ~2,727 vehicles total >> 1-lane tertiary capacity 1,224 veh/h!)
    vpop = {0: 3000.0, 1: 3000.0}
    return g, vpop, shelters


def test_ctm_exact_mass_conservation_and_backward_queue_spillback():
    g, vpop, shelters = _make_merge_diverge_graph(block_exit_b_at=1800)
    net = build_ctm_network(g, vpop, shelters, dt_s=15)
    assert len(net.cells) >= 4
    res = run_ctm_simulation(g, net, setup_delay_s=0)

    # 1. Exact mass conservation to machine precision (< 1e-9)
    assert res.max_mass_conservation_rel_err < 1e-9, f"Mass error too large: {res.max_mass_conservation_rel_err}"
    mass_gap = abs(res.total_injected_vehicles - (res.total_arrived_vehicles + res.total_remaining_vehicles))
    assert mass_gap < 0.05, f"Cumulative mass mismatch: {mass_gap}"
    assert res.total_injected_vehicles > 2000.0

    # 2. Genuine backward queue spillback triggered at merge/diverge & fire-blocked link
    assert res.spillback_junction_steps > 20, "Expected substantial backward queue spillback steps"
    assert res.spillback_cells_count >= 2, "Expected backward spillback across >= 2 upstream cells"
    assert res.peak_network_queue_vehicles > 50.0
    assert res.max_travel_time_multiplier > 2.0, "Expected CTM congestion slowdown > 2x on saturated arterial"

    # 3. Every emitted CTM travel-time profile is strictly FIFO
    for e, prof in res.d_td.profiles.items():
        assert is_strictly_fifo_knots(prof, res.d_td.step_s), f"Edge {e} CTM profile violated FIFO!"


def test_ctm_strict_fifo_travel_time_and_inverse_exactness():
    H = 3600
    step_s = 300
    # Adversarial profile with sudden dramatic drop from 900s delay down to 30s delay!
    raw = [30, 150, 900, 30, 30, 600, 120, 45, 30, 30, 30, 30, 30]
    fifo = enforce_fifo_knots(raw, step_s, min_val=30)
    assert is_strictly_fifo_knots(fifo, step_s)
    # Forward projection must prevent a later departure from overtaking the 900s jammed vehicle!
    assert fifo[3] >= 900 - step_s

    d_td = TimeDependentTravelTimes(D_base=[30], H=H, step_s=step_s, profiles={0: fifo})
    # Exhaustively verify strict FIFO on EVERY integer second t in [0, H-1]!
    prev_arr = d_td.arrival_time(0, 0)
    for t in range(1, H + 1):
        arr = d_td.arrival_time(0, t)
        assert arr >= prev_arr, f"FIFO violated at t={t}: arr({t})={arr} < arr({t-1})={prev_arr}"
        prev_arr = arr

    # Exhaustively verify latest_dep_for_arrival matches exact brute-force on sampled & boundary arrival limits!
    for g_arr in list(range(0, 120, 5)) + list(range(500, 1600, 17)) + [H - 1, H]:
        brute = -1
        for t in range(0, min(H, g_arr) + 1):
            if d_td.arrival_time(0, t) <= g_arr:
                brute = t
        fast = d_td.latest_dep_for_arrival(0, g_arr)
        assert fast == brute, f"latest_dep mismatch at max_arr={g_arr}: fast={fast} != brute={brute}"


def test_police_contraflow_setup_delay_physics():
    # Unblocked bottleneck so both shelters stay open and contraflow drains queue cleanly
    g, vpop, shelters = _make_merge_diverge_graph(block_exit_b_at=None)
    # Police corridor covers downstream branch 1 (edges 4, 6 -> 2->3->4) with police_travel_s = 300 s
    pcorrs = {
        0: PoliceCorridorInfo(
            police_id=0, name="Arterial_1", edges=[4, 5, 6, 7], undirected_count=2,
            length_m=1000.0, road_names=["Arterial_1"], road_classes=["tertiary"],
            total_delay_saved_s=200, volume_weighted_delay=1e5, max_vc_ratio=3.0,
            earliest_block_s=None, police_travel_s=300, margin_before_fire_s=None, admissible=True,
        )
    }
    net = build_ctm_network(g, vpop, shelters, dt_s=15, police_corridors=pcorrs)
    r_none = run_ctm_simulation(g, net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=0)
    r_s0 = run_ctm_simulation(g, net, police_corridors=pcorrs, active_police_pids=[0], setup_delay_s=0)
    r_s600 = run_ctm_simulation(g, net, police_corridors=pcorrs, active_police_pids=[0], setup_delay_s=600)
    r_s1200 = run_ctm_simulation(g, net, police_corridors=pcorrs, active_police_pids=[0], setup_delay_s=1200)

    # Contraflow with 0s setup delay drains queue faster than 600s, which beats 1200s, which beats no Police!
    assert r_s0.peak_network_queue_vehicles <= r_s600.peak_network_queue_vehicles + 1.0
    assert r_s600.peak_network_queue_vehicles <= r_s1200.peak_network_queue_vehicles + 1.0
    assert r_s1200.peak_network_queue_vehicles < r_none.peak_network_queue_vehicles
    # Verify travel time on edge 4 at t = 600s: active under setup=0 (t_act=300), NOT YET active under setup=1200 (t_act=1500)!
    assert r_s0.d_td.travel_time(4, 600) <= r_s1200.d_td.travel_time(4, 600)


def test_td_round_trip_and_exact_min_hold_match_bruteforce():
    # Line graph 0 (depot) -> 1 (village) -> 2 (shelter), with time-varying FIFO travel time on edge 1!
    H = 1200
    g = DynamicGraph(
        H=H, n_nodes=3, tail=[0, 1], head=[1, 2], D=[100, 100],
        waitable=[True, True, True], forbidden=set(),
        B=[[], [(220, H)]], W=[[], [], []], VBlock=[[], [], []],
        A=[[], [(0, H - 100)]], length_m=[1000.0, 1000.0],
        corridor_of_edge=[None, 0],
        corridors={0: CorridorInfo(0, "c0", [1], 1, 1000.0, 220, 220)},
    )
    # Edge 1 slows down at t=300..600 (100 -> 250 -> 250 -> 100 -> 100)
    d_td = TimeDependentTravelTimes(D_base=[100, 100], H=H, step_s=300, profiles={1: [100, 250, 250, 100, 100]})
    task = RoundTripTask(depot=0, villages=[1], tau_load=150, depot_ready_t=0, shelters=[2])

    # Baseline: arrives at village at 100, finishes load at 250 >= B[1]=220 -> infeasible!
    rt_base = eval_td_round_trip_all_villages(g, task, d_td)
    assert rt_base[1] == []

    # Exact minimum hold on corridor 0 must be 250 - 220 + 1 = 31 s!
    min_h = exact_min_td_hold_for_corridors(g, task, d_td, 1, (0,), max_hold_s=500)
    assert min_h == {0: 31}, f"Expected exact min hold {{0: 31}}, got {min_h}"

    # Verify witness legs have exact b == a + D_e(a) under time-dependent profile!
    g_def = g.apply_defense(min_h)
    wit = reconstruct_td_round_trip_witness(g_def, task, 1, d_td, prefer_latest_vdep=False)
    assert wit is not None
    assert wit["village_depart_t"] == 250
    e_in, a_in, b_in = wit["inbound_legs"][0][1:]
    assert b_in == a_in + d_td.travel_time(e_in, a_in)
    assert d_td.travel_time(1, 250) > 100  # interpolated mid-ramp between 100 and 250!

    # Also verify P3-Prefix-TD detects corridor 0 unlock!
    hg_td = solve_p3_prefix_td(g, task, d_td, k=2, max_delta=500)
    assert (0,) in hg_td.pareto_unlock_by_village[1]


def test_fire_ensemble_reproducibility_and_smoke_ring_pnr_tightening():
    # Build a synthetic RealSnapshot with 20 nodes and radial fire arrival
    coords = [(float(i * 400), float(j * 400)) for j in range(4) for i in range(5)]
    tail, head, D, lm, rev, ecls = [], [], [], [], [], []
    for j in range(4):
        for i in range(5):
            u = j * 5 + i
            if i + 1 < 5:
                e1 = len(tail); tail.append(u); head.append(u + 1); D.append(40); lm.append(400.0); ecls.append("secondary")
                e2 = len(tail); tail.append(u + 1); head.append(u); D.append(40); lm.append(400.0); ecls.append("secondary")
                rev.extend([e2, e1])
            if j + 1 < 4:
                e1 = len(tail); tail.append(u); head.append(u + 5); D.append(40); lm.append(400.0); ecls.append("secondary")
                e2 = len(tail); tail.append(u + 5); head.append(u); D.append(40); lm.append(400.0); ecls.append("secondary")
                rev.extend([e2, e1])
    H = 7200
    # Fire sweeps from left (x=0) to right (x=1600)
    B = []
    for e in range(len(tail)):
        xm = 0.5 * (coords[tail[e]][0] + coords[head[e]][0])
        if xm <= 1200.0:
            bt = max(60, int(600 + xm * 1.2))
            B.append([(bt, H)])
        else:
            B.append([])
    shelters = [4, 19]
    sh_set = set(shelters)
    waitable = [True] * 20
    VBlock = [[(max(60, int(600 + coords[u][0] * 1.2)), H)] if coords[u][0] <= 1200.0 else [] for u in range(20)]
    W = [[(VBlock[u][0][0] - 1, H)] if VBlock[u] else [] for u in range(20)]
    A = [[(0, H - DWELL_SHELTER_S)] if head[e] in sh_set else [] for e in range(len(tail))]
    g = DynamicGraph(
        H=H, n_nodes=20, tail=tail, head=head, D=D, waitable=waitable,
        forbidden=set(), B=B, W=W, VBlock=VBlock, A=A,
        length_m=lm, reverse_edge=rev, node_xy=coords, edge_classes=ecls,
    )
    task = RoundTripTask(depot=4, villages=[6, 7, 11], tau_load=300, depot_ready_t=0, shelters=shelters)
    vmeta = {v: VillageMeta(v, f"p{v}", f"V{v}", "test", 12, 200.0, 50.0, False, (0.0, 0.0), coords[v], VBlock[v][0][0] if VBlock[v] else None) for v in task.villages}
    smeta = {s: ShelterMeta(s, f"s{s}", f"S{s}", 24, (0.0, 0.0), coords[s], None) for s in shelters}
    snap = RealSnapshot(
        event="camp_fire_2018", snapshot_id="test_synth_ens_01", issue_label="test",
        data_source="synthetic", graph=g, task=task, staging_depots=[4],
        staging_names={4: "Staging"}, village_meta=vmeta, shelter_meta=smeta,
        fire_head_xy=(0.0, 600.0), human_review_required=False, human_review_reason="test",
    )

    # 1. Exact bit-for-bit RNG reproducibility across two independent calls
    _, w1 = generate_fire_ensemble(snap, n_members=25, base_seed=424242)
    _, w2 = generate_fire_ensemble(snap, n_members=25, base_seed=424242)
    assert len(w1) == 25
    for m in range(25):
        assert w1[m].spec == w2[m].spec, f"Member {m} spec not reproducible!"
        assert w1[m].graph.B == w2[m].graph.B, f"Member {m} B[] not reproducible!"
        assert w1[m].smoke_start_by_edge == w2[m].smoke_start_by_edge

    # 2. Smoke-visibility slowdown ring strictly tightens escape leave-by & PNR!
    # Construct a crisp 3-node escape scenario where escape without smoke succeeds at load_end=600,
    # while 50% smoke speed reduction (2x travel time) tightens escape leave-by strictly below load_end!
    g_sm = DynamicGraph(
        H=2000, n_nodes=3, tail=[0, 1, 2], head=[1, 2, 0], D=[100, 100, 100],
        waitable=[True, True, True], forbidden=set(),
        B=[[], [(750, 2000)], [(750, 2000)]], W=[[], [], []],
        VBlock=[[], [], []], A=[[], [(0, 740)], []], length_m=[1000.0, 1000.0, 1000.0],
        node_xy=[(0.0, 0.0), (1000.0, 0.0), (2000.0, 0.0)],
    )
    # Without smoke: village 1 -> shelter 2 takes 100s, shelter closes at 740 -> escape leave-by = 640 >= load_end=600 (full_abort_safe!)
    # With 50% smoke ring starting 900s before flame (t_smoke = max(0, 750-900) = 0): D(1)=200s -> escape leave-by = 540 < 600 (loading PNR=540, exposure=60s!)
    d_clear = TimeDependentTravelTimes(D_base=[100, 100, 100], H=2000, step_s=300)
    sm_map = compute_smoke_ring_start_by_edge(g_sm, 1.0, 0.0, smoke_lead_s=900, smoke_dist_m=500.0)
    assert 1 in sm_map and sm_map[1] == 0
    d_smoke = d_clear.apply_smoke_slowdown(sm_map, speed_factor=0.50)

    or_clear = EscapeOracleTD(g_sm, {2}, d_clear)
    or_smoke = EscapeOracleTD(g_sm, {2}, d_smoke)
    lb_clear = or_clear.escape_leave_by(1)
    lb_smoke = or_smoke.escape_leave_by(1)
    assert lb_clear == 640 and lb_smoke == 540 and lb_smoke < lb_clear

    wit_sm = {
        "depot_depart_t": 0, "village_arrive_t": 100, "load_start_t": 100,
        "load_end_t": 600, "village_depart_t": 600, "shelter_node": 2, "shelter_arrive_t": 700,
        "outbound_legs": [["EDGE", 0, 0, 100]], "inbound_legs": [["EDGE", 1, 600, 700]],
    }
    ab_clear = analyze_trip_abort_safety_td(g_sm, d_clear, g_sm, d_clear, wit_sm, {2})
    ab_smoke = analyze_trip_abort_safety_td(g_sm, d_smoke, g_sm, d_clear, wit_sm, {2})
    assert ab_clear["pnr_phase"] == "full_abort_safe" and ab_clear["entrapment_exposure_s"] == 0
    assert ab_smoke["pnr_phase"] == "loading" and ab_smoke["pnr_abort_hold_s"] == 540 and ab_smoke["entrapment_exposure_s"] == 60


def test_standalone_verifier_exp2_td_smoke_ensemble_and_adversarial_rejection():
    # Build a valid Exp2 certificate with D_td, smoke-tightened PNR, exact 1-s minimality, and Part (vi) metadata
    H = 1200
    g = DynamicGraph(
        H=H, n_nodes=3, tail=[0, 1], head=[1, 2], D=[100, 100],
        waitable=[True, True, True], forbidden=set(),
        B=[[], [(220, H)]], W=[[], [], []], VBlock=[[], [], []],
        A=[[], [(0, H - 100)]], length_m=[1000.0, 1000.0],
        corridor_of_edge=[None, 0],
        corridors={0: CorridorInfo(0, "c0", [1], 1, 1000.0, 220, 220)},
    )
    d_td = TimeDependentTravelTimes(D_base=[100, 100], H=H, step_s=300, profiles={1: [100, 250, 250, 100, 100]})
    task = RoundTripTask(depot=0, villages=[1], tau_load=150, depot_ready_t=0, shelters=[2])
    holds = exact_min_td_hold_for_corridors(g, task, d_td, 1, (0,), max_hold_s=500)
    assert holds == {0: 31}
    g_def = g.apply_defense(holds)
    wit = reconstruct_td_round_trip_witness(g_def, task, 1, d_td, prefer_latest_vdep=False)
    wit["load_start_t"] = wit["village_arrive_t"]
    ab = analyze_trip_abort_safety_td(g, d_td, g_def, d_td, wit, {2})
    ze_r, ze_lo, ze_hi = wilson_ci95(24, 25)

    cert = {
        "schema": "wfg-coupled-defense-cert-v1",
        "graph": {
            "H": H, "n_nodes": 3,
            "edges": [[0, 1, 100], [1, 2, 100]],
            "D_free": [100, 100],
            "D_td": d_td.to_cert_dict(),
            "waitable": [True, True, True],
            "forbidden": [],
            "B": {"1": [[220, H]]},
            "W": {}, "VBlock": {},
            "A": {"1": [[0, H - 100]]},
            "AN": {},
            "corridors": {"0": [1]},
        },
        "task": {"depot": 0, "depot_ready_t": 0, "village": 1, "tau_load": 150, "shelters": [2]},
        "baseline_claim": {"feasible": False, "expires_at_T0": None, "witness_at_T0": None},
        "defense_claim": {
            "corridor_holds": {"0": 31},
            "is_exact_minimal_delta": True,
            "unlocked_departure_T1": wit["village_depart_t"],
            "witness_round_trip": wit,
        },
        "abort_safety": ab,
        "exp2_physics_ensemble": {
            "ctm_traffic": {
                "dt_s": 15, "setup_delay_s": 600, "n_cells": 2,
                "max_mass_conservation_rel_err": 1.2e-14,
            },
            "smoke_ring": {"smoke_speed_factor": 0.50, "smoke_lead_s": 900, "smoke_dist_m": 500.0},
            "ensemble_certification": {
                "n_members": 25, "zero_entrapment_worlds": 24, "crew_reachable_worlds": 25,
                "zero_entrapment_rate": ze_r, "zero_entrapment_ci95": [ze_lo, ze_hi],
            },
        },
    }

    ok, msgs = VCC.verify_certificate(cert, check_minimality=True)
    assert ok, f"Valid Exp2 D_td certificate rejected: {msgs}"
    assert any("PASS (vi)" in m for m in msgs)

    # Adversarial Mutant 1: Non-FIFO D_td profile (drops by 400s over step_s=300s!)
    m1 = copy.deepcopy(cert)
    m1["graph"]["D_td"]["profiles"]["1"] = [500, 50, 50, 50, 50]
    ok1, _ = VCC.verify_certificate(m1, check_minimality=True)
    assert not ok1, "Verifier failed to reject non-FIFO D_td profile!"

    # Adversarial Mutant 2: Witness uses static D_free duration instead of D_td(a)
    m2 = copy.deepcopy(cert)
    m2["defense_claim"]["witness_round_trip"]["inbound_legs"][0][3] = 350
    m2["defense_claim"]["witness_round_trip"]["shelter_arrive_t"] = 350
    ok2, _ = VCC.verify_certificate(m2, check_minimality=True)
    assert not ok2, "Verifier failed to reject witness ignoring time-dependent D_td(a)!"

    # Adversarial Mutant 3: Forged full_abort_safe claim ignoring unheld PNR under D_td
    m3 = copy.deepcopy(cert)
    m3["abort_safety"]["pnr_phase"] = "full_abort_safe"
    m3["abort_safety"]["pnr_abort_hold_s"] = wit["load_end_t"]
    m3["abort_safety"]["entrapment_exposure_s"] = 0
    ok3, _ = VCC.verify_certificate(m3, check_minimality=True)
    assert not ok3, "Verifier failed to reject forged full_abort_safe PNR claim!"

    # Adversarial Mutant 4: CTM mass conservation error exceeds 1e-6
    m4 = copy.deepcopy(cert)
    m4["exp2_physics_ensemble"]["ctm_traffic"]["max_mass_conservation_rel_err"] = 5e-4
    ok4, _ = VCC.verify_certificate(m4, check_minimality=True)
    assert not ok4, "Verifier failed to reject mass conservation violation!"

    # Adversarial Mutant 5: Inconsistent ensemble Wilson rate/CI
    m5 = copy.deepcopy(cert)
    m5["exp2_physics_ensemble"]["ensemble_certification"]["zero_entrapment_rate"] = 1.0
    ok5, _ = VCC.verify_certificate(m5, check_minimality=True)
    assert not ok5, "Verifier failed to reject forged ensemble rate!"
