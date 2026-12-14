"""Unit and invariant test suite for PASS-4 v2 and HazardMemory (Experiment 6).

Verifies:
  1. Bug Fix 1: missing, future-only, dead, stale, and empty-corridor inputs -> UNKNOWN_UNOBSERVED.
  2. Bug Fix 2: single physical flaming residence duration tau_res decoupled from vehicle classes,
     plus exact vectorized radiant flux agreement with `korean_fuel_physics.radiant_heat_flux_kw_m2`.
  3. Strict causality (future fire observations ignored; future heartbeat raises ValueError).
  4. Unconditional vehicle-class monotonicity: p_passable(CIV) <= p_passable(VAN) <= p_passable(ENG).
  5. Burnout monotonicity across flaming decay, tau_res boundary, and post-front debris clearance.
  6. Continuous probabilistic properties, exact threshold alignment, and corridor subdivision invariance.
  7. HazardMemory blackout persistence (30 / 60 / 120 min, Modes 1 & 2, packet drops, reported
     hazards, human clearance, zero silent OPEN, burnout-rate cap enforcement).
  8. Bit-for-bit deterministic replay.
"""
from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.korean_fuel_physics import radiant_heat_flux_kw_m2  # noqa: E402
from src.pass4 import (  # noqa: E402
    FLAMING_RESIDENCE_S,
    UNCONFIRMED_CLEARANCE_P_CAP,
    UNOBSERVED_P_PASSABLE,
    VIS_CRIT_M,
    HazardMechanism,
    HazardMemory,
    PASS4Config,
    PassabilityStatus,
    VehicleClass,
    evaluate_corridor_tcp,
    evaluate_pass4_point,
    solid_flame_radiant_flux_vec,
)


def _eval_digest(evals: list) -> str:
    payload = [asdict(ev) for ev in evals]
    blob = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


# ---------------------------------------------------------------------------
# 1. Bug Fix 1: Missing / Future-Only / Timed-Out Telemetry -> UNKNOWN_UNOBSERVED
# ---------------------------------------------------------------------------

def test_missing_empty_fire_input_never_open():
    empty_xy = np.zeros((0, 2), dtype=float)
    empty_t = np.zeros((0,), dtype=float)
    for vc in VehicleClass:
        ev = evaluate_pass4_point(
            road_xy=(0.0, 0.0),
            t_eval_s=1000.0,
            fire_xy=empty_xy,
            fire_t_s=empty_t,
            wind_mps=8.0,
            wind_from_deg=270.0,
            vehicle_class=vc,
        )
        assert ev.status == PassabilityStatus.UNKNOWN_UNOBSERVED
        assert ev.dominant_mechanism == HazardMechanism.TELEMETRY_GAP
        assert ev.telemetry_observed is False
        assert ev.requires_human_review is True
        assert ev.blocked is True
        assert ev.speed_factor == 0.0
        assert ev.p_passable == pytest.approx(UNOBSERVED_P_PASSABLE)
        assert ev.p_blocked == pytest.approx(1.0 - UNOBSERVED_P_PASSABLE)


def test_future_only_fire_input_never_open():
    fire_xy = np.array([[50.0, 0.0], [100.0, 0.0]], dtype=float)
    fire_t = np.array([2000.0, 2500.0], dtype=float)
    for vc in VehicleClass:
        ev = evaluate_pass4_point(
            road_xy=(0.0, 0.0),
            t_eval_s=1000.0,
            fire_xy=fire_xy,
            fire_t_s=fire_t,
            wind_mps=10.0,
            wind_from_deg=270.0,
            vehicle_class=vc,
        )
        assert ev.status == PassabilityStatus.UNKNOWN_UNOBSERVED
        assert ev.dominant_mechanism == HazardMechanism.TELEMETRY_GAP
        assert ev.telemetry_observed is False
        assert ev.requires_human_review is True
        assert ev.blocked is True


