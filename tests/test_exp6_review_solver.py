"""Unit and invariant tests for Experiment 6 Review-Solver (Phases A, B, and C)."""
from __future__ import annotations

import json
import math
import random
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_closed_loop_clean import (  # noqa: E402
    FORBIDDEN_CLAIRVOYANT_NAMES,
    verify_zero_clairvoyance_ast,
)
from scripts.run_exp6_closed_loop_v2 import (  # noqa: E402
    CONTROLLER_V2_AST_TARGETS,
    CausalClosedLoopControllerV2,
    audit_v2_ast,
    compute_residual_innovation_alpha,
)
from scripts.run_exp6_fuel_physics_v2 import run_field_validation_21  # noqa: E402
from src import korean_fuel_physics as kfp  # noqa: E402
from src import korean_fuel_physics_v2 as kfp2  # noqa: E402
from src.ctm_traffic import TimeDependentTravelTimes  # noqa: E402
from src.fleet import CertifiedTrip  # noqa: E402
from src.model import INF_TIME, DynamicGraph, RoundTripTask  # noqa: E402
from src.pass4_memory_v2 import (  # noqa: E402
    ORDERED_VEHICLE_CLASSES,
    HazardMemoryV2,
    project_monotone_lattice,
    threshold_blocking_time,
)
from src.pass4_v3 import (  # noqa: E402
    HazardMechanism,
    HazardMemory,
    PASS4Evaluation,
    PASS4V3Config,
    PassabilityStatus,
    VehicleClass,
)
from src.satellite_uncertainty import (  # noqa: E402
    VIIRS_R_PIX_M,
    PairedArrivalResidual,
    chronological_split,
    compute_oneway_latest_departure,
    compute_overpass_clusters,
    evaluate_split_conformal,
    lookup_preceding_gap_s,
    nonnegative_safety_buffer,
    pixel_half_diagonal_m,
    split_conformal_quantile,
    verify_theorem1_lipschitz,
)
from src.solvers import eval_round_trip_all_villages  # noqa: E402


# ---------------------------------------------------------------------------
# Phase A: Continuous Combustion & Radiation Physics (v2)
# ---------------------------------------------------------------------------

def test_phase_a_cfb_endpoint_recovery():
    for ib in (0.0, 1.0, 100.0, 177.0, 1000.0, 50000.0, 250000.0):
        assert kfp2.blended_flame_length_m(0.0, ib) == kfp.byram_flame_length_m(ib)
        assert kfp2.blended_flame_length_m(1.0, ib) == kfp.thomas_crown_flame_length_m(ib)
    assert kfp2.blended_flame_temp_k(0.0) == kfp.DEFAULT_FLAME_TEMP_K
    assert kfp2.blended_flame_temp_k(1.0) == kfp.FLAME_TEMP_HIGH_K


def test_phase_a_crossover_and_strict_monotonicity():
    inv = kfp2.verify_v2_analytical_invariants()
    assert inv["pass"] is True
    assert kfp2.FLAME_LENGTH_CROSSOVER_KW_M < 177.0
    assert math.isclose(kfp2.FLAME_LENGTH_CROSSOVER_KW_M, 176.682635, abs_tol=1e-4)
    assert math.isclose(
        kfp.byram_flame_length_m(kfp2.FLAME_LENGTH_CROSSOVER_KW_M),
        kfp.thomas_crown_flame_length_m(kfp2.FLAME_LENGTH_CROSSOVER_KW_M),
        abs_tol=1e-12,
    )
    # Just above 177 kW/m, Thomas strictly exceeds Byram so L_f strictly increases in CFB
    assert kfp2.blended_flame_length_m(0.0, 177.01) < kfp2.blended_flame_length_m(0.5, 177.01)
    assert kfp2.blended_flame_length_m(0.5, 177.01) < kfp2.blended_flame_length_m(1.0, 177.01)


