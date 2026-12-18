#!/usr/bin/env python3
"""Experiment 11 Part A — Controlled Lag-Fooling Diagnostic & Safety-Buffer Evaluation.

Investigates Limitation #2 scientifically across 4 diverse CA & KR historical wildfires
(Camp Fire 2018, Palisades 2025, Uiseong-Andong 2025, Gangneung 2023) x 2 adapters
(HistoricalOracleAdapter + PASS4G4SpottingAdapter) x 9 arrival-time lags:
    [-30, -15, 0, +10, +15, +20, +30, +45, +60] minutes.

Modes:
  - `--mode unbuffered`: runs the unbuffered gate diagnostic WITHOUT modifying gate logic,
    writing `results_exp11/lag_diagnostic_unbuffered.json`.
  - `--mode buffered`: compares unbuffered (0 s) against opt-in safety buffers (e.g.
    `lag_safety_buffer_s` in {0, 900, 1800, 3600} s and optional `survival_margin_discount`),
    verifying both false-activation elimination and preservation of legitimate peak-surge
    emergency reservation on Gangneung 2023, writing `results_exp11/lag_diagnostic_summary.json`.

All metrics are strictly model outputs on reconstructed fire timing in simulated scenarios.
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
import inspect
import json
import math
import pickle
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp10_multifire import (  # noqa: E402
    MODEL_OUTPUT_DISCLAIMER,
    load_fire_bundle,
    make_frozen_router_config,
)
from scripts.run_exp10_stress_tests import (  # noqa: E402
    load_camp_stress_bundle,
    perturb_p1_time_shift,
)
from src import dynamic_router as dr  # noqa: E402
from src.dynamic_router import (  # noqa: E402
    EmergencyGateDecision,
    ExitCorridor,
    RouterConfig,
    _verify_all_origins_connected,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    exact_poisson_binomial_clearance_prob,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
)
from src.exp9_common import save_json, utc_now_iso  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.hazard_interface import EdgeHazardState, count_monotonicity_violations  # noqa: E402

RESULTS_EXP11 = ROOT / "results_exp11"
DEFAULT_CACHE_DIR = Path(
    "/Users/jp/.gemini/antigravity/brain/07d04401-84c4-4462-87cc-4b122cf15383/scratch/exp11_streams"
)

PART_A_FIRES: tuple[str, ...] = (
    "camp_fire_2018",
    "palisades_2025",
    "uiseong_yeongdeok_2025",
    "gangneung_2023",
)
LAG_MINUTES: tuple[int, ...] = (-30, -15, 0, 10, 15, 20, 30, 45, 60)


def load_any_fire_bundle(fire_id: str) -> dict[str, Any]:
    """Load Camp Fire 2018 or any Exp 10 Phase 2 fire bundle."""
    if fire_id == "camp_fire_2018":
        b = load_camp_stress_bundle()
        b["pass4_adapter_key"] = "pass4_g4_spotting_m03"
        return b
    return load_fire_bundle(fire_id)


def _compute_eval_edges(g, sctm, corridors: Sequence[ExitCorridor]) -> list[int]:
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
    return sorted(eval_edge_set)


def _load_or_eval_base_stream(
    fire_id: str,
    ad_key: str,
    adapter,
    g,
    ticks: Sequence[float],
    eval_edges: Sequence[int],
    cache_dir: Path | None,
) -> tuple[dict[float, dict[int, EdgeHazardState]], float, bool]:
    """Evaluate (or load cached read-only scratch copy of) the unshifted base hazard stream."""
    cache_path = None
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = cache_dir / f"{fire_id}__{ad_key}__n{len(ticks)}_e{len(eval_edges)}.pkl"
        if cache_path.exists():
            t0 = time.perf_counter()
            with open(cache_path, "rb") as f:
                stream = pickle.load(f)
            return stream, time.perf_counter() - t0, True

    t0 = time.perf_counter()
    stream = adapter.evaluate_stream(g, ticks, edge_ids=eval_edges)
    wall = time.perf_counter() - t0
    if cache_path is not None:
        tmp = cache_path.with_suffix(".pkl.tmp")
        with open(tmp, "wb") as f:
            pickle.dump(stream, f, protocol=pickle.HIGHEST_PROTOCOL)
        tmp.replace(cache_path)
    return stream, wall, False


def _hazard_at(stream: Mapping[float, Mapping[int, EdgeHazardState]], stream_ts: Sequence[float], t_s: float) -> Mapping[int, EdgeHazardState]:
    best_t = stream_ts[0]
    for ts in stream_ts:
        if ts <= t_s + 1.0e-6:
            best_t = ts
        else:
            break
    return stream[best_t]


def _build_strict_civ_blocked_mask(
    n_edges: int,
    base_disallowed: np.ndarray,
    hazard_states: Mapping[int, EdgeHazardState],
    block_threshold: float = 0.50,
) -> np.ndarray:
    blk = base_disallowed.copy()
    for e, st in hazard_states.items():
        if 0 <= e < n_edges and st.p_passable_civ < block_threshold:
            blk[e] = True
    return blk


def _decompose_premature_tick(
    g,
    corridors: Sequence[ExitCorridor],
    dec_lag: EmergencyGateDecision,
    dec_true: EmergencyGateDecision,
    blk_true: np.ndarray,
    active_origins: Sequence[int],
    shelters: Sequence[int],
    dem_rem: float,
    gate_threshold: float,
) -> dict[str, Any]:
    """Exact 3-factor Shapley decomposition of premature gate activation under lag."""
    c_star = dec_lag.reserved_corridor_id
    assert c_star is not None
    corr_by_id = {c.corridor_id: c for c in corridors}
    st_lag = {cs.corridor_id: cs for cs in dec_lag.corridor_statuses}
    st_true = {cs.corridor_id: cs for cs in dec_true.corridor_statuses}

    # Check true connectivity if c_star is removed under unshifted hazard mask
    test_blk_true = blk_true.copy()
    for e in corr_by_id[c_star].edges:
        test_blk_true[e] = True
    conn_true_ok = _verify_all_origins_connected(g, active_origins, shelters, test_blk_true)

    rem_true_ids = [cid for cid, cs in st_true.items() if cs.viable_civ and cid != c_star]
    rem_lag_ids = [cid for cid, cs in st_lag.items() if cs.viable_civ and cid != c_star]

    p_clear_lag = float(dec_lag.remaining_civ_clearance_prob)
    p_clear_true_raw = exact_poisson_binomial_clearance_prob(
        [st_true[j].clearable_capacity_veh for j in rem_true_ids],
        [st_true[j].survival_prob_civ for j in rem_true_ids],
        dem_rem,
    )
    c_star_true_st = st_true.get(c_star)
    c_star_true_viable_civ = bool(c_star_true_st is not None and c_star_true_st.viable_civ)
    c_star_true_viable_emg = bool(
        c_star_true_st is not None
        and (c_star_true_st.min_p_van >= 0.50 or c_star_true_st.min_p_eng >= 0.50)
    )
    p_clear_true_chosen = (
        p_clear_true_raw
        if (conn_true_ok and len(rem_true_ids) >= 1 and c_star_true_viable_emg)
        else 0.0
    )
    best_p_clear_true_any = float(dec_true.remaining_civ_clearance_prob)
    premature_chosen = bool(p_clear_true_chosen < gate_threshold - 1.0e-12)
    premature_any = bool((not dec_true.gate_passed) or (best_p_clear_true_any < gate_threshold - 1.0e-12))

    # 3-factor ablation on remaining corridors R = union(rem_lag, rem_true)
    rem_union = sorted(set(rem_lag_ids) | set(rem_true_ids))
    false_viable_ids = [j for j in rem_lag_ids if j not in st_true or not st_true[j].viable_civ]
    common_viable_ids = [j for j in rem_lag_ids if j in st_true and st_true[j].viable_civ]

    def _eff_spd(cs) -> float:
        denom = cs.bottleneck_cap_vps * cs.open_duration_s
        if denom > 1.0e-9:
            return float(cs.clearable_capacity_veh / denom)
        return 1.0

    def _eval_combo(b_dur: int, b_ps: int, b_viab: int) -> float:
        caps: list[float] = []
        probs: list[float] = []
        for j in rem_union:
            cs_t = st_true[j]
            cs_l = st_lag[j]
            v_t = cs_t.viable_civ
            v_l = cs_l.viable_civ
            if v_t and v_l:
                dur = cs_l.open_duration_s if b_dur else cs_t.open_duration_s
                ps = cs_l.survival_prob_civ if b_ps else cs_t.survival_prob_civ
                spd = _eff_spd(cs_l) if b_ps else _eff_spd(cs_t)
                caps.append(cs_l.bottleneck_cap_vps * dur * spd)
                probs.append(ps)
            elif (not v_t) and v_l:
                if b_viab:
                    caps.append(cs_l.clearable_capacity_veh)
                    probs.append(cs_l.survival_prob_civ)
            elif v_t and (not v_l):
                if not b_viab:
                    caps.append(cs_t.clearable_capacity_veh)
                    probs.append(cs_t.survival_prob_civ)
        return exact_poisson_binomial_clearance_prob(caps, probs, dem_rem)

    f_tbl = {
        (bd, bp, bv): _eval_combo(bd, bp, bv)
        for bd in (0, 1)
        for bp in (0, 1)
        for bv in (0, 1)
    }
    phi_dur = (
        (1.0 / 3.0) * (f_tbl[(1, 0, 0)] - f_tbl[(0, 0, 0)])
        + (1.0 / 6.0) * (f_tbl[(1, 1, 0)] - f_tbl[(0, 1, 0)])
        + (1.0 / 6.0) * (f_tbl[(1, 0, 1)] - f_tbl[(0, 0, 1)])
        + (1.0 / 3.0) * (f_tbl[(1, 1, 1)] - f_tbl[(0, 1, 1)])
    )
    phi_ps = (
        (1.0 / 3.0) * (f_tbl[(0, 1, 0)] - f_tbl[(0, 0, 0)])
        + (1.0 / 6.0) * (f_tbl[(1, 1, 0)] - f_tbl[(1, 0, 0)])
        + (1.0 / 6.0) * (f_tbl[(0, 1, 1)] - f_tbl[(0, 0, 1)])
        + (1.0 / 3.0) * (f_tbl[(1, 1, 1)] - f_tbl[(1, 0, 1)])
    )
    phi_viab = (
        (1.0 / 3.0) * (f_tbl[(0, 0, 1)] - f_tbl[(0, 0, 0)])
        + (1.0 / 6.0) * (f_tbl[(1, 0, 1)] - f_tbl[(1, 0, 0)])
        + (1.0 / 6.0) * (f_tbl[(0, 1, 1)] - f_tbl[(0, 1, 0)])
        + (1.0 / 3.0) * (f_tbl[(1, 1, 1)] - f_tbl[(1, 1, 0)])
    )
    conn_gap = p_clear_true_raw - p_clear_true_chosen

    dur_diffs = [st_lag[j].open_duration_s - st_true[j].open_duration_s for j in common_viable_ids]
    ps_diffs = [st_lag[j].survival_prob_civ - st_true[j].survival_prob_civ for j in common_viable_ids]

    return {
        "t_s": float(dec_lag.t_eval_s),
        "chosen_corridor_id": int(c_star),
        "chosen_corridor_name": dec_lag.reserved_corridor_name,
        "remaining_demand_veh": float(dem_rem),
        "p_clear_lag": round(p_clear_lag, 6),
        "p_clear_true_raw": round(p_clear_true_raw, 6),
        "p_clear_true_chosen": round(p_clear_true_chosen, 6),
        "best_p_clear_true_any": round(best_p_clear_true_any, 6),
        "conn_true_ok": bool(conn_true_ok),
        "c_star_true_viable_civ": c_star_true_viable_civ,
        "c_star_true_viable_emg": c_star_true_viable_emg,
        "premature_chosen": premature_chosen,
        "premature_any": premature_any,
        "n_viable_lag": int(len(rem_lag_ids) + 1),
        "n_viable_true": int(sum(1 for cs in st_true.values() if cs.viable_civ)),
        "n_false_viable_rem_corridors": int(len(false_viable_ids)),
        "mean_open_dur_inflation_s": round(float(np.mean(dur_diffs)), 2) if dur_diffs else 0.0,
        "max_open_dur_inflation_s": round(float(np.max(dur_diffs)), 2) if dur_diffs else 0.0,
        "mean_p_surv_inflation": round(float(np.mean(ps_diffs)), 6) if ps_diffs else 0.0,
        "max_p_surv_inflation": round(float(np.max(ps_diffs)), 6) if ps_diffs else 0.0,
        "delta_p_clear_raw": round(f_tbl[(1, 1, 1)] - f_tbl[(0, 0, 0)], 6),
        "shapley_open_dur": round(phi_dur, 6),
        "shapley_p_surv": round(phi_ps, 6),
        "shapley_false_viab": round(phi_viab, 6),
        "connectivity_or_cstar_gap": round(conn_gap, 6),
        "single_factor_fools": {
            "open_dur_only": bool(f_tbl[(1, 0, 0)] >= gate_threshold - 1.0e-12),
            "p_surv_only": bool(f_tbl[(0, 1, 0)] >= gate_threshold - 1.0e-12),
            "false_viab_only": bool(f_tbl[(0, 0, 1)] >= gate_threshold - 1.0e-12),
            "dur_plus_psurv_no_false_viab": bool(f_tbl[(1, 1, 0)] >= gate_threshold - 1.0e-12),
            "connectivity_or_cstar_only": bool(
                premature_chosen and p_clear_true_raw >= gate_threshold - 1.0e-12
            ),
        },
    }


def _run_s4_with_gate_spy(
    g,
    vpop: Mapping[int, float],
    shelters: Sequence[int],
    lag_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    *,
    adapter_name: str,
    corridors: Sequence[ExitCorridor],
    sctm,
    origin_fire_s: Mapping[int, int],
    cfg: RouterConfig,
):
    """Run (S4) while observing exact arguments & decisions of `evaluate_emergency_corridor_gate`."""
    orig_fn = dr.evaluate_emergency_corridor_gate
    records: list[dict[str, Any]] = []

    def _spy(*args, **kwargs):
        dec = orig_fn(*args, **kwargs)
        # Positional signature:
        # (graph, corridors, hazard_states, active_origins, shelters, remaining_demand_veh, t_eval_s, rem_evac_interval_s, ...)
        records.append({
            "active_origins": list(args[3]),
            "remaining_demand_veh": float(args[5]),
            "t_eval_s": float(args[6]),
            "rem_evac_interval_s": float(args[7]),
            "decision": dec,
        })
        return dec

    dr.evaluate_emergency_corridor_gate = _spy
    try:
        res_s4 = run_strategy_simulation(
            g,
            vpop,
            shelters,
            lag_stream,
            strategy="S4",
            adapter_name=adapter_name,
            corridors=corridors,
            shared_ctm=sctm,
            origin_fire_s=origin_fire_s,
            cfg=cfg,
        )
    finally:
        dr.evaluate_emergency_corridor_gate = orig_fn
    return res_s4, records


def _audit_s4_gate_against_unshifted(
    g,
    corridors: Sequence[ExitCorridor],
    shelters: Sequence[int],
    base_disallowed: np.ndarray,
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    base_ts: Sequence[float],
    spy_records: Sequence[dict[str, Any]],
    total_initial_demand_veh: float,
    cfg: RouterConfig,
) -> dict[str, Any]:
    """Audit every active gate tick in `spy_records` against the unshifted truth stream `base_stream`."""
    orig_eval = dr.evaluate_emergency_corridor_gate
    sig_params = set(inspect.signature(orig_eval).parameters.keys())
    extra_unbuf_kwargs: dict[str, Any] = {}
    if "lag_safety_buffer_s" in sig_params:
        extra_unbuf_kwargs["lag_safety_buffer_s"] = 0.0
    if "survival_margin_discount" in sig_params:
        extra_unbuf_kwargs["survival_margin_discount"] = 0.0

    premature_chosen_ticks: list[dict[str, Any]] = []
    premature_any_ticks: list[dict[str, Any]] = []
    premature_peak_chosen = 0
    premature_peak_any = 0
    premature_tail_chosen = 0
    premature_tail_any = 0
    gate_pass_peak = 0
    gate_pass_tail = 0
    release_reasons: dict[str, int] = {}

    for rec in spy_records:
        dec_lag: EmergencyGateDecision = rec["decision"]
        if dec_lag.released_previous_reservation:
            rr = dec_lag.release_reason or "unknown"
            release_reasons[rr] = release_reasons.get(rr, 0) + 1
        if not dec_lag.gate_passed:
            continue

        t_eval = float(rec["t_eval_s"])
        dem_rem = float(rec["remaining_demand_veh"])
        rem_evac = float(rec["rem_evac_interval_s"])
        active_origs = rec["active_origins"]
        is_peak = bool(
            (dem_rem > 0.05 * total_initial_demand_veh) or (t_eval <= float(cfg.evac_clearance_horizon_s))
        )
        if is_peak:
            gate_pass_peak += 1
        else:
            gate_pass_tail += 1

        hz_true = _hazard_at(base_stream, base_ts, t_eval)
        blk_true = _build_strict_civ_blocked_mask(
            g.n_edges, base_disallowed, hz_true, block_threshold=cfg.block_threshold
        )
        dec_true = orig_eval(
            g,
            corridors,
            hz_true,
            active_origs,
            shelters,
            dem_rem,
            t_eval,
            rem_evac,
            gate_threshold=cfg.gate_prob_threshold,
            block_threshold=cfg.block_threshold,
            base_blocked_mask=blk_true,
            **extra_unbuf_kwargs,
        )
        info = _decompose_premature_tick(
            g, corridors, dec_lag, dec_true, blk_true, active_origs, shelters, dem_rem, cfg.gate_prob_threshold
        )
        info["is_peak_evac"] = is_peak
        if info["premature_chosen"]:
            premature_chosen_ticks.append(info)
            if is_peak:
                premature_peak_chosen += 1
            else:
                premature_tail_chosen += 1
        if info["premature_any"]:
            premature_any_ticks.append(info)
            if is_peak:
                premature_peak_any += 1
            else:
                premature_tail_any += 1

    # Aggregate Shapley & single-factor root-cause statistics across premature_chosen ticks
    n_pre = len(premature_chosen_ticks)
    if n_pre > 0:
        sum_dp = sum(x["delta_p_clear_raw"] for x in premature_chosen_ticks)
        sum_phi_dur = sum(x["shapley_open_dur"] for x in premature_chosen_ticks)
        sum_phi_ps = sum(x["shapley_p_surv"] for x in premature_chosen_ticks)
        sum_phi_viab = sum(x["shapley_false_viab"] for x in premature_chosen_ticks)
        sum_conn_gap = sum(x["connectivity_or_cstar_gap"] for x in premature_chosen_ticks)
        denom_sh = max(1.0e-9, abs(sum_dp))
        root_cause = {
            "n_premature_chosen_ticks": n_pre,
            "mean_delta_p_clear_raw": round(sum_dp / n_pre, 6),
            "mean_shapley_open_dur": round(sum_phi_dur / n_pre, 6),
            "mean_shapley_p_surv": round(sum_phi_ps / n_pre, 6),
            "mean_shapley_false_viab": round(sum_phi_viab / n_pre, 6),
            "mean_connectivity_or_cstar_gap": round(sum_conn_gap / n_pre, 6),
            "share_open_dur_pct": round(100.0 * sum_phi_dur / denom_sh, 2),
            "share_p_surv_pct": round(100.0 * sum_phi_ps / denom_sh, 2),
            "share_false_viab_pct": round(100.0 * sum_phi_viab / denom_sh, 2),
            "count_open_dur_only_fools": sum(1 for x in premature_chosen_ticks if x["single_factor_fools"]["open_dur_only"]),
            "count_p_surv_only_fools": sum(1 for x in premature_chosen_ticks if x["single_factor_fools"]["p_surv_only"]),
            "count_false_viab_only_fools": sum(1 for x in premature_chosen_ticks if x["single_factor_fools"]["false_viab_only"]),
            "count_dur_plus_psurv_fools": sum(
                1 for x in premature_chosen_ticks if x["single_factor_fools"]["dur_plus_psurv_no_false_viab"]
            ),
            "count_connectivity_or_cstar_only": sum(
                1 for x in premature_chosen_ticks if x["single_factor_fools"]["connectivity_or_cstar_only"]
            ),
            "mean_open_dur_inflation_s": round(
                float(np.mean([x["mean_open_dur_inflation_s"] for x in premature_chosen_ticks])), 1
            ),
            "mean_p_surv_inflation": round(
                float(np.mean([x["mean_p_surv_inflation"] for x in premature_chosen_ticks])), 5
            ),
            "mean_false_viable_rem_corridors": round(
                float(np.mean([x["n_false_viable_rem_corridors"] for x in premature_chosen_ticks])), 2
            ),
        }
    else:
        root_cause = {
            "n_premature_chosen_ticks": 0,
            "mean_delta_p_clear_raw": 0.0,
            "mean_shapley_open_dur": 0.0,
            "mean_shapley_p_surv": 0.0,
            "mean_shapley_false_viab": 0.0,
            "mean_connectivity_or_cstar_gap": 0.0,
            "share_open_dur_pct": 0.0,
            "share_p_surv_pct": 0.0,
            "share_false_viab_pct": 0.0,
            "count_open_dur_only_fools": 0,
            "count_p_surv_only_fools": 0,
            "count_false_viab_only_fools": 0,
            "count_dur_plus_psurv_fools": 0,
            "count_connectivity_or_cstar_only": 0,
            "mean_open_dur_inflation_s": 0.0,
            "mean_p_surv_inflation": 0.0,
            "mean_false_viable_rem_corridors": 0.0,
        }

    return {
        "gate_total_ticks": int(len(spy_records)),
        "gate_pass_ticks": int(gate_pass_peak + gate_pass_tail),
        "gate_pass_peak_ticks": int(gate_pass_peak),
        "gate_pass_tail_ticks": int(gate_pass_tail),
        "premature_gate_ticks_chosen": int(len(premature_chosen_ticks)),
        "premature_gate_ticks_any": int(len(premature_any_ticks)),
        "premature_peak_chosen": int(premature_peak_chosen),
        "premature_peak_any": int(premature_peak_any),
        "premature_tail_chosen": int(premature_tail_chosen),
        "premature_tail_any": int(premature_tail_any),
        "release_reasons": release_reasons,
        "root_cause_decomposition": root_cause,
        "premature_tick_samples": premature_chosen_ticks[:12],
    }


def _make_cfg_with_buffer(
    t_mob_s: int,
    occupancy: float,
    lag_safety_buffer_s: float = 0.0,
    survival_margin_discount: float = 0.0,
    strict_in_network_demand: bool | None = None,
) -> RouterConfig:
    base = make_frozen_router_config(t_mob_s=t_mob_s, occupancy=occupancy)
    if lag_safety_buffer_s == 0.0 and survival_margin_discount == 0.0 and strict_in_network_demand is None:
        return base
    fields = {f.name for f in dataclasses.fields(RouterConfig)}
    kw: dict[str, Any] = {}
    if "lag_safety_buffer_s" in fields:
        kw["lag_safety_buffer_s"] = float(lag_safety_buffer_s)
    if "survival_margin_discount" in fields:
        kw["survival_margin_discount"] = float(survival_margin_discount)
    if "strict_in_network_demand" in fields and strict_in_network_demand is not None:
        kw["strict_in_network_demand"] = bool(strict_in_network_demand)
    return dataclasses.replace(base, **kw)


def run_fire_lag_sweep(
    fire_id: str,
    *,
    lags_min: Sequence[int],
    buffer_configs: Sequence[tuple[str, float, float, bool | None]],
    cache_dir: Path | None,
    compute_rescue: bool = False,
    adapters_filter: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Run controlled lag sweep for one fire across both adapters and all `buffer_configs`."""
    t0 = time.perf_counter()
    bundle = load_any_fire_bundle(fire_id)
    snap = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]
    base_cfg = make_frozen_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    fleet_cfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)

    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): max(1.0, float(pop) / float(base_cfg.occupancy))
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    tot_init_dem = float(sum(origin_veh.values()))
    origin_fire_s = {
        nid: vm.fire_arrival_s
        for nid, vm in snap.village_meta.items()
        if vm.fire_arrival_s is not None
    }
    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters, max_corridors=base_cfg.max_corridors
    )
    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors, dt_s=base_cfg.dt_s, target_cell_len_m=base_cfg.target_cell_len_m
    )
    eval_edges = _compute_eval_edges(g, sctm, corridors)
    ticks = [float(t) for t in range(0, g.H + 1, base_cfg.update_interval_s)]

    base_disallowed = np.ones(g.n_edges, dtype=bool)
    for e in sctm.allowed_edges:
        base_disallowed[e] = False

    adapters = [
        ("historical_oracle", bundle["oracle_adapter"]),
        (bundle["pass4_adapter_key"], bundle["pass4_adapter"]),
    ]
    if adapters_filter:
        filt = set(adapters_filter)
        adapters = [(k, a) for k, a in adapters if k in filt or ("satellite" in filt and k != "historical_oracle")]

    print(
        f"\n================ [Exp 11 Part A Lag Sweep: {fire_id}] "
        f"(N={g.n_nodes}, E={g.n_edges}, corr={len(corridors)}, ticks={len(ticks)}) ================"
    )

    adapters_out: dict[str, Any] = {}
    for ad_key, adapter in adapters:
        base_stream, stream_wall, from_cache = _load_or_eval_base_stream(
            fire_id, ad_key, adapter, g, ticks, eval_edges, cache_dir
        )
        base_ts = sorted(base_stream.keys())
        print(
            f"  [{fire_id} | {ad_key}] base stream ready in {stream_wall:.2f}s "
            f"(cached={from_cache}, edges={len(eval_edges)})"
        )

        # Evaluate S3 ONCE per lag (S3 has no emergency gate, so it is invariant across gate buffers!)
        lag_entries: dict[str, dict[str, Any]] = {}
        for lag_m in lags_min:
            delta_s = float(lag_m * 60)
            lag_label = f"{lag_m:+d}m"
            if lag_m == 0:
                lag_stream = base_stream
                p_audit = {"delta_s": 0.0, "n_pre_start_relaxed_edge_ticks": 0, "silent_false_open_errors": 0}
            else:
                lag_stream, p_audit = perturb_p1_time_shift(base_stream, delta_s)

            stream_mono = sum(count_monotonicity_violations(m) for m in lag_stream.values())
            res_s3 = run_strategy_simulation(
                g,
                vpop,
                snap.task.shelters,
                lag_stream,
                strategy="S3",
                adapter_name=f"{ad_key}:lag_{lag_label}",
                corridors=corridors,
                shared_ctm=sctm,
                origin_fire_s=origin_fire_s,
                cfg=base_cfg,
            )

            g_van_s3 = None
            g_van_s4 = None
            s3_van_res = None
            if compute_rescue:
                g_van_s3 = build_van_passable_graph(g, lag_stream, allow_thermal_van_corridors=False)
                g_van_s4 = build_van_passable_graph(g, lag_stream, allow_thermal_van_corridors=True)
                s3_van_res = solve_deadline_aware_rescue(
                    snap, g_van_s3, res_s3.d_td_van, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
                )

            by_buf: dict[str, Any] = {}
            for buf_name, buf_s, surv_disc, strict_dem in buffer_configs:
                cfg_b = _make_cfg_with_buffer(
                    bundle["t_mob_s"],
                    bundle["occupancy"],
                    lag_safety_buffer_s=buf_s,
                    survival_margin_discount=surv_disc,
                    strict_in_network_demand=strict_dem,
                )
                res_s4, spy_recs = _run_s4_with_gate_spy(
                    g,
                    vpop,
                    snap.task.shelters,
                    lag_stream,
                    adapter_name=f"{ad_key}:lag_{lag_label}:{buf_name}",
                    corridors=corridors,
                    sctm=sctm,
                    origin_fire_s=origin_fire_s,
                    cfg=cfg_b,
                )
                gate_audit = _audit_s4_gate_against_unshifted(
                    g, corridors, snap.task.shelters, base_disallowed, base_stream, base_ts, spy_recs, tot_init_dem, cfg_b
                )

                d_ent = float(res_s4.total_simulated_entrapped_vehicles - res_s3.total_simulated_entrapped_vehicles)
                d_pq = float(res_s4.peak_network_queue_vehicles - res_s3.peak_network_queue_vehicles)
                d_haz = float(res_s4.hazard_exposure_veh_s - res_s3.hazard_exposure_veh_s)
                d_arr = float(res_s4.total_arrived_vehicles - res_s3.total_arrived_vehicles)

                rescue_block = None
                if compute_rescue and g_van_s4 is not None and s3_van_res is not None:
                    s4_van_res = solve_deadline_aware_rescue(
                        snap, g_van_s4, res_s4.d_td_van, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
                    )
                    rescue_block = {
                        "s3_van_residents": int(s3_van_res.residents_transported),
                        "s4_van_residents": int(s4_van_res.residents_transported),
                        "s4_minus_s3_van_residents": int(s4_van_res.residents_transported - s3_van_res.residents_transported),
                        "s4_van_trips": int(s4_van_res.trips_completed),
                        "s4_van_entrapments": int(s4_van_res.van_entrapments),
                    }

                inv_ok = (
                    res_s3.fifo_violations_civ == 0
                    and res_s3.fifo_violations_van == 0
                    and res_s4.fifo_violations_civ == 0
                    and res_s4.fifo_violations_van == 0
                    and max(res_s3.max_mass_conservation_rel_err, res_s4.max_mass_conservation_rel_err) < 1.0e-12
                    and stream_mono == 0
                    and res_s3.monotonicity_violations == 0
                    and res_s4.monotonicity_violations == 0
                    and res_s3.false_last_exit_lockouts == 0
                    and res_s4.false_last_exit_lockouts == 0
                    and abs(res_s4.total_injected_vehicles - res_s3.total_injected_vehicles) <= 1.0e-6
                )

                by_buf[buf_name] = {
                    "lag_safety_buffer_s": float(buf_s),
                    "survival_margin_discount": float(surv_disc),
                    "strict_in_network_demand": bool(cfg_b.effective_strict_in_network_demand),
                    "s4_arrived_vehicles": res_s4.total_arrived_vehicles,
                    "s4_peak_queue_vehicles": res_s4.peak_network_queue_vehicles,
                    "s4_entrapped_vehicles": res_s4.total_simulated_entrapped_vehicles,
                    "s4_hazard_exposure_veh_s": res_s4.hazard_exposure_veh_s,
                    "s4_route_switches": res_s4.route_switches_total,
                    "s4_gate_pass_ticks": int(res_s4.gate_pass_ticks),
                    "s4_gate_fail_ticks": int(res_s4.gate_fail_ticks),
                    "s4_reservation_releases": int(res_s4.reservation_releases),
                    "s4_min_clearance_prob_when_reserved": res_s4.min_clearance_prob_when_reserved,
                    "s4_minus_s3_entrapment_veh": round(d_ent, 4),
                    "s4_minus_s3_peak_queue_veh": round(d_pq, 4),
                    "s4_minus_s3_hazard_exposure_veh_s": round(d_haz, 2),
                    "s4_minus_s3_arrived_veh": round(d_arr, 4),
                    "strict_entrapment_regression": bool(d_ent > 1.0e-6),
                    "material_entrapment_regression_ge_1veh": bool(d_ent >= 1.0),
                    "gate_audit": gate_audit,
                    "invariants_ok": bool(inv_ok),
                    "max_mass_err": float(max(res_s3.max_mass_conservation_rel_err, res_s4.max_mass_conservation_rel_err)),
                    "rescue_greedy": rescue_block,
                }

                print(
                    f"    lag={lag_label:4s} [{buf_name:14s}] | gate={res_s4.gate_pass_ticks:3d}/{res_s4.gate_pass_ticks+res_s4.gate_fail_ticks:3d} "
                    f"(rel={res_s4.reservation_releases}) | prem_ch={gate_audit['premature_gate_ticks_chosen']:3d} "
                    f"(pk={gate_audit['premature_peak_chosen']:2d}) prem_any={gate_audit['premature_gate_ticks_any']:3d} | "
                    f"dEnt={d_ent:+7.2f} dPQ={d_pq:+7.2f} dHaz={d_haz/1e6:+6.3f}M | "
                    f"phi(dur/ps/viab)={gate_audit['root_cause_decomposition']['share_open_dur_pct']:5.1f}/"
                    f"{gate_audit['root_cause_decomposition']['share_p_surv_pct']:5.1f}/"
                    f"{gate_audit['root_cause_decomposition']['share_false_viab_pct']:5.1f}%"
                )

            lag_entries[lag_label] = {
                "lag_min": int(lag_m),
                "lag_s": float(delta_s),
                "perturbation_audit": p_audit,
                "s3": {
                    "total_injected_vehicles": res_s3.total_injected_vehicles,
                    "total_arrived_vehicles": res_s3.total_arrived_vehicles,
                    "peak_queue_vehicles": res_s3.peak_network_queue_vehicles,
                    "entrapped_vehicles": res_s3.total_simulated_entrapped_vehicles,
                    "hazard_exposure_veh_s": res_s3.hazard_exposure_veh_s,
                    "route_switches": res_s3.route_switches_total,
                },
                "by_buffer": by_buf,
            }

        adapters_out[ad_key] = {
            "stream_eval_wall_s": round(stream_wall, 3),
            "stream_from_cache": bool(from_cache),
            "lags": lag_entries,
        }

    return {
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "n_nodes": int(g.n_nodes),
        "n_edges": int(g.n_edges),
        "n_corridors": int(len(corridors)),
        "horizon_s": int(g.H),
        "total_initial_demand_veh": round(tot_init_dem, 2),
        "is_real_demographics": bool(bundle.get("demographics_overlay", {}).get("is_real_data", True)),
        "wall_s": round(time.perf_counter() - t0, 2),
        "adapters": adapters_out,
    }


