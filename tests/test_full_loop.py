"""Comprehensive unit tests, brute-force optimality tests, 100 synthetic police monotonicity checks,
and adversarial mutant verifier tests for Sprint 7 Full-Loop Certified Multi-Agency Escalation.
"""
from __future__ import annotations

import copy
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.aerial_tra import (
    PRE_FIRE_EVAC_REQUIRED,
    TRA_CERTIFIED,
    AviationGateConfig,
    HelicopterConfig,
    TRAConfig,
    build_conservative_node_fire_arrivals,
    evaluate_aviation_gate,
    find_candidate_tra_nodes,
    solve_exact_helicopter_milp,
    solve_helicopter_brute_force,
    solve_local_tra_fallback,
)
from src.certificate import build_full_loop_certificate
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from src.diagnosis import (
    CAUSE_CONGESTION_ONLY,
    CAUSE_JOINT_FIRE_AND_CONGESTION,
    CAUSE_UNHOLDABLE_CUTOFF,
)
from src.model import CorridorInfo, DynamicGraph, RoundTripTask
from src.traffic_contraflow import (
    PoliceCorridorInfo,
    apply_police_contraflow,
    build_congested_graph,
    build_police_corridors,
    check_police_monotonicity_single,
    clone_graph_with_D,
    estimate_civilian_edge_loads,
    evaluate_three_agency_suite,
    police_restored_edge_time,
)
import verify_coupled_certificate as VCC


# ---------------------------------------------------------------------------
# 1. BPR Congestion Stress Monotonicity + 100 Synthetic Police Monotonicity Checks
# ---------------------------------------------------------------------------

def _make_random_synthetic_snap(seed: int) -> tuple[RealSnapshot, list[int]]:
    rng = random.Random(seed)
    H = 3600
    # 0 = depot, 1 = shelter, 2..5 = villages, 6..7 = arterial junctions
    n_nodes = 8
    tail, head, D, B, A, lm = [], [], [], [], [], []
    e_classes, e_names, rev_edge = [], [], []

    def add_bidir(u, v, d, b_s, cls, nm, is_sh_v=False):
        e1 = len(tail)
        tail.append(u); head.append(v); D.append(d)
        B.append([(b_s, H)] if b_s is not None else [])
        A.append([(0, H - DWELL_SHELTER_S)] if (v == 1 or is_sh_v) else [])
        lm.append(float(d * 10.0))
        e_classes.append(cls); e_names.append(nm)
        e2 = len(tail)
        tail.append(v); head.append(u); D.append(d)
        B.append([(b_s, H)] if b_s is not None else [])
        A.append([(0, H - DWELL_SHELTER_S)] if u == 1 else [])
        lm.append(float(d * 10.0))
        e_classes.append(cls); e_names.append(nm)
        rev_edge.extend([e2, e1])

    # Depot 0 <-> Junction 6 <-> Junction 7 <-> Shelter 1
    add_bidir(0, 6, rng.randint(60, 140), None, "primary", "Main Arterial A")
    add_bidir(6, 7, rng.randint(80, 180), rng.choice([None, rng.randint(1500, 3000)]), "secondary", "Valley Hwy B")
    add_bidir(7, 1, rng.randint(60, 140), None, "primary", "Shelter Access C")
    # Villages 2,3 connected to 6; 4,5 connected to 7 (plus occasional bypass)
    for v in (2, 3):
        add_bidir(6, v, rng.randint(50, 120), rng.choice([None, rng.randint(1200, 2800)]), "tertiary", f"Branch {v}")
        add_bidir(v, 1, rng.randint(150, 300), rng.choice([None, rng.randint(1000, 2500)]), "tertiary", f"Exit {v}", is_sh_v=True)
    for v in (4, 5):
        add_bidir(7, v, rng.randint(50, 120), rng.choice([None, rng.randint(1200, 2800)]), "tertiary", f"Branch {v}")

    waitable = [True] * n_nodes
    VBlock = [[] for _ in range(n_nodes)]
    vmeta = {}
    for v in (2, 3, 4, 5):
        fa = rng.choice([None, rng.randint(1600, 3200)])
        if fa is not None:
            VBlock[v] = [(fa, H)]
        vmeta[v] = VillageMeta(
            node=v, place_id=f"v{v}", name=f"Village_{v}", area="Syn",
            demand_residents=rng.choice([8, 12, 16]), pop_total=rng.choice([900.0, 1500.0, 2200.0]),
            residents65=200.0, vulnerable=False, lonlat=(0.0, 0.0), xy=(float(v * 1000), 0.0),
            fire_arrival_s=fa,
        )
    smeta = {
        0: ShelterMeta(node=0, shelter_id="s0", name="Depot_0", capacity=100, lonlat=(0.0, 0.0), xy=(0.0, 0.0), fire_arrival_s=None),
        1: ShelterMeta(node=1, shelter_id="s1", name="Shelter_1", capacity=100, lonlat=(0.0, 0.0), xy=(5000.0, 0.0), fire_arrival_s=None),
    }
    g = DynamicGraph(
        H=H, n_nodes=n_nodes, tail=tail, head=head, D=D, waitable=waitable,
        B=B, VBlock=VBlock, A=A, length_m=lm, reverse_edge=rev_edge,
        edge_classes=e_classes, edge_names=e_names,
        node_xy=[(float(i * 1000), 0.0) for i in range(n_nodes)],
    )
    task = RoundTripTask(depot=0, villages=[2, 3, 4, 5], tau_load=300, depot_ready_t=0, shelters=[1])
    snap = RealSnapshot(
        event="synthetic", snapshot_id=f"syn_{seed}", issue_label="syn", data_source="syn",
        graph=g, task=task, staging_depots=[0], staging_names={0: "Depot_0"},
        village_meta=vmeta, shelter_meta=smeta, fire_head_xy=None,
        human_review_required=False, human_review_reason="syn",
    )
    return snap, [2, 3, 4, 5]