def test_phase_a_validation_and_edge_cases():
    assert kfp2.finite_depth_emissive_power_kw_m2(0.5, 0.0) == 0.0
    assert kfp2.optical_depth_emissivity(math.inf, 0.7) == 1.0
    assert kfp2.optical_depth_emissivity(5.0, 0.0) == 0.0
    with pytest.raises(ValueError):
        kfp2.blended_flame_length_m(-0.01, 1000.0)
    with pytest.raises(ValueError):
        kfp2.blended_flame_length_m(1.01, 1000.0)
    with pytest.raises(ValueError):
        kfp2.blended_flame_length_m(0.5, -10.0)
    with pytest.raises(ValueError):
        kfp2.finite_depth_emissive_power_kw_m2(0.5, -0.1)


def test_phase_a_i0_ratio_and_stand_ordering():
    chk = kfp2.crown_initiation_ratio_managed_vs_unmanaged("central")
    assert chk["cbh_unmanaged_m"] == 3.8
    assert chk["cbh_managed_m"] == 6.9
    assert math.isclose(chk["ratio_i0_managed_over_unmanaged"], (6.9 / 3.8) ** 1.5, abs_tol=1e-12)
    assert math.isclose(chk["ratio_i0_managed_over_unmanaged"], 2.446799, abs_tol=1e-4)

    # At R_ref=0.15 m/s, FMC=6%, unmanaged pine crowns while managed pine remains on surface
    unm = kfp2.evaluate_stand_fire_and_radiation_v2("PINUS_DENSIFLORA", 0.06, 0.15, slope_deg=20.0, wind_mps=7.0)
    mng = kfp2.evaluate_stand_fire_and_radiation_v2("PINUS_DENSIFLORA_MANAGED", 0.06, 0.15, slope_deg=20.0, wind_mps=7.0)
    oak = kfp2.evaluate_stand_fire_and_radiation_v2("QUERCUS_BROADLEAF", 0.06, 0.15, slope_deg=20.0, wind_mps=7.0)
    assert unm.crown_initiated is True
    assert mng.crown_initiated is False
    assert oak.crown_initiated is False
    assert unm.d_safe_7kw_m > mng.d_safe_7kw_m
    assert unm.d_safe_7kw_sw_m == pytest.approx(unm.delta_sw * unm.d_safe_7kw_m)

    # Monotonicity in slope and wind
    s0 = kfp2.evaluate_stand_fire_and_radiation_v2("PINUS_DENSIFLORA", 0.06, 0.50, slope_deg=0.0, wind_mps=3.0)
    s20 = kfp2.evaluate_stand_fire_and_radiation_v2("PINUS_DENSIFLORA", 0.06, 0.50, slope_deg=20.0, wind_mps=7.0)
    s30 = kfp2.evaluate_stand_fire_and_radiation_v2("PINUS_DENSIFLORA", 0.06, 0.50, slope_deg=30.0, wind_mps=12.0)
    assert s0.d_safe_7kw_sw_m <= s20.d_safe_7kw_sw_m <= s30.d_safe_7kw_sw_m


def test_phase_a_21_burns_field_gate():
    fv = run_field_validation_21()
    assert fv["n_total_burns"] == 21
    sb = fv["summary_buckets"]
    assert sb["a_surface_flame_length_frankman_n7"]["v1"]["median"] == sb["a_surface_flame_length_frankman_n7"]["v2"]["median"]
    assert 0.80 <= sb["b_crown_flame_length_frankman_n2"]["v2"]["median"] <= 1.80
    assert sb["c_thin_surface_emissive_power_rxcadre_n4"]["bias_reduction_1200K"]["median_abs_excess_ratio_drop_pct"] >= 30.0
    assert 0.70 <= sb["e_crown_peak_irradiance_n3"]["v2_1400K_finite_df"]["median"] <= 1.25


# ---------------------------------------------------------------------------
# Phase B: Satellite Uncertainty & Split-Conformal Safety Buffer
# ---------------------------------------------------------------------------

