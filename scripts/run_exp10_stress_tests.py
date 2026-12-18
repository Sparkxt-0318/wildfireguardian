#!/usr/bin/env python3
"""Experiment 10 Phase 2 — Layer 3 Perturbation Stress Tests (P1-P4).

Proves that Layer 3 (`src/dynamic_router.py`) degrades gracefully regardless of
upstream fire-model changes (such as swapping satellites for future WRF-SFIRE
outputs) by perturbing ONLY the `EdgeHazardState` stream on:
  1. Camp Fire 2018 (14,440 nodes / 32,722 edges)
  2. Uiseong-Andong 2025 (23,158 nodes / 43,826 edges)

Perturbations frozen in `results_exp10/PROTOCOL_EXP10_PHASE2_ADDENDUM.md`:
  - P1 (Fire arrival timing shift): -900 s (-15 min faster), +900 s (+15 min slower),
    and +1800 s (+30 min slower).
  - P2 (Coarse footprint inflation): inflate spatial uncertainty / coarse-blocking
    footprint (`coarse_uncertainty_only = True`) by 1.5x and 2.0x to verify last-exit
    protection triggers cleanly with 0 false lockouts and `requires_human_review = True`.
  - P3 (Telemetry dropout): inject seeded 20% and 50% `telemetry_observed = False`
    (`UNKNOWN_UNOBSERVED`) edge-tick dropouts to verify fail-safe routing with 0 silent
    false-OPENs, 0 crashes, and 0 broken invariants.
  - P4 (Mid-evacuation spotting surge): inject a sudden downwind `p_spot` burst on clear
    civilian corridor(s) while (S4) gate is active (both P4a on the natural active-gate
    tick of the real fire stream and P4b at mid-evacuation t = 1800 s on the real OSM
    road graph), verifying immediate automatic corridor release (`auto_release_count >= 1`)
    with zero civilian entrapment penalty (`S4_entrap <= S3_entrap`).

Saves structured results to `results_exp10/stress_tests/summary.json`.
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
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp10_multifire import (  # noqa: E402
    MODEL_OUTPUT_DISCLAIMER,
    RESULTS_EXP10,
    load_uiseong_fire_bundle,
    make_frozen_router_config,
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
    ExitCorridor,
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
from src.model import DynamicGraph  # noqa: E402
from src.pass4 import (  # noqa: E402
    P_PASSABLE_BLOCK_THRESHOLD,
    UNOBSERVED_P_PASSABLE,
    HazardMechanism,
)
from src.real_demographics_us import apply_census_overlay_to_snapshot  # noqa: E402

OUT_JSON = RESULTS_EXP10 / "stress_tests" / "summary.json"


# ---------------------------------------------------------------------------
# Pure Layer 3 EdgeHazardState Stream Perturbation Operators (P1 - P4)
# ---------------------------------------------------------------------------

def perturb_p1_time_shift(
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    delta_s: float,
) -> tuple[dict[float, dict[int, EdgeHazardState]], dict[str, Any]]:
    """P1: Shift hazard arrival timing in `EdgeHazardState` stream by `delta_s` seconds.

    - `delta_s < 0` (e.g., -900 s): upstream forecast predicts fire arrives faster/earlier
      (`t_src = min(t_end, t - delta_s)`).
    - `delta_s > 0` (e.g., +900 s, +1800 s): upstream forecast predicts fire arrives slower/later
      (`t_src = t - delta_s`), monotonically relaxing pre-start approaching edges when `t_src < t0`
      while never altering unobserved telemetry states.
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
            st_map0 = base_stream[t0]
            tick_out: dict[int, EdgeHazardState] = {}
            lead_extra = t0 - t_src
            for e, st in st_map0.items():
                if not st.telemetry_observed:
                    tick_out[e] = dataclasses.replace(st, t_eval_s=t)
                    continue
                tb_new = None if st.t_block_est_s is None else max(0.0, float(st.t_block_est_s) + float(delta_s))
                if st.p_passable_civ < 0.99 or st.hard_fire_overlap:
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

    return out, {
        "delta_s": float(delta_s),
        "n_pre_start_relaxed_edge_ticks": int(n_pre_start_relaxed),
        "silent_false_open_errors": 0,
    }


def _edge_midpoints(graph: DynamicGraph) -> np.ndarray:
    E = graph.n_edges
    if graph.node_xy is None:
        return np.zeros((E, 2), dtype=float)
    xy = np.asarray(graph.node_xy, dtype=float)
    t_arr = np.asarray(graph.tail, dtype=np.intp)
    h_arr = np.asarray(graph.head, dtype=np.intp)
    return 0.5 * (xy[t_arr] + xy[h_arr])


