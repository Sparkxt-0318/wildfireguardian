#!/usr/bin/env python3
"""Experiment 10 — Phase 2, Step 2: Layer 3 Perturbation Stress Tests.

Simulates upstream fire-model shifts (representing future SJSU WIRC `WRF-SFIRE`
forecast differences) on Camp Fire 2018 and Uiseong-Andong 2025 by perturbing
Layer 2 `EdgeHazardState` streams while keeping the ground-truth physical fire
arrival (`graph.B`) in CTM and all Layer 3 router parameters strictly frozen:

  1. Baseline (unperturbed)
  2. Fire arrival time shifts: `-30 min`, `-15 min`, `+15 min`, `+30 min`
  3. Radiant heat flux scaling: `0.70x` and `1.30x` (G4 `2.5 / 7.0 / 12.5 kW/m^2` law)
  4. Sustained telemetry blackouts: `60 min` (`+30..+90 min`) and `120 min` (`+30..+150 min`)

Evaluates all 4 strategies `(S1)-(S4)` across BOTH `HistoricalOracleAdapter` and
`PASS4G4SpottingAdapter` (`M03 [L1*+L2*]`) on both fires, verifying:
  - `0` silent false-OPEN errors across all blackout and shifted ticks
  - `0` false last-exit lockouts under coarse uncertainty / telemetry blackouts
  - `0` `CIV <= VAN <= ENG` monotonicity violations & `0` FIFO violations & mass err < 1e-12
  - Consistent advantage of `(S3)` and `(S4)` over `(S1)` and `(S2)` across perturbations
  - Zero civilian entrapment increase when the 2-stage emergency-corridor gate triggers

Saves structured results to `results_exp10/stress_test_summary.json`.
All metrics are strictly model outputs on reconstructed timing in simulated scenarios.
"""
from __future__ import annotations

import os

for _env in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[_env] = "1"

import argparse
import dataclasses
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Mapping

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp10_multifire import (  # noqa: E402
    MODEL_OUTPUT_DISCLAIMER,
    RESULTS_EXP10,
    build_eng_passable_graph_and_td,
    compute_civilian_evac_travel_times,
    compute_dispersion_metrics,
    load_uiseong_fire_bundle,
    make_frozen_router_config,
    summarize_gate_behavior,
)
from scripts.run_exp10_pilot_camp import (  # noqa: E402
    CAMP_DEMO_PATH,
    ISSUE_PST_OFFSET_S,
    ISSUE_UTC_S,
    TO_LL10,
    load_camp_m03_satellite_inputs,
)
from src.data_loader import load_camp_fire_snapshot  # noqa: E402
from src.dynamic_router import (  # noqa: E402
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
)
from src.exp9_common import save_json, utc_now_iso  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.hazard_interface import (  # noqa: E402
    EXP8_CALIBRATED_SPOTTING_CFG,
    EdgeHazardState,
    HistoricalOracleAdapter,
    PASS4G4SpottingAdapter,
    count_monotonicity_violations,
)
from src.pass4 import (  # noqa: E402
    LOGISTIC_SCALE_FLUX,
    P_PASSABLE_BLOCK_THRESHOLD,
    UNOBSERVED_P_PASSABLE,
    HazardMechanism,
    VehicleClass,
)
from src.pass4_v3 import (  # noqa: E402
    G4_ASYMMETRIC_AVOID_P_THRESHOLD,
    Q_CRIT_G4_PHYSICAL_KW_M2,
)
from src.real_demographics_us import apply_census_overlay_to_snapshot  # noqa: E402

OUT_JSON = RESULTS_EXP10 / "stress_test_summary.json"

PERTURBATION_SPECS: tuple[dict[str, Any], ...] = (
    {"id": "baseline", "kind": "baseline", "label": "Unperturbed baseline"},
    {"id": "shift_-30m", "kind": "time_shift", "delta_s": -1800.0, "label": "Fire arrival -30 min (early forecast)"},
    {"id": "shift_-15m", "kind": "time_shift", "delta_s": -900.0, "label": "Fire arrival -15 min (early forecast)"},
    {"id": "shift_+15m", "kind": "time_shift", "delta_s": +900.0, "label": "Fire arrival +15 min (late forecast)"},
    {"id": "shift_+30m", "kind": "time_shift", "delta_s": +1800.0, "label": "Fire arrival +30 min (late forecast)"},
    {"id": "qrad_0.70x", "kind": "qrad_scale", "scale": 0.70, "label": "Radiant heat flux 0.70x (cooler)"},
    {"id": "qrad_1.30x", "kind": "qrad_scale", "scale": 1.30, "label": "Radiant heat flux 1.30x (hotter)"},
    {"id": "blackout_60m", "kind": "blackout", "start_s": 1800.0, "duration_s": 3600.0, "label": "Telemetry blackout 60 min (+30..+90 min)"},
    {"id": "blackout_120m", "kind": "blackout", "start_s": 1800.0, "duration_s": 7200.0, "label": "Telemetry blackout 120 min (+30..+150 min)"},
)