def test_phase_b_split_conformal_exact_rational_rank():
    scores19 = [float(i * 10) for i in range(1, 20)]
    q90, k90, n90, hr90 = split_conformal_quantile(scores19, 0.10)
    assert (k90, n90, hr90, q90) == (18, 19, False, 180.0)
    q95, k95, n95, hr95 = split_conformal_quantile(scores19, 0.05)
    assert (k95, n95, hr95, q95) == (19, 19, False, 190.0)

    # n=18 at alpha=0.05 => ceil(19 * 0.95) = 19 > 18 => +inf (human review)
    q_inf, k_inf, n_inf, hr_inf = split_conformal_quantile(scores19[:18], 0.05)
    assert (k_inf, n_inf, hr_inf) == (19, 18, True)
    assert math.isinf(q_inf)

    # Empty set => +inf
    q0, _, n0, hr0 = split_conformal_quantile([], 0.10)
    assert n0 == 0 and hr0 and math.isinf(q0)

    # Negative quantile clamps to 0.0
    assert nonnegative_safety_buffer(-120.0) == 0.0
    assert math.isinf(nonnegative_safety_buffer(math.inf))


def test_phase_b_zero_causal_leakage():
    def _mk(eid: str, tg: float, r: float) -> PairedArrivalResidual:
        return PairedArrivalResidual(
            event_id=eid, fire_id="f1", event_kind="road_blocked",
            t_ground_s=tg, t_sat_s=tg + r, residual_s=r, matched_sensor="VIIRS",
            matched_radius_m=375.0, r_pix_m=VIIRS_R_PIX_M, wind_mps=5.0, r_eff_ms=0.5,
            delta_t_lag_s=600.0, pixel_term_s=VIIRS_R_PIX_M / 0.5,
            viirs_pixel_term_s=VIIRS_R_PIX_M / 0.5, censoring_bound_s=600.0 + VIIRS_R_PIX_M / 0.5,
            excess_over_bound_s=r - (600.0 + VIIRS_R_PIX_M / 0.5), is_right_censored=False,
        )

    recs = [_mk(f"E{i:02d}", float(i * 100), float((i * 37) % 120 - 20)) for i in range(40)]
    cal, test = chronological_split(recs, frac_cal=0.5)
    assert max(r.t_ground_s for r in cal) < min(r.t_ground_s for r in test)

    res1 = evaluate_split_conformal(cal, test)
    test_mut = [_mk(r.event_id, r.t_ground_s, 1.0e9 if i % 2 == 0 else -1.0e9) for i, r in enumerate(test)]
    res2 = evaluate_split_conformal(cal, test_mut)
    for a in ("0.10", "0.05"):
        assert res1["by_alpha"][a]["q_raw_s"] == res2["by_alpha"][a]["q_raw_s"]
        assert res1["by_alpha"][a]["q_buf_s"] == res2["by_alpha"][a]["q_buf_s"]


def test_phase_b_overpass_clustering_and_rpix():
    assert math.isclose(VIIRS_R_PIX_M, 375.0 / math.sqrt(2.0), abs_tol=1e-12)
    assert math.isclose(pixel_half_diagonal_m(2000.0), 2000.0 / math.sqrt(2.0), abs_tol=1e-12)
    ts = np.array([1000.0, 1120.0, 1200.0, 4000.0, 4060.0, 10000.0])
    reps, gaps = compute_overpass_clusters(ts, cluster_tol_s=900.0, ignition_t_s=100.0)
    assert list(reps) == [1000.0, 4000.0, 10000.0]
    assert list(gaps) == [900.0, 3000.0, 6000.0]
    assert lookup_preceding_gap_s(1120.0, reps, gaps) == 900.0
    assert lookup_preceding_gap_s(4060.0, reps, gaps) == 3000.0
    assert lookup_preceding_gap_s(10000.0, reps, gaps) == 6000.0


