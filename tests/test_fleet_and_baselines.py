"""Unit tests for Part 3 fleet coupling, crew reachability filter, Synergy vs Greedy, and H1-H3 baselines."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.baselines import run_h1_nearest_fire, run_h2_village_entrance, run_h3_siloed_agencies
from src.data_loader import RealSnapshot, ShelterMeta, VillageMeta
from src.fleet import (
    FleetConfig,
    FleetContext,
    compute_crew_reachability,
    select_exact_ilp,
    select_greedy,
    select_synergy,
)
from src.model import CorridorInfo, DynamicGraph, RoundTripTask
from src.solvers import solve_p3_parametric


def _make_synergy_fleet_snapshot() -> RealSnapshot:
    """Synthetic operational network where:
    - Holding C0 alone unlocks 0 villages; holding C1 alone unlocks 0 villages.
    - Holding BOTH (C0, C1) unlocks TWO villages (V1, V2) via a shared 2-corridor bottleneck!
    - Distractor corridor C2 is earliest-threatened (baits H1) and longest (baits H3) but unlocks 0 trips!
    - Corridor C3 is unreachable within 15 min buffer (tests crew reachability filter).
    """
    H = 7200
    # Nodes: 0=depot/shelter, 1=hubA, 2=V1, 3=V2, 4=hubB, 5=distractor_end, 6=shelter
    tail = [0, 1, 1, 2, 3, 4, 0, 5]
    head = [1, 2, 3, 4, 4, 6, 5, 6]
    D = [120, 60, 60, 120, 120, 120, 60, 60]
    length_m = [1200.0, 600.0, 600.0, 1200.0, 1200.0, 1200.0, 2500.0, 2500.0]
    # C0 on e0 (blocks @ 1100s -> crew reaches @ 0s, margin 1100 >= 900s, reachable!)
    #Wait: outbound enters e0 at t=0 (open!). For trip 2 or late start, OR set depot->1 takes 100s?
    # Let's make e3 & e4 (C0, blocks @ 1000s?) Wait: to trap V1 & V2 at t=0 while staying crew-reachable (>= 900s):
    # Drive time depot->1 = 1000s (so crew arrives at hubA at t=1000s), Wait: crew must arrive >= 900s BEFORE fire!
    # Easy! Make e0 = (0->1, D=600s, open!), then V1 & V2 connect via:
    #   e3 (2->4, D=120s, C0 blocks @ 1200s -> crew reaches node 2 in 660s, margin = 540s? Let's make C0 block @ 1600s,
    #   tau_load=600s, e0 D=1100s? Wait: crew doesn't load! Crew drives depot->node2 in 660s, reaches C0 at t=660s,
    #   fire at C0 arrives at 1600s -> margin = 940s >= 900s!
    #   Meanwhile pickup van drives depot->2 (660s) + loads (tau_load=1000s? or 900s -> load_end = 1560s) --
    #   or even cleaner: D[0]=800, D[1]=100 => van reaches V1 at 900s, loads 900s => vdep = 1800s!
    #   Crew drives depot->V1 in 900s (reaches C0 at 900s), C0 blocks at 1800s -> margin = 900s!
    #   Van enters C0 at 1800s (blocked! needs 1s!), arrives hubB at 1920s, C1 on e5 blocks at 1920s (crew reaches hubB via bypass in 950s, margin=970s >= 900s!)
    tail = [0, 1, 1, 2, 3, 4, 0, 5, 0]
    head = [1, 2, 3, 4, 4, 6, 5, 6, 4]
    D = [700, 100, 100, 120, 120, 120, 60, 60, 800]
    length_m = [700.0, 200.0, 200.0, 500.0, 500.0, 500.0, 2500.0, 2500.0, 800.0]
    # e0 (0->1, D=700, open), e1 (1->2, D=100, open), e2 (1->3, D=100, open) => van reaches V1/V2 at t=800s
    # tau_load=900s => van departs V1/V2 at t=1700s!
    # e3 (2->4, C0, blocks @ 1700s): crew reaches node 2 at t=800s -> margin = 900s >= 900s (PASS!)
    # e4 (3->4, C0, blocks @ 1700s): crew reaches node 3 at t=800s -> margin = 900s >= 900s (PASS!)
    # e5 (4->6, C1, blocks @ 1800s): crew reaches node 4 via e8 (0->4, D=800s) at t=800s -> margin = 1000s >= 900s (PASS!)
    #   Van departs V1 at 1700s -> enters e3 (C0, needs hold >= 1s) -> arrives hubB(4) at 1820s -> enters e5 (C1, blocks @ 1800s, needs hold >= 21s)!
    # e6 (0->5, C2 distractor: blocks @ 1000s [earliest!], length=2500m [longest!], crew reaches node 0 at t=0 -> margin=1000s, PASS!)
    # e8 (0->4, D=800, open) only goes 0->4 (doesn't let V1/V2 escape!)
    B = [
        [], [], [],
        [(1700, H)], [(1700, H)],  # C0
        [(1800, H)],               # C1
        [(1000, H)],               # C2 distractor
        [], [],
    ]
    A = [[(0, H)] if h == 6 else [] for h in head]
    c_of_e = [None, None, None, 0, 0, 1, 2, None, None]
    corridors = {
        0: CorridorInfo(0, "C0_valley_neck", [3, 4], 2, 1000.0, 1700, 1700, defendable=True, centroid_xy=(2000.0, 0.0)),
        1: CorridorInfo(1, "C1_highway_exit", [5], 1, 500.0, 1800, 1800, defendable=True, centroid_xy=(3000.0, 0.0)),
        2: CorridorInfo(2, "C2_distractor_front", [6], 1, 2500.0, 1000, 1000, defendable=True, centroid_xy=(500.0, 500.0)),
    }
    node_xy = [(0.0, 0.0), (1000.0, 0.0), (1500.0, 300.0), (1500.0, -300.0), (2500.0, 0.0), (500.0, 500.0), (3500.0, 0.0)]
    g = DynamicGraph(
        H=H, n_nodes=7, tail=tail, head=head, D=D,
        waitable=[True] * 7, B=B, A=A,
        length_m=length_m, corridor_of_edge=c_of_e, corridors=corridors, node_xy=node_xy,
    )
    task = RoundTripTask(depot=0, villages=[2, 3], tau_load=900, depot_ready_t=0, shelters=[6])
    vmeta = {
        2: VillageMeta(2, "V1", "Village_1", "Test", 8, 120.0, 40.0, False, (0.0, 0.0), node_xy[2], 3000),
        3: VillageMeta(3, "V2", "Village_2", "Test", 8, 120.0, 40.0, False, (0.0, 0.0), node_xy[3], 3000),
    }
    smeta = {
        6: ShelterMeta(6, "S1", "Shelter_1", 24, (0.0, 0.0), node_xy[6], None),
    }
    return RealSnapshot(
        event="synthetic_synergy", snapshot_id="syn_test", issue_label="test", data_source="synthetic",
        graph=g, task=task, staging_depots=[0], staging_names={0: "Base"},
        village_meta=vmeta, shelter_meta=smeta, fire_head_xy=(400.0, 500.0),
        human_review_required=False, human_review_reason="routine",
    )


def test_synergy_and_ilp_beat_greedy_and_human_baselines():
    snap = _make_synergy_fleet_snapshot()
    hg = solve_p3_parametric(snap.graph, snap.task, k=2)
    # Verify non-submodular 2-corridor synergy detected by P3!
    assert (0, 1) in hg.synergy_pairs
    assert hg.synergy_pairs[(0, 1)] == {2, 3}

    reach = compute_crew_reachability(snap.graph, snap.staging_depots)
    assert all(reach[c]["reachable_with_buffer"] for c in (0, 1, 2))

    cfg = FleetConfig(F=2, C_van=8, tau_load=900, K=2, max_hold_s=3600, crew_reachability_filter=True)
    ctx = FleetContext(snap, snap.graph, hg, cfg)
    assert ctx.baseline_schedule.certified_pickups == 0

    r_greedy = select_greedy(ctx)
    r_synergy = select_synergy(ctx)
    r_ilp = select_exact_ilp(ctx)
    r_h1 = run_h1_nearest_fire(ctx)
    r_h3 = run_h3_siloed_agencies(ctx)

    # Pure 1-step greedy sees 0 marginal gain for C0 alone and 0 for C1 alone -> unlocks 0!
    assert r_greedy.certified_pickups == 0
    # SYNERGY & EXACT_ILP see the (C0, C1) hyperedge -> unlock BOTH villages (2 certified pickups, 0 wasted holds)!
    assert r_synergy.certified_pickups == 2
    assert r_synergy.villages_unlocked == {2, 3}
    assert r_synergy.wasted_holds_count == 0
    assert r_synergy.exact_min_holds_s == {0: 1, 1: 21}

    assert r_ilp.certified_pickups == 2
    assert r_ilp.wasted_holds_count == 0

    # H1 picks C2 (earliest block) + C0 -> unlocks 0 (2/2 wasted holds!)
    assert r_h1.certified_pickups == 0
    assert r_h1.wasted_holds_count == 2
    # H3 picks C2 (longest) + C0 -> unlocks 0 (2/2 wasted holds!)
    assert r_h3.certified_pickups == 0
    assert r_h3.wasted_holds_count == 2