def test_bpr_stress_monotonicity_and_100_police_monotonicity_checks():
    """Verify D_free <= D_mild <= D_severe <= D_gridlock AND 0/100 police monotonicity violations."""
    violations = 0
    checks = 0
    for seed in range(50):
        snap, _ = _make_random_synthetic_snap(1000 + seed)
        g_free = snap.graph
        v_pop = {v: vm.pop_total for v, vm in snap.village_meta.items()}
        loads = estimate_civilian_edge_loads(g_free, v_pop, [1])
        _, r_mild = build_congested_graph(g_free, loads, stress_level="mild")
        g_sev, r_sev = build_congested_graph(g_free, loads, stress_level="severe")
        _, r_grid = build_congested_graph(g_free, loads, stress_level="gridlock")

        # Strict BPR ordering across all edges
        for e in range(g_free.n_edges):
            assert g_free.D[e] <= r_mild.D_cong[e] <= r_sev.D_cong[e] <= r_grid.D_cong[e]

        pol_corrs = build_police_corridors(
            g_sev, r_sev.D_free, loads, [0], length_budget_m=4000.0, buffer_s=300,
            peak_congestion_deadline_s=3600, g_approach=g_free,
        )
        adm = sorted(pid for pid, p in pol_corrs.items() if p.admissible)
        if not adm:
            continue
        # Check 1: adding adm[0] to empty set
        ok1, kb1, ks1 = check_police_monotonicity_single(
            snap, r_sev, pol_corrs, (), adm[0], F=1, C_van=8, tau_load=300
        )
        checks += 1
        if not ok1:
            violations += 1
        assert ok1, f"seed={seed}: adding {adm[0]} regressed {kb1} -> {ks1}"

        # Check 2: adding adm[1] (if exists) to (adm[0],), else check with F=2
        if len(adm) >= 2:
            ok2, kb2, ks2 = check_police_monotonicity_single(
                snap, r_sev, pol_corrs, (adm[0],), adm[1], F=2, C_van=8, tau_load=300
            )
        else:
            ok2, kb2, ks2 = check_police_monotonicity_single(
                snap, r_sev, pol_corrs, (), adm[0], F=2, C_van=8, tau_load=300
            )
        checks += 1
        if not ok2:
            violations += 1
        assert ok2, f"seed={seed} check 2 regressed {kb2} -> {ks2}"

    assert checks >= 100, f"Expected >= 100 synthetic police monotonicity checks, ran {checks}"
    assert violations == 0