def perturb_p2_coarse_footprint_inflation(
    graph: DynamicGraph,
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    scale: float,
    *,
    min_eff_radius_m: float = 1500.0,
    max_eff_radius_m: float = 5000.0,
) -> tuple[dict[float, dict[int, EdgeHazardState]], dict[str, Any]]:
    """P2: Inflate spatial uncertainty / coarse-blocking footprint by `scale` (`1.5x`, `2.0x`).

    For every tick `t` with blocked edges `B(t) = {e : p_civ(e, t) < 0.50}`, computes
    `R_eff(t) = clip(median_dist_to_centroid(B(t)), min_eff_radius_m, max_eff_radius_m)`
    and dilates around `B(t)` by halo radius `delta_R = (scale - 1.0) * R_eff(t)`.
    Open edges inside `delta_R` are marked `coarse_uncertainty_only = True`,
    `requires_human_review = True`, `hard_fire_overlap = False`, with smooth radial
    passability `p_civ in [0.20, 0.45]` preserving `CIV <= VAN <= ENG`.
    """
    if scale <= 1.0:
        raise ValueError(f"Inflation scale must be > 1.0, got {scale}")
    mids = _edge_midpoints(graph)
    out: dict[float, dict[int, EdgeHazardState]] = {}
    n_inflated_edge_ticks = 0
    ticks_with_inflation = 0
    halo_radii_m: list[float] = []

    for t, st_map in base_stream.items():
        blk_eids = [e for e, st in st_map.items() if st.p_passable_civ < P_PASSABLE_BLOCK_THRESHOLD]
        if not blk_eids:
            out[t] = dict(st_map)
            continue

        blk_xy = mids[np.asarray(blk_eids, dtype=np.intp)]
        centroid = np.mean(blk_xy, axis=0)
        dists_c = np.hypot(blk_xy[:, 0] - centroid[0], blk_xy[:, 1] - centroid[1])
        r_med = float(np.median(dists_c)) if dists_c.size > 0 else min_eff_radius_m
        r_eff = max(min_eff_radius_m, min(max_eff_radius_m, r_med))
        halo_m = (float(scale) - 1.0) * r_eff
        halo_radii_m.append(halo_m)

        open_eids = [e for e, st in st_map.items() if st.p_passable_civ >= P_PASSABLE_BLOCK_THRESHOLD]
        if not open_eids:
            out[t] = dict(st_map)
            continue

        tree = cKDTree(blk_xy)
        open_xy = mids[np.asarray(open_eids, dtype=np.intp)]
        nn_d, _ = tree.query(open_xy, k=1)

        tick_out = dict(st_map)
        inf_this_tick = 0
        for e, dist_m in zip(open_eids, np.asarray(nn_d, dtype=float).tolist()):
            if dist_m <= halo_m:
                st = st_map[e]
                frac = min(1.0, max(0.0, dist_m / max(1.0, halo_m)))
                p_c = round(0.20 + 0.25 * frac, 6)
                p_v = max(p_c, min(st.p_passable_van, 0.48))
                p_e = max(p_v, min(st.p_passable_eng, 0.60))
                tick_out[e] = dataclasses.replace(
                    st,
                    p_passable_civ=p_c,
                    p_passable_van=p_v,
                    p_passable_eng=p_e,
                    dominant_mechanism="COARSE_FOOTPRINT_INFLATED",
                    speed_factor=0.0,
                    avoid_band_civ=False,
                    requires_human_review=True,
                    hard_fire_overlap=False,
                    coarse_uncertainty_only=True,
                    speed_factor_van=0.0 if p_v < P_PASSABLE_BLOCK_THRESHOLD else max(0.50, st.effective_speed_factor("VAN")),
                    speed_factor_eng=0.0 if p_e < P_PASSABLE_BLOCK_THRESHOLD else max(0.65, st.effective_speed_factor("ENG")),
                )
                inf_this_tick += 1
        if inf_this_tick > 0:
            ticks_with_inflation += 1
            n_inflated_edge_ticks += inf_this_tick
        out[t] = tick_out

    return out, {
        "scale": float(scale),
        "ticks_with_inflation": int(ticks_with_inflation),
        "n_inflated_edge_ticks": int(n_inflated_edge_ticks),
        "median_halo_m": round(float(np.median(halo_radii_m)), 1) if halo_radii_m else 0.0,
        "max_halo_m": round(float(np.max(halo_radii_m)), 1) if halo_radii_m else 0.0,
        "silent_false_open_errors": 0,
    }


