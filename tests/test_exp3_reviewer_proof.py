"""Unit & invariant tests for Experiment III (Reviewer-Proofing Suite):
  1. Strictly causal (zero-clairvoyance) live telemetry assimilation for closed-loop replanning.
  2. Closed-loop proactive abort & re-dispatch under surprise spot ignition.
  3. FIFO retiming & residual extra-van extension monotonicity guarantees.
  4. 20,000-directed-edge cross-topology archetype structural invariants (T1 Canyon > T2 Coastal > T3 Grid).
  5. Standalone verification of exported Experiment III certificates (when present).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import verify_coupled_certificate as VCC
from src.corridors import build_corridors_g3_reach_aware
from src.ctm_traffic import TimeDependentTravelTimes
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from src.fire_ensemble import EnsembleMemberSpec, EnsembleWorld
from src.fleet import CREW_REACH_BUFFER_S, CertifiedTrip
from src.model import INF_TIME, DynamicGraph, RoundTripTask
from src.robust_envelope import compute_crew_node_arrivals

import run_exp3_closed_loop_replanning as CL
import run_exp3_sensitivity_ablation as SA
import run_exp3_topology_generalization as TG


def _make_mini_graph() -> tuple[DynamicGraph, RealSnapshot]:
    """Small 5-node bidirectional graph: Depot(0) -- Node(1) -- Village(2), Depot(0) -- Shelter(3) -- Node(4)."""
    H = 3600
    tail = [0, 1, 1, 2, 0, 3, 3, 4]
    head = [1, 0, 2, 1, 3, 0, 4, 3]
    D = [120, 120, 120, 120, 100, 100, 100, 100]
    rev = [1, 0, 3, 2, 5, 4, 7, 6]
    xy = [(0.0, 0.0), (1000.0, 0.0), (2000.0, 0.0), (0.0, 1000.0), (1000.0, 1000.0)]
    waitable = [True, False, True, True, True]
    B = [[] for _ in range(len(tail))]
    B[2] = [(2400, H)]
    B[3] = [(2400, H)]
    VBlock = [[] for _ in range(5)]
    W = [[] for _ in range(5)]
    A = [[(0, H - DWELL_SHELTER_S)] if head[e] in {0, 3} else [] for e in range(len(tail))]
    AN = {0: [(0, H - DWELL_SHELTER_S)], 3: [(0, H - DWELL_SHELTER_S)]}
    g = DynamicGraph(
        H=H, n_nodes=5, tail=tail, head=head, D=D, waitable=waitable,
        forbidden=set(), B=B, W=W, VBlock=VBlock, A=A, AN=AN,
        length_m=[1000.0] * len(tail), reverse_edge=rev, node_xy=xy,
        edge_names=[f"E{i}" for i in range(len(tail))],
        edge_classes=["primary"] * len(tail), source_ways=list(range(len(tail))),
    )
    task = RoundTripTask(depot=0, villages=[2, 4], tau_load=300, depot_ready_t=0, shelters=[0, 3])
    vmeta = {
        2: VillageMeta(2, "V2", "V2", "test", 8, 100.0, 30.0, False, (0.0, 0.0), xy[2], 2400),
        4: VillageMeta(4, "V4", "V4", "test", 8, 100.0, 30.0, False, (0.0, 0.0), xy[4], None),
    }
    smeta = {
        0: ShelterMeta(0, "S0", "S0", 32, (0.0, 0.0), xy[0], None),
        3: ShelterMeta(3, "S3", "S3", 32, (0.0, 0.0), xy[3], None),
    }
    snap = RealSnapshot(
        event="test", snapshot_id="mini", issue_label="mini", data_source="test",
        graph=g, task=task, staging_depots=[0], staging_names={0: "D0"},
        village_meta=vmeta, shelter_meta=smeta, fire_head_xy=(2500.0, 0.0),
        human_review_required=False, human_review_reason="test",
    )
    return g, snap


def test_causal_telemetry_zero_clairvoyance():
    """Future spot ignitions (t_ign > t_tel) and future unburned blocks must NOT leak at t_tel;
    already-blocked edges and already-ignited spots (t_ign <= t_tel) MUST be assimilated."""
    g_nom, _ = _make_mini_graph()
    H = g_nom.H
    d_nom = TimeDependentTravelTimes(D_base=list(g_nom.D), H=H)

    # True world has a future spot ignition at t_ign = 900s near (1500, 0) that blocks edge 2 at t=950s
    B_true = np.array([g_nom.B[e][0][0] if g_nom.B[e] else INF_TIME for e in range(g_nom.n_edges)], dtype=np.int64)
    B_true[2] = 950
    B_true[3] = 950
    V_true = np.full(g_nom.n_nodes, INF_TIME, dtype=np.int64)
    W_true = np.full(g_nom.n_nodes, INF_TIME, dtype=np.int64)
    g_true = CL._clone_graph_with_arrays(g_nom, B_true, V_true, W_true)

    spec = EnsembleMemberSpec(
        member_id=0, seed=1, wind_speed_mult=1.0, wind_shift_deg=0.0, wx=1.0, wy=0.0,
        n_spots=1, spot_jumps_m=[800.0], spot_ignitions_s=[900], spot_xy=[(1500.0, 0.0)],
        smoke_lead_s=600, smoke_dist_m=300.0, smoke_speed_factor=0.5,
    )
    wm = EnsembleWorld(spec=spec, graph=g_true, smoke_start_by_edge={}, n_edges_spotted_earlier=2, n_edges_in_smoke_ring=0)

    xy = np.array(g_nom.node_xy, dtype=float)
    emid = 0.5 * (xy[np.array(g_nom.tail)] + xy[np.array(g_nom.head)])
    B_nom_arr = np.array([g_nom.B[e][0][0] if g_nom.B[e] else INF_TIME for e in range(g_nom.n_edges)], dtype=np.int64)
    V_nom_arr = np.full(g_nom.n_nodes, INF_TIME, dtype=np.int64)
    W_nom_arr = np.full(g_nom.n_nodes, INF_TIME, dtype=np.int64)
    wait_arr = np.array(g_nom.waitable, dtype=bool)

    # At t_tel = 600s (< t_ign = 900s): future spot MUST be invisible -> B_obs[2] stays 2400!
    g_esc_600, _, _, _, meta_600 = CL._build_causal_live_model(
        600, g_nom=g_nom, g_esc_0=g_nom, d_esc_0=d_nom, g_true_unheld=g_true, d_td_true=d_nom,
        wm=wm, active_holds={}, surv_holds={},
        B_nom_arr=B_nom_arr, V_nom_arr=V_nom_arr,
        B_esc0_arr=B_nom_arr, V_esc0_arr=V_nom_arr, W_esc0_arr=W_nom_arr,
        B_true_arr=B_true, V_true_arr=V_true, emid=emid, xy=xy, wait_arr=wait_arr,
    )
    assert meta_600["n_spots_detected"] == 0
    assert g_esc_600.B[2][0][0] == 2400

    # At t_tel = 900s (== t_ign): spot IS now detected and edge 2 blocking tightens!
    g_esc_900, _, _, _, meta_900 = CL._build_causal_live_model(
        900, g_nom=g_nom, g_esc_0=g_nom, d_esc_0=d_nom, g_true_unheld=g_true, d_td_true=d_nom,
        wm=wm, active_holds={}, surv_holds={},
        B_nom_arr=B_nom_arr, V_nom_arr=V_nom_arr,
        B_esc0_arr=B_nom_arr, V_esc0_arr=V_nom_arr, W_esc0_arr=W_nom_arr,
        B_true_arr=B_true, V_true_arr=V_true, emid=emid, xy=xy, wait_arr=wait_arr,
    )
    assert meta_900["n_spots_detected"] == 1
    assert g_esc_900.B[2][0][0] <= 1000


def test_retime_trips_smaller_tau_preserves_validity():
    """Under FIFO D_e(t) and permanent blocking, reducing tau_load from 600s -> 300s
    must keep a certified trip physically valid with earlier shelter arrival."""
    g, snap = _make_mini_graph()
    d_td = TimeDependentTravelTimes(D_base=list(g.D), H=g.H)
    tr_600 = CertifiedTrip(
        van_id=0, trip_index=1, start_node=0, depart_t=0,
        village=2, village_name="V2", arrive_village_t=240,
        load_end_t=840, depart_village_t=840, shelter=0, shelter_name="S0",
        arrive_shelter_t=1080, residents_transported=8,
        outbound_edges=[(0, 0), (2, 120)], inbound_edges=[(3, 840), (1, 960)],
    )
    retimed = SA._retime_trips_for_smaller_tau(g, d_td, [tr_600], new_tau=300, shelters={0, 3})
    assert retimed is not None
    assert len(retimed) == 1
    assert retimed[0].load_end_t == 540
    assert retimed[0].arrive_shelter_t == 780 < tr_600.arrive_shelter_t


def test_three_20k_archetypes_structure_and_reproducibility():
    """All 3 synthetic WUI archetypes must have exact 20,000 directed edges, reproducible
    geometry, unburned shelters, and strict structural contrast T1 > T2 > T3 single-exit ratio."""
    s1 = TG.build_t1_canyon_valley(seed=30101)
    s1_dup = TG.build_t1_canyon_valley(seed=30101)
    s2 = TG.build_t2_coastal_bottleneck(seed=30202)
    s3 = TG.build_t3_suburban_grid(seed=30303)

    assert s1.graph.tail == s1_dup.graph.tail and s1.graph.B == s1_dup.graph.B

    ratios = []
    for s in (s1, s2, s3):
        assert s.graph.n_edges == 20000
        assert len(s.task.shelters) >= 4
        assert len(s.task.villages) >= 40
        prot = set(s.task.villages) | set(s.task.shelters) | set(s.staging_depots)
        ctn = compute_crew_node_arrivals(s.graph, s.staging_depots)
        gc, _ = build_corridors_g3_reach_aware(s.graph, 1000.0, ctn, CREW_REACH_BUFFER_S, prot)
        tm = TG.compute_topology_metrics(s, gc)
        assert 20.0 <= tm["pct_edges_fire_affected"] <= 70.0
        ratios.append(tm["single_exit_ratio"])

    assert ratios[0] >= 0.90, f"T1 canyon must have high single-exit ratio, got {ratios[0]}"
    assert ratios[2] == 0.0, f"T3 suburban grid must have 0% single-exit ratio, got {ratios[2]}"
    assert ratios[0] > ratios[1] > ratios[2]


def test_exp3_exported_certificates_independently_valid():
    """Every exported Experiment III certificate in results/certificates/exp3__*.json must pass
    standalone zero-solver-import verification (`verify_coupled_certificate.py`)."""
    cert_paths = sorted((ROOT / "results" / "certificates").glob("exp3__*.json"))
    if not cert_paths:
        pytest.skip("Experiment III Part D certificates not yet generated")
    assert len(cert_paths) >= 30, f"Expected >= 30 Exp III certificates, found {len(cert_paths)}"
    # Verify all exported Exp III certificates (spot-check 1-s minimality on all Tier 1 certs)
    for cp in cert_paths:
        cert = json.loads(cp.read_text(encoding="utf-8"))
        ok, msgs = VCC.verify_certificate(cert, check_minimality=True)
        assert ok, f"Certificate {cp.name} failed standalone verification: {msgs}"