def test_cross_agency_superadditive_synergy_synthetic():
    """Construct a synthetic network where Forest-only gets 0 pickups and Police-only gets 0 pickups,
    while Joint Forest + Police unlocks the village and delivers certified pickups (strict synergy > 0!)."""
    H = 6000
    # 0 (depot) --(e0: D_free=400, D_cong=3600, congested arterial)--> 2 (village)
    # 2 --(e1: D=200, fire blocks at 1200, C0)--> 3 (jct) --(e2: D=200)--> 1 (shelter)
    # 0 --(e3: D=100, crew access)--> 3 (so Forest crew reaches C0 at t=100, margin=1100 >= 900!)
    tail = [0, 2, 3, 0]
    head = [2, 3, 1, 3]
    D_free = [400, 200, 200, 100]
    B = [[], [(1200, H)], [], []]
    A = [[], [], [(0, H - DWELL_SHELTER_S)], []]
    lm = [4000.0, 500.0, 500.0, 500.0]
    e_cls = ["secondary", "tertiary", "tertiary", "tertiary"]
    e_nms = ["Valley Arterial", "Village Exit", "Shelter Rd", "Crew Access"]

    g_free = DynamicGraph(
        H=H, n_nodes=4, tail=tail, head=head, D=D_free,
        waitable=[True, True, True, True], B=B, A=A, length_m=lm,
        edge_classes=e_cls, edge_names=e_nms,
        node_xy=[(0.0, 0.0), (5000.0, 0.0), (4000.0, 0.0), (4500.0, 0.0)],
    )
    vmeta = {
        2: VillageMeta(
            node=2, place_id="v2", name="Synergy_Village", area="Syn",
            demand_residents=8, pop_total=3000.0, residents65=400.0, vulnerable=False,
            lonlat=(0.0, 0.0), xy=(4000.0, 0.0), fire_arrival_s=None,
        )
    }
    smeta = {
        0: ShelterMeta(node=0, shelter_id="s0", name="Depot", capacity=100, lonlat=(0.0, 0.0), xy=(0.0, 0.0), fire_arrival_s=None),
        1: ShelterMeta(node=1, shelter_id="s1", name="Shelter", capacity=100, lonlat=(0.0, 0.0), xy=(5000.0, 0.0), fire_arrival_s=None),
    }
    # Force heavy load on edge 0->2 (by adding reverse 2->0 or making 0 a shelter? Wait: estimate_civilian_edge_loads
    # routes 2 -> 1! So make 2 -> 3 -> 1 congested on e2 (3->1) or make 2->0->1 congested!)
    # Even cleaner: put the congested arterial on 2 -> 3 (Wait: fire is on 2->3 and congestion on 3->1,
    # OR congestion on 2->1 and 0->2 via undirected rev edge!). Add reverse edge 2->0 so 2->0->... wait:
    # Let's make 0->2->1 be the path AND add shelter at 0 too, OR put congestion on 3->1 (length 4000m, D_free=400, D_cong=2400 -> 6x!).
    # Wait: if 3->1 takes 2400s under gridlock, with H=3500:
    # - 0 -> 2 (D=800) + load 600 = 1400 -> enters C0(2->3, B=1200) at 1400!
    #   - Unmitigated: 1400 >= 1200 -> 0 pickups.
    #   - Police-only: 1400 >= 1200 -> STILL 0 pickups!
    #   - Forest-only (hold C0 by 201s): van departs 2 at 1400, reaches 3 at 1600, drives 3->1 taking D_cong=2400 -> arrives 1 at 4000 > H=3500 -> 0 pickups!
    #   - Joint (Forest holds C0 + Police restores 3->1 from 2400 to 480): arrives 1 at 1600+480 = 2080 <= 3500-120 -> 1 certified pickup!
    H2 = 3500
    g_syn = DynamicGraph(
        H=H2, n_nodes=4,
        tail=[0, 2, 3, 0], head=[2, 3, 1, 3], D=[800, 200, 400, 100],
        waitable=[True, True, True, True],
        B=[[], [(1200, H2)], [], []],
        A=[[], [], [(0, H2 - DWELL_SHELTER_S)], []],
        length_m=[4000.0, 500.0, 4000.0, 500.0],
        edge_classes=["secondary", "tertiary", "secondary", "tertiary"],
        edge_names=["Approach Rd", "Fire Line C0", "Congested Arterial", "Crew Access"],
        node_xy=[(0.0, 0.0), (8500.0, 0.0), (4000.0, 0.0), (4500.0, 0.0)],
    )
    snap_syn = RealSnapshot(
        event="syn_synergy", snapshot_id="syn_synergy", issue_label="syn", data_source="syn",
        graph=g_syn,
        task=RoundTripTask(depot=0, villages=[2], tau_load=600, depot_ready_t=0, shelters=[1]),
        staging_depots=[0], staging_names={0: "Depot"},
        village_meta=vmeta, shelter_meta=smeta, fire_head_xy=None,
        human_review_required=False, human_review_reason="syn",
    )
    suite = evaluate_three_agency_suite(
        snap_syn, stress_level="gridlock", F=1, C_van=8, tau_load=600, K_forest=1, M_police=1
    )
    p_base = suite["policies"]["unmitigated"].schedule.certified_pickups
    p_for = suite["policies"]["forest_only"].schedule.certified_pickups
    p_pol = suite["policies"]["police_only"].schedule.certified_pickups
    p_jnt = suite["policies"]["joint_3agency"].schedule.certified_pickups
    assert (p_base, p_for, p_pol, p_jnt) == (0, 0, 0, 1), (p_base, p_for, p_pol, p_jnt)
    assert suite["cross_agency_synergy"]["has_strict_synergy"] is True
    assert suite["cross_agency_synergy"]["superadditive_pickup_synergy"] == 1
    assert suite["monotonicity_violations"] == 0


