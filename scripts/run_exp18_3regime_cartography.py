#!/usr/bin/env python3
"""Experiment 18 — Pillar 3: Multi-Model Diagnostic Bracket & 3-Regime Environmental Escape-Margin Cartography.

Using the winning sharpened Exp 18 architecture + Exp 16 contracted joint multi-shelter Dinic flow (`L_flow`)
+ exact `1-s` implicit free-flow reachability (`L_free`), runs the 3-Model Diagnostic Bracket
(`L_free`, `L_flow`, `L_CTM_dual`) across all 7 unified Exp 13 wildfires (3 biomes, 1,712 feasible origins):
  - Temperate Mountain Pine (South Korea): Uiseong-Andong 2025, Uljin-Samcheok 2022, Gangneung 2023
  - Chaparral / Timber Foothill Canyons (California): Camp Fire 2018, Palisades 2025, Eaton 2025
  - Tropical Coastal Dry Grassland (Maui): Lahaina 2023

Classifies every feasible community/origin into three mutually exclusive, exhaustive vulnerability regimes:
  - Regime I   (Fire-Front / Topographic-Standoff Limited)
  - Regime II  (Corridor-Throat Capacity Limited)
  - Regime III (Queue-Spillback & Merge-Gridlock Limited)

Outputs:
  - results_exp18/vulnerability_regimes_1712_origins.csv
  - results_exp18/diagnostic_bracket_7fire_summary.json
  - results_exp18/_per_fire_cache/carto_<fire_id>.json (spatial road/contour/AMR snapshots for figures)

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
import math
import pickle
import platform
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp13_unified_benchmark import ALL_SEVEN_FIRES, load_exp13_fire_bundle
from src.dynamic_router import RouterConfig, enumerate_exit_corridors
from src.exp16_reachability_and_traffic_shift import (
    build_deadline_constrained_departure_weights,
    build_reachability_problem,
    compute_node_leave_by_from_td,
    contract_degree2_lossless,
    solve_implicit_backward,
    solve_joint_flow_leave_by,
)
from scripts.run_exp17_7fire_benchmark import TOPOLOGY_CLASS as FIRE_TOPOLOGY_CLASS
from src.exp18_adaptive_multiepoch_synthesis import (
    build_exp18_ablation_arms,
    build_exp18_master_ref_full_ctm,
    classify_origin_vulnerability_regime,
    run_exp18_ref_full_replay,
    solve_exp18_dual_map_leave_by,
)
from src.exp9_common import save_json, utc_now_iso
from src.model import INF_TIME

RESULTS_DIR = ROOT / "results_exp18"
CACHE_DIR = RESULTS_DIR / "_per_fire_cache"
STREAM_CACHE_DIR = RESULTS_DIR / "_stream_cache"
EXP17_STREAM_CACHE_DIR = Path(
    "/Users/jp/.gemini/antigravity/brain/b31b1abd-a6d3-48ff-80cc-3f61a645b320/scratch/wt-exp17/results_exp17/_stream_cache"
)

FIRE_BIOME: dict[str, str] = {
    "uiseong_yeongdeok_2025": "Temperate Mountain Pine (KR)",
    "uljin_samcheok_2022": "Temperate Mountain Pine (KR)",
    "gangneung_2023": "Temperate Mountain Pine (KR)",
    "camp_fire_2018": "Chaparral/Timber Foothill Canyons (CA)",
    "palisades_2025": "Chaparral/Timber Foothill Canyons (CA)",
    "eaton_2025": "Chaparral/Timber Foothill Canyons (CA)",
    "lahaina_2023": "Tropical Coastal Dry Grassland (Maui)",
}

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


def _load_or_eval_stream(
    fire_id: str,
    adapter_name: str,
    adapter: Any,
    g: Any,
    ticks: list[float],
    eval_edges: list[int],
) -> dict[float, dict[int, Any]]:
    STREAM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    eval_set = sorted(set(int(e) for e in eval_edges))
    ck18 = STREAM_CACHE_DIR / f"{fire_id}__{adapter_name}__t{len(ticks)}_e{len(eval_set)}.pkl"
    if ck18.exists() and ck18.stat().st_size > 100:
        try:
            with open(ck18, "rb") as fh:
                return pickle.load(fh)
        except Exception:
            pass
    for ro_dir in (STREAM_CACHE_DIR, EXP17_STREAM_CACHE_DIR):
        if not ro_dir.exists():
            continue
        for cpath in sorted(ro_dir.glob(f"{fire_id}__{adapter_name}__t{len(ticks)}_e*.pkl")):
            try:
                with open(cpath, "rb") as fh:
                    cached = pickle.load(fh)
                if isinstance(cached, dict) and all(float(t) in cached for t in ticks):
                    sample = cached[float(ticks[0])]
                    missing = sorted(set(eval_set) - set(int(k) for k in sample.keys()))
                    if not missing:
                        return cached
                    delta = adapter.evaluate_stream(g, ticks, edge_ids=missing)
                    merged = {float(t): {**cached[float(t)], **delta[float(t)]} for t in ticks}
                    tmp = ck18.with_suffix(".pkl.tmp")
                    with open(tmp, "wb") as fh_w:
                        pickle.dump(merged, fh_w, protocol=pickle.HIGHEST_PROTOCOL)
                    tmp.replace(ck18)
                    return merged
            except Exception:
                pass
    st = adapter.evaluate_stream(g, ticks, edge_ids=eval_set)
    tmp = ck18.with_suffix(".pkl.tmp")
    with open(tmp, "wb") as fh_w:
        pickle.dump(st, fh_w, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(ck18)
    return st


def _dist_stats_min(vals: list[float]) -> dict[str, Any]:
    if not vals:
        return {"n": 0, "median": None, "mean": None, "p90": None, "max": None}
    arr = np.asarray(vals, dtype=float)
    return {
        "n": int(len(arr)),
        "median": round(float(np.median(arr)), 2),
        "mean": round(float(np.mean(arr)), 2),
        "p90": round(float(np.percentile(arr, 90)), 2),
        "max": round(float(np.max(arr)), 2),
    }


def _edge_segments_compact(g: Any, edges: list[int], round_digits: int = 1) -> list[list[float]]:
    xy = g.node_xy
    tail = g.tail
    head = g.head
    out: list[list[float]] = []
    seen_undir: set[tuple[int, int]] = set()
    for e in edges:
        u = tail[e]
        v = head[e]
        key = (u, v) if u < v else (v, u)
        if key in seen_undir:
            continue
        seen_undir.add(key)
        x0, y0 = xy[u]
        x1, y1 = xy[v]
        out.append([
            round(float(x0), round_digits),
            round(float(y0), round_digits),
            round(float(x1), round_digits),
            round(float(y1), round_digits),
        ])
    return out


def _run_one_fire_bracket(fire_id: str, winner_arm: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    bundle_13 = load_exp13_fire_bundle(fire_id)
    snap = bundle_13["snap"]
    g = snap.graph
    vpop = bundle_13["vpop"]
    occ = float(bundle_13["occupancy"])
    t_mob_s = int(bundle_13["t_mob_s"])
    shelters = sorted(int(s) for s in snap.task.shelters)
    sh_set = set(shelters)
    depots = sorted(int(d) for d in snap.staging_depots)
    origins = sorted(int(v) for v in vpop.keys() if float(vpop[v]) > 0.0 and int(v) not in sh_set)
    origin_veh = {int(v): max(1.0, float(vpop[v]) / occ) for v in origins}
    h0, m0, tz = _parse_issue_clock(fire_id, bundle_13.get("snapshot_label", snap.issue_label))
    issue_clock_str = f"{h0:02d}:{m0:02d} {tz}"

    cfg = RouterConfig(
        mobilization_horizon_s=t_mob_s,
        occupancy=occ,
        lag_safety_buffer_s=1800.0,
        gate_hold_horizon_s=300.0,
    )
    corridors = enumerate_exit_corridors(g, origins, shelters, max_corridors=cfg.max_corridors)

    # 1. Model 1: Exact 1-s implicit free-flow reachability on G_detail
    free_res = solve_implicit_backward(
        build_reachability_problem(g, shelters, H=g.H, dt=1, shelter_self_admit=True)
    )
    L_free = {o: int(free_res.node_leave_by[o]) for o in origins}

    # 2. Model 2: Lossless Stage 2A contracted joint multi-shelter Dinic flow (dt=60s)
    c2 = contract_degree2_lossless(g, origins, shelters, depots=depots, prune_dead_ends=True)
    ov2 = {c2.old_to_new_node[o]: origin_veh[o] for o in origins if o in c2.old_to_new_node}
    fl60 = solve_joint_flow_leave_by(
        c2.graph,
        sorted(set(c2.origins_mapped)),
        sorted(set(c2.shelters_mapped)),
        ov2,
        dt_s=60,
        cap_scale=1.0,
        edge_cap_vps=c2.edge_cap_vps,
        max_peel_rounds=20,
        verify_certificates=True,
        return_certificates=False,
    )
    if not fl60.all_certificates_valid:
        raise RuntimeError(f"Min-cut certificate validation failed on {fire_id}")

    L_flow: dict[int, int] = {}
    bneck_road: dict[int, str] = {}
    for o in origins:
        if o in c2.old_to_new_node:
            o2 = c2.old_to_new_node[o]
            L_flow[o] = int(fl60.origin_lex_leave_by_s.get(o2, -1))
            bneck_road[o] = str(fl60.origin_bottleneck_road.get(o2, "None (uncongested)"))
        else:
            L_flow[o] = -1
            bneck_road[o] = "Unreachable"

    # 3. Model 3: Winning sharpened Exp 18 architecture (`L_CTM_dual`) on identical-physics Ref_Full CTM
    arms_18 = build_exp18_ablation_arms(
        g, origin_veh, shelters, depots=[snap.task.depot], corridors=corridors, include_arm_a=False
    )
    if winner_arm not in arms_18:
        raise ValueError(f"Unknown winner_arm={winner_arm!r}; valid={sorted(arms_18.keys())}")
    bundle_win = arms_18[winner_arm]
    bundle_amr = arms_18["C4_AMR_Graph"]

    active_bundles = {winner_arm: bundle_win}
    if winner_arm != "C4_AMR_Graph":
        active_bundles["C4_AMR_Graph"] = bundle_amr
    ref_ctm, sc_det_edges = build_exp18_master_ref_full_ctm(
        g, origin_veh, shelters, corridors, active_bundles, dt_s=cfg.dt_s
    )

    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]
    eval_edges_set: set[int] = set(ref_ctm.allowed_edges)
    for b in active_bundles.values():
        eval_edges_set.update(b.skel.trunk_detail_edges)
        for sc in b.skel.shortcuts:
            eval_edges_set.update(b.skel.traffic_edge_orig_edges[sc.traffic_edge_id])
    for e in range(g.n_edges):
        if g.B[e]:
            eval_edges_set.add(e)
    for e in list(eval_edges_set):
        rv = g.reverse_edge[e]
        if rv is not None and 0 <= rv < g.n_edges:
            eval_edges_set.add(rv)
    eval_edges = sorted(eval_edges_set)

    hz_oracle = _load_or_eval_stream(
        fire_id, "historical_oracle", bundle_13["adapters"]["historical_oracle"], g, ticks, eval_edges
    )

    # 3A: Baseline S3 replay (t=0 mobilization wave)
    rep_base = run_exp18_ref_full_replay(
        bundle_win,
        winner_arm,
        g,
        vpop,
        shelters,
        hz_oracle,
        ref_ctm,
        sc_det_edges,
        strategy="S3",
        adapter_name="historical_oracle",
        corridors=corridors,
        cfg=cfg,
        capture_amr_snapshot=(winner_arm == "C4_AMR_Graph"),
    )

    # Capture AMR Zone 1/2/3 snapshot if winner != C4_AMR_Graph so Fig 4 always has real AMR zone maps
    amr_snap = rep_base.amr_snapshot
    if amr_snap is None:
        rep_amr_snap = run_exp18_ref_full_replay(
            bundle_amr,
            "C4_AMR_Graph",
            g,
            vpop,
            shelters,
            hz_oracle,
            ref_ctm,
            sc_det_edges,
            strategy="S3",
            adapter_name="historical_oracle",
            corridors=corridors,
            cfg=cfg,
            capture_amr_snapshot=True,
        )
        amr_snap = rep_amr_snap.amr_snapshot

    # 3B: Closed-loop synchronized S3_L_flow replay (departures finishing by L_flow)
    wave_w = min(3600, t_mob_s)
    w_sync = build_deadline_constrained_departure_weights(
        L_flow, H_s=g.H, dt_s=cfg.dt_s, wave_width_s=wave_w
    )
    rep_sync = run_exp18_ref_full_replay(
        bundle_win,
        f"{winner_arm}_sync",
        g,
        vpop,
        shelters,
        hz_oracle,
        ref_ctm,
        sc_det_edges,
        strategy="S3",
        adapter_name="historical_oracle",
        corridors=corridors,
        cfg=cfg,
        per_origin_departure_weights=w_sync,
    )

    # Gate G1 checks on CTM physics
    max_mass_err = max(
        float(rep_base.replay.sim.max_mass_conservation_rel_err),
        float(rep_sync.replay.sim.max_mass_conservation_rel_err),
    )
    fifo_viol = int(
        rep_base.replay.sim.fifo_violations_civ
        + rep_base.replay.sim.fifo_violations_van
        + rep_sync.replay.sim.fifo_violations_civ
        + rep_sync.replay.sim.fifo_violations_van
    )
    mono_viol = int(
        rep_base.replay.sim.monotonicity_violations + rep_sync.replay.sim.monotonicity_violations
    )
    if max_mass_err >= 1e-12 or fifo_viol != 0 or mono_viol != 0:
        raise RuntimeError(
            f"Gate G1 violation on {fire_id}: mass={max_mass_err}, fifo={fifo_viol}, mono={mono_viol}"
        )

    # Exact dual-map leave-by under both base & sync TD travel times + strict 0-unsafe verification vs full graph
    lb_dual_base_res = solve_exp18_dual_map_leave_by(bundle_win, origins, d_td_detail=rep_base.replay.sim.d_td_civ)
    lb_full_base = compute_node_leave_by_from_td(g, shelters, rep_base.replay.sim.d_td_civ)
    lb_dual_sync_res = solve_exp18_dual_map_leave_by(bundle_win, origins, d_td_detail=rep_sync.replay.sim.d_td_civ)
    lb_full_sync = compute_node_leave_by_from_td(g, shelters, rep_sync.replay.sim.d_td_civ)

    unsafe_base = sum(1 for o in origins if lb_dual_base_res.origin_leave_by[o] > lb_full_base[o])
    unsafe_sync = sum(1 for o in origins if lb_dual_sync_res.origin_leave_by[o] > lb_full_sync[o])
    if unsafe_base != 0 or unsafe_sync != 0:
        raise RuntimeError(
            f"Gate G1 unsafe overestimate on {fire_id}: base={unsafe_base}, sync={unsafe_sync}"
        )

    # 4. Classify every origin into Regimes I / II / III
    biome = FIRE_BIOME[fire_id]
    topo = FIRE_TOPOLOGY_CLASS[fire_id]
    feasible_rows: list[dict[str, Any]] = []
    n_unfeasible_t0 = 0
    regime_counts: Counter[str] = Counter()
    regime_pop: defaultdict[str, float] = defaultdict(float)
    regime_veh: defaultdict[str, float] = defaultdict(float)
    deltas_throat: list[float] = []
    deltas_spill: list[float] = []
    deltas_total: list[float] = []
    free_margins_min: list[float] = []
    coupled_margins_min: list[float] = []

    for o in origins:
        lf = int(L_free[o])
        lfl = int(L_flow[o])
        lb_b = int(lb_dual_base_res.origin_leave_by[o])
        lb_s = int(lb_dual_sync_res.origin_leave_by[o])
        # Combined dual-map CTM leave-by = tightest (earliest) across baseline & deadline-synchronized replay
        if lb_b < 0 or lb_s < 0:
            l_ctm_dual = -1
        else:
            l_ctm_dual = min(lb_b, lb_s)
        # Never exceed L_free (already guaranteed mathematically since d_td >= D_free & dual <= full)
        if lf >= 0 and l_ctm_dual > lf:
            l_ctm_dual = lf

        cl = classify_origin_vulnerability_regime(lf, lfl, l_ctm_dual)
        if not cl["feasible_free"]:
            n_unfeasible_t0 += 1
            continue

        vm = snap.village_meta.get(o)
        x_o, y_o = g.node_xy[o]
        pop_o = float(vpop.get(o, 0.0))
        veh_o = float(origin_veh.get(o, 0.0))
        rc = cl["regime_code"]
        regime_counts[rc] += 1
        regime_pop[rc] += pop_o
        regime_veh[rc] += veh_o
        deltas_throat.append(float(cl["delta_throat_min"]))
        deltas_spill.append(float(cl["delta_spill_min"]))
        deltas_total.append(float(cl["delta_total_min"]))
        free_margins_min.append(round(lf / 60.0, 2))
        coupled_margins_min.append(float(cl["coupled_escape_margin_min"]))

        feasible_rows.append({
            "fire_id": fire_id,
            "display_name": bundle_13["display_name"],
            "biome": biome,
            "topology_class": topo,
            "winner_arm": winner_arm,
            "origin_node": o,
            "village_or_neighborhood": vm.name if vm else f"Origin_{o}",
            "area": vm.area if vm else fire_id,
            "x_m": round(float(x_o), 2),
            "y_m": round(float(y_o), 2),
            "population": round(pop_o, 1),
            "vehicles": round(veh_o, 1),
            "issue_clock": issue_clock_str,
            "fire_arrival_s": int(vm.fire_arrival_s) if (vm and vm.fire_arrival_s is not None) else "",
            "L_free_s": lf,
            "L_free_clock": _fmt_clock(lf, h0, m0, tz),
            "L_flow_s": lfl,
            "L_flow_clock": _fmt_clock(lfl, h0, m0, tz),
            "L_CTM_base_s": lb_b,
            "L_CTM_sync_s": lb_s,
            "L_CTM_dual_s": l_ctm_dual,
            "L_CTM_dual_clock": _fmt_clock(l_ctm_dual, h0, m0, tz),
            "coupled_escape_margin_min": cl["coupled_escape_margin_min"],
            "delta_throat_min": cl["delta_throat_min"],
            "delta_spill_min": cl["delta_spill_min"],
            "delta_total_min": cl["delta_total_min"],
            "regime_code": rc,
            "regime_label": cl["regime_label"],
            "controlling_bottleneck_road": bneck_road[o],
            "mitigation_lever": cl["mitigation_lever"],
        })

    # 5. Export compact spatial cartography cache for publication figures (fig1, fig2, fig4)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # Identify top controlling bottleneck road names from fl60
    top_bneck_names = {
        str(r["road_name"])
        for r in (fl60.bottleneck_roads[:6] + fl60.all_round_bottleneck_roads[:8])
        if r.get("road_name") and not str(r["road_name"]).startswith("Unnamed_")
    }
    if not top_bneck_names:
        top_bneck_names = {
            str(r["road_name"]) for r in fl60.bottleneck_roads[:5] if r.get("road_name")
        }
    bneck_edges = [
        e for e in range(g.n_edges)
        if g.edge_names and g.edge_names[e] in top_bneck_names
    ]

    # Sample reconstructed fire-arrival coordinates (x, y, t_min) for contour plotting
    fire_pts: list[list[float]] = []
    seen_fn: set[int] = set()
    for e in range(g.n_edges):
        if g.B[e]:
            t_b = int(g.B[e][0][0])
            if 0 <= t_b < g.H:
                u = g.tail[e]
                if u not in seen_fn:
                    seen_fn.add(u)
                    xu, yu = g.node_xy[u]
                    fire_pts.append([round(float(xu), 1), round(float(yu), 1), round(t_b / 60.0, 2)])
    for u in range(g.n_nodes):
        if g.VBlock[u] and u not in seen_fn:
            t_v = int(g.VBlock[u][0][0])
            if 0 <= t_v < g.H:
                seen_fn.add(u)
                xu, yu = g.node_xy[u]
                fire_pts.append([round(float(xu), 1), round(float(yu), 1), round(t_v / 60.0, 2)])

    # Check M03 early detection edge footprint if stream cache exists
    m03_early_pts: list[list[float]] = []
    for ro_dir in (STREAM_CACHE_DIR, EXP17_STREAM_CACHE_DIR):
        if not ro_dir.exists():
            continue
        cands = sorted(ro_dir.glob(f"{fire_id}__pass4_geo_m03__t*_e*.pkl"))
        if not cands:
            continue
        cpath = cands[0]
        try:
            with open(cpath, "rb") as fh:
                m03_st = pickle.load(fh)
            seen_m03: set[int] = set()
            for t_k in sorted(m03_st.keys()):
                for e_id, hs in m03_st[t_k].items():
                    if getattr(hs, "p_passable_civ", 1.0) < 0.70:
                        u = g.tail[e_id]
                        if u not in seen_m03:
                            seen_m03.add(u)
                            xu, yu = g.node_xy[u]
                            m03_early_pts.append([round(float(xu), 1), round(float(yu), 1), round(float(t_k) / 60.0, 1)])
            break
        except Exception:
            pass

    trunk_edges_list = sorted(bundle_win.skel.trunk_detail_edges)
    portal_nodes = sorted({
        int(p_det)
        for links in bundle_win.skel.origin_portal_links.values()
        for p_det, _, _, _ in links
    })
    portal_xy = [[round(float(g.node_xy[u][0]), 1), round(float(g.node_xy[u][1]), 1)] for u in portal_nodes]
    shelter_xy = [[round(float(g.node_xy[s][0]), 1), round(float(g.node_xy[s][1]), 1)] for s in shelters]

    # For background map, thin dense non-trunk edges if > 25,000 so plotting stays crisp & fast
    bg_edges = [e for e in range(g.n_edges) if e not in bundle_win.skel.trunk_detail_edges]
    carto_snap = {
        "fire_id": fire_id,
        "display_name": bundle_13["display_name"],
        "biome": biome,
        "topology_class": topo,
        "winner_arm": winner_arm,
        "issue_clock": issue_clock_str,
        "H_s": int(g.H),
        "bg_segments": _edge_segments_compact(g, bg_edges),
        "trunk_segments": _edge_segments_compact(g, trunk_edges_list),
        "bottleneck_road_names": sorted(top_bneck_names),
        "bottleneck_segments": _edge_segments_compact(g, bneck_edges),
        "portal_xy": portal_xy,
        "shelter_xy": shelter_xy,
        "fire_arrival_pts": fire_pts,
        "m03_thermal_pts": m03_early_pts,
        "amr_snapshot_meta": {
            "t_snapshot_s": amr_snap.t_snapshot_s if amr_snap else 0,
            "n_total_detail_edges": amr_snap.n_total_detail_edges if amr_snap else g.n_edges,
            "n_zone1_detail_edges": amr_snap.n_zone1_detail_edges if amr_snap else 0,
            "n_zone2_active_cells": amr_snap.n_zone2_active_cells if amr_snap else 0,
            "n_zone3_dormant_cells": amr_snap.n_zone3_dormant_cells if amr_snap else 0,
            "n_total_ctm_cells": amr_snap.n_total_ctm_cells if amr_snap else 0,
            "mean_zone2_active_cell_frac": amr_snap.mean_zone2_active_cell_frac if amr_snap else 0.0,
            "peak_zone2_active_cell_frac": amr_snap.peak_zone2_active_cell_frac if amr_snap else 0.0,
        },
        "amr_zone1_segments": _edge_segments_compact(g, list(amr_snap.zone1_detail_edges)) if amr_snap else [],
        "amr_zone2_segments": _edge_segments_compact(g, list(amr_snap.zone2_detail_edges)) if amr_snap else [],
        "amr_zone3_segments": _edge_segments_compact(g, list(amr_snap.zone3_detail_edges)) if amr_snap else [],
        "origin_points": [
            {
                "origin_node": r["origin_node"],
                "name": r["village_or_neighborhood"],
                "x": r["x_m"],
                "y": r["y_m"],
                "pop": r["population"],
                "veh": r["vehicles"],
                "L_free_min": round(r["L_free_s"] / 60.0, 2),
                "L_flow_min": round(max(0, r["L_flow_s"]) / 60.0, 2) if r["L_flow_s"] >= 0 else 0.0,
                "L_ctm_dual_min": round(max(0, r["L_CTM_dual_s"]) / 60.0, 2) if r["L_CTM_dual_s"] >= 0 else 0.0,
                "coupled_min": r["coupled_escape_margin_min"],
                "delta_total_min": r["delta_total_min"],
                "delta_throat_min": r["delta_throat_min"],
                "delta_spill_min": r["delta_spill_min"],
                "regime_code": r["regime_code"],
                "bottleneck_road": r["controlling_bottleneck_road"],
            }
            for r in feasible_rows
        ],
    }
    save_json(CACHE_DIR / f"carto_{fire_id}.json", carto_snap)

    wall_s = round(time.perf_counter() - t0, 2)
    n_feas = len(feasible_rows)
    fire_summary = {
        "fire_id": fire_id,
        "display_name": bundle_13["display_name"],
        "biome": biome,
        "topology_class": topo,
        "issue_clock": issue_clock_str,
        "winner_arm": winner_arm,
        "n_active_origins_total": len(origins),
        "n_feasible_origins": n_feas,
        "n_unfeasible_t0_origins": n_unfeasible_t0,
        "total_feasible_pop": round(sum(r["population"] for r in feasible_rows), 1),
        "total_feasible_veh": round(sum(r["vehicles"] for r in feasible_rows), 1),
        "flow_dt60_certs_verified": int(fl60.verified_certificates_count),
        "flow_dt60_all_certs_valid": bool(fl60.all_certificates_valid),
        "flow_dt60_minimax_advance_min": round(fl60.minimax_advance_s / 60.0, 2),
        "flow_dt60_clearance_frac_t0": fl60.clearance_frac_at_t0,
        "top_bottleneck_roads": fl60.bottleneck_roads[:6],
        "ctm_base_arrival_rate": rep_base.replay.sim.arrival_rate,
        "ctm_sync_arrival_rate": rep_sync.replay.sim.arrival_rate,
        "gate_g1": {
            "max_mass_err": max_mass_err,
            "fifo_violations": fifo_viol,
            "monotonicity_violations": mono_viol,
            "unsafe_overestimates_base": unsafe_base,
            "unsafe_overestimates_sync": unsafe_sync,
            "all_passed": bool(
                max_mass_err < 1e-12
                and fifo_viol == 0
                and mono_viol == 0
                and unsafe_base == 0
                and unsafe_sync == 0
                and fl60.all_certificates_valid
            ),
        },
        "regime_counts": {
            rc: int(regime_counts.get(rc, 0))
            for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "regime_shares_pct": {
            rc: round(100.0 * regime_counts.get(rc, 0) / max(1, n_feas), 2)
            for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "regime_population": {
            rc: round(float(regime_pop.get(rc, 0.0)), 1)
            for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "regime_vehicles": {
            rc: round(float(regime_veh.get(rc, 0.0)), 1)
            for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "margins_and_shifts_min": {
            "L_free_min": _dist_stats_min(free_margins_min),
            "coupled_margin_min": _dist_stats_min(coupled_margins_min),
            "delta_throat_min": _dist_stats_min(deltas_throat),
            "delta_spill_min": _dist_stats_min(deltas_spill),
            "delta_total_min": _dist_stats_min(deltas_total),
        },
        "amr_snapshot_meta": carto_snap["amr_snapshot_meta"],
        "wall_s": wall_s,
    }
    return {
        "fire_id": fire_id,
        "summary": fire_summary,
        "rows": feasible_rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Experiment 18 Pillar 3: 3-Regime Cartography Bracket")
    parser.add_argument("--winner-arm", type=str, default="auto", help="Winning Exp 18 arm or 'auto'")
    parser.add_argument("--fires", nargs="*", default=None, help="Subset of fires (default: all 7)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel worker processes")
    args = parser.parse_args()

    winner_arm = args.winner_arm
    if winner_arm == "auto":
        ab_path = RESULTS_DIR / "ablation_10fire_summary.json"
        if ab_path.exists():
            with open(ab_path, encoding="utf-8") as fh:
                ab = json.load(fh)
            winner_arm = ab.get("winning_sharpened_arm", "C4_AMR_Graph")
        else:
            winner_arm = "C4_AMR_Graph"

    fires = list(args.fires) if args.fires else list(ALL_SEVEN_FIRES)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    t_start = time.perf_counter()

    print(
        f"=== Experiment 18 Pillar 3: 3-Model Diagnostic Bracket & 3-Regime Cartography "
        f"(winner={winner_arm}, {len(fires)} fires, {args.workers}w) ===",
        flush=True,
    )

    fire_outputs: dict[str, dict[str, Any]] = {}
    with ProcessPoolExecutor(max_workers=max(1, int(args.workers))) as ex:
        futs = {ex.submit(_run_one_fire_bracket, fid, winner_arm): fid for fid in fires}
        for fut in as_completed(futs):
            fid = futs[fut]
            res = fut.result()
            fire_outputs[fid] = res
            sm = res["summary"]
            rc = sm["regime_counts"]
            print(
                f"  [{fid:22s}] feas={sm['n_feasible_origins']:4d} | "
                f"R1={rc['Regime_I']:3d} R2={rc['Regime_II']:3d} R3={rc['Regime_III']:3d} | "
                f"med_shift={sm['margins_and_shifts_min']['delta_total_min']['median']}m "
                f"max_shift={sm['margins_and_shifts_min']['delta_total_min']['max']}m | "
                f"G1={sm['gate_g1']['all_passed']} ({sm['wall_s']:.1f}s)",
                flush=True,
            )

    # Preserve canonical fire order
    all_rows: list[dict[str, Any]] = []
    fires_summary: dict[str, Any] = {}
    by_biome: dict[str, dict[str, Any]] = {}
    overall_rc: Counter[str] = Counter()
    overall_pop: defaultdict[str, float] = defaultdict(float)
    overall_veh: defaultdict[str, float] = defaultdict(float)

    for fid in fires:
        out = fire_outputs[fid]
        fires_summary[fid] = out["summary"]
        all_rows.extend(out["rows"])
        bname = FIRE_BIOME[fid]
        if bname not in by_biome:
            by_biome[bname] = {
                "fires": [],
                "n_feasible_origins": 0,
                "total_pop": 0.0,
                "total_veh": 0.0,
                "regime_counts": Counter(),
                "regime_pop": defaultdict(float),
                "regime_veh": defaultdict(float),
            }
        bb = by_biome[bname]
        bb["fires"].append(fid)
        bb["n_feasible_origins"] += out["summary"]["n_feasible_origins"]
        bb["total_pop"] += out["summary"]["total_feasible_pop"]
        bb["total_veh"] += out["summary"]["total_feasible_veh"]
        for rc in ("Regime_I", "Regime_II", "Regime_III"):
            c_rc = out["summary"]["regime_counts"][rc]
            p_rc = out["summary"]["regime_population"][rc]
            v_rc = out["summary"]["regime_vehicles"][rc]
            bb["regime_counts"][rc] += c_rc
            bb["regime_pop"][rc] += p_rc
            bb["regime_veh"][rc] += v_rc
            overall_rc[rc] += c_rc
            overall_pop[rc] += p_rc
            overall_veh[rc] += v_rc

    biome_clean: dict[str, Any] = {}
    for bname, bb in by_biome.items():
        nf = max(1, bb["n_feasible_origins"])
        biome_clean[bname] = {
            "fires": bb["fires"],
            "n_feasible_origins": int(bb["n_feasible_origins"]),
            "total_pop": round(bb["total_pop"], 1),
            "total_veh": round(bb["total_veh"], 1),
            "regime_counts": {rc: int(bb["regime_counts"][rc]) for rc in ("Regime_I", "Regime_II", "Regime_III")},
            "regime_shares_pct": {
                rc: round(100.0 * bb["regime_counts"][rc] / nf, 2)
                for rc in ("Regime_I", "Regime_II", "Regime_III")
            },
            "regime_population": {
                rc: round(float(bb["regime_pop"][rc]), 1) for rc in ("Regime_I", "Regime_II", "Regime_III")
            },
            "regime_vehicles": {
                rc: round(float(bb["regime_veh"][rc]), 1) for rc in ("Regime_I", "Regime_II", "Regime_III")
            },
        }

    # Write vulnerability_regimes_1712_origins.csv
    csv_path = RESULTS_DIR / "vulnerability_regimes_1712_origins.csv"
    if all_rows:
        fieldnames = list(all_rows[0].keys())
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(all_rows)

    tot_feas = len(all_rows)
    summary_payload = {
        "experiment": "exp18_pillar3_diagnostic_bracket_3regime_cartography",
        "generated_utc": utc_now_iso(),
        "disclaimer": "All outputs are model outputs on reconstructed fire timing in simulated scenarios.",
        "hardware": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "winner_arm": winner_arm,
        "total_feasible_origins": tot_feas,
        "total_unfeasible_t0_origins": int(sum(s["n_unfeasible_t0_origins"] for s in fires_summary.values())),
        "overall_regime_counts": {rc: int(overall_rc[rc]) for rc in ("Regime_I", "Regime_II", "Regime_III")},
        "overall_regime_shares_pct": {
            rc: round(100.0 * overall_rc[rc] / max(1, tot_feas), 2)
            for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "overall_regime_population": {
            rc: round(float(overall_pop[rc]), 1) for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "overall_regime_vehicles": {
            rc: round(float(overall_veh[rc]), 1) for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "gate_g1_all_passed": all(s["gate_g1"]["all_passed"] for s in fires_summary.values()),
        "total_certificates_verified": int(sum(s["flow_dt60_certs_verified"] for s in fires_summary.values())),
        "by_biome": biome_clean,
        "fires": fires_summary,
        "csv_path": str(csv_path.relative_to(ROOT)),
        "total_wall_s": round(time.perf_counter() - t_start, 2),
    }
    save_json(RESULTS_DIR / "diagnostic_bracket_7fire_summary.json", summary_payload)
    print(
        f"\n[Pillar 3 Complete] {tot_feas} feasible origins across {len(fires)} fires | "
        f"R1={overall_rc['Regime_I']} ({summary_payload['overall_regime_shares_pct']['Regime_I']}%) "
        f"R2={overall_rc['Regime_II']} ({summary_payload['overall_regime_shares_pct']['Regime_II']}%) "
        f"R3={overall_rc['Regime_III']} ({summary_payload['overall_regime_shares_pct']['Regime_III']}%) | "
        f"Gate G1={summary_payload['gate_g1_all_passed']} | wall={summary_payload['total_wall_s']:.1f}s",
        flush=True,
    )


if __name__ == "__main__":
    main()
