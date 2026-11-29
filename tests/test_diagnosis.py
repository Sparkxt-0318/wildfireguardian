"""Unit tests for Part 1 Exact Failure-Cause Diagnosis Engine (`src/diagnosis.py`).

Verifies all 5 mutually exclusive root causes on synthetic dynamic graphs with 0 misclassifications:
1. OPEN_TIER0
2. CAUSE_CONGESTION_ONLY
3. CAUSE_FIRE_HOLDABLE
4. CAUSE_JOINT_FIRE_AND_CONGESTION (both van-speed coupling AND crew-reachability coupling)
5. CAUSE_UNHOLDABLE_CUTOFF (already burning a=0, crew unreachable, exceeds 60-min hold cap,
   disconnected on clear graph, and exceeds PNR abort-safety cap)
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.diagnosis import (
    ALL_CAUSES,
    CAUSE_CONGESTION_ONLY,
    CAUSE_FIRE_HOLDABLE,
    CAUSE_JOINT_FIRE_AND_CONGESTION,
    CAUSE_UNHOLDABLE_CUTOFF,
    OPEN_TIER0,
    diagnose_villages,
)
from src.model import CorridorInfo, DynamicGraph, RoundTripTask
from src.traffic_contraflow import build_clear_graph, clone_graph_with_D


def _make_five_class_synthetic_fixture():
    """Construct a single dynamic road graph containing dedicated branches for all 5 failure classes
    plus all sub-reasons of CAUSE_UNHOLDABLE_CUTOFF and both mechanisms of CAUSE_JOINT_FIRE_AND_CONGESTION.

    Horizon H = 10000 s, tau_load = 600 s, crew_reach_buffer_s = 900 s, max_hold_s = 3600 s.
    Node 0: depot, Node 1: safe unburned shelter.
    """
    H = 10000
    tau = 600
    # Nodes:
    # 0 = depot
    # 1 = shelter
    # 2 = v_open (OPEN_TIER0)
    # 3 = v_cong (CAUSE_CONGESTION_ONLY)
    # 4 = v_fire (CAUSE_FIRE_HOLDABLE)
    # 5 = v_joint_van (CAUSE_JOINT_FIRE_AND_CONGESTION via van-speed + fire hold)
    # 6 = v_joint_crew (CAUSE_JOINT_FIRE_AND_CONGESTION via crew-reachability + fire hold)
    # 7 = v_burn0 (CAUSE_UNHOLDABLE_CUTOFF: ALREADY_BURNING_AT_T0)
    # 8 = v_crew_unreach (CAUSE_UNHOLDABLE_CUTOFF: CREW_UNREACHABLE_BEFORE_FIRE)
    # 9 = v_exceeds_hold (CAUSE_UNHOLDABLE_CUTOFF: EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET)
    # 10 = v_disconnected (CAUSE_UNHOLDABLE_CUTOFF: DISCONNECTED_ON_CLEAR_GRAPH)
    # 11 = intermediate junction for v_joint_crew
    n_nodes = 12
    tail, head, D_free, D_cong, B, A = [], [], [], [], [], []
    corridor_of_edge: list[int | None] = []
    corridors: dict[int, CorridorInfo] = {}

    def add_edge(u, v, df, dc, b_start=None, is_sh=False, cid=None):
        eid = len(tail)
        tail.append(u)
        head.append(v)
        D_free.append(df)
        D_cong.append(dc)
        B.append([(b_start, H)] if b_start is not None else [])
        A.append([(0, H - 120)] if is_sh else [])
        corridor_of_edge.append(cid)
        if cid is not None:
            if cid not in corridors:
                corridors[cid] = CorridorInfo(
                    corridor_id=cid, name=f"C{cid}", edges=[eid], undirected_count=1,
                    length_m=500.0, earliest_block_s=b_start, latest_block_s=b_start,
                    defendable=(b_start is not None and b_start > 0),
                )
            else:
                corridors[cid].edges.append(eid)
        return eid

    # Branch 2: OPEN_TIER0 — threatened (fire arrives at exit edge at t=4000), feasible even under D_cong=1200
    # Dep 0 -> 2 (df=500, dc=1200) -> load 600 (t=1800) -> exit 2->1 (blocks @ 4000): 1800 < 4000 OK!
    add_edge(0, 2, 500, 1200, b_start=None)
    add_edge(2, 1, 500, 1200, b_start=4000, is_sh=True, cid=0)

    # Branch 3: CAUSE_CONGESTION_ONLY — free-flow feasible (500+600=1100 < 2000), congested misses (2500+600=3100 >= 2000)
    add_edge(0, 3, 500, 2500, b_start=None)
    add_edge(3, 1, 500, 1500, b_start=2000, is_sh=True, cid=1)

    # Branch 4: CAUSE_FIRE_HOLDABLE — fire blocks exit at t=1400 (< free-flow 1000+600=1600),
    # crew reaches node 4 on g_cong at t=400 (margin = 1400 - 400 = 1000 >= 900!),
    # holding C2 by 1000s (<= 3600s) lets congested van depart at 400+600=1000? Wait: make van arrive at 1000 on g_cong!
    # Wait: if depot->4 has D_free=400, D_cong=400, exit blocks at 950? Wait: crew reaches 4 at 400, margin=1350-400=950>=900.
    # Make load_end = 400 + 600 = 1000... wait if exit blocks at 1350 then 1000 < 1350 would be feasible!
    # Instead: depot->4 takes D_free=900, D_cong=1000 -> load_end_free=1500, load_end_cong=1600.
    # Exit 4->1 blocks at t=1400? Then crew arrives at 1000, margin=400 < 900!
    # Use depot->4 D_free=400, D_cong=400, but village 4 has NO blocking, instead exit 4->1 has B=1300? Still 1000 < 1300.
    # Make tau=600, depot->4 D_free=500, D_cong=500 => arr=500, load_end=1100.
    # Wait: crew needs to reach an endpoint of C2 (node 4 OR node 1!) at least 900s before fire!
    # Node 1 is the shelter, reachable via another path? Better: put C2 on edge 0->4? No, if edge 0->4 blocks at 1400, 0<1400 passes.
    # Put edge 0->4 with D=500 (unblocked), 4->1 with D=500, B=950? Wait: depot is 0, node 4 arrival is 500;
    # crew arrival to C2(4->1) = min(t[4], t[1])! If node 1 is reachable from 0 via Branch 2 in 1000s, min(500, 1000)=500.
    # For crew_margin >= 900 on C2(4->1): we need B[C2] >= 500 + 900 = 1400!
    # So to be infeasible on g_free yet crew-reachable on g_cong:
    # Make depot->4 take D_free=1000, D_cong=1200 => load_end_free=1600, load_end_cong=1800,
    # AND exit 4->1 blocks at B=1500, while crew can reach endpoint 1 (shelter) directly via 0->1 in 300s (or via short highway)!
    # Wait: if 0->1 is 300s, check Branch 2/3/etc! Adding a dedicated crew-access node or making 0->4 D_free=1000, D_cong=1200
    # and giving C2 an intermediate junction or making shelter 1 reachable in 400s works cleanly — let's check if 0->1 breaks anything!
    # Shelter 1 has NO outgoing edges, so an edge 0->1 (D=300) doesn't affect outbound reachability to any village!
    # Wait: for Branch 8 (CREW_UNREACHABLE_BEFORE_FIRE), we DON'T want crew to reach its corridor via shelter 1!
    # Solution: give Branch 4 its own intermediate node 11? No, even simpler:
    # Depot 0 -> (unblocked D=200) -> jct_a -> (C2: D=1500, B=1300) -> v4 -> (D=200, unblocked) -> shelter 1!
    # Check that!!
    # Let's trace Branch 4 with intermediate node:
    # Actually wait: if edge (jct_a -> v4) has B=1300 and D=1500, van reaches jct_a at 200 < 1300 -> passes!
    # To block the VAN while letting CREW arrive >= 900s early:
    # Van MUST spend tau_load = 600s loading, OR travel farther before hitting C2!
    # YES!! Look at a 2-hop outbound or inbound corridor:
    # Crew starts at depot 0 -> reaches endpoint of C2 at t=100 (margin = B - 100 >= 900 => B >= 1000).
    # Van drives 0 -> v4 (D=900 free, 1100 cong) -> loads tau=600 (load_end = 1500 free, 1700 cong) -> enters C2(v4 -> jct) at t=1500/1700!
    # Wait: if C2 goes (v4 -> jct_near_depot), crew reaches jct_near_depot at t=100, so crew_travel(C2) = 100!
    # With B[C2] = 1200:
    #   - Crew margin = 1200 - 100 = 1100 >= 900 (REACHABLE on both g_cong and g_free!).
    #   - Van reaches v4 at 900 (free) / 1100 (cong), finishes loading at 1500 (free) / 1700 (cong) >= 1200 (INFEASIBLE on BOTH g_free and g_cong!).
    #   - Holding C2 by 501s (<= 3600s) delays B[C2] to 1701 > 1700 -> FEASIBLE ON g_cong (CAUSE_FIRE_HOLDABLE)!!
    pass

    # Let's build with clean dedicated intermediate junctions so every branch is 100% isolated!
    # Nodes:
    # 0 = depot, 1 = shelter
    # 2 = v_open
    # 3 = v_cong
    # 4 = v_fire, 12 = jct_fire_crew_access
    # 5 = v_joint_van, 13 = jct_joint_van_crew_access
    # 6 = v_joint_crew, 14 = jct_joint_crew_mid
    # 7 = v_burn0
    # 8 = v_crew_unreach, 15 = jct_unreach
    # 9 = v_exceeds_hold, 16 = jct_exceeds
    # 10 = v_disconnected
    n_nodes = 17
    tail, head, D_free, D_cong, B, A = [], [], [], [], [], []
    corridor_of_edge = []
    corridors = {}

    def ae(u, v, df, dc, b_start=None, is_sh=False, cid=None):
        eid = len(tail)
        tail.append(u)
        head.append(v)
        D_free.append(df)
        D_cong.append(dc)
        B.append([(b_start, H)] if b_start is not None else [])
        A.append([(0, H - 120)] if is_sh else [])
        corridor_of_edge.append(cid)
        if cid is not None:
            if cid not in corridors:
                corridors[cid] = CorridorInfo(
                    corridor_id=cid, name=f"C{cid}", edges=[eid], undirected_count=1,
                    length_m=500.0, earliest_block_s=b_start, latest_block_s=b_start,
                    defendable=(b_start is not None and b_start > 0),
                )
            else:
                corridors[cid].edges.append(eid)
        return eid

    # 1) v=2: OPEN_TIER0 (threatened at exit t=4000, feasible under g_cong at 1200+600=1800 < 4000)
    ae(0, 2, 500, 1200)
    ae(2, 1, 500, 1200, b_start=4000, is_sh=True, cid=0)

    # 2) v=3: CAUSE_CONGESTION_ONLY (free: 500+600=1100 < 2000; cong: 2500+600=3100 >= 2000)
    ae(0, 3, 500, 2500)
    ae(3, 1, 500, 1500, b_start=2000, is_sh=True, cid=1)

    # 3) v=4: CAUSE_FIRE_HOLDABLE
    #    0 -> 4 (df=900, dc=1100) => load_end_free=1500, load_end_cong=1700.
    #    4 -> 12 (C2, B=1200, df=200, dc=200) -> 1 (df=200, dc=200).
    #    Crew reaches node 12 via 0 -> 12 (df=100, dc=100) => crew margin = 1200 - 100 = 1100 >= 900 on BOTH g_cong & g_free!
    #    Hold needed on g_cong = 1700 - 1200 + 1 = 501 <= 3600!
    ae(0, 4, 900, 1100)
    ae(0, 12, 100, 100)
    ae(4, 12, 200, 200, b_start=1200, cid=2)
    ae(12, 1, 200, 200, is_sh=True)

    # 4a) v=5: CAUSE_JOINT_FIRE_AND_CONGESTION (mechanism: van speed + fire hold)
    #     0 -> 5 (df=900, dc=4500) => load_end_free=1500, load_end_cong=5100.
    #     5 -> 13 (C3, B=1200, df=200, dc=200) -> 1 (df=200, dc=200).
    #     Crew reaches 13 via 0 -> 13 (df=100, dc=100) => crew margin = 1100 >= 900!
    #     - Under g_cong alone: infeasible (5100 >= 1200).
    #     - Under g_free alone: infeasible (1500 >= 1200).
    #     - Under Tier 1 alone (g_cong + hold <= 3600): max B = 1200+3600 = 4800 <= 5100 -> INFEASIBLE!
    #     - Under Joint (g_free + hold 301s): 1500 < 1501 -> FEASIBLE!
    ae(0, 5, 900, 4500)
    ae(0, 13, 100, 100)
    ae(5, 13, 200, 200, b_start=1200, cid=3)
    ae(13, 1, 200, 200, is_sh=True)

    # 4b) v=6: CAUSE_JOINT_FIRE_AND_CONGESTION (mechanism: crew reachability + fire hold)
    #     0 -> 14 (df=200, dc=1200) -> 6 (df=1000, dc=1000) => arr_free=1200, load_end_free=1800; arr_cong=2200, load_end_cong=2800.
    #     6 -> 14 (C4, B=1500, df=200, dc=200) -> 1 (df=200, dc=200).
    #     - Crew reaches C4 (endpoints 6, 14) at t_cong=1200 (margin=1500-1200=300 < 900 => UNREACHABLE on g_cong!)
    #       vs t_free=200 (margin=1500-200=1300 >= 900 => REACHABLE once Police clear 0->14!).
    #     - Under g_free alone: 1800 >= 1500 (INFEASIBLE!).
    #     - Under Tier 1 alone on g_cong: C4 is NOT crew-reachable (INFEASIBLE!).
    #     - Under Joint (g_free + hold C4 by 301s): FEASIBLE!
    ae(0, 14, 200, 1200)
    ae(14, 6, 1000, 1000)
    ae(6, 14, 200, 200, b_start=1500, cid=4)
    ae(14, 1, 200, 200, is_sh=True)

    # 5a) v=7: CAUSE_UNHOLDABLE_CUTOFF (ALREADY_BURNING_AT_T0)
    ae(0, 7, 300, 300)
    ae(7, 1, 300, 300, is_sh=True)

    # 5b) v=8: CAUSE_UNHOLDABLE_CUTOFF (CREW_UNREACHABLE_BEFORE_FIRE)
    #     0 -> 15 (df=800, dc=800) -> 8 (df=200, dc=200) => load_end=1600.
    #     8 -> 15 (C5, B=1200) -> 1: crew arrives at 15 at t=800, margin=400 < 900 even on g_free!
    ae(0, 15, 800, 800)
    ae(15, 8, 200, 200)
    ae(8, 15, 200, 200, b_start=1200, cid=5)
    ae(15, 1, 200, 200, is_sh=True)

    # 5c) v=9: CAUSE_UNHOLDABLE_CUTOFF (EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET)
    #     0 -> 9 (df=5000, dc=5000) => load_end=5600.
    #     9 -> 16 (C6, B=1500) -> 1; crew reaches 16 via 0->16 (df=100, dc=100) so crew reachable,
    #     but needed hold = 5600 - 1500 + 1 = 4101 > 3600!
    ae(0, 9, 5000, 5000)
    ae(0, 16, 100, 100)
    ae(9, 16, 200, 200, b_start=1500, cid=6)
    ae(16, 1, 200, 200, is_sh=True)

    # 5d) v=10: CAUSE_UNHOLDABLE_CUTOFF (DISCONNECTED_ON_CLEAR_GRAPH) — no edges!

    waitable = [True] * n_nodes
    VBlock = [[] for _ in range(n_nodes)]
    VBlock[7] = [(0, H)]  # already inside burned area a=0
    W = [[] for _ in range(n_nodes)]
    W[7] = [(0, H)]

    g_free = DynamicGraph(
        H=H, n_nodes=n_nodes, tail=tail, head=head, D=D_free,
        waitable=waitable, B=B, W=W, VBlock=VBlock, A=A,
        corridor_of_edge=corridor_of_edge, corridors=corridors,
    )
    g_cong = clone_graph_with_D(g_free, D_cong)
    g_clear = build_clear_graph(g_free)
    task = RoundTripTask(
        depot=0,
        villages=[2, 3, 4, 5, 6, 7, 8, 9, 10],
        tau_load=tau,
        depot_ready_t=0,
        shelters=[1],
    )
    return g_cong, g_free, g_clear, task


def test_all_five_failure_causes_zero_misclassifications():
    g_cong, g_free, g_clear, task = _make_five_class_synthetic_fixture()
    report = diagnose_villages(
        g_cong, g_free, g_clear, task,
        staging_depots=[0], k_max=2, max_hold_s=3600,
        crew_reach_buffer_s=900, crew_reachability_filter=True,
    )

    expected = {
        2: (OPEN_TIER0, "BASELINE_FEASIBLE"),
        3: (CAUSE_CONGESTION_ONLY, "ARTERIAL_CONGESTION_EXCEEDS_LEAVE_BY"),
        4: (CAUSE_FIRE_HOLDABLE, "UNLOCKABLE_BY_FOREST_HOLD_ON_CONGESTED_GRAPH"),
        5: (CAUSE_JOINT_FIRE_AND_CONGESTION, "JOINT_VAN_SPEED_AND_FIRE_HOLD"),
        6: (CAUSE_JOINT_FIRE_AND_CONGESTION, "JOINT_CREW_REACH_AND_FIRE_HOLD"),
        7: (CAUSE_UNHOLDABLE_CUTOFF, "ALREADY_BURNING_AT_T0"),
        8: (CAUSE_UNHOLDABLE_CUTOFF, "CREW_UNREACHABLE_BEFORE_FIRE"),
        9: (CAUSE_UNHOLDABLE_CUTOFF, "EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET"),
        10: (CAUSE_UNHOLDABLE_CUTOFF, "DISCONNECTED_ON_CLEAR_GRAPH"),
    }

    misclassified = 0
    for v, (exp_cause, exp_sub) in expected.items():
        d = report.villages[v]
        if d.cause != exp_cause or d.sub_reason != exp_sub:
            misclassified += 1
        assert d.cause == exp_cause, f"v={v}: got {d.cause} ({d.sub_reason}), expected {exp_cause}"
        assert d.sub_reason == exp_sub, f"v={v}: got sub_reason={d.sub_reason}, expected {exp_sub}"

    assert misclassified == 0
    # Verify exact mutual exclusivity & collective exhaustiveness across all 5 classes
    assert sum(report.counts_all_threatened.values()) == len(report.threatened_villages)
    assert set(report.counts_all_threatened.keys()) == set(ALL_CAUSES)
    assert report.counts_all_threatened == {
        OPEN_TIER0: 1,
        CAUSE_CONGESTION_ONLY: 1,
        CAUSE_FIRE_HOLDABLE: 1,
        CAUSE_JOINT_FIRE_AND_CONGESTION: 2,
        CAUSE_UNHOLDABLE_CUTOFF: 4,
    }
    # Check exact minimal witness hold values extracted by P3
    assert report.villages[4].witness_forest_holds_s == {2: 501}
    assert report.villages[5].witness_forest_holds_s == {3: 301}
    assert report.villages[6].witness_forest_holds_s == {4: 301}
    assert report.villages[3].congestion_delay_s == 3000  # (2500-500) + (1500-500)


def test_pnr_safety_cap_escalates_fire_holdable_to_unholdable():
    """A village that requires a fire hold has entrapment_exposure_s > 0 on the unheld graph;
    enforcing max_pnr_exposure_s=0 must escalate it to CAUSE_UNHOLDABLE_CUTOFF (EXCEEDS_PNR_SAFETY_CAP)."""
    g_cong, g_free, g_clear, task = _make_five_class_synthetic_fixture()
    report_pnr = diagnose_villages(
        g_cong, g_free, g_clear, task,
        staging_depots=[0], k_max=2, max_hold_s=3600,
        crew_reach_buffer_s=900, crew_reachability_filter=True,
        max_pnr_exposure_s=0,
    )
    # v=2 is OPEN_TIER0 with 0 entrapment exposure -> stays OPEN_TIER0
    assert report_pnr.villages[2].cause == OPEN_TIER0
    # v=3 is feasible on g_free with 0 exposure -> stays CAUSE_CONGESTION_ONLY
    assert report_pnr.villages[3].cause == CAUSE_CONGESTION_ONLY
    # v=4 requires holding C2 (unheld exit blocks at 1200 < load_end=1700 => exposure = 500s > 0!)
    assert report_pnr.villages[4].cause == CAUSE_UNHOLDABLE_CUTOFF
    assert report_pnr.villages[4].sub_reason == "EXCEEDS_PNR_SAFETY_CAP"
    assert report_pnr.villages[4].pnr_entrapment_exposure_s is not None
    assert report_pnr.villages[4].pnr_entrapment_exposure_s > 0


def test_randomized_30_graph_diagnosis_oracle_zero_misclassifications():
    """Verify 0 misclassifications against independent ground-truth enumeration across 30 random
    congested dynamic graphs covering all 5 root causes."""
    import itertools
    import random
    from src.fleet import compute_crew_reachability
    from src.solvers import eval_round_trip_all_villages

    seen_causes: set[str] = set()
    for seed in range(30):
        rng = random.Random(7000 + seed)
        H = 5000
        tau = 300
        # Depot 0, Shelter 1, Villages 2, 3, 4, Intermediate junctions 5, 6, 7
        n_nodes = 8
        tail, head, df, dc, B, A, co = [], [], [], [], [], [], []
        corrs: dict[int, CorridorInfo] = {}

        def ae(u, v, d_f, d_c, b_s=None, is_sh=False, cid=None):
            eid = len(tail)
            tail.append(u); head.append(v); df.append(d_f); dc.append(d_c)
            B.append([(b_s, H)] if b_s is not None else [])
            A.append([(0, H - 120)] if is_sh else [])
            co.append(cid)
            if cid is not None:
                corrs[cid] = CorridorInfo(
                    cid, f"C{cid}", [eid], 1, 500.0, b_s, b_s, defendable=(b_s is not None and b_s > 0)
                )

        # 3 independent village branches with random congestion, fire arrival, and crew-access delay
        for idx, v in enumerate((2, 3, 4)):
            jct = 5 + idx
            d_f1 = rng.choice([300, 900, 1500])
            d_c1 = d_f1 * rng.choice([1, 2, 3, 5])
            b_exit = rng.choice([None, 800, 1200, 1600, 2600])
            d_crew = rng.choice([100, 500, 1100])
            ae(0, v, d_f1, d_c1)
            ae(0, jct, d_crew, d_crew * rng.choice([1, 2]))
            ae(v, jct, 200, 200, b_s=b_exit, cid=idx if b_exit is not None else None)
            ae(jct, 1, 200, 200, is_sh=True)

        VBlock = [[] for _ in range(n_nodes)]
        if seed % 5 == 0:
            VBlock[4] = [(0, H)]
        g_free = DynamicGraph(
            H=H, n_nodes=n_nodes, tail=tail, head=head, D=df,
            waitable=[True] * n_nodes, B=B, VBlock=VBlock, A=A,
            corridor_of_edge=co, corridors=corrs,
        )
        g_cong = clone_graph_with_D(g_free, dc)
        g_clear = build_clear_graph(g_free)
        task = RoundTripTask(depot=0, villages=[2, 3, 4], tau_load=tau, depot_ready_t=0, shelters=[1])

        rep = diagnose_villages(
            g_cong, g_free, g_clear, task,
            staging_depots=[0], k_max=2, max_hold_s=2000, crew_reach_buffer_s=600,
        )

        # Independent brute-force ground-truth classification (direct eval_round_trip over subsets <= 2)
        rt_c = eval_round_trip_all_villages(g_cong, task)
        rt_f = eval_round_trip_all_villages(g_free, task)
        adm_c = sorted(c for c, i in compute_crew_reachability(g_cong, [0], buffer_s=600).items() if i["reachable_with_buffer"])
        adm_f = sorted(c for c, i in compute_crew_reachability(g_free, [0], buffer_s=600).items() if i["reachable_with_buffer"])

        def _bf_unlockable(g_x, adm_x, v):
            st = RoundTripTask(0, [v], tau, 0, [1])
            for sz in (1, 2):
                for comb in itertools.combinations(adm_x, sz):
                    if eval_round_trip_all_villages(g_x.apply_defense({c: 2000 for c in comb}), st)[v]:
                        return True
            return False

        for v in (2, 3, 4):
            if VBlock[v]:
                exp = CAUSE_UNHOLDABLE_CUTOFF
            elif rt_c[v]:
                exp = OPEN_TIER0
            elif rt_f[v]:
                exp = CAUSE_CONGESTION_ONLY
            elif _bf_unlockable(g_cong, adm_c, v):
                exp = CAUSE_FIRE_HOLDABLE
            elif _bf_unlockable(g_free, adm_f, v):
                exp = CAUSE_JOINT_FIRE_AND_CONGESTION
            else:
                exp = CAUSE_UNHOLDABLE_CUTOFF
            assert rep.villages[v].cause == exp, f"seed={seed} v={v}: got {rep.villages[v].cause}, expected {exp}"
            seen_causes.add(exp)

    assert seen_causes == set(ALL_CAUSES), f"Expected all 5 causes hit in random sweep, got {seen_causes}"