# ---------------------------------------------------------------------------
# 2. Tier 3 Aviation Gate + Exact Helicopter MILP vs Brute-Force Oracle (25 instances)
# ---------------------------------------------------------------------------

def test_aviation_grounding_gate_regimes():
    # Routine daytime -> FLYABLE
    g1 = evaluate_aviation_gate(14.0, 14, cfg=AviationGateConfig(wind_ceiling_ms=20.0, nvg_enabled=False))
    assert g1.flyable and g1.status == "FLYABLE"

    # High wind daytime (Uiseong 14:00 KST 33.2 m/s, Camp 08:00 PST 23.2 m/s) -> GROUNDED_HIGH_WIND
    g2 = evaluate_aviation_gate(33.2, 14, cfg=AviationGateConfig(wind_ceiling_ms=20.0, nvg_enabled=False))
    assert g2.grounded and g2.status == "GROUNDED_HIGH_WIND"

    # Calm night VFR (Uiseong 00:00 KST 13.7 m/s, nvg=False) -> GROUNDED_NIGHT_VFR
    g3 = evaluate_aviation_gate(13.7, 0, cfg=AviationGateConfig(wind_ceiling_ms=20.0, nvg_enabled=False))
    assert g3.grounded and g3.status == "GROUNDED_NIGHT_VFR"

    # Calm night with NVG enabled -> FLYABLE
    g4 = evaluate_aviation_gate(13.7, 0, cfg=AviationGateConfig(wind_ceiling_ms=20.0, nvg_enabled=True))
    assert g4.flyable and g4.status == "FLYABLE"

    # High wind + night (Uiseong 21:00 KST 23.4 m/s, nvg=False) -> GROUNDED_HIGH_WIND_AND_NIGHT
    g5 = evaluate_aviation_gate(23.4, 21, cfg=AviationGateConfig(wind_ceiling_ms=20.0, nvg_enabled=False))
    assert g5.grounded and g5.status == "GROUNDED_HIGH_WIND_AND_NIGHT"

    # Camp Fire morning gust (23.2 m/s) grounded at 20.0 m/s, flyable at 25.0 m/s
    g6 = evaluate_aviation_gate(23.2, 8, cfg=AviationGateConfig(wind_ceiling_ms=20.0, nvg_enabled=False))
    g7 = evaluate_aviation_gate(23.2, 8, cfg=AviationGateConfig(wind_ceiling_ms=25.0, nvg_enabled=False))
    assert g6.grounded and g6.status == "GROUNDED_HIGH_WIND"
    assert g7.flyable and g7.status == "FLYABLE"


def test_helicopter_milp_exact_match_vs_brute_force_oracle():
    """Verify 0 disagreements between Exact Multi-Trip Helicopter MILP and pure brute-force DFS
    across 25 randomized synthetic multi-helicopter instances (H_heli in {1, 2}, 2-4 villages, 1-2 shelters)."""
    gate_ok = evaluate_aviation_gate(10.0, 12, cfg=AviationGateConfig(wind_ceiling_ms=20.0))
    disagreements = 0
    for seed in range(25):
        rng = random.Random(2000 + seed)
        H_heli = 1 if seed < 13 else 2
        n_v = rng.randint(2, 4)
        n_s = rng.randint(1, 2)
        H = rng.randint(2600, 4200)
        # Base at 0, shelters at 1..n_s, villages at 10..10+n_v-1
        coords = {0: (0.0, 0.0)}
        shelters = list(range(1, 1 + n_s))
        for s in shelters:
            coords[s] = (float(rng.randint(0, 12000)), float(rng.randint(-4000, 4000)))
        villages = [10 + i for i in range(n_v)]
        for v in villages:
            coords[v] = (float(rng.randint(2000, 18000)), float(rng.randint(-6000, 6000)))

        fa_map: dict[int, int | None] = {0: None}
        for s in shelters:
            fa_map[s] = rng.choice([None, rng.randint(2500, H)])
        dem_map: dict[int, int] = {}
        for v in villages:
            fa_map[v] = rng.choice([None, rng.randint(900, H - 100)])
            dem_map[v] = rng.choice([4, 6, 9, 12])

        cfg = HelicopterConfig(
            H_heli=H_heli, capacity=6, cruise_speed_kmh=180.0,
            load_dwell_s=480, unload_dwell_s=300, lz_margin_s=300,
            max_shelters_per_village=n_s,
        )
        milp_res = solve_exact_helicopter_milp(
            H, [0], villages, shelters, coords, fa_map, dem_map, gate_ok,
            cfg=cfg, use_geodetic=False,
        )
        bf_tuple = solve_helicopter_brute_force(
            H, [0], villages, shelters, coords, fa_map, dem_map,
            cfg=cfg, use_geodetic=False,
        )
        milp_tuple = (
            len(milp_res.villages_rescued),
            milp_res.residents_transported,
            milp_res.total_sorties,
            -sum(s.arrive_village_t for s in milp_res.sorties),
        )
        if milp_tuple != bf_tuple:
            disagreements += 1
        assert milp_tuple == bf_tuple, f"seed={seed} (H_heli={H_heli}): MILP={milp_tuple} != BF={bf_tuple}"
    assert disagreements == 0