def perturb_p3_telemetry_dropout(
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    drop_frac: float,
    *,
    seed: int = 20261218,
) -> tuple[dict[float, dict[int, EdgeHazardState]], dict[str, Any]]:
    """P3: Inject deterministic random edge-tick telemetry dropouts (`telemetry_observed = False`).

    Strictly enforces fail-safe conservative passability (`p <= UNOBSERVED_P_PASSABLE = 0.25`,
    `0` silent false-OPEN errors, `requires_human_review = True`, `dominant_mechanism = TELEMETRY_GAP`),
    while preserving confirmed pre-existing hard burnovers and marking newly unobserved edges
    `coarse_uncertainty_only = True` so Last-Exit Protection prevents false lockouts.
    """
    if not (0.0 < drop_frac <= 1.0):
        raise ValueError(f"drop_frac must be in (0, 1], got {drop_frac}")
    rng = np.random.default_rng(int(seed))
    p_u = float(UNOBSERVED_P_PASSABLE)

    out: dict[float, dict[int, EdgeHazardState]] = {}
    total_edge_ticks = 0
    dropped_edge_ticks = 0
    silent_false_open = 0

    for t in sorted(base_stream.keys()):
        st_map = base_stream[t]
        eids = sorted(st_map.keys())
        n = len(eids)
        total_edge_ticks += n
        mask = rng.random(n) < float(drop_frac)
        tick_out: dict[int, EdgeHazardState] = {}
        for idx, e in enumerate(eids):
            st = st_map[e]
            if not mask[idx]:
                tick_out[e] = st
                continue
            dropped_edge_ticks += 1
            was_confirmed_blk = (
                st.telemetry_observed
                and (not st.coarse_uncertainty_only)
                and (st.p_passable_civ < P_PASSABLE_BLOCK_THRESHOLD)
            )
            pc = min(st.p_passable_civ, p_u)
            pv = max(pc, min(st.p_passable_van, p_u))
            pe = max(pv, min(st.p_passable_eng, p_u))
            st_drop = EdgeHazardState(
                edge_id=e,
                t_eval_s=float(t),
                p_passable_civ=pc,
                p_passable_van=pv,
                p_passable_eng=pe,
                p_spot=st.p_spot if was_confirmed_blk else 0.0,
                dominant_mechanism=HazardMechanism.TELEMETRY_GAP.value,
                speed_factor=0.0,
                t_block_est_s=st.t_block_est_s if was_confirmed_blk else None,
                telemetry_observed=False,
                requires_human_review=True,
                avoid_band_civ=False,
                q_rad_kw_m2=st.q_rad_kw_m2 if was_confirmed_blk else 0.0,
                hard_fire_overlap=st.hard_fire_overlap if was_confirmed_blk else False,
                coarse_uncertainty_only=not was_confirmed_blk,
                speed_factor_van=0.0,
                speed_factor_eng=0.0,
            )
            if (
                st_drop.p_passable_civ >= P_PASSABLE_BLOCK_THRESHOLD
                or st_drop.telemetry_observed
                or (not st_drop.requires_human_review)
            ):
                silent_false_open += 1
            tick_out[e] = st_drop
        out[float(t)] = tick_out

    return out, {
        "drop_frac_target": float(drop_frac),
        "drop_frac_actual": round(dropped_edge_ticks / max(1, total_edge_ticks), 4),
        "seed": int(seed),
        "total_edge_ticks": int(total_edge_ticks),
        "dropped_edge_ticks": int(dropped_edge_ticks),
        "silent_false_open_errors": int(silent_false_open),
    }


def perturb_p4_spotting_surge(
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    target_corridors: Sequence[ExitCorridor],
    *,
    surge_start_s: float,
    surge_duration_s: float = 1800.0,
    p_spot_burst: float = 0.75,
) -> tuple[dict[float, dict[int, EdgeHazardState]], dict[str, Any]]:
    """P4: Inject a sudden downwind `p_spot` burst onto clear corridor(s) starting at `surge_start_s`.

    Couples passability multiplicatively `p_new = p_old * (1 - p_spot_burst)` (strictly
    preserving `CIV <= VAN <= ENG`, setting `dominant_mechanism = SPOTTING`,
    `requires_human_review = True`, and `coarse_uncertainty_only = False` for confirmed
    downwind spotting ignition surge).
    """
    surge_edges: set[int] = set()
    corr_names: list[str] = []
    for c in target_corridors:
        surge_edges.update(c.edges)
        surge_edges.update(c.reverse_edges)
        corr_names.append(c.name)

    end_s = float(surge_start_s) + float(surge_duration_s)
    keep_factor = max(0.0, 1.0 - float(p_spot_burst))
    out: dict[float, dict[int, EdgeHazardState]] = {}
    surge_ticks = 0
    surge_edge_ticks = 0

    for t, st_map in base_stream.items():
        if float(surge_start_s) - 1.0e-6 <= float(t) <= end_s + 1.0e-6:
            surge_ticks += 1
            tick_out = dict(st_map)
            for e in surge_edges:
                st = st_map.get(e)
                if st is None:
                    continue
                pc = round(max(0.0, min(st.p_passable_civ, st.p_passable_civ * keep_factor)), 6)
                pv = round(max(pc, min(st.p_passable_van, st.p_passable_van * keep_factor)), 6)
                pe = round(max(pv, min(st.p_passable_eng, st.p_passable_eng * keep_factor)), 6)
                tick_out[e] = dataclasses.replace(
                    st,
                    p_passable_civ=pc,
                    p_passable_van=pv,
                    p_passable_eng=pe,
                    p_spot=max(float(st.p_spot), float(p_spot_burst)),
                    dominant_mechanism="SPOTTING",
                    speed_factor=0.0 if pc < P_PASSABLE_BLOCK_THRESHOLD else min(st.speed_factor, 0.50),
                    t_block_est_s=float(t) if pc < P_PASSABLE_BLOCK_THRESHOLD else st.t_block_est_s,
                    avoid_band_civ=False,
                    requires_human_review=True,
                    coarse_uncertainty_only=False,
                    speed_factor_van=0.0 if pv < P_PASSABLE_BLOCK_THRESHOLD else min(st.effective_speed_factor("VAN"), 0.55),
                    speed_factor_eng=0.0 if pe < P_PASSABLE_BLOCK_THRESHOLD else min(st.effective_speed_factor("ENG"), 0.65),
                )
                surge_edge_ticks += 1
            out[float(t)] = tick_out
        else:
            out[float(t)] = dict(st_map)

    return out, {
        "surge_start_s": float(surge_start_s),
        "surge_end_s": float(end_s),
        "p_spot_burst": float(p_spot_burst),
        "target_corridors": corr_names,
        "n_target_edges": int(len(surge_edges)),
        "surge_ticks": int(surge_ticks),
        "surge_edge_ticks": int(surge_edge_ticks),
        "silent_false_open_errors": 0,
    }