def _aggregate_lag_summary(fires_out: Mapping[str, Any], buffer_names: Sequence[str]) -> dict[str, Any]:
    """Aggregate fooling, root-cause Shapley shares, regressions, and Gangneung utility across buffers."""
    by_buffer: dict[str, Any] = {}
    for bname in buffer_names:
        tot_cases = 0
        pos_lag_cases = 0
        tot_gate_pass = 0
        tot_prem_ch = 0
        tot_prem_any = 0
        tot_prem_pk_ch = 0
        tot_prem_pk_any = 0
        cases_with_prem_ch = 0
        cases_with_prem_any = 0
        strict_reg_cases = 0
        material_reg_cases = 0
        max_d_ent = 0.0
        max_d_pq = 0.0
        tot_releases = 0
        all_inv_ok = True

        # Weighted Shapley sums across all premature ticks (for positive lags and overall)
        sh_dur_sum = 0.0
        sh_ps_sum = 0.0
        sh_viab_sum = 0.0
        sh_dp_sum = 0.0
        cnt_dur_only = 0
        cnt_ps_only = 0
        cnt_viab_only = 0
        cnt_dur_ps = 0
        cnt_conn_only = 0

        gangneung_check: dict[str, Any] = {}

        for fid, fval in fires_out.items():
            for ad_key, aval in fval["adapters"].items():
                for lag_lbl, lval in aval["lags"].items():
                    rec = lval["by_buffer"][bname]
                    ga = rec["gate_audit"]
                    rc = ga["root_cause_decomposition"]
                    tot_cases += 1
                    if lval["lag_min"] > 0:
                        pos_lag_cases += 1
                    tot_gate_pass += int(rec["s4_gate_pass_ticks"])
                    tot_prem_ch += int(ga["premature_gate_ticks_chosen"])
                    tot_prem_any += int(ga["premature_gate_ticks_any"])
                    tot_prem_pk_ch += int(ga["premature_peak_chosen"])
                    tot_prem_pk_any += int(ga["premature_peak_any"])
                    if ga["premature_gate_ticks_chosen"] > 0:
                        cases_with_prem_ch += 1
                    if ga["premature_gate_ticks_any"] > 0:
                        cases_with_prem_any += 1
                    if rec["strict_entrapment_regression"]:
                        strict_reg_cases += 1
                    if rec["material_entrapment_regression_ge_1veh"]:
                        material_reg_cases += 1
                    max_d_ent = max(max_d_ent, float(rec["s4_minus_s3_entrapment_veh"]))
                    max_d_pq = max(max_d_pq, float(rec["s4_minus_s3_peak_queue_veh"]))
                    tot_releases += int(rec["s4_reservation_releases"])
                    all_inv_ok = all_inv_ok and bool(rec["invariants_ok"])

                    n_p = int(rc["n_premature_chosen_ticks"])
                    if n_p > 0:
                        sh_dur_sum += float(rc["mean_shapley_open_dur"]) * n_p
                        sh_ps_sum += float(rc["mean_shapley_p_surv"]) * n_p
                        sh_viab_sum += float(rc["mean_shapley_false_viab"]) * n_p
                        sh_dp_sum += float(rc["mean_delta_p_clear_raw"]) * n_p
                        cnt_dur_only += int(rc["count_open_dur_only_fools"])
                        cnt_ps_only += int(rc["count_p_surv_only_fools"])
                        cnt_viab_only += int(rc["count_false_viab_only_fools"])
                        cnt_dur_ps += int(rc["count_dur_plus_psurv_fools"])
                        cnt_conn_only += int(rc["count_connectivity_or_cstar_only"])

                    if fid == "gangneung_2023" and lval["lag_min"] == 0:
                        gangneung_check[ad_key] = {
                            "gate_pass_ticks": int(rec["s4_gate_pass_ticks"]),
                            "gate_pass_peak_ticks": int(ga["gate_pass_peak_ticks"]),
                            "reservation_releases": int(rec["s4_reservation_releases"]),
                            "s4_minus_s3_entrapment_veh": float(rec["s4_minus_s3_entrapment_veh"]),
                            "rescue_greedy": rec["rescue_greedy"],
                        }

        denom = max(1.0e-9, abs(sh_dp_sum))
        by_buffer[bname] = {
            "total_cases": tot_cases,
            "positive_lag_cases": pos_lag_cases,
            "all_invariants_ok": bool(all_inv_ok),
            "total_gate_pass_ticks": tot_gate_pass,
            "total_reservation_releases": tot_releases,
            "total_premature_ticks_chosen": tot_prem_ch,
            "total_premature_ticks_any": tot_prem_any,
            "total_premature_peak_ticks_chosen": tot_prem_pk_ch,
            "total_premature_peak_ticks_any": tot_prem_pk_any,
            "cases_with_premature_chosen": cases_with_prem_ch,
            "cases_with_premature_any": cases_with_prem_any,
            "strict_s4_gt_s3_entrapment_cases": strict_reg_cases,
            "material_s4_gt_s3_entrapment_ge_1veh_cases": material_reg_cases,
            "max_s4_minus_s3_entrapment_veh": round(max_d_ent, 4),
            "max_s4_minus_s3_peak_queue_veh": round(max_d_pq, 4),
            "pooled_root_cause_shapley": {
                "n_premature_chosen_ticks": tot_prem_ch,
                "share_open_dur_pct": round(100.0 * sh_dur_sum / denom, 2) if tot_prem_ch > 0 else 0.0,
                "share_p_surv_pct": round(100.0 * sh_ps_sum / denom, 2) if tot_prem_ch > 0 else 0.0,
                "share_false_viab_pct": round(100.0 * sh_viab_sum / denom, 2) if tot_prem_ch > 0 else 0.0,
                "count_open_dur_only_fools": cnt_dur_only,
                "count_p_surv_only_fools": cnt_ps_only,
                "count_false_viab_only_fools": cnt_viab_only,
                "count_dur_plus_psurv_fools": cnt_dur_ps,
                "count_connectivity_or_cstar_only": cnt_conn_only,
            },
            "gangneung_lag0_preservation": gangneung_check,
        }
    return by_buffer