# ---------------------------------------------------------------------------
# 3. Tier 3 Local TRA Fallback Unit Tests
# ---------------------------------------------------------------------------

def test_local_tra_walk_shuttle_and_prefire_classification():
    H = 3600
    # Nodes:
    # 0 = v_walk (600m to unburned shelter 10, B=None) -> TRA_CERTIFIED (walk, 500s)
    # 1 = v_shuttle (1200m to unburned shelter 11, road blocks at t=200 -> walk takes 1000s fails, shuttle D=120s passes!)
    # 2 = v_too_far (2500m > 2000m to unburned shelter 12) -> PRE_FIRE_EVAC_REQUIRED (NO_UNBURNED_TRA_WITHIN_2KM)
    # 3 = v_blocked (800m to unburned shelter 13, but road already blocked at t=0) -> PRE_FIRE_EVAC_REQUIRED (FIRE_BLOCKS_ALL_LOCAL_TRA_ROUTES)
    # 4 = v_burn0 (already burning at t=0) -> PRE_FIRE_EVAC_REQUIRED (ALREADY_INSIDE_BURNED_AREA_AT_T0)
    tail = [0, 1, 2, 3, 4]
    head = [10, 11, 12, 13, 10]
    D = [60, 120, 200, 80, 50]
    lm = [600.0, 1200.0, 2500.0, 800.0, 400.0]
    B = [[], [(200, H)], [], [(0, H)], []]
    VBlock = [[] for _ in range(14)]
    VBlock[4] = [(0, H)]

    g = DynamicGraph(
        H=H, n_nodes=14, tail=tail, head=head, D=D, waitable=[True] * 14,
        B=B, VBlock=VBlock, length_m=lm,
    )
    node_fa = build_conservative_node_fire_arrivals(g)
    # Note: edge 1->11 has B=200 and 3->13 has B=0 down the road while village 3 & shelters 11,13 are not burning at t=0
    node_fa[3] = None
    node_fa[11] = None
    node_fa[13] = None
    cands = find_candidate_tra_nodes(
        g, node_fa, shelter_names={10: "School_10", 11: "School_11", 12: "School_12", 13: "School_13"}
    )
    res = solve_local_tra_fallback(g, [0, 1, 2, 3, 4], node_fa, cands, cfg=TRAConfig(max_radius_m=2000.0, walk_speed_ms=1.2))

    assert res[0].status == TRA_CERTIFIED and res[0].mode == "walk" and res[0].tra_node == 10
    assert res[0].travel_time_s == 500 and res[0].road_distance_m == 600.0
    assert res[1].status == TRA_CERTIFIED and res[1].mode == "local_shuttle" and res[1].tra_node == 11
    assert res[1].travel_time_s == 120
    assert res[2].status == PRE_FIRE_EVAC_REQUIRED and res[2].reason == "NO_UNBURNED_TRA_WITHIN_2KM"
    assert res[3].status == PRE_FIRE_EVAC_REQUIRED and res[3].reason == "FIRE_BLOCKS_ALL_LOCAL_TRA_ROUTES"
    assert res[4].status == PRE_FIRE_EVAC_REQUIRED and res[4].reason == "ALREADY_INSIDE_BURNED_AREA_AT_T0"


# ---------------------------------------------------------------------------
# 4. Standalone Part (v) Certificate Verifier + 12 Adversarial Mutant Tests
# ---------------------------------------------------------------------------