def test_telemetry_dead_or_timed_out_never_open():
    fire_xy = np.array([[5000.0, 0.0]], dtype=float)
    fire_t = np.array([0.0], dtype=float)

    ev_dead = evaluate_pass4_point(
        road_xy=(0.0, 0.0),
        t_eval_s=100.0,
        fire_xy=fire_xy,
        fire_t_s=fire_t,
        wind_mps=5.0,
        wind_from_deg=270.0,
        telemetry_alive=False,
    )
    assert ev_dead.status == PassabilityStatus.UNKNOWN_UNOBSERVED
    assert ev_dead.telemetry_observed is False
    assert ev_dead.requires_human_review is True
    assert ev_dead.blocked is True

    ev_stale = evaluate_pass4_point(
        road_xy=(0.0, 0.0),
        t_eval_s=2500.0,
        fire_xy=fire_xy,
        fire_t_s=fire_t,
        wind_mps=5.0,
        wind_from_deg=270.0,
        telemetry_last_update_s=100.0,  # 2400 s > 1800 s timeout
    )
    assert ev_stale.status == PassabilityStatus.UNKNOWN_UNOBSERVED
    assert ev_stale.telemetry_observed is False
    assert ev_stale.requires_human_review is True
    assert ev_stale.blocked is True
    assert ev_stale.telemetry_age_s == pytest.approx(2400.0)


def test_empty_corridor_tcp_never_open():
    for vc in VehicleClass:
        ev = evaluate_corridor_tcp([], is_expressway=True, vehicle_class=vc)
        assert ev.status == PassabilityStatus.UNKNOWN_UNOBSERVED
        assert ev.dominant_mechanism == HazardMechanism.TELEMETRY_GAP
        assert ev.telemetry_observed is False
        assert ev.requires_human_review is True
        assert ev.blocked is True


# ---------------------------------------------------------------------------
# 2. Strict Causality Checks
# ---------------------------------------------------------------------------

def test_strict_causality_future_fire_observations_ignored():
    rng = np.random.default_rng(20261214)
    past_xy = np.array([[-300.0, 0.0], [-800.0, 200.0]], dtype=float)
    past_t = np.array([100.0, 500.0], dtype=float)

    # Append extreme future fire sources directly on top of the road at t > 1000
    fut_xy = np.vstack([past_xy, np.array([[0.0, 0.0], [10.0, 0.0]], dtype=float)])
    fut_t = np.concatenate([past_t, np.array([1000.001, 1200.0], dtype=float)])

    for vc in VehicleClass:
        ev_past = evaluate_pass4_point(
            road_xy=(0.0, 0.0),
            t_eval_s=1000.0,
            fire_xy=past_xy,
            fire_t_s=past_t,
            wind_mps=12.0,
            wind_from_deg=270.0,
            vehicle_class=vc,
        )
        ev_with_fut = evaluate_pass4_point(
            road_xy=(0.0, 0.0),
            t_eval_s=1000.0,
            fire_xy=fut_xy,
            fire_t_s=fut_t,
            wind_mps=12.0,
            wind_from_deg=270.0,
            vehicle_class=vc,
        )
        assert ev_past == ev_with_fut

    # Future telemetry heartbeat must raise ValueError
    with pytest.raises(ValueError, match="Non-causal"):
        evaluate_pass4_point(
            road_xy=(0.0, 0.0),
            t_eval_s=1000.0,
            fire_xy=past_xy,
            fire_t_s=past_t,
            wind_mps=5.0,
            wind_from_deg=270.0,
            telemetry_last_update_s=1005.0,
        )

    # Non-chronological HazardMemory update must raise ValueError
    mem = HazardMemory()
    ev0 = evaluate_pass4_point(
        road_xy=(0.0, 0.0),
        t_eval_s=1000.0,
        fire_xy=past_xy,
        fire_t_s=past_t,
        wind_mps=float(rng.uniform(3.0, 12.0)),
        wind_from_deg=270.0,
    )
    mem.update("seg_1", 1000.0, ev0)
    with pytest.raises(ValueError, match="Non-chronological"):
        mem.update("seg_1", 999.0, ev0)