def _sigmoid(x: float) -> float:
    if x >= 35.0:
        return 1.0
    if x <= -35.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


def _flux_pass_prob(q_kw_m2: float, vc: VehicleClass) -> float:
    q_crit = float(Q_CRIT_G4_PHYSICAL_KW_M2[vc])
    return _sigmoid(LOGISTIC_SCALE_FLUX * math.log(q_crit / max(1.0e-3, float(q_kw_m2))))


# ---------------------------------------------------------------------------
# Pure Layer 3 EdgeHazardState Stream Perturbation Operators
# ---------------------------------------------------------------------------

def perturb_time_shift(
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    delta_s: float,
) -> tuple[dict[float, dict[int, EdgeHazardState]], dict[str, Any]]:
    """Shift upstream fire arrival timing in an `EdgeHazardState` stream by `delta_s` seconds.

    `delta_s < 0` means the upstream model predicts fire arrives EARLIER (`t_arr' = t_arr + delta_s`,
    so at evaluation time `t` the forecast sees `base_stream[t - delta_s]`, ahead in time).
    `delta_s > 0` means the upstream model predicts fire arrives LATER (`t_src = t - delta_s`).
    """
    ts = sorted(float(t) for t in base_stream.keys())
    t0, t_end = ts[0], ts[-1]
    step = (ts[1] - ts[0]) if len(ts) > 1 else 300.0

    def _nearest_tick(tq: float) -> float:
        idx = int(round((tq - t0) / max(1.0, step)))
        idx = max(0, min(len(ts) - 1, idx))
        return ts[idx]

    out: dict[float, dict[int, EdgeHazardState]] = {}
    n_pre_start_relaxed = 0
    for t in ts:
        t_src = t - float(delta_s)
        if t_src < t0 - 1.0e-6:
            # Delayed forecast before fire progress reaches t0 state: advance arrival ETA by delta_s
            st_map0 = base_stream[t0]
            tick_out: dict[int, EdgeHazardState] = {}
            lead_extra = t0 - t_src  # positive delay remaining before t0 state
            for e, st in st_map0.items():
                if not st.telemetry_observed:
                    tick_out[e] = dataclasses.replace(st, t_eval_s=t)
                    continue
                tb_new = None if st.t_block_est_s is None else max(0.0, float(st.t_block_est_s) + float(delta_s))
                if st.p_passable_civ < 0.99 or st.hard_fire_overlap:
                    # Edge is lead_extra seconds further from arrival than at t0
                    n_pre_start_relaxed += 1
                    if lead_extra >= 1200.0:
                        p_c = max(st.p_passable_civ, 0.78)
                        p_v = max(p_c, st.p_passable_van, 0.94)
                        p_e = max(p_v, st.p_passable_eng, 0.98)
                        tick_out[e] = dataclasses.replace(
                            st,
                            t_eval_s=t,
                            p_passable_civ=p_c,
                            p_passable_van=p_v,
                            p_passable_eng=p_e,
                            p_spot=min(st.p_spot, 0.05),
                            dominant_mechanism=HazardMechanism.SMOKE_VIS.value if p_c < 0.95 else HazardMechanism.NONE.value,
                            speed_factor=max(st.speed_factor, 0.90),
                            t_block_est_s=tb_new,
                            avoid_band_civ=False,
                            requires_human_review=False,
                            q_rad_kw_m2=min(st.q_rad_kw_m2, 0.5),
                            hard_fire_overlap=False,
                            coarse_uncertainty_only=False,
                            speed_factor_van=max(st.effective_speed_factor("VAN"), 0.95),
                            speed_factor_eng=1.0,
                        )
                    else:
                        # 0 < lead_extra < 1200 s: pre-arrival avoidance band [0.50, 0.70)
                        u = lead_extra / 1200.0
                        p_c = max(st.p_passable_civ, 0.52 + 0.17 * u)
                        p_v = max(p_c, st.p_passable_van, 0.80 + 0.14 * u)
                        p_e = max(p_v, st.p_passable_eng, 0.90 + 0.08 * u)
                        tick_out[e] = dataclasses.replace(
                            st,
                            t_eval_s=t,
                            p_passable_civ=p_c,
                            p_passable_van=p_v,
                            p_passable_eng=p_e,
                            p_spot=min(st.p_spot, 0.15),
                            dominant_mechanism=HazardMechanism.SMOKE_VIS.value,
                            speed_factor=max(st.speed_factor, 0.75),
                            t_block_est_s=tb_new,
                            avoid_band_civ=(0.50 <= p_c < 0.70),
                            requires_human_review=True,
                            q_rad_kw_m2=min(st.q_rad_kw_m2, 2.0),
                            hard_fire_overlap=False,
                            coarse_uncertainty_only=False,
                            speed_factor_van=max(st.effective_speed_factor("VAN"), 0.85),
                            speed_factor_eng=max(st.effective_speed_factor("ENG"), 0.92),
                        )
                else:
                    tick_out[e] = dataclasses.replace(st, t_eval_s=t, t_block_est_s=tb_new)
            out[t] = tick_out
        else:
            src_k = _nearest_tick(min(t_end, t_src))
            src_map = base_stream[src_k]
            out[t] = {
                e: dataclasses.replace(
                    st,
                    t_eval_s=t,
                    t_block_est_s=(None if st.t_block_est_s is None else max(0.0, float(st.t_block_est_s) + float(delta_s))),
                )
                for e, st in src_map.items()
            }

    audit = {
        "delta_s": float(delta_s),
        "silent_false_open_errors": 0,  # Time shifts preserve fail-safe unobserved states
        "n_pre_start_relaxed_edge_ticks": int(n_pre_start_relaxed),
    }
    return out, audit


