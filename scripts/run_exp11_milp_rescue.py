#!/usr/bin/env python3
"""Experiment 11 Part B — Exact HiGHS Time-Dependent MILP Assisted-Rescue Benchmark (6 Fires x 2 Adapters).

Benchmarks the legacy non-monotone greedy dispatcher (`solve_deadline_aware_rescue`) against
the new exact HiGHS space-time MILP coupled to strictly FIFO `d_td_van` + `g_van`
(`solve_milp_deadline_rescue`) across all 6 CA & KR historical wildfires x 2 adapters
(12 pairs total) on a single CPU core (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`):

  1. Camp Fire 2018 (CA, Oracle + PASS4 M03)
  2. Palisades 2025 (CA, Oracle + PASS4 VIIRS)
  3. Eaton 2025 (CA, Oracle + PASS4 M03)
  4. Uiseong-Andong & Yeongdeok 2025 (KR, Oracle + PASS4 M03)
  5. Uljin-Samcheok 2022 (KR, Oracle + PASS4 VIIRS)
  6. Gangneung 2023 (KR, Oracle + PASS4 VIIRS)

Hard Gates verified automatically:
  (G1) 0 van entrapments, 0 FIFO violations, 100% independent edge-by-edge dynamic trip
       certification on `(g_van, d_td_van)` across all 24 `(S3, S4)` runs.
  (G2) Strict monotonicity on 12/12 pairs (`MILP S4 >= MILP S3` residents rescued) AND
       `MILP >= Greedy` residents rescued on every single fire x adapter pair (both S3 and S4).
  (G3) 1-core MILP wall time documented per fire x adapter (target <= 10.0 s on 1 CPU core).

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
import json
import pickle
import sys
import time
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp10_multifire import (  # noqa: E402
    MODEL_OUTPUT_DISCLAIMER,
    make_frozen_router_config,
)
from scripts.run_exp11_lag_diagnostic import (  # noqa: E402
    DEFAULT_CACHE_DIR,
    _compute_eval_edges,
    _load_or_eval_base_stream,
    load_any_fire_bundle,
)
from src.dynamic_router import (  # noqa: E402
    AssistedRescueResult,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
    solve_milp_deadline_rescue,
)
from src.exp9_common import save_json, utc_now_iso  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.fleet_milp import verify_td_trips_valid  # noqa: E402
from src.hazard_interface import count_monotonicity_violations  # noqa: E402

ALL_SIX_FIRES: tuple[str, ...] = (
    "camp_fire_2018",
    "palisades_2025",
    "eaton_2025",
    "uiseong_yeongdeok_2025",
    "uljin_samcheok_2022",
    "gangneung_2023",
)

RESULTS_EXP11 = ROOT / "results_exp11"


def _rescue_to_dict(r: AssistedRescueResult) -> dict[str, Any]:
    out: dict[str, Any] = {
        "residents_transported": int(r.residents_transported),
        "total_demand_residents": int(r.total_demand_residents),
        "trips_completed": int(r.trips_completed),
        "vulnerable_origins_served": int(r.vulnerable_origins_served),
        "total_origins_with_demand": int(r.total_origins_with_demand),
        "elderly_65_plus_covered": float(r.elderly_65_plus_covered),
        "disability_pop_covered": float(r.disability_pop_covered),
        "zero_veh_hh_covered": float(r.zero_veh_hh_covered),
        "mean_rescue_margin_s": float(r.mean_rescue_margin_s),
        "min_rescue_margin_s": r.min_rescue_margin_s,
        "van_entrapments": int(r.van_entrapments),
        "fleet_wall_s": float(r.fleet_wall_s),
    }
    if r.milp_meta:
        out["milp_meta"] = dict(r.milp_meta)
    return out


def run_fire_milp_benchmark(
    fire_id: str,
    *,
    cache_dir: Path | None = DEFAULT_CACHE_DIR,
    lag_safety_buffer_s: float = 0.0,
) -> dict[str, Any]:
    t0_fire = time.perf_counter()
    bundle = load_any_fire_bundle(fire_id)
    snap = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]
    cfg = make_frozen_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    if lag_safety_buffer_s > 0.0:
        cfg.lag_safety_buffer_s = float(lag_safety_buffer_s)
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
    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg.max_corridors
    )
    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )
    eval_edges = _compute_eval_edges(g, sctm, corridors)
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]

    adapters = [
        ("historical_oracle", bundle["oracle_adapter"]),
        (bundle["pass4_adapter_key"], bundle["pass4_adapter"]),
    ]

    print(
        f"\n================ [Exp 11 Part B MILP Rescue: {fire_id}] "
        f"(N={g.n_nodes}, E={g.n_edges}, V={len(snap.task.villages)}, S={len(snap.task.shelters)}, H={g.H}s) ================",
        flush=True,
    )

    adapters_out: dict[str, Any] = {}
    for ad_key, adapter in adapters:
        stream, stream_s, from_cache = _load_or_eval_base_stream(
            fire_id, ad_key, adapter, g, ticks, eval_edges, cache_dir
        )
        mono_v = sum(count_monotonicity_violations(m) for m in stream.values())

        res_s3 = run_strategy_simulation(
            g, vpop, snap.task.shelters, stream,
            strategy="S3", adapter_name=ad_key, corridors=corridors,
            shared_ctm=sctm, origin_fire_s=origin_fire_s, cfg=cfg,
        )
        res_s4 = run_strategy_simulation(
            g, vpop, snap.task.shelters, stream,
            strategy="S4", adapter_name=ad_key, corridors=corridors,
            shared_ctm=sctm, origin_fire_s=origin_fire_s, cfg=cfg,
        )

        g_van_s3 = build_van_passable_graph(
            g, stream, allow_thermal_van_corridors=False, block_threshold=cfg.block_threshold
        )
        g_van_s4 = build_van_passable_graph(
            g, stream, allow_thermal_van_corridors=True, block_threshold=cfg.block_threshold
        )

        # Legacy Greedy Dispatcher (Exp 10 baseline)
        gr_s3 = solve_deadline_aware_rescue(
            snap, g_van_s3, res_s3.d_td_van, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
        )
        gr_s4 = solve_deadline_aware_rescue(
            snap, g_van_s4, res_s4.d_td_van, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
        )

        # Exact HiGHS Time-Dependent MILP Dispatcher (Exp 11 Part B)
        milp_s3 = solve_milp_deadline_rescue(
            snap, g_van_s3, res_s3.d_td_van, fleet_cfg=fleet_cfg, vulnerability_by_node=vuln_by_node
        )
        milp_s4 = solve_milp_deadline_rescue(
            snap, g_van_s4, res_s4.d_td_van, fleet_cfg=fleet_cfg,
            vulnerability_by_node=vuln_by_node,
            baseline_incumbent=milp_s3.certified_trips,
        )

        # Independent second-pass verification of certified trips on (g_van, d_td_van)
        depot_by_van = {f: int(snap.task.depot) for f in range(int(fleet_cfg.F))}
        demands_by_v = {
            int(v): int(snap.village_meta[int(v)].demand_residents)
            for v in snap.task.villages
            if int(v) in snap.village_meta and snap.village_meta[int(v)].demand_residents > 0
        }
        ok_cert_s3, errs_s3 = verify_td_trips_valid(
            g_van_s3, res_s3.d_td_van, milp_s3.certified_trips,
            tau_load=int(fleet_cfg.tau_load), C_van=int(fleet_cfg.C_van),
            depot_by_van=depot_by_van, depot_ready_t=int(snap.task.depot_ready_t),
            village_demands=demands_by_v,
        )
        ok_cert_s4, errs_s4 = verify_td_trips_valid(
            g_van_s4, res_s4.d_td_van, milp_s4.certified_trips,
            tau_load=int(fleet_cfg.tau_load), C_van=int(fleet_cfg.C_van),
            depot_by_van=depot_by_van, depot_ready_t=int(snap.task.depot_ready_t),
            village_demands=demands_by_v,
        )

        d_gr = int(gr_s4.residents_transported - gr_s3.residents_transported)
        d_milp = int(milp_s4.residents_transported - milp_s3.residents_transported)
        gain_s3 = int(milp_s3.residents_transported - gr_s3.residents_transported)
        gain_s4 = int(milp_s4.residents_transported - gr_s4.residents_transported)

        g1_ok = (
            milp_s3.van_entrapments == 0
            and milp_s4.van_entrapments == 0
            and res_s3.fifo_violations_van == 0
            and res_s4.fifo_violations_van == 0
            and ok_cert_s3
            and ok_cert_s4
            and mono_v == 0
        )
        g2_ok = (
            milp_s4.residents_transported >= milp_s3.residents_transported
            and milp_s3.residents_transported >= gr_s3.residents_transported
            and milp_s4.residents_transported >= gr_s4.residents_transported
        )
        g3_ok = (milp_s3.fleet_wall_s <= 10.0 and milp_s4.fleet_wall_s <= 10.0)

        print(
            f"  [{fire_id:22s} | {ad_key:23s}] "
            f"Greedy: S3={gr_s3.residents_transported:4d} S4={gr_s4.residents_transported:4d} ({d_gr:+4d}) | "
            f"MILP: S3={milp_s3.residents_transported:4d} ({milp_s3.fleet_wall_s:4.2f}s, st={milp_s3.milp_meta.get('milp_stage1_status')}/{milp_s3.milp_meta.get('milp_stage2_status')}) "
            f"S4={milp_s4.residents_transported:4d} ({milp_s4.fleet_wall_s:4.2f}s, st={milp_s4.milp_meta.get('milp_stage1_status')}/{milp_s4.milp_meta.get('milp_stage2_status')}, rec={milp_s4.milp_meta.get('recert_incumbent_valid')}, grd={milp_s4.milp_meta.get('monotonicity_guard_used')}) "
            f"({d_milp:+4d}) | vsGr=({gain_s3:+4d}, {gain_s4:+4d}) | G1={g1_ok} G2={g2_ok} G3={g3_ok}",
            flush=True,
        )

        adapters_out[ad_key] = {
            "stream_cached": bool(from_cache),
            "stream_load_s": round(stream_s, 3),
            "stream_monotonicity_violations": int(mono_v),
            "s3_ctm": {
                "entrapped_vehicles": float(res_s3.total_simulated_entrapped_vehicles),
                "arrived_vehicles": float(res_s3.total_arrived_vehicles),
                "fifo_violations_van": int(res_s3.fifo_violations_van),
                "max_mass_err": float(res_s3.max_mass_conservation_rel_err),
            },
            "s4_ctm": {
                "entrapped_vehicles": float(res_s4.total_simulated_entrapped_vehicles),
                "arrived_vehicles": float(res_s4.total_arrived_vehicles),
                "gate_pass_ticks": int(res_s4.gate_pass_ticks),
                "fifo_violations_van": int(res_s4.fifo_violations_van),
                "max_mass_err": float(res_s4.max_mass_conservation_rel_err),
            },
            "greedy": {
                "S3": _rescue_to_dict(gr_s3),
                "S4": _rescue_to_dict(gr_s4),
                "delta_s4_minus_s3_residents": d_gr,
                "delta_s4_minus_s3_trips": int(gr_s4.trips_completed - gr_s3.trips_completed),
            },
            "milp": {
                "S3": _rescue_to_dict(milp_s3),
                "S4": _rescue_to_dict(milp_s4),
                "delta_s4_minus_s3_residents": d_milp,
                "delta_s4_minus_s3_trips": int(milp_s4.trips_completed - milp_s3.trips_completed),
                "independent_cert_s3_ok": bool(ok_cert_s3),
                "independent_cert_s4_ok": bool(ok_cert_s4),
                "cert_errors_s3": errs_s3[:5],
                "cert_errors_s4": errs_s4[:5],
            },
            "milp_minus_greedy": {
                "S3_residents": gain_s3,
                "S4_residents": gain_s4,
                "S3_trips": int(milp_s3.trips_completed - gr_s3.trips_completed),
                "S4_trips": int(milp_s4.trips_completed - gr_s4.trips_completed),
            },
            "gates": {
                "G1_zero_entrapment_and_cert": bool(g1_ok),
                "G2_strict_monotonicity_and_beats_greedy": bool(g2_ok),
                "G3_1core_under_10s": bool(g3_ok),
            },
        }

    return {
        "fire_id": fire_id,
        "graph_nodes": int(g.n_nodes),
        "graph_edges": int(g.n_edges),
        "horizon_s": int(g.H),
        "n_villages_with_demand": int(
            sum(1 for v in snap.task.villages if v in snap.village_meta and snap.village_meta[v].demand_residents > 0)
        ),
        "n_shelters": int(len(snap.task.shelters)),
        "wall_s": round(time.perf_counter() - t0_fire, 2),
        "adapters": adapters_out,
    }


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Exp 11 Part B: 6-fire 1-core Exact HiGHS TD MILP rescue benchmark")
    parser.add_argument("--fires", nargs="+", default=list(ALL_SIX_FIRES))
    parser.add_argument("--cache-dir", type=str, default=str(DEFAULT_CACHE_DIR))
    parser.add_argument("--lag-safety-buffer-s", type=float, default=0.0)
    parser.add_argument("--out-json", type=str, default=str(RESULTS_EXP11 / "milp_rescue_6fire_summary.json"))
    args = parser.parse_args(argv)

    t0 = time.perf_counter()
    cache_dir = Path(args.cache_dir) if args.cache_dir else None
    fires_out: dict[str, Any] = {}
    for fid in args.fires:
        fires_out[fid] = run_fire_milp_benchmark(
            fid, cache_dir=cache_dir, lag_safety_buffer_s=float(args.lag_safety_buffer_s)
        )

    # Aggregate gate scorecard across all evaluated fire x adapter pairs
    n_pairs = 0
    g1_pass = 0
    g2_mono_pass = 0
    g2_beats_greedy_pass = 0
    g2_pass = 0
    g3_pass = 0
    greedy_dips = 0
    milp_dips = 0
    max_milp_wall_s = 0.0
    total_greedy_s3 = 0
    total_greedy_s4 = 0
    total_milp_s3 = 0
    total_milp_s4 = 0
    wall_times: list[float] = []

    for fv in fires_out.values():
        for av in fv["adapters"].values():
            n_pairs += 1
            gt = av["gates"]
            if gt["G1_zero_entrapment_and_cert"]:
                g1_pass += 1
            if av["milp"]["delta_s4_minus_s3_residents"] >= 0:
                g2_mono_pass += 1
            else:
                milp_dips += 1
            if av["greedy"]["delta_s4_minus_s3_residents"] < 0:
                greedy_dips += 1
            if av["milp_minus_greedy"]["S3_residents"] >= 0 and av["milp_minus_greedy"]["S4_residents"] >= 0:
                g2_beats_greedy_pass += 1
            if gt["G2_strict_monotonicity_and_beats_greedy"]:
                g2_pass += 1
            if gt["G3_1core_under_10s"]:
                g3_pass += 1
            w3 = float(av["milp"]["S3"]["fleet_wall_s"])
            w4 = float(av["milp"]["S4"]["fleet_wall_s"])
            wall_times.extend([w3, w4])
            max_milp_wall_s = max(max_milp_wall_s, w3, w4)
            total_greedy_s3 += int(av["greedy"]["S3"]["residents_transported"])
            total_greedy_s4 += int(av["greedy"]["S4"]["residents_transported"])
            total_milp_s3 += int(av["milp"]["S3"]["residents_transported"])
            total_milp_s4 += int(av["milp"]["S4"]["residents_transported"])

    wall_sorted = sorted(wall_times)
    med_wall = wall_sorted[len(wall_sorted) // 2] if wall_sorted else 0.0

    summary = {
        "total_pairs": int(n_pairs),
        "greedy_s4_lt_s3_dip_pairs": int(greedy_dips),
        "milp_s4_lt_s3_dip_pairs": int(milp_dips),
        "G1_pass_pairs": int(g1_pass),
        "G2_monotonicity_pass_pairs": int(g2_mono_pass),
        "G2_beats_greedy_pass_pairs": int(g2_beats_greedy_pass),
        "G2_full_pass_pairs": int(g2_pass),
        "G3_under_10s_pass_pairs": int(g3_pass),
        "G1_all_pass": bool(g1_pass == n_pairs and n_pairs > 0),
        "G2_all_pass": bool(g2_pass == n_pairs and n_pairs > 0),
        "G3_all_pass": bool(g3_pass == n_pairs and n_pairs > 0),
        "milp_1core_median_wall_s": round(med_wall, 3),
        "milp_1core_max_wall_s": round(max_milp_wall_s, 3),
        "total_residents_greedy_s3": int(total_greedy_s3),
        "total_residents_greedy_s4": int(total_greedy_s4),
        "total_residents_milp_s3": int(total_milp_s3),
        "total_residents_milp_s4": int(total_milp_s4),
        "total_gain_milp_vs_greedy_s3": int(total_milp_s3 - total_greedy_s3),
        "total_gain_milp_vs_greedy_s4": int(total_milp_s4 - total_greedy_s4),
        "benchmark_total_wall_s": round(time.perf_counter() - t0, 2),
    }

    payload = {
        "experiment": "exp11_partB_exact_td_milp_rescue",
        "generated_utc": utc_now_iso(),
        "disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "threads_pinned_to_1_core": True,
        "fleet_config": {"F": 4, "C_van": 8, "tau_load": 600, "shelter_constrained": False, "K": 0},
        "lag_safety_buffer_s": float(args.lag_safety_buffer_s),
        "fires_evaluated": list(args.fires),
        "aggregate_gates": summary,
        "fires": fires_out,
    }
    out_path = Path(args.out_json)
    save_json(out_path, payload)

    print(f"\n=== [Exp 11 Part B Summary] Saved {out_path} in {summary['benchmark_total_wall_s']:.1f}s ===")
    print(f"  G1 (0 entrapments, 0 FIFO, 100% edge cert): {g1_pass}/{n_pairs} (PASS={summary['G1_all_pass']})")
    print(f"  G2 (S4>=S3 & MILP>=Greedy on all pairs)   : {g2_pass}/{n_pairs} (mono={g2_mono_pass}/{n_pairs}, >=Greedy={g2_beats_greedy_pass}/{n_pairs}, greedy_dips={greedy_dips} -> milp_dips={milp_dips})")
    print(f"  G3 (1-core MILP solve <= 10.0s)           : {g3_pass}/{n_pairs} (median={med_wall:.2f}s, max={max_milp_wall_s:.2f}s)")
    print(f"  Total rescued across {n_pairs} pairs: Greedy S3={total_greedy_s3} S4={total_greedy_s4} -> MILP S3={total_milp_s3} (+{total_milp_s3-total_greedy_s3}) S4={total_milp_s4} (+{total_milp_s4-total_greedy_s4})")


if __name__ == "__main__":
    main()
