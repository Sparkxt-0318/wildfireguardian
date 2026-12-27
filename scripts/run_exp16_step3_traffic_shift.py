#!/usr/bin/env python3
"""Experiment 16 — Step 3: Shared-Traffic Leave-By Shift, Dual Min-Cut Certificates & CTM Physical Replay.

Answers the core operational question across Camp Fire 2018 (primary deep dive, cap_scale in {1.0, 0.76},
with NIST TN 2252 travel-time & gridlock anchor validation), Uiseong-Andong 2025 (primary deep dive),
and the remaining 5 unified Exp 13 wildfires:
  "Ignoring traffic, until what clock time can each village/neighborhood safely leave,
   and how many minutes earlier must each village leave once everyone is sharing the road network?"

Computes and compares:
  - Free-flow uncapacitated leave-by (`L_free`) via exact implicit backward reachability
  - (3A) Joint multi-shelter time-expanded flow (`L_flow_lex` via minimax + lexicographic min-cut
    peeling with per-origin bottleneck road attribution, PLUS `L_flow_maxslack` via exact HiGHS LP),
    backed by zero-solver-import stdlib-verified separating min-cut certificates (Gate G2),
    comparing `dt=60 s` and `dt=10 s`, and verifying `G_full` vs `G_deg2_pruned`
  - (3B) Hydrodynamic CTM queue-spillback leave-by (`L_CTM` under S1 uncoordinated, S3 dispersed,
    and S4 dispersed + gated emergency priority with locked 1800 s / 300 s safety buffer)
  - (3C) Closed-loop CTM physical replay (`run_strategy_simulation` with `per_origin_departure_weights`)
    comparing departures finishing by `L_free` vs `L_flow` vs `L_CTM`, verifying `mass_err < 1e-12`
    and `0` FIFO violations (Gate G2)
  - (3D) Named Village / Neighborhood Clock-Time Table (`results_exp16/village_clock_time_examples.csv`)

All outputs are model outputs on reconstructed fire timing in simulated scenarios.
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
import csv
import json
import platform
import re
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp9_stage1_camp import build_camp_corridors, build_nist_benchmarks
from scripts.run_exp13_unified_benchmark import ALL_SEVEN_FIRES, load_exp13_fire_bundle
from src.exp16_reachability_and_traffic_shift import (
    _TimeExpandedFlowBuilder,
    contract_degree2_lossless,
    run_ctm_leave_by_and_replay,
    solve_joint_flow_leave_by,
    solve_max_total_slack_lp,
)
from src.exp9_common import evaluate_corridor_td_travel, save_json, utc_now_iso

RESULTS_DIR = ROOT / "results_exp16"
CERT_DIR = RESULTS_DIR / "sample_mincut_certificates"

DEFAULT_ISSUE_CLOCKS: dict[str, tuple[int, int, str]] = {
    "camp_fire_2018": (8, 0, "PST"),
    "palisades_2025": (10, 30, "PST"),
    "eaton_2025": (18, 15, "PST"),
    "lahaina_2023": (15, 0, "HST"),
    "uiseong_yeongdeok_2025": (14, 0, "KST"),
    "uljin_samcheok_2022": (11, 0, "KST"),
    "gangneung_2023": (8, 30, "KST"),
}


def _parse_issue_clock(fire_id: str, label: str) -> tuple[int, int, str]:
    m = re.search(r"(\d{1,2}):(\d{2})\s+([A-Z]{2,4})", label or "")
    if m:
        return int(m.group(1)), int(m.group(2)), m.group(3)
    return DEFAULT_ISSUE_CLOCKS.get(fire_id, (8, 0, "LOCAL"))


def _fmt_clock(sec: int | float | None, h0: int, m0: int, tz: str) -> str:
    if sec is None:
        return "N/A"
    s = int(round(float(sec)))
    if s < 0:
        return "Blocked at t=0"
    tot_min = h0 * 60 + m0 + s // 60
    day_off = tot_min // (24 * 60)
    rem_min = tot_min % (24 * 60)
    hh = rem_min // 60
    mm = rem_min % 60
    suffix = f" (+{day_off}d)" if day_off > 0 else ""
    return f"{hh:02d}:{mm:02d} {tz}{suffix}"


def _summary_dist_min(vals_s: list[int | float]) -> dict[str, Any]:
    if not vals_s:
        return {"n": 0, "median_min": None, "mean_min": None, "p90_min": None, "max_min": None}
    arr = np.asarray(vals_s, dtype=np.float64) / 60.0
    return {
        "n": int(len(arr)),
        "median_min": round(float(np.median(arr)), 2),
        "mean_min": round(float(np.mean(arr)), 2),
        "p90_min": round(float(np.percentile(arr, 90)), 2),
        "max_min": round(float(np.max(arr)), 2),
    }


def _evaluate_camp_nist_anchors(snap, base_sims: dict[str, Any]) -> dict[str, Any]:
    """Compare Camp Fire CTM S1/S3 travel times against primary-source NIST TN 2252 anchors."""
    g = snap.graph
    corr_paths, corr_meta = build_camp_corridors(snap)
    nist = build_nist_benchmarks(corr_meta)
    out: dict[str, Any] = {"corridors": corr_meta, "nist_travel_time_comparison": []}
    for rec in nist["travel_time_benchmarks"]:
        cname = rec["corridor"]
        edges = corr_paths.get(cname)
        if not edges:
            continue
        row: dict[str, Any] = {
            "corridor": cname,
            "time_pst": rec["time_pst"],
            "kind": rec["kind"],
            "observed_travel_min": rec["observed_travel_min"],
            "observed_range_min": rec.get("observed_range_min"),
            "free_flow_min": corr_meta[cname]["free_flow_min"],
        }
        for strat in ("S1", "S3"):
            sim = base_sims[strat]
            ev = evaluate_corridor_td_travel(g, sim.d_td_civ, edges, knot_step_s=300)
            row[f"{strat}_peak_min"] = round(float(ev["peak_min"]), 2) if ev.get("peak_min") is not None else None
            row[f"{strat}_mean_min"] = round(float(ev["mean_peak_interval_min"]), 2) if ev.get("mean_peak_interval_min") is not None else None
            row[f"{strat}_peak_mult"] = round(float(ev["peak_multiplier"]), 2) if ev.get("peak_multiplier") is not None else None
            row[f"{strat}_first_congested_2x_s"] = ev.get("first_congested_2x_s")
        out["nist_travel_time_comparison"].append(row)
    return out


def run_fire_arm(
    fire_id: str,
    *,
    cap_scale: float = 1.0,
    run_dt10: bool = False,
    dt10_max_peel: int = 1,
    run_gfull_compare: bool = False,
    save_sample_cert: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    print(
        f"\n[Step 3] Running {fire_id} (cap_scale={cap_scale}, dt10={run_dt10}, gfull_cmp={run_gfull_compare})...",
        flush=True,
    )
    bundle = load_exp13_fire_bundle(fire_id)
    snap = bundle["snap"]
    g = snap.graph
    origins = sorted(int(v) for v in bundle["vpop"].keys())
    shelters = sorted(int(s) for s in snap.task.shelters)
    depots = sorted(int(d) for d in snap.staging_depots)
    occ = float(bundle["occupancy"])
    t_mob_s = int(bundle["t_mob_s"])
    vpop = bundle["vpop"]
    sh_set = set(shelters)
    origin_veh = {
        int(v): max(1.0, float(p) / occ)
        for v, p in vpop.items()
        if float(p) > 0.0 and int(v) not in sh_set
    }
    h0, m0, tz = _parse_issue_clock(fire_id, bundle.get("snapshot_label", snap.issue_label))
    issue_clock_str = f"{h0:02d}:{m0:02d} {tz}"

    # Lossless Stage 2A contraction (dead-end pruned, 0s exact reachability & flow equivalent)
    c2 = contract_degree2_lossless(g, origins, shelters, depots=depots, prune_dead_ends=True)
    ov2 = {c2.old_to_new_node[o]: v for o, v in origin_veh.items() if o in c2.old_to_new_node}

    # (3A-1) Joint multi-shelter flow on G_deg2_pruned at dt=60s (full lexicographic peeling + stdlib certs)
    fl60 = solve_joint_flow_leave_by(
        c2.graph,
        sorted(set(c2.origins_mapped)),
        sorted(set(c2.shelters_mapped)),
        ov2,
        dt_s=60,
        cap_scale=cap_scale,
        edge_cap_vps=c2.edge_cap_vps,
        max_peel_rounds=20,
        verify_certificates=True,
        return_certificates=save_sample_cert,
    )
    print(
        f"  G_deg2 dt=60s: dem={fl60.total_demand_veh} clr={fl60.max_clearable_veh} "
        f"({100*fl60.clearance_frac_at_t0:.1f}%) pre_t0={fl60.pre_t0_advance_needed_s}s "
        f"minimax={fl60.minimax_advance_s}s ({fl60.minimax_advance_s/60:.1f}m) "
        f"solve={fl60.solve_s:.2f}s certs={fl60.verified_certificates_count} ok={fl60.all_certificates_valid}",
        flush=True,
    )

    saved_cert_files: list[str] = []
    if save_sample_cert and fl60.certificates:
        CERT_DIR.mkdir(parents=True, exist_ok=True)
        # Save the minimax binding cut certificate (or t0 max-flow cert) cleanly for standalone CLI verification
        chosen = fl60.certificates[1] if len(fl60.certificates) > 1 else fl60.certificates[0]
        # Keep file compact: only save full JSON if <= 2M arcs (e.g. Uiseong/Gangneung/Lahaina);
        # for Camp Fire (5.2M arcs) write a compact JSON with no whitespace (~80 MB? No, skip giant files in git!
        # Save compact Gangneung/Lahaina/Uljin certificates in results_exp16/sample_mincut_certificates/ < 5 MB!)
        if len(chosen["arcs"]) <= 300_000:
            cpath = CERT_DIR / f"cert_{fire_id}_cap{str(cap_scale).replace('.', 'p')}_dt60.json"
            with open(cpath, "w", encoding="utf-8") as fh:
                json.dump(chosen, fh, separators=(",", ":"))
            saved_cert_files.append(str(cpath.relative_to(ROOT)))

    # Map G_deg2_pruned flow outputs back to original node IDs
    L_flow_lex_orig: dict[int, int] = {}
    L_flow_adv_orig: dict[int, int] = {}
    bneck_orig: dict[int, str] = {}
    for o in origins:
        if o in c2.old_to_new_node:
            o2 = c2.old_to_new_node[o]
            L_flow_lex_orig[o] = int(fl60.origin_lex_leave_by_s.get(o2, -1))
            L_flow_adv_orig[o] = int(fl60.origin_lex_advance_s.get(o2, 0))
            bneck_orig[o] = str(fl60.origin_bottleneck_road.get(o2, "None (uncongested)"))

    # (3A-2) Exact HiGHS Max-Total-Slack LP at dt=60s on G_deg2_pruned
    lp60 = solve_max_total_slack_lp(
        c2.graph,
        sorted(set(c2.origins_mapped)),
        sorted(set(c2.shelters_mapped)),
        ov2,
        dt_s=60,
        cap_scale=cap_scale,
        edge_cap_vps=c2.edge_cap_vps,
        target_clearable_veh=fl60.max_clearable_veh,
    )
    print(
        f"  HiGHS Max-Slack LP dt=60s: status={lp60['status']} clr={lp60['cleared_veh']} "
        f"slack_veh_min={lp60['total_slack_veh_min']} wall={lp60['wall_s']}s",
        flush=True,
    )
    lp_mean_orig: dict[int, float] = {}
    lp_first_orig: dict[int, int] = {}
    if lp60.get("status") == "optimal":
        for o in origins:
            if o in c2.old_to_new_node:
                o2 = c2.old_to_new_node[o]
                if o2 in lp60["origin_mean_dep_s"]:
                    lp_mean_orig[o] = float(lp60["origin_mean_dep_s"][o2])
                if o2 in lp60["origin_first_dep_s"]:
                    lp_first_orig[o] = int(lp60["origin_first_dep_s"][o2])

    # (3A-3) Optional dt=10s refinement on G_deg2_pruned (exact t0 maxflow + minimax + stdlib cert)
    flow_dt10_rec: dict[str, Any] | None = None
    if run_dt10:
        fl10 = solve_joint_flow_leave_by(
            c2.graph,
            sorted(set(c2.origins_mapped)),
            sorted(set(c2.shelters_mapped)),
            ov2,
            dt_s=10,
            cap_scale=cap_scale,
            edge_cap_vps=c2.edge_cap_vps,
            max_peel_rounds=dt10_max_peel,
            verify_certificates=True,
            return_certificates=False,
        )
        print(
            f"  G_deg2 dt=10s: nodes={fl10.n_te_nodes} arcs={fl10.n_te_arcs} "
            f"clr={fl10.max_clearable_veh}/{fl10.total_demand_veh} pre_t0={fl10.pre_t0_advance_needed_s}s "
            f"minimax={fl10.minimax_advance_s}s ({fl10.minimax_advance_s/60:.1f}m) "
            f"solve={fl10.solve_s:.2f}s certs={fl10.verified_certificates_count} ok={fl10.all_certificates_valid}",
            flush=True,
        )
        flow_dt10_rec = {
            "dt_s": 10,
            "n_te_nodes": fl10.n_te_nodes,
            "n_te_arcs": fl10.n_te_arcs,
            "total_demand_veh": fl10.total_demand_veh,
            "max_clearable_veh": fl10.max_clearable_veh,
            "clearance_frac_at_t0": fl10.clearance_frac_at_t0,
            "pre_t0_advance_needed_s": fl10.pre_t0_advance_needed_s,
            "minimax_advance_s": fl10.minimax_advance_s,
            "bottleneck_roads": fl10.bottleneck_roads[:8],
            "all_round_bottleneck_roads": fl10.all_round_bottleneck_roads[:10],
            "n_flow_solves": fl10.n_flow_solves,
            "build_s": fl10.build_s,
            "solve_s": fl10.solve_s,
            "verified_certificates_count": fl10.verified_certificates_count,
            "all_certificates_valid": fl10.all_certificates_valid,
        }

    # (3A-4) Optional G_full vs G_deg2_pruned flow comparison at dt=60s (minimax + 1-round cut + stdlib cert)
    gfull_cmp_rec: dict[str, Any] | None = None
    if run_gfull_compare:
        # On large Uiseong G_full (~90s/solve), 1-round minimax takes ~11 solves; on Camp (~10s/solve) takes ~110s.
        # On Uiseong we run single t0 solve + minimax (max_peel_rounds=1, compute_pre_t0_if_deficit=False) if edges > 40000
        # so total stays fast, OR compare t0 max-flow + minimax cleanly!
        peel_gfull = 1
        fl_full = solve_joint_flow_leave_by(
            g,
            origins,
            shelters,
            origin_veh,
            dt_s=60,
            cap_scale=cap_scale,
            max_peel_rounds=peel_gfull,
            compute_pre_t0_if_deficit=False,
            verify_certificates=True,
            return_certificates=False,
        )
        print(
            f"  G_full dt=60s (cmp): nodes={fl_full.n_te_nodes} arcs={fl_full.n_te_arcs} "
            f"clr={fl_full.max_clearable_veh}/{fl_full.total_demand_veh} "
            f"minimax={fl_full.minimax_advance_s}s solve={fl_full.solve_s:.2f}s "
            f"certs={fl_full.verified_certificates_count} ok={fl_full.all_certificates_valid}",
            flush=True,
        )
        gfull_cmp_rec = {
            "dt_s": 60,
            "n_te_nodes": fl_full.n_te_nodes,
            "n_te_arcs": fl_full.n_te_arcs,
            "total_demand_veh": fl_full.total_demand_veh,
            "max_clearable_veh": fl_full.max_clearable_veh,
            "clearance_frac_at_t0": fl_full.clearance_frac_at_t0,
            "minimax_advance_s": fl_full.minimax_advance_s,
            "bottleneck_roads": fl_full.bottleneck_roads[:8],
            "n_flow_solves": fl_full.n_flow_solves,
            "build_s": fl_full.build_s,
            "solve_s": fl_full.solve_s,
            "solve_speedup_gdeg2_per_solve": round(
                (fl_full.solve_s / max(1, fl_full.n_flow_solves))
                / max(1e-9, fl60.solve_s / max(1, fl60.n_flow_solves)),
                2,
            ),
            "verified_certificates_count": fl_full.verified_certificates_count,
            "all_certificates_valid": fl_full.all_certificates_valid,
        }

    # (3B) & (3C) Hydrodynamic CTM leave-by (S1, S3, S4) + Closed-Loop CTM Physical Replay
    adapter = bundle["adapters"]["historical_oracle"]
    ctm_out = run_ctm_leave_by_and_replay(
        g=g,
        origins=origins,
        shelters=shelters,
        origin_pop=vpop,
        adapter=adapter,
        flow_leave_by_s=L_flow_lex_orig,
        t_mob_s=t_mob_s,
        occupancy=occ,
        cap_scale=cap_scale,
    )
    if ctm_out["max_mass_conservation_rel_err"] >= 1e-12:
        raise RuntimeError(
            f"Gate G2 MASS ERR on {fire_id} cap={cap_scale}: {ctm_out['max_mass_conservation_rel_err']}"
        )
    if ctm_out["fifo_violations_total"] != 0:
        raise RuntimeError(
            f"Gate G2 FIFO VIOLATION on {fire_id} cap={cap_scale}: {ctm_out['fifo_violations_total']}"
        )

    L_free = ctm_out["L_free_s"]
    L_s1 = ctm_out["L_CTM_S1_s"]
    L_s3 = ctm_out["L_CTM_S3_s"]
    L_s4_civ = ctm_out["L_CTM_S4_civ_s"]
    L_s4_van = ctm_out["L_CTM_S4_van_s"]

    # Camp Fire NIST TN 2252 comparison
    nist_cmp = None
    if fire_id == "camp_fire_2018":
        nist_cmp = _evaluate_camp_nist_anchors(snap, ctm_out["base_sims"])

    # Compute per-origin shift statistics across active unblocked-at-t=0 origins
    shifts_s1_s: list[int] = []
    shifts_s3_s: list[int] = []
    shifts_s4_civ_s: list[int] = []
    shifts_flow_s: list[int] = []
    recov_s3_vs_s1_s: list[int] = []
    s4_vs_s3_diff_s: list[int] = []
    s4_van_gain_vs_civ_s: list[int] = []
    n_s1_newly_blocked = 0
    n_s3_newly_blocked = 0

    village_rows: list[dict[str, Any]] = []
    for o in origins:
        if o in sh_set:
            continue
        lf = int(L_free.get(o, -1))
        l1 = int(L_s1.get(o, -1))
        l3 = int(L_s3.get(o, -1))
        l4c = int(L_s4_civ.get(o, -1))
        l4v = int(L_s4_van.get(o, -1))
        lfl = int(L_flow_lex_orig.get(o, -1))
        adv_fl = int(L_flow_adv_orig.get(o, 0))
        l_lp = lp_mean_orig.get(o)
        vm = snap.village_meta.get(o)
        pop_o = float(vpop.get(o, 0.0))
        veh_o = float(origin_veh.get(o, 0.0))

        if lf >= 0:
            if l1 >= 0:
                shifts_s1_s.append(max(0, lf - l1))
            else:
                n_s1_newly_blocked += 1
            if l3 >= 0:
                shifts_s3_s.append(max(0, lf - l3))
            else:
                n_s3_newly_blocked += 1
            if l4c >= 0:
                shifts_s4_civ_s.append(max(0, lf - l4c))
            if l1 >= 0 and l3 >= 0:
                recov_s3_vs_s1_s.append(l3 - l1)
            if l3 >= 0 and l4c >= 0:
                s4_vs_s3_diff_s.append(l4c - l3)
            if l4c >= 0 and l4v >= 0:
                s4_van_gain_vs_civ_s.append(l4v - l4c)
            if lfl >= 0:
                shifts_flow_s.append(max(0, adv_fl))

        min_earl_s1 = round((lf - l1) / 60.0, 1) if (lf >= 0 and l1 >= 0) else None
        min_earl_s3 = round((lf - l3) / 60.0, 1) if (lf >= 0 and l3 >= 0) else None
        min_earl_fl = round(adv_fl / 60.0, 1) if (lf >= 0 and lfl >= 0) else None
        min_rec_s3 = round((l3 - l1) / 60.0, 1) if (l1 >= 0 and l3 >= 0) else None

        village_rows.append({
            "fire_id": fire_id,
            "cap_scale": cap_scale,
            "origin_node": o,
            "village_or_neighborhood": vm.name if vm else f"Origin_{o}",
            "area": vm.area if vm else fire_id,
            "population": round(pop_o, 1),
            "vehicles": round(veh_o, 1),
            "issue_clock": issue_clock_str,
            "fire_arrival_s": vm.fire_arrival_s if vm else None,
            "leave_by_alone_s": lf,
            "leave_by_alone_clock": _fmt_clock(lf, h0, m0, tz),
            "leave_by_S1_ctm_s": l1,
            "leave_by_S1_ctm_clock": _fmt_clock(l1, h0, m0, tz),
            "leave_by_S3_ctm_s": l3,
            "leave_by_S3_ctm_clock": _fmt_clock(l3, h0, m0, tz),
            "leave_by_S4_civ_ctm_s": l4c,
            "leave_by_S4_civ_ctm_clock": _fmt_clock(l4c, h0, m0, tz),
            "leave_by_S4_van_ctm_s": l4v,
            "leave_by_S4_van_ctm_clock": _fmt_clock(l4v, h0, m0, tz),
            "leave_by_flow_lex_s": lfl,
            "leave_by_flow_lex_clock": _fmt_clock(lfl, h0, m0, tz),
            "leave_by_flow_maxslack_mean_s": round(l_lp, 1) if l_lp is not None and l_lp >= 0 else None,
            "leave_by_flow_maxslack_mean_clock": _fmt_clock(l_lp, h0, m0, tz) if l_lp is not None else "N/A",
            "minutes_earlier_S1_vs_alone": min_earl_s1,
            "minutes_earlier_S3_vs_alone": min_earl_s3,
            "minutes_earlier_flow_vs_alone": min_earl_fl,
            "minutes_recovered_S3_vs_S1": min_rec_s3,
            "controlling_bottleneck_road": bneck_orig.get(o, "None (uncongested)"),
        })

    print(
        f"  CTM shifts (med/p90/max min): S1={_summary_dist_min(shifts_s1_s)['median_min']}/"
        f"{_summary_dist_min(shifts_s1_s)['p90_min']}/{_summary_dist_min(shifts_s1_s)['max_min']}m, "
        f"S3={_summary_dist_min(shifts_s3_s)['median_min']}/{_summary_dist_min(shifts_s3_s)['p90_min']}/"
        f"{_summary_dist_min(shifts_s3_s)['max_min']}m, "
        f"S3-S1 recov(med/max)={_summary_dist_min(recov_s3_vs_s1_s)['median_min']}/"
        f"{_summary_dist_min(recov_s3_vs_s1_s)['max_min']}m | "
        f"Replays arrived: S1_free={ctm_out['replays']['S1_L_free']['arrived_veh']}, "
        f"S1_flow={ctm_out['replays']['S1_L_flow']['arrived_veh']}, "
        f"S1_CTM={ctm_out['replays']['S1_L_CTM']['arrived_veh']}, "
        f"S3_CTM={ctm_out['replays']['S3_L_CTM']['arrived_veh']}, "
        f"S4_CTM={ctm_out['replays']['S4_L_CTM']['arrived_veh']}",
        flush=True,
    )

    arm_summary = {
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "issue_clock": issue_clock_str,
        "cap_scale": cap_scale,
        "occupancy": occ,
        "t_mob_s": t_mob_s,
        "n_origins": len(origins),
        "n_shelters": len(shelters),
        "total_population": round(float(sum(vpop.values())), 1),
        "total_active_vehicles": round(float(sum(origin_veh.values())), 1),
        "g_deg2_pruned_stats": c2.stats,
        "flow_dt60_g_deg2": {
            "dt_s": 60,
            "n_te_nodes": fl60.n_te_nodes,
            "n_te_arcs": fl60.n_te_arcs,
            "total_demand_veh": fl60.total_demand_veh,
            "max_clearable_veh": fl60.max_clearable_veh,
            "clearance_frac_at_t0": fl60.clearance_frac_at_t0,
            "pre_t0_advance_needed_s": fl60.pre_t0_advance_needed_s,
            "minimax_advance_s": fl60.minimax_advance_s,
            "minimax_advance_min": round(fl60.minimax_advance_s / 60.0, 2),
            "bottleneck_roads_minimax_cut": fl60.bottleneck_roads[:10],
            "bottleneck_roads_all_peel_rounds": fl60.all_round_bottleneck_roads[:15],
            "n_flow_solves": fl60.n_flow_solves,
            "build_s": fl60.build_s,
            "solve_s": fl60.solve_s,
            "verified_certificates_count": fl60.verified_certificates_count,
            "all_certificates_valid": fl60.all_certificates_valid,
            "saved_sample_certificates": saved_cert_files,
        },
        "flow_max_total_slack_lp_dt60": {
            "status": lp60.get("status"),
            "cleared_veh": lp60.get("cleared_veh"),
            "total_slack_veh_min": lp60.get("total_slack_veh_min"),
            "n_lp_vars": lp60.get("n_lp_vars"),
            "n_lp_eq": lp60.get("n_lp_eq"),
            "wall_s": lp60.get("wall_s"),
        },
        "flow_dt10_g_deg2": flow_dt10_rec,
        "flow_dt60_g_full_comparison": gfull_cmp_rec,
        "leave_by_shift_distributions": {
            "flow_lex_advance_min": _summary_dist_min(shifts_flow_s),
            "ctm_S1_shift_vs_alone_min": _summary_dist_min(shifts_s1_s),
            "ctm_S3_shift_vs_alone_min": _summary_dist_min(shifts_s3_s),
            "ctm_S4_civ_shift_vs_alone_min": _summary_dist_min(shifts_s4_civ_s),
            "ctm_S3_margin_recovered_vs_S1_min": _summary_dist_min(recov_s3_vs_s1_s),
            "ctm_S4_civ_minus_S3_min": _summary_dist_min(s4_vs_s3_diff_s),
            "ctm_S4_van_minus_civ_min": _summary_dist_min(s4_van_gain_vs_civ_s),
            "origins_newly_blocked_under_S1": n_s1_newly_blocked,
            "origins_newly_blocked_under_S3": n_s3_newly_blocked,
        },
        "ctm_baselines": ctm_out["baselines"],
        "ctm_closed_loop_replays": ctm_out["replays"],
        "gate_g2_ctm_max_mass_err": ctm_out["max_mass_conservation_rel_err"],
        "gate_g2_ctm_fifo_violations": ctm_out["fifo_violations_total"],
        "camp_nist_tn2252_comparison": nist_cmp,
    }
    return arm_summary, village_rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fire", type=str, default=None, help="Run a single fire only (debug)")
    args = parser.parse_args()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    t_start = time.perf_counter()

    # Exact pre-registered schedule:
    # - Deep dives: Camp Fire (cap_scale=1.0 & 0.76, dt=10s & 60s, G_full cmp at cap=1.0),
    #               Uiseong 2025 (cap_scale=1.0, dt=10s & 60s)
    # - Summary extension: all 5 remaining Exp 13 fires (dt=60s + dt=10s on Lahaina/Uljin/Gangneung + G_full cmp on compact fires)
    arms_spec = [
        ("camp_fire_2018", 1.0, True, 1, True, False),
        ("camp_fire_2018", 0.76, True, 1, False, False),
        ("uiseong_yeongdeok_2025", 1.0, True, 5, False, False),
        ("lahaina_2023", 1.0, True, 5, True, True),
        ("uljin_samcheok_2022", 1.0, True, 5, True, True),
        ("gangneung_2023", 1.0, True, 5, True, True),
        ("palisades_2025", 1.0, False, 1, False, False),
        ("eaton_2025", 1.0, False, 1, False, False),
    ]
    if args.fire:
        arms_spec = [a for a in arms_spec if a[0] == args.fire]

    arm_results: dict[str, Any] = {}
    all_village_rows: list[dict[str, Any]] = []
    for fid, cscale, do10, p10, do_full, save_cert in arms_spec:
        key = f"{fid}_cap{str(cscale).replace('.', 'p')}"
        res, vrows = run_fire_arm(
            fid,
            cap_scale=cscale,
            run_dt10=do10,
            dt10_max_peel=p10,
            run_gfull_compare=do_full,
            save_sample_cert=save_cert,
        )
        arm_results[key] = res
        all_village_rows.extend(vrows)
        # Incremental checkpoint save after every arm so progress is always preserved!
        ckpt_path = RESULTS_DIR / "summary_step3_traffic_leave_by.json"
        save_json(
            ckpt_path,
            {
                "experiment": "exp16_step3_shared_traffic_leave_by_shift",
                "generated_utc": utc_now_iso(),
                "disclaimer": "All outputs are model outputs on reconstructed fire timing in simulated scenarios.",
                "hardware": {
                    "platform": platform.platform(),
                    "machine": platform.machine(),
                    "python": platform.python_version(),
                    "threads_pinned": 1,
                },
                "gate_g2_all_certificates_valid": all(
                    a["flow_dt60_g_deg2"]["all_certificates_valid"]
                    and (a["flow_dt10_g_deg2"] is None or a["flow_dt10_g_deg2"]["all_certificates_valid"])
                    and (a["flow_dt60_g_full_comparison"] is None or a["flow_dt60_g_full_comparison"]["all_certificates_valid"])
                    for a in arm_results.values()
                ),
                "gate_g2_all_ctm_invariants_passed": all(
                    a["gate_g2_ctm_max_mass_err"] < 1e-12 and a["gate_g2_ctm_fifo_violations"] == 0
                    for a in arm_results.values()
                ),
                "total_wall_s": round(time.perf_counter() - t_start, 2),
                "arms": arm_results,
            },
        )

    # Export clean CSV table of village/neighborhood clock-time examples
    csv_path = RESULTS_DIR / "village_clock_time_examples.csv"
    if all_village_rows:
        fieldnames = list(all_village_rows[0].keys())
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(all_village_rows)
        print(f"\n[Step 3] Saved {csv_path} ({len(all_village_rows)} village rows)")

    print(f"[Step 3] Completed all {len(arm_results)} arms in {time.perf_counter() - t_start:.1f}s")


if __name__ == "__main__":
    main()
