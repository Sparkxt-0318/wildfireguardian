#!/usr/bin/env python3
"""Frozen Sub-Swarm 2 Benchmark & Verification Harness.

Measures three strict benchmark suites on real datasets (zero synthetic proxies for PeMS/KEC):
  (a) `pems`: Strict out-of-sample 64-station CA PeMS hindcast across
      `kincade_2019` (23 stns), `glass_2020` (23 stns), and `silverado_2020` (18 I-5 stns),
      evaluating `S1` and `S2` (plus optional `S3`/`S4` G1 safety checks) on speed RMSE,
      flow Spearman, fixed-FF onset error, dirMAE, and congested-station F1.
  (b) `uiseong`: Real Uiseong-Andong 2025 KEC Dataset 148 VDS expressway check + G1 safety.
  (c) `latency`: Contention-free 1-core (`OMP_NUM_THREADS=1`) alternating N=7 latency and
      isolated `tracemalloc` peak-memory audit across all 7 Exp 18 fires comparing baseline
      `84a796e` `C4_AMR_Graph` vs. candidate variants (`registry_only`, `full_realism`, etc.),
      plus an un-reported `cProfile` run identifying the exact CPU limiter.

Prints error counts, work counts, run-to-run ranges, and profile limiter per
`/pstack:benchmark-checklist`. All simulation metrics are model outputs on reconstructed
fire timing in simulated scenarios.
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
import cProfile
import csv
import gc
import importlib
import io
import json
import math
import pstats
import sys
import time
import tracemalloc
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.prepare_exp15_inputs import (  # noqa: E402
    CA_FIRES,
    build_origin_departure_weights_from_kernel,
)
from scripts.run_exp10_multifire import load_uiseong_fire_bundle  # noqa: E402
from scripts.run_exp13_unified_benchmark import (  # noqa: E402
    ALL_SEVEN_FIRES,
    _compute_eval_edges,
    load_exp13_fire_bundle,
    make_exp13_locked_router_config,
)
from scripts.run_exp14_empirical_validation import load_exp14_ca_fire_bundle  # noqa: E402
from scripts.run_exp15_lofo_hindcast_and_stress import (  # noqa: E402
    DATA_EXP15,
    evaluate_track1_pems_hindcast_exp15,
)
from src.dynamic_router import (  # noqa: E402
    StrategySimulationResult,
    build_shared_dynamic_ctm_network,
    enumerate_exit_corridors,
    run_strategy_simulation,
)
from src.exp17_dual_map_coupling import solve_exact_full_leave_by  # noqa: E402
from src.exp18_adaptive_multiepoch_synthesis import (  # noqa: E402
    AdaptiveDualMapRouter,
    build_exp18_ablation_arms,
    solve_exp18_dual_map_leave_by,
)

KEC_VDS_DIR = Path("/Users/jp/wildfireguardian-forecast/research/kcf-validate/out/vds")
KEC_OUT_DIR = Path("/Users/jp/wildfireguardian-forecast/research/kcf-validate/out")


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _congested_f1(per_station: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    tp = sum(1 for x in per_station if x["obs_congested"] and x["sim_congested_fixed_ff"])
    fp = sum(1 for x in per_station if (not x["obs_congested"]) and x["sim_congested_fixed_ff"])
    fn = sum(1 for x in per_station if x["obs_congested"] and (not x["sim_congested_fixed_ff"]))
    tn = sum(1 for x in per_station if (not x["obs_congested"]) and (not x["sim_congested_fixed_ff"]))
    prec = tp / float(tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / float(tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
    }


def _pool_pems_evals(per_fire_evals: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    all_stns: list[dict[str, Any]] = []
    dir_maes: list[float] = []
    for fid in CA_FIRES:
        ev = per_fire_evals[fid]
        all_stns.extend(ev["per_station_all"])
        dir_maes.append(float(ev["corridor_direction_flow_shares"]["direction_flow_share_mae"]))

    rmses = [float(x["speed_rmse_kmh"]) for x in all_stns]
    min_errs = [abs(float(x["min_speed_err_kmh"])) for x in all_stns]
    flw_sp = [float(x["norm_flow_spearman"]) for x in all_stns if x["norm_flow_spearman"] is not None]
    spd_sp = [float(x["speed_spearman"]) for x in all_stns if x["speed_spearman"] is not None]
    oerr_ff = [float(x["onset_err_fixed_ff_min"]) for x in all_stns if x["onset_err_fixed_ff_min"] is not None]
    aoerr_ff = [abs(e) for e in oerr_ff]
    cf1 = _congested_f1(all_stns)

    us101_stns = list(per_fire_evals["kincade_2019"]["per_station_all"]) + list(
        per_fire_evals["glass_2020"]["per_station_all"]
    )
    us101_rmses = [float(x["speed_rmse_kmh"]) for x in us101_stns]
    silv_rmses = [float(x["speed_rmse_kmh"]) for x in per_fire_evals["silverado_2020"]["per_station_all"]]

    return {
        "n_stations": len(all_stns),
        "speed_rmse_kmh_median": round(float(np.median(rmses)), 2),
        "speed_rmse_kmh_iqr": [round(float(np.percentile(rmses, 25)), 2), round(float(np.percentile(rmses, 75)), 2)],
        "speed_rmse_kmh_mean": round(float(np.mean(rmses)), 2),
        "us101_46stn_rmse_median": round(float(np.median(us101_rmses)), 2),
        "us101_46stn_rmse_mean": round(float(np.mean(us101_rmses)), 2),
        "silverado_18stn_rmse_median": round(float(np.median(silv_rmses)), 2),
        "silverado_18stn_rmse_mean": round(float(np.mean(silv_rmses)), 2),
        "min_speed_mae_kmh": round(float(np.mean(min_errs)), 2),
        "dir_share_mae_3fire_mean": round(float(np.mean(dir_maes)), 4),
        "norm_flow_spearman_median": round(float(np.median(flw_sp)), 4) if flw_sp else None,
        "n_valid_flow_corr": len(flw_sp),
        "speed_spearman_median": round(float(np.median(spd_sp)), 4) if spd_sp else None,
        "onset_err_fixed_ff_min_median": round(float(np.median(oerr_ff)), 1) if oerr_ff else None,
        "onset_abs_err_fixed_ff_min_median": round(float(np.median(aoerr_ff)), 1) if aoerr_ff else None,
        "n_obs_congested": sum(1 for x in all_stns if x["obs_congested"]),
        "n_sim_congested": sum(1 for x in all_stns if x["sim_congested_fixed_ff"]),
        "n_both_congested": len(oerr_ff),
        "congested_station_cls": cf1,
    }


def _load_optional_traffic_hook(variant: str):
    if variant == "baseline":
        return None
    mod = importlib.import_module("src.traffic_realism")
    fn = getattr(mod, "build_sw2_pems_simulation_inputs", None)
    if fn is None:
        raise RuntimeError(f"src.traffic_realism missing build_sw2_pems_simulation_inputs for variant={variant!r}")
    return fn


def _load_optional_registry_hook(variant: str):
    if variant == "baseline":
        return None
    mod = importlib.import_module("src.biome_registry")
    fn = getattr(mod, "get_sw2_latency_treatment", None)
    if fn is None:
        raise RuntimeError(f"src.biome_registry missing get_sw2_latency_treatment for variant={variant!r}")
    return fn


# ---------------------------------------------------------------------------
# Suite A: 64-Station CA PeMS Out-of-Sample Hindcast + G1 Invariants
# ---------------------------------------------------------------------------

def run_suite_pems(
    variant: str,
    *,
    include_s3_s4: bool = False,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    hook = _load_optional_traffic_hook(variant)
    lofo_all = json.loads((DATA_EXP15 / "lofo_fundamental_diagram.json").read_text(encoding="utf-8"))
    carr_kernel = json.loads((DATA_EXP15 / "carr_2018_departure_kernel.json").read_text(encoding="utf-8"))

    strats = ("S1", "S2", "S3", "S4") if include_s3_s4 else ("S1", "S2")
    per_fire_out: dict[str, Any] = {}
    s1_evals: dict[str, Any] = {}
    s2_evals: dict[str, Any] = {}

    errors_total = 0
    error_reasons: list[str] = []
    total_stations = 0
    total_5min_bins = 0
    total_ctm_steps = 0
    total_veh_sim = 0.0
    max_mass_err = 0.0
    max_bg_mass_err = 0.0
    total_fifo_viol = 0
    total_mono_viol = 0
    s4_gt_s3_reg = 0

    for fid in CA_FIRES:
        lofo_rec = lofo_all["lofo_by_target_fire"][fid]
        routine_bg = json.loads((DATA_EXP15 / fid / "routine_background_flow.json").read_text(encoding="utf-8"))
        zone_mob = json.loads((DATA_EXP15 / fid / "zone_mobilization.json").read_text(encoding="utf-8"))
        bundle = load_exp14_ca_fire_bundle(fid)
        snap = bundle["snap"]
        g = snap.graph
        vpop = bundle["vpop"]
        matched_edges = [int(m["edge_idx"]) for m in bundle["detectors_snapped"]["matched"]]

        cfg_locked = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
        sh_set = set(snap.task.shelters)
        origin_veh = {
            int(v): max(1.0, float(pop) / float(cfg_locked.occupancy))
            for v, pop in vpop.items()
            if float(pop) > 0.0 and int(v) not in sh_set
        }
        origin_fire_s = {
            nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None
        }
        corridors = enumerate_exit_corridors(
            g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors
        )

        # Default baseline A3 inputs
        bg_inflow_map: dict[int, list[float]] = {}
        bg_paths_map: dict[int, list[int]] = {}
        for dr in ("N", "S"):
            d_rec = routine_bg["directions"][dr]
            e_up = int(d_rec["upstream_boundary_edge_idx"])
            bg_inflow_map[e_up] = [float(x) for x in d_rec["ctm_background_inflow_vph_5min"]]
            bg_paths_map[e_up] = [int(e) for e in d_rec["mainline_corridor_edge_indices"]]

        n_steps = max(1, g.H // cfg_locked.dt_s)
        per_origin_w_map: dict[int, np.ndarray] = {}
        for o_str, o_rec in zone_mob["per_origin_node"].items():
            o_int = int(o_str)
            if o_int in origin_veh:
                per_origin_w_map[o_int] = build_origin_departure_weights_from_kernel(
                    n_steps, cfg_locked.dt_s, float(o_rec["t_order_s"]), carr_kernel
                )

        cap_scale = float(lofo_rec["cap_scale_lofo"])
        spd_scale = float(lofo_rec["speed_scale_lofo"])
        ctm_extra_kwargs: dict[str, Any] = {}
        sim_extra_kwargs: dict[str, Any] = {}

        if hook is not None:
            ov = hook(
                fire_id=fid,
                variant=variant,
                bundle=bundle,
                lofo_rec=lofo_rec,
                routine_bg=routine_bg,
                zone_mob=zone_mob,
                cfg=cfg_locked,
            )
            cap_scale = float(ov.get("capacity_scale", cap_scale))
            spd_scale = float(ov.get("free_flow_speed_scale", spd_scale))
            bg_inflow_map = ov.get("background_edge_inflow_vph", bg_inflow_map)
            bg_paths_map = ov.get("background_corridor_paths", bg_paths_map)
            per_origin_w_map = ov.get("per_origin_departure_weights", per_origin_w_map)
            ctm_extra_kwargs = dict(ov.get("ctm_kwargs", {}))
            sim_extra_kwargs = dict(ov.get("sim_kwargs", {}))

        sctm = build_shared_dynamic_ctm_network(
            g,
            origin_veh,
            snap.task.shelters,
            corridors,
            dt_s=cfg_locked.dt_s,
            target_cell_len_m=cfg_locked.target_cell_len_m,
            extra_monitor_edges=matched_edges,
            background_corridor_paths=bg_paths_map,
            **ctm_extra_kwargs,
        )
        eval_edges = sorted(set(_compute_eval_edges(g, sctm, corridors)) | set(matched_edges))
        ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]
        stream = bundle["adapters"]["historical_oracle"].evaluate_stream(g, ticks, edge_ids=eval_edges)

        res_by_s: dict[str, StrategySimulationResult] = {}
        eval_by_s: dict[str, Any] = {}
        for strat in strats:
            res = run_strategy_simulation(
                g,
                vpop,
                snap.task.shelters,
                stream,
                strategy=strat,
                adapter_name=f"historical_oracle_{variant}",
                corridors=corridors,
                shared_ctm=sctm,
                origin_fire_s=origin_fire_s,
                cfg=cfg_locked,
                monitor_edges=matched_edges,
                capacity_scale=cap_scale,
                free_flow_speed_scale=spd_scale,
                per_origin_departure_weights=per_origin_w_map,
                background_edge_inflow_vph=bg_inflow_map,
                background_corridor_paths=bg_paths_map,
                **sim_extra_kwargs,
            )
            res_by_s[strat] = res
            total_ctm_steps += n_steps
            total_veh_sim += float(res.total_injected_vehicles) + float(res.background_injected_vehicles)
            ev_m = float(res.max_mass_conservation_rel_err)
            bg_m = float(res.background_mass_conservation_rel_err)
            max_mass_err = (
                math.inf
                if (not math.isfinite(ev_m) or not math.isfinite(max_mass_err))
                else max(max_mass_err, ev_m)
            )
            max_bg_mass_err = (
                math.inf
                if (not math.isfinite(bg_m) or not math.isfinite(max_bg_mass_err))
                else max(max_bg_mass_err, bg_m)
            )
            total_fifo_viol += int(res.fifo_violations_civ) + int(res.fifo_violations_van)
            total_mono_viol += int(res.monotonicity_violations)

            if (not math.isfinite(ev_m)) or ev_m > 1.0e-12:
                errors_total += 1
                error_reasons.append(f"{fid}/{strat} mass_err={ev_m:.2e}")
            if (not math.isfinite(bg_m)) or bg_m > 1.0e-12:
                errors_total += 1
                error_reasons.append(f"{fid}/{strat} bg_mass_err={bg_m:.2e}")
            if res.fifo_violations_civ > 0 or res.fifo_violations_van > 0:
                errors_total += 1
                error_reasons.append(f"{fid}/{strat} fifo={res.fifo_violations_civ}/{res.fifo_violations_van}")
            if res.monotonicity_violations > 0:
                errors_total += 1
                error_reasons.append(f"{fid}/{strat} mono={res.monotonicity_violations}")

            if strat in ("S1", "S2"):
                ev = evaluate_track1_pems_hindcast_exp15(
                    bundle, res, routine_bg, stage=variant, label=f"{variant}_{strat}"
                )
                ev["congested_station_cls"] = _congested_f1(ev["per_station_all"])
                eval_by_s[strat] = ev
                if strat == "S1":
                    s1_evals[fid] = ev
                else:
                    s2_evals[fid] = ev
                    total_stations += int(ev["n_matched_stations_evaluated"])
                    total_5min_bins += sum(int(x["n_aligned_5min_bins"]) for x in ev["per_station_all"])

        if include_s3_s4:
            if res_by_s["S4"].total_simulated_entrapped_vehicles > res_by_s["S3"].total_simulated_entrapped_vehicles + 1.0e-6:
                s4_gt_s3_reg += 1
                errors_total += 1
                error_reasons.append(
                    f"{fid} S4_ent={res_by_s['S4'].total_simulated_entrapped_vehicles:.2f} > S3_ent={res_by_s['S3'].total_simulated_entrapped_vehicles:.2f}"
                )

        per_fire_out[fid] = {
            "capacity_scale": round(cap_scale, 6),
            "free_flow_speed_scale": round(spd_scale, 6),
            "n_ctm_cells": len(sctm.cells),
            "S1": {k: v for k, v in eval_by_s["S1"].items() if k != "per_station_all"},
            "S2": {k: v for k, v in eval_by_s["S2"].items() if k != "per_station_all"},
            "S2_per_station": eval_by_s["S2"]["per_station_all"],
        }
        if include_s3_s4:
            per_fire_out[fid]["S3_S4_g1"] = {
                "S3_arrival_rate": res_by_s["S3"].arrival_rate,
                "S4_arrival_rate": res_by_s["S4"].arrival_rate,
                "S3_entrapped": res_by_s["S3"].total_simulated_entrapped_vehicles,
                "S4_entrapped": res_by_s["S4"].total_simulated_entrapped_vehicles,
                "S4_le_S3": bool(
                    res_by_s["S4"].total_simulated_entrapped_vehicles
                    <= res_by_s["S3"].total_simulated_entrapped_vehicles + 1.0e-6
                ),
            }

    if total_stations != 64:
        errors_total += 1
        error_reasons.append(f"expected 64 PeMS stations, evaluated {total_stations}")

    pooled_s1 = _pool_pems_evals(s1_evals)
    pooled_s2 = _pool_pems_evals(s2_evals)

    return {
        "variant": variant,
        "wall_s": round(time.perf_counter() - t0, 3),
        "errors_total": errors_total,
        "error_reasons": error_reasons,
        "work_counts": {
            "stations_evaluated": total_stations,
            "total_5min_bins_evaluated": total_5min_bins,
            "total_ctm_steps": total_ctm_steps,
            "total_vehicles_simulated": round(total_veh_sim, 1),
        },
        "g1_invariants": {
            "max_mass_conservation_rel_err": max_mass_err,
            "max_background_mass_conservation_rel_err": max_bg_mass_err,
            "fifo_violations_total": total_fifo_viol,
            "monotonicity_violations_total": total_mono_viol,
            "s4_gt_s3_regressions": s4_gt_s3_reg,
            "pass": bool(
                errors_total == 0
                and math.isfinite(max_mass_err)
                and max_mass_err <= 1.0e-12
                and math.isfinite(max_bg_mass_err)
                and max_bg_mass_err <= 1.0e-12
                and total_fifo_viol == 0
                and total_mono_viol == 0
                and s4_gt_s3_reg == 0
            ),
        },
        "pooled_64_S1": pooled_s1,
        "pooled_64_S2": pooled_s2,
        "per_fire": per_fire_out,
    }


# ---------------------------------------------------------------------------
# Suite B: Uiseong-Andong 2025 KEC Dataset 148 VDS Check
# ---------------------------------------------------------------------------

def run_suite_uiseong(variant: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    errors_total = 0
    error_reasons: list[str] = []

    vds_summary = json.loads((KEC_VDS_DIR / "vds2_summary.json").read_text(encoding="utf-8"))
    with (KEC_VDS_DIR / "vds2_vs_model_RD.csv").open(encoding="utf-8-sig") as f:
        rd_rows = list(csv.DictReader(f))
    with (KEC_OUT_DIR / "kec_daily_sections.csv").open(encoding="utf-8-sig") as f:
        daily_rows = list(csv.DictReader(f))

    r30_v25 = [float(r["V_25"]) for r in daily_rows if r["route"] == "030" and r["group"].startswith(("G1", "G2"))]
    r55_v25 = [float(r["V_25"]) for r in daily_rows if r["route"] == "055" and r["group"].startswith(("G3",))]
    mean_r30 = float(np.mean(r30_v25)) if r30_v25 else 0.0
    mean_r55 = float(np.mean(r55_v25)) if r55_v25 else 0.0
    obs_r55_share = round(mean_r55 / max(1.0, mean_r30 + mean_r55), 4)
    rd_leads = [float(r["bound_issue_minus_median_onset_min"]) for r in rd_rows if r.get("bound_issue_minus_median_onset_min")]

    base = load_uiseong_fire_bundle()
    snap = base["snap"]
    g = snap.graph
    vpop = base["vpop"]
    cfg_locked = make_exp13_locked_router_config(t_mob_s=base["t_mob_s"], occupancy=base["occupancy"])

    r30_edges = [
        e
        for e in range(g.n_edges)
        if g.edge_classes
        and g.edge_classes[e] in ("motorway", "motorway_link")
        and g.edge_names
        and g.edge_names[e]
        and any(k in str(g.edge_names[e]) for k in ("서산영덕", "당진영덕", "청주영덕", "상주영덕", "Seosan"))
    ]
    r55_edges = [
        e
        for e in range(g.n_edges)
        if g.edge_classes
        and g.edge_classes[e] in ("motorway", "motorway_link")
        and g.edge_names
        and g.edge_names[e]
        and any(k in str(g.edge_names[e]) for k in ("중앙고속", "중앙선", "Jungang"))
    ]
    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): max(1.0, float(p) / cfg_locked.occupancy)
        for v, p in vpop.items()
        if float(p) > 0 and int(v) not in sh_set
    }
    origin_fire_s = {nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None}
    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors
    )
    sctm = build_shared_dynamic_ctm_network(
        g,
        origin_veh,
        snap.task.shelters,
        corridors,
        dt_s=cfg_locked.dt_s,
        target_cell_len_m=cfg_locked.target_cell_len_m,
        extra_monitor_edges=sorted(set(r30_edges) | set(r55_edges)),
    )
    mon_all = sorted(e for e in (set(r30_edges) | set(r55_edges)) if e in sctm.edge_to_cell)
    eval_edges = sorted(set(_compute_eval_edges(g, sctm, corridors)) | set(mon_all))
    ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]
    stream = base["oracle_adapter"].evaluate_stream(g, ticks, edge_ids=eval_edges)

    by_strat: dict[str, Any] = {}
    max_mass_err = 0.0
    total_fifo = 0
    total_mono = 0
    s_objs: dict[str, StrategySimulationResult] = {}
    for strat in ("S1", "S2", "S3", "S4"):
        res = run_strategy_simulation(
            g,
            vpop,
            snap.task.shelters,
            stream,
            strategy=strat,
            adapter_name=f"uiseong_oracle_{variant}",
            corridors=corridors,
            shared_ctm=sctm,
            origin_fire_s=origin_fire_s,
            cfg=cfg_locked,
            monitor_edges=mon_all,
        )
        s_objs[strat] = res
        ui_m = float(res.max_mass_conservation_rel_err)
        max_mass_err = (
            math.inf
            if (not math.isfinite(ui_m) or not math.isfinite(max_mass_err))
            else max(max_mass_err, ui_m)
        )
        total_fifo += int(res.fifo_violations_civ) + int(res.fifo_violations_van)
        total_mono += int(res.monotonicity_violations)
        c1_share = round(
            sum(v for k, v in res.corridor_flow_shares.items() if "중앙고속" in k or "Jungang" in k), 4
        )
        by_strat[strat] = {
            "arrival_rate": res.arrival_rate,
            "entrapped_veh": res.total_simulated_entrapped_vehicles,
            "exit_corridor_jungang_share": c1_share,
            "abs_err_vs_kec_mar25_jungang": round(abs(c1_share - obs_r55_share), 4),
            "mass_err": ui_m,
        }

    if (not math.isfinite(max_mass_err)) or max_mass_err > 1.0e-12 or total_fifo > 0 or total_mono > 0:
        errors_total += 1
        error_reasons.append(f"G1 fail mass={max_mass_err:.2e} fifo={total_fifo} mono={total_mono}")
    if s_objs["S4"].total_simulated_entrapped_vehicles > s_objs["S3"].total_simulated_entrapped_vehicles + 1.0e-6:
        errors_total += 1
        error_reasons.append("Uiseong S4_ent > S3_ent")

    return {
        "variant": variant,
        "wall_s": round(time.perf_counter() - t0, 3),
        "errors_total": errors_total,
        "error_reasons": error_reasons,
        "work_counts": {
            "uiseong_edges": g.n_edges,
            "ctm_cells": len(sctm.cells),
            "monitored_expressway_edges": len(mon_all),
            "kec_conzones_with_data": int(vds_summary["conzones_with_data"]),
        },
        "kec_empirical": {
            "covered_sections_with_run": vds_summary["covered_by_an_official_closure_section"],
            "controls_with_run": vds_summary["not_covered_(controls)"],
            "observed_mar25_jungang_route55_share": obs_r55_share,
            "rd1_to_rd8_early_count": sum(1 for x in rd_leads if x <= 0),
            "rd1_to_rd8_total": len(rd_leads),
            "rd1_to_rd8_median_lead_min": round(float(np.median(rd_leads)), 1),
        },
        "by_strategy": by_strat,
        "g1_pass": errors_total == 0,
    }


# ---------------------------------------------------------------------------
# Suite C: Contention-Free 1-Core Alternating N=7 Latency & Peak Memory Audit
# ---------------------------------------------------------------------------

def _run_coupled_tick(
    router: AdaptiveDualMapRouter,
    bundle: Any,
    origins: Sequence[int],
    hz0: Mapping[int, Any],
    t_eval: float,
    extra_lb_kwargs: Mapping[str, Any] | None = None,
) -> tuple[float, int, int]:
    t0 = time.perf_counter()
    rep = router.compute_routing_update(t_eval, hz0)
    lb = solve_exp18_dual_map_leave_by(
        bundle, origins, hazard_states=hz0, t_eval_s=t_eval, **(extra_lb_kwargs or {})
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    n_routed = len(rep["cohort_routes"])
    n_feas_lb = sum(1 for v in lb.origin_leave_by.values() if v >= 0)
    return elapsed_ms, n_routed, n_feas_lb


def run_suite_latency(
    variant: str,
    *,
    n_repeats: int = 7,
    profile_limiter: bool = True,
) -> dict[str, Any]:
    t0_all = time.perf_counter()
    load_avg = os.getloadavg()
    cpu_count = os.cpu_count() or 1
    reg_hook = _load_optional_registry_hook(variant)

    per_fire: dict[str, Any] = {}
    base_meds: list[float] = []
    treat_meds: list[float] = []
    base_mems: list[float] = []
    treat_mems: list[float] = []
    errors_total = 0
    error_reasons: list[str] = []
    total_ticks_executed = 0
    total_origins_solved = 0
    profile_hotspots: dict[str, list[dict[str, Any]]] = {}
    # Differentiated non-US/KR biome runtime compilation & hot-loop stress cases (CA & AU)
    diff_cases_cfg: dict[str, tuple[str, str]] = {
        "camp_fire_2018": ("jasper_2024", "CA_BOREAL_HIGHWAY"),
        "eaton_2025": ("black_summer_2019", "AU_EUCALYPTUS_BLACKOUT"),
    }
    diff_per_case: dict[str, Any] = {}
    diff_base_meds: list[float] = []
    diff_treat_meds: list[float] = []
    diff_base_mems: list[float] = []
    diff_treat_mems: list[float] = []

    for fid in ALL_SEVEN_FIRES:
        b = load_exp13_fire_bundle(fid)
        snap = b["snap"]
        g = snap.graph
        sh_list = sorted(set(snap.task.shelters))
        sh_set = set(sh_list)
        occ = float(b["occupancy"])
        origin_veh = {int(o): max(1.0, float(p) / occ) for o, p in b["vpop"].items() if p > 0 and o not in sh_set}
        origins = sorted(origin_veh.keys())
        cfg = make_exp13_locked_router_config(t_mob_s=int(b["t_mob_s"]), occupancy=occ)
        corridors = enumerate_exit_corridors(g, origins, sh_list, max_corridors=cfg.max_corridors)
        bundles = build_exp18_ablation_arms(
            g, origin_veh, sh_list, depots=[snap.task.depot], corridors=corridors, include_arm_a=False
        )
        bun_base = bundles["C4_AMR_Graph"]
        hz0 = b["adapters"]["historical_oracle"].evaluate_stream(g, [0.0])[0.0]

        # Exact reference free-flow leave-by for G1 unsafe-overestimate check
        lb_ref, _, _ = solve_exact_full_leave_by(g, sh_list)

        router_a = AdaptiveDualMapRouter(
            bun_base, origin_veh, strategy="S4", detail_corridors=corridors, cfg=cfg
        )
        bun_treat = bun_base
        lb_treat_kw: dict[str, Any] = {}
        if reg_hook is not None:
            t_spec = reg_hook(
                fire_id=fid,
                variant=variant,
                bundle=bun_base,
                origin_veh=origin_veh,
                corridors=corridors,
                cfg=cfg,
            )
            router_b = t_spec["router"]
            bun_treat = t_spec.get("bundle", bun_base)
            lb_treat_kw = dict(t_spec.get("leave_by_kwargs", {}))
            treat_profile_id = t_spec.get("biome_id")
        else:
            router_b = AdaptiveDualMapRouter(
                bun_base, origin_veh, strategy="S4", detail_corridors=corridors, cfg=cfg
            )
            treat_profile_id = None

        # Warm-up both sides identically (Q2 & Q5)
        _run_coupled_tick(router_a, bun_base, origins, hz0, 0.0)
        _run_coupled_tick(router_b, bun_treat, origins, hz0, 0.0, lb_treat_kw)

        # Alternating A/B/A/B wall-clock timing (N=7 paired trials, no tracemalloc/profiler!)
        times_a: list[float] = []
        times_b: list[float] = []
        work_a = (0, 0)
        work_b = (0, 0)
        for r in range(n_repeats):
            t_ev = 1800.0 + r * 300.0
            if r % 2 == 0:
                ta, ra, fa = _run_coupled_tick(router_a, bun_base, origins, hz0, t_ev)
                tb, rb, fb = _run_coupled_tick(router_b, bun_treat, origins, hz0, t_ev, lb_treat_kw)
            else:
                tb, rb, fb = _run_coupled_tick(router_b, bun_treat, origins, hz0, t_ev, lb_treat_kw)
                ta, ra, fa = _run_coupled_tick(router_a, bun_base, origins, hz0, t_ev)
            times_a.append(ta)
            times_b.append(tb)
            work_a = (ra, fa)
            work_b = (rb, fb)
            total_ticks_executed += 2
            total_origins_solved += len(origins) * 2
            if ra == 0 or rb == 0:
                errors_total += 1
                error_reasons.append(f"{fid} empty routes ra={ra} rb={rb}")

        # G1 safety check: zero unsafe leave-by overestimates on treatment
        lb_chk = solve_exp18_dual_map_leave_by(bun_treat, origins, **lb_treat_kw)
        n_unsafe = sum(1 for o in origins if lb_chk.origin_leave_by[o] > lb_ref[o])
        if n_unsafe > 0:
            errors_total += 1
            error_reasons.append(f"{fid} unsafe leave-by overestimates={n_unsafe}")

        # Separate alternating N=7 tracemalloc peak-memory audit (outside wall-clock timing!)
        peaks_a: list[int] = []
        peaks_b: list[int] = []
        for r in range(n_repeats):
            t_ev = 1800.0 + r * 300.0
            order = ("A", "B") if (r % 2 == 0) else ("B", "A")
            for side in order:
                gc.collect()
                tracemalloc.start()
                if side == "A":
                    _run_coupled_tick(router_a, bun_base, origins, hz0, t_ev)
                    _, pk = tracemalloc.get_traced_memory()
                    tracemalloc.stop()
                    peaks_a.append(int(pk))
                else:
                    _run_coupled_tick(router_b, bun_treat, origins, hz0, t_ev, lb_treat_kw)
                    _, pk = tracemalloc.get_traced_memory()
                    tracemalloc.stop()
                    peaks_b.append(int(pk))

        med_a = float(np.median(times_a))
        med_b = float(np.median(times_b))
        delta_lat_pct = 100.0 * (med_b - med_a) / max(1.0e-6, med_a)
        mem_a = float(np.median(peaks_a))
        mem_b = float(np.median(peaks_b))
        delta_mem_pct = 100.0 * (mem_b - mem_a) / max(1.0, mem_a)

        base_meds.append(med_a)
        treat_meds.append(med_b)
        base_mems.append(mem_a)
        treat_mems.append(mem_b)

        # Un-reported cProfile pass on heaviest (eaton) and median (uiseong) fires for Q1 limiter
        if profile_limiter and fid in ("eaton_2025", "uiseong_yeongdeok_2025"):
            pr = cProfile.Profile()
            pr.enable()
            for r_p in range(3):
                _run_coupled_tick(router_b, bun_treat, origins, hz0, 1800.0 + r_p * 300.0, lb_treat_kw)
            pr.disable()
            st_buf = io.StringIO()
            ps = pstats.Stats(pr, stream=st_buf).sort_stats("tottime")
            top_rows: list[dict[str, Any]] = []
            for fn_key, stat_tuple in sorted(ps.stats.items(), key=lambda kv: kv[1][2], reverse=True)[:5]:
                filename, lineno, funcname = fn_key
                cc, nc, tt, ct, _ = stat_tuple
                top_rows.append({
                    "func": f"{Path(filename).name}:{lineno}:{funcname}",
                    "calls": int(nc),
                    "tottime_ms": round(tt * 1000.0, 3),
                    "cumtime_ms": round(ct * 1000.0, 3),
                })
            profile_hotspots[fid] = top_rows

        per_fire[fid] = {
            "biome_id": treat_profile_id,
            "n_edges": g.n_edges,
            "n_origins": len(origins),
            "baseline_ms_median": round(med_a, 3),
            "baseline_ms_range": [round(min(times_a), 3), round(max(times_a), 3)],
            "treatment_ms_median": round(med_b, 3),
            "treatment_ms_range": [round(min(times_b), 3), round(max(times_b), 3)],
            "latency_delta_pct": round(delta_lat_pct, 3),
            "baseline_peak_mem_kb_median": round(mem_a / 1024.0, 2),
            "treatment_peak_mem_kb_median": round(mem_b / 1024.0, 2),
            "peak_mem_delta_pct": round(delta_mem_pct, 3),
            "work_cohorts_a_b": [work_a[0], work_b[0]],
            "work_feasible_origins_a_b": [work_a[1], work_b[1]],
            "unsafe_leave_by_overestimates": n_unsafe,
        }

        # Real biome-differentiated runtime path benchmark (non-default arm_cfg & portal margin)
        if reg_hook is not None and fid in diff_cases_cfg:
            diff_fid, expected_bid = diff_cases_cfg[fid]
            # Construct a fresh baseline router paired 1-to-1 with router_d (identical warmup & state)
            router_a_diff = AdaptiveDualMapRouter(
                bun_base, origin_veh, strategy="S4", detail_corridors=corridors, cfg=cfg
            )
            t_diff = reg_hook(
                fire_id=diff_fid,
                variant=variant,
                bundle=bun_base,
                origin_veh=origin_veh,
                corridors=corridors,
                cfg=cfg,
            )
            router_d = t_diff["router"]
            bun_d = t_diff["bundle"]
            lb_d_kw = dict(t_diff.get("leave_by_kwargs", {}))
            if bun_d is not router_d.bundle:
                errors_total += 1
                error_reasons.append(f"diff/{diff_fid} returned stale bundle != router.bundle")
            n_sc_tot = len(bun_base.skel.shortcuts)
            n_coll_base = sum(1 for v in bun_base.shortcut_is_collector_grade.values() if v)
            n_coll_diff = sum(1 for v in bun_d.shortcut_is_collector_grade.values() if v)
            arm_diff = bun_d.arm_cfg != bun_base.arm_cfg
            margin_s = int(lb_d_kw.get("conservative_portal_margin_s", 0))
            param_diffs_active = bool(arm_diff or margin_s > 0)
            if not param_diffs_active:
                errors_total += 1
                error_reasons.append(f"diff/{diff_fid} had zero active runtime parameter differences")

            _run_coupled_tick(router_a_diff, bun_base, origins, hz0, 0.0)
            _run_coupled_tick(router_d, bun_d, origins, hz0, 0.0, lb_d_kw)

            d_times_a: list[float] = []
            d_times_b: list[float] = []
            d_work_a = (0, 0)
            d_work_b = (0, 0)
            for r in range(n_repeats):
                t_ev = 1800.0 + r * 300.0
                if r % 2 == 0:
                    ta, ra, fa = _run_coupled_tick(router_a_diff, bun_base, origins, hz0, t_ev)
                    tb, rb, fb = _run_coupled_tick(router_d, bun_d, origins, hz0, t_ev, lb_d_kw)
                else:
                    tb, rb, fb = _run_coupled_tick(router_d, bun_d, origins, hz0, t_ev, lb_d_kw)
                    ta, ra, fa = _run_coupled_tick(router_a_diff, bun_base, origins, hz0, t_ev)
                d_times_a.append(ta)
                d_times_b.append(tb)
                d_work_a = (ra, fa)
                d_work_b = (rb, fb)
                total_ticks_executed += 2
                total_origins_solved += len(origins) * 2
                if ra == 0 or rb == 0:
                    errors_total += 1
                    error_reasons.append(f"diff/{diff_fid} empty routes ra={ra} rb={rb}")

            lb_d_chk = solve_exp18_dual_map_leave_by(bun_d, origins, **lb_d_kw)
            n_unsafe_d = sum(1 for o in origins if lb_d_chk.origin_leave_by[o] > lb_ref[o])
            if n_unsafe_d > 0:
                errors_total += 1
                error_reasons.append(f"diff/{diff_fid} unsafe leave-by overestimates={n_unsafe_d}")

            d_peaks_a: list[int] = []
            d_peaks_b: list[int] = []
            for r in range(n_repeats):
                t_ev = 1800.0 + r * 300.0
                order = ("A", "B") if (r % 2 == 0) else ("B", "A")
                for side in order:
                    gc.collect()
                    tracemalloc.start()
                    if side == "A":
                        _run_coupled_tick(router_a_diff, bun_base, origins, hz0, t_ev)
                        _, pk = tracemalloc.get_traced_memory()
                        tracemalloc.stop()
                        d_peaks_a.append(int(pk))
                    else:
                        _run_coupled_tick(router_d, bun_d, origins, hz0, t_ev, lb_d_kw)
                        _, pk = tracemalloc.get_traced_memory()
                        tracemalloc.stop()
                        d_peaks_b.append(int(pk))

            d_med_a = float(np.median(d_times_a))
            d_med_b = float(np.median(d_times_b))
            d_lat_pct = 100.0 * (d_med_b - d_med_a) / max(1.0e-6, d_med_a)
            d_mem_a = float(np.median(d_peaks_a))
            d_mem_b = float(np.median(d_peaks_b))
            d_mem_pct = 100.0 * (d_mem_b - d_mem_a) / max(1.0, d_mem_a)
            diff_base_meds.append(d_med_a)
            diff_treat_meds.append(d_med_b)
            diff_base_mems.append(d_mem_a)
            diff_treat_mems.append(d_mem_b)
            diff_per_case[f"{fid}__{expected_bid}"] = {
                "graph_fire_id": fid,
                "biome_fire_id": diff_fid,
                "biome_id": t_diff.get("biome_id"),
                "bundle_matches_router": bool(bun_d is router_d.bundle),
                "param_diffs_active": param_diffs_active,
                "arm_cfg_changed": arm_diff,
                "collector_shortcuts_base_vs_treat": [n_coll_base, n_coll_diff, n_sc_tot],
                "conservative_portal_margin_s": margin_s,
                "baseline_ms_median": round(d_med_a, 3),
                "baseline_ms_range": [round(min(d_times_a), 3), round(max(d_times_a), 3)],
                "treatment_ms_median": round(d_med_b, 3),
                "treatment_ms_range": [round(min(d_times_b), 3), round(max(d_times_b), 3)],
                "latency_delta_pct": round(d_lat_pct, 3),
                "baseline_peak_mem_kb_median": round(d_mem_a / 1024.0, 2),
                "treatment_peak_mem_kb_median": round(d_mem_b / 1024.0, 2),
                "peak_mem_delta_pct": round(d_mem_pct, 3),
                "work_cohorts_a_b": [d_work_a[0], d_work_b[0]],
                "work_feasible_origins_a_b": [d_work_a[1], d_work_b[1]],
                "unsafe_leave_by_overestimates": n_unsafe_d,
            }

    pool_base_med = float(np.median(base_meds))
    pool_treat_med = float(np.median(treat_meds))
    pool_base_max = float(max(base_meds))
    pool_treat_max = float(max(treat_meds))
    pool_lat_med_delta_pct = 100.0 * (pool_treat_med - pool_base_med) / max(1.0e-6, pool_base_med)
    pool_lat_max_delta_pct = 100.0 * (pool_treat_max - pool_base_max) / max(1.0e-6, pool_base_max)
    pool_mem_med_delta_pct = 100.0 * (float(np.median(treat_mems)) - float(np.median(base_mems))) / max(
        1.0, float(np.median(base_mems))
    )
    pool_mem_sum_delta_pct = 100.0 * (sum(treat_mems) - sum(base_mems)) / max(1.0, sum(base_mems))

    # Determine human-readable limiter string from cProfile
    limiter_summary = "not_profiled"
    if "eaton_2025" in profile_hotspots and profile_hotspots["eaton_2025"]:
        h0 = profile_hotspots["eaton_2025"][0]
        h1 = profile_hotspots["eaton_2025"][1] if len(profile_hotspots["eaton_2025"]) > 1 else None
        limiter_summary = f"1-core Python/NumPy Dijkstra & leave-by ({h0['func']} {h0['tottime_ms']} ms"
        if h1:
            limiter_summary += f"; {h1['func']} {h1['tottime_ms']} ms"
        limiter_summary += ")"

    diff_summary: dict[str, Any] | None = None
    if diff_per_case:
        d_pool_base_med = float(np.median(diff_base_meds))
        d_pool_treat_med = float(np.median(diff_treat_meds))
        d_pool_base_max = float(max(diff_base_meds))
        d_pool_treat_max = float(max(diff_treat_meds))
        d_lat_med_pct = 100.0 * (d_pool_treat_med - d_pool_base_med) / max(1.0e-6, d_pool_base_med)
        d_lat_max_pct = 100.0 * (d_pool_treat_max - d_pool_base_max) / max(1.0e-6, d_pool_base_max)
        d_mem_med_pct = 100.0 * (float(np.median(diff_treat_mems)) - float(np.median(diff_base_mems))) / max(
            1.0, float(np.median(diff_base_mems))
        )
        d_mem_sum_pct = 100.0 * (sum(diff_treat_mems) - sum(diff_base_mems)) / max(1.0, sum(diff_base_mems))
        diff_summary = {
            "pooled_differentiated": {
                "baseline_median_ms": round(d_pool_base_med, 3),
                "treatment_median_ms": round(d_pool_treat_med, 3),
                "median_latency_delta_pct": round(d_lat_med_pct, 3),
                "baseline_max_ms": round(d_pool_base_max, 3),
                "treatment_max_ms": round(d_pool_treat_max, 3),
                "max_latency_delta_pct": round(d_lat_max_pct, 3),
                "baseline_peak_mem_kb_median": round(float(np.median(diff_base_mems)) / 1024.0, 2),
                "treatment_peak_mem_kb_median": round(float(np.median(diff_treat_mems)) / 1024.0, 2),
                "median_peak_mem_delta_pct": round(d_mem_med_pct, 3),
                "pooled_peak_mem_delta_pct": round(d_mem_sum_pct, 3),
                "all_param_diffs_active": all(v["param_diffs_active"] for v in diff_per_case.values()),
                "overhead_under_2pct_pass": bool(
                    d_lat_med_pct <= 2.0
                    and d_lat_max_pct <= 2.0
                    and d_mem_med_pct <= 2.0
                    and d_mem_sum_pct <= 2.0
                ),
            },
            "per_case": diff_per_case,
        }

    return {
        "variant": variant,
        "n_repeats_alternating": n_repeats,
        "wall_s": round(time.perf_counter() - t0_all, 3),
        "system_context": {
            "loadavg_1_5_15": [round(x, 2) for x in load_avg],
            "cpu_count": cpu_count,
            "omp_num_threads": os.environ.get("OMP_NUM_THREADS"),
        },
        "errors_total": errors_total,
        "error_reasons": error_reasons,
        "work_counts": {
            "fires_benchmarked": len(ALL_SEVEN_FIRES),
            "differentiated_biome_cases": len(diff_per_case),
            "coupled_ticks_timed": total_ticks_executed,
            "origin_leave_by_solves": total_origins_solved,
        },
        "pooled_7fire": {
            "baseline_median_ms": round(pool_base_med, 3),
            "treatment_median_ms": round(pool_treat_med, 3),
            "median_latency_delta_pct": round(pool_lat_med_delta_pct, 3),
            "baseline_max_ms": round(pool_base_max, 3),
            "treatment_max_ms": round(pool_treat_max, 3),
            "max_latency_delta_pct": round(pool_lat_max_delta_pct, 3),
            "baseline_peak_mem_kb_median": round(float(np.median(base_mems)) / 1024.0, 2),
            "treatment_peak_mem_kb_median": round(float(np.median(treat_mems)) / 1024.0, 2),
            "median_peak_mem_delta_pct": round(pool_mem_med_delta_pct, 3),
            "pooled_peak_mem_delta_pct": round(pool_mem_sum_delta_pct, 3),
            "overhead_under_2pct_pass": bool(
                pool_lat_med_delta_pct <= 2.0
                and pool_lat_max_delta_pct <= 2.0
                and pool_mem_med_delta_pct <= 2.0
                and pool_mem_sum_delta_pct <= 2.0
            ),
        },
        "differentiated_biomes": diff_summary,
        "profile_limiter": limiter_summary,
        "profile_top5_by_fire": profile_hotspots,
        "per_fire": per_fire,
    }


def _print_summary(report: Mapping[str, Any]) -> None:
    print(f"\n=== SW2 Frozen Harness Report | variant={report['variant']} ===", flush=True)
    if "pems" in report:
        pm = report["pems"]
        s2 = pm["pooled_64_S2"]
        s1 = pm["pooled_64_S1"]
        print(
            f"[PeMS 64-stn] errors={pm['errors_total']} | work={pm['work_counts']} | "
            f"G1={pm['g1_invariants']['pass']} (mass={pm['g1_invariants']['max_mass_conservation_rel_err']:.2e}, "
            f"bg={pm['g1_invariants']['max_background_mass_conservation_rel_err']:.2e})",
            flush=True,
        )
        print(
            f"  S2 Pooled: RMSE med={s2['speed_rmse_kmh_median']} (mean={s2['speed_rmse_kmh_mean']}) | "
            f"US-101={s2['us101_46stn_rmse_median']}/{s2['us101_46stn_rmse_mean']} | "
            f"Silverado I-5={s2['silverado_18stn_rmse_median']}/{s2['silverado_18stn_rmse_mean']} | "
            f"dirMAE={s2['dir_share_mae_3fire_mean']} | flwSp={s2['norm_flow_spearman_median']} ({s2['n_valid_flow_corr']}/64) | "
            f"onsetFF={s2['onset_err_fixed_ff_min_median']} (abs={s2['onset_abs_err_fixed_ff_min_median']}, det={s2['n_both_congested']}/{s2['n_obs_congested']}) | "
            f"congF1={s2['congested_station_cls']['f1']}",
            flush=True,
        )
        print(
            f"  S1 Pooled: RMSE med={s1['speed_rmse_kmh_median']} (mean={s1['speed_rmse_kmh_mean']}) | "
            f"Silverado I-5={s1['silverado_18stn_rmse_median']}/{s1['silverado_18stn_rmse_mean']} | "
            f"dirMAE={s1['dir_share_mae_3fire_mean']} | flwSp={s1['norm_flow_spearman_median']} | congF1={s1['congested_station_cls']['f1']}",
            flush=True,
        )
        for fid in CA_FIRES:
            f2 = pm["per_fire"][fid]["S2"]
            print(
                f"    {fid:14s} S2: RMSE med={f2['speed_rmse_kmh_median']:5.2f} mean={f2['speed_rmse_kmh_mean']:5.2f} | "
                f"dirMAE={f2['corridor_direction_flow_shares']['direction_flow_share_mae']:.4f} | "
                f"flwSp={str(f2['norm_flow_spearman_median']):>7s} | "
                f"onset={str(f2['onset_err_fixed_ff_min_median']):>6s} ({f2['n_both_congested_fixed_ff']}/{f2['n_obs_congested_stations']}) | "
                f"F1={f2['congested_station_cls']['f1']:.4f}",
                flush=True,
            )
    if "uiseong" in report:
        ui = report["uiseong"]
        print(
            f"[Uiseong KEC VDS] errors={ui['errors_total']} | G1={ui['g1_pass']} | "
            f"KEC obs Jungang={ui['kec_empirical']['observed_mar25_jungang_route55_share']} | "
            f"RD1-8 early={ui['kec_empirical']['rd1_to_rd8_early_count']}/{ui['kec_empirical']['rd1_to_rd8_total']} "
            f"(med {ui['kec_empirical']['rd1_to_rd8_median_lead_min']}m) | "
            f"S2 Jungang={ui['by_strategy']['S2']['exit_corridor_jungang_share']} (err={ui['by_strategy']['S2']['abs_err_vs_kec_mar25_jungang']})",
            flush=True,
        )
    if "latency" in report:
        lt = report["latency"]
        p7 = lt["pooled_7fire"]
        print(
            f"[Latency 7-Fire 1-Core N={lt['n_repeats_alternating']}] errors={lt['errors_total']} | "
            f"work={lt['work_counts']} | load={lt['system_context']['loadavg_1_5_15']}",
            flush=True,
        )
        print(
            f"  Pooled: med {p7['baseline_median_ms']:.3f} -> {p7['treatment_median_ms']:.3f} ms ({p7['median_latency_delta_pct']:+.2f}%) | "
            f"max {p7['baseline_max_ms']:.3f} -> {p7['treatment_max_ms']:.3f} ms ({p7['max_latency_delta_pct']:+.2f}%) | "
            f"peakMem med {p7['baseline_peak_mem_kb_median']:.1f} -> {p7['treatment_peak_mem_kb_median']:.1f} KB ({p7['median_peak_mem_delta_pct']:+.2f}%, sum {p7['pooled_peak_mem_delta_pct']:+.2f}%) | "
            f"<=2% PASS={p7['overhead_under_2pct_pass']}",
            flush=True,
        )
        if lt.get("differentiated_biomes"):
            pd = lt["differentiated_biomes"]["pooled_differentiated"]
            print(
                f"  Diff Biomes (CA/AU): med {pd['baseline_median_ms']:.3f} -> {pd['treatment_median_ms']:.3f} ms ({pd['median_latency_delta_pct']:+.2f}%) | "
                f"max {pd['baseline_max_ms']:.3f} -> {pd['treatment_max_ms']:.3f} ms ({pd['max_latency_delta_pct']:+.2f}%) | "
                f"peakMem {pd['baseline_peak_mem_kb_median']:.1f} -> {pd['treatment_peak_mem_kb_median']:.1f} KB ({pd['median_peak_mem_delta_pct']:+.2f}%, sum {pd['pooled_peak_mem_delta_pct']:+.2f}%) | "
                f"diffs_active={pd['all_param_diffs_active']} <=2% PASS={pd['overhead_under_2pct_pass']}",
                flush=True,
            )
        print(f"  Limiter: {lt['profile_limiter']}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Frozen SW2 traffic realism and biome registry benchmark harness.")
    parser.add_argument("--suite", choices=("pems", "uiseong", "latency", "all"), default="all")
    parser.add_argument("--variant", default="baseline")
    parser.add_argument("--n-repeats", type=int, default=7)
    parser.add_argument("--include-s3-s4", action="store_true")
    parser.add_argument("--no-profile", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    out: dict[str, Any] = {
        "schema_version": "sw2.benchmark_harness.v1",
        "variant": args.variant,
        "suite": args.suite,
    }
    if args.suite in ("pems", "all"):
        out["pems"] = run_suite_pems(args.variant, include_s3_s4=args.include_s3_s4)
    if args.suite in ("uiseong", "all"):
        out["uiseong"] = run_suite_uiseong(args.variant)
    if args.suite in ("latency", "all"):
        out["latency"] = run_suite_latency(
            args.variant, n_repeats=args.n_repeats, profile_limiter=not args.no_profile
        )

    _print_summary(out)
    if args.out is not None:
        _atomic_write_json(args.out, out)


if __name__ == "__main__":
    main()