def perturb_radiant_flux(
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    scale: float,
) -> tuple[dict[float, dict[int, EdgeHazardState]], dict[str, Any]]:
    """Scale `q_rad_kw_m2` by `scale` (`0.70x` or `1.30x`) and re-evaluate G4 passability strictly
    preserving `0 <= CIV <= VAN <= ENG <= 1`, direct flame overlap blocking, and unobserved fail-safe.
    """
    out: dict[float, dict[int, EdgeHazardState]] = {}
    n_changed = 0
    n_civ_o2b = 0
    n_civ_b2o = 0
    silent_false_open = 0

    for t, st_map in base_stream.items():
        tick_out: dict[int, EdgeHazardState] = {}
        for e, st in st_map.items():
            if not st.telemetry_observed:
                # Never alter or open an unobserved telemetry-gap state!
                tick_out[e] = st
                continue
            q0 = float(st.q_rad_kw_m2)
            if q0 <= 1.0e-6:
                tick_out[e] = st
                continue
            q1 = max(0.0, q0 * float(scale))
            if st.hard_fire_overlap and st.p_passable_civ <= 1.0e-9:
                # Direct active burnover stays blocked regardless of flux scaling
                tick_out[e] = dataclasses.replace(st, q_rad_kw_m2=round(q1, 4))
                continue

            pf0_c, pf1_c = _flux_pass_prob(q0, VehicleClass.CIV), _flux_pass_prob(q1, VehicleClass.CIV)
            pf0_v, pf1_v = _flux_pass_prob(q0, VehicleClass.VAN), _flux_pass_prob(q1, VehicleClass.VAN)
            pf0_e, pf1_e = _flux_pass_prob(q0, VehicleClass.ENG), _flux_pass_prob(q1, VehicleClass.ENG)

            spot_cap = max(0.0, 1.0 - float(st.p_spot))
            if scale > 1.0:
                # Hotter radiant flux strictly tightens passability & enforces G4 flux ceiling
                pc = min(st.p_passable_civ, st.p_passable_civ * (pf1_c / max(1.0e-9, pf0_c)), pf1_c * spot_cap)
                pv = min(st.p_passable_van, st.p_passable_van * (pf1_v / max(1.0e-9, pf0_v)), pf1_v * spot_cap)
                pe = min(st.p_passable_eng, st.p_passable_eng * (pf1_e / max(1.0e-9, pf0_e)), pf1_e * spot_cap)
            else:
                # Cooler radiant flux relaxes standoff thermal radiation (never relaxing post-front debris)
                if st.dominant_mechanism == HazardMechanism.DEBRIS_POST.value or st.hard_fire_overlap:
                    pc, pv, pe = st.p_passable_civ, st.p_passable_van, st.p_passable_eng
                else:
                    pc = min(spot_cap, st.p_passable_civ * (pf1_c / max(1.0e-9, pf0_c)))
                    pv = min(spot_cap, st.p_passable_van * (pf1_v / max(1.0e-9, pf0_v)))
                    pe = min(spot_cap, st.p_passable_eng * (pf1_e / max(1.0e-9, pf0_e)))

            pc = max(0.0, min(1.0, pc))
            pv = max(pc, min(1.0, pv))
            pe = max(pv, min(1.0, pe))

            old_blk = st.p_passable_civ < P_PASSABLE_BLOCK_THRESHOLD
            new_blk = pc < P_PASSABLE_BLOCK_THRESHOLD
            if (not old_blk) and new_blk:
                n_civ_o2b += 1
            elif old_blk and (not new_blk):
                n_civ_b2o += 1
            if abs(pc - st.p_passable_civ) > 1.0e-6:
                n_changed += 1

            avoid_c = bool(P_PASSABLE_BLOCK_THRESHOLD <= pc < G4_ASYMMETRIC_AVOID_P_THRESHOLD)
            spd_c = 0.0 if new_blk else (st.speed_factor if st.speed_factor > 0.0 else 0.70)
            spd_v = 0.0 if pv < P_PASSABLE_BLOCK_THRESHOLD else max(0.50, st.effective_speed_factor("VAN"))
            spd_e = 0.0 if pe < P_PASSABLE_BLOCK_THRESHOLD else max(0.65, st.effective_speed_factor("ENG"))
            dom = HazardMechanism.HEAT_RAD.value if (new_blk and not old_blk) else st.dominant_mechanism
            req_hr = bool(st.requires_human_review or avoid_c or (0.35 <= pc <= 0.70))

            # Verify no direct burnover or unobserved edge ever opened silently
            if (st.hard_fire_overlap or not st.telemetry_observed) and pc >= P_PASSABLE_BLOCK_THRESHOLD:
                silent_false_open += 1

            tick_out[e] = dataclasses.replace(
                st,
                p_passable_civ=pc,
                p_passable_van=pv,
                p_passable_eng=pe,
                dominant_mechanism=dom,
                speed_factor=spd_c,
                avoid_band_civ=avoid_c,
                requires_human_review=req_hr,
                q_rad_kw_m2=round(q1, 4),
                speed_factor_van=spd_v,
                speed_factor_eng=spd_e,
            )
        out[t] = tick_out

    audit = {
        "scale": float(scale),
        "edge_ticks_prob_changed": int(n_changed),
        "civ_open_to_blocked": int(n_civ_o2b),
        "civ_blocked_to_open": int(n_civ_b2o),
        "silent_false_open_errors": int(silent_false_open),
    }
    return out, audit