# ---------------------------------------------------------------------------
# 3. Bug Fix 2: Decoupled Combustion Physics & Radiant Flux Exactness
# ---------------------------------------------------------------------------

def test_decoupled_physical_flaming_residence_across_vehicle_classes():
    cfg = PASS4Config()
    assert cfg.flaming_residence_s == FLAMING_RESIDENCE_S == 3600.0
    assert not hasattr(cfg, "flaming_residence_s_eng")

    fire_xy = np.array([[-120.0, 0.0]], dtype=float)
    fire_t = np.array([0.0], dtype=float)

    # At 2400 s (40 min — previously ENG wrongly extinguished at 1800 s while CIV stayed active!)
    evals_40m = {
        vc: evaluate_pass4_point(
            road_xy=(0.0, 0.0),
            t_eval_s=2400.0,
            fire_xy=fire_xy,
            fire_t_s=fire_t,
            wind_mps=8.0,
            wind_from_deg=270.0,
            vehicle_class=vc,
            cfg=cfg,
        )
        for vc in VehicleClass
    }
    # Active flaming source count and physical visibility/radiant flux are identical across all classes
    assert evals_40m[VehicleClass.CIV].active_sources_count == 1
    assert evals_40m[VehicleClass.VAN].active_sources_count == 1
    assert evals_40m[VehicleClass.ENG].active_sources_count == 1
    assert evals_40m[VehicleClass.CIV].visibility_m == evals_40m[VehicleClass.ENG].visibility_m
    assert evals_40m[VehicleClass.CIV].radiant_flux_kw_m2 == evals_40m[VehicleClass.ENG].radiant_flux_kw_m2

    # Right after tau_res (3601 s), ALL three classes simultaneously see 0 active flaming sources
    for vc in VehicleClass:
        ev_post = evaluate_pass4_point(
            road_xy=(0.0, 0.0),
            t_eval_s=3601.0,
            fire_xy=fire_xy,
            fire_t_s=fire_t,
            wind_mps=8.0,
            wind_from_deg=270.0,
            vehicle_class=vc,
            cfg=cfg,
        )
        assert ev_post.active_sources_count == 0


def test_vectorized_radiant_flux_matches_korean_fuel_physics():
    dists = np.array([1.0, 5.0, 15.0, 40.0, 120.0, 300.0])
    lfs = np.array([2.5, 6.0, 12.0, 18.0, 25.0, 8.0])
    wfs = np.maximum(20.0, 3.5 * lfs)
    vec = solid_flame_radiant_flux_vec(dists, lfs, wfs, flame_temp_k=1400.0, emissivity=0.939)
    for d, lf, wf, v in zip(dists, lfs, wfs, vec):
        scalar = radiant_heat_flux_kw_m2(
            d_m=float(d),
            flame_length_m=float(lf),
            front_width_m=float(wf),
            flame_temp_k=1400.0,
            emissivity=0.939,
        )
        assert v == pytest.approx(scalar, abs=1.0e-12, rel=1.0e-12)


# ---------------------------------------------------------------------------
# 4. Vehicle-Class Monotonicity (Exhaustive Stress Sweep)
# ---------------------------------------------------------------------------