def test_phase_b_oneway_matches_p3_and_theorem1_synthetic():
    rng = random.Random(12345)
    for trial in range(15):
        n_nodes = 12
        H = 3600
        tails, heads, durs = [], [], []
        for u in range(n_nodes):
            for _ in range(3):
                v = rng.randrange(n_nodes)
                if v != u:
                    tails.append(u)
                    heads.append(v)
                    durs.append(rng.randint(30, 240))
        n_edges = len(tails)
        shelters = {0, 1}
        waitable = [u in shelters or u >= 2 for u in range(n_nodes)]
        v_block = [[] if u in shelters or rng.random() < 0.35 else [(rng.randint(200, H), H)] for u in range(n_nodes)]
        e_block = []
        for e in range(n_edges):
            tb = rng.randint(100, H) if rng.random() >= 0.30 else INF_TIME
            u, w = tails[e], heads[e]
            if v_block[u]:
                tb = min(tb, v_block[u][0][0])
            if v_block[w]:
                tb = min(tb, max(0, v_block[w][0][0] - durs[e]))
            e_block.append([(tb, H)] if tb <= H else [])
        w_block = [[(max(0, vb[0][0] - 1), H)] if vb else [] for vb in v_block]
        A = [[] for _ in range(n_edges)]
        for e in range(n_edges):
            if heads[e] in shelters:
                A[e] = [(0, H - 120)]
        AN = {s: [(0, H - 120)] for s in shelters}
        g = DynamicGraph(
            H=H, n_nodes=n_nodes, tail=tails, head=heads, D=durs,
            waitable=waitable, forbidden=set(), B=e_block, W=w_block,
            VBlock=v_block, A=A, AN=AN,
        )
        # Verify one-way exact agreement with P3 round-trip when depot == v, tau_load == 0
        ow = compute_oneway_latest_departure(g)
        for v in range(2, 6):
            rt = eval_round_trip_all_villages(
                g, RoundTripTask(depot=v, villages=[v], tau_load=0, depot_ready_t=0, shelters=sorted(shelters))
            )[v]
            rt_latest = rt[-1][1] if rt else None
            assert ow[v] == rt_latest, f"trial={trial} v={v}: ow={ow[v]} != rt={rt_latest}"

        # Verify Theorem 1 across q in {0, 120, 600, 1800, inf}
        task = RoundTripTask(depot=0, villages=list(range(2, n_nodes)), tau_load=120, depot_ready_t=0, shelters=sorted(shelters))
        for q in (0.0, 120.0, 600.0, 1800.0, math.inf):
            res = verify_theorem1_lipschitz(g, task, q, n_random_trials=2, rng_seed=trial)
            assert res["total_violations"] == 0, f"trial={trial} q={q}: {res}"


# ---------------------------------------------------------------------------
# Phase C.1: HazardMemoryV2 Lattice Projection & Threshold Blocking Times
# ---------------------------------------------------------------------------

def _mk_eval(
    vc: VehicleClass,
    p: float,
    *,
    blocked: bool | None = None,
    status: PassabilityStatus = PassabilityStatus.OPEN,
    observed: bool = True,
    review: bool = False,
    speed: float = 1.0,
) -> PASS4Evaluation:
    blk = (p < 0.50) if blocked is None else blocked
    if blk and status == PassabilityStatus.OPEN:
        status = PassabilityStatus.BLOCKED
    return PASS4Evaluation(
        vehicle_class=vc, blocked=blk, status=status, dominant_mechanism=HazardMechanism.HEAT_RAD if blk else HazardMechanism.NONE,
        speed_factor=0.0 if blk else speed, p_passable=p, p_blocked=1.0 - p,
        telemetry_observed=observed, requires_human_review=review,
        delta_cb2022=1.0, radiant_flux_kw_m2=10.0 if blk else 0.0, visibility_m=10000.0,
        min_front_dist_m=50.0, active_sources_count=1,
    )