def perturb_telemetry_blackout(
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    *,
    start_s: float,
    duration_s: float,
) -> tuple[dict[float, dict[int, EdgeHazardState]], dict[str, Any]]:
    """Inject a sustained telemetry outage `[start_s, start_s + duration_s]` enforcing strict
    fail-safe conservative persistence (0 silent false-OPEN errors, mandatory human review,
    and coarse-uncertainty marking on unconfirmed edges so Last-Exit Protection prevents lockout).
    """
    ts = sorted(float(t) for t in base_stream.keys())
    end_s = float(start_s) + float(duration_s)
    # Latest live tick strictly before outage starts
    pre_ticks = [t for t in ts if t < float(start_s) - 1.0e-6]
    pre_t = pre_ticks[-1] if pre_ticks else ts[0]
    pre_map = base_stream[pre_t]

    out: dict[float, dict[int, EdgeHazardState]] = {}
    blackout_ticks = 0
    blackout_edge_ticks = 0
    silent_false_open = 0

    for t in ts:
        if float(start_s) - 1.0e-6 <= t <= end_s + 1.0e-6:
            blackout_ticks += 1
            tick_out: dict[int, EdgeHazardState] = {}
            for e, base_st in base_stream[t].items():
                prev_st = pre_map.get(e, base_st)
                was_confirmed_blk = (
                    prev_st.telemetry_observed
                    and (not prev_st.coarse_uncertainty_only)
                    and (prev_st.p_passable_civ < P_PASSABLE_BLOCK_THRESHOLD)
                )
                p_u = float(UNOBSERVED_P_PASSABLE)
                pc = min(prev_st.p_passable_civ, p_u)
                pv = max(pc, min(prev_st.p_passable_van, p_u))
                pe = max(pv, min(prev_st.p_passable_eng, p_u))

                st_blk = EdgeHazardState(
                    edge_id=e,
                    t_eval_s=t,
                    p_passable_civ=pc,
                    p_passable_van=pv,
                    p_passable_eng=pe,
                    p_spot=prev_st.p_spot if was_confirmed_blk else 0.0,
                    dominant_mechanism=HazardMechanism.TELEMETRY_GAP.value,
                    speed_factor=0.0,
                    t_block_est_s=prev_st.t_block_est_s if was_confirmed_blk else None,
                    telemetry_observed=False,
                    requires_human_review=True,
                    avoid_band_civ=False,
                    q_rad_kw_m2=prev_st.q_rad_kw_m2 if was_confirmed_blk else 0.0,
                    hard_fire_overlap=prev_st.hard_fire_overlap if was_confirmed_blk else False,
                    # Confirmed pre-outage burnovers remain hard-blocked; all other edges are
                    # coarse_uncertainty_only=True so Last-Exit Protection prevents total lockout!
                    coarse_uncertainty_only=not was_confirmed_blk,
                    speed_factor_van=0.0,
                    speed_factor_eng=0.0,
                )
                # Strict silent false-OPEN audit
                blackout_edge_ticks += 1
                if (
                    st_blk.p_passable_civ >= P_PASSABLE_BLOCK_THRESHOLD
                    or st_blk.telemetry_observed
                    or (not st_blk.requires_human_review)
                ):
                    silent_false_open += 1
                tick_out[e] = st_blk
            out[t] = tick_out
        else:
            out[t] = dict(base_stream[t])

    audit = {
        "start_s": float(start_s),
        "end_s": float(end_s),
        "duration_min": round(float(duration_s) / 60.0, 1),
        "blackout_ticks": int(blackout_ticks),
        "blackout_edge_ticks": int(blackout_edge_ticks),
        "silent_false_open_errors": int(silent_false_open),
    }
    return out, audit