def test_vehicle_class_monotonicity_500_random_scenarios():
    rng = np.random.default_rng(42)
    for _ in range(500):
        n_src = int(rng.integers(1, 6))
        f_xy = rng.uniform(-1500.0, 1500.0, size=(n_src, 2))
        f_t = rng.uniform(0.0, 5000.0, size=(n_src,))
        t_eval = float(np.min(f_t) + rng.uniform(0.0, 16000.0))
        wind_mps = float(rng.uniform(0.0, 22.0))
        wind_deg = float(rng.uniform(0.0, 360.0))
        slope = float(rng.uniform(0.0, 55.0))
        burn = str(rng.choice(["low", "moderate", "extreme"]))
        cfg = PASS4Config(burn_condition=burn)

        res = {
            vc: evaluate_pass4_point(
                road_xy=(0.0, 0.0),
                t_eval_s=t_eval,
                fire_xy=f_xy,
                fire_t_s=f_t,
                wind_mps=wind_mps,
                wind_from_deg=wind_deg,
                road_slope_pct=slope,
                vehicle_class=vc,
                cfg=cfg,
            )
            for vc in VehicleClass
        }
        p_civ = res[VehicleClass.CIV].p_passable
        p_van = res[VehicleClass.VAN].p_passable
        p_eng = res[VehicleClass.ENG].p_passable

        assert 0.0 <= p_civ <= 1.0
        assert 0.0 <= p_van <= 1.0
        assert 0.0 <= p_eng <= 1.0
        assert p_civ <= p_van + 1.0e-12
        assert p_van <= p_eng + 1.0e-12
        assert res[VehicleClass.CIV].p_blocked == pytest.approx(1.0 - p_civ, abs=1.0e-15)
        # If ENG is blocked, VAN and CIV must also be blocked; if VAN is blocked, CIV must be blocked
        if res[VehicleClass.ENG].blocked:
            assert res[VehicleClass.VAN].blocked
            assert res[VehicleClass.CIV].blocked
        if res[VehicleClass.VAN].blocked:
            assert res[VehicleClass.CIV].blocked


def test_corridor_subdivision_invariance():
    fire_xy = np.array([[-400.0, 0.0]], dtype=float)
    fire_t = np.array([0.0], dtype=float)
    seg = evaluate_pass4_point(
        road_xy=(0.0, 0.0),
        t_eval_s=600.0,
        fire_xy=fire_xy,
        fire_t_s=fire_t,
        wind_mps=8.0,
        wind_from_deg=270.0,
        vehicle_class=VehicleClass.CIV,
    )
    c1 = evaluate_corridor_tcp([seg], is_expressway=True, vehicle_class=VehicleClass.CIV)
    c10 = evaluate_corridor_tcp([seg] * 10, is_expressway=True, vehicle_class=VehicleClass.CIV)
    assert c1.p_passable == pytest.approx(c10.p_passable, abs=1.0e-15)
    assert c1.blocked == c10.blocked
    assert c1.status == c10.status


