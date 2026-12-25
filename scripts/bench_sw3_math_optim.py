#!/usr/bin/env python3
"""Frozen Sub-Swarm 3 Benchmark Harness (1-Core, Alternating N=5, Zero-Noise Contract).

Measures all four core mathematical optimization targets across all 7 unified fires
(Camp Fire 2018, Palisades 2025, Eaton 2025, Lahaina 2023, Uiseong-Andong 2025,
Uljin-Samcheok 2022, Gangneung 2023):
  1. `glift_reachability`:
       - Coupled `C4_AMR_Graph` 1-core live routing + leave-by latency (ms) and exact drift vs Ref_Full.
       - Full-graph `G_lift` (`B=10`) reverse routing + backward leave-by latency (ms) and exact drift.
  2. `dynamic_flows`:
       - Exact time-expanded Dynamic Max-Flow / Min-Cut, Earliest-Arrival Flow (EAF),
         Quickest Transshipment, and UE vs SO staging spillback reduction + stdlib certificate verification.
  3. `td_milp_rescue`:
       - Exact TD-MILP assisted rescue (`solve_milp_deadline_rescue`) across all 7 fires (`F=4`)
         and urban large-origin tail (`eaton_2025`, `palisades_2025`, `F in {2, 4, 8}`), checking
         median/max runtime (s), total rescues (`>= 100%` baseline), `0` entrapments, and
         100% standalone stdlib edge-by-edge certificate verification.
  4. `compact_safe_bound`:
       - Compact-map joint flow safe-bound ratio (`JF_compact / JF_ref_deg2` and `JF_compact / JF_ref_raw`)
         across all 7 fires, verifying `ratio <= 1.0000` on 7/7 fires + stdlib certificates.

Frozen before any optimization commit per `playbooks/hillclimb.md` and `skills/benchmark-checklist`.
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
import importlib
import json
import math
import pickle
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp13_unified_benchmark import (  # noqa: E402
    ALL_SEVEN_FIRES,
    load_exp13_fire_bundle,
    make_exp13_locked_router_config,
)
from src.corridor_lift_router import (  # noqa: E402
    CorridorLiftConfig,
    bucket_layered_backward_leave_by,
    bucket_layered_reverse_routing_tree,
    build_corridor_lifted_graph,
)
from src.dynamic_router import (  # noqa: E402
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    run_strategy_simulation,
    solve_milp_deadline_rescue,
)
from src.exp16_reachability_and_traffic_shift import (  # noqa: E402
    _TimeExpandedFlowBuilder,
    contract_degree2_lossless,
)
from src.exp17_dual_map_coupling import (  # noqa: E402
    solve_exact_full_leave_by,
)
from src.exp18_adaptive_multiepoch_synthesis import (  # noqa: E402
    AdaptiveDualMapRouter,
    build_exp18_ablation_arms,
    solve_exp18_dual_map_leave_by,
    solve_exp18_joint_flow,
)
from src.fleet import FleetConfig  # noqa: E402
from src.fleet_milp import verify_td_trips_valid  # noqa: E402
from src.model import DynamicGraph  # noqa: E402

DEFAULT_FIXTURE_DIR = Path(
    "/Users/jp/.gemini/antigravity/brain/746ec8b8-ae4f-454f-bb4f-ff8f39a1e5ca/scratch/sw3_milp_fixtures"
)
URBAN_TAIL_FIRES: tuple[str, ...] = ("eaton_2025", "palisades_2025")


def _try_import(mod_name: str, attr_name: str) -> Callable[..., Any] | None:
    try:
        mod = importlib.import_module(mod_name)
        return getattr(mod, attr_name, None)
    except Exception:
        return None


def _shallow_graph_with_H(g: DynamicGraph, H_new: int) -> DynamicGraph:
    g2 = DynamicGraph.__new__(DynamicGraph)
    g2.__dict__.update(g.__dict__)
    g2.H = min(int(g.H), int(H_new))
    return g2


def _alternating_time(
    fn_a: Callable[[], Any] | None,
    fn_b: Callable[[], Any] | None,
    n_repeats: int,
) -> tuple[list[float], list[float], Any, Any]:
    """Run warm-up + N alternating (A, B, A, B, ...) timings to eliminate drift/cache bias."""
    res_a = fn_a() if fn_a is not None else None
    res_b = fn_b() if fn_b is not None else None

    times_a: list[float] = []
    times_b: list[float] = []
    for _ in range(max(1, int(n_repeats))):
        if fn_a is not None:
            t0 = time.perf_counter()
            res_a = fn_a()
            times_a.append(time.perf_counter() - t0)
        if fn_b is not None:
            t1 = time.perf_counter()
            res_b = fn_b()
            times_b.append(time.perf_counter() - t1)
    return times_a, times_b, res_a, res_b


def _stats_ms(times_s: Sequence[float]) -> dict[str, float]:
    arr = np.asarray(times_s, dtype=float) * 1000.0
    return {
        "n": int(len(arr)),
        "median_ms": round(float(np.median(arr)), 3),
        "min_ms": round(float(np.min(arr)), 3),
        "max_ms": round(float(np.max(arr)), 3),
    }


def _stats_s(times_s: Sequence[float]) -> dict[str, float]:
    arr = np.asarray(times_s, dtype=float)
    return {
        "n": int(len(arr)),
        "median_s": round(float(np.median(arr)), 4),
        "min_s": round(float(np.min(arr)), 4),
        "max_s": round(float(np.max(arr)), 4),
    }


def _load_fire_context(fire_id: str) -> dict[str, Any]:
    b = load_exp13_fire_bundle(fire_id)
    snap = b["snap"]
    g = snap.graph
    sh_list = sorted(set(snap.task.shelters))
    sh_set = set(sh_list)
    occ = float(b["occupancy"])
    vpop = b["vpop"]
    origin_veh = {int(o): max(1.0, float(p) / occ) for o, p in vpop.items() if p > 0 and o not in sh_set}
    origins = sorted(origin_veh.keys())
    cfg = make_exp13_locked_router_config(t_mob_s=int(b["t_mob_s"]), occupancy=occ)
    corridors = enumerate_exit_corridors(g, origins, sh_list, max_corridors=cfg.max_corridors)
    return {
        "fire_id": fire_id,
        "bundle": b,
        "snap": snap,
        "g": g,
        "sh_list": sh_list,
        "sh_set": sh_set,
        "vpop": vpop,
        "origin_veh": origin_veh,
        "origins": origins,
        "cfg": cfg,
        "corridors": corridors,
    }


def _load_or_build_milp_fixture(ctx: dict[str, Any], fixture_dir: Path) -> dict[str, Any]:
    fixture_dir.mkdir(parents=True, exist_ok=True)
    fid = ctx["fire_id"]
    p = fixture_dir / f"{fid}__oracle_s3_s4.pkl"
    if p.exists() and p.stat().st_size > 100:
        with p.open("rb") as f:
            return pickle.load(f)

    g = ctx["g"]
    cfg = ctx["cfg"]
    sh_list = ctx["sh_list"]
    corridors = ctx["corridors"]
    origin_veh = ctx["origin_veh"]
    ctm = build_shared_dynamic_ctm_network(
        g, origin_veh, sh_list, corridors, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]
    stream = ctx["bundle"]["adapters"]["historical_oracle"].evaluate_stream(g, ticks)
    res_s3 = run_strategy_simulation(
        g, ctx["vpop"], sh_list, stream,
        strategy="S3", shared_ctm=ctm, corridors=corridors,
        origin_fire_s=ctx["bundle"].get("origin_fire_s"), cfg=cfg,
    )
    res_s4 = run_strategy_simulation(
        g, ctx["vpop"], sh_list, stream,
        strategy="S4", shared_ctm=ctm, corridors=corridors,
        origin_fire_s=ctx["bundle"].get("origin_fire_s"), cfg=cfg,
    )
    g_van_s3 = build_van_passable_graph(g, stream, allow_thermal_van_corridors=False)
    g_van_s4 = build_van_passable_graph(g, stream, allow_thermal_van_corridors=True)
    fix = {
        "fire_id": fid,
        "g_van_s3": g_van_s3,
        "d_td_van_s3": res_s3.d_td_van,
        "g_van_s4": g_van_s4,
        "d_td_van_s4": res_s4.d_td_van,
        "hz_t1800": stream.get(1800.0, stream[ticks[min(6, len(ticks) - 1)]]),
    }
    tmp = p.with_suffix(".pkl.tmp")
    with tmp.open("wb") as f:
        pickle.dump(fix, f, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(p)
    return fix


def run_bench_glift_reachability(
    fires: Sequence[str],
    ctxs: dict[str, dict[str, Any]],
    fixtures: dict[str, dict[str, Any]],
    *,
    mode: str,
    n_repeats: int,
) -> dict[str, Any]:
    sw3_coupled_cls = _try_import("src.sw3_reachability_accelerator", "SW3CoupledReachabilityRunner")
    sw3_glift_cls = _try_import("src.sw3_reachability_accelerator", "SW3FastCorridorLift")

    per_fire: dict[str, Any] = {}
    errors = 0

    for fid in fires:
        ctx = ctxs[fid]
        g = ctx["g"]
        sh_list = ctx["sh_list"]
        origins = ctx["origins"]
        origin_veh = ctx["origin_veh"]
        corridors = ctx["corridors"]
        cfg = ctx["cfg"]
        hz_s = fixtures[fid]["hz_t1800"]

        bundles = build_exp18_ablation_arms(
            g, origin_veh, sh_list, depots=[ctx["snap"].task.depot], corridors=corridors
        )
        c4_bundle = bundles["C4_AMR_Graph"]
        lb_full_ref, _, _ = solve_exact_full_leave_by(g, sh_list)

        # (A) Coupled C4_AMR_Graph live tick (routing + dual-map leave-by)
        base_router = AdaptiveDualMapRouter(
            c4_bundle, origin_veh, strategy="S4", detail_corridors=corridors, cfg=cfg
        )
        base_router.compute_routing_update(0.0, hz_s)
        tick_seq = [1800.0]

        def _run_coupled_base() -> Any:
            t_ev = tick_seq[0]
            rep = base_router.compute_routing_update(t_ev, hz_s)
            lb = solve_exp18_dual_map_leave_by(c4_bundle, origins, hazard_states=hz_s, t_eval_s=t_ev)
            return rep, lb

        fn_coupled_sw3 = None
        if mode in ("compare", "sw3") and sw3_coupled_cls is not None:
            sw3_runner = sw3_coupled_cls(c4_bundle, origin_veh, corridors=corridors, cfg=cfg)
            sw3_runner.warmup(hz_s)

            def _run_coupled_sw3() -> Any:
                return sw3_runner.run_tick(tick_seq[0], hz_s)

            fn_coupled_sw3 = _run_coupled_sw3

        t_cb, t_cs, res_cb, res_cs = _alternating_time(
            _run_coupled_base, fn_coupled_sw3, n_repeats
        )

        # Verify coupled drift & unsafe overestimates
        _, lb_base = res_cb
        unsafe_base = sum(
            1 for o in origins if lb_full_ref[o] >= 0 and lb_base.node_leave_by[o] > lb_full_ref[o]
        )
        coupled_drift = 0.0
        unsafe_sw3 = 0
        if res_cs is not None:
            _, lb_sw3 = res_cs
            diffs = [abs(int(lb_sw3.node_leave_by[o]) - int(lb_base.node_leave_by[o])) for o in origins]
            coupled_drift = float(max(diffs, default=0))
            unsafe_sw3 = sum(
                1 for o in origins if lb_full_ref[o] >= 0 and lb_sw3.node_leave_by[o] > lb_full_ref[o]
            )
            if coupled_drift > 0.0 or unsafe_sw3 > 0:
                errors += 1

        # (B) Full-graph G_lift (B=10) reverse routing + backward leave-by
        lifted = build_corridor_lifted_graph(g, corridors=corridors)
        gl_cfg = CorridorLiftConfig(n_risk_buckets=10)
        edge_t = np.maximum(1.0, np.asarray(g.D, dtype=float))
        d_td_s3 = fixtures[fid]["d_td_van_s3"]

        def _run_glift_base() -> Any:
            rev = bucket_layered_reverse_routing_tree(
                lifted, sh_list, edge_t, hz_s, cfg=gl_cfg, origins=origins
            )
            bw = bucket_layered_backward_leave_by(
                lifted, sh_list, d_td_s3, hz_s, cfg=gl_cfg, t_eval_s=1800.0
            )
            return rev, bw

        fn_glift_sw3 = None
        if mode in ("compare", "sw3") and sw3_glift_cls is not None:
            sw3_gl = sw3_glift_cls(lifted, sh_list, gl_cfg)

            def _run_glift_sw3() -> Any:
                rev = sw3_gl.reverse_routing_tree(edge_t, hz_s, origins=origins)
                bw = sw3_gl.backward_leave_by(d_td_s3, hz_s, t_eval_s=1800.0)
                return rev, bw

            fn_glift_sw3 = _run_glift_sw3

        t_gb, t_gs, res_gb, res_gs = _alternating_time(
            _run_glift_base, fn_glift_sw3, n_repeats
        )

        glift_cost_drift = 0.0
        glift_lb_drift = 0.0
        work_base = int(res_gb[0].states_settled + res_gb[1].states_settled)
        work_sw3 = 0
        if res_gs is not None:
            rev_b, bw_b = res_gb
            rev_s, bw_s = res_gs
            work_sw3 = int(rev_s.states_settled + bw_s.states_settled)
            for o in origins:
                cb = rev_b.node_best_route_cost.get(o)
                cs = rev_s.node_best_route_cost.get(o)
                if (cb is None) != (cs is None):
                    glift_cost_drift = math.inf
                elif cb is not None and cs is not None:
                    glift_cost_drift = max(glift_cost_drift, abs(cb[0] - cs[0]))
                glift_lb_drift = max(
                    glift_lb_drift, abs(float(bw_b.node_max_leave_by[o] - bw_s.node_max_leave_by[o]))
                )
            if glift_cost_drift > 1.0e-6 or glift_lb_drift > 0.0:
                errors += 1

        per_fire[fid] = {
            "n_edges": g.n_edges,
            "n_origins": len(origins),
            "coupled_base": _stats_ms(t_cb),
            "coupled_sw3": _stats_ms(t_cs) if t_cs else None,
            "coupled_drift_s": coupled_drift,
            "coupled_unsafe_base": unsafe_base,
            "coupled_unsafe_sw3": unsafe_sw3,
            "glift_base": _stats_ms(t_gb),
            "glift_sw3": _stats_ms(t_gs) if t_gs else None,
            "glift_work_base": work_base,
            "glift_work_sw3": work_sw3,
            "glift_cost_drift": glift_cost_drift,
            "glift_lb_drift_s": glift_lb_drift,
        }

    cb_meds = [v["coupled_base"]["median_ms"] for v in per_fire.values()]
    gb_meds = [v["glift_base"]["median_ms"] for v in per_fire.values()]
    cs_meds = [v["coupled_sw3"]["median_ms"] for v in per_fire.values() if v["coupled_sw3"] is not None]
    gs_meds = [v["glift_sw3"]["median_ms"] for v in per_fire.values() if v["glift_sw3"] is not None]

    return {
        "errors": errors,
        "summary": {
            "coupled_base_median_ms": round(float(np.median(cb_meds)), 3),
            "coupled_base_max_ms": round(float(np.max(cb_meds)), 3),
            "coupled_sw3_median_ms": round(float(np.median(cs_meds)), 3) if cs_meds else None,
            "coupled_sw3_max_ms": round(float(np.max(cs_meds)), 3) if cs_meds else None,
            "glift_base_median_ms": round(float(np.median(gb_meds)), 3),
            "glift_base_max_ms": round(float(np.max(gb_meds)), 3),
            "glift_sw3_median_ms": round(float(np.median(gs_meds)), 3) if gs_meds else None,
            "glift_sw3_max_ms": round(float(np.max(gs_meds)), 3) if gs_meds else None,
            "max_coupled_drift_s": max(v["coupled_drift_s"] for v in per_fire.values()),
            "max_glift_cost_drift": max(v["glift_cost_drift"] for v in per_fire.values()),
            "max_glift_lb_drift_s": max(v["glift_lb_drift_s"] for v in per_fire.values()),
        },
        "per_fire": per_fire,
    }


def run_bench_dynamic_flows_and_safe_bound(
    fires: Sequence[str],
    ctxs: dict[str, dict[str, Any]],
    *,
    mode: str,
    n_repeats: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    sw3_flow_fn = _try_import("src.sw3_dynamic_flows", "solve_sw3_dynamic_flow_suite")
    sw3_safe_fn = _try_import("src.sw3_safe_compact_flow", "solve_certified_safe_compact_flow")
    sw3_verify_flow = _try_import("scripts.verify_sw3_certificate", "verify_sw3_certificate")

    df_per_fire: dict[str, Any] = {}
    sb_per_fire: dict[str, Any] = {}
    df_errors = 0
    sb_errors = 0

    for fid in fires:
        ctx = ctxs[fid]
        g = ctx["g"]
        sh_list = ctx["sh_list"]
        origins = ctx["origins"]
        origin_veh = ctx["origin_veh"]
        corridors = ctx["corridors"]

        # Lossless degree-2 contracted reference (eliminates per-sub-edge ceil(3.8s/60s) inflation)
        c_res = contract_degree2_lossless(g, origins, sh_list, depots=[ctx["snap"].task.depot])
        g_deg2 = _shallow_graph_with_H(c_res.graph, 7200)
        sh_deg2 = [c_res.old_to_new_node[s] for s in sh_list if s in c_res.old_to_new_node]
        orig_deg2 = {c_res.old_to_new_node[o]: d for o, d in origin_veh.items() if o in c_res.old_to_new_node}
        orig_deg2_list = sorted(orig_deg2.keys())

        # Tuned Cython CSR Dinic baseline from Exp 16 (`_TimeExpandedFlowBuilder`, dt=60s, H=7200s)
        def _run_df_base() -> Any:
            builder = _TimeExpandedFlowBuilder(
                g_deg2, orig_deg2_list, sh_deg2, orig_deg2,
                dt_s=60, edge_cap_vps=c_res.edge_cap_vps,
            )
            rel0 = {o: 0 for o in builder.orig_dem_int}
            f_u, _, _ = builder.solve_for_release_steps(rel0, extract_cut=True, build_certificate=False)
            return float(f_u) / float(builder.flow_scale)

        fn_df_sw3 = None
        if mode in ("compare", "sw3") and sw3_flow_fn is not None:
            def _run_df_sw3() -> Any:
                return sw3_flow_fn(
                    g_deg2, orig_deg2, sh_deg2,
                    edge_cap_vps=c_res.edge_cap_vps,
                    dt_s=60, H_flow_s=7200,
                    label=f"{fid}_deg2_sw3",
                )
            fn_df_sw3 = _run_df_sw3

        t_dfb, t_dfs, res_dfb_veh, res_dfs = _alternating_time(_run_df_base, fn_df_sw3, n_repeats)

        certs_ok = 0
        certs_tot = 0
        flow_match_err = 0.0
        eaf_wall_ms = None
        qt_wall_ms = None
        ue_vs_so_red = None
        if res_dfs is not None:
            flow_match_err = abs(float(res_dfs["max_flow_veh"]) - float(res_dfb_veh))
            if flow_match_err > 1.0:
                df_errors += 1
            eaf_wall_ms = res_dfs.get("eaf_wall_ms")
            qt_wall_ms = res_dfs.get("quickest_transshipment_wall_ms")
            ue_vs_so_red = res_dfs.get("ue_vs_so_spillback_reduction_pct")
            for cert in res_dfs.get("certificates", ()):
                certs_tot += 1
                if sw3_verify_flow is not None:
                    ok_c, _ = sw3_verify_flow(cert)
                    if ok_c:
                        certs_ok += 1
                    else:
                        df_errors += 1
                else:
                    df_errors += 1

        df_per_fire[fid] = {
            "ref_deg2_nodes": g_deg2.n_nodes,
            "ref_deg2_edges": g_deg2.n_edges,
            "base_flow_veh": round(float(res_dfb_veh), 2),
            "base_timing": _stats_ms(t_dfb),
            "sw3_timing": _stats_ms(t_dfs) if t_dfs else None,
            "sw3_flow_veh": res_dfs["max_flow_veh"] if res_dfs else None,
            "flow_match_err_veh": round(flow_match_err, 4),
            "eaf_wall_ms": eaf_wall_ms,
            "quickest_transshipment_wall_ms": qt_wall_ms,
            "ue_vs_so_spillback_reduction_pct": ue_vs_so_red,
            "certs_verified": certs_ok,
            "certs_total": certs_tot,
        }

        # Compact-Map Safe-Bound Ratio (Exp 18 C4_AMR_Graph baseline vs SW3 Certified Safe Bound)
        bundles = build_exp18_ablation_arms(
            g, origin_veh, sh_list, depots=[ctx["snap"].task.depot], corridors=corridors
        )
        c4_bundle = bundles["C4_AMR_Graph"]
        jf_c4_base = solve_exp18_joint_flow(c4_bundle, origin_veh, dt_s=60, H_flow_s=7200)
        ratio_base_deg2 = round(jf_c4_base.max_clearable_veh / max(1.0, float(res_dfb_veh)), 4)

        sw3_sb_res = None
        ratio_sw3_deg2 = None
        sb_cert_ok = None
        if mode in ("compare", "sw3") and sw3_safe_fn is not None:
            sw3_sb_res = sw3_safe_fn(
                c4_bundle, origin_veh, dt_s=60, H_flow_s=7200, build_certificate=True
            )
            ratio_sw3_deg2 = round(
                float(sw3_sb_res["max_clearable_veh"]) / max(1.0, float(res_dfb_veh)), 4
            )
            if ratio_sw3_deg2 > 1.0001:
                sb_errors += 1
            if sw3_verify_flow is not None and sw3_sb_res.get("certificate") is not None:
                sb_cert_ok, _ = sw3_verify_flow(sw3_sb_res["certificate"])
                if not sb_cert_ok:
                    sb_errors += 1

        sb_per_fire[fid] = {
            "ref_deg2_flow_veh": round(float(res_dfb_veh), 2),
            "base_c4_flow_veh": jf_c4_base.max_clearable_veh,
            "base_ratio_vs_deg2": ratio_base_deg2,
            "base_violates_gt_1": bool(ratio_base_deg2 > 1.0001),
            "sw3_safe_flow_veh": sw3_sb_res["max_clearable_veh"] if sw3_sb_res else None,
            "sw3_ratio_vs_deg2": ratio_sw3_deg2,
            "sw3_violates_gt_1": bool(ratio_sw3_deg2 > 1.0001) if ratio_sw3_deg2 is not None else None,
            "sw3_cert_ok": sb_cert_ok,
            "sw3_wall_ms": sw3_sb_res.get("wall_ms") if sw3_sb_res else None,
        }

    df_out = {
        "errors": df_errors,
        "summary": {
            "base_median_ms": round(float(np.median([v["base_timing"]["median_ms"] for v in df_per_fire.values()])), 3),
            "base_max_ms": round(float(np.max([v["base_timing"]["median_ms"] for v in df_per_fire.values()])), 3),
            "sw3_median_ms": round(float(np.median([v["sw3_timing"]["median_ms"] for v in df_per_fire.values() if v["sw3_timing"]])), 3) if any(v["sw3_timing"] for v in df_per_fire.values()) else None,
            "sw3_max_ms": round(float(np.max([v["sw3_timing"]["median_ms"] for v in df_per_fire.values() if v["sw3_timing"]])), 3) if any(v["sw3_timing"] for v in df_per_fire.values()) else None,
            "total_certs_verified": sum(v["certs_verified"] for v in df_per_fire.values()),
            "total_certs": sum(v["certs_total"] for v in df_per_fire.values()),
        },
        "per_fire": df_per_fire,
    }
    sb_out = {
        "errors": sb_errors,
        "summary": {
            "base_max_ratio_vs_deg2": max(v["base_ratio_vs_deg2"] for v in sb_per_fire.values()),
            "base_n_violations": sum(1 for v in sb_per_fire.values() if v["base_violates_gt_1"]),
            "sw3_max_ratio_vs_deg2": max((v["sw3_ratio_vs_deg2"] for v in sb_per_fire.values() if v["sw3_ratio_vs_deg2"] is not None), default=None),
            "sw3_n_violations": sum(1 for v in sb_per_fire.values() if v["sw3_violates_gt_1"]) if any(v["sw3_ratio_vs_deg2"] is not None for v in sb_per_fire.values()) else None,
        },
        "per_fire": sb_per_fire,
    }
    return df_out, sb_out


def run_bench_td_milp(
    fires: Sequence[str],
    ctxs: dict[str, dict[str, Any]],
    fixtures: dict[str, dict[str, Any]],
    *,
    mode: str,
    n_repeats: int,
    urban_fs: Sequence[int] = (2, 4, 8),
) -> dict[str, Any]:
    sw3_milp_fn = _try_import("src.sw3_milp_accelerator", "solve_milp_deadline_rescue_fast")
    sw3_build_cert = _try_import("src.sw3_milp_accelerator", "build_milp_rescue_certificate")
    sw3_verify = _try_import("scripts.verify_sw3_certificate", "verify_sw3_certificate")

    cases: list[tuple[str, int, str]] = []
    for fid in fires:
        if fid in URBAN_TAIL_FIRES:
            for F in urban_fs:
                cases.append((fid, int(F), "S3"))
        else:
            cases.append((fid, 4, "S3"))

    results: dict[str, Any] = {}
    errors = 0
    certs_ok = 0
    certs_tot = 0

    for fid, F, strat in cases:
        ctx = ctxs[fid]
        snap = ctx["snap"]
        fix = fixtures[fid]
        g_van = fix["g_van_s3"] if strat == "S3" else fix["g_van_s4"]
        d_td_van = fix["d_td_van_s3"] if strat == "S3" else fix["d_td_van_s4"]
        fcfg = FleetConfig(F=F, C_van=8, tau_load=600, shelter_constrained=False, K=0)
        key = f"{fid}__F{F}_{strat}"

        def _run_base() -> Any:
            return solve_milp_deadline_rescue(snap, g_van, d_td_van, fleet_cfg=fcfg)

        fn_sw3 = None
        if mode in ("compare", "sw3") and sw3_milp_fn is not None:
            def _run_sw3() -> Any:
                return sw3_milp_fn(snap, g_van, d_td_van, fleet_cfg=fcfg)
            fn_sw3 = _run_sw3

        # Run alternating repeats (use n_repeats=1 on base if slow? NO: strictly alternating n_repeats!)
        t_b, t_s, res_b, res_s = _alternating_time(_run_base, fn_sw3, n_repeats)

        # Independent physical trip validation
        depot_by_van = {f: int(snap.task.depot) for f in range(F)}
        demands_by_v = {
            int(v): int(snap.village_meta[int(v)].demand_residents)
            for v in snap.task.villages
            if int(v) in snap.village_meta and snap.village_meta[int(v)].demand_residents > 0
        }
        ok_b, errs_b = verify_td_trips_valid(
            g_van, d_td_van, res_b.certified_trips,
            tau_load=int(fcfg.tau_load), C_van=int(fcfg.C_van),
            depot_by_van=depot_by_van, depot_ready_t=int(snap.task.depot_ready_t),
            village_demands=demands_by_v,
        )
        if not ok_b or res_b.van_entrapments != 0:
            errors += 1

        sw3_ok = None
        sw3_cert_ok = None
        opt_loss = None
        if res_s is not None:
            sw3_ok, errs_s = verify_td_trips_valid(
                g_van, d_td_van, res_s.certified_trips,
                tau_load=int(fcfg.tau_load), C_van=int(fcfg.C_van),
                depot_by_van=depot_by_van, depot_ready_t=int(snap.task.depot_ready_t),
                village_demands=demands_by_v,
            )
            opt_loss = max(0, int(res_b.residents_transported) - int(res_s.residents_transported))
            if (not sw3_ok) or res_s.van_entrapments != 0 or opt_loss > 0:
                errors += 1
            if sw3_build_cert is not None and sw3_verify is not None:
                cert = sw3_build_cert(snap, g_van, d_td_van, fcfg, res_s, label=key)
                certs_tot += 1
                sw3_cert_ok, _ = sw3_verify(cert)
                if sw3_cert_ok:
                    certs_ok += 1
                else:
                    errors += 1

        results[key] = {
            "fire_id": fid,
            "F": F,
            "strategy": strat,
            "n_origins": len(demands_by_v),
            "base_timing": _stats_s(t_b),
            "base_residents": int(res_b.residents_transported),
            "base_trips": int(res_b.trips_completed),
            "base_entrapments": int(res_b.van_entrapments),
            "base_valid": bool(ok_b),
            "sw3_timing": _stats_s(t_s) if t_s else None,
            "sw3_residents": int(res_s.residents_transported) if res_s is not None else None,
            "sw3_trips": int(res_s.trips_completed) if res_s is not None else None,
            "sw3_entrapments": int(res_s.van_entrapments) if res_s is not None else None,
            "sw3_valid": sw3_ok,
            "sw3_stdlib_cert_ok": sw3_cert_ok,
            "optimality_loss_residents": opt_loss,
        }

    b_meds = [v["base_timing"]["median_s"] for v in results.values()]
    s_meds = [v["sw3_timing"]["median_s"] for v in results.values() if v["sw3_timing"] is not None]
    b_res_tot = sum(v["base_residents"] for v in results.values())
    s_res_tot = sum(v["sw3_residents"] for v in results.values() if v["sw3_residents"] is not None)

    return {
        "errors": errors,
        "summary": {
            "n_cases": len(results),
            "base_median_s": round(float(np.median(b_meds)), 4),
            "base_max_s": round(float(np.max(b_meds)), 4),
            "base_total_residents": int(b_res_tot),
            "sw3_median_s": round(float(np.median(s_meds)), 4) if s_meds else None,
            "sw3_max_s": round(float(np.max(s_meds)), 4) if s_meds else None,
            "sw3_total_residents": int(s_res_tot) if s_meds else None,
            "sw3_total_entrapments": sum(v["sw3_entrapments"] for v in results.values() if v["sw3_entrapments"] is not None) if s_meds else None,
            "sw3_stdlib_certs_verified": certs_ok,
            "sw3_stdlib_certs_total": certs_tot,
        },
        "cases": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Frozen Sub-Swarm 3 Math Optimization Benchmark Harness.")
    parser.add_argument("--mode", choices=("baseline", "compare", "sw3"), default="compare")
    parser.add_argument("--repeats", type=int, default=5, help="Alternating N repeats (default 5).")
    parser.add_argument("--milp-repeats", type=int, default=5, help="Alternating N repeats for MILP (default 5).")
    parser.add_argument("--fires", nargs="*", default=list(ALL_SEVEN_FIRES))
    parser.add_argument(
        "--suites",
        nargs="*",
        default=["glift_reachability", "dynamic_flows", "td_milp_rescue", "compact_safe_bound"],
    )
    parser.add_argument("--fixture-dir", type=Path, default=DEFAULT_FIXTURE_DIR)
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args()

    t0 = time.perf_counter()
    ctxs = {fid: _load_fire_context(fid) for fid in args.fires}
    fixtures = {fid: _load_or_build_milp_fixture(ctxs[fid], args.fixture_dir) for fid in args.fires}

    report: dict[str, Any] = {
        "mode": args.mode,
        "repeats": int(args.repeats),
        "milp_repeats": int(args.milp_repeats),
        "fires": list(args.fires),
        "single_core_env": {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS")},
    }
    total_errors = 0

    if "glift_reachability" in args.suites:
        r_gl = run_bench_glift_reachability(args.fires, ctxs, fixtures, mode=args.mode, n_repeats=args.repeats)
        report["glift_reachability"] = r_gl
        total_errors += r_gl["errors"]
        print("[glift_reachability]", json.dumps(r_gl["summary"]), "errors=", r_gl["errors"], flush=True)

    if "dynamic_flows" in args.suites or "compact_safe_bound" in args.suites:
        r_df, r_sb = run_bench_dynamic_flows_and_safe_bound(args.fires, ctxs, mode=args.mode, n_repeats=args.repeats)
        if "dynamic_flows" in args.suites:
            report["dynamic_flows"] = r_df
            total_errors += r_df["errors"]
            print("[dynamic_flows]", json.dumps(r_df["summary"]), "errors=", r_df["errors"], flush=True)
        if "compact_safe_bound" in args.suites:
            report["compact_safe_bound"] = r_sb
            total_errors += r_sb["errors"]
            print("[compact_safe_bound]", json.dumps(r_sb["summary"]), "errors=", r_sb["errors"], flush=True)

    if "td_milp_rescue" in args.suites:
        r_m = run_bench_td_milp(args.fires, ctxs, fixtures, mode=args.mode, n_repeats=args.milp_repeats)
        report["td_milp_rescue"] = r_m
        total_errors += r_m["errors"]
        print("[td_milp_rescue]", json.dumps(r_m["summary"]), "errors=", r_m["errors"], flush=True)

    report["total_errors"] = int(total_errors)
    report["harness_wall_s"] = round(time.perf_counter() - t0, 3)

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {args.out_json}", flush=True)

    return 0 if total_errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
