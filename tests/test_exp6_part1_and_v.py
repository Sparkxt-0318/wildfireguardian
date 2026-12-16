"""Unit and invariant tests for Experiment 6 Part 1 (CertBind v2, Zero-Clairvoyance Closed-Loop,
Deterministic HiGHS) and Part 2B (Empirical R-a Spread Rate v).
"""
from __future__ import annotations

import ast
import copy
import json
import lzma
import math
import sys
from pathlib import Path
from unittest import mock

import numpy as np
import pytest
from shapely.geometry import Point, box

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scripts.run_exp6_closed_loop_clean as cl
import scripts.verify_coupled_certificate_v2 as v2
from src import fleet as _fleet
from src import fleet_milp as _fm
from src.corridors import build_corridors_g3_reach_aware
from src.ctm_traffic import TimeDependentTravelTimes
from src.data_loader import RealSnapshot, ShelterMeta, VillageMeta
from src.deterministic_milp import deterministic_highs_context, serialize_trips_digest
from src.empirical_spread_v import (
    FIT_FIRES,
    H_DEV_FIRES,
    NEVER_I32,
    RLF_TEST_FIRES,
    SEALED_EXCLUDED_FIRES,
    estimate_empirical_v_from_gofer,
    kmh_to_mps,
    measure_fire_spread_rates_from_arrival_grid,
    perimeter_bound_tighten,
)
from src.fleet import CREW_REACH_BUFFER_S, CertifiedTrip, FleetConfig, FleetContext
from src.lahaina_loader import load_lahaina_snapshot
from src.model import INF_TIME, DynamicGraph, RoundTripTask
from src.robust_envelope import compute_crew_node_arrivals
from src.solvers import solve_p3_parametric
from src.traffic_contraflow import build_snapshot_congestion, clone_snapshot_with_graph


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_lahaina_v2(cert_id: str) -> tuple[dict, dict]:
    cdir = ROOT / "results_exp6/certbind_v2"
    manifest = json.loads((cdir / "manifest.json").read_text(encoding="utf-8"))
    with lzma.open(cdir / f"{cert_id}.cert_v2.json.xz", "rt", encoding="utf-8") as fh:
        cert = json.load(fh)
    return cert, manifest


def _rehash(cert: dict) -> dict:
    ib = cert["input_binding"]
    cert["input_binding"] = v2.build_input_binding(
        cert, source_files=ib.get("source_files", []), cert_id=ib["cert_id"]
    )
    return cert


def _tiny_line_v2_cert(
    *,
    b_edge_0: list[list[int]] | None = None,
    vblock_mid: list[list[int]] | None = None,
) -> tuple[dict, dict]:
    """3-node path: depot=0 -> mid=1 -> village=2 (shelter=0 via 2->1->0)."""
    H = 100
    gdict = {
        "H": H,
        "n_nodes": 3,
        "edges": [
            [0, 1, 10],  # e0
            [1, 2, 10],  # e1
            [2, 1, 10],  # e2
            [1, 0, 10],  # e3
        ],
        "D_free": [10, 10, 10, 10],
        "waitable": [0, 1, 2],
        "forbidden": [],
        "B": {"0": b_edge_0} if b_edge_0 else {},
        "W": {},
        "VBlock": {"1": vblock_mid} if vblock_mid else {},
        "A": {"3": [[0, 100]]},
        "AN": {},
        "corridors": {},
        "police_corridors": {},
    }
    task = {"depot": 0, "depot_ready_t": 0, "village": 2, "tau_load": 5, "shelters": [0]}
    # T0 = 80 (depart 2 at 80, arrive 1 at 90, arrive 0 at 100)
    wit = {
        "depot_depart_t": 0,
        "village_arrive_t": 20,
        "load_start_t": 20,
        "load_end_t": 25,
        "village_depart_t": 25,
        "shelter_node": 0,
        "shelter_arrive_t": 45,
        "outbound_legs": [["EDGE", 0, 0, 10], ["EDGE", 1, 10, 20]],
        "inbound_legs": [["EDGE", 2, 25, 35], ["EDGE", 3, 35, 45]],
    }
    cert = {
        "schema": v2.SCHEMA_V2,
        "event": "synthetic",
        "snapshot": "tiny",
        "meta": {"resolution_tier": "TIER_0_BASELINE", "cause": "OPEN_TIER0"},
        "graph": gdict,
        "task": task,
        "baseline_claim": {"feasible": True, "expires_at_T0": 80, "witness_at_T0": None},
        "defense_claim": {
            "corridor_holds": {},
            "is_exact_minimal_delta": False,
            "unlocked_departure_T1": 25,
            "witness_round_trip": wit,
        },
    }
    ib = v2.build_input_binding(cert, cert_id="tiny")
    cert["input_binding"] = ib
    return cert, {"manifest_version": "certbind-v2", "certificates": {"tiny": dict(ib)}}


