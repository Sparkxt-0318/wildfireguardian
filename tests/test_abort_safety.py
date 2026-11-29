"""Unit and adversarial verification tests for Part 3: Abort-Safe / Point-of-No-Return (PNR)
Certification and Rolling-Horizon Surprise-Reality Simulation."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.abort_safety import (
    EscapeOracle,
    analyze_trip_abort_safety,
    build_conservative_escape_graph,
    build_hold_collapse_graph,
    build_post_shock_accel_graph,
    build_surprise_block_graph,
    make_abort_trip_filter,
    run_rolling_horizon_comparison,
)
from src.certificate import build_coupled_certificate
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from src.fleet import FleetConfig, FleetContext
from src.model import CorridorInfo, DynamicGraph, RoundTripTask
from src.solvers import solve_p3_parametric
import verify_coupled_certificate as VCC


def _make_pnr_phase_graph(*, phase_kind: str) -> tuple[DynamicGraph, RoundTripTask, dict[int, int]]:
    """Build targeted graphs exercising each exact PNR phase:
    - 'loading': village reachable & escapable upon arrival (t=200), unheld escape expires mid-loading (t=500 < load_end=800),
      while held corridor C0 unlocks departure at t=800 -> pnr_phase='loading', pnr_abort_hold_s=500, exposure=300s.
    - 'outbound': depot (0) -> junction J (1, t=200) -> village V (2, t=400); J has an unheld escape road to shelter S (3)
      open past t=200, while V's ONLY exit is held corridor C0 blocking at t=300 (before V arrival t=400!) ->
      pnr_phase='outbound', pnr_node=1, pnr_abort_hold_s=200, exposure=800s (load_end=1000).
    - 'full_abort_safe': outbound uses held corridor C0 (0->1, blocks at t=100? Wait: departs 0, arrives V=1 at t=200, wait:
      use depot->J(0->1, D=200), J->V(1->2, D=200, C0 blocks at 150s -> hold 100s unlocks arrival at V=400);
      V has an UNHELD escape road V->S open until t=2000 >= load_end=1000! Wait: depot 0 has escape to S, J has escape to S,
      V has escape to S at load_end=1000 -> pnr_phase='full_abort_safe', pnr_abort_hold_s=1000, exposure=0s!
    - 'immediate_exposure': depot (0) has NO unheld escape at t=0 (only held corridor C0 exits depot 0->V->S) ->
      pnr_phase='immediate_exposure', pnr_abort_hold_s=None, exposure=load_end.
    """
    H = 4000
    if phase_kind == "loading":
        # 0=depot, 1=village, 2=shelter
        # e0: 0->1 (D=200, open)
        # e1: 1->2 (D=200, held C0 blocks @ 501s -> unheld escape from V valid through 500s, fails @ 501s!)
        # e2: 0->2 (D=200, open -> depot safe)
        tail = [0, 1, 0]
        head = [1, 2, 2]
        D = [200, 200, 200]
        B = [[], [(501, H)], []]
        A = [[(0, H - DWELL_SHELTER_S)] if h == 2 else [] for h in head]
        corridors = {0: CorridorInfo(0, "C0_loading", [1], 1, 500.0, 501, 501, defendable=True)}
        g = DynamicGraph(H=H, n_nodes=3, tail=tail, head=head, D=D, waitable=[True] * 3, B=B, A=A,
                         length_m=[500.0] * 3, corridor_of_edge=[None, 0, None], corridors=corridors)
        task = RoundTripTask(depot=0, villages=[1], tau_load=600, depot_ready_t=0, shelters=[2])
        # Arrive V @ 200, load_end = 800; C0 needs hold >= 300 (501 + 300 = 801 > 800) -> exact Delta_t* = 300!
        return g, task, {0: 300}

    if phase_kind == "outbound":
        # 0=depot, 1=junction J, 2=village V, 3=shelter S
        # e0: 0->1 (D=200, open)
        # e1: 1->2 (D=200, open)
        # e2: 1->3 (D=200, open -> J escapable!)
        # e3: 0->3 (D=200, open -> depot escapable!)
        # e4: 2->3 (D=200, C0 blocks @ 300s -> V NOT escapable upon arrival at t=400!)
        tail = [0, 1, 1, 0, 2]
        head = [1, 2, 3, 3, 3]
        D = [200, 200, 200, 200, 200]
        B = [[], [], [], [], [(300, H)]]
        A = [[(0, H - DWELL_SHELTER_S)] if h == 3 else [] for h in head]
        corridors = {0: CorridorInfo(0, "C0_outbound_pnr", [4], 1, 500.0, 300, 300, defendable=True)}
        g = DynamicGraph(H=H, n_nodes=4, tail=tail, head=head, D=D, waitable=[True] * 4, B=B, A=A,
                         length_m=[500.0] * 5, corridor_of_edge=[None, None, None, None, 0], corridors=corridors)
        task = RoundTripTask(depot=0, villages=[2], tau_load=600, depot_ready_t=0, shelters=[3])
        # Arrive V @ 400, load_end = 1000; C0 blocks @ 300 -> exact Delta_t* = 701 (300 + 701 = 1001 > 1000)
        return g, task, {0: 701}

    if phase_kind == "full_abort_safe":
        # 0=depot, 1=junction J, 2=village V, 3=shelter S
        # Outbound J->V (e1) is held C0 (blocks @ 150s); depot, J, and V ALL have unheld escape roads to S!
        tail = [0, 1, 0, 1, 2]
        head = [1, 2, 3, 3, 3]
        D = [200, 200, 200, 200, 200]
        B = [[], [(150, H)], [], [], []]  # e1 (1->2) blocks @ 150 before van reaches J @ 200!
        A = [[(0, H - DWELL_SHELTER_S)] if h == 3 else [] for h in head]
        corridors = {0: CorridorInfo(0, "C0_outbound_only", [1], 1, 500.0, 150, 150, defendable=True)}
        g = DynamicGraph(H=H, n_nodes=4, tail=tail, head=head, D=D, waitable=[True] * 4, B=B, A=A,
                         length_m=[500.0] * 5, corridor_of_edge=[None, 0, None, None, None], corridors=corridors)
        task = RoundTripTask(depot=0, villages=[2], tau_load=600, depot_ready_t=0, shelters=[3])
        # Van reaches J @ 200, enters e1 @ 200 -> needs hold 51 (150+51=201 > 200); V->S is ALWAYS open!
        return g, task, {0: 51}

    # immediate_exposure: depot 0's ONLY outgoing edge is e0 (0->1, C0 blocks @ 1s -> wait, depot_ready_t=100, blocks @ 50s!)
    tail = [0, 1]
    head = [1, 2]
    D = [200, 200]
    B = [[(50, H)], []]
    A = [[(0, H - DWELL_SHELTER_S)] if h == 2 else [] for h in head]
    corridors = {0: CorridorInfo(0, "C0_depot_exit", [0], 1, 500.0, 50, 50, defendable=True)}
    g = DynamicGraph(H=H, n_nodes=3, tail=tail, head=head, D=D, waitable=[True] * 3, B=B, A=A,
                     length_m=[500.0] * 2, corridor_of_edge=[0, None], corridors=corridors)
    task = RoundTripTask(depot=0, villages=[1], tau_load=600, depot_ready_t=100, shelters=[2])
    # Departs depot @ 100 over C0 (blocks @ 50 -> needs hold 51); at t=100 on unheld g0, depot 0 has NO escape!
    return g, task, {0: 51}


def test_pnr_all_four_phases_and_standalone_verification():
    """Verify exact PNR computation AND standalone stdlib-only certificate verification across all 4 phases."""
    # 1. Loading phase PNR
    g_l, t_l, h_l = _make_pnr_phase_graph(phase_kind="loading")
    cert_l = build_coupled_certificate(g_l, t_l, 1, h_l, include_abort_safety=True)
    ab_l = cert_l["abort_safety"]
    assert ab_l["pnr_phase"] == "loading"
    assert ab_l["pnr_node"] == 1
    assert ab_l["pnr_abort_hold_s"] == 500
    assert ab_l["entrapment_exposure_s"] == 300
    assert ab_l["abort_shelter_node"] == 2
    ok_l, msgs_l = VCC.verify_certificate(cert_l)
    assert ok_l, msgs_l
    assert any("PASS (iv)" in m for m in msgs_l)

    # 2. Outbound phase PNR
    g_o, t_o, h_o = _make_pnr_phase_graph(phase_kind="outbound")
    cert_o = build_coupled_certificate(g_o, t_o, 2, h_o, include_abort_safety=True)
    ab_o = cert_o["abort_safety"]
    assert ab_o["pnr_phase"] == "outbound"
    assert ab_o["pnr_node"] == 1
    assert ab_o["pnr_checkpoint_idx"] == 1
    assert ab_o["pnr_abort_hold_s"] == 200
    assert ab_o["entrapment_exposure_s"] == 800
    ok_o, msgs_o = VCC.verify_certificate(cert_o)
    assert ok_o, msgs_o
    assert any("PASS (iv)" in m for m in msgs_o)

    # 3. Full abort-safe phase PNR
    g_f, t_f, h_f = _make_pnr_phase_graph(phase_kind="full_abort_safe")
    cert_f = build_coupled_certificate(g_f, t_f, 2, h_f, include_abort_safety=True)
    ab_f = cert_f["abort_safety"]
    assert ab_f["pnr_phase"] == "full_abort_safe"
    assert ab_f["pnr_abort_hold_s"] == 1000
    assert ab_f["entrapment_exposure_s"] == 0
    ok_f, msgs_f = VCC.verify_certificate(cert_f)
    assert ok_f, msgs_f
    assert any("PASS (iv)" in m for m in msgs_f)

    # 4. Immediate exposure phase PNR
    g_i, t_i, h_i = _make_pnr_phase_graph(phase_kind="immediate_exposure")
    cert_i = build_coupled_certificate(g_i, t_i, 1, h_i, include_abort_safety=True)
    ab_i = cert_i["abort_safety"]
    assert ab_i["pnr_phase"] == "immediate_exposure"
    assert ab_i["pnr_abort_hold_s"] is None
    assert ab_i["entrapment_exposure_s"] == 800
    ok_i, msgs_i = VCC.verify_certificate(cert_i)
    assert ok_i, msgs_i
    assert any("PASS (iv)" in m for m in msgs_i)


def test_adversarial_abort_safety_mutants_rejected():
    """Verify standalone verifier REJECTS every adversarial abort_safety mutant."""
    g_l, t_l, h_l = _make_pnr_phase_graph(phase_kind="loading")
    cert_l = build_coupled_certificate(g_l, t_l, 1, h_l, include_abort_safety=True)
    assert VCC.verify_certificate(cert_l)[0] is True

    # Mutant A: abort witness departs at t=501 (traverses held corridor past unheld block 501!)
    mut_a = copy.deepcopy(cert_l)
    mut_a["abort_safety"]["pnr_abort_hold_s"] = 501
    mut_a["abort_safety"]["entrapment_exposure_s"] = 299
    mut_a["abort_safety"]["abort_witness_legs"] = [["EDGE", 1, 501, 701]]
    mut_a["abort_safety"]["abort_shelter_arrive_t"] = 701
    ok_a, _ = VCC.verify_certificate(mut_a)
    assert ok_a is False

    # Mutant B: non-tight loading PNR claimed 1 second too early (499 instead of 500 -> 500 still escapable!)
    mut_b = copy.deepcopy(cert_l)
    mut_b["abort_safety"]["pnr_abort_hold_s"] = 499
    mut_b["abort_safety"]["entrapment_exposure_s"] = 301
    mut_b["abort_safety"]["abort_witness_legs"] = [["EDGE", 1, 499, 699]]
    mut_b["abort_safety"]["abort_shelter_arrive_t"] = 699
    ok_b, msgs_b = VCC.verify_certificate(mut_b)
    assert ok_b is False
    assert "not tight" in msgs_b[0]

    # Mutant C: fake full_abort_safe claimed on exposed loading trip
    mut_c = copy.deepcopy(cert_l)
    mut_c["abort_safety"]["pnr_phase"] = "full_abort_safe"
    mut_c["abort_safety"]["pnr_abort_hold_s"] = 800
    mut_c["abort_safety"]["entrapment_exposure_s"] = 0
    mut_c["abort_safety"]["abort_witness_legs"] = [["EDGE", 1, 800, 1000]]
    ok_c, _ = VCC.verify_certificate(mut_c)
    assert ok_c is False

    # Mutant D: outbound PNR claimed 1 checkpoint too early (depot 0 instead of junction 1!)
    g_o, t_o, h_o = _make_pnr_phase_graph(phase_kind="outbound")
    cert_o = build_coupled_certificate(g_o, t_o, 2, h_o, include_abort_safety=True)
    mut_d = copy.deepcopy(cert_o)
    mut_d["abort_safety"]["pnr_checkpoint_idx"] = 0
    mut_d["abort_safety"]["pnr_node"] = 0
    mut_d["abort_safety"]["pnr_abort_hold_s"] = 0
    mut_d["abort_safety"]["entrapment_exposure_s"] = 1000
    mut_d["abort_safety"]["abort_witness_legs"] = [["EDGE", 3, 0, 200]]
    mut_d["abort_safety"]["abort_shelter_node"] = 3
    mut_d["abort_safety"]["abort_shelter_arrive_t"] = 200
    ok_d, msgs_d = VCC.verify_certificate(mut_d)
    assert ok_d is False
    assert "not tight" in msgs_d[0]

    # Mutant E: wrong shelter metadata in abort block
    mut_e = copy.deepcopy(cert_l)
    mut_e["abort_safety"]["abort_shelter_arrive_t"] = 999
    ok_e, _ = VCC.verify_certificate(mut_e)
    assert ok_e is False


def test_abort_safe_filter_in_exact_milp_dispatcher():
    """Verify `abort_safe_filter=True` rejects trips exceeding `max_entrapment_exposure_s`
    while permitting trips within the exposure threshold."""
    H = 4000
    # 0=depot, 1=V_exposed (exit blocks @ 501 -> exposure=300s under hold), 2=V_safe (unheld exit always open), 3=shelter
    tail = [0, 1, 0, 2, 3]
    head = [1, 3, 2, 3, 0]
    D = [200, 200, 200, 200, 200]
    B = [[], [(501, H)], [], [(3500, H)], []]
    A = [[(0, H - DWELL_SHELTER_S)] if h == 3 else [] for h in head]
    corridors = {
        0: CorridorInfo(0, "C0_exposed", [1], 1, 500.0, 501, 501, defendable=True, road_names=["C0_exposed"]),
        1: CorridorInfo(1, "C1_safe", [3], 1, 500.0, 3500, 3500, defendable=True, road_names=["C1_safe"]),
    }
    g = DynamicGraph(H=H, n_nodes=4, tail=tail, head=head, D=D, waitable=[True] * 4, B=B, A=A,
                     length_m=[500.0] * 5, corridor_of_edge=[None, 0, None, 1, None], corridors=corridors)
    task = RoundTripTask(depot=0, villages=[1, 2], tau_load=600, depot_ready_t=0, shelters=[3])
    vmeta = {
        1: VillageMeta(1, "V1", "Exposed_Village", "Z1", 8, 50.0, 15.0, False, (0.0, 0.0), (100.0, 0.0), 3000),
        2: VillageMeta(2, "V2", "Safe_Village", "Z2", 8, 50.0, 15.0, False, (0.0, 0.0), (200.0, 0.0), 3800),
    }
    smeta = {3: ShelterMeta(3, "S3", "Shelter_3", 80, (0.0, 0.0), (150.0, 100.0), None)}
    snap = RealSnapshot(
        event="abort_filter", snapshot_id="af", issue_label="test", data_source="synthetic",
        graph=g, task=task, staging_depots=[0], staging_names={0: "Depot0"},
        village_meta=vmeta, shelter_meta=smeta, fire_head_xy=(100.0, 50.0),
        human_review_required=False, human_review_reason="test",
    )
    hg = solve_p3_parametric(g, task, k=1)

    # Without filter: holding C0 serves BOTH V1 (exposed 300s) and V2 -> 2 pickups
    cfg_off = FleetConfig(
        F=1, C_van=8, tau_load=600, K=1, max_hold_s=1000, crew_reachability_filter=False,
        dispatcher="milp", milp_force_exact_continuous=True, abort_safe_filter=False,
    )
    ctx_off = FleetContext(snap, g, hg, cfg_off)
    res_off = ctx_off.certify_schedule({0: 600}, mode="coupled")
    assert res_off.certified_pickups == 2
    assert 1 in res_off.villages_served

    # With strict 0s exposure filter: rejects V1 (exposure 300s > 0), serves ONLY V2 -> 1 pickup!
    cfg_zero = FleetConfig(
        F=1, C_van=8, tau_load=600, K=1, max_hold_s=1000, crew_reachability_filter=False,
        dispatcher="milp", milp_force_exact_continuous=True, abort_safe_filter=True,
        max_entrapment_exposure_s=0,
    )
    ctx_zero = FleetContext(snap, g, hg, cfg_zero)
    res_zero = ctx_zero.certify_schedule({0: 600}, mode="coupled")
    assert res_zero.certified_pickups == 1
    assert 1 not in res_zero.villages_served and 2 in res_zero.villages_served

    # With 300s exposure allowance: V1 (exposure=300s <= 300s) IS permitted -> 2 pickups!
    cfg_300 = FleetConfig(
        F=1, C_van=8, tau_load=600, K=1, max_hold_s=1000, crew_reachability_filter=False,
        dispatcher="milp", milp_force_exact_continuous=True, abort_safe_filter=True,
        max_entrapment_exposure_s=300,
    )
    ctx_300 = FleetContext(snap, g, hg, cfg_300)
    res_300 = ctx_300.certify_schedule({0: 600}, mode="coupled")
    assert res_300.certified_pickups == 2
    assert 1 in res_300.villages_served


def test_rolling_horizon_o3_achieves_zero_entrapments_across_all_shocks():
    """Verify O3 (proactive robust + Green pre-staging + PNR abort-safe + online recourse)
    achieves strictly 0 entrapped vans across S1a (1.5x), S1b (2.0x), S2 (hold collapse),
    and S3 (20-min early block) on a synthetic trap graph where O1/O2 get entrapped."""
    H = 7200
    # 0=depot(safe), 1=V_trap (deep canyon, exit blocks @ 2200s -> at 2.0x shock @ 1800s, blocks @ 2000s while loading!),
    # 2=V_safe (exit blocks @ 6500s -> always safe even at 2.0x / -20m!), 3=shelter(safe)
    # Wait: make V_trap's ONLY exit block @ 2100s at 1.0x!
    # At t=0: van departs 0 -> V_trap (D=1400s -> arrives 1400s, loads 1400..2000s, departs 2000s -> S @ 2400s)!
    # Under S1b (2.0x acceleration at t_shock=1800s): 2100 -> 1800 + (2100-1800)//2 = 1950s!
    # Wait: at t_shock=1800s, van is at V_trap loading (1400..2000). Can it abort at 1800? 1800 < 1950 (escapable!).
    # What if exit blocks @ 1900s at 1.0x (only feasible with a hold C0, or van arrives @ 1850)?
    # Even sharper: make V_trap exit C0 block @ 2000s (nominal needs hold 0? Wait: arrive 1300, load_end=1900, leaves @ 1900 -> ok at 1.0x!).
    # Under S3 (20-min = 1200s early block on C0!): 2000 - 1200 = 800s! At t_shock=800s, van is ALREADY inside outbound edge 0->1 (D=1300, entered at t=0, arrives V_trap at t=1300 > 800s)!
    # When van arrives at V_trap at t=1300s, C0 ALREADY BLOCKED at t=800s -> O1 AND O2 ARE ENTRAPPED AT V_trap!!
    # Meanwhile O3 checks g_env (where C0 blocks @ min(2000//2, 2000-1200) = 800s) -> REFUSES to dispatch into V_trap, serves V_safe cleanly -> 0 ENTRAPMENTS!
    tail = [0, 1, 0, 2, 3]
    head = [1, 3, 2, 3, 0]
    D = [1300, 300, 300, 300, 200]
    B = [[], [(2000, H)], [], [(6500, H)], []]
    A = [[(0, H - DWELL_SHELTER_S)] if h == 3 else [] for h in head]
    corridors = {
        0: CorridorInfo(0, "Canyon_Trap_Road", [1], 1, 600.0, 2000, 2000, defendable=True, road_names=["Canyon_Trap_Road"]),
        1: CorridorInfo(1, "Safe_Valley_Road", [3], 1, 600.0, 6500, 6500, defendable=True, road_names=["Safe_Valley_Road"]),
    }
    g = DynamicGraph(H=H, n_nodes=4, tail=tail, head=head, D=D, waitable=[True] * 4, B=B, A=A,
                     length_m=[600.0] * 5, corridor_of_edge=[None, 0, None, 1, None], corridors=corridors,
                     edge_names=["", "Canyon_Trap_Road", "", "Safe_Valley_Road", ""],
                     node_xy=[(0.0, 0.0), (100.0, 0.0), (200.0, 0.0), (150.0, 100.0)])
    task = RoundTripTask(depot=0, villages=[1, 2], tau_load=600, depot_ready_t=0, shelters=[3])
    vmeta = {
        1: VillageMeta(1, "V1", "Canyon_Village", "Z1", 8, 50.0, 15.0, False, (0.0, 0.0), (100.0, 0.0), 2500),
        2: VillageMeta(2, "V2", "Valley_Village", "Z2", 24, 150.0, 40.0, False, (0.0, 0.0), (200.0, 0.0), 6800),
    }
    smeta = {3: ShelterMeta(3, "S3", "Safe_Hub", 100, (0.0, 0.0), (150.0, 100.0), None)}
    snap = RealSnapshot(
        event="rh_trap_test", snapshot_id="rh_trap", issue_label="test", data_source="synthetic",
        graph=g, task=task, staging_depots=[0], staging_names={0: "Depot0"},
        village_meta=vmeta, shelter_meta=smeta, fire_head_xy=(100.0, 50.0),
        human_review_required=True, human_review_reason="test extreme run",
    )

    out = run_rolling_horizon_comparison(snap, F=1, C_van=8, tau_load=600, K=1, max_hold_s=1800)

    # Under S3 (20-min early block on Canyon_Trap_Road), O1 and O2 get entrapped, while O3 has 0 entrapments!
    s3 = out["scenarios"]["S3_early_block_20m"]
    assert s3["O1_static_nominal"]["entrapped_vans"] >= 1
    assert s3["O2_reactive_replan"]["entrapped_vans"] >= 1
    assert s3["O3_proactive_robust_pnr"]["entrapped_vans"] == 0
    assert s3["O3_proactive_robust_pnr"]["certified_pickups"] >= 3

    # Across ALL 4 surprise scenarios, O3 MUST achieve strictly 0 entrapped vans!
    for sc_key, sc_data in out["scenarios"].items():
        assert sc_data["O3_proactive_robust_pnr"]["entrapped_vans"] == 0, f"O3 entrapped on {sc_key}!"