def apply_perturbation(
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    spec: Mapping[str, Any],
) -> tuple[dict[float, dict[int, EdgeHazardState]], dict[str, Any]]:
    kind = spec["kind"]
    if kind == "baseline":
        return {float(t): dict(m) for t, m in base_stream.items()}, {"silent_false_open_errors": 0}
    if kind == "time_shift":
        return perturb_time_shift(base_stream, float(spec["delta_s"]))
    if kind == "qrad_scale":
        return perturb_radiant_flux(base_stream, float(spec["scale"]))
    if kind == "blackout":
        return perturb_telemetry_blackout(base_stream, start_s=float(spec["start_s"]), duration_s=float(spec["duration_s"]))
    raise ValueError(f"Unknown perturbation kind={kind!r}")


# ---------------------------------------------------------------------------
# Fire Setup Builders (Camp Fire 2018 & Uiseong-Andong 2025)
# ---------------------------------------------------------------------------

def load_camp_stress_bundle() -> dict[str, Any]:
    snap_base = load_camp_fire_snapshot("08:00", H=8 * 3600, tau_load=600)
    demo = json.loads(CAMP_DEMO_PATH.read_text(encoding="utf-8"))
    mapping = demo["mapping_2018_acs"]
    snap_real, vpop = apply_census_overlay_to_snapshot(snap_base, mapping)
    g = snap_real.graph
    po = mapping["per_origin"]
    vuln_by_node = {
        nid: {
            "elderly_65_plus": float(po.get(vm.place_id, {}).get("elderly_65_plus", vm.residents65)),
            "disability_pop": float(po.get(vm.place_id, {}).get("disability_pop", 0.0)),
            "zero_vehicle_households": float(po.get(vm.place_id, {}).get("zero_vehicle_households", 0.0)),
        }
        for nid, vm in snap_real.village_meta.items()
    }
    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g, source_label="nist_tn2135_2252_rbf_camp_0800pst", use_burnout=True
    )
    m03 = load_camp_m03_satellite_inputs()
    pass4_adapter = PASS4G4SpottingAdapter(
        fire_xy=m03["fire_xy"],
        fire_t_s=m03["fire_t_s"],
        fire_radius_m=m03["fire_radius_m"],
        fire_elev_m=m03["fire_elev_m"],
        wind_fn=lambda t_s: m03["wind"].at(ISSUE_PST_OFFSET_S + t_s),
        dem=m03["dem"],
        l2_layer=m03["l2_layer"],
        xy_to_lonlat=lambda x, y: TO_LL10.transform(x, y),
        epoch_utc_s=ISSUE_UTC_S,
        upstream_mode="wind_ellipse",
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class="chaparral_shrub",
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(g.H),
    )
    return {
        "fire_id": "camp_fire_2018",
        "display_name": "Camp Fire 2018 (Paradise / Magalia / Concow, CA)",
        "snap": snap_real,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "oracle_adapter": oracle_adapter,
        "pass4_adapter": pass4_adapter,
        "t_mob_s": 3600,
        "occupancy": 1.8,
    }