def _tiny_dynamic_graph() -> tuple[DynamicGraph, RealSnapshot]:
    """4-node graph: 0 (depot/shelter) <-> 1 <-> 2 (village), plus detour 1 <-> 3 <-> 0."""
    H = 3600
    tail = [0, 1, 2, 1, 1, 3, 0, 3]
    head = [1, 2, 1, 0, 3, 0, 3, 1]
    D = [200, 200, 200, 200, 200, 200, 200, 200]
    n_edges = len(tail)
    n_nodes = 4
    g = DynamicGraph(
        H=H,
        n_nodes=n_nodes,
        tail=tail,
        head=head,
        D=D,
        waitable=[True] * n_nodes,
        forbidden=set(),
        B=[[] for _ in range(n_edges)],
        W=[[] for _ in range(n_nodes)],
        VBlock=[[] for _ in range(n_nodes)],
        A=[[] if hd != 0 else [(0, H - 120)] for hd in head],
        AN={0: [(0, H - 120)]},
        length_m=[2000.0] * n_edges,
        reverse_edge=[3, 2, 1, 0, 7, 6, 5, 4],
        corridor_of_edge=[-1] * n_edges,
        corridors={},
        node_xy=[(0.0, 0.0), (2000.0, 0.0), (4000.0, 0.0), (1000.0, 1500.0)],
        edge_names=[f"road_{i}" for i in range(n_edges)],
        edge_classes=["primary", "residential", "residential", "primary", "secondary", "secondary", "secondary", "secondary"],
    )
    task = RoundTripTask(depot=0, villages=[2], tau_load=300, depot_ready_t=0, shelters=[0])
    snap = RealSnapshot(
        event="synthetic",
        snapshot_id="syn_0",
        issue_label="00:00",
        data_source="synthetic",
        graph=g,
        task=task,
        staging_depots=[0],
        staging_names={0: "D0"},
        village_meta={
            2: VillageMeta(
                node=2, place_id="v2", name="V2", area="A", demand_residents=8,
                pop_total=20.0, residents65=8.0, vulnerable=True,
                lonlat=(0.0, 0.0), xy=(4000.0, 0.0), fire_arrival_s=None,
            )
        },
        shelter_meta={
            0: ShelterMeta(
                node=0, shelter_id="s0", name="S0", capacity=100,
                lonlat=(0.0, 0.0), xy=(0.0, 0.0), fire_arrival_s=None,
            )
        },
        fire_head_xy=None,
        human_review_required=False,
        human_review_reason="",
    )
    return g, snap


# ---------------------------------------------------------------------------
# 1. CertBind v2 Tests
# ---------------------------------------------------------------------------