# ---------------------------------------------------------------------------
# 5. Burnout Monotonicity (Stateless & With HazardMemory)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("vc", [VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG])
def test_burnout_monotonicity_direct_burnover(vc: VehicleClass):
    # Direct burnover at road origin (dist = 0 -> front_dist = 0 immediately)
    fire_xy = np.array([[0.0, 0.0]], dtype=float)
    fire_t = np.array([0.0], dtype=float)
    times = [0.0, 300.0, 900.0, 1500.0, 2400.0, 3599.0, 3600.0, 3601.0, 5400.0, 9000.0, 14400.0, 14401.0, 18000.0]

    prev_p = -1.0
    mem = HazardMemory()
    prev_p_mem = -1.0
    for t in times:
        ev = evaluate_pass4_point(
            road_xy=(0.0, 0.0),
            t_eval_s=t,
            fire_xy=fire_xy,
            fire_t_s=fire_t,
            wind_mps=10.0,
            wind_from_deg=270.0,
            vehicle_class=vc,
        )
        assert ev.p_passable >= prev_p - 1.0e-12, f"Burnout monotonicity violated for {vc} at t={t}"
        prev_p = ev.p_passable

        ev_m = mem.update("seg_burn", t, ev)
        assert ev_m.p_passable >= prev_p_mem - 1.0e-12, f"HazardMemory burnout monotonicity violated for {vc} at t={t}"
        prev_p_mem = ev_m.p_passable

    # After tau_res + tau_debris = 14400 s under live telemetry, all classes reopen to OPEN
    assert prev_p == pytest.approx(1.0)
    assert prev_p_mem == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 6. Upgrade #4: HazardMemory Blackout Persistence & Zero Silent OPEN
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("blackout_min", [30, 60, 120])
def test_blackout_persistence_mode1_and_mode2_zero_silent_open(blackout_min: int):
    fire_xy = np.array([[0.0, 0.0]], dtype=float)
    fire_t = np.array([0.0], dtype=float)
    empty_xy = np.zeros((0, 2), dtype=float)
    empty_t = np.zeros((0,), dtype=float)

    # Independent HazardMemory instances per class to verify unconditional class monotonicity
    mems_m1 = {vc: HazardMemory() for vc in VehicleClass}
    mems_m2 = {vc: HazardMemory() for vc in VehicleClass}

    # t = 300 s: live observation confirms active fire blocking road
    for vc in VehicleClass:
        ev1 = mems_m1[vc].evaluate_and_update(
            "road_A", (0.0, 0.0), 300.0, fire_xy, fire_t,
            wind_mps=12.0, wind_from_deg=270.0, vehicle_class=vc, telemetry_last_update_s=300.0,
        )
        ev2 = mems_m2[vc].evaluate_and_update(
            "road_A", (0.0, 0.0), 300.0, fire_xy, fire_t,
            wind_mps=12.0, wind_from_deg=270.0, vehicle_class=vc, telemetry_last_update_s=300.0,
        )
        assert ev1.blocked is True and ev2.blocked is True

    # Simulate blackout from t = 600 s through 300 + blackout_min * 60
    t_end = 300.0 + blackout_min * 60.0
    step_times = np.arange(600.0, t_end + 1.0, 300.0)
    for t in step_times:
        p_m1 = {}
        p_m2 = {}
        for vc in VehicleClass:
            # Mode 1: total feed drop (empty buffer, telemetry_alive=False)
            ev1 = mems_m1[vc].evaluate_and_update(
                "road_A", (0.0, 0.0), float(t), empty_xy, empty_t,
                wind_mps=12.0, wind_from_deg=270.0, vehicle_class=vc,
                telemetry_alive=False, telemetry_last_update_s=300.0,
            )
            assert ev1.status == PassabilityStatus.PERSISTENT_HAZARD
            assert ev1.blocked is True
            assert ev1.telemetry_observed is False
            assert ev1.requires_human_review is True
            assert ev1.p_passable <= UNCONFIRMED_CLEARANCE_P_CAP[vc] + 1.0e-12
            rec1 = mems_m1[vc].get_record("road_A", vc)
            assert ev1.p_passable <= mems_m1[vc].burnout_cap(rec1, float(t), vc) + 1.0e-12
            p_m1[vc] = ev1.p_passable

            # Mode 2: frozen pre-blackout buffer aging out without heartbeat
            ev2 = mems_m2[vc].evaluate_and_update(
                "road_A", (0.0, 0.0), float(t), fire_xy, fire_t,
                wind_mps=12.0, wind_from_deg=270.0, vehicle_class=vc,
                telemetry_alive=True, telemetry_last_update_s=300.0,
            )
            assert ev2.blocked is True
            assert ev2.status != PassabilityStatus.OPEN
            if t - 300.0 > PASS4Config().telemetry_timeout_s:
                assert ev2.status == PassabilityStatus.PERSISTENT_HAZARD
                assert ev2.telemetry_observed is False
                assert ev2.requires_human_review is True
                assert ev2.p_passable <= UNCONFIRMED_CLEARANCE_P_CAP[vc] + 1.0e-12
            p_m2[vc] = ev2.p_passable

        # Vehicle-class monotonicity preserved throughout blackout
        assert p_m1[VehicleClass.CIV] <= p_m1[VehicleClass.VAN] + 1.0e-12
        assert p_m1[VehicleClass.VAN] <= p_m1[VehicleClass.ENG] + 1.0e-12
        assert p_m2[VehicleClass.CIV] <= p_m2[VehicleClass.VAN] + 1.0e-12
        assert p_m2[VehicleClass.VAN] <= p_m2[VehicleClass.ENG] + 1.0e-12