def test_part5_verifier_all_archetypes_and_adversarial_mutants():
    H = 4000
    tau = 300
    # ---- Archetype 1: TIER_2_POLICE (Congestion-only unlock) ----
    # 0 --(e0: D_free=400, D_cong=1800, pol_id=0)--> 1 (village) --(e1: D=200, B=1200)--> 2 (shelter)
    # Free: 400+300=700 < 1200 OK. Cong: 1800+300=2100 >= 1200 FAIL. Police 1.2x: 480+300=780 < 1200 OK!
    g_t2 = DynamicGraph(
        H=H, n_nodes=3, tail=[0, 1], head=[1, 2], D=[1800, 200],
        waitable=[True, True, True], B=[[], [(1200, H)]], A=[[], [(0, H - 120)]],
        length_m=[4000.0, 500.0],
    )
    pol_t2 = {
        0: PoliceCorridorInfo(
            police_id=0, name="Skyway (POL:0)", edges=[0], undirected_count=1, length_m=4000.0,
            road_names=["Skyway"], road_classes=["secondary"], total_delay_saved_s=1320,
            volume_weighted_delay=1e6, max_vc_ratio=4.0, earliest_block_s=None,
            police_travel_s=120, margin_before_fire_s=None, admissible=True,
        )
    }
    task_t2 = RoundTripTask(depot=0, villages=[1], tau_load=tau, depot_ready_t=0, shelters=[2])
    cert_t2 = build_full_loop_certificate(
        g_t2, [400, 200], task_t2, 1,
        resolution_tier="TIER_2_POLICE",
        diagnosis_block={
            "cause": CAUSE_CONGESTION_ONLY,
            "sub_reason": "ARTERIAL_CONGESTION_EXCEEDS_LEAVE_BY",
            "feasible_on_g_cong": False,
            "feasible_on_g_free": True,
        },
        police_corridors=pol_t2,
        active_police_pids=[0],
        include_abort_safety=True,
    )
    ok, msgs = VCC.verify_certificate(cert_t2)
    assert ok, msgs

    # Mutant 1: Lie about diagnosis cause (claim CAUSE_FIRE_HOLDABLE when g_free is feasible)
    m1 = copy.deepcopy(cert_t2)
    m1["full_loop_escalation"]["diagnosis"]["cause"] = "CAUSE_FIRE_HOLDABLE"
    assert not VCC.verify_certificate(m1)[0]

    # Mutant 2: Cheat Police speed restoration factor (< 1.0)
    m2 = copy.deepcopy(cert_t2)
    m2["full_loop_escalation"]["tier2_police"]["emergency_lane_factor"] = 0.8
    assert not VCC.verify_certificate(m2)[0]

    # Mutant 3: Violate Police 10-minute deadline margin
    m3 = copy.deepcopy(cert_t2)
    m3["full_loop_escalation"]["tier2_police"]["corridor_margins"]["0"]["police_travel_s"] = 3200
    assert not VCC.verify_certificate(m3)[0]

    # ---- Archetype 2: JOINT_TIER_1_2 (Cross-agency synergy + 1s minimality + PNR) ----
    # 0 --(e0: D_free=400, D_cong=3000, pol=0)--> 1 (village) --(e1: D=200, B=600, C0)--> 2 (shelter)
    # Free alone: 400+300=700 >= 600 FAIL. Cong alone: FAIL.
    # Forest hold 181s alone on g_cong: 3000+300=3300 >= 781 FAIL!
    # Police alone: 480+300=780 >= 600 FAIL!
    # Joint (Police 0 -> 480s + Forest C0 hold 181s -> B=781): 780 < 781 PASS (exact minimal 181s)!
    g_jnt = DynamicGraph(
        H=H, n_nodes=3, tail=[0, 1], head=[1, 2], D=[3000, 200],
        waitable=[True, True, True], B=[[], [(600, H)]], A=[[], [(0, H - 120)]],
        length_m=[4000.0, 500.0], corridor_of_edge=[None, 0],
        corridors={0: CorridorInfo(0, "C0", [1], 1, 500.0, 600, 600, defendable=True)},
    )
    cert_jnt = build_full_loop_certificate(
        g_jnt, [400, 200], task_t2, 1,
        resolution_tier="JOINT_TIER_1_2",
        diagnosis_block={
            "cause": CAUSE_JOINT_FIRE_AND_CONGESTION,
            "sub_reason": "JOINT_VAN_SPEED_AND_FIRE_HOLD",
            "feasible_on_g_cong": False,
            "feasible_on_g_free": False,
            "verify_single_agency_infeasible": True,
        },
        corridor_holds={0: 181},
        police_corridors=pol_t2,
        active_police_pids=[0],
        is_exact_minimal_delta=True,
        include_abort_safety=True,
    )
    ok, msgs = VCC.verify_certificate(cert_jnt, check_minimality=True)
    assert ok, msgs

    # Mutant 4: Claim JOINT_TIER_1_2 with hold 3300s (which ALSO unlocks g_cong without Police!) -> caught!
    m4 = copy.deepcopy(cert_jnt)
    m4["defense_claim"]["corridor_holds"]["0"] = 3300
    m4["defense_claim"]["is_exact_minimal_delta"] = False
    assert not VCC.verify_certificate(m4, check_minimality=False)[0]

    # Mutant 5: Inflate minimal hold by +1s (181 -> 182) -> minimality rejects!
    m5 = copy.deepcopy(cert_jnt)
    m5["defense_claim"]["corridor_holds"]["0"] = 182
    assert not VCC.verify_certificate(m5, check_minimality=True)[0]

    # ---- Archetype 3: TIER_3_HELICOPTER (Flyable NVG/daytime) ----
    # Road permanently blocked at t=0, village LZ burns at t=2000 (> flight 200 + load 480 + margin 300 = 980)
    g_h = DynamicGraph(
        H=H, n_nodes=3, tail=[0, 1], head=[1, 2], D=[300, 300],
        waitable=[True, True, True], B=[[(0, H)], [(0, H)]], VBlock=[[], [(2000, H)], []],
        A=[[], [(0, H - 120)]], length_m=[3000.0, 3000.0],
    )
    coords_h = {0: (0.0, 0.0), 1: (10000.0, 0.0), 2: (0.0, 0.0)}  # 10 km @ 50 m/s = 200 s each way
    gate_fly = evaluate_aviation_gate(13.7, 0, cfg=AviationGateConfig(wind_ceiling_ms=20.0, nvg_enabled=True))
    heli_res = solve_exact_helicopter_milp(
        H, [0], [1], [2], coords_h, {0: None, 1: 2000, 2: None}, {1: 6}, gate_fly,
        cfg=HelicopterConfig(H_heli=1), use_geodetic=False,
    )
    assert len(heli_res.sorties) == 1
    cert_heli = build_full_loop_certificate(
        g_h, [300, 300], task_t2, 1,
        resolution_tier="TIER_3_HELICOPTER",
        diagnosis_block={
            "cause": CAUSE_UNHOLDABLE_CUTOFF,
            "sub_reason": "EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET",
            "feasible_on_g_cong": False,
            "feasible_on_g_free": False,
        },
        tier3_aviation={
            "gate": gate_fly.to_dict(),
            "use_geodetic": False,
            "cruise_speed_kmh": 180.0,
            "heli_capacity": 6,
            "load_dwell_s": 480,
            "unload_dwell_s": 300,
            "sortie_witness": heli_res.sorties[0].to_dict(),
        },
        node_coords=coords_h,
        node_fire_arrival_s={0: None, 1: 2000, 2: None},
    )
    ok, msgs = VCC.verify_certificate(cert_heli)
    assert ok, msgs

    # Mutant 6: High wind > 20 m/s while claiming FLYABLE helicopter rescue
    m6 = copy.deepcopy(cert_heli)
    m6["full_loop_escalation"]["tier3_aviation"]["gate"]["wind_ms"] = 28.5
    assert not VCC.verify_certificate(m6)[0]

    # Mutant 7: Night VFR (nvg_enabled=False at hour 0) while claiming FLYABLE
    m7 = copy.deepcopy(cert_heli)
    m7["full_loop_escalation"]["tier3_aviation"]["gate"]["nvg_enabled"] = False
    assert not VCC.verify_certificate(m7)[0]

    # Mutant 8: Cheat flight_out_s faster than 180 km/h (200 -> 199)
    m8 = copy.deepcopy(cert_heli)
    m8["full_loop_escalation"]["tier3_aviation"]["sortie_witness"]["flight_out_s"] = 199
    m8["full_loop_escalation"]["tier3_aviation"]["sortie_witness"]["arrive_village_t"] = 199
    assert not VCC.verify_certificate(m8)[0]

    # Mutant 9: Violate 5-min LZ safety margin (village burns at 900 < dep_v 680 + 300 = 980)
    m9 = copy.deepcopy(cert_heli)
    m9["graph"]["node_fire_arrival_s"]["1"] = 900
    assert not VCC.verify_certificate(m9)[0]

    # Mutant 10: Exceed 6-resident helicopter capacity (7 > 6)
    m10 = copy.deepcopy(cert_heli)
    m10["full_loop_escalation"]["tier3_aviation"]["sortie_witness"]["residents_transported"] = 7
    assert not VCC.verify_certificate(m10)[0]

    # ---- Archetype 4: TIER_3_LOCAL_TRA (Grounded high wind -> verified walk <= 2 km) ----
    # 0 (depot) --(B=0)--> 1 (village) --(e1: 600m unblocked)--> 3 (unburned local TRA); 2 (far shelter, B=0)
    g_tra = DynamicGraph(
        H=H, n_nodes=4, tail=[0, 1, 1], head=[1, 2, 3], D=[300, 300, 60],
        waitable=[True] * 4, B=[[(0, H)], [(0, H)], []],
        VBlock=[[], [(1500, H)], [], []], A=[[], [(0, H - 120)], []],
        length_m=[3000.0, 3000.0, 600.0],
    )
    gate_wind = evaluate_aviation_gate(32.3, 12, cfg=AviationGateConfig(wind_ceiling_ms=20.0, nvg_enabled=False))
    nfa_tra = {0: None, 1: 1500, 2: None, 3: None}
    tra_cands = find_candidate_tra_nodes(g_tra, [None, 1500, None, None], extra_tra_nodes={3: "Local_Clearing_3"})
    tra_out = solve_local_tra_fallback(g_tra, [1], [None, 1500, None, None], tra_cands)
    assert tra_out[1].status == TRA_CERTIFIED
    cert_tra = build_full_loop_certificate(
        g_tra, [300, 300, 60], task_t2, 1,
        resolution_tier="TIER_3_LOCAL_TRA",
        diagnosis_block={
            "cause": CAUSE_UNHOLDABLE_CUTOFF,
            "sub_reason": "EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET",
            "feasible_on_g_cong": False,
            "feasible_on_g_free": False,
        },
        tier3_aviation={"gate": gate_wind.to_dict()},
        tier3_tra={
            **tra_out[1].to_dict(),
            "max_radius_m": 2000.0,
            "walk_speed_ms": 1.2,
            "candidate_tra_nodes": [3],
        },
        node_fire_arrival_s=nfa_tra,
    )
    ok, msgs = VCC.verify_certificate(cert_tra)
    assert ok, msgs

    # Mutant 11: Point TRA route at a burning TRA node -> rejected!
    m11 = copy.deepcopy(cert_tra)
    m11["graph"]["node_fire_arrival_s"]["3"] = 2500
    assert not VCC.verify_certificate(m11)[0]

    # Mutant 12: Cheat TRA walk speed (500s -> 499s for 600m @ 1.2 m/s) -> rejected!
    m12 = copy.deepcopy(cert_tra)
    m12["full_loop_escalation"]["tier3_tra"]["witness_legs"][0][3] = 499
    m12["full_loop_escalation"]["tier3_tra"]["travel_time_s"] = 499
    assert not VCC.verify_certificate(m12)[0]

    # ---- Archetype 5: PRE_FIRE_EVAC_REQUIRED ----
    # Falsely claiming PRE_FIRE_EVAC_REQUIRED on g_tra (where node 3 IS reachable!) MUST FAIL!
    cert_prefire_fake = build_full_loop_certificate(
        g_tra, [300, 300, 60], task_t2, 1,
        resolution_tier="PRE_FIRE_EVAC_REQUIRED",
        diagnosis_block={
            "cause": CAUSE_UNHOLDABLE_CUTOFF,
            "sub_reason": "EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET",
            "feasible_on_g_cong": False,
            "feasible_on_g_free": False,
        },
        tier3_aviation={"gate": gate_wind.to_dict()},
        tier3_tra={
            "status": PRE_FIRE_EVAC_REQUIRED,
            "reason": "NO_UNBURNED_TRA_WITHIN_2KM",
            "max_radius_m": 2000.0,
            "walk_speed_ms": 1.2,
            "candidate_tra_nodes": [3],
        },
        node_fire_arrival_s=nfa_tra,
    )
    assert not VCC.verify_certificate(cert_prefire_fake)[0]

    # Genuine PRE_FIRE_EVAC_REQUIRED (node 3 is 2500m away > 2000m!) -> MUST PASS!
    g_pf = DynamicGraph(
        H=H, n_nodes=4, tail=[0, 1, 1], head=[1, 2, 3], D=[300, 300, 250],
        waitable=[True] * 4, B=[[(0, H)], [(0, H)], []],
        VBlock=[[], [(1500, H)], [], []], A=[[], [(0, H - 120)], []],
        length_m=[3000.0, 3000.0, 2500.0],
    )
    cert_prefire_ok = build_full_loop_certificate(
        g_pf, [300, 300, 250], task_t2, 1,
        resolution_tier="PRE_FIRE_EVAC_REQUIRED",
        diagnosis_block={
            "cause": CAUSE_UNHOLDABLE_CUTOFF,
            "sub_reason": "EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET",
            "feasible_on_g_cong": False,
            "feasible_on_g_free": False,
        },
        tier3_aviation={"gate": gate_wind.to_dict()},
        tier3_tra={
            "status": PRE_FIRE_EVAC_REQUIRED,
            "reason": "NO_UNBURNED_TRA_WITHIN_2KM",
            "max_radius_m": 2000.0,
            "walk_speed_ms": 1.2,
            "candidate_tra_nodes": [3],
        },
        node_fire_arrival_s=nfa_tra,
    )
    ok, msgs = VCC.verify_certificate(cert_prefire_ok)
    assert ok, msgs
