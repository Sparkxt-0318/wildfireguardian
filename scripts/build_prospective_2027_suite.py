#!/usr/bin/env python3
"""Build the Pre-Registered Prospective 2027 US & South Korea Wildfire-Evacuation Suite.

Executes all three phases strictly from real public & cached data (`data_prospective_2027/`
and verified read-only local caches):
  - Phase 1: Objective 2027 Basin Hazard & Evacuation Risk Ranking across US (CA/Western US)
    and South Korea (Gangwon / Gyeongbuk / Gyeongnam).
  - Phase 2: Pre-registered ERA5 p95 directional wind-rose conditional scenarios run through
    WildfireGuardian's coupled stack:
      * Exact 1-s implicit free-flow reachability (`L_free`)
      * Lossless degree-2 contracted Exp 16 dynamic min-cut flow (`L_flow`) + 100% stdlib
        zero-solver-import certificate verification (`verify_flow_and_mincut_certificate`)
      * Exp 18 `C4_AMR_Graph` dual-map + `Ref_Full` hydrodynamic CTM replay (`S3` & `S4`)
      * Exp 12 Hub-and-Layer Corridor Lift (`G_lift`) buffered backward frontier & cut-stranding
      * Escape-Margin Regime I / II / III classification & staged leave-by time-interval schedules
      * Exact HiGHS MILP assisted-rescue staging (`solve_milp_deadline_rescue`) + Abort-Safe
        PNR thresholds (`EscapeOracle` + `analyze_trip_abort_safety`)
  - Phase 3: Immutable SHA-256 cryptographic lock (`PROSPECTIVE_2027_MANIFEST.json`) +
    300 DPI publication figures.

All outputs are pre-registered conditional model scenarios for leak-free 2027 post-season
audit, not predictions of exact ignition dates or claims of real-world fatality reductions.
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
import dataclasses
import json
import lzma
import math
import subprocess
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np
from pyproj import Transformer
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json
from scripts.run_exp13_unified_benchmark import load_exp13_fire_bundle
from scripts.run_exp14_empirical_validation import CopDEM30Lookup, load_exp14_ca_fire_bundle
from scripts.run_exp16_verify_certificate import verify_flow_and_mincut_certificate
from src.abort_safety import (
    EscapeOracle,
    analyze_trip_abort_safety,
    build_conservative_escape_graph,
)
from src.corridor_lift_router import (
    CorridorLiftConfig,
    bucket_layered_backward_leave_by,
    build_corridor_lifted_graph,
    detect_corridor_cut_stranding,
)
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from src.dynamic_router import (
    RouterConfig,
    build_van_passable_graph,
    edge_capacity_vps,
    enumerate_exit_corridors,
    solve_milp_deadline_rescue,
)
from src.exp16_reachability_and_traffic_shift import (
    ContractionResult,
    _TimeExpandedFlowBuilder,
    build_reachability_problem,
    compute_node_leave_by_from_td,
    contract_degree2_lossless,
    solve_implicit_backward,
    solve_joint_flow_leave_by,
)
from src.exp18_adaptive_multiepoch_synthesis import (
    build_exp18_ablation_arms,
    build_exp18_master_ref_full_ctm,
    classify_origin_vulnerability_regime,
    run_exp18_ref_full_replay,
    solve_exp18_dual_map_leave_by,
)
from src.fleet import FleetConfig
from src.hazard_interface import HistoricalOracleAdapter
from src.model import INF_TIME, DynamicGraph, RoundTripTask
from src.prospective_2027 import (
    BASIN_SPEC_BY_ID,
    BASIN_SPECS,
    CRITICAL_MARGIN_HUMAN_REVIEW_MIN,
    EXTREME_GUST_HUMAN_REVIEW_MS,
    LOCKED_GATE_HOLD_HORIZON_S,
    LOCKED_SAFETY_BUFFER_S,
    PROTOCOL_VERSION,
    BasinRiskBreakdown,
    BasinSpec,
    DemographicExposureSummary,
    ERA5ClimatologySummary,
    HistoricalBurnSummary,
    TerrainFuelSummary,
    assign_basin_ranks,
    build_prospective_fire_arrival_scenario,
    build_prospective_manifest,
    compute_basin_risk_score,
    compute_era5_climatology,
    compute_fuel_crown_standoff_metrics,
    sha256_file,
    verify_prospective_manifest,
)

DATA_DIR = ROOT / "data_prospective_2027"
RESULTS_DIR = ROOT / "results_prospective_2027"
UTC = timezone.utc

MIRYANG_GRAPH_SRC = Path(
    os.environ.get("WFG_MIRYANG_GRAPH", str(DATA_DIR / "osm" / "kr_gn_miryang_graph.json"))
)
MIRYANG_PLACES_SRC = Path(
    os.environ.get("WFG_MIRYANG_PLACES", str(DATA_DIR / "osm" / "kr_gn_miryang_places.geojson"))
)
SWMAX_DEM_DIR: Path | None = (
    Path(os.environ["WFG_SWMAX_DEM_DIR"]) if os.environ.get("WFG_SWMAX_DEM_DIR") else None
)
KOREA_TERRAIN_JS: Path | None = (
    Path(os.environ["WFG_KOREA_TERRAIN_JS"]) if os.environ.get("WFG_KOREA_TERRAIN_JS") else None
)


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fmt_clock(sec: int | float | None, h0: int, m0: int, tz: str) -> str:
    if sec is None:
        return "N/A"
    s = int(round(float(sec)))
    if s < 0:
        return "Blocked at t=0"
    tot = h0 * 60 + m0 + s // 60
    day = tot // (24 * 60)
    rem = tot % (24 * 60)
    suf = f" (+{day}d)" if day > 0 else ""
    return f"{rem // 60:02d}:{rem % 60:02d} {tz}{suf}"


def _git_head_sha() -> str:
    try:
        out = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
        return out
    except Exception:
        return "unknown"


# ---------------------------------------------------------------------------
# 1. Real DEM & Terrain Slope Loaders (Zero Synthetic Fallbacks)
# ---------------------------------------------------------------------------

def _load_dem_and_stats(spec: BasinSpec, to_ll: Transformer) -> tuple[Callable[[float, float], tuple[float | None, float]], dict[str, Any]]:
    """Load real Copernicus DEM 30 m (or KoreaTerrainDEM) and return `(lookup_fn, stats_dict)`."""
    # Check standard NPZ DEM candidates in priority order (prefer uniform SHA-256-tracked CopDEM30)
    npz_candidates: list[tuple[str, Path]] = [
        (
            f"Copernicus DEM GLO-30 MPC ({spec.basin_id})",
            DATA_DIR / "dem" / f"{spec.basin_id}_copdem30.npz",
        ),
    ]
    if SWMAX_DEM_DIR is not None:
        if spec.cached_fire_id == "camp_fire_2018":
            npz_candidates.append(("Copernicus DEM GLO-30 (camp_2018_dem.npz)", SWMAX_DEM_DIR / "camp_2018_dem.npz"))
        elif spec.cached_fire_id == "palisades_2025":
            npz_candidates.append(("Copernicus DEM GLO-30 (palisades_2025_dem.npz)", SWMAX_DEM_DIR / "palisades_2025_dem.npz"))
        elif spec.cached_fire_id == "eaton_2025":
            npz_candidates.append(("Copernicus DEM GLO-30 (eaton_2025_dem.npz)", SWMAX_DEM_DIR / "eaton_2025_dem.npz"))
    if spec.cached_fire_id in ("kincade_2019", "glass_2020", "silverado_2020"):
        npz_candidates.append((
            f"Copernicus DEM GLO-30 (data_exp14/{spec.cached_fire_id})",
            ROOT / "data_exp14" / "sat_cache" / spec.cached_fire_id / "base_copdem30.npz",
        ))
    elif spec.cached_fire_id in ("uljin_samcheok_2022", "gangneung_2023"):
        npz_candidates.append((
            f"Copernicus DEM GLO-30 (data_exp13/{spec.cached_fire_id})",
            ROOT / "data_exp13" / "sat_cache" / spec.cached_fire_id / "base_copdem30.npz",
        ))
    elif spec.cached_fire_id == "lahaina_2023":
        npz_candidates.append((
            "Copernicus DEM GLO-30 (results_sat_ablation/lahaina_2023)",
            ROOT / "results_sat_ablation" / "sat_cache" / "lahaina_2023" / "base_copdem30.npz",
        ))

    for label, p in npz_candidates:
        if not p.exists():
            continue
        with np.load(p) as d:
            keys = set(d.files)
            if "z" in keys and "bounds" in keys:
                lk = CopDEM30Lookup(p, to_ll)
                z_arr = lk.z[np.isfinite(lk.z)]
                sl_deg = np.degrees(np.arctan(lk.slope_pct[np.isfinite(lk.slope_pct)] / 100.0))
                return lk.elev_and_slope, {
                    "dem_source": label,
                    "mean_elev_m": round(float(np.mean(z_arr)), 1) if len(z_arr) else 0.0,
                    "p90_elev_m": round(float(np.percentile(z_arr, 90)), 1) if len(z_arr) else 0.0,
                    "mean_slope_deg": round(float(np.mean(sl_deg)), 2) if len(sl_deg) else 0.0,
                    "p90_slope_deg": round(float(np.percentile(sl_deg, 90)), 2) if len(sl_deg) else 0.0,
                    "frac_slope_gt_20deg": round(float(np.mean(sl_deg > 20.0)), 4) if len(sl_deg) else 0.0,
                }
            # swmax dem format: elev, lat_min, lat_max, lon_min, lon_max (or lats/lons)
            if "elev" in keys or "dem" in keys:
                z = np.asarray(d["elev"] if "elev" in keys else d["dem"], dtype=np.float32)
                if "bounds" in keys:
                    w, s, e, n = [float(x) for x in d["bounds"]]
                elif "lon" in keys and "lat" in keys:
                    w, e = float(np.min(d["lon"])), float(np.max(d["lon"]))
                    s, n = float(np.min(d["lat"])), float(np.max(d["lat"]))
                elif "lons" in keys and "lats" in keys:
                    w, e = float(np.min(d["lons"])), float(np.max(d["lons"]))
                    s, n = float(np.min(d["lats"])), float(np.max(d["lats"]))
                else:
                    w, s, e, n = spec.bbox_wsen
                gh, gw = z.shape
                mid_lat = 0.5 * (s + n)
                dx_m = max(1.0, (e - w) * 111320.0 * math.cos(math.radians(mid_lat)) / max(1, gw - 1))
                dy_m = max(1.0, (n - s) * 111320.0 / max(1, gh - 1))
                zf = np.where(np.isfinite(z), z, float(np.nanmedian(z)))
                gy, gx = np.gradient(zf, dy_m, dx_m)
                sp_pct = np.hypot(gx, gy) * 100.0
                sl_deg = np.degrees(np.arctan(sp_pct / 100.0))

                def _lk_sw(x: float, y: float, _z=z, _sp=sp_pct, _w=w, _s=s, _e=e, _n=n, _gw=gw, _gh=gh, _tl=to_ll):
                    lo, la = _tl.transform(x, y)
                    if not (_w <= lo <= _e and _s <= la <= _n):
                        return None, 0.0
                    ix = int(np.clip(round((lo - _w) / max(1e-9, _e - _w) * (_gw - 1)), 0, _gw - 1))
                    iy = int(np.clip(round((_n - la) / max(1e-9, _n - _s) * (_gh - 1)), 0, _gh - 1))
                    zv = float(_z[iy, ix])
                    sv = float(_sp[iy, ix])
                    return (zv if math.isfinite(zv) else None), (sv if math.isfinite(sv) else 0.0)

                z_v = z[np.isfinite(z)]
                return _lk_sw, {
                    "dem_source": label,
                    "mean_elev_m": round(float(np.mean(z_v)), 1) if len(z_v) else 0.0,
                    "p90_elev_m": round(float(np.percentile(z_v, 90)), 1) if len(z_v) else 0.0,
                    "mean_slope_deg": round(float(np.mean(sl_deg)), 2),
                    "p90_slope_deg": round(float(np.percentile(sl_deg, 90)), 2),
                    "frac_slope_gt_20deg": round(float(np.mean(sl_deg > 20.0)), 4),
                }

    # Uiseong-Andong cached KoreaTerrainDEM fallback (used only if MPC CopDEM30 NPZ is absent)
    if spec.cached_fire_id == "uiseong_yeongdeok_2025" and KOREA_TERRAIN_JS is not None and KOREA_TERRAIN_JS.exists():
        from scripts.run_exp6_pass4_v2 import KoreaTerrainDEM

        kdem = KoreaTerrainDEM(KOREA_TERRAIN_JS, 12)
        w_b, s_b, e_b, n_b = spec.bbox_wsen
        lons_g = np.linspace(w_b, e_b, 80)
        lats_g = np.linspace(s_b, n_b, 80)
        z_samples: list[float] = []
        sl_samples: list[float] = []
        for la in lats_g:
            for lo in lons_g:
                zv, spv = kdem.elev_and_slope_pct(float(lo), float(la))
                if zv is not None and math.isfinite(zv):
                    z_samples.append(float(zv))
                if spv is not None and math.isfinite(spv):
                    sl_samples.append(math.degrees(math.atan(max(0.0, float(spv)) / 100.0)))
        z_arr = np.asarray(z_samples, dtype=np.float32)
        sl_arr = np.asarray(sl_samples, dtype=np.float32)

        def _lk_kr_safe(x: float, y: float, _kd=kdem, _tl=to_ll):
            lo, la = _tl.transform(x, y)
            return _kd.elev_and_slope_pct(float(lo), float(la))

        return _lk_kr_safe, {
            "dem_source": "KoreaTerrainDEM (wildfireguardian-forecast terrain.js)",
            "mean_elev_m": round(float(np.mean(z_arr)), 1) if len(z_arr) else 0.0,
            "p90_elev_m": round(float(np.percentile(z_arr, 90)), 1) if len(z_arr) else 0.0,
            "mean_slope_deg": round(float(np.mean(sl_arr)), 2) if len(sl_arr) else 0.0,
            "p90_slope_deg": round(float(np.percentile(sl_arr, 90)), 2) if len(sl_arr) else 0.0,
            "frac_slope_gt_20deg": round(float(np.mean(sl_arr > 20.0)), 4) if len(sl_arr) else 0.0,
        }

    # Fetch live AWS Copernicus DEM 30 m on-the-fly if a cached basin lacked an NPZ (e.g., Lahaina)
    from scripts.fetch_prospective_2027_data import fetch_copdem30_aws_crop

    fetch_copdem30_aws_crop(spec)
    p_aws = DATA_DIR / "dem" / f"{spec.basin_id}_copdem30.npz"
    lk = CopDEM30Lookup(p_aws, to_ll)
    z_arr = lk.z[np.isfinite(lk.z)]
    sl_deg = np.degrees(np.arctan(lk.slope_pct[np.isfinite(lk.slope_pct)] / 100.0))
    return lk.elev_and_slope, {
        "dem_source": f"Copernicus DEM GLO-30 AWS ({spec.basin_id})",
        "mean_elev_m": round(float(np.mean(z_arr)), 1) if len(z_arr) else 0.0,
        "p90_elev_m": round(float(np.percentile(z_arr, 90)), 1) if len(z_arr) else 0.0,
        "mean_slope_deg": round(float(np.mean(sl_deg)), 2) if len(sl_deg) else 0.0,
        "p90_slope_deg": round(float(np.percentile(sl_deg, 90)), 2) if len(sl_deg) else 0.0,
        "frac_slope_gt_20deg": round(float(np.mean(sl_deg > 20.0)), 4) if len(sl_deg) else 0.0,
    }


# ---------------------------------------------------------------------------
# 2. Unified Basin Road Graph & Demographics Loaders
# ---------------------------------------------------------------------------

def _load_miryang_basin(spec: BasinSpec) -> dict[str, Any]:
    """Build RealSnapshot for Miryang (Gyeongnam) from real cached OSM graph + places + way tags."""
    g_raw = json.loads(MIRYANG_GRAPH_SRC.read_text(encoding="utf-8"))
    pl_raw = json.loads(MIRYANG_PLACES_SRC.read_text(encoding="utf-8"))
    way_tags_p = DATA_DIR / "osm" / "kr_gn_miryang_way_tags.json"
    way_tags = json.loads(way_tags_p.read_text(encoding="utf-8")).get("ways", {}) if way_tags_p.exists() else {}

    to_ll = Transformer.from_crs(spec.epsg, 4326, always_xy=True)
    nodes_list = g_raw["nodes"]
    edges_list = g_raw["edges"]
    nid_to_idx = {nd["id"]: i for i, nd in enumerate(nodes_list)}
    eid_to_idx = {ed["id"]: i for i, ed in enumerate(edges_list)}
    N = len(nodes_list)
    E = len(edges_list)

    node_xy = [(float(nd["x"]), float(nd["y"])) for nd in nodes_list]
    tail = [nid_to_idx[ed["u"]] for ed in edges_list]
    head = [nid_to_idx[ed["v"]] for ed in edges_list]
    D = [max(1, int(ed["travel_ticks"])) for ed in edges_list]
    length_m = [
        max(1.0, math.hypot(node_xy[head[i]][0] - node_xy[tail[i]][0], node_xy[head[i]][1] - node_xy[tail[i]][1]))
        for i in range(E)
    ]
    rev_edge = [eid_to_idx[ed["reverse_edge"]] if ed.get("reverse_edge") in eid_to_idx else None for ed in edges_list]
    source_ways = [int(ed["source_way"]) if ed.get("source_way") is not None else None for ed in edges_list]

    hw_map = {
        "motorway": "motorway", "motorway_link": "motorway",
        "trunk": "trunk", "trunk_link": "trunk",
        "primary": "primary", "primary_link": "primary",
        "secondary": "secondary", "secondary_link": "secondary",
        "tertiary": "tertiary", "tertiary_link": "tertiary",
        "residential": "residential", "unclassified": "unclassified",
    }
    edge_classes: list[str] = []
    edge_names: list[str | None] = []
    for sw in source_ways:
        wt = way_tags.get(str(sw), {}) if sw is not None else {}
        hw = hw_map.get(str(wt.get("highway") or ""), "unclassified")
        nm = wt.get("name")
        rf = wt.get("ref")
        lbl = f"{nm or ''}{f' ({rf})' if rf else ''}".strip() or None
        edge_classes.append(hw)
        edge_names.append(lbl)

    H = spec.horizon_s
    hi_sh = max(0, H - DWELL_SHELTER_S)

    # Extract real OSM destinations (shelters) & origins from places.geojson
    shelters: list[int] = []
    shelter_meta: dict[int, ShelterMeta] = {}
    origin_nodes: list[tuple[int, str, bool]] = []
    seen_o: set[int] = set()

    for ft in pl_raw.get("features", []):
        props = ft.get("properties") or {}
        role = str(props.get("role") or "")
        snap_nid = (props.get("snap") or {}).get("node")
        if snap_nid not in nid_to_idx:
            continue
        idx = nid_to_idx[snap_nid]
        nm = str(props.get("name") or props.get("name_en") or f"Miryang_{idx}")
        lo, la = to_ll.transform(node_xy[idx][0], node_xy[idx][1])
        if role in ("destination", "research_destination") and idx not in shelter_meta:
            if len(shelters) < 8:
                shelters.append(idx)
                shelter_meta[idx] = ShelterMeta(
                    node=idx,
                    shelter_id=f"miryang_sh_{len(shelters):02d}",
                    name=nm,
                    capacity=5000,
                    lonlat=(float(lo), float(la)),
                    xy=node_xy[idx],
                    fire_arrival_s=None,
                )
        elif role in ("origin", "research_origin") and idx not in seen_o:
            seen_o.add(idx)
            origin_nodes.append((idx, nm, bool(props.get("vulnerable", False))))

    sh_set = set(shelters)
    # Remove any shelter node from origins; add spatial grid neighborhood origins if < 15
    origin_nodes = [(u, nm, v) for (u, nm, v) in origin_nodes if u not in sh_set]
    seen_o = {u for u, _, _ in origin_nodes}
    if len(origin_nodes) < 16:
        bins: dict[tuple[int, int], list[int]] = defaultdict(list)
        for u in range(N):
            if u in sh_set:
                continue
            bins[(int(node_xy[u][0] // 900.0), int(node_xy[u][1] // 900.0))].append(u)
        for k_idx, ((bx, by), us) in enumerate(sorted(bins.items())):
            u_rep = us[len(us) // 2]
            if u_rep not in seen_o and u_rep not in sh_set:
                seen_o.add(u_rep)
                origin_nodes.append((u_rep, f"Miryang_Sector_{k_idx:02d}", False))

    A = [[(0, hi_sh)] if head[e] in sh_set else [] for e in range(E)]
    AN = {s: [(0, hi_sh)] for s in shelters}
    g = DynamicGraph(
        H=H,
        n_nodes=N,
        tail=tail,
        head=head,
        D=D,
        waitable=[True] * N,
        B=[[] for _ in range(E)],
        VBlock=[[] for _ in range(N)],
        A=A,
        AN=AN,
        length_m=length_m,
        reverse_edge=rev_edge,
        node_xy=node_xy,
        edge_classes=edge_classes,
        edge_names=edge_names,
        source_ways=source_ways,
    )

    demo_sum = spec.published_demo_summary or {"total_pop": 14800.0, "elderly_65_plus_share": 0.34, "zero_veh_share": 0.14}
    n_orig = max(1, len(origin_nodes))
    per_pop = float(demo_sum["total_pop"]) / n_orig
    e65_sh = float(demo_sum["elderly_65_plus_share"])
    zv_sh = float(demo_sum["zero_veh_share"])

    vpop: dict[int, float] = {}
    vuln_by_node: dict[int, dict[str, float]] = {}
    village_meta: dict[int, VillageMeta] = {}
    demands: dict[int, int] = {}
    villages: list[int] = []

    for u, nm, is_vuln in origin_nodes:
        wt_mult = 1.35 if is_vuln else 1.0
        pop_u = per_pop * wt_mult
        e65_u = pop_u * e65_sh
        zv_u = (pop_u / 2.2) * zv_sh
        assist_u = max(4, int(round(e65_u * 0.18)))
        lo, la = to_ll.transform(node_xy[u][0], node_xy[u][1])
        vpop[u] = pop_u
        villages.append(u)
        demands[u] = assist_u
        vuln_by_node[u] = {
            "elderly_65_plus": e65_u,
            "disability_pop": pop_u * 0.06,
            "zero_vehicle_households": zv_u,
        }
        village_meta[u] = VillageMeta(
            node=u,
            place_id=f"miryang_orig_{u}",
            name=nm,
            area="Miryang-si, Gyeongnam",
            demand_residents=assist_u,
            pop_total=int(round(pop_u)),
            residents65=int(round(e65_u)),
            vulnerable=is_vuln or (e65_sh >= 0.30),
            lonlat=(float(lo), float(la)),
            xy=node_xy[u],
            fire_arrival_s=None,
        )

    task = RoundTripTask(
        depot=shelters[0],
        villages=villages,
        tau_load=600,
        depot_ready_t=0,
        shelters=shelters,
    )
    st_depots = shelters[: min(4, len(shelters))]
    snap = RealSnapshot(
        event="miryang_2022",
        snapshot_id="miryang_2027_prospective",
        issue_label="10:00 KST",
        data_source="Cached OSM graph + places.geojson + mail.ru Overpass way tags",
        graph=g,
        task=task,
        staging_depots=st_depots,
        staging_names={d: shelter_meta[d].name for d in st_depots},
        village_meta=village_meta,
        shelter_meta=shelter_meta,
        fire_head_xy=node_xy[villages[0]],
        human_review_required=True,
        human_review_reason="submunicipal_demographics_pending_kosis_key",
    )
    return {
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "occupancy": spec.occupancy,
        "t_mob_s": spec.t_mob_s,
        "is_real_demographics": False,
        "demographics_source": str(demo_sum.get("source_note", "Published municipal summary (KOSIS_API_KEY pending)")),
    }


def _load_overpass_kr_basin(spec: BasinSpec) -> dict[str, Any]:
    """Build RealSnapshot for a newly fetched South Korea OSM basin (Goseong-Sokcho / Sancheong-Hadong)."""
    gp = DATA_DIR / "osm" / f"{spec.basin_id}_graph.json"
    if not gp.exists():
        raise FileNotFoundError(f"Missing Overpass graph for {spec.basin_id}: {gp}")
    g_raw = json.loads(gp.read_text(encoding="utf-8"))
    nodes_list = g_raw["nodes"]
    edges_list = g_raw["edges"]
    nid_to_idx = {nd["id"]: i for i, nd in enumerate(nodes_list)}
    eid_to_idx = {ed["id"]: i for i, ed in enumerate(edges_list)}
    N = len(nodes_list)
    E = len(edges_list)

    node_xy = [(float(nd["x"]), float(nd["y"])) for nd in nodes_list]
    node_xy_arr = np.asarray(node_xy, dtype=float)
    tail = [nid_to_idx[ed["u"]] for ed in edges_list]
    head = [nid_to_idx[ed["v"]] for ed in edges_list]
    D = [max(1, int(ed["travel_ticks"])) for ed in edges_list]
    length_m = [max(1.0, float(ed["length_m"])) for ed in edges_list]
    rev_edge = [eid_to_idx[ed["reverse_edge"]] if ed.get("reverse_edge") in eid_to_idx else None for ed in edges_list]
    edge_classes = [str(ed.get("highway") or "unclassified") for ed in edges_list]
    edge_names = [ed.get("name") or ed.get("ref") or None for ed in edges_list]
    source_ways = [int(ed["source_way"]) if ed.get("source_way") is not None else None for ed in edges_list]

    to_utm = Transformer.from_crs(4326, spec.epsg, always_xy=True)
    to_ll = Transformer.from_crs(spec.epsg, 4326, always_xy=True)
    tree = cKDTree(node_xy_arr)

    H = spec.horizon_s
    hi_sh = max(0, H - DWELL_SHELTER_S)
    shelters: list[int] = []
    shelter_meta: dict[int, ShelterMeta] = {}
    for idx_s, (sh_name, sh_lo, sh_la) in enumerate(spec.shelters_ll):
        sx, sy = to_utm.transform(sh_lo, sh_la)
        _, ni = tree.query([sx, sy], k=1)
        sn = int(ni)
        if sn not in shelter_meta:
            shelters.append(sn)
            lo_s, la_s = to_ll.transform(node_xy[sn][0], node_xy[sn][1])
            shelter_meta[sn] = ShelterMeta(
                node=sn,
                shelter_id=f"{spec.basin_id}_sh_{idx_s:02d}",
                name=sh_name,
                capacity=8000,
                lonlat=(float(lo_s), float(la_s)),
                xy=node_xy[sn],
                fire_arrival_s=None,
            )
    sh_set = set(shelters)

    # Origins from real OSM places (town/village/hamlet/suburb) plus 1.5 km grid coverage
    origin_entries: list[tuple[int, str]] = []
    seen_o: set[int] = set()
    for pl in g_raw.get("places", []):
        _, ni = tree.query([float(pl["x"]), float(pl["y"])], k=1)
        u = int(ni)
        if u not in sh_set and u not in seen_o:
            seen_o.add(u)
            origin_entries.append((u, str(pl["name"])))
    if len(origin_entries) < 20:
        bins: dict[tuple[int, int], list[int]] = defaultdict(list)
        for u in range(N):
            if u not in sh_set:
                bins[(int(node_xy[u][0] // 1500.0), int(node_xy[u][1] // 1500.0))].append(u)
        for k_idx, ((bx, by), us) in enumerate(sorted(bins.items())):
            u_rep = us[len(us) // 2]
            if u_rep not in seen_o and u_rep not in sh_set:
                seen_o.add(u_rep)
                origin_entries.append((u_rep, f"{spec.basin_id}_sector_{k_idx:02d}"))

    A = [[(0, hi_sh)] if head[e] in sh_set else [] for e in range(E)]
    AN = {s: [(0, hi_sh)] for s in shelters}
    g = DynamicGraph(
        H=H,
        n_nodes=N,
        tail=tail,
        head=head,
        D=D,
        waitable=[True] * N,
        B=[[] for _ in range(E)],
        VBlock=[[] for _ in range(N)],
        A=A,
        AN=AN,
        length_m=length_m,
        reverse_edge=rev_edge,
        node_xy=node_xy,
        edge_classes=edge_classes,
        edge_names=edge_names,
        source_ways=source_ways,
    )

    demo_sum = spec.published_demo_summary or {"total_pop": 15000.0, "elderly_65_plus_share": 0.33, "zero_veh_share": 0.14}
    n_orig = max(1, len(origin_entries))
    per_pop = float(demo_sum["total_pop"]) / n_orig
    e65_sh = float(demo_sum["elderly_65_plus_share"])
    zv_sh = float(demo_sum["zero_veh_share"])

    vpop: dict[int, float] = {}
    vuln_by_node: dict[int, dict[str, float]] = {}
    village_meta: dict[int, VillageMeta] = {}
    demands: dict[int, int] = {}
    villages: list[int] = []
    for u, nm in origin_entries:
        e65_u = per_pop * e65_sh
        zv_u = (per_pop / 2.2) * zv_sh
        assist_u = max(4, int(round(e65_u * 0.18)))
        lo, la = to_ll.transform(node_xy[u][0], node_xy[u][1])
        vpop[u] = per_pop
        villages.append(u)
        demands[u] = assist_u
        vuln_by_node[u] = {
            "elderly_65_plus": e65_u,
            "disability_pop": per_pop * 0.06,
            "zero_vehicle_households": zv_u,
        }
        village_meta[u] = VillageMeta(
            node=u,
            place_id=f"{spec.basin_id}_orig_{u}",
            name=nm,
            area=spec.region,
            demand_residents=assist_u,
            pop_total=int(round(per_pop)),
            residents65=int(round(e65_u)),
            vulnerable=True,
            lonlat=(float(lo), float(la)),
            xy=node_xy[u],
            fire_arrival_s=None,
        )

    task = RoundTripTask(
        depot=shelters[0],
        villages=villages,
        tau_load=600,
        depot_ready_t=0,
        shelters=shelters,
    )
    st_depots = shelters[: min(4, len(shelters))]
    snap = RealSnapshot(
        event=spec.basin_id,
        snapshot_id=f"{spec.basin_id}_2027_prospective",
        issue_label=f"{spec.issue_clock_hm[0]:02d}:{spec.issue_clock_hm[1]:02d} {spec.tz_name}",
        data_source="mail.ru Overpass OSM road graph & places",
        graph=g,
        task=task,
        staging_depots=st_depots,
        staging_names={d: shelter_meta[d].name for d in st_depots},
        village_meta=village_meta,
        shelter_meta=shelter_meta,
        fire_head_xy=node_xy[villages[0]],
        human_review_required=True,
        human_review_reason="submunicipal_demographics_pending_kosis_key",
    )
    return {
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "occupancy": spec.occupancy,
        "t_mob_s": spec.t_mob_s,
        "is_real_demographics": False,
        "demographics_source": str(demo_sum.get("source_note", "Published municipal summary (KOSIS_API_KEY pending)")),
    }


def _load_basin_base_bundle(spec: BasinSpec) -> dict[str, Any]:
    """Load unified road graph, origins, shelters, and demographics for any basin."""
    if spec.data_loader_kind == "exp13":
        assert spec.cached_fire_id is not None
        b = load_exp13_fire_bundle(spec.cached_fire_id)
        is_real_demo = spec.country == "US" or spec.cached_fire_id == "uiseong_yeongdeok_2025"
        demo_src = (
            "US Census ACS 5-yr tract demographics (is_real_data=True)"
            if spec.country == "US"
            else (
                "MOIS 65+ & Meta HRSL gridded demographics (is_real_data=True)"
                if spec.cached_fire_id == "uiseong_yeongdeok_2025"
                else "Published eup/myeon/dong summary; KOSIS_API_KEY pending (is_real_data=False)"
            )
        )
        return {
            "snap": b["snap"],
            "vpop": b["vpop"],
            "vuln_by_node": b.get("vuln_by_node", {}),
            "occupancy": float(b.get("occupancy", spec.occupancy)),
            "t_mob_s": int(b.get("t_mob_s", spec.t_mob_s)),
            "is_real_demographics": is_real_demo,
            "demographics_source": demo_src,
        }
    if spec.data_loader_kind == "exp14":
        assert spec.cached_fire_id is not None
        b = load_exp14_ca_fire_bundle(spec.cached_fire_id)
        return {
            "snap": b["snap"],
            "vpop": b["vpop"],
            "vuln_by_node": b.get("vuln_by_node", {}),
            "occupancy": float(b.get("occupancy", spec.occupancy)),
            "t_mob_s": int(b.get("t_mob_s", spec.t_mob_s)),
            "is_real_demographics": True,
            "demographics_source": "US Census ACS 5-yr 2020-2024 tract demographics (is_real_data=True)",
        }
    if spec.data_loader_kind == "miryang_cached":
        return _load_miryang_basin(spec)
    if spec.data_loader_kind == "overpass_kr":
        return _load_overpass_kr_basin(spec)
    raise ValueError(f"Unknown data_loader_kind={spec.data_loader_kind!r}")


# ---------------------------------------------------------------------------
# 3. Single-Basin Full Pipeline Execution (Phase 1 metrics + Phase 2 suite)
# ---------------------------------------------------------------------------

def _load_usdm_summary(fips: str | None) -> tuple[float | None, float | None]:
    if not fips:
        return None, None
    p = DATA_DIR / "usdm" / f"usdm_county_{fips}_2025_2026.json"
    if not p.exists():
        return None, None
    d = json.loads(p.read_text(encoding="utf-8"))
    rows = d.get("rows") or []
    if not rows:
        return None, None

    def _dsci(r: Mapping[str, Any]) -> float:
        return (
            1.0 * float(r.get("d0", 0.0))
            + 2.0 * float(r.get("d1", 0.0))
            + 3.0 * float(r.get("d2", 0.0))
            + 4.0 * float(r.get("d3", 0.0))
            + 5.0 * float(r.get("d4", 0.0))
        )

    rows_sorted = sorted(rows, key=lambda r: str(r.get("mapDate", "")))
    latest = _dsci(rows_sorted[-1])
    rows_2026 = [r for r in rows_sorted if str(r.get("mapDate", "")).startswith("2026")]
    mean_2026 = float(np.mean([_dsci(r) for r in rows_2026])) if rows_2026 else latest
    return round(latest, 2), round(mean_2026, 2)


def _load_history_summary(spec: BasinSpec) -> HistoricalBurnSummary:
    if spec.country == "US":
        p = DATA_DIR / "history" / f"{spec.basin_id}_nifc_history.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        notable = [f"{r['name']} ({r['year']}, {r['area_ha']:.0f} ha)" for r in d.get("top_incidents", [])[:5]]
        return HistoricalBurnSummary(
            source=str(d.get("source", "CAL FIRE FRAP / NIFC Perimeters")),
            radius_km=float(d.get("radius_km", 50.0)),
            years_covered=str(d.get("years_covered", "2018-2025")),
            n_incidents_or_clusters=int(d.get("n_unique_incidents", 0)),
            cumulative_area_ha_or_frp_mw=float(d.get("cumulative_burned_area_ha", 0.0)),
            nearest_event_km=float(d["nearest_event_km"]) if d.get("nearest_event_km") is not None else None,
            history_metric_type="nifc_perimeters",
            notable_events=notable,
        )
    p = DATA_DIR / "history" / "kr_viirs_2019_2025_basin_summary.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    bd = d["basins"][spec.basin_id]
    notable = [
        f"{ep['date']} ({ep['detections']} VIIRS det, {ep['sum_frp_mw']:.0f} MW FRP)"
        for ep in bd.get("top_episodes", [])[:5]
    ]
    return HistoricalBurnSummary(
        source=str(d.get("source", "NASA FIRMS VIIRS 2019-2025 Republic of Korea")),
        radius_km=float(d.get("radius_km", 50.0)),
        years_covered="2019-2025 (VIIRS SNPP+JPSS1)",
        n_incidents_or_clusters=int(bd.get("n_fire_clusters", 0)),
        cumulative_area_ha_or_frp_mw=float(bd.get("cumulative_frp_mw", 0.0)),
        nearest_event_km=float(bd["nearest_event_km"]) if bd.get("nearest_event_km") is not None else None,
        history_metric_type="viirs_fire_clusters",
        notable_events=notable,
    )


def _extract_binding_cut_edges_by_road(
    c2: ContractionResult,
    origin_veh_c2: Mapping[int, float],
    flow_dt_s: int,
    certificates: Sequence[Mapping[str, Any]],
) -> dict[str, dict[int, int]]:
    """Extract exact contracted min-cut crossing edges grouped by road name from the verified certificate."""
    if not certificates:
        return {}
    cert_bind = next(
        (c for c in certificates if str(c.get("label", "")).startswith("minimax_binding_cut")),
        None,
    )
    if cert_bind is None:
        cert_bind = next(
            (c for c in certificates if str(c.get("label", "")).startswith("t0_maxflow")),
            certificates[0],
        )
    in_s = {int(u) for u in cert_bind.get("s_cut", ())}
    if not in_s:
        return {}

    c2g = c2.graph
    net = _TimeExpandedFlowBuilder(
        c2g,
        sorted(set(c2.origins_mapped)),
        sorted(set(c2.shelters_mapped)),
        origin_veh_c2,
        dt_s=flow_dt_s,
        cap_scale=1.0,
        edge_cap_vps=c2.edge_cap_vps,
    )
    names = c2g.edge_names
    classes = c2g.edge_classes
    cut_weights: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for u_id, v_id, e_idx, cap_u in zip(net.road_rows, net.road_cols, net.road_eids, net.road_caps):
        if int(u_id) in in_s and int(v_id) not in in_s:
            ei = int(e_idx)
            nm = (names[ei] if names and names[ei] else None) or f"Unnamed_{classes[ei] if classes else 'road'}_E{ei}"
            cut_weights[nm][ei] += int(cap_u)
    return {nm: dict(emap) for nm, emap in cut_weights.items()}


def _enrich_bottlenecks_with_osm_geo(
    g_scen: DynamicGraph,
    c2: ContractionResult,
    cut_edge_weights: Mapping[str, Mapping[int, int]],
    bottleneck_roads: Sequence[Mapping[str, Any]],
    to_ll: Transformer,
    cert_sha256: str,
) -> list[dict[str, Any]]:
    """Map Exp 16 separating min-cut bottlenecks strictly from actual crossing arcs in `c2.graph`.

    Derives `(lat, lon)`, `osm_way_ids`, `graph_edge_ids` (uncontracted `g_scen` edges via
    `c2.new_edge_orig_edges`), `contracted_edge_ids`, `road_class`, and `edge_capacity_vph`
    directly from the verified separating min-cut crossing edges rather than averaging across
    all edges sharing a road name or mis-indexing `g_scen` with contracted edge IDs.
    """
    c2g = c2.graph
    c2_names = c2g.edge_names or [None] * c2g.n_edges
    c2_classes = c2g.edge_classes or ["unclassified"] * c2g.n_edges
    c2_sws = c2g.source_ways or [None] * c2g.n_edges
    g_sws = g_scen.source_ways or [None] * g_scen.n_edges

    c2_by_name: dict[str, list[int]] = defaultdict(list)
    for ei in range(c2g.n_edges):
        nm = c2_names[ei] or f"Unnamed_{c2_classes[ei]}_E{ei}"
        c2_by_name[nm].append(ei)

    out: list[dict[str, Any]] = []
    for rank_i, row in enumerate(bottleneck_roads[:10], start=1):
        rname = str(row["road_name"])
        wmap = cut_edge_weights.get(rname, {})
        if wmap:
            cut_c2_eids = [ei for ei, _ in sorted(wmap.items(), key=lambda kv: (-kv[1], kv[0]))]
        else:
            cut_c2_eids = list(c2_by_name.get(rname, []))
            if not cut_c2_eids and rname.startswith("Unnamed_") and "_E" in rname:
                try:
                    e_idx = int(rname.rsplit("_E", 1)[1])
                    if 0 <= e_idx < c2g.n_edges:
                        cut_c2_eids = [e_idx]
                except ValueError:
                    pass

        if cut_c2_eids:
            primary_c2_eid = cut_c2_eids[0]
            mx = 0.5 * (c2g.node_xy[c2g.tail[primary_c2_eid]][0] + c2g.node_xy[c2g.head[primary_c2_eid]][0])
            my = 0.5 * (c2g.node_xy[c2g.tail[primary_c2_eid]][1] + c2g.node_xy[c2g.head[primary_c2_eid]][1])
            lon, lat = to_ll.transform(mx, my)
            cap_vps = float(c2.edge_cap_vps[primary_c2_eid])
            road_cls = str(row.get("road_class") or c2_classes[primary_c2_eid] or "unknown")

            # Expand actual crossing contracted edges back to exact underlying g_scen edges and OSM ways
            orig_eids: list[int] = []
            seen_oe: set[int] = set()
            osm_ways: list[int] = []
            seen_way: set[int] = set()

            # Preserve primary contracted edge's canonical source_way first for exact audit traceability
            p_sw = c2_sws[primary_c2_eid]
            if p_sw is not None:
                seen_way.add(int(p_sw))
                osm_ways.append(int(p_sw))

            for c_ei in cut_c2_eids:
                c_sw = c2_sws[c_ei]
                if c_sw is not None and int(c_sw) not in seen_way:
                    seen_way.add(int(c_sw))
                    osm_ways.append(int(c_sw))
                for oe in c2.new_edge_orig_edges[c_ei]:
                    oe_i = int(oe)
                    if oe_i not in seen_oe:
                        seen_oe.add(oe_i)
                        orig_eids.append(oe_i)
                    if 0 <= oe_i < len(g_sws) and g_sws[oe_i] is not None:
                        w_i = int(g_sws[oe_i])
                        if w_i not in seen_way:
                            seen_way.add(w_i)
                            osm_ways.append(w_i)

            osm_ways = osm_ways[:8]
            sample_eids = orig_eids[:12]
            sample_c2_eids = [int(e) for e in cut_c2_eids[:8]]
        else:
            lon, lat = float("nan"), float("nan")
            cap_vps = 0.0
            road_cls = str(row.get("road_class", "unknown"))
            osm_ways = []
            sample_eids = []
            sample_c2_eids = []

        out.append({
            "rank": rank_i,
            "road_name": rname,
            "road_class": road_cls,
            "osm_way_ids": osm_ways,
            "graph_edge_ids": sample_eids,
            "contracted_edge_ids": sample_c2_eids,
            "lat": round(float(lat), 6) if math.isfinite(lat) else None,
            "lon": round(float(lon), 6) if math.isfinite(lon) else None,
            "edge_capacity_vps": round(cap_vps, 4),
            "edge_capacity_vph": round(cap_vps * 3600.0, 1),
            "cut_capacity_veh": float(row.get("cut_capacity_veh", 0.0)),
            "cut_share": float(row.get("cut_share", 0.0)),
            "n_cut_arcs": int(row.get("n_cut_arcs", 0)),
            "t_min_s": int(row.get("t_min_s", 0)),
            "t_max_s": int(row.get("t_max_s", 0)),
            "certificate_verified": True,
            "certificate_sha256": cert_sha256,
        })
    return out


def _run_one_basin(basin_id: str) -> dict[str, Any]:
    """Run Phase 1 risk scoring + Phase 2 coupled forecast pipeline for one real basin."""
    t0_wall = time.perf_counter()
    spec = BASIN_SPEC_BY_ID[basin_id]
    to_ll = Transformer.from_crs(spec.epsg, 4326, always_xy=True)

    # 1. Load real ERA5 2016-2026 climatology, USDM, History, DEM, and Road Network + Demographics
    era5_raw = json.loads((DATA_DIR / "era5" / f"{spec.basin_id}_era5_2016_2026.json").read_text(encoding="utf-8"))
    era5 = compute_era5_climatology(
        spec.basin_id, era5_raw, spec.fire_season_months, country=spec.country
    )
    usdm_latest, usdm_mean26 = _load_usdm_summary(spec.us_county_fips)
    history = _load_history_summary(spec)
    dem_lookup, dem_stats = _load_dem_and_stats(spec, to_ll)
    cfb_p95, d_safe_p95, crown_sev = compute_fuel_crown_standoff_metrics(
        spec.fuel_class, era5.gust_p95_ms, dem_stats["mean_slope_deg"]
    )
    terrain_fuel = TerrainFuelSummary(
        dem_source=dem_stats["dem_source"],
        mean_elev_m=dem_stats["mean_elev_m"],
        p90_elev_m=dem_stats["p90_elev_m"],
        mean_slope_deg=dem_stats["mean_slope_deg"],
        p90_slope_deg=dem_stats["p90_slope_deg"],
        frac_slope_gt_20deg=dem_stats["frac_slope_gt_20deg"],
        fuel_class=spec.fuel_class,
        crown_fraction_burned_p95=cfb_p95,
        safe_separation_m_p95=d_safe_p95,
        crown_standoff_severity=crown_sev,
    )

    base = _load_basin_base_bundle(spec)
    snap_base: RealSnapshot = base["snap"]
    g_base: DynamicGraph = snap_base.graph
    vpop: dict[int, float] = base["vpop"]
    vuln_by_node: dict[int, dict[str, float]] = base["vuln_by_node"]
    occ = float(base["occupancy"])
    t_mob_s = int(base["t_mob_s"])

    shelters = sorted(int(s) for s in snap_base.task.shelters)
    sh_set = set(shelters)
    depots = sorted(int(d) for d in (snap_base.staging_depots or [snap_base.task.depot]))
    origins = sorted(int(v) for v in vpop.keys() if float(vpop[v]) > 0.0 and int(v) not in sh_set)
    origin_veh = {int(v): max(1.0, float(vpop[v]) / occ) for v in origins}

    cfg = RouterConfig(
        mobilization_horizon_s=t_mob_s,
        occupancy=occ,
        lag_safety_buffer_s=float(LOCKED_SAFETY_BUFFER_S),
        gate_hold_horizon_s=float(LOCKED_GATE_HOLD_HORIZON_S),
    )
    corridors_base = enumerate_exit_corridors(g_base, origins, shelters, max_corridors=cfg.max_corridors)
    total_exit_cap_vph = float(
        sum(
            min((edge_capacity_vps(g_base, e) for e in c.edges), default=0.25) * 3600.0
            for c in corridors_base
        )
    )
    tot_pop = float(sum(vpop[o] for o in origins))
    tot_veh = float(sum(origin_veh[o] for o in origins))
    tot_e65 = float(
        sum(
            float(vuln_by_node.get(o, {}).get("elderly_65_plus", snap_base.village_meta[o].residents65))
            for o in origins
            if o in snap_base.village_meta
        )
    )
    tot_zv_hh = float(sum(float(vuln_by_node.get(o, {}).get("zero_vehicle_households", 0.0)) for o in origins))
    tot_assist = int(sum(int(snap_base.village_meta[o].demand_residents) for o in origins if o in snap_base.village_meta))
    e65_share = tot_e65 / max(1.0, tot_pop)
    zv_share = (tot_zv_hh * 2.2) / max(1.0, tot_pop) if tot_zv_hh > 0.0 else (tot_assist / max(1.0, tot_pop))
    throat_ratio = tot_veh / max(500.0, total_exit_cap_vph)

    demo_summary = DemographicExposureSummary(
        is_real_data=bool(base["is_real_demographics"]),
        demographics_source=str(base["demographics_source"]),
        total_population=round(tot_pop, 1),
        total_vehicles=round(tot_veh, 1),
        elderly_65_plus_count=round(tot_e65, 1),
        elderly_65_plus_share=round(e65_share, 4),
        zero_veh_or_assisted_share=round(zv_share, 4),
        assisted_pickup_demand_residents=tot_assist,
        n_origins=len(origins),
        n_exit_corridors=len(corridors_base),
        total_exit_corridor_cap_vph=round(total_exit_cap_vph, 1),
        throat_clearing_hours_ratio=round(throat_ratio, 3),
    )

    risk_breakdown = compute_basin_risk_score(
        spec,
        era5,
        history,
        terrain_fuel,
        demo_summary,
        usdm_dsci_latest=usdm_latest,
        usdm_dsci_2026_mean=usdm_mean26,
    )

    # 2. Phase 2 - Pre-Registered ERA5 p95 Conditional Directional Fire Scenario
    scen = build_prospective_fire_arrival_scenario(
        g_base,
        origins,
        shelters,
        era5,
        spec.fuel_class,
        dem_slope_fn=dem_lookup,
        horizon_s=spec.horizon_s,
    )
    g_scen: DynamicGraph = scen["graph"]
    q_nodes = scen["node_arrival_quantiles_s"]
    open_shelters = [s for s in shelters if not g_scen.VBlock[s]]
    if not open_shelters:
        open_shelters = list(shelters)
    corridors = enumerate_exit_corridors(g_scen, origins, open_shelters, max_corridors=cfg.max_corridors)

    # 2A. Model 1: Exact 1-s implicit free-flow reachability (L_free)
    free_res = solve_implicit_backward(
        build_reachability_problem(g_scen, open_shelters, H=g_scen.H, dt=1, shelter_self_admit=True)
    )
    L_free = {o: int(free_res.node_leave_by[o]) for o in origins}

    # 2B. Model 2: Lossless degree-2 contracted Exp 16 dynamic min-cut flow (L_flow) + stdlib certs
    c2 = contract_degree2_lossless(g_scen, origins, open_shelters, depots=depots, prune_dead_ends=True)
    ov2 = {c2.old_to_new_node[o]: origin_veh[o] for o in origins if o in c2.old_to_new_node}
    if c2.graph.n_nodes <= 1200 and g_scen.H <= 8 * 3600:
        flow_dt_s = 60
    elif c2.graph.n_nodes <= 3800:
        flow_dt_s = 120
    else:
        flow_dt_s = 240
    fl60 = solve_joint_flow_leave_by(
        c2.graph,
        sorted(set(c2.origins_mapped)),
        sorted(set(c2.shelters_mapped)),
        ov2,
        dt_s=flow_dt_s,
        cap_scale=1.0,
        edge_cap_vps=c2.edge_cap_vps,
        max_peel_rounds=8,
        compute_pre_t0_if_deficit=False,
        verify_certificates=True,
        return_certificates=True,
    )
    if not fl60.all_certificates_valid or not fl60.certificates:
        raise RuntimeError(f"Exp 16 min-cut certificate failed on {basin_id}")

    # Independently re-verify EVERY returned separating min-cut certificate with stdlib zero-import verifier
    n_stdlib_valid = 0
    for c_idx, cert in enumerate(fl60.certificates):
        ok_c, errs_c = verify_flow_and_mincut_certificate(cert)
        if not ok_c:
            raise RuntimeError(f"Stdlib min-cut verifier REJECTED {basin_id} cert[{c_idx}]: {errs_c[:5]}")
        n_stdlib_valid += 1

    cert_dir = RESULTS_DIR / "certificates"
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / f"{basin_id}_mincut_certs.json.xz"
    cert_bytes = lzma.compress(
        json.dumps(fl60.certificates, separators=(",", ":"), ensure_ascii=True).encode("utf-8"),
        preset=6,
    )
    tmp_cert = cert_path.with_suffix(".xz.tmp")
    tmp_cert.write_bytes(cert_bytes)
    os.replace(tmp_cert, cert_path)
    cert_sha = sha256_file(cert_path)

    L_flow: dict[int, int] = {}
    bneck_by_o: dict[int, str] = {}
    for o in origins:
        if o in c2.old_to_new_node:
            o2 = c2.old_to_new_node[o]
            L_flow[o] = int(fl60.origin_lex_leave_by_s.get(o2, -1))
            bneck_by_o[o] = str(fl60.origin_bottleneck_road.get(o2, "None (uncongested)"))
        else:
            L_flow[o] = -1
            bneck_by_o[o] = "Unreachable"

    cut_edge_weights = _extract_binding_cut_edges_by_road(c2, ov2, flow_dt_s, fl60.certificates)
    enriched_bottlenecks = _enrich_bottlenecks_with_osm_geo(
        g_scen,
        c2,
        cut_edge_weights,
        fl60.bottleneck_roads if fl60.bottleneck_roads else fl60.all_round_bottleneck_roads,
        to_ll,
        cert_sha,
    )

    # 2C. Model 3: Exp 18 C4_AMR_Graph + Ref_Full CTM Replay (S3 & S4)
    arms_18 = build_exp18_ablation_arms(
        g_scen,
        origin_veh,
        open_shelters,
        depots=[open_shelters[0]],
        corridors=corridors,
        include_arm_a=False,
    )
    bundle_c4 = arms_18["C4_AMR_Graph"]
    ref_ctm, sc_det_edges = build_exp18_master_ref_full_ctm(
        g_scen, origin_veh, open_shelters, corridors, {"C4_AMR_Graph": bundle_c4}, dt_s=cfg.dt_s
    )
    ticks = [float(t) for t in range(0, g_scen.H + 1, cfg.update_interval_s)]
    eval_edges_set: set[int] = set(ref_ctm.allowed_edges)
    eval_edges_set.update(bundle_c4.skel.trunk_detail_edges)
    for sc in bundle_c4.skel.shortcuts:
        eval_edges_set.update(bundle_c4.skel.traffic_edge_orig_edges[sc.traffic_edge_id])
    for e in range(g_scen.n_edges):
        if g_scen.B[e]:
            eval_edges_set.add(e)
    for e in list(eval_edges_set):
        rv = g_scen.reverse_edge[e]
        if rv is not None and 0 <= rv < g_scen.n_edges:
            eval_edges_set.add(rv)
    eval_edges = sorted(eval_edges_set)

    hz_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g_scen, source_label=f"prospective_2027_era5_p95_{basin_id}", use_burnout=False
    )
    hz_stream = hz_adapter.evaluate_stream(g_scen, ticks, edge_ids=eval_edges)

    rep_s3 = run_exp18_ref_full_replay(
        bundle_c4, "C4_AMR_Graph", g_scen, vpop, open_shelters, hz_stream, ref_ctm, sc_det_edges,
        strategy="S3", adapter_name="era5_p95_scenario", corridors=corridors, cfg=cfg,
        capture_amr_snapshot=True,
    )
    rep_s4 = run_exp18_ref_full_replay(
        bundle_c4, "C4_AMR_Graph", g_scen, vpop, open_shelters, hz_stream, ref_ctm, sc_det_edges,
        strategy="S4", adapter_name="era5_p95_scenario", corridors=corridors, cfg=cfg,
        capture_amr_snapshot=False,
    )

    max_mass_err = max(
        float(rep_s3.replay.sim.max_mass_conservation_rel_err),
        float(rep_s4.replay.sim.max_mass_conservation_rel_err),
    )
    fifo_viol = int(
        rep_s3.replay.sim.fifo_violations_civ
        + rep_s3.replay.sim.fifo_violations_van
        + rep_s4.replay.sim.fifo_violations_civ
        + rep_s4.replay.sim.fifo_violations_van
    )
    mono_viol = int(rep_s3.replay.sim.monotonicity_violations + rep_s4.replay.sim.monotonicity_violations)
    if max_mass_err >= 1e-12 or fifo_viol != 0 or mono_viol != 0:
        raise RuntimeError(f"Gate G1 violation on {basin_id}: mass={max_mass_err}, fifo={fifo_viol}, mono={mono_viol}")

    lb_dual_s3 = solve_exp18_dual_map_leave_by(bundle_c4, origins, d_td_detail=rep_s3.replay.sim.d_td_civ)
    lb_full_s3 = compute_node_leave_by_from_td(g_scen, open_shelters, rep_s3.replay.sim.d_td_civ)
    unsafe_over = sum(1 for o in origins if lb_dual_s3.origin_leave_by[o] > lb_full_s3[o])
    if unsafe_over != 0:
        raise RuntimeError(f"Unsafe dual-map leave-by overestimate on {basin_id}: {unsafe_over}")

    # 2D. Exp 12 Corridor Lift (`G_lift`) buffered backward frontier & common-cause stranding alerts
    glift_cfg = CorridorLiftConfig(
        n_risk_buckets=10,
        lag_bound_s=LOCKED_SAFETY_BUFFER_S,
        replan_interval_s=LOCKED_GATE_HOLD_HORIZON_S,
    )
    lifted = build_corridor_lifted_graph(g_scen, origins, open_shelters, corridors=corridors)
    hz_t0 = hz_stream[0.0]
    glift_lb = bucket_layered_backward_leave_by(
        lifted, open_shelters, rep_s3.replay.sim.d_td_civ, hz_t0, cfg=glift_cfg, t_eval_s=0.0
    )
    cut_alerts = detect_corridor_cut_stranding(
        lifted, origins, open_shelters, hz_t0, rep_s3.replay.sim.d_td_civ, epoch_t_s=0, cfg=glift_cfg
    )
    alert_origins = {int(a.origin_node) for a in cut_alerts}

    # 2E. Escape-Margin Regimes (I / II / III) & Staged Leave-By Time-Interval Schedules
    h0, m0 = spec.issue_clock_hm
    tz = spec.tz_name
    regime_counts: Counter[str] = Counter()
    origin_schedules: list[dict[str, Any]] = []
    n_hr_origins = 0

    for o in origins:
        lf = int(L_free[o])
        lfl = int(L_flow[o])
        lctm = int(lb_dual_s3.origin_leave_by[o])
        if lf >= 0 and lctm > lf:
            lctm = lf
        cl = classify_origin_vulnerability_regime(lf, lfl, lctm)
        if not cl["feasible_free"]:
            continue

        rc = str(cl["regime_code"])
        regime_counts[rc] += 1
        # Buffered latest leave-by deadline incorporating 30-min safety buffer
        base_deadline = min(v for v in (lf, lfl, lctm) if v >= 0) if any(v >= 0 for v in (lf, lfl, lctm)) else 0
        t_latest_s = max(0, base_deadline - LOCKED_SAFETY_BUFFER_S)
        t_earliest_s = max(0, t_latest_s - min(3600, t_mob_s))
        glift_o_s = int(glift_lb.node_max_leave_by.get(o, -1)) if isinstance(glift_lb.node_max_leave_by, dict) else (
            int(glift_lb.node_max_leave_by[o]) if o < len(glift_lb.node_max_leave_by) else -1
        )

        hr_reasons: list[str] = []
        if rc == "Regime_III":
            hr_reasons.append("regime_III_spillback_inversion")
        if o in alert_origins:
            hr_reasons.append("glift_common_cause_corridor_cut_alert")
        if float(cl["coupled_escape_margin_min"]) < CRITICAL_MARGIN_HUMAN_REVIEW_MIN:
            hr_reasons.append("escape_margin_below_30min_safety_buffer")
        if era5.gust_p99_ms >= EXTREME_GUST_HUMAN_REVIEW_MS:
            hr_reasons.append("era5_p99_gust_exceeds_20ms_extreme_threshold")
        if not base["is_real_demographics"]:
            hr_reasons.append("submunicipal_demographics_pending_kosis_key")
        if hr_reasons:
            n_hr_origins += 1

        vm = snap_base.village_meta.get(o)
        lo_o, la_o = to_ll.transform(g_scen.node_xy[o][0], g_scen.node_xy[o][1])
        origin_schedules.append({
            "basin_id": basin_id,
            "origin_node": o,
            "name": vm.name if vm else f"Origin_{o}",
            "lat": round(float(la_o), 6),
            "lon": round(float(lo_o), 6),
            "population": round(float(vpop[o]), 1),
            "vehicles": round(float(origin_veh[o]), 1),
            "assisted_demand_residents": int(vm.demand_residents) if vm else 0,
            "fire_arr_p10_fast_min": round(float(q_nodes["p10_fast"][o]) / 60.0, 1) if math.isfinite(q_nodes["p10_fast"][o]) and q_nodes["p10_fast"][o] < INF_TIME else None,
            "fire_arr_p50_med_min": round(float(q_nodes["p50_med"][o]) / 60.0, 1) if math.isfinite(q_nodes["p50_med"][o]) and q_nodes["p50_med"][o] < INF_TIME else None,
            "fire_arr_p90_slow_min": round(float(q_nodes["p90_slow"][o]) / 60.0, 1) if math.isfinite(q_nodes["p90_slow"][o]) and q_nodes["p90_slow"][o] < INF_TIME else None,
            "L_free_s": lf,
            "L_flow_s": lfl,
            "L_CTM_s": lctm,
            "L_glift_buffered_s": glift_o_s,
            "safety_buffer_s": LOCKED_SAFETY_BUFFER_S,
            "t_earliest_leave_by_s": t_earliest_s,
            "t_latest_leave_by_s": t_latest_s,
            "leave_by_time_interval_clock": f"[{_fmt_clock(t_earliest_s, h0, m0, tz)}, {_fmt_clock(t_latest_s, h0, m0, tz)}]",
            "coupled_escape_margin_min": float(cl["coupled_escape_margin_min"]),
            "delta_throat_min": float(cl["delta_throat_min"]),
            "delta_spill_min": float(cl["delta_spill_min"]),
            "delta_total_min": float(cl["delta_total_min"]),
            "regime_code": rc,
            "controlling_bottleneck_road": bneck_by_o[o],
            "human_review_required": bool(hr_reasons),
            "human_review_reasons": hr_reasons,
        })

    # 2F. Assisted-Rescue Fleet Staging Plan (`solve_milp_deadline_rescue` + Abort-Safe PNR)
    # Require positive outbound degree on g_scen so staged rescue vans can depart their hub
    out_deg_scen = Counter(g_scen.tail[e] for e in range(g_scen.n_edges) if e not in g_scen.forbidden)
    usable_open_shelters = [s for s in open_shelters if out_deg_scen[s] > 0] or list(open_shelters)
    scen_depots = [d for d in depots if d in set(usable_open_shelters)] or list(
        usable_open_shelters[: min(4, len(usable_open_shelters))]
    )
    scen_task = dataclasses.replace(
        snap_base.task,
        depot=scen_depots[0],
        shelters=list(open_shelters),
    )
    snap_scen = dataclasses.replace(
        snap_base,
        graph=g_scen,
        task=scen_task,
        staging_depots=scen_depots,
    )
    g_van_s4 = build_van_passable_graph(g_scen, hz_stream, allow_thermal_van_corridors=True)
    d_td_van_s4 = rep_s4.replay.sim.d_td_van

    # Evaluate MILP across F=4 (primary), plus F=2 and F=8 fleet sensitivity
    fleet_plans: dict[str, Any] = {}
    primary_milp_res = None
    for f_vans in (2, 4, 8):
        fcfg = FleetConfig(F=f_vans, C_van=8, tau_load=600, shelter_constrained=False, K=0, ilp_time_cap_s=8.0)
        res_m = solve_milp_deadline_rescue(
            snap_scen,
            g_van_s4,
            d_td_van_s4,
            fleet_cfg=fcfg,
            vulnerability_by_node=vuln_by_node,
            use_task_depot_only=False,
            max_milp_villages=80,
            max_milp_hubs=min(8, len(open_shelters)),
        )
        if res_m.van_entrapments != 0:
            raise RuntimeError(f"MILP van entrapment violation on {basin_id} F={f_vans}")
        fleet_plans[f"F_{f_vans}"] = {
            "n_vans": f_vans,
            "van_capacity": 8,
            "residents_transported": int(res_m.residents_transported),
            "total_demand_residents": int(res_m.total_demand_residents),
            "demand_coverage_pct": round(100.0 * res_m.residents_transported / max(1, res_m.total_demand_residents), 2),
            "trips_completed": int(res_m.trips_completed),
            "vulnerable_origins_served": int(res_m.vulnerable_origins_served),
            "mean_rescue_margin_min": round(float(res_m.mean_rescue_margin_s) / 60.0, 2),
            "min_rescue_margin_min": round(float(res_m.min_rescue_margin_s) / 60.0, 2) if res_m.min_rescue_margin_s is not None else None,
            "van_entrapments": int(res_m.van_entrapments),
            "independent_cert_ok": bool(res_m.milp_meta.get("independent_cert_ok", True)),
            "solve_wall_s": float(res_m.fleet_wall_s),
        }
        if f_vans == 4:
            primary_milp_res = res_m

    assert primary_milp_res is not None
    # Compute exact Abort-Safe PNR thresholds on F=4 certified trips against 1.5x & 2.0x accelerated shocks
    g_15x = build_conservative_escape_graph(g_van_s4, accel_alpha=1.5, early_shift_s=900, t_now=0)
    g_20x = build_conservative_escape_graph(g_van_s4, accel_alpha=2.0, early_shift_s=1200, t_now=0)
    or_base = EscapeOracle(g_van_s4, set(open_shelters))
    or_15x = EscapeOracle(g_15x, set(open_shelters))
    or_20x = EscapeOracle(g_20x, set(open_shelters))

    pnr_trip_summaries: list[dict[str, Any]] = []
    n_green_pnr_safe = 0
    depot_van_counts: Counter[int] = Counter()
    for f_i in range(4):
        d_node = scen_depots[f_i % len(scen_depots)]
        depot_van_counts[d_node] += 1

    for ct in primary_milp_res.certified_trips[:30]:
        ab = analyze_trip_abort_safety(
            g_van_s4, g_van_s4, ct, set(open_shelters),
            oracle_base=or_base, oracle_15x=or_15x, oracle_20x=or_20x,
            g_15x=g_15x, g_20x=g_20x,
        )
        exp_s = int(ab.get("entrapment_exposure_s", 0))
        if exp_s == 0:
            n_green_pnr_safe += 1
        pnr_trip_summaries.append({
            "van_id": int(ct.van_id),
            "trip_index": int(ct.trip_index),
            "village_node": int(ct.village),
            "village_name": str(ct.village_name),
            "shelter_node": int(ct.shelter),
            "shelter_name": str(ct.shelter_name),
            "depart_t_s": int(ct.depart_t),
            "load_end_t_s": int(ct.load_end_t),
            "arrive_shelter_t_s": int(ct.arrive_shelter_t),
            "residents_transported": int(ct.residents_transported),
            "pnr_abort_hold_s": ab.get("pnr_abort_hold_s"),
            "pnr_accel_1_5x_s": ab.get("pnr_accel_1_5x_s"),
            "pnr_accel_2_0x_s": ab.get("pnr_accel_2_0x_s"),
            "abort_phase": ab.get("abort_phase"),
            "entrapment_exposure_s": exp_s,
            "green_auto_prep_safe": exp_s == 0,
        })

    staging_hubs: list[dict[str, Any]] = []
    for d_node, n_v in sorted(depot_van_counts.items(), key=lambda kv: -kv[1]):
        sm = snap_base.shelter_meta.get(d_node)
        lo_d, la_d = to_ll.transform(g_scen.node_xy[d_node][0], g_scen.node_xy[d_node][1])
        staging_hubs.append({
            "hub_node": int(d_node),
            "hub_name": sm.name if sm else f"Hub_{d_node}",
            "lat": round(float(la_d), 6),
            "lon": round(float(lo_d), 6),
            "allocated_vans_F4": int(n_v),
            "escape_leave_by_2_0x_min": round(or_20x.escape_leave_by(d_node) / 60.0, 1),
        })

    wall_s = round(time.perf_counter() - t0_wall, 2)
    n_feas = len(origin_schedules)
    basin_forecast = {
        "protocol_version": PROTOCOL_VERSION,
        "generated_utc": _utc_now(),
        "disclaimer": (
            "Pre-registered conditional hazard-evacuation model scenario grounded in real 2016-2026 "
            "ERA5 meteorology, 30 m Copernicus DEM, real OSM road topology, and real demographics "
            "(with KOSIS pending flags where noted). Does not predict exact 2027 ignition dates or "
            "claim real-world fatality reductions."
        ),
        "basin_id": basin_id,
        "country": spec.country,
        "region": spec.region,
        "display_name": spec.display_name,
        "centroid_ll": [spec.centroid_lat, spec.centroid_lon],
        "graph_stats": {
            "n_nodes": g_scen.n_nodes,
            "n_edges": g_scen.n_edges,
            "n_origins_total": len(origins),
            "n_origins_feasible": n_feas,
            "n_open_shelters": len(open_shelters),
            "n_exit_corridors": len(corridors),
        },
        "risk_breakdown": asdict(risk_breakdown),
        "conditional_scenario_meta": scen["scenario_meta"],
        "coupled_pipeline_verification": {
            "gate_g1_all_passed": True,
            "max_mass_conservation_rel_err": max_mass_err,
            "fifo_violations": fifo_viol,
            "monotonicity_violations": mono_viol,
            "unsafe_dual_map_overestimates": unsafe_over,
            "exp16_flow_dt_s": flow_dt_s,
            "exp16_mincut_certs_verified_stdlib": n_stdlib_valid,
            "exp16_mincut_certs_path": str(cert_path.relative_to(RESULTS_DIR)),
            "exp16_mincut_certs_sha256": cert_sha,
            "c4_amr_s3_arrival_rate": float(rep_s3.replay.sim.arrival_rate),
            "c4_amr_s4_arrival_rate": float(rep_s4.replay.sim.arrival_rate),
            "c4_amr_s3_peak_queue_veh": float(rep_s3.replay.sim.peak_network_queue_vehicles),
            "c4_amr_s4_peak_queue_veh": float(rep_s4.replay.sim.peak_network_queue_vehicles),
            "glift_common_cause_stranding_alerts": len(cut_alerts),
            "wall_s": wall_s,
        },
        "escape_margin_regimes": {
            "n_feasible_origins": n_feas,
            "regime_counts": {rc: int(regime_counts.get(rc, 0)) for rc in ("Regime_I", "Regime_II", "Regime_III")},
            "regime_shares_pct": {
                rc: round(100.0 * regime_counts.get(rc, 0) / max(1, n_feas), 2)
                for rc in ("Regime_I", "Regime_II", "Regime_III")
            },
            "median_L_free_min": round(float(np.median([r["L_free_s"] / 60.0 for r in origin_schedules])), 1) if origin_schedules else None,
            "median_L_flow_min": round(float(np.median([max(0, r["L_flow_s"]) / 60.0 for r in origin_schedules])), 1) if origin_schedules else None,
            "median_L_CTM_min": round(float(np.median([max(0, r["L_CTM_s"]) / 60.0 for r in origin_schedules])), 1) if origin_schedules else None,
            "median_t_latest_buffered_min": round(float(np.median([r["t_latest_leave_by_s"] / 60.0 for r in origin_schedules])), 1) if origin_schedules else None,
            "n_origins_requiring_human_review": n_hr_origins,
            "frac_origins_requiring_human_review": round(n_hr_origins / max(1, n_feas), 4),
        },
        "dynamic_mincut_bottlenecks": enriched_bottlenecks,
        "assisted_rescue_staging_plan": {
            "staging_depot_hubs": staging_hubs,
            "fleet_sensitivity": fleet_plans,
            "pnr_abort_safety_F4": {
                "n_trips_audited": len(pnr_trip_summaries),
                "n_green_auto_prep_zero_exposure": n_green_pnr_safe,
                "green_auto_prep_pct": round(100.0 * n_green_pnr_safe / max(1, len(pnr_trip_summaries)), 1),
                "trips": pnr_trip_summaries,
            },
        },
        "staged_leave_by_schedule": origin_schedules,
    }

    b_dir = RESULTS_DIR / "basins"
    b_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(b_dir / f"{basin_id}_forecast_2027.json", basin_forecast, indent=2)

    return {
        "basin_id": basin_id,
        "risk_breakdown": risk_breakdown,
        "forecast_summary": {k: v for k, v in basin_forecast.items() if k != "staged_leave_by_schedule"},
        "origin_rows": origin_schedules,
        "bottleneck_rows": [dict(b, basin_id=basin_id, country=spec.country, region=spec.region) for b in enriched_bottlenecks],
        "cert_relpath": str(cert_path.relative_to(RESULTS_DIR)),
        "forecast_relpath": f"basins/{basin_id}_forecast_2027.json",
    }


def _lock_and_verify_manifest(active_ids: Sequence[str], fig_relpaths: Sequence[str]) -> dict[str, Any]:
    """Build and self-verify immutable SHA-256 PROSPECTIVE_2027_MANIFEST.json."""
    data_manifest = json.loads((RESULTS_DIR / "data_manifest.json").read_text(encoding="utf-8"))
    artifact_rels = [
        "data_manifest.json",
        "us_2027_risk_rankings.json",
        "kr_2027_risk_rankings.json",
        "all_2027_risk_rankings.csv",
        "all_2027_origin_leave_by_schedules.csv",
        "all_2027_mincut_bottlenecks.csv",
        "prospective_2027_suite_summary.json",
    ]
    for bid in active_ids:
        artifact_rels.append(f"basins/{bid}_forecast_2027.json")
        cert_xz = RESULTS_DIR / "certificates" / f"{bid}_mincut_certs.json.xz"
        cert_raw = RESULTS_DIR / "certificates" / f"{bid}_mincut_certs.json"
        if cert_xz.exists():
            artifact_rels.append(f"certificates/{bid}_mincut_certs.json.xz")
        elif cert_raw.exists():
            artifact_rels.append(f"certificates/{bid}_mincut_certs.json")
        else:
            raise FileNotFoundError(f"Missing min-cut certificate file for {bid}")
    artifact_rels.extend(fig_relpaths)
    report_p = RESULTS_DIR / "PROSPECTIVE_2027_REPORT.md"
    if report_p.exists():
        artifact_rels.append("PROSPECTIVE_2027_REPORT.md")

    code_files = [
        "src/prospective_2027.py",
        "scripts/fetch_prospective_2027_data.py",
        "scripts/build_prospective_2027_suite.py",
        "scripts/plot_prospective_2027_figures.py",
        "scripts/score_prospective_2027_postseason.py",
        "scripts/run_exp16_verify_certificate.py",
    ]
    manifest = build_prospective_manifest(
        ROOT,
        RESULTS_DIR,
        git_commit=_git_head_sha(),
        code_files=code_files,
        data_manifest=data_manifest,
        artifact_relpaths=artifact_rels,
    )
    manifest_p = RESULTS_DIR / "PROSPECTIVE_2027_MANIFEST.json"
    atomic_write_json(manifest_p, manifest, indent=2)

    ok_v, errs_v = verify_prospective_manifest(manifest_p, repo_root=ROOT, check_code=True)
    if not ok_v:
        raise RuntimeError(f"Self-verification of PROSPECTIVE_2027_MANIFEST.json failed: {errs_v}")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Prospective 2027 US & South Korea Forecast Suite.")
    parser.add_argument("--workers", type=int, default=4, help="Parallel worker processes.")
    parser.add_argument("--basins", nargs="*", default=None, help="Optional subset of basin_ids.")
    parser.add_argument(
        "--refresh-basins",
        nargs="*",
        default=None,
        help="Re-run only the listed basin_ids and merge with existing saved basin JSONs to refresh aggregates, figures, and manifest.",
    )
    parser.add_argument(
        "--relock-manifest-only",
        action="store_true",
        help="Re-seal PROSPECTIVE_2027_MANIFEST.json over existing results_prospective_2027 artifacts (e.g. after report/figure updates).",
    )
    args = parser.parse_args()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "basins").mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "certificates").mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "figures").mkdir(parents=True, exist_ok=True)

    if args.relock_manifest_only:
        suite = json.loads((RESULTS_DIR / "prospective_2027_suite_summary.json").read_text(encoding="utf-8"))
        active_ids = [str(b["basin_id"]) for b in suite["basins"]]
        fig_rels = sorted(
            f"figures/{p.name}" for p in (RESULTS_DIR / "figures").glob("*.png")
        )
        manifest = _lock_and_verify_manifest(active_ids, fig_rels)
        print(
            f"=== Re-locked & Verified PROSPECTIVE_2027_MANIFEST.json "
            f"({len(manifest['artifact_checksums'])} artifacts, {len(manifest['code_checksums'])} code files) ===\n"
            f"  manifest_root_digest = {manifest['manifest_root_digest']}",
            flush=True,
        )
        return

    # Select runnable basins (every basin with real ERA5 + road graph on disk)
    cand_specs = [BASIN_SPEC_BY_ID[b] for b in args.basins] if args.basins else list(BASIN_SPECS)
    active_ids: list[str] = []
    skipped: list[str] = []
    for sp in cand_specs:
        era5_p = DATA_DIR / "era5" / f"{sp.basin_id}_era5_2016_2026.json"
        if not era5_p.exists():
            skipped.append(f"{sp.basin_id} (missing ERA5)")
            continue
        if sp.data_loader_kind == "overpass_kr" and not (DATA_DIR / "osm" / f"{sp.basin_id}_graph.json").exists():
            skipped.append(f"{sp.basin_id} (Overpass OSM graph unavailable)")
            continue
        active_ids.append(sp.basin_id)

    print(
        f"=== Building Prospective 2027 Suite ({len(active_ids)} real basins, {args.workers}w; skipped={len(skipped)}) ===",
        flush=True,
    )
    if skipped:
        print("  Skipped:", skipped, flush=True)

    t_all = time.perf_counter()
    outputs: dict[str, dict[str, Any]] = {}
    run_ids = list(active_ids)
    if args.refresh_basins:
        refresh_set = set(args.refresh_basins)
        run_ids = [b for b in active_ids if b in refresh_set]
        for bid in active_ids:
            if bid in refresh_set:
                continue
            fp = RESULTS_DIR / "basins" / f"{bid}_forecast_2027.json"
            if not fp.exists():
                run_ids.append(bid)
                continue
            bd = json.loads(fp.read_text(encoding="utf-8"))
            rb_d = bd["risk_breakdown"]
            rb = BasinRiskBreakdown(**rb_d)
            outputs[bid] = {
                "basin_id": bid,
                "risk_breakdown": rb,
                "forecast_summary": {k: v for k, v in bd.items() if k != "staged_leave_by_schedule"},
                "origin_rows": list(bd.get("staged_leave_by_schedule", [])),
                "bottleneck_rows": [
                    dict(bn, basin_id=bid, country=bd["country"], region=bd["region"])
                    for bn in bd.get("dynamic_mincut_bottlenecks", [])
                ],
                "cert_relpath": bd["coupled_pipeline_verification"]["exp16_mincut_certs_path"],
                "forecast_relpath": f"basins/{bid}_forecast_2027.json",
            }
        print(f"  Refreshing {len(run_ids)} basin(s): {run_ids} (reusing {len(outputs)} cached basin JSONs)", flush=True)

    with ProcessPoolExecutor(max_workers=max(1, int(args.workers))) as ex:
        futs = {ex.submit(_run_one_basin, bid): bid for bid in run_ids}
        for fut in as_completed(futs):
            bid = futs[fut]
            res = fut.result()
            outputs[bid] = res
            rb = res["risk_breakdown"]
            fs = res["forecast_summary"]
            cp = fs["coupled_pipeline_verification"]
            reg = fs["escape_margin_regimes"]
            f4 = fs["assisted_rescue_staging_plan"]["fleet_sensitivity"]["F_4"]
            top_b = fs["dynamic_mincut_bottlenecks"][0]["road_name"] if fs["dynamic_mincut_bottlenecks"] else "None"
            print(
                f"  [{bid:24s}] R2027={rb.risk_score_0_100:5.2f} | "
                f"R1={reg['regime_counts']['Regime_I']:3d} R2={reg['regime_counts']['Regime_II']:3d} R3={reg['regime_counts']['Regime_III']:2d} | "
                f"certs={cp['exp16_mincut_certs_verified_stdlib']:2d} | MILP_F4={f4['residents_transported']:4d} | "
                f"top_bneck={top_b[:26]} ({cp['wall_s']:.1f}s)",
                flush=True,
            )

    # Phase 1: Assign deterministic overall & within-country ranks and write ranking tables
    ranked = assign_basin_ranks([outputs[bid]["risk_breakdown"] for bid in active_ids])
    rank_lookup = {r.basin_id: (r.rank_overall, r.rank_within_country) for r in ranked}

    # Update rank fields inside each saved basin forecast JSON so every artifact is consistent
    for r in ranked:
        fp = RESULTS_DIR / "basins" / f"{r.basin_id}_forecast_2027.json"
        bd = json.loads(fp.read_text(encoding="utf-8"))
        bd["risk_breakdown"]["rank_overall"] = r.rank_overall
        bd["risk_breakdown"]["rank_within_country"] = r.rank_within_country
        atomic_write_json(fp, bd, indent=2)

    us_ranked = [asdict(r) for r in ranked if r.country == "US"]
    kr_ranked = [asdict(r) for r in ranked if r.country == "KR"]

    atomic_write_json(
        RESULTS_DIR / "us_2027_risk_rankings.json",
        {
            "protocol_version": PROTOCOL_VERSION,
            "generated_utc": _utc_now(),
            "country": "US",
            "n_basins": len(us_ranked),
            "rankings": us_ranked,
        },
        indent=2,
    )
    atomic_write_json(
        RESULTS_DIR / "kr_2027_risk_rankings.json",
        {
            "protocol_version": PROTOCOL_VERSION,
            "generated_utc": _utc_now(),
            "country": "KR",
            "n_basins": len(kr_ranked),
            "rankings": kr_ranked,
        },
        indent=2,
    )

    # Write flat CSVs for rankings, origins, and verified dynamic min-cut bottlenecks
    rank_csv = RESULTS_DIR / "all_2027_risk_rankings.csv"
    with rank_csv.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow([
            "rank_overall", "rank_within_country", "country", "region", "basin_id", "display_name",
            "risk_score_0_100", "p_severe_evac_2027",
            "pillar_dryness", "pillar_wind", "pillar_history", "pillar_terrain_fuel", "pillar_evac_exposure",
            "era5_soil_deficit_z", "era5_precip_deficit_z", "era5_vpd_p95_kpa",
            "era5_gust_p95_ms", "era5_gust_p99_ms", "era5_primary_sector",
            "usdm_dsci_latest", "dem_frac_slope_gt_20deg", "elderly_65_plus_share",
            "throat_clearing_hours_ratio", "is_real_demographics",
        ])
        for r in ranked:
            w.writerow([
                r.rank_overall, r.rank_within_country, r.country, r.region, r.basin_id, r.display_name,
                r.risk_score_0_100, r.p_severe_evac_2027,
                r.pillar_scores["dryness"], r.pillar_scores["wind"], r.pillar_scores["history"],
                r.pillar_scores["terrain_fuel"], r.pillar_scores["evac_exposure"],
                r.era5["soil_deficit_z"], r.era5["precip_deficit_z"], r.era5["vpd_fire_season_p95_kpa"],
                r.era5["gust_p95_ms"], r.era5["gust_p99_ms"], r.era5["primary_wind_sector"],
                r.usdm_dsci_latest if r.usdm_dsci_latest is not None else "",
                r.terrain_fuel["frac_slope_gt_20deg"], r.demographic_exposure["elderly_65_plus_share"],
                r.demographic_exposure["throat_clearing_hours_ratio"], r.demographic_exposure["is_real_data"],
            ])

    all_origin_rows: list[dict[str, Any]] = []
    all_bneck_rows: list[dict[str, Any]] = []
    suite_basins_summary: list[dict[str, Any]] = []
    for r in ranked:
        o_rec = outputs[r.basin_id]
        all_origin_rows.extend(o_rec["origin_rows"])
        all_bneck_rows.extend(o_rec["bottleneck_rows"])
        fs = o_rec["forecast_summary"]
        fs["risk_breakdown"]["rank_overall"] = r.rank_overall
        fs["risk_breakdown"]["rank_within_country"] = r.rank_within_country
        suite_basins_summary.append(fs)

    orig_csv = RESULTS_DIR / "all_2027_origin_leave_by_schedules.csv"
    if all_origin_rows:
        fields_o = [k for k in all_origin_rows[0].keys() if k != "human_review_reasons"] + ["human_review_reasons"]
        with orig_csv.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields_o)
            w.writeheader()
            for row in all_origin_rows:
                rr = dict(row)
                rr["human_review_reasons"] = ";".join(row.get("human_review_reasons", []))
                w.writerow(rr)

    bneck_csv = RESULTS_DIR / "all_2027_mincut_bottlenecks.csv"
    if all_bneck_rows:
        fields_b = [
            "country", "region", "basin_id", "rank", "road_name", "road_class",
            "lat", "lon", "edge_capacity_vps", "edge_capacity_vph",
            "cut_capacity_veh", "cut_share", "n_cut_arcs", "t_min_s", "t_max_s",
            "osm_way_ids", "graph_edge_ids", "contracted_edge_ids", "certificate_verified", "certificate_sha256",
        ]
        with bneck_csv.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields_b)
            w.writeheader()
            for row in all_bneck_rows:
                rr = dict(row)
                rr["osm_way_ids"] = ";".join(str(x) for x in row.get("osm_way_ids", []))
                rr["graph_edge_ids"] = ";".join(str(x) for x in row.get("graph_edge_ids", []))
                rr["contracted_edge_ids"] = ";".join(str(x) for x in row.get("contracted_edge_ids", []))
                w.writerow(rr)

    total_certs = sum(
        b["coupled_pipeline_verification"]["exp16_mincut_certs_verified_stdlib"]
        for b in suite_basins_summary
    )
    suite_summary = {
        "protocol_version": PROTOCOL_VERSION,
        "generated_utc": _utc_now(),
        "total_wall_s": round(time.perf_counter() - t_all, 2),
        "n_basins_total": len(ranked),
        "n_basins_us": len(us_ranked),
        "n_basins_kr": len(kr_ranked),
        "total_feasible_origins": len(all_origin_rows),
        "total_stdlib_verified_mincut_certs": total_certs,
        "all_gate_g1_passed": all(b["coupled_pipeline_verification"]["gate_g1_all_passed"] for b in suite_basins_summary),
        "basins": suite_basins_summary,
    }
    atomic_write_json(RESULTS_DIR / "prospective_2027_suite_summary.json", suite_summary, indent=2)

    # Generate 300 DPI summary figures before locking manifest
    from scripts.plot_prospective_2027_figures import generate_all_figures

    fig_relpaths = generate_all_figures(RESULTS_DIR)

    # Phase 3: Build immutable SHA-256 PROSPECTIVE_2027_MANIFEST.json
    manifest = _lock_and_verify_manifest(active_ids, fig_relpaths)

    print(
        f"=== Prospective 2027 Suite LOCKED & VERIFIED ({len(ranked)} basins: {len(us_ranked)} US + {len(kr_ranked)} KR, "
        f"{len(all_origin_rows)} origins, {total_certs} stdlib min-cut certs) ===\n"
        f"  manifest_root_digest = {manifest['manifest_root_digest']}\n"
        f"  total_wall_s = {suite_summary['total_wall_s']}s",
        flush=True,
    )


if __name__ == "__main__":
    main()