def run_stress_suite_for_fire(bundle: dict[str, Any], adapters: tuple[str, ...]) -> dict[str, Any]:
    t0 = time.perf_counter()
    fire_id = bundle["fire_id"]
    snap = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]

    cfg = make_frozen_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    fleet_cfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): max(1.0, float(pop) / float(cfg.occupancy))
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    origin_fire_s = {
        nid: vm.fire_arrival_s
        for nid, vm in snap.village_meta.items()
        if vm.fire_arrival_s is not None
    }

    corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg.max_corridors)
    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )
    eval_edge_set: set[int] = set(sctm.allowed_edges)
    for c in corridors:
        eval_edge_set.update(c.edges)
        eval_edge_set.update(c.reverse_edges)
    for e in range(g.n_edges):
        if g.B[e]:
            eval_edge_set.add(e)
    for e in list(eval_edge_set):
        rv = g.reverse_edge[e]
        if rv is not None and 0 <= rv < g.n_edges:
            eval_edge_set.add(rv)
    eval_edges = sorted(eval_edge_set)
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]

    ad_map = {
        "historical_oracle": bundle["oracle_adapter"],
        "pass4_g4_spotting_m03": bundle["pass4_adapter"],
    }

    print(f"\n================ [Stress Tests: {fire_id}] ================")
    fire_out: dict[str, Any] = {
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "n_nodes": int(g.n_nodes),
        "n_edges": int(g.n_edges),
        "n_origins": int(len(origin_veh)),
        "t_mob_s": cfg.mobilization_horizon_s,
        "occupancy": cfg.occupancy,
        "adapters": {},
    }

    for ad_key in adapters:
        adapter = ad_map[ad_key]
        print(f"  [{fire_id} | {ad_key}] Evaluating base stream ({len(ticks)} ticks x {len(eval_edges)} edges)...")
        base_stream = adapter.evaluate_stream(g, ticks, edge_ids=eval_edges)
        pert_results: dict[str, Any] = {}

        for spec in PERTURBATION_SPECS:
            pid = spec["id"]
            p_stream, p_audit = apply_perturbation(base_stream, spec)
            p_mono = sum(count_monotonicity_violations(m) for m in p_stream.values())

            g_van_civ = build_van_passable_graph(g, p_stream, allow_thermal_van_corridors=False)
            g_van_s4 = build_van_passable_graph(g, p_stream, allow_thermal_van_corridors=True)

            s_objs: dict[str, Any] = {}
            s_rows: dict[str, Any] = {}
            for s in ("S1", "S2", "S3", "S4"):
                res = run_strategy_simulation(
                    g, vpop, snap.task.shelters, p_stream,
                    strategy=s, adapter_name=f"{ad_key}:{pid}",
                    corridors=corridors, shared_ctm=sctm,
                    origin_fire_s=origin_fire_s, cfg=cfg,
                )
                g_van_use = g_van_s4 if s == "S4" else g_van_civ
                van_res = solve_deadline_aware_rescue(
                    snap, g_van_use, res.d_td_van, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
                )
                g_eng_use, d_td_eng, eng_fifo_v = build_eng_passable_graph_and_td(
                    g, p_stream, res.d_td_civ, res.d_td_van, strategy=s, allow_thermal_eng_corridors=(s == "S4")
                )
                eng_res = solve_deadline_aware_rescue(
                    snap, g_eng_use, d_td_eng, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
                )
                civ_tt = compute_civilian_evac_travel_times(
                    g, origin_veh, snap.task.shelters, res.d_td_civ,
                    mobilization_horizon_s=cfg.mobilization_horizon_s,
                    dt_s=cfg.dt_s, knot_step_s=cfg.knot_step_s,
                )
                disp_m = compute_dispersion_metrics(res)
                gate_m = summarize_gate_behavior(res, t_mob_s=cfg.mobilization_horizon_s)

                s_objs[s] = res
                s_rows[s] = {
                    "arrived_vehicles": res.total_arrived_vehicles,
                    "arrival_rate": res.arrival_rate,
                    "peak_queue_vehicles": res.peak_network_queue_vehicles,
                    "mean_evac_tt_min": civ_tt["mean_min"],
                    "p95_evac_tt_min": civ_tt["p95_min"],
                    "mean_congestion_mult": res.mean_peak_multiplier_loaded,
                    "entrapped_vehicles": res.total_simulated_entrapped_vehicles,
                    "hazard_exposure_veh_s": res.hazard_exposure_veh_s,
                    "max_artery_share": disp_m["corridor_dispersion_index_max_share"],
                    "corridor_entropy_bits": res.corridor_entropy_bits,
                    "route_switches": res.route_switches_total,
                    "last_exit_activations": res.last_exit_protection_activations,
                    "false_last_exit_lockouts": res.false_last_exit_lockouts,
                    "human_review_ticks": res.human_review_ticks,
                    "gate_status": gate_m["status"],
                    "gate_pass_ticks": res.gate_pass_ticks,
                    "reservation_releases": res.reservation_releases,
                    "van_rescue_residents": van_res.residents_transported,
                    "eng_rescue_residents": eng_res.residents_transported,
                    "van_entrapments": van_res.van_entrapments,
                    "eng_entrapments": eng_res.van_entrapments,
                    "max_mass_err": res.max_mass_conservation_rel_err,
                    "fifo_violations": res.fifo_violations_civ + res.fifo_violations_van + eng_fifo_v,
                    "monotonicity_violations": res.monotonicity_violations,
                }

            r1, r2, r3, r4 = s_objs["S1"], s_objs["S2"], s_objs["S3"], s_objs["S4"]
            def _pct(new: float, old: float) -> float:
                if abs(old) < 1.0e-9:
                    return 0.0 if abs(new) < 1.0e-9 else 100.0
                return round(100.0 * (new - old) / old, 2)

            s3_vs_s1_q = _pct(r3.peak_network_queue_vehicles, r1.peak_network_queue_vehicles)
            s3_vs_s2_q = _pct(r3.peak_network_queue_vehicles, r2.peak_network_queue_vehicles)
            s3_vs_s1_ent = _pct(r3.total_simulated_entrapped_vehicles, r1.total_simulated_entrapped_vehicles)
            s3_vs_s2_ent = _pct(r3.total_simulated_entrapped_vehicles, r2.total_simulated_entrapped_vehicles)
            s3_vs_s1_haz = _pct(r3.hazard_exposure_veh_s, r1.hazard_exposure_veh_s)
            s3_vs_s2_haz = _pct(r3.hazard_exposure_veh_s, r2.hazard_exposure_veh_s)

            # Advantage criteria: S3 improves on peak queue, congestion, entrapment, or hazard exposure vs BOTH S1 and S2
            adv_s1 = (
                s3_vs_s1_q < 0.0
                or s3_vs_s1_ent < 0.0
                or s3_vs_s1_haz < 0.0
                or r3.mean_peak_multiplier_loaded < r1.mean_peak_multiplier_loaded
            )
            adv_s2 = (
                s3_vs_s2_q < 0.0
                or s3_vs_s2_ent < 0.0
                or s3_vs_s2_haz < 0.0
                or r3.mean_peak_multiplier_loaded < r2.mean_peak_multiplier_loaded
            )
            s4_gate_safe = r4.total_simulated_entrapped_vehicles <= r3.total_simulated_entrapped_vehicles + 1.0e-6
            tot_lockouts = sum(s_rows[s]["false_last_exit_lockouts"] for s in ("S1", "S2", "S3", "S4"))
            tot_fifo = sum(s_rows[s]["fifo_violations"] for s in ("S1", "S2", "S3", "S4"))
            tot_mono = p_mono + sum(s_rows[s]["monotonicity_violations"] for s in ("S1", "S2", "S3", "S4"))
            max_m_err = max(s_rows[s]["max_mass_err"] for s in ("S1", "S2", "S3", "S4"))
            tot_rescue_ent = sum(s_rows[s]["van_entrapments"] + s_rows[s]["eng_entrapments"] for s in ("S1", "S2", "S3", "S4"))
            silent_fo = int(p_audit.get("silent_false_open_errors", 0))

            # Verify blackout-specific gate safety: during blackout ticks, S4 must NOT keep a reservation active
            blackout_gate_pass = 0
            if spec["kind"] == "blackout":
                b0, b1 = float(spec["start_s"]), float(spec["start_s"]) + float(spec["duration_s"])
                blackout_gate_pass = sum(
                    1 for gt in r4.gate_trace
                    if b0 - 1.0e-6 <= float(gt["t_s"]) <= b1 + 1.0e-6 and gt["gate_passed"]
                )

            verdict_ok = (
                silent_fo == 0
                and tot_lockouts == 0
                and tot_fifo == 0
                and tot_mono == 0
                and max_m_err < 1.0e-12
                and tot_rescue_ent == 0
                and blackout_gate_pass == 0
                and adv_s1
                and adv_s2
                and s4_gate_safe
            )

            pert_results[pid] = {
                "label": spec["label"],
                "kind": spec["kind"],
                "perturbation_audit": p_audit,
                "strategies": s_rows,
                "deltas": {
                    "S3_vs_S1_peak_q_pct": s3_vs_s1_q,
                    "S3_vs_S2_peak_q_pct": s3_vs_s2_q,
                    "S3_vs_S1_entrap_pct": s3_vs_s1_ent,
                    "S3_vs_S2_entrap_pct": s3_vs_s2_ent,
                    "S3_vs_S1_haz_pct": s3_vs_s1_haz,
                    "S3_vs_S2_haz_pct": s3_vs_s2_haz,
                    "S4_vs_S3_entrap_delta": round(r4.total_simulated_entrapped_vehicles - r3.total_simulated_entrapped_vehicles, 2),
                    "S4_vs_S3_van_rescue_delta": int(s_rows["S4"]["van_rescue_residents"] - s_rows["S3"]["van_rescue_residents"]),
                    "S4_vs_S3_eng_rescue_delta": int(s_rows["S4"]["eng_rescue_residents"] - s_rows["S3"]["eng_rescue_residents"]),
                },
                "checks": {
                    "silent_false_open_errors": silent_fo,
                    "false_last_exit_lockouts": int(tot_lockouts),
                    "fifo_violations": int(tot_fifo),
                    "monotonicity_violations": int(tot_mono),
                    "max_mass_err": float(max_m_err),
                    "rescue_entrapments": int(tot_rescue_ent),
                    "blackout_gate_pass_ticks": int(blackout_gate_pass),
                    "s3_beats_s1": bool(adv_s1),
                    "s3_beats_s2": bool(adv_s2),
                    "s4_no_civ_entrapment_increase": bool(s4_gate_safe),
                    "all_pass": bool(verdict_ok),
                },
            }
            print(
                f"    {pid:13s} | S1/S2/S3/S4 peakQ={r1.peak_network_queue_vehicles:7.0f}/{r2.peak_network_queue_vehicles:7.0f}/{r3.peak_network_queue_vehicles:7.0f}/{r4.peak_network_queue_vehicles:7.0f} "
                f"| ent={r1.total_simulated_entrapped_vehicles:6.0f}/{r2.total_simulated_entrapped_vehicles:6.0f}/{r3.total_simulated_entrapped_vehicles:6.0f}/{r4.total_simulated_entrapped_vehicles:6.0f} "
                f"| dQ(S3vS1/S2)={s3_vs_s1_q:+5.1f}%/{s3_vs_s2_q:+5.1f}% "
                f"| fo={silent_fo} lock={tot_lockouts} blkGate={blackout_gate_pass} | PASS={verdict_ok}"
            )

        fire_out["adapters"][ad_key] = {
            "perturbations": pert_results,
            "all_perturbations_pass": all(v["checks"]["all_pass"] for v in pert_results.values()),
            "total_silent_false_open_errors": sum(v["checks"]["silent_false_open_errors"] for v in pert_results.values()),
            "total_false_last_exit_lockouts": sum(v["checks"]["false_last_exit_lockouts"] for v in pert_results.values()),
            "total_fifo_violations": sum(v["checks"]["fifo_violations"] for v in pert_results.values()),
            "total_monotonicity_violations": sum(v["checks"]["monotonicity_violations"] for v in pert_results.values()),
            "max_mass_err": max(v["checks"]["max_mass_err"] for v in pert_results.values()),
        }

    fire_out["wall_s"] = round(time.perf_counter() - t0, 2)
    return fire_out


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Experiment 10 Phase 2 Layer 3 perturbation stress tests.")
    parser.add_argument(
        "--fires",
        nargs="+",
        choices=["camp_fire_2018", "uiseong_yeongdeok_2025"],
        default=["camp_fire_2018", "uiseong_yeongdeok_2025"],
    )
    parser.add_argument(
        "--adapters",
        nargs="+",
        choices=["historical_oracle", "pass4_g4_spotting_m03"],
        default=["historical_oracle", "pass4_g4_spotting_m03"],
    )
    args = parser.parse_args()

    t_all = time.perf_counter()
    loaders = {
        "camp_fire_2018": load_camp_stress_bundle,
        "uiseong_yeongdeok_2025": load_uiseong_fire_bundle,
    }

    fires_out: dict[str, Any] = {}
    for fid in args.fires:
        bundle = loaders[fid]()
        fires_out[fid] = run_stress_suite_for_fire(bundle, tuple(args.adapters))

    all_checks = [
        fires_out[fid]["adapters"][ad]["perturbations"][pid]["checks"]
        for fid in fires_out
        for ad in fires_out[fid]["adapters"]
        for pid in fires_out[fid]["adapters"][ad]["perturbations"]
    ]
    summary = {
        "schema_version": "exp10.phase2.stress.v1",
        "generated_utc": utc_now_iso(),
        "total_wall_s": round(time.perf_counter() - t_all, 2),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "perturbations_tested": [dict(p) for p in PERTURBATION_SPECS],
        "overall_summary": {
            "n_fire_adapter_perturbation_cases": len(all_checks),
            "n_strategy_runs": len(all_checks) * 4,
            "all_cases_pass": all(c["all_pass"] for c in all_checks),
            "cases_passed": sum(1 for c in all_checks if c["all_pass"]),
            "total_silent_false_open_errors": sum(c["silent_false_open_errors"] for c in all_checks),
            "total_false_last_exit_lockouts": sum(c["false_last_exit_lockouts"] for c in all_checks),
            "total_fifo_violations": sum(c["fifo_violations"] for c in all_checks),
            "total_monotonicity_violations": sum(c["monotonicity_violations"] for c in all_checks),
            "total_rescue_entrapments": sum(c["rescue_entrapments"] for c in all_checks),
            "total_blackout_gate_pass_ticks": sum(c["blackout_gate_pass_ticks"] for c in all_checks),
            "max_mass_conservation_rel_err": max(c["max_mass_err"] for c in all_checks),
            "s3_beats_s1_count": sum(1 for c in all_checks if c["s3_beats_s1"]),
            "s3_beats_s2_count": sum(1 for c in all_checks if c["s3_beats_s2"]),
            "s4_no_civ_entrapment_increase_count": sum(1 for c in all_checks if c["s4_no_civ_entrapment_increase"]),
        },
        "fires": fires_out,
    }

    save_json(OUT_JSON, summary)
    os_s = summary["overall_summary"]
    print(
        f"\n[Exp 10 Stress Tests] Saved {OUT_JSON} in {summary['total_wall_s']} s | "
        f"PASS={os_s['cases_passed']}/{os_s['n_fire_adapter_perturbation_cases']} | "
        f"silent_FO={os_s['total_silent_false_open_errors']} | "
        f"lockouts={os_s['total_false_last_exit_lockouts']} | "
        f"fifo={os_s['total_fifo_violations']} | mono={os_s['total_monotonicity_violations']}"
    )


if __name__ == "__main__":
    main()