def test_phase_c1_lattice_projection_properties():
    # Exact yeongdeok_2025:2510 @ 19:10 KST Mode-2 inversion
    raw = {
        VehicleClass.CIV: _mk_eval(VehicleClass.CIV, 0.20, status=PassabilityStatus.PERSISTENT_HAZARD, observed=False, review=True),
        VehicleClass.VAN: _mk_eval(VehicleClass.VAN, 0.22, status=PassabilityStatus.PERSISTENT_HAZARD, observed=False, review=True),
        VehicleClass.ENG: _mk_eval(VehicleClass.ENG, 0.03643, status=PassabilityStatus.BLOCKED, observed=True, review=False),
    }
    proj, clamped = project_monotone_lattice(raw)
    assert proj[VehicleClass.ENG].p_passable == pytest.approx(0.03643)
    assert proj[VehicleClass.VAN].p_passable == pytest.approx(0.03643)
    assert proj[VehicleClass.CIV].p_passable == pytest.approx(0.03643)
    assert clamped == {VehicleClass.CIV: True, VehicleClass.VAN: True, VehicleClass.ENG: False}
    assert proj[VehicleClass.CIV].requires_human_review is True
    assert proj[VehicleClass.CIV].status == PassabilityStatus.PERSISTENT_HAZARD

    # Idempotence
    proj2, clamped2 = project_monotone_lattice(proj)
    assert proj2 == proj
    assert clamped2 == {VehicleClass.CIV: False, VehicleClass.VAN: False, VehicleClass.ENG: False}

    # Boundary case: ENG hard-blocked at p=0.50 while VAN/CIV unblocked at p=0.80 -> all blocked & <= 0.50
    raw_b = {
        VehicleClass.CIV: _mk_eval(VehicleClass.CIV, 0.80, blocked=False, speed=1.0),
        VehicleClass.VAN: _mk_eval(VehicleClass.VAN, 0.70, blocked=False, speed=0.9),
        VehicleClass.ENG: _mk_eval(VehicleClass.ENG, 0.50, blocked=True, speed=0.0),
    }
    pb, _ = project_monotone_lattice(raw_b)
    assert all(pb[vc].blocked and pb[vc].p_passable == 0.50 and pb[vc].speed_factor == 0.0 for vc in ORDERED_VEHICLE_CLASSES)
    assert pb[VehicleClass.CIV].requires_human_review is True


def test_phase_c1_hazard_memory_v2_fixes_mode2_inversion_and_is_deterministic():
    cfg = PASS4V3Config()
    m1 = HazardMemory(cfg.to_v2_compat_config())
    m2 = HazardMemoryV2(cfg)
    m2_ord = HazardMemoryV2(cfg)

    # Tick 0 (t=0): live; CIV=0.35, VAN=0.66 latch (<0.85), ENG=0.92 does NOT latch
    t0 = 0.0
    r0 = {
        VehicleClass.CIV: _mk_eval(VehicleClass.CIV, 0.35),
        VehicleClass.VAN: _mk_eval(VehicleClass.VAN, 0.66, blocked=False),
        VehicleClass.ENG: _mk_eval(VehicleClass.ENG, 0.92, blocked=False),
    }
    for vc in ORDERED_VEHICLE_CLASSES:
        m1.update("seg", t0, r0[vc], telemetry_last_update_s=t0)
    m2.update_all_classes("seg", t0, r0, telemetry_last_update_s=t0)
    for vc in reversed(ORDERED_VEHICLE_CLASSES):
        m2_ord.update("seg", t0, r0[vc], telemetry_last_update_s=t0)

    # Tick 1 (t=1200): Mode-2 stalled heartbeat (last_upd=0, age=20 min <= 30 min), ENG sees 0.036
    t1 = 1200.0
    r1 = {
        VehicleClass.CIV: _mk_eval(VehicleClass.CIV, 0.002),
        VehicleClass.VAN: _mk_eval(VehicleClass.VAN, 0.006),
        VehicleClass.ENG: _mk_eval(VehicleClass.ENG, 0.036),
    }
    o1 = {vc: m1.update("seg", t1, r1[vc], telemetry_last_update_s=t0) for vc in ORDERED_VEHICLE_CLASSES}
    o2 = m2.update_all_classes("seg", t1, r1, telemetry_last_update_s=t0)
    o2_ord = {vc: m2_ord.update("seg", t1, r1[vc], telemetry_last_update_s=t0) for vc in reversed(ORDERED_VEHICLE_CLASSES)}

    # Frozen v1 reproduces inversion: CIV (0.20) > ENG (0.036)
    assert o1[VehicleClass.CIV].p_passable > o1[VehicleClass.ENG].p_passable
    # v2 fixes it strictly, with zero silent OPEN, and ENG->VAN->CIV update matches update_all_classes
    assert o2[VehicleClass.CIV].p_passable <= o2[VehicleClass.VAN].p_passable <= o2[VehicleClass.ENG].p_passable
    assert o2[VehicleClass.CIV].p_passable == pytest.approx(0.036)
    assert all(o2[vc].status != PassabilityStatus.OPEN for vc in ORDERED_VEHICLE_CLASSES)
    assert o2 == o2_ord


