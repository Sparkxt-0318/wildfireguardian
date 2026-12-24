#!/usr/bin/env python3
"""Experiment 17 Runner 2: Axis 3A Controlled Mid-Corridor Fire-Cut Resilience Audit.

Across all 7 unified Exp 13 fires, blocks up to 25 highest-demand trunk segments bridging
multi-portal residential pockets (at t_cut = 0 s and mid-evacuation t_cut = 1800 s) while
keeping adjacent residential pocket streets unburned, quantifying false origin disconnections
in Arm_0_OSM_Tag and Arm_A_Pure_Trunk vs. recovery by Arm_B_Macro_Shortcuts and
Arm_C_Conditional_Hybrid (and verifying 0 unsafe late-departure overestimates).

All outputs are strictly model outputs on reconstructed fire timing in simulated scenarios.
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
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json  # noqa: E402
from scripts.run_exp13_unified_benchmark import (  # noqa: E402
    ALL_SEVEN_FIRES,
    load_exp13_fire_bundle,
    make_exp13_locked_router_config,
)
from scripts.run_exp17_7fire_benchmark import TOPOLOGY_CLASS  # noqa: E402
from src.dynamic_router import enumerate_exit_corridors  # noqa: E402
from src.exp9_common import utc_now_iso  # noqa: E402
from src.exp17_dual_map_coupling import (  # noqa: E402
    ARMS,
    build_all_four_arms,
    run_midtown_corridor_cut_audit,
)

RESULTS_EXP17 = ROOT / "results_exp17"


def main() -> None:
    parser = argparse.ArgumentParser(description="Experiment 17: Mid-Corridor Fire-Cut Resilience Audit")
    parser.add_argument("--fires", nargs="*", default=list(ALL_SEVEN_FIRES))
    parser.add_argument("--max-cuts", type=int, default=25)
    args = parser.parse_args()

    t0 = time.perf_counter()
    fires = [f for f in args.fires if f in ALL_SEVEN_FIRES]
    per_fire: dict[str, Any] = {}

    for fid in fires:
        tf = time.perf_counter()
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
        arms = build_all_four_arms(g, origin_veh, sh_list, depots=[snap.task.depot], corridors=corridors)

        audit = run_midtown_corridor_cut_audit(
            g, origin_veh, sh_list, arms, max_cuts=args.max_cuts, cut_times_s=(0, 1800)
        )
        s0 = audit["by_cut_time"]["t_cut_0s"]["summary_by_arm"]
        print(
            f"[Cut Audit] {fid:24s} ({audit['n_cuts_selected']:2d} cuts, {time.perf_counter()-tf:.1f}s) | "
            f"t=0 false_disc: A0={s0['Arm_0_OSM_Tag']['total_false_disconnected_origins']:5d} "
            f"AA={s0['Arm_A_Pure_Trunk']['total_false_disconnected_origins']:4d} "
            f"AB={s0['Arm_B_Macro_Shortcuts']['total_false_disconnected_origins']:4d} "
            f"AC={s0['Arm_C_Conditional_Hybrid']['total_false_disconnected_origins']:4d} | "
            f"rec_AC={s0['Arm_C_Conditional_Hybrid']['recovery_vs_arm_a_origins_pct']}%",
            flush=True,
        )
        per_fire[fid] = {
            "fire_id": fid,
            "display_name": b["display_name"],
            "topology_class": TOPOLOGY_CLASS[fid],
            "wall_s": round(time.perf_counter() - tf, 2),
            **audit,
        }

    # Aggregate pooled & topology-stratified summaries
    pooled_by_t: dict[str, Any] = {}
    by_topology: dict[str, Any] = {}
    for tk in ("t_cut_0s", "t_cut_1800s"):
        p_arm: dict[str, Any] = {}
        for arm in ARMS:
            cuts = sum(per_fire[f]["by_cut_time"][tk]["summary_by_arm"][arm]["cuts_evaluated"] for f in fires)
            cuts_fd = sum(per_fire[f]["by_cut_time"][tk]["summary_by_arm"][arm]["cuts_with_false_disconnection"] for f in fires)
            ref_r = sum(per_fire[f]["by_cut_time"][tk]["summary_by_arm"][arm]["total_ref_reachable_origins"] for f in fires)
            fd = sum(per_fire[f]["by_cut_time"][tk]["summary_by_arm"][arm]["total_false_disconnected_origins"] for f in fires)
            fveh = sum(per_fire[f]["by_cut_time"][tk]["summary_by_arm"][arm]["total_false_severed_veh"] for f in fires)
            ov = sum(per_fire[f]["by_cut_time"][tk]["summary_by_arm"][arm]["total_unsafe_overestimates"] for f in fires)
            p_arm[arm] = {
                "cuts_evaluated": int(cuts),
                "cuts_with_false_disconnection": int(cuts_fd),
                "total_ref_reachable_origins": int(ref_r),
                "total_false_disconnected_origins": int(fd),
                "false_disconnection_rate_pct": round(100.0 * fd / max(1, ref_r), 3),
                "total_false_severed_veh": round(float(fveh), 1),
                "total_unsafe_overestimates": int(ov),
            }
        a_fd = p_arm["Arm_A_Pure_Trunk"]["total_false_disconnected_origins"]
        a_fv = p_arm["Arm_A_Pure_Trunk"]["total_false_severed_veh"]
        for arm in ARMS:
            p_arm[arm]["recovery_vs_arm_a_origins_pct"] = (
                round(100.0 * (a_fd - p_arm[arm]["total_false_disconnected_origins"]) / float(a_fd), 2)
                if a_fd > 0
                else None
            )
            p_arm[arm]["recovery_vs_arm_a_veh_pct"] = (
                round(100.0 * (a_fv - p_arm[arm]["total_false_severed_veh"]) / float(a_fv), 2)
                if a_fv > 0.0
                else None
            )
        pooled_by_t[tk] = p_arm

    for topo in ("Urban_Grid", "WUI_Canyon", "Rural_Mountain_Valley"):
        tfires = [f for f in fires if TOPOLOGY_CLASS[f] == topo]
        if not tfires:
            continue
        t_arm: dict[str, Any] = {}
        for arm in ARMS:
            ref_r = sum(per_fire[f]["by_cut_time"]["t_cut_0s"]["summary_by_arm"][arm]["total_ref_reachable_origins"] for f in tfires)
            fd = sum(per_fire[f]["by_cut_time"]["t_cut_0s"]["summary_by_arm"][arm]["total_false_disconnected_origins"] for f in tfires)
            fveh = sum(per_fire[f]["by_cut_time"]["t_cut_0s"]["summary_by_arm"][arm]["total_false_severed_veh"] for f in tfires)
            t_arm[arm] = {
                "fires": tfires,
                "total_ref_reachable_origins": int(ref_r),
                "total_false_disconnected_origins": int(fd),
                "false_disconnection_rate_pct": round(100.0 * fd / max(1, ref_r), 3),
                "total_false_severed_veh": round(float(fveh), 1),
            }
        a_fd = t_arm["Arm_A_Pure_Trunk"]["total_false_disconnected_origins"]
        for arm in ARMS:
            t_arm[arm]["recovery_vs_arm_a_origins_pct"] = (
                round(100.0 * (a_fd - t_arm[arm]["total_false_disconnected_origins"]) / float(a_fd), 2)
                if a_fd > 0
                else None
            )
        by_topology[topo] = t_arm

    out_obj = {
        "experiment": "Experiment 17 Axis 3A: Controlled Mid-Corridor Arterial Fire-Cut Resilience Audit",
        "generated_utc": utc_now_iso(),
        "disclaimer": (
            "All mid-corridor cut disconnection and recovery figures are strictly model outputs "
            "on reconstructed road topologies in simulated scenarios."
        ),
        "total_wall_s": round(time.perf_counter() - t0, 2),
        "max_cuts_per_fire": int(args.max_cuts),
        "pooled_by_cut_time": pooled_by_t,
        "by_topology_t0": by_topology,
        "fires": per_fire,
    }
    out_path = RESULTS_EXP17 / "midtown_cut_resilience_audit.json"
    atomic_write_json(out_path, out_obj)
    print(f"\n=== DONE Mid-Corridor Cut Audit ({out_obj['total_wall_s']}s) -> {out_path} ===", flush=True)


if __name__ == "__main__":
    main()
