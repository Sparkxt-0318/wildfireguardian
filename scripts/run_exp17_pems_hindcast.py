#!/usr/bin/env python3
"""Experiment 17 Runner 3: Axis 4 Empirical 64-Station California PeMS Dual-Map Hindcast.

Evaluates `Ref_Full` vs. all 4 dual-map arms (`Arm_0_OSM_Tag`, `Arm_A_Pure_Trunk`,
`Arm_B_Macro_Shortcuts`, `Arm_C_Conditional_Hybrid`) on all 3 external Exp 14/15 California
detector wildfires (`kincade_2019`, `glass_2020`, `silverado_2020`; 64 matched 5-minute
Caltrans PeMS stations unfiltered, zero cherry-picking) under locked Exp 15
`A3_full_physical_hindcast` (LOFO wildfire FD + pre-fire routine background traffic +
staggered historical zone waves convolved with the 2018 Carr survey departure kernel).

Every arm's routes are projected onto the EXACT SAME uncontracted two-species `Ref_Full` CTM
network (zero self-scoring), reporting:
  - Track 1 Empirical PeMS Hindcast (`S1` and `S2`): directional flow-share MAE, speed RMSE
    (all 64 stations, 46 3-lane US-101 stations, and 18 5-7 lane I-5 stations), normalized
    flow Spearman, and fixed-FF congestion onset error.
  - Track 2 Counterfactual Evaluation (`S3` and `S4`): 12-h arrival rate, peak queue,
    simulated entrapped vehicles, residential side-street rat-running `veh-h`, and exact
    HiGHS TD-MILP assisted rescue (`F = 4`) on full `G_detail`.

All Track 2 counterfactual metrics are strictly model outputs in simulated scenarios.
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
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json  # noqa: E402
from scripts.prepare_exp15_inputs import (  # noqa: E402
    CA_FIRES,
    build_origin_departure_weights_from_kernel,
)
from scripts.run_exp13_unified_benchmark import (  # noqa: E402
    _compute_eval_edges,
    _rescue_to_dict,
    _verify_milp_schedule,
    make_exp13_locked_router_config,
)
from scripts.run_exp14_empirical_validation import load_exp14_ca_fire_bundle  # noqa: E402
from scripts.run_exp15_lofo_hindcast_and_stress import (  # noqa: E402
    DATA_EXP15,
    evaluate_track1_pems_hindcast_exp15,
)
from scripts.run_exp17_7fire_benchmark import (  # noqa: E402
    FLEET_CFG_F4,
    RESULTS_EXP17,
    _compare_leave_by,
    _load_or_eval_stream_exp17,
    _replay_to_dict,
)
from src.dynamic_router import (  # noqa: E402
    build_van_passable_graph,
    enumerate_exit_corridors,
    solve_milp_deadline_rescue,
)
from src.exp9_common import utc_now_iso  # noqa: E402
from src.exp17_dual_map_coupling import (  # noqa: E402
    ALL_COMPARATORS,
    ARMS,
    build_all_four_arms,
    build_master_ref_full_ctm_network,
    run_dual_map_ref_full_replay,
    solve_dual_map_leave_by,
    solve_exact_full_leave_by,
)


def run_single_pems_fire(fire_id: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    print(f"[PeMS Dual-Map] Starting {fire_id} ...", flush=True)
    lofo_all = json.loads((DATA_EXP15 / "lofo_fundamental_diagram.json").read_text(encoding="utf-8"))
    lofo_rec = lofo_all["lofo_by_target_fire"][fire_id]
    carr_kernel = json.loads((DATA_EXP15 / "carr_2018_departure_kernel.json").read_text(encoding="utf-8"))
    routine_bg = json.loads((DATA_EXP15 / fire_id / "routine_background_flow.json").read_text(encoding="utf-8"))
    zone_mob = json.loads((DATA_EXP15 / fire_id / "zone_mobilization.json").read_text(encoding="utf-8"))

    bundle = load_exp14_ca_fire_bundle(fire_id)
    snap = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]
    matched_edges = [int(m["edge_idx"]) for m in bundle["detectors_snapped"]["matched"]]

    cfg = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    sh_list = sorted(set(snap.task.shelters))
    sh_set = set(sh_list)
    origin_veh = {
        int(v): max(1.0, float(pop) / float(cfg.occupancy))
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    origins = sorted(origin_veh.keys())
    origin_fire_s = {
        nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None
    }
    corridors = enumerate_exit_corridors(g, origins, sh_list, max_corridors=cfg.max_corridors)

    bg_inflow_map: dict[int, list[float]] = {}
    bg_paths_map: dict[int, list[int]] = {}
    for dr in ("N", "S"):
        d_rec = routine_bg["directions"][dr]
        e_up = int(d_rec["upstream_boundary_edge_idx"])
        bg_inflow_map[e_up] = [float(x) for x in d_rec["ctm_background_inflow_vph_5min"]]
        bg_paths_map[e_up] = [int(e) for e in d_rec["mainline_corridor_edge_indices"]]

    n_steps = max(1, g.H // cfg.dt_s)
    per_origin_w_map: dict[int, np.ndarray] = {}
    for o_str, o_rec in zone_mob["per_origin_node"].items():
        o_int = int(o_str)
        if o_int in origin_veh:
            per_origin_w_map[o_int] = build_origin_departure_weights_from_kernel(
                n_steps, cfg.dt_s, float(o_rec["t_order_s"]), carr_kernel
            )

    arms = build_all_four_arms(
        g,
        origin_veh,
        sh_list,
        depots=[snap.task.depot],
        corridors=corridors,
        extra_monitor_edges=matched_edges,
        background_corridor_paths=bg_paths_map,
    )
    ref_ctm, sc_edges = build_master_ref_full_ctm_network(
        g,
        origin_veh,
        sh_list,
        corridors,
        arms,
        dt_s=cfg.dt_s,
        target_cell_len_m=cfg.target_cell_len_m,
        extra_monitor_edges=matched_edges,
        background_corridor_paths=bg_paths_map,
    )

    eval_edges = sorted(set(_compute_eval_edges(g, ref_ctm, corridors)) | set(matched_edges))
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]
    hz_stream, sw, from_ck = _load_or_eval_stream_exp17(
        fire_id, "historical_oracle", bundle["adapters"]["historical_oracle"], g, ticks, eval_edges
    )
    print(f"  [{fire_id}] stream ready ({len(eval_edges)} E, {sw:.2f}s, cached={from_ck})", flush=True)

    g_van_s3 = build_van_passable_graph(g, hz_stream, allow_thermal_van_corridors=False, block_threshold=cfg.block_threshold)
    g_van_s4 = build_van_passable_graph(g, hz_stream, allow_thermal_van_corridors=True, block_threshold=cfg.block_threshold)

    cap_scale = float(lofo_rec["cap_scale_lofo"])
    spd_scale = float(lofo_rec["speed_scale_lofo"])

    # Axis 2 free-flow conservatism check on PeMS fires too
    lb_full_free, _, _ = solve_exact_full_leave_by(g, sh_list)
    lb_free_by_arm = {
        arm: _compare_leave_by(solve_dual_map_leave_by(arms[arm], origins).node_leave_by, lb_full_free, origins)
        for arm in ARMS
    }

    by_comp: dict[str, Any] = {}
    for comp in ALL_COMPARATORS:
        skel = None if comp == "Ref_Full" else arms[comp]
        pems_eval: dict[str, Any] = {}
        replays_comp: dict[str, Any] = {}
        s3_rep = None
        s4_rep = None

        for strat in ("S1", "S2", "S3", "S4"):
            rep = run_dual_map_ref_full_replay(
                skel,
                comp,
                g,
                vpop,
                sh_list,
                hz_stream,
                ref_ctm,
                sc_edges,
                strategy=strat,
                adapter_name="historical_oracle_A3",
                corridors=corridors,
                origin_fire_s=origin_fire_s,
                cfg=cfg,
                monitor_edges=matched_edges,
                capacity_scale=cap_scale,
                free_flow_speed_scale=spd_scale,
                per_origin_departure_weights=per_origin_w_map,
                background_edge_inflow_vph=bg_inflow_map,
                background_corridor_paths=bg_paths_map,
            )
            replays_comp[strat] = _replay_to_dict(rep)
            replays_comp[strat]["background_mass_conservation_rel_err"] = rep.sim.background_mass_conservation_rel_err
            if strat in ("S1", "S2"):
                ev = evaluate_track1_pems_hindcast_exp15(
                    bundle, rep.sim, routine_bg, stage="A3_full_physical_hindcast", label=f"{comp}_{strat}"
                )
                pems_eval[strat] = ev
            elif strat == "S3":
                s3_rep = rep
            elif strat == "S4":
                s4_rep = rep

        assert s3_rep is not None and s4_rep is not None
        r_s3 = solve_milp_deadline_rescue(
            snap, g_van_s3, s3_rep.sim.d_td_van, fleet_cfg=FLEET_CFG_F4, vulnerability_by_node=vuln_by_node
        )
        ok_s3 = _verify_milp_schedule(snap, g_van_s3, s3_rep.sim.d_td_van, FLEET_CFG_F4, r_s3)
        r_s4 = solve_milp_deadline_rescue(
            snap,
            g_van_s4,
            s4_rep.sim.d_td_van,
            fleet_cfg=FLEET_CFG_F4,
            vulnerability_by_node=vuln_by_node,
            baseline_incumbent=r_s3.certified_trips,
        )
        ok_s4 = _verify_milp_schedule(snap, g_van_s4, s4_rep.sim.d_td_van, FLEET_CFG_F4, r_s4)

        by_comp[comp] = {
            "compression": arms[comp].compression_stats if comp in arms else {"detail_nodes": g.n_nodes, "detail_edges": g.n_edges},
            "pems_hindcast_A3": pems_eval,
            "replays_A3": replays_comp,
            "rescue_f4": {
                "S3_milp_ref_td": _rescue_to_dict(r_s3, cert_ok=ok_s3),
                "S4_milp_ref_td": _rescue_to_dict(r_s4, cert_ok=ok_s4),
                "s4_ge_s3": bool(r_s4.residents_transported >= r_s3.residents_transported),
            },
        }
        print(
            f"  [{fire_id} | {comp:24s}] S2 dirMAE={pems_eval['S2']['corridor_direction_flow_shares']['direction_flow_share_mae']:.4f} "
            f"RMSE_med={pems_eval['S2']['speed_rmse_kmh_median']:.2f} "
            f"RMSE_mean={pems_eval['S2']['speed_rmse_kmh_mean']:.2f} "
            f"FlwSp={pems_eval['S2']['norm_flow_spearman_median']} | "
            f"S3_arr={replays_comp['S3']['arrival_rate']:.3f} S2_rr={replays_comp['S2']['shortcut_assigned_veh_h']:.1f}h",
            flush=True,
        )

    return {
        "fire_id": fire_id,
        "n_nodes": g.n_nodes,
        "n_edges": g.n_edges,
        "n_origins": len(origins),
        "n_matched_pems_stations": len(matched_edges),
        "cap_scale_lofo": cap_scale,
        "speed_scale_lofo": spd_scale,
        "leave_by_free_flow": lb_free_by_arm,
        "wall_s": round(time.perf_counter() - t0, 2),
        "comparators": by_comp,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Experiment 17: 3-Fire 64-Station PeMS Dual-Map Hindcast")
    parser.add_argument("--fires", nargs="*", default=list(CA_FIRES))
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()

    t0 = time.perf_counter()
    fires = [f for f in args.fires if f in CA_FIRES]
    per_fire: dict[str, Any] = {}
    if args.workers <= 1 or len(fires) <= 1:
        for fid in fires:
            per_fire[fid] = run_single_pems_fire(fid)
    else:
        with ProcessPoolExecutor(max_workers=min(args.workers, len(fires))) as ex:
            futs = {ex.submit(run_single_pems_fire, fid): fid for fid in fires}
            for fut in as_completed(futs):
                fid = futs[fut]
                per_fire[fid] = fut.result()

    # Pooled 64-station PeMS summary across all 5 comparators (plus 46-station 3-lane US-101 split!)
    pooled_pems: dict[str, Any] = {}
    max_mass_err = 0.0
    max_bg_err = 0.0
    total_fifo = 0
    total_mono = 0
    total_van_ent = 0
    total_unsafe_lb = 0

    for fid in fires:
        for arm in ARMS:
            total_unsafe_lb += per_fire[fid]["leave_by_free_flow"][arm]["unsafe_overestimates_all_nodes"]

    for comp in ALL_COMPARATORS:
        pooled_pems[comp] = {}
        for strat in ("S1", "S2"):
            all_stns = []
            us101_stns = []
            i5_stns = []
            dir_maes = []
            for fid in fires:
                ev = per_fire[fid]["comparators"][comp]["pems_hindcast_A3"][strat]
                dir_maes.append(ev["corridor_direction_flow_shares"]["direction_flow_share_mae"])
                stns = ev["per_station_all"]
                all_stns.extend(stns)
                if fid in ("kincade_2019", "glass_2020"):
                    us101_stns.extend(stns)
                else:
                    i5_stns.extend(stns)

            def _agg(stns_list: list[dict[str, Any]]) -> dict[str, Any]:
                rmses = [x["speed_rmse_kmh"] for x in stns_list]
                flw_sp = [x["norm_flow_spearman"] for x in stns_list if x["norm_flow_spearman"] is not None]
                oerr = [x["onset_err_fixed_ff_min"] for x in stns_list if x["onset_err_fixed_ff_min"] is not None]
                return {
                    "n_stations": len(stns_list),
                    "speed_rmse_kmh_median": round(float(np.median(rmses)), 2) if rmses else None,
                    "speed_rmse_kmh_mean": round(float(np.mean(rmses)), 2) if rmses else None,
                    "norm_flow_spearman_median": round(float(np.median(flw_sp)), 4) if flw_sp else None,
                    "n_both_congested_fixed_ff": len(oerr),
                    "onset_err_fixed_ff_min_median": round(float(np.median(oerr)), 1) if oerr else None,
                }

            pooled_pems[comp][strat] = {
                "mean_direction_flow_share_mae": round(float(np.mean(dir_maes)), 4),
                "all_64_stations": _agg(all_stns),
                "us101_46_stations": _agg(us101_stns),
                "i5_18_stations": _agg(i5_stns),
            }

        for fid in fires:
            for strat in ("S1", "S2", "S3", "S4"):
                rd = per_fire[fid]["comparators"][comp]["replays_A3"][strat]
                max_mass_err = max(max_mass_err, rd["max_mass_conservation_rel_err"])
                max_bg_err = max(max_bg_err, rd.get("background_mass_conservation_rel_err", 0.0))
                total_fifo += rd["fifo_violations_civ"] + rd["fifo_violations_van"]
                total_mono += rd["monotonicity_violations"]
            rf = per_fire[fid]["comparators"][comp]["rescue_f4"]
            total_van_ent += rf["S3_milp_ref_td"]["van_entrapments"] + rf["S4_milp_ref_td"]["van_entrapments"]

    out_obj = {
        "experiment": "Experiment 17 Axis 4: 64-Station California PeMS Dual-Map Empirical Hindcast (A3)",
        "generated_utc": utc_now_iso(),
        "disclaimer": (
            "Track 1 PeMS comparisons evaluate model hindcasts against real Caltrans 5-min loop detectors "
            "(all 64 matched stations unfiltered). Track 2 S3/S4 metrics are strictly counterfactual model "
            "outputs in simulated scenarios."
        ),
        "total_wall_s": round(time.perf_counter() - t0, 2),
        "gates": {
            "G1_pems_PASS": bool(
                max_mass_err < 1.0e-12
                and max_bg_err < 1.0e-12
                and total_fifo == 0
                and total_mono == 0
                and total_van_ent == 0
                and total_unsafe_lb == 0
            ),
            "max_mass_conservation_rel_err": float(max_mass_err),
            "max_bg_mass_conservation_rel_err": float(max_bg_err),
            "total_fifo_violations": int(total_fifo),
            "total_monotonicity_violations": int(total_mono),
            "total_van_entrapments": int(total_van_ent),
            "total_unsafe_overestimates_free_flow": int(total_unsafe_lb),
        },
        "pooled_64_station_pems_A3": pooled_pems,
        "fires": per_fire,
    }
    out_path = RESULTS_EXP17 / "pems_3fire_dual_map_hindcast.json"
    atomic_write_json(out_path, out_obj)
    print(f"\n=== DONE 3-Fire PeMS Dual-Map Hindcast ({out_obj['total_wall_s']}s) -> {out_path} ===", flush=True)


if __name__ == "__main__":
    main()