def test_certbind_v2_stdlib_only_ast():
    src = (ROOT / "scripts/verify_coupled_certificate_v2.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                mods.add(a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            mods.add((node.module or "").split(".")[0])
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in {"exec", "eval", "__import__", "compile"}
    assert mods - sys.stdlib_module_names - {"__future__"} == set()
    assert mods & {"importlib", "subprocess", "os", "ctypes", "pickle", "socket", "urllib", "numpy", "scipy", "src"} == set()


def test_certbind_v2_rejects_v1_schema_and_missing_manifest():
    cert, manifest = _tiny_line_v2_cert()
    ok, _ = v2.verify_certificate_v2(cert, manifest=manifest, check_continuous_occupancy=True)
    assert ok
    ok_no_m, msgs = v2.verify_certificate_v2(cert, manifest=None)
    assert not ok_no_m and "manifest" in msgs[0].lower()
    c_v1 = copy.deepcopy(cert)
    c_v1["schema"] = v2.SCHEMA_V1
    ok_v1, msgs_v1 = v2.verify_certificate_v2(c_v1, manifest=manifest)
    assert not ok_v1 and "schema" in msgs_v1[0].lower()


def test_certbind_v2_continuous_occupancy_and_structural_guards(tmp_path: Path):
    # Mid-edge ignition on e0 [0, 10] at t=5: valid entry-time, rejected continuous-occupancy
    c_mid, m_mid = _tiny_line_v2_cert(b_edge_0=[[5, 100]])
    assert v2.verify_certificate_v2(c_mid, manifest=m_mid, check_continuous_occupancy=False)[0]
    ok_c, msgs_c = v2.verify_certificate_v2(c_mid, manifest=m_mid, check_continuous_occupancy=True)
    assert not ok_c and "during traversal" in msgs_c[0]

    # Burning intermediate node 1 at arrival t=10
    c_node, m_node = _tiny_line_v2_cert(vblock_mid=[[10, 100]])
    ok_n, msgs_n = v2.verify_certificate_v2(c_node, manifest=m_node, check_continuous_occupancy=True)
    assert not ok_n and "hazard-blocked" in msgs_n[0]

    # Wrong cause label rejected
    c_cause, _ = _tiny_line_v2_cert()
    c_cause["meta"]["cause"] = "CAUSE_CONGESTION_ONLY"
    _rehash(c_cause)
    m_cause = {"manifest_version": "certbind-v2", "certificates": {"tiny": dict(c_cause["input_binding"])}}
    ok_ca, msgs_ca = v2.verify_certificate_v2(c_cause, manifest=m_cause, check_continuous_occupancy=True)
    assert not ok_ca and "cause mismatch" in msgs_ca[0].lower()

    # TIER_0_BASELINE overriding D_td_defended rejected
    c_t0, _ = _tiny_line_v2_cert()
    c_t0["defense_claim"]["D_td_defended"] = {"step_s": 50, "profiles": {"0": [10, 10, 10]}}
    _rehash(c_t0)
    m_t0 = {"manifest_version": "certbind-v2", "certificates": {"tiny": dict(c_t0["input_binding"])}}
    ok_t0, msgs_t0 = v2.verify_certificate_v2(c_t0, manifest=m_t0, check_continuous_occupancy=True)
    assert not ok_t0 and "D_td_defended" in msgs_t0[0]

    # On-disk source file tamper rejected
    sf = tmp_path / "raw_input.json"
    sf.write_text('{"x": 1}\n', encoding="utf-8")
    c_sf, _ = _tiny_line_v2_cert()
    c_sf["input_binding"] = v2.build_input_binding(
        c_sf, source_files=[{"path_rel": str(sf), "sha256": v2.file_sha256(sf)}], cert_id="tiny"
    )
    m_sf = {"manifest_version": "certbind-v2", "certificates": {"tiny": dict(c_sf["input_binding"])}}
    assert v2.verify_certificate_v2(c_sf, manifest=m_sf, check_source_files=True)[0]
    sf.write_text('{"x": 2}\n', encoding="utf-8")
    ok_sf, msgs_sf = v2.verify_certificate_v2(c_sf, manifest=m_sf, check_source_files=True)
    assert not ok_sf and "SHA-256 mismatch" in msgs_sf[0]


def test_certbind_v2_ctm_replay_edge_cases():
    base_ctm = {
        "dt_s": 15,
        "setup_delay_s": 0,
        "n_cells": 2,
        "max_mass_conservation_rel_err": 1e-12,
        "ctm_trace": {
            "step_snapshots": [
                {
                    "t_s": 0,
                    "cell_n_before": [0.0, 0.0],
                    "cell_inflow": [5.0, 0.0],
                    "cell_outflow": [1.0, 0.0],
                    "cell_n_after": [4.0, 0.0],
                    "n_jam": [10.0, 10.0],
                    "origin_buf_sum": 1.0,
                    "cum_injected": 6.0,
                    "cum_arrived": 1.0,
                }
            ]
        },
    }
    assert v2.verify_ctm_mass_conservation_replay(base_ctm)[0]

    # Negative-mass masking attempt: n_before + in - out = -5, n_after = 0
    bad_neg = copy.deepcopy(base_ctm)
    bad_neg["ctm_trace"]["step_snapshots"][0]["cell_outflow"][0] = 10.0
    bad_neg["ctm_trace"]["step_snapshots"][0]["cell_n_after"][0] = 0.0
    assert not v2.verify_ctm_mass_conservation_replay(bad_neg)[0]

    # Jam capacity exceeded
    bad_jam = copy.deepcopy(base_ctm)
    bad_jam["ctm_trace"]["step_snapshots"][0]["cell_inflow"][0] = 20.0
    bad_jam["ctm_trace"]["step_snapshots"][0]["cell_n_after"][0] = 19.0
    bad_jam["ctm_trace"]["step_snapshots"][0]["cum_injected"] = 21.0
    assert not v2.verify_ctm_mass_conservation_replay(bad_jam)[0]

    # NaN rejection
    bad_nan = copy.deepcopy(base_ctm)
    bad_nan["ctm_trace"]["step_snapshots"][0]["cell_n_after"][0] = float("nan")
    assert not v2.verify_ctm_mass_conservation_replay(bad_nan)[0]


def test_certbind_v2_real_lahaina_and_saved_results():
    res = json.loads((ROOT / "results_exp6/exp6_certbind_v2_results.json").read_text(encoding="utf-8"))
    assert all(val == "PASS" for val in res["verdicts"].values())
    assert res["tamper_suite"]["core_rejected"] == 5
    assert res["tamper_suite"]["extended_rejected"] == 3
    assert res["tamper_suite"]["control_07a"]["valid"] is True
    assert res["frozen_v1_corpus_audit"]["raw_v1_accepted_by_v2"] == 0

    c_t0, manifest = _load_lahaina_v2("lahaina_1520_t0_v2135")
    c_t1, _ = _load_lahaina_v2("lahaina_1540_t1_v604")
    c_pc, _ = _load_lahaina_v2("lahaina_1500_t2_v222")
    assert v2.verify_certificate_v2(c_t0, manifest=manifest, check_continuous_occupancy=False, base_dir=ROOT)[0]
    assert v2.verify_certificate_v2(c_pc, manifest=manifest, check_continuous_occupancy=False, base_dir=ROOT)[0]

    # Quick T3 (deleted police_corridors) and T5 (1s teleport) rejected even with forged manifest
    c3 = _rehash(copy.deepcopy(c_pc))
    c3["graph"]["police_corridors"] = {}
    _rehash(c3)
    m3 = {"manifest_version": "certbind-v2", "certificates": {c3["input_binding"]["cert_id"]: dict(c3["input_binding"])}}
    assert not v2.verify_certificate_v2(c3, manifest=m3, check_continuous_occupancy=False, base_dir=ROOT)[0]

    c5 = copy.deepcopy(c_pc)
    knots = (int(c5["graph"]["H"]) + 299) // 300 + 1
    c5["defense_claim"]["D_td_defended"] = {"step_s": 300, "profiles": {"0": [1] * knots}}
    _rehash(c5)
    m5 = {"manifest_version": "certbind-v2", "certificates": {c5["input_binding"]["cert_id"]: dict(c5["input_binding"])}}
    assert not v2.verify_certificate_v2(c5, manifest=m5, check_continuous_occupancy=False, base_dir=ROOT)[0]

    # T4 (erased corridor fire) rejected against trusted manifest
    c4 = copy.deepcopy(c_t1)
    held = {str(e) for cid in c4["defense_claim"]["corridor_holds"] for e in c4["graph"]["corridors"][cid]}
    c4["graph"]["B"] = {k: v for k, v in c4["graph"]["B"].items() if k not in held}
    c4["defense_claim"]["corridor_holds"] = {}
    c4["graph"]["corridors"] = {}
    c4["meta"]["resolution_tier"] = "TIER_0_BASELINE"
    c4["meta"]["cause"] = "OPEN_TIER0"
    _rehash(c4)
    assert not v2.verify_certificate_v2(c4, manifest=manifest, check_continuous_occupancy=False, base_dir=ROOT)[0]


# ---------------------------------------------------------------------------
# 2. Zero-Clairvoyance Closed-Loop & Deterministic HiGHS Tests
# ---------------------------------------------------------------------------

def test_closed_loop_ast_zero_clairvoyance_and_planted_leak():
    src = (ROOT / "scripts/run_exp6_closed_loop_clean.py").read_text(encoding="utf-8")
    ok, viols = cl.verify_zero_clairvoyance_ast(src)
    assert ok and viols == []

    leaky_ctrl = src.replace("return ux_nom, uy_nom", "return esc_oracle_true.spec.wx, uy_nom", 1)
    ok_lc, viols_lc = cl.verify_zero_clairvoyance_ast(leaky_ctrl)
    assert not ok_lc and len(viols_lc) >= 1

    leaky_feed = src.replace("obs_speeds[int(e)] = int(travel_time_fn(int(e), t_meas))",
                             "obs_speeds[int(e)] = int(travel_time_fn.profiles[int(e)][0])", 1)
    ok_lf, viols_lf = cl.verify_zero_clairvoyance_ast(leaky_feed)
    assert not ok_lf and any(v["identifier"] == "profiles" for v in viols_lf)


def test_closed_loop_received_only_feed_filtering():
    g, _ = _tiny_dynamic_graph()
    # Force fire_coverage_frac=0.0 so only fixed arterial speed sensors (e=0) report fire blocks
    fcfg = cl.CausalFeedConfig(
        name="strict_test", fire_coverage_frac=0.0, fire_delay_s=300,
        speed_sensor_stride=2, speed_delay_s=300, seed=1,
    )
    topo = cl.build_causal_feed_topology(g, {}, fcfg)
    assert topo.speed_sensor_edges == (0,)
    assert 1 not in topo.fire_report_edges

    feed = cl.CausalTelemetryFeed(topo, fcfg, cadence_s=300, td_step_s=300)
    b_true = [INF_TIME] * g.n_edges
    b_true[0] = 200  # monitored, delay 300 -> arrives at scan tick 600
    b_true[1] = 10   # unmonitored -> must NEVER appear via feed
    v_true = [INF_TIME] * g.n_nodes
    d_real = TimeDependentTravelTimes(D_base=list(g.D), H=g.H, step_s=300, profiles={1: [500] * 13})

    obs_300 = feed.build_observation(300, b_true, v_true, d_real.travel_time, {}, g)
    assert len(obs_300.obs_edge_ids) == 0
    assert set(obs_300.obs_edge_travel_s.keys()) == {0}
    assert obs_300.obs_edge_travel_s[0] == 200

    obs_600 = feed.build_observation(600, b_true, v_true, d_real.travel_time, {}, g)
    assert obs_600.obs_edge_ids.tolist() == [0]
    assert obs_600.obs_edge_times.tolist() == [600]  # quantized receipt, not raw 200
    assert 1 not in obs_600.obs_edge_travel_s


def test_closed_loop_hidden_future_invariance_with_in_transit_van():
    g, snap = _tiny_dynamic_graph()
    d0 = TimeDependentTravelTimes(D_base=list(g.D), H=g.H, step_s=300)
    # Van departs depot=0 at t=150 on e0 (duration 200 -> arrives node 1 at t=350 > t_cut=300!)
    trip = CertifiedTrip(
        van_id=0, trip_index=0, start_node=0, depart_t=150, village=2, village_name="V2",
        arrive_village_t=550, load_end_t=850, depart_village_t=850, shelter=0, shelter_name="S0",
        arrive_shelter_t=1250, residents_transported=8,
        outbound_edges=[(0, 150), (1, 350)], inbound_edges=[(2, 850), (3, 1050)],
    )
    cfg = FleetConfig(F=1, C_van=8, tau_load=300, shelter_constrained=True)
    # In mutated world at t_cut=300, node 1 burns at t=301 (before van arrives at 350)!
    ok, info = cl.verify_hidden_future_invariance(
        snap, t_cut=300, delta_replan_s=300, initial_trips=[trip], initial_holds={},
        initial_starts=[0], g_nom=g, g_esc_0=g, d_esc_0=d0, g_real=g, d_td_real=d0,
        cfg=cfg, trapped_set=set(), threatened_pool=[2],
        feed_cfg=cl.CausalFeedConfig(fire_coverage_frac=0.50, fire_delay_s=300),
    )
    assert ok, f"Hidden-future invariance failed: {info}"
    assert info["ticks_checked"] == 1


def test_controller_rejects_future_timestamp_observation():
    g, snap = _tiny_dynamic_graph()
    d0 = TimeDependentTravelTimes(D_base=list(g.D), H=g.H, step_s=300)
    xy = np.array(g.node_xy, dtype=float)
    emid = 0.5 * (xy[np.array(g.tail)] + xy[np.array(g.head)])
    ctrl = cl.CausalClosedLoopController(
        g_nom=g, g_esc_0=g, d_esc_0=d0, initial_holds={}, sh_set={0},
        tau_load=300, nom_wind_unit=(1.0, 0.0), emid=emid, xy=xy,
    )
    bad_obs = cl.CausalObservation(
        t_obs=300,
        obs_edge_ids=np.array([0], dtype=np.int64),
        obs_edge_times=np.array([301], dtype=np.int64),
        obs_node_ids=np.empty(0, dtype=np.int64),
        obs_node_times=np.empty(0, dtype=np.int64),
        obs_edge_travel_s={},
        overrun_hold_cids=[],
    )
    with pytest.raises(ValueError, match="Causal violation"):
        ctrl.assimilate(bad_obs)


def test_deterministic_highs_context_restores_and_repeats_identically():
    orig_fm = _fm.milp
    orig_fl = _fleet.milp
    with pytest.raises(RuntimeError):
        with deterministic_highs_context(node_limit=500, random_seed=42, threads=1):
            raise RuntimeError("boom")
    assert _fm.milp is orig_fm and _fleet.milp is orig_fl

    snap = load_lahaina_snapshot("15:00", tau_load=600)
    snap_sev, _ = build_snapshot_congestion(snap, stress_level="severe")
    prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
    crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
    g_free_c, _ = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
    snap_sev_c = clone_snapshot_with_graph(snap_sev, snap_sev.graph)
    hg = solve_p3_parametric(snap_sev_c.graph, snap.task, k=1, max_delta=3600)
    cfg = FleetConfig(F=2, C_van=8, K=1, shelter_constrained=True, dispatcher="milp")

    digests = []
    nodes = []
    for _ in range(3):
        with deterministic_highs_context(node_limit=2000, random_seed=42, threads=1) as dlog:
            ctx = FleetContext(snap_sev_c, snap_sev_c.graph, hg, cfg)
            res = ctx.baseline_schedule if ctx.baseline_schedule is not None else ctx.certify_schedule({})
        digests.append(serialize_trips_digest(res.trips)[0])
        nodes.append(dlog.mip_node_counts)
    assert len(set(digests)) == 1
    assert all(nc == nodes[0] for nc in nodes)


# ---------------------------------------------------------------------------
# 3. Empirical R-a Spread Rate v Tests
# ---------------------------------------------------------------------------

def test_empirical_v_allowlist_and_monkeypatched_open_guard(tmp_path: Path):
    assert len(FIT_FIRES) == 9
    assert len(H_DEV_FIRES) == 10
    allow = set(FIT_FIRES) | set(H_DEV_FIRES)
    assert len(allow) == 19
    assert allow & SEALED_EXCLUDED_FIRES == set()
    assert allow & set(RLF_TEST_FIRES) == set()

    # Create 19 synthetic .npz files plus sealed decoys that must NEVER be opened
    for i, name in enumerate(FIT_FIRES + H_DEV_FIRES):
        A = np.full((20, 20), NEVER_I32, dtype=np.int32)
        A[0, 0] = 0
        # Place new burn at t=1 at distance (i + 1) cells away (0..18)
        A[0, min(19, i + 1)] = 1
        np.savez(tmp_path / f"{name}.npz", A=A)
    for decoy in ("Windy", "Creek", "Kincade"):
        np.savez(tmp_path / f"{decoy}.npz", A=np.zeros((5, 5), dtype=np.int32))
    (tmp_path / "allowlist_log.json").write_text('{"records_not_allowlisted_never_decoded": 5088}\n', encoding="utf-8")

    opened: list[str] = []
    real_load = np.load

    def _spy_load(file, *args, **kwargs):
        p = Path(file)
        assert p.stem not in SEALED_EXCLUDED_FIRES, f"Sealed fire opened: {p.name}"
        opened.append(p.name)
        return real_load(file, *args, **kwargs)

    with mock.patch("src.empirical_spread_v.np.load", side_effect=_spy_load):
        est = estimate_empirical_v_from_gofer(tmp_path, alpha=0.05)

    assert len(opened) == 19
    assert set(opened) == {f"{n}.npz" for n in allow}
    assert est["conformal_rank"] == 19
    # Max synthetic jump: cell 19 - cell 0 = 19 * 375 m - 375 m = 18 * 0.375 = 6.75 km/h
    assert math.isclose(est["v_emp_kmh"], 6.75, rel_tol=1e-6)


def test_perimeter_bound_tighten_monotone_and_known_answer():
    boxes = [box(0, 0, 100, 100), box(1000, 0, 1100, 100)]
    E = np.array([100.0, 0.0])
    U = np.array([500.0, 5000.0])
    perims = [{"id": "p1", "t_s": 200.0, "geom": box(0, 0, 100, 100)}]
    # Distance from box[1] (x=1000..1100) to p1 (x=0..100) is 900 m; at v=2 m/s -> 200 + 450 = 650 s
    Ep, src = perimeter_bound_tighten(boxes, E, U, perims, ign_xy=(0.0, 0.0), v_mps=2.0)
    assert np.all(Ep >= E)
    assert Ep[0] == 100.0
    assert math.isclose(Ep[1], 650.0, abs_tol=1e-6)
    assert src[1] == "p1"

    with pytest.raises(ValueError):
        perimeter_bound_tighten(boxes, E, U, perims, None, v_mps=0.0)
    with pytest.raises(ValueError):
        perimeter_bound_tighten(boxes, E, U, perims, None, v_mps=float("nan"))


def test_empirical_v_saved_results_and_34_of_42_audit():
    res = json.loads((ROOT / "results_exp6/exp6_empirical_spread_v_results.json").read_text(encoding="utf-8"))
    est = res["estimation"]
    assert est["n_calibration_fires"] == 19
    assert est["sealed_or_test_fires_read"] == 0
    assert est["allowlist_log_records_never_decoded"] == 5088
    assert len(est["files_opened"]) == 19
    assert all(Path(f).stem not in SEALED_EXCLUDED_FIRES for f in est["files_opened"])

    pooled = res["heldout_evaluation"]["pooled"]
    assert pooled["independent_n"] == 42
    assert pooled["all_cells_monotone"] is True
    audit = pooled["shared_source_label_audit_within_independent"]
    assert audit["overlapping_source_label"]["n"] == 34
    assert audit["overlapping_source_label"]["n_td"] == 31
    assert audit["overlapping_source_label"]["n_non_td"] == 3
    assert audit["strict_non_overlapping"]["n"] == 8
    cc = res["camp_events_coverage_crosscheck"]
    assert cc["matches_recomputed_indep_n"] is True
    assert cc["matches_recomputed_shared_n"] is True
    assert cc["matches_recomputed_miss_v10"] is True


def test_closed_loop_overrun_hold_requires_received_edge():
    from src.model import CorridorInfo

    g, _ = _tiny_dynamic_graph()
    g.corridors = {
        0: CorridorInfo(
            corridor_id=0, name="C0", edges=[1], undirected_count=1,
            length_m=2000.0, earliest_block_s=100, latest_block_s=100,
        )
    }
    g.corridor_of_edge[1] = 0
    fcfg = cl.CausalFeedConfig(name="crew_test", fire_coverage_frac=0.0, fire_delay_s=300, seed=1)
    topo = cl.build_causal_feed_topology(g, {0: 3600}, fcfg)
    assert 1 in topo.crew_monitored_edges
    feed = cl.CausalTelemetryFeed(topo, fcfg, cadence_s=300, td_step_s=300)
    b_true = [INF_TIME] * g.n_edges
    b_true[1] = 450  # overrun between tick 300 and 600
    v_true = [INF_TIME] * g.n_nodes
    d_real = TimeDependentTravelTimes(D_base=list(g.D), H=g.H, step_s=300)

    obs_300 = feed.build_observation(300, b_true, v_true, d_real.travel_time, {0: 3600}, g)
    assert obs_300.overrun_hold_cids == []
    obs_600 = feed.build_observation(600, b_true, v_true, d_real.travel_time, {0: 3600}, g)
    assert obs_600.overrun_hold_cids == [0]


def test_closed_loop_and_highs_saved_results_invariants():
    res = json.loads((ROOT / "results_exp6/exp6_closed_loop_and_highs.json").read_text(encoding="utf-8"))
    hi = res["deterministic_highs"]
    assert hi["pass"] is True
    assert hi["verdict_P1C_1"] == "PASS"
    assert hi["n_instances"] == 8 and hi["n_repeats"] == 5
    for inst in hi["per_instance"].values():
        assert inst["all_identical"] is True
        assert inst["unique_schedule_hashes"] == 1
        assert inst["unique_solver_logs"] == 1
        assert inst["n_milp_calls_per_run"] > 0

    cl_res = res["closed_loop_clean"]
    assert cl_res["ast_zero_clairvoyance_pass"] is True
    assert cl_res["ast_violations"] == []
    assert cl_res["hidden_future_invariance_all_pass"] is True
    assert len(cl_res["hidden_future_invariance"]) == 4
    for inv in cl_res["hidden_future_invariance"].values():
        assert inv["pass"] is True
        assert inv["mut_profiled_edges"] == inv["orig_profiled_edges"] + 25
    # Verify feed strictly filters edges (received < true blocked on primary feed)
    for snap_info in cl_res["per_snapshot"].values():
        fa = snap_info["feed_audit_world0"]
        assert fa["speed_sensor_edges"] < fa["total_edges"]
        assert fa["received_blocked_edges_by_end"] <= fa["true_blocked_edges_by_end"]