def test_phase_c1_threshold_blocking_time_monotonicity():
    rng = random.Random(7)
    times = [float(i * 600) for i in range(30)]
    for _ in range(100):
        pe = [rng.random() for _ in times]
        pv = [min(pe[i], rng.random()) for i in range(len(times))]
        pc = [min(pv[i], rng.random()) for i in range(len(times))]
        tc = threshold_blocking_time(pc, times, tau=0.50)
        tv = threshold_blocking_time(pv, times, tau=0.50)
        te = threshold_blocking_time(pe, times, tau=0.50)
        assert tc <= tv <= te
    assert threshold_blocking_time([0.9, 0.8, 0.5], [0.0, 600.0, 1200.0], tau=0.50) == INF_TIME


# ---------------------------------------------------------------------------
# Phase C.2: Closed-Loop De-Duplication & Zero-Clairvoyance
# ---------------------------------------------------------------------------

def test_phase_c2_ast_zero_clairvoyance_and_planted_leak():
    ok, viols = audit_v2_ast()
    assert ok is True and viols == []

    leaky = """
class CausalClosedLoopControllerV2:
    def peek(self, x):
        return x.esc_oracle_true
def compute_residual_innovation_alpha():
    return 1.0
"""
    ok_l, viols_l = verify_zero_clairvoyance_ast(
        leaky,
        target_symbols=CONTROLLER_V2_AST_TARGETS,
        forbidden_names=FORBIDDEN_CLAIRVOYANT_NAMES,
        check_feed_boundary=False,
    )
    assert ok_l is False
    assert any(v["identifier"] == "esc_oracle_true" for v in viols_l)


def test_phase_c2_residual_innovation_alpha_no_double_counting():
    H = 28800
    b_nom = np.array([2000, 2000, 2000, 2000, 12000], dtype=np.int64)
    b_esc0 = np.array([1000, 1000, 1000, 1000, 6000], dtype=np.int64)  # alpha_e3 = 2.0
    e_ids = np.array([0, 1, 2, 3, 4], dtype=np.int64)

    # Normal world inside E3 envelope (ratio ~ 1.43) + 1 far-ahead spot edge (e=4 at t=500 < 0.5*6000)
    e_ts = np.array([1400, 1400, 1400, 1400, 500], dtype=np.int64)
    hat_a, eff_a, n_val = compute_residual_innovation_alpha(2.0, b_nom, b_esc0, e_ids, e_ts, 1500, H)
    assert n_val == 4  # spot edge excluded from global front scalar
    assert hat_a == pytest.approx(2000.0 / 1400.0, rel=1e-4)
    assert eff_a == pytest.approx(2.0)  # no stacking above alpha_e3!

    # Extreme world beating E3 (ratio = 2.5 > 2.0, still >= 0.5 * 1000 = 500)
    e_ts_fast = np.array([800, 800, 800, 800], dtype=np.int64)
    hat_f, eff_f, n_vf = compute_residual_innovation_alpha(2.0, b_nom, b_esc0, e_ids[:4], e_ts_fast, 900, H)
    assert n_vf == 4
    assert hat_f == pytest.approx(2.5)
    assert eff_f == pytest.approx(2.5)  # max(2.0, 2.5) = 2.5