def test_partial_packet_drop_cannot_bypass_burnout_envelope():
    mem = HazardMemory()
    # t = 0: fire directly on road -> BLOCKED
    ev0 = mem.evaluate_and_update(
        "seg_pkt", (0.0, 0.0), 0.0,
        np.array([[0.0, 0.0], [10000.0, 0.0]]), np.array([0.0, 0.0]),
        wind_mps=10.0, wind_from_deg=270.0, vehicle_class=VehicleClass.CIV,
    )
    assert ev0.blocked is True
    p0 = ev0.p_passable

    # t = 600 s (10 min, still inside peak flaming plateau): local fire packet dropped,
    # only distant 10 km source remains in live feed!
    ev_drop = mem.evaluate_and_update(
        "seg_pkt", (0.0, 0.0), 600.0,
        np.array([[10000.0, 0.0]]), np.array([600.0]),
        wind_mps=10.0, wind_from_deg=270.0, vehicle_class=VehicleClass.CIV,
    )
    assert ev_drop.blocked is True
    assert ev_drop.status == PassabilityStatus.PERSISTENT_HAZARD
    assert ev_drop.requires_human_review is True
    assert ev_drop.p_passable <= p0 + 1.0e-12


def test_previously_open_segment_transitions_to_unknown_on_blackout_and_human_clearance():
    mem = HazardMemory()
    distant_xy = np.array([[15000.0, 0.0]], dtype=float)
    distant_t = np.array([0.0], dtype=float)

    ev_open = mem.evaluate_and_update(
        "seg_clear", (0.0, 0.0), 0.0, distant_xy, distant_t,
        wind_mps=4.0, wind_from_deg=90.0, vehicle_class=VehicleClass.CIV,
        telemetry_last_update_s=0.0,
    )
    assert ev_open.status == PassabilityStatus.OPEN
    assert ev_open.blocked is False

    # Feed goes silent for 45 min (> 30 min timeout) -> must NEVER remain silently OPEN
    ev_stale = mem.evaluate_and_update(
        "seg_clear", (0.0, 0.0), 2700.0, distant_xy, distant_t,
        wind_mps=4.0, wind_from_deg=90.0, vehicle_class=VehicleClass.CIV,
        telemetry_last_update_s=0.0,
    )
    assert ev_stale.status == PassabilityStatus.UNKNOWN_UNOBSERVED
    assert ev_stale.dominant_mechanism == HazardMechanism.TELEMETRY_GAP
    assert ev_stale.blocked is True
    assert ev_stale.requires_human_review is True
    assert ev_stale.telemetry_observed is False

    # External hazard report + persistence across empty feed + explicit human clearance
    mem.record_reported_hazard("seg_rep", 100.0, mechanism=HazardMechanism.DEBRIS_POST, p_passable=0.05)
    ev_pers = mem.evaluate_and_update(
        "seg_rep", (0.0, 0.0), 1200.0, np.zeros((0, 2)), np.zeros((0,)),
        wind_mps=4.0, wind_from_deg=90.0, vehicle_class=VehicleClass.CIV,
        telemetry_alive=False,
    )
    assert ev_pers.status == PassabilityStatus.PERSISTENT_HAZARD
    assert ev_pers.blocked is True

    mem.confirm_human_clearance("seg_rep", 1500.0)
    ev_cleared = mem.evaluate_and_update(
        "seg_rep", (0.0, 0.0), 1600.0, distant_xy, np.array([1600.0]),
        wind_mps=4.0, wind_from_deg=90.0, vehicle_class=VehicleClass.CIV,
        telemetry_last_update_s=1600.0,
    )
    assert ev_cleared.status == PassabilityStatus.OPEN
    assert ev_cleared.blocked is False


# ---------------------------------------------------------------------------
# 7. Deterministic Replay
# ---------------------------------------------------------------------------