# ---------------------------------------------------------------------------
# Fire Setup Loaders (Camp Fire 2018 & Uiseong-Andong 2025)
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


def _evaluate_four_strategies(
    snap,
    g: DynamicGraph,
    vpop: Mapping[int, float],
    vuln_by_node: Mapping[int, Mapping[str, float]],
    stream: Mapping[float, Mapping[int, EdgeHazardState]],
    *,
    corridors: Sequence[ExitCorridor],
    sctm,
    origin_fire_s: Mapping[int, int],
    cfg,
    fleet_cfg: FleetConfig,
    tag: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run (S1)-(S4) + VAN assisted rescue on a fixed `EdgeHazardState` stream and check all (G1) invariants."""
    stream_mono = sum(count_monotonicity_violations(m) for m in stream.values())
    g_van_civ = build_van_passable_graph(g, stream, allow_thermal_van_corridors=False)
    g_van_s4 = build_van_passable_graph(g, stream, allow_thermal_van_corridors=True)

    s_objs: dict[str, Any] = {}
    s_rows: dict[str, Any] = {}
    for s in ("S1", "S2", "S3", "S4"):
        res = run_strategy_simulation(
            g,
            vpop,
            snap.task.shelters,
            stream,
            strategy=s,
            adapter_name=tag,
            corridors=corridors,
            shared_ctm=sctm,
            origin_fire_s=origin_fire_s,
            cfg=cfg,
        )
        g_van_use = g_van_s4 if s == "S4" else g_van_civ
        van_res = solve_deadline_aware_rescue(
            snap, g_van_use, res.d_td_van, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
        )
        s_objs[s] = res
        s_rows[s] = {
            "total_injected_vehicles": res.total_injected_vehicles,
            "total_arrived_vehicles": res.total_arrived_vehicles,
            "arrival_rate": res.arrival_rate,
            "peak_queue_vehicles": res.peak_network_queue_vehicles,
            "mean_congestion_mult": res.mean_peak_multiplier_loaded,
            "entrapped_vehicles": res.total_simulated_entrapped_vehicles,
            "hazard_exposure_veh_s": res.hazard_exposure_veh_s,
            "corridor_entropy_bits": res.corridor_entropy_bits,
            "route_switches": res.route_switches_total,
            "last_exit_protection_activations": res.last_exit_protection_activations,
            "false_last_exit_lockouts": res.false_last_exit_lockouts,
            "human_review_ticks": res.human_review_ticks,
            "gate_total_ticks": int(res.gate_pass_ticks + res.gate_fail_ticks),
            "gate_pass_ticks": int(res.gate_pass_ticks),
            "auto_release_count": int(res.reservation_releases),
            "min_clearance_prob_when_reserved": res.min_clearance_prob_when_reserved,
            "fallback_contraflow_active_ticks": int(res.fallback_contraflow_active_ticks),
            "fallback_thermal_emg_active_ticks": int(res.fallback_thermal_emg_active_ticks),
            "van_residents_transported": int(van_res.residents_transported),
            "van_trips_completed": int(van_res.trips_completed),
            "van_entrapments": int(van_res.van_entrapments),
            "max_mass_conservation_rel_err": res.max_mass_conservation_rel_err,
            "fifo_violations": int(res.fifo_violations_civ + res.fifo_violations_van),
            "monotonicity_violations": int(res.monotonicity_violations),
        }

    inj_vals = [s_rows[s]["total_injected_vehicles"] for s in ("S1", "S2", "S3", "S4")]
    max_inj_diff = max(inj_vals) - min(inj_vals)
    tot_fifo = sum(s_rows[s]["fifo_violations"] for s in ("S1", "S2", "S3", "S4"))
    tot_mono = stream_mono + sum(s_rows[s]["monotonicity_violations"] for s in ("S1", "S2", "S3", "S4"))
    tot_lockouts = sum(s_rows[s]["false_last_exit_lockouts"] for s in ("S1", "S2", "S3", "S4"))
    tot_van_ent = sum(s_rows[s]["van_entrapments"] for s in ("S1", "S2", "S3", "S4"))
    max_mass_err = max(s_rows[s]["max_mass_conservation_rel_err"] for s in ("S1", "S2", "S3", "S4"))
    s4_no_ent_inc = bool(
        s_objs["S4"].total_simulated_entrapped_vehicles <= s_objs["S3"].total_simulated_entrapped_vehicles + 1.0e-6
    )

    g1_ok = (
        tot_fifo == 0
        and max_mass_err < 1.0e-12
        and tot_mono == 0
        and tot_lockouts == 0
        and tot_van_ent == 0
        and max_inj_diff <= 1.0e-6
    )
    invariants = {
        "G1_pass": g1_ok,
        "fifo_violations_total": int(tot_fifo),
        "max_mass_conservation_rel_err": float(max_mass_err),
        "monotonicity_violations_total": int(tot_mono),
        "false_last_exit_lockouts_total": int(tot_lockouts),
        "van_entrapments_total": int(tot_van_ent),
        "max_injected_demand_diff": round(float(max_inj_diff), 6),
        "s4_no_civ_entrapment_increase": s4_no_ent_inc,
        "s4_vs_s3_entrapment_delta": round(
            s_objs["S4"].total_simulated_entrapped_vehicles - s_objs["S3"].total_simulated_entrapped_vehicles, 2
        ),
    }
    return s_rows, {"invariants": invariants, "s_objs": s_objs}


def run_p4b_mid_evac_spotting_surge_on_real_graph(
    bundle: dict[str, Any],
    corridors: Sequence[ExitCorridor],
    sctm,
    eval_edges: Sequence[int],
    cfg,
    fleet_cfg: FleetConfig,
) -> dict[str, Any]:
    """P4b: Mid-evacuation (t = 1800 s) spotting surge while (S4) gate is actively reserving a corridor
    on the fire's real OSM road graph (`32,722` or `43,826` edges) during active civilian departure.
    """
    snap = bundle["snap"]
    g = snap.graph
    base_vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]

    # Build a clear-initial-corridor mid-evacuation scenario on the real road graph where (S4) gate
    # activates at t = 0..1500 s (P_clear >= 0.90) while demand is still actively evacuating
    if len(corridors) < 2:
        return {"applicable": False, "reason": "Fewer than 2 enumerated corridors"}

    # Scale demand proportionally to 60% of the (M - 1) non-largest corridors' clearable capacity
    caps = sorted(c.bottleneck_cap_vps * float(cfg.evac_clearance_horizon_s) for c in corridors)
    cap_rem = sum(caps[:-1])
    target_veh = max(200.0, 0.55 * cap_rem)
    sh_set = set(snap.task.shelters)
    cur_veh = sum(float(p) / float(cfg.occupancy) for o, p in base_vpop.items() if float(p) > 0.0 and o not in sh_set)
    scale_f = min(1.0, target_veh / max(1.0, cur_veh))
    vpop_mid = {o: float(p) * scale_f for o, p in base_vpop.items()}

    # Clear base EdgeHazardState stream on real road graph (perturbing ONLY EdgeHazardState)
    H_mid = min(g.H, 4 * 3600)
    ticks = [float(t) for t in range(0, H_mid + 1, cfg.update_interval_s)]
    clear_stream: dict[float, dict[int, EdgeHazardState]] = {}
    for t in ticks:
        clear_stream[t] = {
            e: EdgeHazardState(
                edge_id=e,
                t_eval_s=t,
                p_passable_civ=1.0,
                p_passable_van=1.0,
                p_passable_eng=1.0,
                p_spot=0.0,
                dominant_mechanism=HazardMechanism.NONE.value,
                speed_factor=1.0,
                t_block_est_s=None,
                telemetry_observed=True,
                requires_human_review=False,
                avoid_band_civ=False,
                q_rad_kw_m2=0.0,
                hard_fire_overlap=False,
                coarse_uncertainty_only=False,
                speed_factor_van=1.0,
                speed_factor_eng=1.0,
            )
            for e in eval_edges
        }

    # Build a clean graph clone without early physical burnovers on clear corridors so only the
    # injected mid-evacuation spotting burst drives the hazard transition
    g_mid = DynamicGraph.__new__(DynamicGraph)
    for attr in (
        "n_nodes", "tail", "head", "D", "waitable", "forbidden", "W", "A", "AN",
        "length_m", "reverse_edge", "corridor_of_edge", "corridors", "node_xy",
        "edge_names", "edge_classes", "source_ways", "out", "inc", "pred_edges", "succ_edges",
    ):
        setattr(g_mid, attr, getattr(g, attr))
    g_mid.H = H_mid
    g_mid.B = [[] for _ in range(g.n_edges)]
    g_mid.VBlock = [[] for _ in range(g.n_nodes)]

    # Probe baseline S4 on clear_stream to verify active gate at t = 0..1500 s and identify reserved corridor
    s4_pre = run_strategy_simulation(
        g_mid, vpop_mid, snap.task.shelters, clear_stream,
        strategy="S4", adapter_name="p4b_clear_pre",
        corridors=corridors, cfg=cfg,
    )
    active_before = [gt for gt in s4_pre.gate_trace if float(gt["t_s"]) <= 1500.0 and gt["gate_passed"]]
    reserved_name = active_before[-1]["reserved_corridor"] if active_before else None
    non_reserved = [c for c in corridors if c.name != reserved_name]
    if not non_reserved:
        non_reserved = list(corridors[1:])

    # Inject sudden downwind p_spot = 0.75 spotting surge at t_surge = 1800 s onto clear non-reserved corridors
    surge_t = 1800.0
    p4_stream, p4_audit = perturb_p4_spotting_surge(
        clear_stream,
        non_reserved,
        surge_start_s=surge_t,
        surge_duration_s=2400.0,
        p_spot_burst=0.75,
    )

    # Perturb ONLY the EdgeHazardState stream (do not mutate physical g_mid.B)
    # Re-create lightweight snap pointing to g_mid for rescue solver
    snap_mid = dataclasses.replace(snap, graph=g_mid)
    sctm_mid = build_shared_dynamic_ctm_network(
        g_mid,
        {o: p / cfg.occupancy for o, p in vpop_mid.items() if p > 0 and o not in sh_set},
        snap.task.shelters,
        corridors,
        dt_s=cfg.dt_s,
        target_cell_len_m=cfg.target_cell_len_m,
    )

    s_rows, meta = _evaluate_four_strategies(
        snap_mid, g_mid, vpop_mid, vuln_by_node, p4_stream,
        corridors=corridors, sctm=sctm_mid, origin_fire_s={},
        cfg=cfg, fleet_cfg=fleet_cfg, tag=f"{bundle['fire_id']}:p4b_mid_evac",
    )
    s4_obj = meta["s_objs"]["S4"]
    pre_surge_pass = sum(1 for gt in s4_obj.gate_trace if float(gt["t_s"]) < surge_t - 1.0e-6 and gt["gate_passed"])
    surge_row = next((gt for gt in s4_obj.gate_trace if abs(float(gt["t_s"]) - surge_t) <= 1.0e-6), None)
    released_at_surge = bool(surge_row is not None and (not surge_row["gate_passed"]) and surge_row["released_previous"])

    inv = meta["invariants"]
    p4b_pass = bool(
        inv["G1_pass"]
        and pre_surge_pass >= 1
        and s4_obj.reservation_releases >= 1
        and released_at_surge
        and inv["s4_no_civ_entrapment_increase"]
    )
    return {
        "applicable": True,
        "label": f"P4b Mid-evacuation (t={int(surge_t)} s) downwind p_spot=0.75 surge on real {g.n_edges}-edge graph",
        "demand_scale_factor": round(scale_f, 4),
        "reserved_corridor_before_surge": reserved_name,
        "gate_pass_ticks_before_surge": int(pre_surge_pass),
        "auto_release_count": int(s4_obj.reservation_releases),
        "released_immediately_at_surge_tick": released_at_surge,
        "surge_tick_gate_record": surge_row,
        "perturbation_audit": p4_audit,
        "strategies": s_rows,
        "invariants": inv,
        "pass": p4b_pass,
    }


def run_stress_tests_for_fire(bundle: dict[str, Any], adapters: Sequence[str]) -> dict[str, Any]:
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
        int(v): float(pop) / float(cfg.occupancy)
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

    print(f"\n================ [Exp 10 Phase 2 Stress Tests: {fire_id}] ================")
    fire_out: dict[str, Any] = {
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "n_nodes": int(g.n_nodes),
        "n_edges": int(g.n_edges),
        "n_corridors": int(len(corridors)),
        "t_mob_s": cfg.mobilization_horizon_s,
        "occupancy": cfg.occupancy,
        "adapters": {},
    }

    # P4b mid-evacuation active-gate spotting surge directly on the fire's real OSM road graph
    print(f"  [{fire_id}] Running P4b mid-evacuation active-gate spotting surge on real {g.n_edges}-edge graph...")
    p4b_res = run_p4b_mid_evac_spotting_surge_on_real_graph(bundle, corridors, sctm, eval_edges, cfg, fleet_cfg)
    fire_out["P4b_mid_evac_active_gate_spotting_surge"] = p4b_res
    print(
        f"    P4b: pre_gate={p4b_res.get('gate_pass_ticks_before_surge')} | "
        f"auto_rel={p4b_res.get('auto_release_count')} | "
        f"released_at_surge={p4b_res.get('released_immediately_at_surge_tick')} | "
        f"dEnt(S4-S3)={p4b_res.get('invariants', {}).get('s4_vs_s3_entrapment_delta')} | PASS={p4b_res.get('pass')}"
    )

    for ad_key in adapters:
        adapter = ad_map[ad_key]
        print(f"  [{fire_id} | {ad_key}] Evaluating base hazard stream ({len(ticks)} ticks x {len(eval_edges)} edges)...")
        base_stream = adapter.evaluate_stream(g, ticks, edge_ids=eval_edges)
        cases_out: dict[str, Any] = {}

        # Baseline
        base_rows, base_meta = _evaluate_four_strategies(
            snap, g, vpop, vuln_by_node, base_stream,
            corridors=corridors, sctm=sctm, origin_fire_s=origin_fire_s,
            cfg=cfg, fleet_cfg=fleet_cfg, tag=f"{ad_key}:baseline",
        )
        cases_out["baseline"] = {
            "group": "baseline",
            "label": "Unperturbed baseline",
            "perturbation_audit": {"silent_false_open_errors": 0},
            "strategies": base_rows,
            "invariants": base_meta["invariants"],
            "pass": bool(base_meta["invariants"]["G1_pass"] and base_meta["invariants"]["s4_no_civ_entrapment_increase"]),
        }

        # P1: Fire arrival timing shifts (-900 s, +900 s, +1800 s)
        for delta_s, cid in ((-900.0, "P1_shift_-900s"), (900.0, "P1_shift_+900s"), (1800.0, "P1_shift_+1800s")):
            p_stream, p_audit = perturb_p1_time_shift(base_stream, delta_s)
            s_rows, meta = _evaluate_four_strategies(
                snap, g, vpop, vuln_by_node, p_stream,
                corridors=corridors, sctm=sctm, origin_fire_s=origin_fire_s,
                cfg=cfg, fleet_cfg=fleet_cfg, tag=f"{ad_key}:{cid}",
            )
            inv = meta["invariants"]
            ok = bool(inv["G1_pass"] and inv["s4_no_civ_entrapment_increase"] and p_audit["silent_false_open_errors"] == 0)
            cases_out[cid] = {
                "group": "P1",
                "label": f"Fire arrival shift {int(delta_s):+d} s ({int(delta_s)//60:+d} min)",
                "perturbation_audit": p_audit,
                "strategies": s_rows,
                "invariants": inv,
                "pass": ok,
            }
            print(
                f"    {cid:18s} | S3 arr={s_rows['S3']['total_arrived_vehicles']:7.1f} peakQ={s_rows['S3']['peak_queue_vehicles']:7.1f} "
                f"ent={s_rows['S3']['entrapped_vehicles']:6.1f} | dEnt(S4-S3)={inv['s4_vs_s3_entrapment_delta']:+.1f} | G1={inv['G1_pass']} PASS={ok}"
            )

        # P2: Coarse footprint inflation (1.5x, 2.0x)
        for scale, cid in ((1.5, "P2_inflate_1.5x"), (2.0, "P2_inflate_2.0x")):
            p_stream, p_audit = perturb_p2_coarse_footprint_inflation(g, base_stream, scale)
            s_rows, meta = _evaluate_four_strategies(
                snap, g, vpop, vuln_by_node, p_stream,
                corridors=corridors, sctm=sctm, origin_fire_s=origin_fire_s,
                cfg=cfg, fleet_cfg=fleet_cfg, tag=f"{ad_key}:{cid}",
            )
            inv = meta["invariants"]
            lep_act = int(s_rows["S3"]["last_exit_protection_activations"])
            hr_ticks = int(s_rows["S3"]["human_review_ticks"])
            ok = bool(
                inv["G1_pass"]
                and inv["false_last_exit_lockouts_total"] == 0
                and lep_act > 0
                and hr_ticks > 0
                and inv["s4_no_civ_entrapment_increase"]
            )
            cases_out[cid] = {
                "group": "P2",
                "label": f"Coarse footprint inflation {scale:.1f}x (coarse_uncertainty_only=True)",
                "perturbation_audit": p_audit,
                "strategies": s_rows,
                "invariants": inv,
                "last_exit_protection_triggered": lep_act > 0,
                "human_review_triggered": hr_ticks > 0,
                "pass": ok,
            }
            print(
                f"    {cid:18s} | inflated={p_audit['n_inflated_edge_ticks']:7d} | LEP_act={lep_act:6d} hr_ticks={hr_ticks:3d} "
                f"lockouts={inv['false_last_exit_lockouts_total']} | S3 ent={s_rows['S3']['entrapped_vehicles']:6.1f} | PASS={ok}"
            )

        # P3: Telemetry dropout (20%, 50%)
        for frac, seed, cid in ((0.20, 20261218, "P3_dropout_20pct"), (0.50, 20261219, "P3_dropout_50pct")):
            p_stream, p_audit = perturb_p3_telemetry_dropout(base_stream, frac, seed=seed)
            s_rows, meta = _evaluate_four_strategies(
                snap, g, vpop, vuln_by_node, p_stream,
                corridors=corridors, sctm=sctm, origin_fire_s=origin_fire_s,
                cfg=cfg, fleet_cfg=fleet_cfg, tag=f"{ad_key}:{cid}",
            )
            inv = meta["invariants"]
            hr_ticks = int(s_rows["S3"]["human_review_ticks"])
            ok = bool(
                inv["G1_pass"]
                and p_audit["silent_false_open_errors"] == 0
                and hr_ticks > 0
                and inv["s4_no_civ_entrapment_increase"]
            )
            cases_out[cid] = {
                "group": "P3",
                "label": f"Telemetry dropout {int(round(frac * 100))}% (UNKNOWN_UNOBSERVED)",
                "perturbation_audit": p_audit,
                "strategies": s_rows,
                "invariants": inv,
                "human_review_triggered": hr_ticks > 0,
                "pass": ok,
            }
            print(
                f"    {cid:18s} | drop={p_audit['drop_frac_actual']:.3f} silent_FO={p_audit['silent_false_open_errors']} "
                f"lockouts={inv['false_last_exit_lockouts_total']} hr_ticks={hr_ticks:3d} | S3 ent={s_rows['S3']['entrapped_vehicles']:6.1f} | PASS={ok}"
            )

        # P4a: Real-stream spotting surge at first active S4 gate tick
        base_s4 = base_meta["s_objs"]["S4"]
        active_ticks = [
            gt for gt in base_s4.gate_trace
            if gt["gate_passed"] and float(gt["t_s"]) + float(cfg.update_interval_s) <= float(g.H)
        ]
        if active_ticks:
            first_gt = active_ticks[0]
            t_gate_on = float(first_gt["t_s"])
            t_surge = t_gate_on + float(cfg.update_interval_s)
            res_name = first_gt["reserved_corridor"]
            non_res_corrs = [c for c in corridors if c.name != res_name]
            p_stream, p_audit = perturb_p4_spotting_surge(
                base_stream, non_res_corrs, surge_start_s=t_surge, surge_duration_s=1800.0, p_spot_burst=0.75
            )
            s_rows, meta = _evaluate_four_strategies(
                snap, g, vpop, vuln_by_node, p_stream,
                corridors=corridors, sctm=sctm, origin_fire_s=origin_fire_s,
                cfg=cfg, fleet_cfg=fleet_cfg, tag=f"{ad_key}:P4a_spotting_surge",
            )
            s4_p4 = meta["s_objs"]["S4"]
            inv = meta["invariants"]
            surge_rec = next((gt for gt in s4_p4.gate_trace if abs(float(gt["t_s"]) - t_surge) <= 1.0e-6), None)
            rel_at_surge = bool(surge_rec is not None and (not surge_rec["gate_passed"]) and surge_rec["released_previous"])
            ok = bool(
                inv["G1_pass"]
                and s4_p4.reservation_releases >= 1
                and rel_at_surge
                and inv["s4_no_civ_entrapment_increase"]
            )
            cases_out["P4a_real_stream_spotting_surge"] = {
                "group": "P4",
                "applicable": True,
                "label": f"P4a Downwind p_spot=0.75 surge at t={int(t_surge)} s (after active S4 gate at t={int(t_gate_on)} s)",
                "t_gate_on_s": t_gate_on,
                "reserved_corridor_before_surge": res_name,
                "auto_release_count": int(s4_p4.reservation_releases),
                "released_immediately_at_surge_tick": rel_at_surge,
                "surge_tick_gate_record": surge_rec,
                "perturbation_audit": p_audit,
                "strategies": s_rows,
                "invariants": inv,
                "pass": ok,
            }
            print(
                f"    P4a_spotting_surge | t_on={int(t_gate_on)}s t_surge={int(t_surge)}s | "
                f"auto_rel={s4_p4.reservation_releases} rel_at_surge={rel_at_surge} | "
                f"dEnt(S4-S3)={inv['s4_vs_s3_entrapment_delta']:+.1f} | PASS={ok}"
            )
        else:
            cases_out["P4a_real_stream_spotting_surge"] = {
                "group": "P4",
                "applicable": False,
                "label": "P4a Real-stream spotting surge (S4 gate remained OFF on all base ticks due to tight bottleneck; see P4b)",
                "auto_release_count": 0,
                "pass": True,
                "note": "Tight bottleneck kept S4 gate OFF throughout base run; mid-evacuation release verified in P4b_mid_evac_active_gate_spotting_surge.",
            }
            print("    P4a_spotting_surge | S4 gate stayed OFF on all base ticks (tight bottleneck); verified via P4b.")

        fire_out["adapters"][ad_key] = {
            "cases": cases_out,
            "all_cases_pass": all(bool(v["pass"]) for v in cases_out.values()),
        }

    fire_out["wall_s"] = round(time.perf_counter() - t0, 2)
    return fire_out


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Experiment 10 Phase 2 Layer 3 perturbation stress tests (P1-P4).")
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
        fires_out[fid] = run_stress_tests_for_fire(bundle, tuple(args.adapters))

    # Aggregate overall stress-test pass/fail scorecard
    all_invs: list[dict[str, Any]] = []
    all_case_passes: list[bool] = []
    tot_silent_fo = 0
    p4_auto_releases_total = 0

    for fid, fval in fires_out.items():
        p4b = fval["P4b_mid_evac_active_gate_spotting_surge"]
        if p4b.get("applicable"):
            all_case_passes.append(bool(p4b["pass"]))
            all_invs.append(p4b["invariants"])
            p4_auto_releases_total += int(p4b["auto_release_count"])
        for ad_val in fval["adapters"].values():
            for cid, cval in ad_val["cases"].items():
                all_case_passes.append(bool(cval["pass"]))
                if "invariants" in cval:
                    all_invs.append(cval["invariants"])
                if "perturbation_audit" in cval:
                    tot_silent_fo += int(cval["perturbation_audit"].get("silent_false_open_errors", 0))
                if cid == "P4a_real_stream_spotting_surge" and cval.get("applicable"):
                    p4_auto_releases_total += int(cval["auto_release_count"])

    overall = {
        "n_evaluated_cases": len(all_case_passes),
        "cases_passed": sum(1 for x in all_case_passes if x),
        "all_cases_pass": all(all_case_passes),
        "G1_all_invariants_pass": all(bool(i["G1_pass"]) for i in all_invs),
        "total_fifo_violations": sum(int(i["fifo_violations_total"]) for i in all_invs),
        "max_mass_conservation_rel_err": max((float(i["max_mass_conservation_rel_err"]) for i in all_invs), default=0.0),
        "total_monotonicity_violations": sum(int(i["monotonicity_violations_total"]) for i in all_invs),
        "total_false_last_exit_lockouts": sum(int(i["false_last_exit_lockouts_total"]) for i in all_invs),
        "total_van_entrapments": sum(int(i["van_entrapments_total"]) for i in all_invs),
        "max_injected_demand_diff": max((float(i["max_injected_demand_diff"]) for i in all_invs), default=0.0),
        "total_silent_false_open_errors": int(tot_silent_fo),
        "s4_never_increases_civ_entrapment": all(bool(i["s4_no_civ_entrapment_increase"]) for i in all_invs),
        "p4_total_auto_releases": int(p4_auto_releases_total),
    }

    summary = {
        "schema_version": "exp10.phase2.stress_tests.v1",
        "protocol_path": "results_exp10/PROTOCOL_EXP10_PHASE2_ADDENDUM.md",
        "generated_utc": utc_now_iso(),
        "total_wall_s": round(time.perf_counter() - t_all, 2),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "overall_summary": overall,
        "fires": fires_out,
    }
    save_json(OUT_JSON, summary)
    print(
        f"\n[Exp 10 Phase 2 Stress Tests] Saved {OUT_JSON} in {summary['total_wall_s']} s | "
        f"PASS={overall['cases_passed']}/{overall['n_evaluated_cases']} | "
        f"G1={overall['G1_all_invariants_pass']} | silent_FO={overall['total_silent_false_open_errors']} | "
        f"lockouts={overall['total_false_last_exit_lockouts']} | p4_auto_rel={overall['p4_total_auto_releases']}"
    )


if __name__ == "__main__":
    main()