def test_phase_c2_downstream_corridor_gate():
    g = DynamicGraph(
        H=3600, n_nodes=4, tail=[0, 1, 2], head=[1, 2, 3], D=[60, 60, 60],
        waitable=[True, True, True, True], forbidden=set(),
        B=[[(1800, 3600)], [], [(2000, 3600)]], W=[[], [], [], []],
        VBlock=[[], [], [], []], A=[[], [], [(0, 3480)]], AN={3: [(0, 3480)]},
        corridor_of_edge=[0, None, 1],
    )
    d_td = TimeDependentTravelTimes(D_base=[60, 60, 60], H=3600)
    xy = np.array([[0.0, 0.0], [100.0, 0.0], [200.0, 0.0], [300.0, 0.0]])
    emid = np.array([[50.0, 0.0], [150.0, 0.0], [250.0, 0.0]])
    ctrl = CausalClosedLoopControllerV2(
        g_nom=g, g_esc_0=g, d_esc_0=d_td, initial_holds={}, sh_set={3},
        tau_load=60, nom_wind_unit=(1.0, 0.0), emid=emid, xy=xy, alpha_e3=2.0,
    )
    trip = CertifiedTrip(
        van_id=0, trip_index=0, start_node=1, depart_t=0,
        village=2, village_name="V2", arrive_village_t=60, load_end_t=120,
        depart_village_t=120, shelter=3, shelter_name="S3", arrive_shelter_t=180,
        residents_transported=4, outbound_edges=[(1, 0)], inbound_edges=[(2, 120)],
    )
    assert ctrl.is_downstream_corridor_reached(trip, 0, "OUTBOUND") is False
    # Unrelated edge 0 blocked -> still False!
    ctrl.known_blocked_edges[0] = 300
    ctrl.b_obs_arr[0] = 300
    assert ctrl.is_downstream_corridor_reached(trip, 0, "OUTBOUND") is False
    # Downstream edge 2 experiences innovation -> True!
    ctrl.b_obs_arr[2] = 900
    assert ctrl.is_downstream_corridor_reached(trip, 0, "OUTBOUND") is True
    assert ctrl.is_downstream_corridor_reached(trip, 0, "LOADING") is True


def test_phase_abc_frozen_artifact_gates():
    fa = ROOT / "results_exp6/exp6_fuel_physics_v2_results.json"
    fb = ROOT / "results_exp6/exp6_satellite_conformal_results.json"
    fc1 = ROOT / "results_exp6/exp6_pass4_memory_v2_results.json"
    fc2 = ROOT / "results_exp6/exp6_closed_loop_v2_results.json"
    if fa.exists():
        da = json.loads(fa.read_text(encoding="utf-8"))
        assert da["verdict_A_1"] == "PASS"
    if fb.exists():
        db = json.loads(fb.read_text(encoding="utf-8"))
        assert db["verdict_B_1"] == "PASS"
    if fc1.exists():
        dc1 = json.loads(fc1.read_text(encoding="utf-8"))
        assert dc1["phase_c1_hazard_memory_v2"]["verdict_C_1"] == "PASS"
        assert dc1["phase_c3_pass4_p3_coupling"]["verdict_C_3"] == "PASS"
    if fc2.exists():
        dc2 = json.loads(fc2.read_text(encoding="utf-8"))
        assert dc2["ast_zero_clairvoyance_pass"] is True
        assert dc2["hidden_future_invariance_all_pass"] is True
        assert dc2["verdict_C_2"] == "PASS"