def test_deterministic_replay_identical_digests():
    def _run_trace() -> str:
        mem = HazardMemory()
        f_xy = np.array([[-250.0, 20.0], [-100.0, -10.0], [50.0, 0.0]], dtype=float)
        f_t = np.array([0.0, 600.0, 1200.0], dtype=float)
        out = []
        for step in range(20):
            t = step * 300.0
            alive = not (6 <= step <= 11)  # 30-min blackout
            for vc in VehicleClass:
                ev = mem.evaluate_and_update(
                    "corridor_0",
                    (0.0, 0.0),
                    t,
                    f_xy if alive else np.zeros((0, 2)),
                    f_t if alive else np.zeros((0,)),
                    wind_mps=9.5,
                    wind_from_deg=270.0,
                    road_slope_pct=35.0,
                    vehicle_class=vc,
                    telemetry_alive=alive,
                    telemetry_last_update_s=t if alive else 1500.0,
                )
                out.append(ev)
        return _eval_digest(out)

    d1 = _run_trace()
    d2 = _run_trace()
    assert d1 == d2


def test_mixed_prior_state_blackout_preserves_class_monotonicity():
    """Even if CIV was blocked and ENG was OPEN prior to blackout in independent trackers,
    PERSISTENT_HAZARD(CIV) <= UNCONFIRMED_CAP[CIV] <= UNKNOWN_UNOBSERVED(ENG) holds."""
    # Place fire at standoff so CIV is blocked while ENG is unambiguously OPEN (p >= 0.85)
    fire_xy = np.array([[-450.0, 0.0]], dtype=float)
    fire_t = np.array([0.0], dtype=float)
    mems = {vc: HazardMemory() for vc in VehicleClass}
    ev0 = {
        vc: mems[vc].evaluate_and_update(
            "seg_mix", (0.0, 0.0), 100.0, fire_xy, fire_t,
            wind_mps=7.0, wind_from_deg=270.0, vehicle_class=vc,
            telemetry_last_update_s=100.0,
        )
        for vc in VehicleClass
    }
    assert ev0[VehicleClass.CIV].blocked is True
    assert ev0[VehicleClass.ENG].blocked is False
    assert ev0[VehicleClass.ENG].p_passable >= 0.85

    # 120-min blackout
    for t in [600.0, 2400.0, 4200.0, 7300.0]:
        out = {
            vc: mems[vc].evaluate_and_update(
                "seg_mix", (0.0, 0.0), t, np.zeros((0, 2)), np.zeros((0,)),
                wind_mps=7.0, wind_from_deg=270.0, vehicle_class=vc,
                telemetry_alive=False, telemetry_last_update_s=100.0,
            )
            for vc in VehicleClass
        }
        assert out[VehicleClass.CIV].p_passable <= out[VehicleClass.VAN].p_passable + 1.0e-12
        assert out[VehicleClass.VAN].p_passable <= out[VehicleClass.ENG].p_passable + 1.0e-12
        for vc in VehicleClass:
            assert out[vc].blocked is True
            assert out[vc].status != PassabilityStatus.OPEN
            assert out[vc].requires_human_review is True


def test_coupled_multi_mechanism_joint_blocking():
    """When neither thermal nor smoke alone crosses 0.50, joint p_thermal * p_smoke < 0.50 blocks."""
    fire_xy = np.array([[-320.0, 0.0]], dtype=float)
    fire_t = np.array([0.0], dtype=float)
    ev = evaluate_pass4_point(
        road_xy=(0.0, 0.0),
        t_eval_s=100.0,
        fire_xy=fire_xy,
        fire_t_s=fire_t,
        wind_mps=7.0,
        wind_from_deg=270.0,
        vehicle_class=VehicleClass.ENG,
    )
    assert ev.p_thermal > 0.50
    assert ev.p_smoke > 0.50
    assert ev.p_passable == pytest.approx(ev.p_thermal * ev.p_smoke * ev.p_debris, abs=1.0e-12)
    assert ev.p_passable < 0.50
    assert ev.blocked is True
    assert ev.requires_human_review is True


