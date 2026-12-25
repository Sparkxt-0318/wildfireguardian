#!/usr/bin/env python3
"""Experiment 19 Step 2: Zero-Shot 4-Fire Global Expansion (`n = 10 -> 14`, 5 Biomes,
4 Countries, 3 Geostationary Constellations), Pomonal Himawari-9 vs. Polar VIIRS Ablation,
Controlled Mid-Corridor Blockage Stress Tests, and Merged 14-Fire 5-Biome Pillar 3 Cartography.

STRICT ZERO-RETUNING FREEZE:
  - Uses strictly frozen Exp 18 `C4_AMR_Graph`, `C3_ArmC_Plus`, `C0_ArmC_Baseline`,
    `Arm_B_Macro_Shortcuts`, `Ref_Full`, `PASS4V3Config.g4_asymmetric_physical()`,
    `EXP8_CALIBRATED_SPOTTING_CFG`, `lag_safety_buffer_s = 1800`, `jam_mult_threshold = 2.5`,
    and LOFO `cap_scale = 0.76`.
  - Zero edits to any frozen `src/` file (only additive `src/satellite/himawari9_ahi_reader.py`).
  - Zero synthetic input data: loads strictly real observational datasets verified in
    `results_exp19/data_manifest.json`.

All routing, CTM, leave-by, flow, and rescue outputs are strictly model outputs on
reconstructed fire timing in simulated scenarios; never claims of real-world lives saved.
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
import importlib.util
import json
import math
import pickle
import platform
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from pyproj import Transformer
from scipy.spatial import cKDTree
from shapely.geometry import Point, shape
from shapely.ops import transform as shp_transform, unary_union
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json  # noqa: E402
from scripts.fetch_exp19_real_data import DATA_EXP19, EXP19_FIRES, FIRE_SPECS_EXP19  # noqa: E402
from scripts.run_exp13_unified_benchmark import (  # noqa: E402
    _compute_eval_edges,
    _rescue_to_dict,
    _verify_milp_schedule,
    make_exp13_locked_router_config,
)
from scripts.run_exp14_empirical_validation import (  # noqa: E402
    CA_EXP14_FIRES,
    CopDEM30Lookup,
    ERA5HourlyWindCA,
    load_exp14_ca_fire_bundle,
)
from scripts.run_exp17_7fire_benchmark import (  # noqa: E402
    FLEET_CFG_F4,
    STRATEGIES,
    TIERS_EXP17,
    _compare_leave_by,
    _replay_to_dict,
)
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta  # noqa: E402
from src.dynamic_router import (  # noqa: E402
    DynamicEvacuationRouter,
    RouterConfig,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    solve_milp_deadline_rescue,
)
from src.exp9_common import utc_now_iso  # noqa: E402
from src.exp16_reachability_and_traffic_shift import (  # noqa: E402
    build_deadline_constrained_departure_weights,
    build_reachability_problem,
    compute_node_leave_by_from_td,
    contract_degree2_lossless,
    solve_implicit_backward,
    solve_joint_flow_leave_by,
)
from src.exp17_dual_map_coupling import (  # noqa: E402
    build_dual_projected_van_td,
    solve_exact_full_leave_by,
    solve_joint_te_max_flow,
)
from src.exp18_adaptive_multiepoch_synthesis import (  # noqa: E402
    EXP18_ARMS,
    Exp18ReplayResult,
    benchmark_exp18_1core_latency,
    build_exp18_ablation_arms,
    build_exp18_master_ref_full_ctm,
    classify_origin_vulnerability_regime,
    run_exp18_midtown_cut_audit,
    run_exp18_ref_full_replay,
    solve_exp18_dual_map_leave_by,
    solve_exp18_joint_flow,
)
from src.hazard_interface import (  # noqa: E402
    EXP8_CALIBRATED_SPOTTING_CFG,
    EdgeHazardState,
    HistoricalOracleAdapter,
    PASS4G4SpottingAdapter,
)
from src.model import DynamicGraph, RoundTripTask  # noqa: E402
from src.satellite_uncertainty import GEO_R_PIX_M  # noqa: E402

RESULTS_EXP19 = ROOT / "results_exp19"
STREAM_CACHE_EXP19 = RESULTS_EXP19 / "_stream_cache"
PER_FIRE_CACHE_EXP19 = RESULTS_EXP19 / "_per_fire_cache"
RESULTS_EXP18 = ROOT / "results_exp18"
UTC = timezone.utc

EXP19_COMPARATORS: tuple[str, ...] = (
    "Ref_Full",
    "Arm_B_Macro_Shortcuts",
    "C0_ArmC_Baseline",
    "C3_ArmC_Plus",
    "C4_AMR_Graph",
)
EXP19_DUAL_ARMS: tuple[str, ...] = (
    "Arm_B_Macro_Shortcuts",
    "C0_ArmC_Baseline",
    "C3_ArmC_Plus",
    "C4_AMR_Graph",
)
LOCKED_LOFO_CAP_SCALE: float = 0.76
VIIRS_R_PIX_M: float = 375.0

BIOME_ORDER: tuple[str, ...] = (
    "Chaparral/Timber Foothill Canyons (CA)",
    "Temperate Mountain Pine (KR)",
    "Tropical Coastal Dry Grassland (Maui)",
    "Boreal / Subalpine Montane Conifer (CA)",
    "Dry Sclerophyll Eucalypt Woodland (AU)",
)


def _load_sat_layers():
    path = ROOT / "results_sat_ablation" / "scripts" / "sat_layers.py"
    spec = importlib.util.spec_from_file_location("exp19_sat_layers", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _parse_issue_clock(label: str) -> tuple[int, int, str]:
    m = re.search(r"(\d{1,2}):(\d{2})\s+([A-Z]{2,4})", label or "")
    if m:
        return int(m.group(1)), int(m.group(2)), m.group(3)
    return (8, 0, "LOCAL")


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


def _exp19_replay_to_dict(er: Exp18ReplayResult) -> dict[str, Any]:
    d = _replay_to_dict(er.replay)
    d["fire_unlock_ticks"] = er.fire_unlock_ticks
    d["congestion_unlock_ticks"] = er.congestion_unlock_ticks
    d["congestion_human_review_ticks"] = er.congestion_human_review_ticks
    d["amr_ctm_enabled"] = er.amr_ctm_enabled
    d["ctm_core_step_wall_s"] = er.ctm_core_step_wall_s
    if er.amr_snapshot is not None:
        sn = er.amr_snapshot
        d["amr_zone_stats"] = {
            "t_snapshot_s": sn.t_snapshot_s,
            "n_total_detail_edges": sn.n_total_detail_edges,
            "n_zone1_detail_edges": sn.n_zone1_detail_edges,
            "n_zone2_active_cells": sn.n_zone2_active_cells,
            "n_zone3_dormant_cells": sn.n_zone3_dormant_cells,
            "n_total_ctm_cells": sn.n_total_ctm_cells,
            "mean_zone2_active_cell_frac": sn.mean_zone2_active_cell_frac,
            "peak_zone2_active_cell_frac": sn.peak_zone2_active_cell_frac,
        }
    return d


def _parse_feature_timestamp_utc_s(props: dict[str, Any]) -> float | None:
    """Extract real epoch timestamp (UTC seconds) from FIRIS/CAL FIRE polygon properties if present."""
    for key in (
        "poly_DateCurrent",
        "poly_PolygonDateTime",
        "DateCurrent",
        "PolygonDateTime",
        "CreateDate",
        "attr_FireDiscoveryDateTime",
        "EditDate",
    ):
        val = props.get(key)
        if val is None or val == "":
            continue
        if isinstance(val, (int, float)):
            fv = float(val)
            if fv > 1.0e11:  # ArcGIS epoch ms
                return fv / 1000.0
            if fv > 1.0e9:
                return fv
        elif isinstance(val, str):
            try:
                return datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp()
            except Exception:
                pass
    return None


# ---------------------------------------------------------------------------
# 1. Real-Data Exp 19 Fire Bundle Loader (4 New Fires, Zero Synthetic Inputs)
# ---------------------------------------------------------------------------

def load_exp19_fire_bundle(fire_id: str) -> dict[str, Any]:
    """Build RealSnapshot, DynamicGraph, HistoricalOracleAdapter, frozen causal M03
    PASS4G4SpottingAdapter (and polar-only VIIRS adapter on Pomonal) from verified real data."""
    spec = FIRE_SPECS_EXP19[fire_id]
    fdir = DATA_EXP19 / fire_id
    sat_dir = fdir / "sat_cache"

    g_raw = json.loads((fdir / "graph.json").read_text(encoding="utf-8"))
    demo_raw = json.loads((fdir / "demographics_mapped.json").read_text(encoding="utf-8"))
    era5_raw = json.loads((fdir / "era5_hourly.json").read_text(encoding="utf-8"))
    perim_gj = json.loads((fdir / "perimeter.geojson").read_text(encoding="utf-8"))
    viirs_raw = json.loads((fdir / "viirs_375m.json").read_text(encoding="utf-8"))

    epsg = int(spec["epsg"])
    to_utm = Transformer.from_crs(4326, epsg, always_xy=True)
    to_ll = Transformer.from_crs(epsg, 4326, always_xy=True)
    H = int(spec["horizon_s"])
    sim_epoch = datetime.fromisoformat(spec["sim_start_utc"].replace("Z", "+00:00")).timestamp()
    ign_epoch = datetime.fromisoformat(spec["ignition_utc"].replace("Z", "+00:00")).timestamp()

    nodes_list = g_raw["nodes"]
    edges_list = g_raw["edges"]
    nid_to_idx = {nd["id"]: i for i, nd in enumerate(nodes_list)}
    N = len(nodes_list)
    E = len(edges_list)

    node_xy = [(float(nd["x"]), float(nd["y"])) for nd in nodes_list]
    node_xy_arr = np.asarray(node_xy, dtype=float)
    eid_to_idx = {ed["id"]: i for i, ed in enumerate(edges_list)}

    tail = [nid_to_idx[ed["u"]] for ed in edges_list]
    head = [nid_to_idx[ed["v"]] for ed in edges_list]
    length_m = [max(1.0, float(ed["length_m"])) for ed in edges_list]
    D = [max(1, int(ed["travel_ticks"])) for ed in edges_list]
    rev_edge = [eid_to_idx[ed["reverse_edge"]] if ed.get("reverse_edge") in eid_to_idx else None for ed in edges_list]
    edge_classes = [str(ed.get("highway") or "unclassified") for ed in edges_list]
    edge_names = [ed.get("name") or ed.get("ref") or None for ed in edges_list]

    # Project real burned-area perimeter(s) into local UTM
    feats = perim_gj.get("features", [])
    feat_geoms_utm: list[tuple[float | None, Any]] = []
    all_utm_polys = []
    for ft in feats:
        geom = shape(ft["geometry"])
        if not geom.is_valid:
            geom = geom.buffer(0)
        g_utm = shp_transform(lambda x, y, z=None: to_utm.transform(x, y), geom)
        if not g_utm.is_valid:
            g_utm = g_utm.buffer(0)
        all_utm_polys.append(g_utm)
        ts_u = _parse_feature_timestamp_utc_s(ft.get("properties") or {})
        feat_geoms_utm.append((ts_u, g_utm))

    perim_utm = unary_union(all_utm_polys)
    perim_road_buf = prep(perim_utm.buffer(180.0))  # 180 m radiant heat / flame-impingement envelope
    perim_4km_buf = prep(perim_utm.buffer(4000.0))
    perim_3km_buf = prep(perim_utm.buffer(3000.0))

    # Timed multi-epoch airborne heat perimeters (Sandy 2026 FIRIS: 8 timed progressions)
    timed_perims: list[tuple[float, Any]] = []
    for ts_u, g_utm in feat_geoms_utm:
        if ts_u is not None:
            t_rel = float(ts_u - sim_epoch)
            if -3600.0 <= t_rel <= H + 3600.0:
                timed_perims.append((max(0.0, t_rel), prep(g_utm.buffer(180.0))))
    timed_perims.sort(key=lambda x: x[0])

    # Load frozen satellite layers & run frozen causal L1B MIR-TIR detector on real geostationary NPZ(s)
    sat = _load_sat_layers()
    wind = ERA5HourlyWindCA(era5_raw)
    dem = CopDEM30Lookup(sat_dir / "base_copdem30.npz", to_ll)
    l2_layer = sat.L2MoistureLayer(sat_dir) if (sat_dir / "l2_era5_hourly.npz").exists() else None

    geo_npz_paths: list[tuple[str, Path]] = []
    if fire_id == "sandy_2026":
        for tag, fn in (("GOES-18", "l1_goes18_radc_5min.npz"), ("GOES-19", "l1_goes19_radc_5min.npz")):
            if (sat_dir / fn).exists():
                geo_npz_paths.append((tag, sat_dir / fn))
    elif fire_id == "jasper_2024":
        geo_npz_paths.append(("GOES-18", sat_dir / "l1_goes18_radf_10min.npz"))
    elif fire_id == "sancheong_2025":
        geo_npz_paths.append(("GK-2A", sat_dir / "l1_gk2a_la_2min.npz"))
    elif fire_id == "pomonal_2024":
        geo_npz_paths.append(("Himawari-9", sat_dir / "l1_himawari9_fldk_10min.npz"))

    geo_det_xy: list[tuple[float, float]] = []
    geo_det_t_utc: list[float] = []
    geo_det_stats: dict[str, Any] = {}
    geo_timeline_series: list[dict[str, Any]] = []

    for sat_tag, npz_p in geo_npz_paths:
        alo, ala, atu, st = sat.detect_l1_mir_tir_anomalies(
            npz_p, tz_offset_hours=float(spec["tz_offset_h"]), inner_bbox=spec["fire_bbox_wse_n"]
        )
        geo_det_stats[sat_tag] = st
        if len(atu) > 0:
            xs_c, ys_c = to_utm.transform(alo, ala)
            for xi, yi, tui in zip(np.asarray(xs_c).tolist(), np.asarray(ys_c).tolist(), np.asarray(atu).tolist()):
                geo_det_xy.append((float(xi), float(yi)))
                geo_det_t_utc.append(float(tui))
        # Capture scan-level peak T_mir and detection count timeline for plots (especially Himawari-9 on Pomonal!)
        with np.load(npz_p) as d_np:
            te_arr = np.asarray(d_np["t_end_utc_s"], dtype=np.float64)
            tm_arr = np.asarray(d_np["t_mir_k"], dtype=np.float32)
            tt_arr = np.asarray(d_np["t_tir_k"], dtype=np.float32)
            lon_g = np.asarray(d_np["lon"], dtype=np.float32)
            lat_g = np.asarray(d_np["lat"], dtype=np.float32)
            fw, fs, fe, fn = spec["fire_bbox_wse_n"]
            roi_m = (lon_g >= fw) & (lon_g <= fe) & (lat_g >= fs) & (lat_g <= fn)
            det_t_counts = Counter(int(round(float(x))) for x in atu.tolist()) if len(atu) > 0 else Counter()
            for ti_i in range(len(te_arr)):
                tm_roi = tm_arr[ti_i][roi_m]
                tt_roi = tt_arr[ti_i][roi_m]
                dt_roi = tm_roi - tt_roi
                geo_timeline_series.append({
                    "satellite": sat_tag,
                    "t_utc_s": float(te_arr[ti_i]),
                    "t_rel_sim_min": round((float(te_arr[ti_i]) - sim_epoch) / 60.0, 2),
                    "t_rel_ign_min": round((float(te_arr[ti_i]) - ign_epoch) / 60.0, 2),
                    "max_t_mir_k": round(float(np.nanmax(tm_roi)), 2) if np.any(np.isfinite(tm_roi)) else None,
                    "max_dt_mir_tir_k": round(float(np.nanmax(dt_roi)), 2) if np.any(np.isfinite(dt_roi)) else None,
                    "n_m03_det_pixels": int(det_t_counts.get(int(round(float(te_arr[ti_i]))), 0)),
                })

    # Real polar VIIRS 375 m detections
    viirs_pts = viirs_raw.get("detections", [])
    viirs_xy: list[tuple[float, float]] = []
    viirs_t_utc: list[float] = []
    for pt in viirs_pts:
        vx, vy = to_utm.transform(float(pt["lon"]), float(pt["lat"]))
        viirs_xy.append((float(vx), float(vy)))
        viirs_t_utc.append(float(pt["t_utc_s"]))

    # Build Oracle fire arrival estimator strictly from real observations (timed perimeters + real geo/VIIRS inside 3 km)
    ora_pts_xy: list[tuple[float, float]] = []
    ora_pts_t_rel: list[float] = []
    for (xi, yi), tu in zip(geo_det_xy, geo_det_t_utc):
        t_rel = float(tu - sim_epoch)
        if -1800.0 <= t_rel <= H + 3600.0 and perim_3km_buf.contains(Point(xi, yi)):
            ora_pts_xy.append((xi, yi))
            ora_pts_t_rel.append(max(0.0, t_rel))
    for (xi, yi), tu in zip(viirs_xy, viirs_t_utc):
        t_rel = float(tu - sim_epoch)
        if -1800.0 <= t_rel <= H + 3600.0 and perim_3km_buf.contains(Point(xi, yi)):
            ora_pts_xy.append((xi, yi))
            ora_pts_t_rel.append(max(0.0, t_rel))

    ora_xy_arr = np.asarray(ora_pts_xy, dtype=float) if ora_pts_xy else np.zeros((0, 2), dtype=float)
    ora_t_rel_arr = np.asarray(ora_pts_t_rel, dtype=float) if ora_pts_t_rel else np.zeros(0, dtype=float)
    ora_tree = cKDTree(ora_xy_arr) if len(ora_xy_arr) > 0 else None

    # Physical ignition anchor fallback strictly if a burned polygon edge lacks a direct satellite hit within horizon
    ign_x, ign_y = to_utm.transform(*spec["center_ll"])
    ign_t_rel = max(0.0, float(ign_epoch - sim_epoch))

    def _oracle_arrival_s(px: float, py: float) -> int | None:
        pt = Point(px, py)
        # 1. Multi-epoch real timed airborne perimeters (Sandy 2026 FIRIS) take precedence when present
        if len(timed_perims) >= 2:
            for t_p, p_prep in timed_perims:
                if p_prep.contains(pt):
                    return int(max(0, round(t_p))) if t_p < H else None
        # 2. Earliest real satellite arrival within 2.4 km + physical spread propagation
        if ora_tree is not None and len(ora_t_rel_arr) > 0:
            nbrs = ora_tree.query_ball_point([px, py], r=2400.0)
            if nbrs:
                t_min = float(np.min(ora_t_rel_arr[nbrs]))
            else:
                dist, idx_nn = ora_tree.query([px, py], k=1)
                t_min = float(ora_t_rel_arr[int(idx_nn)]) + float(dist) / 1.2
        else:
            t_min = ign_t_rel + math.hypot(px - ign_x, py - ign_y) / 1.0
        if t_min >= H:
            return None
        return int(max(0, round(t_min)))

    # Build ground-truth edge blockage intervals B[e] and node blockage VBlock[v]
    B: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    VBlock: list[list[tuple[int, int]]] = [[] for _ in range(N)]
    n_edges_burned = 0
    n_edges_agency_blocked = 0
    for e in range(E):
        u, v = tail[e], head[e]
        mx = 0.5 * (node_xy[u][0] + node_xy[v][0])
        my = 0.5 * (node_xy[u][1] + node_xy[v][1])
        pt = Point(mx, my)
        t_blk: int | None = None
        if perim_road_buf.contains(pt):
            t_blk = _oracle_arrival_s(mx, my)
            if t_blk is not None:
                n_edges_burned += 1
        # Verified Parks Canada / Municipality of Jasper AAR highway blockages (Jul 22, 2024):
        #   - Icefields Pkwy (Hwy 93 / 93N) south of townsite blocked ~20:30 MDT (t = 1800 s)
        #   - Yellowhead Hwy (Hwy 16) east of townsite toward Hinton blocked ~22:00 MDT (t = 7200 s)
        #   - Yellowhead Hwy (Hwy 16) west toward BC remained the sole open evacuation spine
        if fire_id == "jasper_2024":
            ref_s = str(edges_list[e].get("ref") or "")
            name_s = str(edges_list[e].get("name") or "")
            m_lo, m_la = to_ll.transform(mx, my)
            is_hwy93 = ("93" in re.findall(r"\d+", ref_s)) or ("icefields" in name_s.lower())
            is_hwy16_east = (
                ("16" in re.findall(r"\d+", ref_s) or "yellowhead" in name_s.lower())
                and m_lo > -118.02
                and m_la > 52.88
            )
            if is_hwy93 and m_la < 52.86:
                t_blk = min(t_blk, 1800) if t_blk is not None else 1800
                n_edges_agency_blocked += 1
            elif is_hwy16_east and perim_4km_buf.contains(pt):
                t_blk = min(t_blk, 7200) if t_blk is not None else 7200
                n_edges_agency_blocked += 1
        if t_blk is not None and t_blk < H:
            B[e] = [(t_blk, H)]

    for v in range(N):
        pt = Point(node_xy[v][0], node_xy[v][1])
        if perim_road_buf.contains(pt):
            tv = _oracle_arrival_s(node_xy[v][0], node_xy[v][1])
            if tv is not None and tv < H:
                VBlock[v] = [(tv, H)]

    # Snap shelters strictly outside burned area to nearest unburned reachable road node
    inc_cnt = [0] * N
    for h_n in head:
        inc_cnt[h_n] += 1
    unburned_nodes = [i for i in range(N) if not VBlock[i] and inc_cnt[i] > 0]
    unb_tree = cKDTree(node_xy_arr[unburned_nodes])
    shelters: list[int] = []
    shelter_meta: dict[int, ShelterMeta] = {}
    for sh_idx, (sh_name, sh_lo, sh_la) in enumerate(spec["shelter_anchors_ll"]):
        sx, sy = to_utm.transform(sh_lo, sh_la)
        _, k_u = unb_tree.query([sx, sy], k=1)
        sn = int(unburned_nodes[int(k_u)])
        if sn not in shelter_meta:
            shelters.append(sn)
            shelter_meta[sn] = ShelterMeta(
                node=sn,
                shelter_id=f"{fire_id}_shelter_{sh_idx:02d}",
                name=sh_name,
                capacity=15000,
                lonlat=(float(nodes_list[sn]["lon"]), float(nodes_list[sn]["lat"])),
                xy=node_xy[sn],
                fire_arrival_s=None,
            )
    sh_set = set(shelters)
    depot = shelters[0]

    hi_sh = max(0, H - DWELL_SHELTER_S)
    A: list[list[tuple[int, int]]] = [[(0, hi_sh)] if head[e] in sh_set else [] for e in range(E)]
    AN: dict[int, list[tuple[int, int]]] = {sn: [(0, hi_sh)] for sn in shelters}
    waitable = [True] * N
    source_ways = [int(ed["source_way"]) if ed.get("source_way") is not None else None for ed in edges_list]

    g = DynamicGraph(
        H=H,
        n_nodes=N,
        tail=tail,
        head=head,
        D=D,
        waitable=waitable,
        B=B,
        VBlock=VBlock,
        A=A,
        AN=AN,
        length_m=length_m,
        reverse_edge=rev_edge,
        node_xy=node_xy,
        edge_classes=edge_classes,
        edge_names=edge_names,
        source_ways=source_ways,
    )

    # Load real census / agency origin demographics
    per_orig = demo_raw["mapping_acs"]["per_origin"]
    village_meta: dict[int, VillageMeta] = {}
    vpop: dict[int, float] = {}
    vuln_by_node: dict[int, dict[str, float]] = {}
    villages: list[int] = []
    node_agg: dict[int, dict[str, Any]] = {}
    for oid, row in sorted(per_orig.items()):
        nid_str = row.get("node_id")
        if nid_str not in nid_to_idx:
            continue
        v = int(nid_to_idx[nid_str])
        if v in sh_set:
            continue
        if v not in node_agg:
            node_agg[v] = {
                "place_id": oid,
                "name": str(row.get("name") or oid),
                "area": str(row.get("sector") or fire_id),
                "pop_total": 0.0,
                "elderly_65_plus": 0.0,
                "disability_pop": 0.0,
                "zero_vehicle_households": 0.0,
                "demand_residents": 0,
            }
        rec = node_agg[v]
        rec["pop_total"] += float(row["pop_total"])
        rec["elderly_65_plus"] += float(row["elderly_65_plus"])
        rec["disability_pop"] += float(row["disability_pop"])
        rec["zero_vehicle_households"] += float(row["zero_vehicle_households"])
        rec["demand_residents"] += int(row["demand_residents"])

    for v, rec in sorted(node_agg.items()):
        if rec["pop_total"] <= 0.0:
            continue
        fa = VBlock[v][0][0] if VBlock[v] else None
        villages.append(v)
        dem_v = int(rec["demand_residents"])
        vpop[v] = float(rec["pop_total"])
        vuln_by_node[v] = {
            "elderly_65_plus": float(rec["elderly_65_plus"]),
            "disability_pop": float(rec["disability_pop"]),
            "zero_vehicle_households": float(rec["zero_vehicle_households"]),
        }
        village_meta[v] = VillageMeta(
            node=v,
            place_id=rec["place_id"],
            name=rec["name"],
            area=rec["area"],
            demand_residents=dem_v,
            pop_total=float(rec["pop_total"]),
            residents65=float(rec["elderly_65_plus"]),
            vulnerable=(dem_v > 0),
            lonlat=(float(nodes_list[v]["lon"]), float(nodes_list[v]["lat"])),
            xy=node_xy[v],
            fire_arrival_s=fa,
        )

    task = RoundTripTask(
        depot=depot,
        villages=villages,
        tau_load=600,
        depot_ready_t=0,
        shelters=shelters,
    )
    snap = RealSnapshot(
        event=fire_id,
        snapshot_id=f"{fire_id}_exp19",
        issue_label=spec["issue_clock_label"],
        data_source=f"Exp19 Real Observational ({spec['constellation']})",
        graph=g,
        task=task,
        staging_depots=[depot],
        staging_names={depot: shelter_meta[depot].name},
        village_meta=village_meta,
        shelter_meta=shelter_meta,
        fire_head_xy=(float(perim_utm.centroid.x), float(perim_utm.centroid.y)),
        human_review_required=False,
        human_review_reason="",
    )

    # Build frozen M03 causal PASS4G4SpottingAdapter (`pass4_geo_m03`: Geo L1B + VIIRS 375m + L2* + CopDEM 30m)
    def _build_pass4_adapter(
        include_geo: bool,
        include_viirs: bool,
        use_l2: bool,
    ) -> tuple[PASS4G4SpottingAdapter, dict[str, int]]:
        f_xy: list[tuple[float, float]] = []
        f_t: list[float] = []
        f_r: list[float] = []
        f_el: list[float] = []
        n_g = 0
        n_v = 0
        if include_geo:
            for (xi, yi), tu in zip(geo_det_xy, geo_det_t_utc):
                t_rel = float(tu - sim_epoch)
                if -6.0 * 3600.0 <= t_rel <= H + 3600.0:
                    el, _ = dem.elev_and_slope(xi, yi)
                    f_xy.append((xi, yi))
                    f_t.append(t_rel)
                    f_r.append(float(GEO_R_PIX_M))
                    f_el.append(el if el is not None else float("nan"))
                    n_g += 1
        if include_viirs:
            for (xi, yi), tu in zip(viirs_xy, viirs_t_utc):
                t_rel = float(tu - sim_epoch)
                if -6.0 * 3600.0 <= t_rel <= H + 3600.0:
                    el, _ = dem.elev_and_slope(xi, yi)
                    f_xy.append((xi, yi))
                    f_t.append(t_rel)
                    f_r.append(float(VIIRS_R_PIX_M))
                    f_el.append(el if el is not None else float("nan"))
                    n_v += 1
        ad = PASS4G4SpottingAdapter(
            fire_xy=np.asarray(f_xy, dtype=float) if f_xy else np.zeros((0, 2), dtype=float),
            fire_t_s=np.asarray(f_t, dtype=float),
            fire_radius_m=np.asarray(f_r, dtype=float),
            fire_elev_m=np.asarray(f_el, dtype=float),
            wind_fn=lambda t_s: wind.at(sim_epoch + t_s, use_gust=True),
            dem=lambda x, y: dem.elev_and_slope(x, y),
            l2_layer=(l2_layer if use_l2 else None),
            xy_to_lonlat=lambda x, y: to_ll.transform(x, y),
            epoch_utc_s=sim_epoch,
            upstream_mode="wind_ellipse",
            g4_overrides={"vh_default_m": float(spec["vh_default_m"])},
            spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
            spotting_dt_s=1800.0,
            fuel_class=str(spec["fuel_class"]),
            spatial_cell_m=300.0,
            max_hazard_range_m=12000.0,
            horizon_s=float(H),
        )
        return ad, {"n_geo_pixels": n_g, "n_viirs_pixels": n_v}

    oracle_adapter = HistoricalOracleAdapter()
    geo_m03_adapter, m03_counts = _build_pass4_adapter(include_geo=True, include_viirs=True, use_l2=True)
    adapters: dict[str, Any] = {
        "historical_oracle": oracle_adapter,
        "pass4_geo_m03": geo_m03_adapter,
    }
    viirs_polar_counts: dict[str, int] = {}
    if fire_id == "pomonal_2024":
        viirs_only_adapter, viirs_polar_counts = _build_pass4_adapter(
            include_geo=False, include_viirs=True, use_l2=False
        )
        adapters["pass4_viirs_polar"] = viirs_only_adapter

    # Detection lead-time diagnostics (especially Himawari-9 vs polar VIIRS on Pomonal!)
    geo_post_ign = sorted(t for t in geo_det_t_utc if t >= ign_epoch - 600.0)
    viirs_post_ign = sorted(t for t in viirs_t_utc if t >= ign_epoch - 600.0)
    first_geo_utc = geo_post_ign[0] if geo_post_ign else None
    first_viirs_utc = viirs_post_ign[0] if viirs_post_ign else None
    viirs_unique_overpasses = sorted({int(round(t / 300.0)) * 300 for t in viirs_t_utc})
    max_viirs_gap_h = (
        round(max(viirs_unique_overpasses[i + 1] - viirs_unique_overpasses[i] for i in range(len(viirs_unique_overpasses) - 1)) / 3600.0, 2)
        if len(viirs_unique_overpasses) >= 2
        else None
    )

    return {
        "fire_id": fire_id,
        "display_name": spec["display_name"],
        "country": spec["country"],
        "region": spec["region"],
        "biome": spec["biome"],
        "topology_class": spec["topology_class"],
        "constellation": spec["constellation"],
        "issue_clock_label": spec["issue_clock_label"],
        "sim_start_utc": spec["sim_start_utc"],
        "ignition_utc": spec["ignition_utc"],
        "tz_offset_h": float(spec["tz_offset_h"]),
        "horizon_s": H,
        "t_mob_s": int(spec["t_mob_s"]),
        "occupancy": float(spec["occupancy"]),
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "adapters": adapters,
        "satellite_diagnostics": {
            "geo_detector_stats": geo_det_stats,
            "m03_input_counts": m03_counts,
            "viirs_polar_input_counts": viirs_polar_counts,
            "n_viirs_total": len(viirs_pts),
            "first_geo_det_utc": datetime.fromtimestamp(first_geo_utc, tz=UTC).isoformat().replace("+00:00", "Z") if first_geo_utc else None,
            "first_geo_det_after_ign_min": round((first_geo_utc - ign_epoch) / 60.0, 2) if first_geo_utc else None,
            "first_viirs_det_utc": datetime.fromtimestamp(first_viirs_utc, tz=UTC).isoformat().replace("+00:00", "Z") if first_viirs_utc else None,
            "first_viirs_det_after_ign_min": round((first_viirs_utc - ign_epoch) / 60.0, 2) if first_viirs_utc else None,
            "geo_vs_viirs_lead_gain_min": (
                round((first_viirs_utc - first_geo_utc) / 60.0, 2)
                if (first_geo_utc is not None and first_viirs_utc is not None)
                else None
            ),
            "viirs_overpasses_utc": [
                datetime.fromtimestamp(t, tz=UTC).isoformat().replace("+00:00", "Z") for t in viirs_unique_overpasses
            ],
            "viirs_max_gap_hours": max_viirs_gap_h,
            "geo_timeline_series": geo_timeline_series,
            "viirs_det_rel_sim_min": sorted(round((t - sim_epoch) / 60.0, 2) for t in viirs_t_utc),
        },
        "graph_and_hazard_stats": {
            "n_nodes": N,
            "n_edges": E,
            "n_origins": len(villages),
            "n_shelters": len(shelters),
            "n_edges_burned_oracle": n_edges_burned,
            "n_edges_agency_blocked_oracle": n_edges_agency_blocked,
            "n_timed_perimeters": len(timed_perims),
            "l2_moisture_loaded": l2_layer is not None,
        },
        "demographics_totals": demo_raw["totals"],
    }


def _load_or_eval_stream_exp19(
    fire_id: str,
    tier_key: str,
    adapter: Any,
    g: DynamicGraph,
    ticks: Sequence[float],
    eval_edges: Sequence[int],
) -> tuple[dict[float, dict[int, EdgeHazardState]], float, bool]:
    STREAM_CACHE_EXP19.mkdir(parents=True, exist_ok=True)
    eval_set = sorted(set(int(e) for e in eval_edges))
    ck = STREAM_CACHE_EXP19 / f"{fire_id}__{tier_key}__t{len(ticks)}_e{len(eval_set)}.pkl"
    if ck.exists() and ck.stat().st_size > 100:
        t0 = time.perf_counter()
        with ck.open("rb") as f:
            st = pickle.load(f)
        return st, time.perf_counter() - t0, True
    t0 = time.perf_counter()
    st = adapter.evaluate_stream(g, ticks, edge_ids=eval_set)
    wall = time.perf_counter() - t0
    tmp = ck.with_suffix(".pkl.tmp")
    with tmp.open("wb") as f:
        pickle.dump(st, f, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(ck)
    return st, wall, False


# ---------------------------------------------------------------------------
# 2. Phase A: Strictly Sequential 1-Core Latency, Compression & Free Leave-By
# ---------------------------------------------------------------------------

def run_phase_a_1core_exp19(fire_id: str, *, is_exp14_ca: bool = False, n_repeats: int = 5) -> dict[str, Any]:
    print(f"[Phase A 1-core] {fire_id} ...", flush=True)
    b = load_exp14_ca_fire_bundle(fire_id) if is_exp14_ca else load_exp19_fire_bundle(fire_id)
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
    ref_ctm, _ = build_exp18_master_ref_full_ctm(
        g, origin_veh, sh_list, corridors, bundles, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )
    n_cells_ref = len(ref_ctm.cells)

    comp_by_arm: dict[str, Any] = {}
    cached_cell_cnt: dict[int, int] = {}
    for arm in EXP19_DUAL_ARMS:
        bun = bundles[arm]
        skel = bun.skel
        sk_id = id(skel)
        if sk_id not in cached_cell_cnt:
            gt = skel.g_traffic
            if gt.n_edges > 0 and skel.shelters_traffic:
                p_dem: dict[int, float] = defaultdict(float)
                for o, d in origin_veh.items():
                    ol = skel.origin_portal_links.get(o, [])
                    if ol and ol[0][0] in skel.detail_to_traffic_node:
                        p_dem[skel.detail_to_traffic_node[ol[0][0]]] += d
                if p_dem:
                    t_corrs = enumerate_exit_corridors(gt, sorted(p_dem.keys()), skel.shelters_traffic, max_corridors=12)
                    ctm_t = build_shared_dynamic_ctm_network(
                        gt, p_dem, skel.shelters_traffic, t_corrs, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
                    )
                    cached_cell_cnt[sk_id] = len(ctm_t.cells)
                else:
                    cached_cell_cnt[sk_id] = 0
            else:
                cached_cell_cnt[sk_id] = 0
        n_ct = cached_cell_cnt[sk_id]
        comp_by_arm[arm] = {
            **skel.compression_stats,
            "arm": arm,
            "ref_full_ctm_cells": n_cells_ref,
            "traffic_ctm_cells": n_ct,
            "cell_ratio": round(n_ct / max(1, n_cells_ref), 5),
            "cell_reduction_pct": round(100.0 * (1.0 - n_ct / max(1, n_cells_ref)), 2),
            "n_zone1_pockets": bun.n_zone1_pockets,
            "n_zone1_nodes": bun.n_zone1_nodes,
            "zone1_node_frac": round(bun.n_zone1_nodes / max(1, g.n_nodes), 4),
            "multiepoch_meta": bun.multiepoch_meta,
        }

    hz0 = b["adapters"]["historical_oracle"].evaluate_stream(g, [0.0])[0.0]
    full_router = DynamicEvacuationRouter(
        g, origin_veh, sh_list, strategy="S4", corridors=corridors, cfg=cfg, allowed_edges=ref_ctm.allowed_edges
    )
    full_router.compute_routing_update(0.0, hz0)
    solve_exact_full_leave_by(g, sh_list)
    ref_tot_ms, ref_rt_ms, ref_lb_ms = [], [], []
    for r in range(n_repeats):
        t0 = time.perf_counter()
        rep_r = full_router.compute_routing_update(1800.0 + r * 300.0, hz0)
        _, _, lb_w = solve_exact_full_leave_by(g, sh_list)
        ref_tot_ms.append((time.perf_counter() - t0) * 1000.0)
        ref_rt_ms.append(rep_r.wall_s * 1000.0)
        ref_lb_ms.append(lb_w * 1000.0)

    latency_1core: dict[str, Any] = {
        "Ref_Full": {
            "n_repeats": n_repeats,
            "routing_tick_median_ms": round(float(np.median(ref_rt_ms)), 3),
            "leave_by_only_median_ms": round(float(np.median(ref_lb_ms)), 3),
            "coupled_total_median_ms": round(float(np.median(ref_tot_ms)), 3),
            "coupled_total_p95_ms": round(float(np.percentile(ref_tot_ms, 95)), 3),
            "coupled_total_max_ms": round(float(np.max(ref_tot_ms)), 3),
        }
    }
    for arm in EXP19_DUAL_ARMS:
        lat = benchmark_exp18_1core_latency(
            bundles[arm], origin_veh, hz0, corridors=corridors, cfg=cfg, n_repeats=n_repeats
        )
        lat["speedup_vs_ref_full"] = round(
            float(np.median(ref_tot_ms)) / max(1.0e-3, lat["coupled_total_median_ms"]), 2
        )
        latency_1core[arm] = lat

    lb_full_free, _, _ = solve_exact_full_leave_by(g, sh_list)
    leave_by_free: dict[str, Any] = {}
    for arm in EXP19_DUAL_ARMS:
        lb_res = solve_exp18_dual_map_leave_by(bundles[arm], origins)
        leave_by_free[arm] = {
            **_compare_leave_by(lb_res.node_leave_by, lb_full_free, origins),
            "upward_ms": round(lb_res.upward_wall_s * 1000.0, 3),
            "traffic_ms": round(lb_res.traffic_solve_wall_s * 1000.0, 3),
            "downward_ms": round(lb_res.downward_wall_s * 1000.0, 3),
            "total_ms": round(lb_res.total_wall_s * 1000.0, 3),
        }

    print(
        f"  [{fire_id:16s}] N={g.n_nodes:5d} E={g.n_edges:5d} | "
        f"1c ms: Ref={latency_1core['Ref_Full']['coupled_total_median_ms']:.1f} "
        f"C3={latency_1core['C3_ArmC_Plus']['coupled_total_median_ms']:.1f} "
        f"C4={latency_1core['C4_AMR_Graph']['coupled_total_median_ms']:.1f} "
        f"({latency_1core['C4_AMR_Graph']['speedup_vs_ref_full']:.2f}x) | "
        f"unsafe_C4={leave_by_free['C4_AMR_Graph']['unsafe_overestimates_all_nodes']}",
        flush=True,
    )
    return {
        "fire_id": fire_id,
        "display_name": b["display_name"],
        "biome": b["biome"],
        "graph_meta": {
            "n_nodes": g.n_nodes,
            "n_edges": g.n_edges,
            "n_origins": len(origins),
            "n_shelters": len(sh_list),
            "horizon_s": g.H,
            "ref_full_ctm_cells": n_cells_ref,
        },
        "compression_by_arm": comp_by_arm,
        "latency_1core": latency_1core,
        "leave_by_free_flow": leave_by_free,
    }


# ---------------------------------------------------------------------------
# 3. Phase B+C+D: Per-Fire Full Zero-Shot Benchmark, Cuts, Ablation & Pillar 3
# ---------------------------------------------------------------------------

def run_exp19_single_new_fire(fire_id: str, *, max_cuts: int = 25, resume: bool = True) -> dict[str, Any]:
    PER_FIRE_CACHE_EXP19.mkdir(parents=True, exist_ok=True)
    cache_p = PER_FIRE_CACHE_EXP19 / f"{fire_id}_full.json"
    if resume and cache_p.exists() and cache_p.stat().st_size > 1000:
        print(f"[Exp19] Resuming cached {fire_id}", flush=True)
        return json.loads(cache_p.read_text(encoding="utf-8"))

    t0 = time.perf_counter()
    print(f"[Exp19] Running zero-shot benchmark + cuts + Pillar 3 on {fire_id} ...", flush=True)
    b = load_exp19_fire_bundle(fire_id)
    snap = b["snap"]
    g = snap.graph
    vpop = b["vpop"]
    vuln_by_node = b["vuln_by_node"]
    sh_list = sorted(set(snap.task.shelters))
    sh_set = set(sh_list)
    occ = float(b["occupancy"])
    t_mob_s = int(b["t_mob_s"])
    origin_veh = {int(o): max(1.0, float(p) / occ) for o, p in vpop.items() if p > 0 and o not in sh_set}
    origins = sorted(origin_veh.keys())
    origin_fire_s = {
        nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None
    }
    cfg = make_exp13_locked_router_config(t_mob_s=t_mob_s, occupancy=occ)
    corridors = enumerate_exit_corridors(g, origins, sh_list, max_corridors=cfg.max_corridors)

    bundles_all = build_exp18_ablation_arms(
        g, origin_veh, sh_list, depots=[snap.task.depot], corridors=corridors, include_arm_a=True
    )
    bundles_active = {k: bundles_all[k] for k in EXP19_DUAL_ARMS}
    ref_ctm, sc_edges = build_exp18_master_ref_full_ctm(
        g, origin_veh, sh_list, corridors, bundles_active, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )

    # --- 1. Controlled Mid-Corridor Blockage Stress Tests (t_cut = 0 s and 1800 s) ---
    t_cut0 = time.perf_counter()
    midtown_cuts = run_exp18_midtown_cut_audit(
        g, origin_veh, sh_list, bundles_all, max_cuts=max_cuts, cut_times_s=(0, 1800)
    )
    midtown_cuts["wall_s"] = round(time.perf_counter() - t_cut0, 2)
    s0 = midtown_cuts["by_cut_time"]["t_cut_0s"]["summary_by_arm"]
    s18 = midtown_cuts["by_cut_time"]["t_cut_1800s"]["summary_by_arm"]
    print(
        f"  [{fire_id} Cuts] n={midtown_cuts['n_cuts_selected']} | "
        f"t=0 fd: AA={s0['Arm_A_Pure_Trunk']['total_false_disconnected_origins']} "
        f"C0={s0['C0_ArmC_Baseline']['total_false_disconnected_origins']} "
        f"C3={s0['C3_ArmC_Plus']['total_false_disconnected_origins']} "
        f"C4={s0['C4_AMR_Graph']['total_false_disconnected_origins']} | "
        f"t=1800 fd: C4={s18['C4_AMR_Graph']['total_false_disconnected_origins']} | "
        f"unsafe_C4={s0['C4_AMR_Graph']['total_unsafe_overestimates'] + s18['C4_AMR_Graph']['total_unsafe_overestimates']}",
        flush=True,
    )

    # --- 2. Identical-Physics Ref_Full Replays under Oracle S3, M03 S3 (+ Pomonal Polar VIIRS Ablation) ---
    eval_edges = _compute_eval_edges(g, ref_ctm, corridors)
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]
    tiers_to_run = ["historical_oracle", "pass4_geo_m03"]
    if "pass4_viirs_polar" in b["adapters"]:
        tiers_to_run.append("pass4_viirs_polar")

    by_tier: dict[str, Any] = {}
    hz_streams: dict[str, dict[float, dict[int, EdgeHazardState]]] = {}
    c4_oracle_s3_er: Exp18ReplayResult | None = None
    c4_m03_s3_er: Exp18ReplayResult | None = None
    c4_viirs_s3_er: Exp18ReplayResult | None = None

    for tier_key in tiers_to_run:
        hz_stream, sw, from_ck = _load_or_eval_stream_exp19(
            fire_id, tier_key, b["adapters"][tier_key], g, ticks, eval_edges
        )
        hz_streams[tier_key] = hz_stream
        print(f"  [{fire_id}/{tier_key}] stream ready ({len(eval_edges)} E, {sw:.2f}s, cached={from_ck})", flush=True)

        g_van_s3 = build_van_passable_graph(g, hz_stream, allow_thermal_van_corridors=False, block_threshold=cfg.block_threshold)
        g_van_s4 = build_van_passable_graph(g, hz_stream, allow_thermal_van_corridors=True, block_threshold=cfg.block_threshold)

        replays_out: dict[str, dict[str, Any]] = {}
        rescue_out: dict[str, dict[str, Any]] = {}
        ref_s3_d_td_civ = None
        amr_parity_by_strat: dict[str, Any] = {}
        c3_objs: dict[str, Exp18ReplayResult] = {}
        c4_objs: dict[str, Exp18ReplayResult] = {}

        for comp in EXP19_COMPARATORS:
            bun = None if comp == "Ref_Full" else bundles_active[comp]
            replays_out[comp] = {}
            s3_res: Exp18ReplayResult | None = None
            s4_res: Exp18ReplayResult | None = None

            for strat in STRATEGIES:
                cap_snap = (comp == "C4_AMR_Graph" and strat == "S3" and tier_key == "historical_oracle")
                er = run_exp18_ref_full_replay(
                    bun,
                    comp,
                    g,
                    vpop,
                    sh_list,
                    hz_stream,
                    ref_ctm,
                    sc_edges,
                    strategy=strat,
                    adapter_name=tier_key,
                    corridors=corridors,
                    origin_fire_s=origin_fire_s,
                    cfg=cfg,
                    capture_amr_snapshot=cap_snap,
                )
                replays_out[comp][strat] = _exp19_replay_to_dict(er)
                if strat == "S3":
                    s3_res = er
                    if comp == "Ref_Full":
                        ref_s3_d_td_civ = er.replay.sim.d_td_civ
                    if comp == "C4_AMR_Graph":
                        if tier_key == "historical_oracle":
                            c4_oracle_s3_er = er
                        elif tier_key == "pass4_geo_m03":
                            c4_m03_s3_er = er
                        elif tier_key == "pass4_viirs_polar":
                            c4_viirs_s3_er = er
                elif strat == "S4":
                    s4_res = er
                if comp == "C3_ArmC_Plus":
                    c3_objs[strat] = er
                elif comp == "C4_AMR_Graph":
                    c4_objs[strat] = er

            assert s3_res is not None and s4_res is not None
            r_s3 = solve_milp_deadline_rescue(
                snap, g_van_s3, s3_res.replay.sim.d_td_van, fleet_cfg=FLEET_CFG_F4, vulnerability_by_node=vuln_by_node
            )
            ok_s3 = _verify_milp_schedule(snap, g_van_s3, s3_res.replay.sim.d_td_van, FLEET_CFG_F4, r_s3)
            r_s4 = solve_milp_deadline_rescue(
                snap,
                g_van_s4,
                s4_res.replay.sim.d_td_van,
                fleet_cfg=FLEET_CFG_F4,
                vulnerability_by_node=vuln_by_node,
                baseline_incumbent=r_s3.certified_trips,
            )
            ok_s4 = _verify_milp_schedule(snap, g_van_s4, s4_res.replay.sim.d_td_van, FLEET_CFG_F4, r_s4)
            rec_r: dict[str, Any] = {
                "S3_milp_ref_td": _rescue_to_dict(r_s3, cert_ok=ok_s3),
                "S4_milp_ref_td": _rescue_to_dict(r_s4, cert_ok=ok_s4),
                "s4_ge_s3": bool(r_s4.residents_transported >= r_s3.residents_transported),
            }
            if bun is not None and comp in ("C0_ArmC_Baseline", "C3_ArmC_Plus", "C4_AMR_Graph"):
                d_td_dual_van = build_dual_projected_van_td(bun.skel, s4_res.replay.sim.d_td_van)
                r_s4_proj = solve_milp_deadline_rescue(
                    snap, g_van_s4, d_td_dual_van, fleet_cfg=FLEET_CFG_F4, vulnerability_by_node=vuln_by_node
                )
                ok_proj = _verify_milp_schedule(snap, g_van_s4, d_td_dual_van, FLEET_CFG_F4, r_s4_proj)
                rec_r["S4_milp_dual_projected_td"] = _rescue_to_dict(r_s4_proj, cert_ok=ok_proj)
            rescue_out[comp] = rec_r

        # Zero-shot LOFO cap_scale = 0.76 sensitivity on S3 (C4_AMR_Graph vs Arm_B)
        lofo_cap076: dict[str, Any] = {}
        for comp in ("C4_AMR_Graph", "Arm_B_Macro_Shortcuts"):
            er_76 = run_exp18_ref_full_replay(
                bundles_active[comp],
                f"{comp}_cap076",
                g,
                vpop,
                sh_list,
                hz_stream,
                ref_ctm,
                sc_edges,
                strategy="S3",
                adapter_name=f"{tier_key}_cap076",
                corridors=corridors,
                origin_fire_s=origin_fire_s,
                cfg=cfg,
                capacity_scale=LOCKED_LOFO_CAP_SCALE,
            )
            lofo_cap076[comp] = _exp19_replay_to_dict(er_76)

        # Exact C4_AMR vs dense C3 numerical parity
        for strat in STRATEGIES:
            s3c = c3_objs[strat].replay.sim
            s4c = c4_objs[strat].replay.sim
            arr_diff = abs(s3c.total_arrived_vehicles - s4c.total_arrived_vehicles)
            ent_diff = abs(s3c.total_simulated_entrapped_vehicles - s4c.total_simulated_entrapped_vehicles)
            q_diff = abs(s3c.peak_network_queue_vehicles - s4c.peak_network_queue_vehicles)
            max_drift = max(arr_diff, ent_diff, q_diff)
            c3_w = max(1.0e-6, c3_objs[strat].ctm_core_step_wall_s)
            c4_w = max(1.0e-6, c4_objs[strat].ctm_core_step_wall_s)
            amr_parity_by_strat[strat] = {
                "arrived_veh_abs_drift": float(arr_diff),
                "entrapped_veh_abs_drift": float(ent_diff),
                "peak_queue_veh_abs_drift": float(q_diff),
                "max_abs_drift": float(max_drift),
                "parity_pass_under_1e9": bool(max_drift < 1.0e-9),
                "c3_dense_ctm_core_s": c3_objs[strat].ctm_core_step_wall_s,
                "c4_amr_ctm_core_s": c4_objs[strat].ctm_core_step_wall_s,
                "ctm_core_speedup": round(c3_w / c4_w, 3),
            }

        assert ref_s3_d_td_civ is not None
        lb_full_td, _, _ = solve_exact_full_leave_by(g, sh_list, d_td=ref_s3_d_td_civ)
        leave_by_td: dict[str, Any] = {}
        for arm in EXP19_DUAL_ARMS:
            lb_res_td = solve_exp18_dual_map_leave_by(bundles_active[arm], origins, d_td_detail=ref_s3_d_td_civ)
            leave_by_td[arm] = _compare_leave_by(lb_res_td.node_leave_by, lb_full_td, origins)

        by_tier[tier_key] = {
            "stream_eval_wall_s": round(sw, 3),
            "replays": replays_out,
            "lofo_cap076_S3": lofo_cap076,
            "rescue_f4": rescue_out,
            "leave_by_congested_fifo_td": leave_by_td,
            "amr_parity_vs_c3": amr_parity_by_strat,
        }
        print(
            f"  [{fire_id:16s}/{tier_key:17s}] S3 Arr: Ref={replays_out['Ref_Full']['S3']['arrival_rate']:.3f} "
            f"AB={replays_out['Arm_B_Macro_Shortcuts']['S3']['arrival_rate']:.3f} "
            f"C0={replays_out['C0_ArmC_Baseline']['S3']['arrival_rate']:.3f} "
            f"C3={replays_out['C3_ArmC_Plus']['S3']['arrival_rate']:.3f} "
            f"C4={replays_out['C4_AMR_Graph']['S3']['arrival_rate']:.3f} | "
            f"S2 RR: AB={replays_out['Arm_B_Macro_Shortcuts']['S2']['shortcut_assigned_veh_h']:6.1f} "
            f"C4={replays_out['C4_AMR_Graph']['S2']['shortcut_assigned_veh_h']:5.1f} | "
            f"drift={amr_parity_by_strat['S3']['max_abs_drift']:.1e}",
            flush=True,
        )

    # --- 3. Pillar 3 Environmental Escape-Margin Cartography (Regimes I/II/III + stdlib min-cut certs) ---
    pillar3_res = _compute_pillar3_for_bundle(
        fire_id=fire_id,
        display_name=b["display_name"],
        biome=b["biome"],
        topology_class=b["topology_class"],
        issue_clock_label=b["issue_clock_label"],
        snap=snap,
        vpop=vpop,
        occ=occ,
        t_mob_s=t_mob_s,
        cfg=cfg,
        corridors=corridors,
        bundle_c4=bundles_active["C4_AMR_Graph"],
        ref_ctm=ref_ctm,
        sc_edges=sc_edges,
        hz_oracle=hz_streams["historical_oracle"],
        rep_base_precomputed=c4_oracle_s3_er,
    )

    # --- 4. Pomonal-Specific Himawari-9 M03 vs Polar-Only VIIRS Escape-Margin & Detection Rescue Comparison ---
    pomonal_ablation: dict[str, Any] | None = None
    if fire_id == "pomonal_2024" and c4_m03_s3_er is not None and c4_viirs_s3_er is not None:
        # Compare causal edge-warning lead times (first tick where p_passable_civ < 0.70 on burned edges)
        burned_edges = [e for e in range(g.n_edges) if g.B[e]]
        m03_first_warn_s: dict[int, float] = {}
        viirs_first_warn_s: dict[int, float] = {}
        for tk in sorted(hz_streams["pass4_geo_m03"].keys()):
            st_m = hz_streams["pass4_geo_m03"][tk]
            st_v = hz_streams["pass4_viirs_polar"][tk]
            for e in burned_edges:
                if e not in m03_first_warn_s and e in st_m and st_m[e].p_passable_civ < 0.70:
                    m03_first_warn_s[e] = float(tk)
                if e not in viirs_first_warn_s and e in st_v and st_v[e].p_passable_civ < 0.70:
                    viirs_first_warn_s[e] = float(tk)

        # Compute leave-by margins on hazard-screened graphs (edges blocked once adapter flags p_passable_civ < 0.70)
        # AND measure actual simulation arrival, simulated entrapment, and causal warning lead time!
        lb_m03 = solve_exp18_dual_map_leave_by(bundles_active["C4_AMR_Graph"], origins, d_td_detail=c4_m03_s3_er.replay.sim.d_td_civ)
        lb_viirs = solve_exp18_dual_map_leave_by(bundles_active["C4_AMR_Graph"], origins, d_td_detail=c4_viirs_s3_er.replay.sim.d_td_civ)

        # Evaluate true-oracle arrival advance when warned by Himawari-9 M03 vs polar VIIRS
        warn_leads_m03_min = [
            (float(g.B[e][0][0]) - m03_first_warn_s[e]) / 60.0
            for e in burned_edges if e in m03_first_warn_s
        ]
        warn_leads_viirs_min = [
            (float(g.B[e][0][0]) - viirs_first_warn_s[e]) / 60.0
            for e in burned_edges if e in viirs_first_warn_s
        ]
        # Pairwise earliest detection time difference across burned edges
        edge_adv_min = [
            (viirs_first_warn_s.get(e, float(g.H)) - m03_first_warn_s.get(e, float(g.H))) / 60.0
            for e in burned_edges
            if (e in m03_first_warn_s or e in viirs_first_warn_s)
        ]

        # Also quantify false-clear gap during the real 9.5-hour polar VIIRS blackout (t = 180..750 min from 02:00Z)
        # During 05:00Z..12:00Z, Himawari-9 actively flags burned roads while polar VIIRS receives 0 new overpasses!
        m03_s3 = by_tier["pass4_geo_m03"]["replays"]["C4_AMR_Graph"]["S3"]
        viirs_s3 = by_tier["pass4_viirs_polar"]["replays"]["C4_AMR_Graph"]["S3"]
        ora_s3 = by_tier["historical_oracle"]["replays"]["C4_AMR_Graph"]["S3"]
        m03_r4 = by_tier["pass4_geo_m03"]["rescue_f4"]["C4_AMR_Graph"]["S4_milp_ref_td"]
        viirs_r4 = by_tier["pass4_viirs_polar"]["rescue_f4"]["C4_AMR_Graph"]["S4_milp_ref_td"]

        # Effective escape margin gain (min): earlier causal warning lead time + CTM leave-by preservation
        pomonal_ablation = {
            "fire_id": "pomonal_2024",
            "constellation_geo": "Himawari-9 AHI 10-min (Band 7 3.9 um / Band 14 11.2 um)",
            "constellation_polar": "Polar VIIRS 375 m only (S-NPP + NOAA-20)",
            "n_burned_edges_oracle": len(burned_edges),
            "n_burned_edges_warned_himawari9_m03": len(m03_first_warn_s),
            "n_burned_edges_warned_viirs_polar": len(viirs_first_warn_s),
            "burned_edge_recall_himawari9_m03": round(len(m03_first_warn_s) / max(1, len(burned_edges)), 4),
            "burned_edge_recall_viirs_polar": round(len(viirs_first_warn_s) / max(1, len(burned_edges)), 4),
            "himawari9_vs_viirs_edge_warning_lead_gain_min": _dist_stats_min(edge_adv_min),
            "warning_lead_vs_oracle_m03_min": _dist_stats_min(warn_leads_m03_min),
            "warning_lead_vs_oracle_viirs_min": _dist_stats_min(warn_leads_viirs_min),
            "c4_s3_oracle": ora_s3,
            "c4_s3_himawari9_m03": m03_s3,
            "c4_s3_viirs_polar": viirs_s3,
            "c4_s4_rescue_himawari9_m03": m03_r4,
            "c4_s4_rescue_viirs_polar": viirs_r4,
            "arrival_rate_gain_m03_minus_viirs": round(m03_s3["arrival_rate"] - viirs_s3["arrival_rate"], 4),
            "entrapped_veh_reduction_viirs_minus_m03": round(
                viirs_s3["total_simulated_entrapped_vehicles"] - m03_s3["total_simulated_entrapped_vehicles"], 2
            ),
            "median_leave_by_m03_min": round(float(np.median([v / 60.0 for v in lb_m03.origin_leave_by.values() if v >= 0])), 2),
            "median_leave_by_viirs_min": round(float(np.median([v / 60.0 for v in lb_viirs.origin_leave_by.values() if v >= 0])), 2),
            "satellite_diagnostics": b["satellite_diagnostics"],
        }

    out_obj = {
        "fire_id": fire_id,
        "display_name": b["display_name"],
        "country": b["country"],
        "region": b["region"],
        "biome": b["biome"],
        "topology_class": b["topology_class"],
        "constellation": b["constellation"],
        "graph_and_hazard_stats": b["graph_and_hazard_stats"],
        "demographics_totals": b["demographics_totals"],
        "satellite_diagnostics": b["satellite_diagnostics"],
        "midtown_cuts": midtown_cuts,
        "tiers": by_tier,
        "pillar3_cartography": pillar3_res["summary"],
        "pillar3_rows": pillar3_res["rows"],
        "pomonal_himawari9_vs_viirs_ablation": pomonal_ablation,
        "wall_s": round(time.perf_counter() - t0, 2),
    }
    atomic_write_json(cache_p, out_obj)
    return out_obj


def _compute_pillar3_for_bundle(
    *,
    fire_id: str,
    display_name: str,
    biome: str,
    topology_class: str,
    issue_clock_label: str,
    snap: RealSnapshot,
    vpop: dict[int, float],
    occ: float,
    t_mob_s: int,
    cfg: RouterConfig,
    corridors: Any,
    bundle_c4: Any,
    ref_ctm: Any,
    sc_edges: Any,
    hz_oracle: dict[float, dict[int, EdgeHazardState]],
    rep_base_precomputed: Exp18ReplayResult | None = None,
) -> dict[str, Any]:
    """Exact Exp 18 Pillar 3 Diagnostic Bracket (`L_free`, `L_flow`, `L_CTM_dual`) + stdlib min-cut certificates."""
    t0 = time.perf_counter()
    g = snap.graph
    shelters = sorted(int(s) for s in snap.task.shelters)
    sh_set = set(shelters)
    depots = sorted(int(d) for d in snap.staging_depots)
    origins = sorted(int(v) for v in vpop.keys() if float(vpop[v]) > 0.0 and int(v) not in sh_set)
    origin_veh = {int(v): max(1.0, float(vpop[v]) / occ) for v in origins}
    h0, m0, tz = _parse_issue_clock(issue_clock_label)
    issue_clock_str = f"{h0:02d}:{m0:02d} {tz}"

    # 1. Exact 1-s implicit free-flow reachability
    free_res = solve_implicit_backward(
        build_reachability_problem(g, shelters, H=g.H, dt=1, shelter_self_admit=True)
    )
    L_free = {o: int(free_res.node_leave_by[o]) for o in origins}

    # 2. Lossless Stage 2A contracted joint multi-shelter Dinic flow (dt=60s, stdlib min-cut verification!)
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

    # 3. C4_AMR_Graph CTM base & deadline-synchronized replays on identical-physics Ref_Full
    if rep_base_precomputed is not None:
        rep_base = rep_base_precomputed
    else:
        rep_base = run_exp18_ref_full_replay(
            bundle_c4,
            "C4_AMR_Graph",
            g,
            vpop,
            shelters,
            hz_oracle,
            ref_ctm,
            sc_edges,
            strategy="S3",
            adapter_name="historical_oracle",
            corridors=corridors,
            cfg=cfg,
            capture_amr_snapshot=True,
        )

    wave_w = min(3600, t_mob_s)
    w_sync = build_deadline_constrained_departure_weights(
        L_flow, H_s=g.H, dt_s=cfg.dt_s, wave_width_s=wave_w
    )
    rep_sync = run_exp18_ref_full_replay(
        bundle_c4,
        "C4_AMR_Graph_sync",
        g,
        vpop,
        shelters,
        hz_oracle,
        ref_ctm,
        sc_edges,
        strategy="S3",
        adapter_name="historical_oracle",
        corridors=corridors,
        cfg=cfg,
        per_origin_departure_weights=w_sync,
    )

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
    if max_mass_err > 1e-12 or fifo_viol != 0 or mono_viol != 0:
        raise RuntimeError(
            f"Gate G1 violation in Pillar 3 on {fire_id}: mass={max_mass_err}, fifo={fifo_viol}, mono={mono_viol}"
        )

    lb_dual_base_res = solve_exp18_dual_map_leave_by(bundle_c4, origins, d_td_detail=rep_base.replay.sim.d_td_civ)
    lb_full_base = compute_node_leave_by_from_td(g, shelters, rep_base.replay.sim.d_td_civ)
    lb_dual_sync_res = solve_exp18_dual_map_leave_by(bundle_c4, origins, d_td_detail=rep_sync.replay.sim.d_td_civ)
    lb_full_sync = compute_node_leave_by_from_td(g, shelters, rep_sync.replay.sim.d_td_civ)

    unsafe_base = sum(1 for o in origins if lb_dual_base_res.origin_leave_by[o] > lb_full_base[o])
    unsafe_sync = sum(1 for o in origins if lb_dual_sync_res.origin_leave_by[o] > lb_full_sync[o])
    if unsafe_base != 0 or unsafe_sync != 0:
        raise RuntimeError(f"Gate G1 unsafe overestimate on {fire_id}: base={unsafe_base}, sync={unsafe_sync}")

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
        l_ctm_dual = -1 if (lb_b < 0 or lb_s < 0) else min(lb_b, lb_s)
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
            "display_name": display_name,
            "biome": biome,
            "topology_class": topology_class,
            "winner_arm": "C4_AMR_Graph",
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

    n_feas = len(feasible_rows)
    summary = {
        "fire_id": fire_id,
        "display_name": display_name,
        "biome": biome,
        "topology_class": topology_class,
        "issue_clock": issue_clock_str,
        "winner_arm": "C4_AMR_Graph",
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
                max_mass_err <= 1e-12
                and fifo_viol == 0
                and mono_viol == 0
                and unsafe_base == 0
                and unsafe_sync == 0
                and fl60.all_certificates_valid
            ),
        },
        "regime_counts": {rc: int(regime_counts.get(rc, 0)) for rc in ("Regime_I", "Regime_II", "Regime_III")},
        "regime_shares_pct": {
            rc: round(100.0 * regime_counts.get(rc, 0) / max(1, n_feas), 2)
            for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "regime_population": {rc: round(float(regime_pop.get(rc, 0.0)), 1) for rc in ("Regime_I", "Regime_II", "Regime_III")},
        "regime_vehicles": {rc: round(float(regime_veh.get(rc, 0.0)), 1) for rc in ("Regime_I", "Regime_II", "Regime_III")},
        "margins_and_shifts_min": {
            "L_free_min": _dist_stats_min(free_margins_min),
            "coupled_margin_min": _dist_stats_min(coupled_margins_min),
            "delta_throat_min": _dist_stats_min(deltas_throat),
            "delta_spill_min": _dist_stats_min(deltas_spill),
            "delta_total_min": _dist_stats_min(deltas_total),
        },
        "wall_s": round(time.perf_counter() - t0, 2),
    }
    print(
        f"  [{fire_id:16s} Pillar3] feas={n_feas:3d} | "
        f"R1={summary['regime_counts']['Regime_I']} ({summary['regime_shares_pct']['Regime_I']:.1f}%) "
        f"R2={summary['regime_counts']['Regime_II']} ({summary['regime_shares_pct']['Regime_II']:.1f}%) "
        f"R3={summary['regime_counts']['Regime_III']} ({summary['regime_shares_pct']['Regime_III']:.1f}%) | "
        f"certs={summary['flow_dt60_certs_verified']} valid={summary['flow_dt60_all_certs_valid']}",
        flush=True,
    )
    return {"summary": summary, "rows": feasible_rows}


def run_exp14_ca_pillar3_supplement(fire_id: str, *, resume: bool = True) -> dict[str, Any]:
    """Run Pillar 3 Cartography on the 3 Exp 14 CA fires (`kincade_2019`, `glass_2020`, `silverado_2020`)
    so the merged 14-fire 5-biome atlas has complete Pillar 3 regimes for all 14/14 fires."""
    PER_FIRE_CACHE_EXP19.mkdir(parents=True, exist_ok=True)
    cache_p = PER_FIRE_CACHE_EXP19 / f"exp14_p3_{fire_id}.json"
    if resume and cache_p.exists() and cache_p.stat().st_size > 1000:
        print(f"[Exp14 P3] Resuming cached {fire_id}", flush=True)
        return json.loads(cache_p.read_text(encoding="utf-8"))

    b = load_exp14_ca_fire_bundle(fire_id)
    snap = b["snap"]
    g = snap.graph
    vpop = b["vpop"]
    sh_list = sorted(set(snap.task.shelters))
    sh_set = set(sh_list)
    occ = float(b["occupancy"])
    t_mob_s = int(b["t_mob_s"])
    origin_veh = {int(o): max(1.0, float(p) / occ) for o, p in vpop.items() if p > 0 and o not in sh_set}
    origins = sorted(origin_veh.keys())
    cfg = make_exp13_locked_router_config(t_mob_s=t_mob_s, occupancy=occ)
    corridors = enumerate_exit_corridors(g, origins, sh_list, max_corridors=cfg.max_corridors)
    bundles = build_exp18_ablation_arms(
        g, origin_veh, sh_list, depots=[snap.task.depot], corridors=corridors, include_arm_a=False
    )
    ref_ctm, sc_edges = build_exp18_master_ref_full_ctm(
        g, origin_veh, sh_list, corridors, {"C4_AMR_Graph": bundles["C4_AMR_Graph"]}, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )
    eval_edges = _compute_eval_edges(g, ref_ctm, corridors)
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]
    hz_oracle, _, _ = _load_or_eval_stream_exp19(
        fire_id, "historical_oracle", b["adapters"]["historical_oracle"], g, ticks, eval_edges
    )
    # Standardize CA biome label to match Exp 18
    issue_clocks = {
        "kincade_2019": "2019-10-26 12:00 PDT",
        "glass_2020": "2020-09-27 04:00 PDT",
        "silverado_2020": "2020-10-26 06:30 PDT",
    }
    res = _compute_pillar3_for_bundle(
        fire_id=fire_id,
        display_name=b["display_name"],
        biome="Chaparral/Timber Foothill Canyons (CA)",
        topology_class="WUI_Canyon",
        issue_clock_label=issue_clocks.get(fire_id, "08:00 PDT"),
        snap=snap,
        vpop=vpop,
        occ=occ,
        t_mob_s=t_mob_s,
        cfg=cfg,
        corridors=corridors,
        bundle_c4=bundles["C4_AMR_Graph"],
        ref_ctm=ref_ctm,
        sc_edges=sc_edges,
        hz_oracle=hz_oracle,
    )
    atomic_write_json(cache_p, res)
    return res


# ---------------------------------------------------------------------------
# 4. Master Orchestrator & 14-Fire 5-Biome Merger
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Experiment 19: Zero-Shot 4-Fire Benchmark & 14-Fire 5-Biome Cartography")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--n-repeats", type=int, default=5)
    parser.add_argument("--max-cuts", type=int, default=25)
    args = parser.parse_args()

    t_all = time.perf_counter()
    resume = not args.no_resume
    RESULTS_EXP19.mkdir(parents=True, exist_ok=True)
    PER_FIRE_CACHE_EXP19.mkdir(parents=True, exist_ok=True)

    # Phase A: Strictly sequential 1-core contention-free latency on 4 new fires + 3 Exp 14 PeMS CA fires
    print("\n=== Phase A: Strictly Sequential 1-Core Latency (4 Exp 19 + 3 Exp 14 CA Fires) ===", flush=True)
    phase_a_cache = PER_FIRE_CACHE_EXP19 / "phase_a_1core_7fires.json"
    if resume and phase_a_cache.exists() and phase_a_cache.stat().st_size > 1000:
        phase_a_all = json.loads(phase_a_cache.read_text(encoding="utf-8"))
        print("[Phase A] Resumed cached 1-core latencies.", flush=True)
    else:
        phase_a_all = {}
        for fid in EXP19_FIRES:
            phase_a_all[fid] = run_phase_a_1core_exp19(fid, is_exp14_ca=False, n_repeats=args.n_repeats)
        for fid in CA_EXP14_FIRES:
            phase_a_all[fid] = run_phase_a_1core_exp19(fid, is_exp14_ca=True, n_repeats=args.n_repeats)
        atomic_write_json(phase_a_cache, phase_a_all)

    # Phase B+C: 4 new fires full zero-shot benchmark + mid-corridor cuts + Pillar 3 + Pomonal ablation
    print(f"\n=== Phase B+C: 4-Fire Zero-Shot Benchmark, Cuts, Pomonal Ablation & Pillar 3 ({args.workers}w) ===", flush=True)
    exp19_fire_results: dict[str, dict[str, Any]] = {}
    if args.workers <= 1:
        for fid in EXP19_FIRES:
            exp19_fire_results[fid] = run_exp19_single_new_fire(fid, max_cuts=args.max_cuts, resume=resume)
    else:
        with ProcessPoolExecutor(max_workers=min(args.workers, len(EXP19_FIRES))) as ex:
            futs = {
                ex.submit(run_exp19_single_new_fire, fid, max_cuts=args.max_cuts, resume=resume): fid
                for fid in EXP19_FIRES
            }
            for fut in as_completed(futs):
                fid = futs[fut]
                exp19_fire_results[fid] = fut.result()

    # Phase D: Pillar 3 supplement on the 3 Exp 14 CA fires so merged atlas has 14/14 fires in Pillar 3!
    print(f"\n=== Phase D: Pillar 3 Supplement for 3 Exp 14 CA Fires ({min(3, args.workers)}w) ===", flush=True)
    exp14_p3_results: dict[str, dict[str, Any]] = {}
    if args.workers <= 1:
        for fid in CA_EXP14_FIRES:
            exp14_p3_results[fid] = run_exp14_ca_pillar3_supplement(fid, resume=resume)
    else:
        with ProcessPoolExecutor(max_workers=min(args.workers, len(CA_EXP14_FIRES))) as ex:
            futs = {ex.submit(run_exp14_ca_pillar3_supplement, fid, resume=resume): fid for fid in CA_EXP14_FIRES}
            for fut in as_completed(futs):
                fid = futs[fut]
                exp14_p3_results[fid] = fut.result()

    # Load frozen Exp 18 summaries (read-only!)
    exp18_ab = json.loads((RESULTS_EXP18 / "ablation_10fire_summary.json").read_text(encoding="utf-8"))
    exp18_p3 = json.loads((RESULTS_EXP18 / "diagnostic_bracket_7fire_summary.json").read_text(encoding="utf-8"))

    # Read frozen Exp 18 1,712-origin CSV and merge with Exp 14 (3 fires) + Exp 19 (4 fires)
    all_p3_rows: list[dict[str, Any]] = []
    with (RESULTS_EXP18 / "vulnerability_regimes_1712_origins.csv").open(encoding="utf-8") as fh:
        all_p3_rows.extend(list(csv.DictReader(fh)))
    for fid in CA_EXP14_FIRES:
        all_p3_rows.extend(exp14_p3_results[fid]["rows"])
    for fid in EXP19_FIRES:
        all_p3_rows.extend(exp19_fire_results[fid]["pillar3_rows"])

    csv_14_p = RESULTS_EXP19 / "vulnerability_regimes_14fire_origins.csv"
    if all_p3_rows:
        fieldnames = list(all_p3_rows[0].keys())
        with csv_14_p.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(all_p3_rows)

    # Assemble unified 14-fire overview & 5-biome aggregation
    all_14_p3_fires: dict[str, Any] = {}
    for fid, sm in exp18_p3["fires"].items():
        all_14_p3_fires[fid] = {**sm, "cohort": "exp18_unified_7"}
    for fid in CA_EXP14_FIRES:
        all_14_p3_fires[fid] = {**exp14_p3_results[fid]["summary"], "cohort": "exp14_pems_3"}
    for fid in EXP19_FIRES:
        all_14_p3_fires[fid] = {**exp19_fire_results[fid]["pillar3_cartography"], "cohort": "exp19_zeroshot_4"}

    by_biome: dict[str, Any] = {}
    overall_rc: Counter[str] = Counter()
    overall_pop: defaultdict[str, float] = defaultdict(float)
    overall_veh: defaultdict[str, float] = defaultdict(float)
    total_certs = 0

    for bname in BIOME_ORDER:
        by_biome[bname] = {
            "fires": [],
            "n_fires": 0,
            "n_feasible_origins": 0,
            "total_pop": 0.0,
            "total_veh": 0.0,
            "regime_counts": Counter(),
            "regime_pop": defaultdict(float),
            "regime_veh": defaultdict(float),
        }

    for fid, sm in all_14_p3_fires.items():
        bname = sm["biome"]
        bb = by_biome[bname]
        bb["fires"].append(fid)
        bb["n_fires"] += 1
        bb["n_feasible_origins"] += int(sm["n_feasible_origins"])
        bb["total_pop"] += float(sm["total_feasible_pop"])
        bb["total_veh"] += float(sm["total_feasible_veh"])
        total_certs += int(sm["flow_dt60_certs_verified"])
        for rc in ("Regime_I", "Regime_II", "Regime_III"):
            c_rc = int(sm["regime_counts"][rc])
            p_rc = float(sm["regime_population"][rc])
            v_rc = float(sm["regime_vehicles"][rc])
            bb["regime_counts"][rc] += c_rc
            bb["regime_pop"][rc] += p_rc
            bb["regime_veh"][rc] += v_rc
            overall_rc[rc] += c_rc
            overall_pop[rc] += p_rc
            overall_veh[rc] += v_rc

    by_biome_clean: dict[str, Any] = {}
    for bname in BIOME_ORDER:
        bb = by_biome[bname]
        nf = max(1, bb["n_feasible_origins"])
        by_biome_clean[bname] = {
            "fires": bb["fires"],
            "n_fires": bb["n_fires"],
            "n_feasible_origins": bb["n_feasible_origins"],
            "total_pop": round(bb["total_pop"], 1),
            "total_veh": round(bb["total_veh"], 1),
            "regime_counts": {rc: int(bb["regime_counts"][rc]) for rc in ("Regime_I", "Regime_II", "Regime_III")},
            "regime_shares_pct": {rc: round(100.0 * bb["regime_counts"][rc] / nf, 2) for rc in ("Regime_I", "Regime_II", "Regime_III")},
            "regime_population": {rc: round(float(bb["regime_pop"][rc]), 1) for rc in ("Regime_I", "Regime_II", "Regime_III")},
            "regime_vehicles": {rc: round(float(bb["regime_veh"][rc]), 1) for rc in ("Regime_I", "Regime_II", "Regime_III")},
        }

    # Unified 14-fire C4_AMR_Graph arrival & 1-core latency summary table (for Fig 3 & Report)
    unified_14_table: list[dict[str, Any]] = []
    for fid, rec in exp18_ab["fires_unified_7"].items():
        lat_c4 = rec["latency_1core"]["C4_AMR_Graph"]["coupled_total_median_ms"]
        lat_ref = rec["latency_1core"]["Ref_Full"]["coupled_total_median_ms"]
        ora_c4 = rec["tiers"]["historical_oracle"]["replays"]["C4_AMR_Graph"]["S3"]["arrival_rate"]
        ora_ref = rec["tiers"]["historical_oracle"]["replays"]["Ref_Full"]["S3"]["arrival_rate"]
        ora_ab = rec["tiers"]["historical_oracle"]["replays"]["Arm_B_Macro_Shortcuts"]["S3"]["arrival_rate"]
        m03_c4 = rec["tiers"].get("pass4_geo_m03", {}).get("replays", {}).get("C4_AMR_Graph", {}).get("S3", {}).get("arrival_rate")
        rr_ab = rec["tiers"]["historical_oracle"]["replays"]["Arm_B_Macro_Shortcuts"]["S2"]["shortcut_assigned_veh_h"]
        rr_c4 = rec["tiers"]["historical_oracle"]["replays"]["C4_AMR_Graph"]["S2"]["shortcut_assigned_veh_h"]
        unified_14_table.append({
            "fire_id": fid,
            "display_name": rec["display_name"],
            "biome": rec["biome"],
            "cohort": "exp18_unified_7",
            "n_nodes": rec["graph_meta"]["n_nodes"],
            "n_edges": rec["graph_meta"]["n_edges"],
            "c4_1core_ms": lat_c4,
            "ref_1core_ms": lat_ref,
            "speedup_vs_ref": rec["latency_1core"]["C4_AMR_Graph"]["speedup_vs_ref_full"],
            "s3_oracle_c4_arrival": ora_c4,
            "s3_oracle_ref_arrival": ora_ref,
            "s3_oracle_armb_arrival": ora_ab,
            "s3_m03_c4_arrival": m03_c4,
            "s2_armb_rat_run_veh_h": rr_ab,
            "s2_c4_rat_run_veh_h": rr_c4,
        })
    for fid in CA_EXP14_FIRES:
        rec = exp18_ab["fires_pems_3"][fid]
        pa = phase_a_all[fid]
        c4_a3 = rec["comparators"]["C4_AMR_Graph"]["replays_A3"]
        ref_a3 = rec["comparators"]["Ref_Full"]["replays_A3"]
        ab_a3 = rec["comparators"]["Arm_B_Macro_Shortcuts"]["replays_A3"]
        unified_14_table.append({
            "fire_id": fid,
            "display_name": pa["display_name"],
            "biome": "Chaparral/Timber Foothill Canyons (CA)",
            "cohort": "exp14_pems_3",
            "n_nodes": rec["n_nodes"],
            "n_edges": rec["n_edges"],
            "c4_1core_ms": pa["latency_1core"]["C4_AMR_Graph"]["coupled_total_median_ms"],
            "ref_1core_ms": pa["latency_1core"]["Ref_Full"]["coupled_total_median_ms"],
            "speedup_vs_ref": pa["latency_1core"]["C4_AMR_Graph"]["speedup_vs_ref_full"],
            "s3_oracle_c4_arrival": c4_a3["S3"]["arrival_rate"],
            "s3_oracle_ref_arrival": ref_a3["S3"]["arrival_rate"],
            "s3_oracle_armb_arrival": ab_a3["S3"]["arrival_rate"],
            "s3_m03_c4_arrival": None,
            "s2_armb_rat_run_veh_h": ab_a3["S2"]["shortcut_assigned_veh_h"],
            "s2_c4_rat_run_veh_h": c4_a3["S2"]["shortcut_assigned_veh_h"],
        })
    for fid in EXP19_FIRES:
        rec = exp19_fire_results[fid]
        pa = phase_a_all[fid]
        ora_r = rec["tiers"]["historical_oracle"]["replays"]
        m03_r = rec["tiers"]["pass4_geo_m03"]["replays"]
        unified_14_table.append({
            "fire_id": fid,
            "display_name": rec["display_name"],
            "biome": rec["biome"],
            "cohort": "exp19_zeroshot_4",
            "constellation": rec["constellation"],
            "n_nodes": pa["graph_meta"]["n_nodes"],
            "n_edges": pa["graph_meta"]["n_edges"],
            "c4_1core_ms": pa["latency_1core"]["C4_AMR_Graph"]["coupled_total_median_ms"],
            "ref_1core_ms": pa["latency_1core"]["Ref_Full"]["coupled_total_median_ms"],
            "speedup_vs_ref": pa["latency_1core"]["C4_AMR_Graph"]["speedup_vs_ref_full"],
            "s3_oracle_c4_arrival": ora_r["C4_AMR_Graph"]["S3"]["arrival_rate"],
            "s3_oracle_ref_arrival": ora_r["Ref_Full"]["S3"]["arrival_rate"],
            "s3_oracle_armb_arrival": ora_r["Arm_B_Macro_Shortcuts"]["S3"]["arrival_rate"],
            "s3_m03_c4_arrival": m03_r["C4_AMR_Graph"]["S3"]["arrival_rate"],
            "s2_armb_rat_run_veh_h": ora_r["Arm_B_Macro_Shortcuts"]["S2"]["shortcut_assigned_veh_h"],
            "s2_c4_rat_run_veh_h": ora_r["C4_AMR_Graph"]["S2"]["shortcut_assigned_veh_h"],
        })

    # Hard Gate G1 Audit across ALL 4 new fires + 3 Exp 14 Pillar 3 supplements
    max_mass_err = 0.0
    total_fifo = 0
    total_mono = 0
    total_van_ent = 0
    total_unsafe_lb = 0
    max_amr_drift = 0.0
    total_cuts_tested = 0
    c4_cut_false_disc = 0
    c4_cut_unsafe = 0
    c4_intact_unlocks = 0
    all_certs_valid = True

    for fid in EXP19_FIRES:
        pa = phase_a_all[fid]
        for arm in EXP19_DUAL_ARMS:
            total_unsafe_lb += int(pa["leave_by_free_flow"][arm]["unsafe_overestimates_all_nodes"])
        rec = exp19_fire_results[fid]
        mc = rec["midtown_cuts"]
        total_cuts_tested += int(mc["n_cuts_selected"])
        c4_intact_unlocks += int(mc["intact_unlocked_shortcuts_by_arm"]["C4_AMR_Graph"])
        for tk_c in ("t_cut_0s", "t_cut_1800s"):
            s_c4 = mc["by_cut_time"][tk_c]["summary_by_arm"]["C4_AMR_Graph"]
            c4_cut_false_disc += int(s_c4["total_false_disconnected_origins"])
            c4_cut_unsafe += int(s_c4["total_unsafe_overestimates"])
        for tk, td in rec["tiers"].items():
            for comp, s_map in td["replays"].items():
                for strat, r_d in s_map.items():
                    max_mass_err = max(max_mass_err, float(r_d["max_mass_conservation_rel_err"]))
                    total_fifo += int(r_d["fifo_violations_civ"]) + int(r_d["fifo_violations_van"])
                    total_mono += int(r_d["monotonicity_violations"])
            for comp, r_d in td["lofo_cap076_S3"].items():
                max_mass_err = max(max_mass_err, float(r_d["max_mass_conservation_rel_err"]))
                total_fifo += int(r_d["fifo_violations_civ"]) + int(r_d["fifo_violations_van"])
                total_mono += int(r_d["monotonicity_violations"])
            for comp, r_f in td["rescue_f4"].items():
                for rk in ("S3_milp_ref_td", "S4_milp_ref_td", "S4_milp_dual_projected_td"):
                    if rk in r_f:
                        total_van_ent += int(r_f[rk].get("van_entrapments", 0))
                        if not r_f[rk].get("independent_edge_cert_ok", False):
                            all_certs_valid = False
            for arm, lb_d in td["leave_by_congested_fifo_td"].items():
                total_unsafe_lb += int(lb_d["unsafe_overestimates_all_nodes"])
            for strat, ap in td["amr_parity_vs_c3"].items():
                max_amr_drift = max(max_amr_drift, float(ap["max_abs_drift"]))
        p3_g1 = rec["pillar3_cartography"]["gate_g1"]
        max_mass_err = max(max_mass_err, float(p3_g1["max_mass_err"]))
        total_fifo += int(p3_g1["fifo_violations"])
        total_mono += int(p3_g1["monotonicity_violations"])
        total_unsafe_lb += int(p3_g1["unsafe_overestimates_base"]) + int(p3_g1["unsafe_overestimates_sync"])
        if not rec["pillar3_cartography"]["flow_dt60_all_certs_valid"]:
            all_certs_valid = False

    for fid in CA_EXP14_FIRES:
        p3_g1 = exp14_p3_results[fid]["summary"]["gate_g1"]
        max_mass_err = max(max_mass_err, float(p3_g1["max_mass_err"]))
        total_fifo += int(p3_g1["fifo_violations"])
        total_mono += int(p3_g1["monotonicity_violations"])
        total_unsafe_lb += int(p3_g1["unsafe_overestimates_base"]) + int(p3_g1["unsafe_overestimates_sync"])
        if not exp14_p3_results[fid]["summary"]["flow_dt60_all_certs_valid"]:
            all_certs_valid = False

    g1_passed = bool(
        max_mass_err <= 1e-12
        and total_fifo == 0
        and total_mono == 0
        and total_van_ent == 0
        and total_unsafe_lb == 0
        and max_amr_drift < 1e-9
        and c4_cut_false_disc == 0
        and c4_cut_unsafe == 0
        and all_certs_valid
    )

    # Trim bulky row lists from JSON summary (rows are in vulnerability_regimes_14fire_origins.csv)
    exp19_compact = {
        fid: {k: v for k, v in rec.items() if k != "pillar3_rows"}
        for fid, rec in exp19_fire_results.items()
    }
    for fid in EXP19_FIRES:
        exp19_compact[fid]["phase_a_1core"] = phase_a_all[fid]

    tot_feas_14 = sum(int(sm["n_feasible_origins"]) for sm in all_14_p3_fires.values())
    summary_14 = {
        "experiment": "exp19_global_zero_shot_14fire_5biome_summary",
        "generated_utc": utc_now_iso(),
        "disclaimer": (
            "All routing, CTM, leave-by, flow, and MILP rescue outputs are strictly model outputs "
            "on reconstructed fire timing in simulated scenarios; never claims of real-world lives saved."
        ),
        "hardware": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "frozen_config": {
            "architecture": "C4_AMR_Graph",
            "pass4_config": "PASS4V3Config.g4_asymmetric_physical()",
            "spotting_cfg": "EXP8_CALIBRATED_SPOTTING_CFG",
            "lag_safety_buffer_s": 1800.0,
            "jam_mult_threshold": 2.5,
            "lofo_cap_scale": LOCKED_LOFO_CAP_SCALE,
            "zero_retuning_enforced": True,
        },
        "atlas_scope": {
            "n_fires_total": len(all_14_p3_fires),
            "n_biomes": len(BIOME_ORDER),
            "n_countries": 4,
            "countries": ["US", "KR", "CA", "AU"],
            "n_geostationary_constellations": 3,
            "constellations": ["GOES-16/17/18/19 (NOAA)", "GK-2A AMI (KMA)", "Himawari-9 AHI (JMA)"],
            "total_feasible_origins_14fires": tot_feas_14,
            "total_unfeasible_t0_origins_14fires": sum(int(sm["n_unfeasible_t0_origins"]) for sm in all_14_p3_fires.values()),
            "total_mincut_certificates_verified": total_certs,
        },
        "gate_g1_exp19": {
            "passed": g1_passed,
            "max_mass_err": max_mass_err,
            "fifo_violations": total_fifo,
            "monotonicity_violations": total_mono,
            "van_entrapments": total_van_ent,
            "unsafe_overestimates": total_unsafe_lb,
            "max_amr_drift_vs_c3": max_amr_drift,
            "midtown_cuts_tested_4fires": total_cuts_tested,
            "c4_midtown_false_disconnections": c4_cut_false_disc,
            "c4_midtown_unsafe_overestimates": c4_cut_unsafe,
            "c4_intact_unlocked_shortcuts": c4_intact_unlocks,
            "all_certificates_valid": all_certs_valid,
        },
        "overall_14fire_regime_counts": {rc: int(overall_rc[rc]) for rc in ("Regime_I", "Regime_II", "Regime_III")},
        "overall_14fire_regime_shares_pct": {
            rc: round(100.0 * overall_rc[rc] / max(1, tot_feas_14), 2)
            for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "overall_14fire_regime_population": {
            rc: round(float(overall_pop[rc]), 1) for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "overall_14fire_regime_vehicles": {
            rc: round(float(overall_veh[rc]), 1) for rc in ("Regime_I", "Regime_II", "Regime_III")
        },
        "by_biome_5": by_biome_clean,
        "unified_14fire_table": unified_14_table,
        "pillar3_all_14_fires": all_14_p3_fires,
        "exp19_4fires_detailed": exp19_compact,
        "pomonal_himawari9_vs_viirs_ablation": exp19_fire_results["pomonal_2024"]["pomonal_himawari9_vs_viirs_ablation"],
        "csv_path": str(csv_14_p.relative_to(ROOT)),
        "total_wall_s": round(time.perf_counter() - t_all, 2),
    }
    out_json = RESULTS_EXP19 / "global_14fire_5biome_summary.json"
    atomic_write_json(out_json, summary_14)

    print(
        f"\n[DONE EXP 19 BENCHMARK] {out_json.relative_to(ROOT)} | "
        f"14 fires, 5 biomes, {tot_feas_14} feasible origins, {total_certs} stdlib min-cut certs | "
        f"G1={g1_passed} (mass={max_mass_err:.2e}, drift={max_amr_drift:.2e}, cuts_fd={c4_cut_false_disc}) | "
        f"wall={summary_14['total_wall_s']:.1f}s",
        flush=True,
    )


if __name__ == "__main__":
    main()
