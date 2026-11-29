"""Unit tests for Upgrade 2: Active Pre-Staging + 3-Speed Robust Corridor Envelope."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from src.model import CorridorInfo, DynamicGraph, RoundTripTask
from src.robust_envelope import build_robust_envelope_packet, scale_snapshot_fire_speed


def _make_3speed_test_snapshot() -> RealSnapshot:
    """Synthetic human-review snapshot with three distinct corridors testing all 3 robustness tiers:
    - C_robust (3/3): blocks @ 3000s (1.0x), 2000s (1.5x), 1500s (2.0x); crew arrives @ 200s -> margin >= 1300s >= 900s at ALL 3 speeds!
      Holds open V1's 2nd trip across all 3 speeds -> ROBUST_3OF3.
    - C_medium (2/3): blocks @ 1900s (1.0x), 1266s (1.5x), 950s (2.0x); crew arrives @ 250s -> margin 1650s (ok), 1016s (ok), 700s (<900s FAIL @ 2.0x!) -> ROBUST_2OF3.
    - C_fragile (1/3): blocks @ 1300s (1.0x), 866s (1.5x), 650s (2.0x); crew arrives @ 200s -> margin 1100s (ok), 666s (<900s FAIL @ 1.5x!) -> FRAGILE_1OF3.
    - Also includes an already-burned edge (b == 0) that MUST remain b == 0 after speed scaling.
    """
    H = 7200
    # Nodes: 0=depot(safe), 1=V1, 2=V2, 3=V3, 4=shelter(safe), 5=burned_deadend
    tail = [0, 1, 0, 2, 0, 3, 4, 0]
    head = [1, 4, 2, 4, 3, 4, 0, 5]
    D = [200, 200, 250, 250, 200, 200, 200, 100]
    # Wait: tau_load = 600s, DWELL_SHELTER_S = 120s.
    # For C_robust on e1 (1->4):
    #   Trip 1 to V1: dep 0 -> arr V1 @ 200 -> load_end 800 -> enter e1 @ 800 -> arr S @ 1000 -> ready @ 1120
    #   Trip 2 to V1: dep S @ 1120 -> 0 @ 1320 -> V1 @ 1520 -> load_end 2120 -> enter e1 @ 2120!
    #   Make e1 block @ 1900s? Wait: at 2.0x, 1900/2 = 950s (margin 950 - 200 = 750 < 900!).
    #   Make e1 block @ 2200s! Wait: 2200/2 = 1100s (margin 1100 - 200 = 900s >= 900s! PASS at 2.0x!).
    #   At 1.0x: Trip 2 enters e1 @ 2120 < 2200 (would pass without hold!). So add Trip 3 (dem=24) OR set tau=700!
    #   With tau_load=700:
    #     Trip 1: dep 0 -> V1 @ 200 -> load_end 900 -> S @ 1100 -> ready 1220
    #     Trip 2: dep S @ 1220 -> V1 @ 1620 -> load_end 2320 -> enters e1 @ 2320!
    #     e1 blocks @ 2200s (1.0x -> needs hold 121s!), 1466s (1.5x -> needs 855s!), 1100s (2.0x -> needs 1221s, crew margin = 1100-200 = 900s >= 900s PASS!!)!
    # For C_medium on e3 (2->4):
    #   Trip 1 to V2: dep 0 -> V2 @ 250 -> load_end 950 -> enters e3 @ 950!
    #   Wait: we want V2 trapped at 1.0x? No, e3 blocks @ 1900s -> margin at 1.5x is 1266 - 250 = 1016s >= 900s PASS, at 2.0x is 950 - 250 = 700s < 900s FAIL!
    #   And Trip 2 to V2 enters e3 @ 2420 > 1900 (needs hold 521s @ 1.0x, 1155s @ 1.5x)!
    # For C_fragile on e5 (3->4):
    #   e5 blocks @ 1200s (crew arr @ 200 -> margin 1000s >= 900s @ 1.0x PASS; @ 1.5x blocks @ 800s -> margin 600s < 900s FAIL!)
    #   Trip 1 to V3: dep 0 -> V3 @ 200 -> load_end 900 -> S @ 1100; Trip 2 enters e5 @ 2320 > 1200 -> needs hold @ 1.0x!
    B = [
        [],
        [(2200, H)],  # e1: C_robust (3/3)
        [],
        [(1900, H)],  # e3: C_medium (2/3)
        [],
        [(1200, H)],  # e5: C_fragile (1/3)
        [],
        [(0, H)],     # e7: already burned at t=0 (must stay 0!)
    ]
    A = [[(0, H - DWELL_SHELTER_S)] if h == 4 else [] for h in head]
    c_of_e = [None, 0, None, 1, None, 2, None, None]
    corridors = {
        0: CorridorInfo(0, "Robust_Highway", [1], 1, 800.0, 2200, 2200, defendable=True, road_names=["Robust_Highway"], centroid_xy=(100.0, 0.0)),
        1: CorridorInfo(1, "Medium_Artery", [3], 1, 800.0, 1900, 1900, defendable=True, road_names=["Medium_Artery"], centroid_xy=(200.0, 0.0)),
        2: CorridorInfo(2, "Fragile_Lane", [5], 1, 800.0, 1200, 1200, defendable=True, road_names=["Fragile_Lane"], centroid_xy=(300.0, 0.0)),
    }
    g = DynamicGraph(
        H=H, n_nodes=6, tail=tail, head=head, D=D, waitable=[True] * 6, B=B, A=A,
        length_m=[800.0] * 8, corridor_of_edge=c_of_e, corridors=corridors,
        edge_names=["", "Robust_Highway", "", "Medium_Artery", "", "Fragile_Lane", "", "Burned_Spur"],
        node_xy=[(0.0, 0.0), (100.0, 0.0), (200.0, 0.0), (300.0, 0.0), (150.0, 100.0), (0.0, -50.0)],
    )
    task = RoundTripTask(depot=0, villages=[1, 2, 3], tau_load=700, depot_ready_t=0, shelters=[4])
    vmeta = {
        1: VillageMeta(1, "V1", "Robust_Village", "ZoneA", 16, 120.0, 40.0, True, (0.0, 0.0), (100.0, 0.0), 5000),
        2: VillageMeta(2, "V2", "Medium_Village", "ZoneB", 16, 100.0, 30.0, False, (0.0, 0.0), (200.0, 0.0), 5000),
        3: VillageMeta(3, "V3", "Fragile_Village", "ZoneC", 16, 90.0, 25.0, False, (0.0, 0.0), (300.0, 0.0), 5000),
    }
    smeta = {4: ShelterMeta(4, "S4", "Safe_Hub_North", 80, (0.0, 0.0), (150.0, 100.0), None)}
    return RealSnapshot(
        event="synthetic_3speed", snapshot_id="syn_3speed", issue_label="test 3-speed",
        data_source="synthetic", graph=g, task=task, staging_depots=[0], staging_names={0: "Staging_Base"},
        village_meta=vmeta, shelter_meta=smeta, fire_head_xy=(300.0, 50.0),
        human_review_required=True, human_review_reason="synthetic extreme wind-driven run",
    )


def test_speed_scaling_preserves_zero_and_scales_positive():
    snap = _make_3speed_test_snapshot()
    s15 = scale_snapshot_fire_speed(snap, 1.5)
    s20 = scale_snapshot_fire_speed(snap, 2.0)

    # Already-burned edge (b == 0) MUST stay 0
    assert s15.graph.B[7] == [(0, 7200)]
    assert s20.graph.B[7] == [(0, 7200)]
    # Positive edges scale to max(1, floor(b / alpha))
    assert s15.graph.B[1] == [(1466, 7200)]
    assert s20.graph.B[1] == [(1100, 7200)]
    assert s15.graph.B[3] == [(1266, 7200)]
    assert s20.graph.B[3] == [(950, 7200)]
    # Village fire arrival scales consistently
    assert s20.village_meta[1].fire_arrival_s == 2500


def test_robust_envelope_classifies_3of3_2of3_1of3_and_splits_green_red(tmp_path):
    snap = _make_3speed_test_snapshot()
    pkt = build_robust_envelope_packet(
        snap, F=1, C_van=8, tau_load=700, K=1, max_hold_s=3600,
        corr_L=1000.0, cert_dir=tmp_path, export_top_cert=True,
        probe_road_keywords=("Robust_Highway", "Medium_Artery", "Fragile_Lane"),
    )

    assert pkt["schema"] == "wfg-robust-envelope-v1"
    assert pkt["human_review_required"] is True
    assert pkt["green_auto_prep"]["execution_policy"] == "AUTO_EXECUTE_ZERO_LIFE_RISK"
    assert pkt["red_commander_signoff"]["execution_policy"] == "HUMAN_REVIEW_COMMANDER_SIGNOFF_REQUIRED"

    # Check Green Auto-Prep contents
    hubs = pkt["green_auto_prep"]["safe_zone_van_prestaging"]["hubs"]
    assert len(hubs) >= 1 and all(h["safe_at_2_0x"] for h in hubs)
    sms_q = pkt["green_auto_prep"]["village_head_sms_verification_queue"]
    assert len(sms_q) == 3

    # Check Red Commander Sign-Off classifications across all 3 corridors!
    by_road = {}
    for cand in pkt["red_commander_signoff"]["ranked_robust_candidates"]:
        if len(cand["corridors"]) == 1:
            nm = cand["corridors"][0]["name"]
            for kw in ("Robust_Highway", "Medium_Artery", "Fragile_Lane"):
                if kw in nm:
                    by_road[kw] = cand

    assert by_road["Robust_Highway"]["robustness_class"] == "ROBUST_3OF3"
    assert by_road["Medium_Artery"]["robustness_class"] == "ROBUST_2OF3"
    assert by_road["Fragile_Lane"]["robustness_class"] == "FRAGILE_1OF3"

    # Worst-case Delta_t_robust for Robust_Highway must be >= its 2.0x hold (> its 1.0x hold!)
    c_rob = by_road["Robust_Highway"]
    cid_str = str(c_rob["corridor_ids"][0])
    assert c_rob["delta_t_robust_s"][cid_str] >= c_rob["by_speed"]["2.0x"]["exact_min_holds_s"][cid_str]
    assert c_rob["delta_t_robust_s"][cid_str] > c_rob["by_speed"]["1.0x"]["exact_min_holds_s"][cid_str]
    assert c_rob["latest_safe_pullback_min"] is not None

    # Top robust corridor must have an independently verified certificate!
    certs = pkt["red_commander_signoff"]["certificates_verified"]
    assert len(certs) >= 1 and certs[0]["verified"] is True


def test_parallel_vs_serial_3speed_equivalence(tmp_path):
    """Verify ProcessPoolExecutor parallel 3-speed execution matches serial execution identically."""
    snap = _make_3speed_test_snapshot()
    pkt_ser = build_robust_envelope_packet(
        snap, F=1, C_van=8, tau_load=700, K=1, max_hold_s=3600,
        corr_L=1000.0, cert_dir=tmp_path / "ser", export_top_cert=False,
        probe_road_keywords=("Robust_Highway", "Medium_Artery", "Fragile_Lane"),
        parallel_speeds=False, use_union_target_pool=True,
    )
    pkt_par = build_robust_envelope_packet(
        snap, F=1, C_van=8, tau_load=700, K=1, max_hold_s=3600,
        corr_L=1000.0, cert_dir=tmp_path / "par", export_top_cert=False,
        probe_road_keywords=("Robust_Highway", "Medium_Artery", "Fragile_Lane"),
        parallel_speeds=True, use_union_target_pool=True,
    )
    assert pkt_ser["params"]["execution_mode"] == "serial"
    assert pkt_par["params"]["execution_mode"] in ("parallel_3workers", "serial_fallback")
    assert pkt_ser["robustness_counts"] == pkt_par["robustness_counts"]
    for sp in ("1.0x", "1.5x", "2.0x"):
        for k in ("base_pickups", "coupled_pickups", "villages_served", "residents_transported"):
            assert pkt_ser["three_speed_independent_runs"][sp][k] == pkt_par["three_speed_independent_runs"][sp][k]
    assert [
        (c["corridor_ids"], c["robustness_class"], c["delta_t_robust_s"])
        for c in pkt_ser["red_commander_signoff"]["ranked_robust_candidates"]
    ] == [
        (c["corridor_ids"], c["robustness_class"], c["delta_t_robust_s"])
        for c in pkt_par["red_commander_signoff"]["ranked_robust_candidates"]
    ]


def test_union_target_pool_eliminates_cross_speed_perimeter_artifact():
    """Construct a snapshot where village V2 is unthreatened at 1.0x (blocks after H)
    but becomes threatened at 2.0x (blocks inside H). Without union target pool, 2.0x
    baseline pickups can exceed 1.0x; with `use_union_target_pool=True`, baseline pickups
    are strictly non-increasing in fire-spread speed (`1.0x >= 1.5x >= 2.0x`)."""
    H = 3600
    # Nodes: 0=depot, 1=V1 (threatened @ 1.0x), 2=V2 (blocks @ 5000s > H @ 1.0x, but 2500s < H @ 2.0x!), 3=shelter
    tail = [0, 1, 0, 2, 3]
    head = [1, 3, 2, 3, 0]
    D = [120, 120, 120, 120, 120]
    B = [
        [],
        [(2800, H)],  # V1 exit blocks inside leave-by at 1.0x
        [],
        [(3500, H)],  # V2 exit blocks at 3500s (> free_lb=3360 at 1.0x -> unthreatened; 1750s < 3360 at 2.0x -> threatened!)
        [],
    ]
    A = [[(0, H - DWELL_SHELTER_S)] if h == 3 else [] for h in head]
    g = DynamicGraph(
        H=H, n_nodes=4, tail=tail, head=head, D=D, waitable=[True] * 4, B=B, A=A,
        length_m=[500.0] * 5, edge_names=["", "R1", "", "R2", ""],
        node_xy=[(0.0, 0.0), (100.0, 0.0), (200.0, 0.0), (150.0, 100.0)],
    )
    task = RoundTripTask(depot=0, villages=[1, 2], tau_load=300, depot_ready_t=0, shelters=[3])
    vmeta = {
        1: VillageMeta(1, "V1", "Near_Village", "Z1", 8, 50.0, 20.0, False, (0.0, 0.0), (100.0, 0.0), 3200),
        2: VillageMeta(2, "V2", "Outer_Village", "Z2", 16, 100.0, 20.0, False, (0.0, 0.0), (200.0, 0.0), None),
    }
    smeta = {3: ShelterMeta(3, "S3", "Safe_Shelter", 100, (0.0, 0.0), (150.0, 100.0), None)}
    snap = RealSnapshot(
        event="union_pool_test", snapshot_id="union_pool", issue_label="test",
        data_source="synthetic", graph=g, task=task, staging_depots=[0], staging_names={0: "Depot"},
        village_meta=vmeta, shelter_meta=smeta, fire_head_xy=(100.0, 50.0),
        human_review_required=False, human_review_reason="test",
    )
    # Without union pool: 1.0x only targets V1 (1 trip), 2.0x adds V2 (3 trips -> 1 -> 3 artifact!)
    pkt_no_union = build_robust_envelope_packet(
        snap, F=1, C_van=8, tau_load=300, K=1, max_hold_s=1800,
        export_top_cert=False, parallel_speeds=False, use_union_target_pool=False,
    )
    b1_no = pkt_no_union["three_speed_independent_runs"]["1.0x"]["base_pickups"]
    b2_no = pkt_no_union["three_speed_independent_runs"]["2.0x"]["base_pickups"]
    assert b2_no > b1_no  # confirms the perimeter-expansion artifact exists when OFF

    # With union pool ON: all 3 speeds share {V1, V2} -> strictly non-increasing!
    pkt_union = build_robust_envelope_packet(
        snap, F=1, C_van=8, tau_load=300, K=1, max_hold_s=1800,
        export_top_cert=False, parallel_speeds=False, use_union_target_pool=True,
    )
    b1 = pkt_union["three_speed_independent_runs"]["1.0x"]["base_pickups"]
    b15 = pkt_union["three_speed_independent_runs"]["1.5x"]["base_pickups"]
    b2 = pkt_union["three_speed_independent_runs"]["2.0x"]["base_pickups"]
    assert b1 >= b15 >= b2
    assert pkt_union["params"]["union_target_pool_size"] == 2