def test_exact_smoke_threshold_alignment_and_probabilistic_bounds():
    cfg = PASS4Config(use_slope_wind=False, use_directional_advection=False, use_burnout=False)
    # Place fire far enough thermally (1000 m upwind of road) so only smoke affects road
    fire_xy = np.array([[-1200.0, 0.0]], dtype=float)
    fire_t = np.array([0.0], dtype=float)
    ev = evaluate_pass4_point(
        road_xy=(0.0, 0.0),
        t_eval_s=100.0,
        fire_xy=fire_xy,
        fire_t_s=fire_t,
        wind_mps=6.0,
        wind_from_deg=270.0,
        vehicle_class=VehicleClass.CIV,
        cfg=cfg,
    )
    assert ev.telemetry_observed is True
    assert 0.0 <= ev.p_passable <= 1.0
    assert ev.p_blocked == pytest.approx(1.0 - ev.p_passable, abs=1.0e-15)
    assert (ev.visibility_m < VIS_CRIT_M[VehicleClass.CIV]) == (ev.p_smoke < 0.50)


def test_mode2_frozen_buffer_aging_past_tau_res_within_30min_stays_blocked():
    """Regression test: if a pre-blackout fire disc arrived 50 min before feed freeze,
    wall-clock aging past tau_res=60 min during a frozen feed MUST NOT unblock the road."""
    fire_xy = np.array([[0.0, 0.0]], dtype=float)
    fire_t = np.array([0.0], dtype=float)
    mems = {vc: HazardMemory() for vc in VehicleClass}

    # t = 3000 s (50 min after ignition): live feed confirms road still blocked
    for vc in VehicleClass:
        ev0 = mems[vc].evaluate_and_update(
            "seg_m2", (0.0, 0.0), 3000.0, fire_xy, fire_t,
            wind_mps=12.0, wind_from_deg=270.0, vehicle_class=vc,
            telemetry_last_update_s=3000.0,
        )
        assert ev0.blocked is True

    # t = 3900 s (15 min into Mode 2 frozen feed: < 30 min hard timeout, but old disc is now 65 min > tau_res!)
    for vc in VehicleClass:
        ev_frozen = mems[vc].evaluate_and_update(
            "seg_m2", (0.0, 0.0), 3900.0, fire_xy, fire_t,
            wind_mps=12.0, wind_from_deg=270.0, vehicle_class=vc,
            telemetry_alive=True, telemetry_last_update_s=3000.0,
        )
        assert ev_frozen.blocked is True
        assert ev_frozen.status == PassabilityStatus.PERSISTENT_HAZARD
        assert ev_frozen.requires_human_review is True


def test_hazard_memory_chronological_class_monotonicity_randomized():
    """Regression test: 60 randomized multi-step fire/wind/packet-drop trajectories maintain
    p_passable(CIV) <= p_passable(VAN) <= p_passable(ENG) at every step."""
    rng = np.random.default_rng(20261214)
    cfg = PASS4Config()
    for trial in range(60):
        mem = HazardMemory(cfg)
        n_src = int(rng.integers(2, 6))
        f_xy = rng.uniform(-800.0, 800.0, size=(n_src, 2))
        f_t = np.sort(rng.uniform(0.0, 4800.0, size=(n_src,)))
        for step in range(15):
            tf = step * 600.0
            alive = not (step in (6, 7, 8))
            ws = float(rng.uniform(2.0, 16.0))
            wd = float(rng.uniform(0.0, 360.0))
            if alive:
                keep = rng.random(n_src) >= 0.30
                fx_s, ft_s = f_xy[keep], f_t[keep]
            else:
                fx_s, ft_s = np.zeros((0, 2)), np.zeros((0,))
            ps = {}
            for vc in VehicleClass:
                ev = mem.evaluate_and_update(
                    f"seg_{trial}", (0.0, 0.0), tf, fx_s, ft_s,
                    wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                    telemetry_alive=alive, telemetry_last_update_s=tf if alive else 3000.0,
                )
                ps[vc] = ev.p_passable
            assert ps[VehicleClass.CIV] <= ps[VehicleClass.VAN] + 1.0e-12
            assert ps[VehicleClass.VAN] <= ps[VehicleClass.ENG] + 1.0e-12