def parse_buffer_spec(spec: str) -> tuple[str, float, float, bool | None]:
    """Parse `name:buf_s[:surv_disc[:strict_dem]]` (e.g. `buf_30m:1800:0.0:1`)."""
    parts = spec.split(":")
    if len(parts) == 2:
        return (parts[0], float(parts[1]), 0.0, None)
    if len(parts) == 3:
        return (parts[0], float(parts[1]), float(parts[2]), None)
    if len(parts) == 4:
        return (parts[0], float(parts[1]), float(parts[2]), bool(int(parts[3])))
    raise ValueError(f"Invalid buffer spec {spec!r}; expected name:buf_s[:surv_disc[:strict_dem]]")


def main() -> None:
    parser = argparse.ArgumentParser(description="Experiment 11 Part A: Lag-Fooling Diagnostic & Safety Buffer Sweep.")
    parser.add_argument("--mode", choices=["unbuffered", "buffered"], default="unbuffered")
    parser.add_argument("--fires", nargs="+", choices=list(PART_A_FIRES), default=list(PART_A_FIRES))
    parser.add_argument("--adapters", nargs="+", default=None)
    parser.add_argument("--lags-min", nargs="+", type=int, default=list(LAG_MINUTES))
    parser.add_argument(
        "--buffers",
        nargs="+",
        default=None,
        help="Buffer specs `name:buf_s[:surv_disc[:strict_dem]]` (used in --mode buffered).",
    )
    parser.add_argument("--cache-dir", type=str, default=str(DEFAULT_CACHE_DIR))
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--compute-rescue", action="store_true")
    parser.add_argument("--out-json", type=str, default=None)
    args = parser.parse_args()

    t_all = time.perf_counter()
    cache_dir = None if args.no_cache else Path(args.cache_dir)

    if args.mode == "unbuffered":
        buffer_configs: list[tuple[str, float, float, bool | None]] = [("unbuffered_0m", 0.0, 0.0, False)]
        default_out = RESULTS_EXP11 / "lag_diagnostic_unbuffered.json"
    else:
        if args.buffers:
            buffer_configs = [parse_buffer_spec(s) for s in args.buffers]
        else:
            buffer_configs = [
                ("unbuffered_0m", 0.0, 0.0, False),
                ("demand_fix_0m", 0.0, 0.0, True),
                ("buf_15m", 900.0, 0.0, True),
                ("buf_30m", 1800.0, 0.0, True),
                ("buf_60m_conf", 3600.0, 0.0, True),
            ]
        default_out = RESULTS_EXP11 / "lag_diagnostic_summary.json"

    out_path = Path(args.out_json) if args.out_json else default_out

    fires_out: dict[str, Any] = {}
    for fid in args.fires:
        fires_out[fid] = run_fire_lag_sweep(
            fid,
            lags_min=args.lags_min,
            buffer_configs=buffer_configs,
            cache_dir=cache_dir,
            compute_rescue=(args.compute_rescue or args.mode == "buffered"),
            adapters_filter=args.adapters,
        )

    buf_names = [b[0] for b in buffer_configs]
    agg = _aggregate_lag_summary(fires_out, buf_names)
    payload = {
        "schema_version": f"exp11.part_a.{args.mode}.v1",
        "protocol_path": "results_exp11/PROTOCOL_EXP11_MILP_AND_LAG_DIAGNOSTIC.md",
        "mode": args.mode,
        "generated_utc": utc_now_iso(),
        "total_wall_s": round(time.perf_counter() - t_all, 2),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "fires_evaluated": list(args.fires),
        "lags_min": [int(x) for x in args.lags_min],
        "buffer_configs": [
            {
                "name": n,
                "lag_safety_buffer_s": float(bs),
                "survival_margin_discount": float(sd),
                "strict_in_network_demand": bool(sdem if sdem is not None else (bs > 0.0 or sd > 0.0)),
            }
            for n, bs, sd, sdem in buffer_configs
        ],
        "aggregate_by_buffer": agg,
        "fires": fires_out,
    }
    save_json(out_path, payload)
    print(f"\n[Exp 11 Part A ({args.mode})] Saved {out_path} in {payload['total_wall_s']} s")
    for bname, aval in agg.items():
        print(
            f"  {bname:16s}: gate_pass={aval['total_gate_pass_ticks']:4d} | "
            f"prem_ch={aval['total_premature_ticks_chosen']:4d} (pk={aval['total_premature_peak_ticks_chosen']:3d}) | "
            f"prem_any={aval['total_premature_ticks_any']:4d} (pk={aval['total_premature_peak_ticks_any']:3d}) | "
            f"strict_reg={aval['strict_s4_gt_s3_entrapment_cases']}/{aval['total_cases']} "
            f"(max_dEnt={aval['max_s4_minus_s3_entrapment_veh']:+.4f}) | "
            f"shapley(dur/ps/viab)={aval['pooled_root_cause_shapley']['share_open_dur_pct']:.1f}/"
            f"{aval['pooled_root_cause_shapley']['share_p_surv_pct']:.1f}/"
            f"{aval['pooled_root_cause_shapley']['share_false_viab_pct']:.1f}%"
        )


if __name__ == "__main__":
    main()
