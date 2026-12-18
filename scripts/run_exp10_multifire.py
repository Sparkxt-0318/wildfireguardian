#!/usr/bin/env python3
"""Experiment 10 Phase 2 — Multi-Biome 6-Fire Expansion & Uiseong 43,826-Edge Scaling.

Runs the frozen 3-layer decoupled architecture (`src/hazard_interface.py` and
`src/dynamic_router.py`, zero per-fire Layer 3 hyperparameter retuning) across all
4 routing strategies (S1, S2, S3, S4) on the 5 remaining CA & KR Exp 9 fires:
  1. Palisades 2025 (CA, 15,052 nodes / 34,433 edges, ACS 2020-2024, vh = 4 m)
  2. Eaton 2025 (CA, 15,378 nodes / 35,395 edges, ACS 2020-2024, M03 [L1*+L2*], vh = 4 m)
  3. Uiseong-Andong & Yeongdeok 2025 (KR, 23,158 nodes / 43,826 edges, real HRSL+MOIS,
     exact KMA ASOS, GK-2A 2-min M03 [L1*+L2*] — primary Gate G2 1-core scaling target)
  4. Uljin-Samcheok 2022 (KR, 2,454 nodes / 3,655 edges, published summary `is_real_data=false`)
  5. Gangneung 2023 (KR, 1,591 nodes / 3,033 edges, published summary `is_real_data=false`)

Loads Camp Fire 2018 directly from Phase 1's committed `results_exp10/camp_fire_2018/summary.json`
(unmodified) and writes:
  - Per-fire summaries: `results_exp10/<fire_slug>/summary.json`
  - Unified 6-fire summary: `results_exp10/all_fires_summary.json`

All traffic, routing, passability, queue, entrapment-exposure, and assisted-rescue
figures are strictly model outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import os

# Enforce strict 1-core execution BEFORE importing NumPy/SciPy for Gate (G2) honesty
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
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_pass4_v2 import (  # noqa: E402
    KOREA_ROADNAMES_PATH,
    KOREA_ROOT,
    KST,
    TO_LL5179,
    KoreaTerrainDEM,
    load_korea_dataset,
)
from scripts.run_exp6_pass4_v3 import KoreaKMAWindV3  # noqa: E402
from scripts.run_exp9_stage2_ca import (  # noqa: E402
    DEM_ROOT,
    FIRE_SPECS as CA_FIRE_SPECS,
    TO_LL11,
    TO_UTM11,
    WFGRL_ROOT,
    ERA5WindLookup,
    parse_utc,
)
from scripts.run_exp9_stage3a_uiseong import build_ref_corridor  # noqa: E402
from scripts.run_exp9_stage3bc_korea import (  # noqa: E402
    SPECS as KR_EXP9_SPECS,
    TO_5179,
    ERA5WindKST,
    build_graph_from_overpass_elements,
    load_firms_viirs_csv,
    parse_kst,
)
from src.ctm_traffic import CTM_DT_S, TD_KNOT_STEP_S  # noqa: E402
from src.data_loader import (  # noqa: E402
    DWELL_SHELTER_S,
    RealSnapshot,
    ShelterMeta,
    VillageMeta,
    load_uiseong_andong_snapshot,
)
from src.dynamic_router import (  # noqa: E402
    DynamicEvacuationRouter,
    RouterConfig,
    StrategySimulationResult,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
)
from src.exp9_common import (  # noqa: E402
    DATA_EXP9,
    build_dynamic_graph_from_json,
    dem_elev_slope_ll,
    evaluate_corridor_td_travel,
    load_dem_npz,
    load_graph_json_any,
    nearest_node_xy,
    save_json,
    shortest_free_path,
    utc_now_iso,
)
from src.fleet import FleetConfig  # noqa: E402
from src.hazard_interface import (  # noqa: E402
    EXP8_CALIBRATED_SPOTTING_CFG,
    HistoricalOracleAdapter,
    PASS4G4SpottingAdapter,
    count_monotonicity_violations,
)
from src.model import RoundTripTask  # noqa: E402
from src.satellite_uncertainty import GEO_R_PIX_M  # noqa: E402

UTC = timezone.utc
RESULTS_EXP10 = ROOT / "results_exp10"

# Read-only cache search roots from earlier completed experiments
SAT_CACHE_ROOTS = (
    ROOT / "results_sat_ablation" / "sat_cache",
    Path("/Users/jp/.gemini/antigravity/brain/25191d7c-353b-4786-bf30-5d5cf958a008/scratch/wt-sat-ablation/results_sat_ablation/sat_cache"),
)
EXP9_RAW_ROOTS = (
    DATA_EXP9 / "raw",
    Path("/Users/jp/.gemini/antigravity/brain/f751f125-171e-48b0-a119-61fcc28d90bf/scratch/wt-exp9-real-data/data_exp9/raw"),
)

UISEONG_FIRE_BBOX = [128.50, 36.26, 129.48, 36.66]
EATON_FIRE_BBOX = [-118.20, 34.13, -118.00, 34.26]

MODEL_OUTPUT_DISCLAIMER = (
    "All traffic, routing, passability, queue, entrapment-exposure, and assisted-rescue "
    "metrics reported here are strictly model outputs on reconstructed fire timing in "
    "simulated scenarios. They are not claims about real-world outcomes for real people."
)

# Frozen Exp 9 scenario inputs (demographic mobilization wave & physical fuel class; ZERO router tuning)
EXP9_SCENARIO_INPUTS: dict[str, dict[str, Any]] = {
    "palisades_2025": {
        "region": "CA",
        "biome": "Coastal chaparral / Santa Ana WUI",
        "t_mob_s": 5400,
        "occupancy": 2.6,
        "vh_default_m": 4.0,
        "fuel_class": "chaparral_shrub",
    },
    "eaton_2025": {
        "region": "CA",
        "biome": "Foothill urban-wildland / Santa Ana WUI",
        "t_mob_s": 5400,
        "occupancy": 2.6,
        "vh_default_m": 4.0,
        "fuel_class": "chaparral_shrub",
    },
    "uiseong_yeongdeok_2025": {
        "region": "KR",
        "biome": "Temperate mountain Pinus densiflora",
        "t_mob_s": 5400,
        "occupancy": 2.6,
        "vh_default_m": 15.0,
        "fuel_class": "korean_pinus_densiflora",
    },
    "uljin_samcheok_2022": {
        "region": "KR",
        "biome": "Coastal mountain Pinus densiflora",
        "t_mob_s": 3600,
        "occupancy": 1.8,
        "vh_default_m": 15.0,
        "fuel_class": "korean_pinus_densiflora",
    },
    "gangneung_2023": {
        "region": "KR",
        "biome": "Coastal pine / wind-driven urban interface",
        "t_mob_s": 5400,
        "occupancy": 2.2,
        "vh_default_m": 15.0,
        "fuel_class": "korean_pinus_densiflora",
    },
}

PHASE2_FIRES = (
    "palisades_2025",
    "eaton_2025",
    "uiseong_yeongdeok_2025",
    "uljin_samcheok_2022",
    "gangneung_2023",
)
ALL_SIX_FIRES = ("camp_fire_2018",) + PHASE2_FIRES


def make_frozen_router_config(*, t_mob_s: int, occupancy: float) -> RouterConfig:
    """Return the exact frozen Phase 1 RouterConfig (zero Layer 3 hyperparameter retuning)."""
    return RouterConfig(
        update_interval_s=300,
        dt_s=CTM_DT_S,
        knot_step_s=TD_KNOT_STEP_S,
        mobilization_horizon_s=int(t_mob_s),
        occupancy=float(occupancy),
        eps_prob=1.0e-6,
        alpha_disp=2.5,
        gamma_disp=2.0,
        lambda_risk_s=450.0,
        lambda_avoid_s=180.0,
        lambda_eta_s=300.0,
        eta_lookahead_s=1800.0,
        beta_corr=2.0,
        n_dispersion_batches=6,
        min_dwell_s=600,
        switch_threshold_frac=0.15,
        block_threshold=0.50,
        avoid_threshold=0.70,
        gate_prob_threshold=0.90,
        max_corridors=12,
        evac_clearance_horizon_s=7200,
    )


def _load_sat_layers():
    path = ROOT / "results_sat_ablation" / "scripts" / "sat_layers.py"
    spec = importlib.util.spec_from_file_location("exp10_p2_sat_layers", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _find_sat_cache_dir(fire_key: str) -> Path | None:
    for root in SAT_CACHE_ROOTS:
        d = root / fire_key
        if d.exists():
            return d
    return None


def _find_exp9_raw_file(filename: str) -> Path:
    for root in EXP9_RAW_ROOTS:
        p = root / filename
        if p.exists() and p.stat().st_size > 1000:
            return p
    raise FileNotFoundError(f"Cached Exp 9 raw file {filename!r} not found in {EXP9_RAW_ROOTS}")


# ---------------------------------------------------------------------------
# Fire Bundle Loaders (Strict Read-Only Reuse of Exp 9 & Sat-Ablation Caches)
# ---------------------------------------------------------------------------

def load_la_fire_bundle(fire_id: str) -> dict[str, Any]:
    """Load Palisades 2025 or Eaton 2025 graph, ACS 2020-2024 overlay, DEM, wind & satellite feed."""
    spec = CA_FIRE_SPECS[fire_id]
    sc = EXP9_SCENARIO_INPUTS[fire_id]
    fire_dir = WFGRL_ROOT / "fires" / fire_id
    graph_gz = WFGRL_ROOT / "scratch" / fire_id / "graph.json.gz"
    data_dir = DATA_EXP9 / fire_id

    raw_g = load_graph_json_any(graph_gz)
    demo = json.loads((data_dir / f"{fire_id}_demographics_mapped.json").read_text(encoding="utf-8"))
    mapping = demo["mapping_acs"]
    totals = mapping["totals"]
    po = mapping["per_origin"]

    comm_coords: dict[str, tuple[float, float, str]] = {}
    with open(fire_dir / "inputs/communities.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            comm_coords[r["comm_id"]] = (float(r["lon"]), float(r["lat"]), r.get("place", ""))

    raw_entries: list[dict[str, Any]] = []
    with open(fire_dir / "out/communities_entry.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cid = r["comm_id"]
            if cid not in comm_coords:
                continue
            lon, lat, place = comm_coords[cid]
            node_idx = int(r["node"])
            if 0 <= node_idx < len(raw_g["nodes"]):
                raw_entries.append({
                    "id": cid, "lon": lon, "lat": lat, "place": place,
                    "status": r["status"], "block_pop_2020": float(r["pop"]), "node_idx": node_idx,
                })

    t0_dt = parse_utc(spec["t0_utc"])
    sim_dt = parse_utc(spec["sim_start_utc"])
    offset_s = (sim_dt - t0_dt).total_seconds()
    H = int(spec["horizon_s"])
    cell_close_s: dict[int, int] = {}
    cb_rows: list[dict[str, Any]] = []
    with open(fire_dir / "out/cell_bounds.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cb_rows.append(r)
            cid = int(r["cell"])
            if r["E_s"]:
                sec = math.ceil(float(r["E_s"]) - offset_s)
                if sec <= H:
                    cell_close_s[cid] = max(0, sec)

    node_acs_pop: dict[int, float] = defaultdict(float)
    node_acs_r65: dict[int, float] = defaultdict(float)
    node_acs_dis: dict[int, float] = defaultdict(float)
    node_acs_zv: dict[int, float] = defaultdict(float)
    node_acs_dem: dict[int, int] = defaultdict(int)
    node_rep: dict[int, dict[str, Any]] = {}
    for e in raw_entries:
        nid = e["node_idx"]
        row = po.get(e["id"])
        if row is not None:
            node_acs_pop[nid] += float(row["pop_total"])
            node_acs_r65[nid] += float(row["elderly_65_plus"])
            node_acs_dis[nid] += float(row["disability_pop"])
            node_acs_zv[nid] += float(row["zero_vehicle_households"])
            node_acs_dem[nid] += int(row["demand_residents"])
        if nid not in node_rep:
            node_rep[nid] = e

    origin_nodes = sorted(node_rep.keys())
    _, _, node_xy, node_cell = build_dynamic_graph_from_json(raw_g, H=H, cell_close_s=cell_close_s)
    shelter_nodes: list[int] = []
    shelter_meta: dict[int, ShelterMeta] = {}
    for sname, slon, slat in spec["shelter_anchors_ll"]:
        sx, sy = TO_UTM11.transform(slon, slat)
        sn = nearest_node_xy(node_xy, (sx, sy))
        if sn in shelter_meta:
            continue
        bs = cell_close_s.get(node_cell[sn])
        shelter_nodes.append(sn)
        shelter_meta[sn] = ShelterMeta(
            node=sn, shelter_id=f"sh_{len(shelter_meta)}", name=sname, capacity=500,
            lonlat=TO_LL11.transform(*node_xy[sn]), xy=node_xy[sn], fire_arrival_s=bs,
        )
    safe_shelters = [
        sn for sn in shelter_nodes
        if shelter_meta[sn].fire_arrival_s is None or shelter_meta[sn].fire_arrival_s > DWELL_SHELTER_S
    ]
    g, _, node_xy, node_cell = build_dynamic_graph_from_json(
        raw_g, H=H, cell_close_s=cell_close_s, origin_nodes=origin_nodes, shelter_nodes=safe_shelters
    )

    village_meta: dict[int, VillageMeta] = {}
    vuln_by_node: dict[int, dict[str, float]] = {}
    vpop: dict[int, float] = {}
    for nid in origin_nodes:
        rep = node_rep[nid]
        bv = cell_close_s.get(node_cell[nid])
        xy = node_xy[nid]
        ll = TO_LL11.transform(*xy)
        r_pop = float(node_acs_pop[nid])
        r_r65 = float(node_acs_r65[nid])
        r_dem = max(2, min(60, int(node_acs_dem[nid]))) if r_pop > 0 else 0
        village_meta[nid] = VillageMeta(
            node=nid, place_id=f"n_{nid}", name=f"{rep['place']} [{nid}]", area=rep["place"],
            demand_residents=r_dem, pop_total=round(r_pop, 4), residents65=round(r_r65, 4),
            vulnerable=False, lonlat=(float(ll[0]), float(ll[1])), xy=xy, fire_arrival_s=bv,
        )
        vpop[nid] = r_pop
        vuln_by_node[nid] = {
            "elderly_65_plus": r_r65,
            "disability_pop": float(node_acs_dis[nid]),
            "zero_vehicle_households": float(node_acs_zv[nid]),
        }

    staging = safe_shelters[:2] if len(safe_shelters) >= 2 else safe_shelters
    task = RoundTripTask(depot=staging[0], villages=origin_nodes, tau_load=600, depot_ready_t=0, shelters=safe_shelters)
    snap = RealSnapshot(
        event=fire_id, snapshot_id=f"{fire_id}_t0", issue_label=spec["sim_start_utc"],
        data_source="osm_wfgrl_cell_bounds", graph=g, task=task,
        staging_depots=staging, staging_names={s: shelter_meta[s].name for s in staging},
        village_meta=village_meta, shelter_meta=shelter_meta,
        fire_head_xy=TO_UTM11.transform(*spec["center_ll"]),
        human_review_required=True,
        human_review_reason="Extreme Santa Ana wind-driven WUI run; reconstructed timing.",
    )

    corridor_paths: dict[str, list[int]] = {}
    for cname, (lon1, lat1), (lon2, lat2), prefs, _ in spec["corridor_anchors_ll"]:
        s_n = nearest_node_xy(node_xy, TO_UTM11.transform(lon1, lat1))
        d_n = nearest_node_xy(node_xy, TO_UTM11.transform(lon2, lat2))
        edges, _, _ = shortest_free_path(g, s_n, d_n, preferred_name_substrs=prefs, off_name_penalty=2.5)
        corridor_paths[cname] = edges

    # Real ERA5 wind + Copernicus DEM + causal satellite/fire detections
    era5_json = json.loads((data_dir / "era5_hourly.json").read_text(encoding="utf-8"))
    wind = ERA5WindLookup(era5_json)
    dem_tuple = load_dem_npz(DEM_ROOT / spec["dem_file"])

    def _dem_xy(x: float, y: float) -> tuple[float | None, float]:
        lo, la = TO_LL11.transform(x, y)
        return dem_elev_slope_ll(dem_tuple, lo, la)

    sim_epoch = sim_dt.timestamp()
    t0_epoch = t0_dt.timestamp()
    f_xy: list[tuple[float, float]] = []
    f_t_rel: list[float] = []
    f_rad: list[float] = []
    f_el: list[float] = []
    n_viirs = 0
    n_cb = 0
    n_pts = 0
    n_fdcc = 0
    n_l1_fdcm2 = 0

    with open(fire_dir / "inputs/detections.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            dt_u = parse_utc(r["acq_utc"]).timestamp()
            if sim_epoch - 6 * 3600 <= dt_u <= sim_epoch + H + 3600:
                lo, la = float(r["lon"]), float(r["lat"])
                x, y = TO_UTM11.transform(lo, la)
                el, _ = dem_elev_slope_ll(dem_tuple, lo, la)
                f_xy.append((x, y))
                f_t_rel.append(dt_u - sim_epoch)
                f_rad.append(187.5)
                f_el.append(el if el is not None else float("nan"))
                n_viirs += 1

    for r in cb_rows:
        if r["U_s"]:
            t_u = t0_epoch + float(r["U_s"])
            if sim_epoch - 6 * 3600 <= t_u <= sim_epoch + H + 3600:
                cx, cy = float(r["cx"]), float(r["cy"])
                lo, la = TO_LL11.transform(cx, cy)
                el, _ = dem_elev_slope_ll(dem_tuple, lo, la)
                f_xy.append((cx, cy))
                f_t_rel.append(t_u - sim_epoch)
                f_rad.append(187.5)
                f_el.append(el if el is not None else float("nan"))
                n_cb += 1

    pts_csv = fire_dir / "inputs/points.csv"
    if pts_csv.exists():
        with open(pts_csv, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                ts_s = r.get("t_utc") or r.get("time_utc") or r.get("acq_utc")
                if not ts_s:
                    continue
                try:
                    t_u = parse_utc(ts_s).timestamp()
                    lo, la = float(r["lon"]), float(r["lat"])
                except Exception:
                    continue
                if sim_epoch - 6 * 3600 <= t_u <= sim_epoch + H + 3600:
                    x, y = TO_UTM11.transform(lo, la)
                    el, _ = dem_elev_slope_ll(dem_tuple, lo, la)
                    f_xy.append((x, y))
                    f_t_rel.append(t_u - sim_epoch)
                    f_rad.append(187.5)
                    f_el.append(el if el is not None else float("nan"))
                    n_pts += 1

    sat = _load_sat_layers()
    l2_layer = None
    l2_loaded = False
    sat_stack_tier = "viirs_perimeter_causal"
    sat_dir = _find_sat_cache_dir(fire_id)
    if sat_dir is not None and fire_id == "eaton_2025":
        w, s_b, e_b, n_b = EATON_FIRE_BBOX
        for npz_name, is_l1 in (("base_goes18_fdcc.npz", False), ("l1_goes18_fdcm2_1min.npz", True)):
            p_npz = sat_dir / npz_name
            if not p_npz.exists():
                continue
            with np.load(p_npz) as d:
                lo_a = np.asarray(d["lon"], dtype=float)
                la_a = np.asarray(d["lat"], dtype=float)
                tu_a = np.asarray(d["t_end_utc_s"], dtype=float)
                mk_a = np.asarray(d["mask"], dtype=np.int32)
            keep = (
                (lo_a >= w) & (lo_a <= e_b) & (la_a >= s_b) & (la_a <= n_b)
                & (tu_a >= sim_epoch - 6 * 3600) & (tu_a <= sim_epoch + H + 3600)
                & np.isin(mk_a, list(sat.KEEP_STD | sat.KEEP_LOW))
            )
            if np.any(keep):
                xs_g, ys_g = TO_UTM11.transform(lo_a[keep], la_a[keep])
                for xi, yi, loi, lai, tui in zip(
                    np.asarray(xs_g).tolist(),
                    np.asarray(ys_g).tolist(),
                    lo_a[keep].tolist(),
                    la_a[keep].tolist(),
                    tu_a[keep].tolist(),
                ):
                    el, _ = dem_elev_slope_ll(dem_tuple, loi, lai)
                    f_xy.append((float(xi), float(yi)))
                    f_t_rel.append(float(tui - sim_epoch))
                    f_rad.append(float(GEO_R_PIX_M))
                    f_el.append(el if el is not None else float("nan"))
                    if is_l1:
                        n_l1_fdcm2 += 1
                    else:
                        n_fdcc += 1
        if (sat_dir / "l2_era5_hourly.npz").exists():
            l2_layer = sat.L2MoistureLayer(sat_dir)
            l2_loaded = True
        sat_stack_tier = f"{sat.mask_to_code(sat.DEFAULT_PRODUCTION_SAT_MASK)} [L1*+L2*]"

    fire_xy_arr = np.asarray(f_xy, dtype=float) if f_xy else np.zeros((0, 2), dtype=float)
    fire_t_arr = np.asarray(f_t_rel, dtype=float)
    fire_rad_arr = np.asarray(f_rad, dtype=float)
    fire_el_arr = np.asarray(f_el, dtype=float)

    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g, source_label=f"wfgrl_cell_bounds_{fire_id}", use_burnout=True
    )
    pass4_adapter = PASS4G4SpottingAdapter(
        fire_xy=fire_xy_arr,
        fire_t_s=fire_t_arr,
        fire_radius_m=fire_rad_arr,
        fire_elev_m=fire_el_arr,
        wind_fn=lambda t_s: wind.at(sim_epoch + t_s, use_gust=True),
        dem=_dem_xy,
        l2_layer=l2_layer,
        xy_to_lonlat=lambda x, y: TO_LL11.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": float(sc["vh_default_m"])},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class=str(sc["fuel_class"]),
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(H),
    )

    return {
        "fire_id": fire_id,
        "display_name": spec["display_name"],
        "region": sc["region"],
        "biome": sc["biome"],
        "snapshot_label": f"{spec['sim_start_utc']} (H = {H // 3600} h, vh = {sc['vh_default_m']} m)",
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "corridor_paths": corridor_paths,
        "oracle_adapter": oracle_adapter,
        "pass4_adapter": pass4_adapter,
        "pass4_adapter_key": "pass4_g4_spotting_m03" if l2_loaded else "pass4_g4_spotting_viirs",
        "sat_stack_tier": sat_stack_tier,
        "t_mob_s": int(sc["t_mob_s"]),
        "occupancy": float(sc["occupancy"]),
        "vh_default_m": float(sc["vh_default_m"]),
        "demographics_overlay": {
            "is_real_data": True,
            "source": "US Census Bureau ACS 5-Year 2020-2024 + 2020 Decennial (Exp 9 cached overlay)",
            "file": f"data_exp9/{fire_id}/{fire_id}_demographics_mapped.json",
            "n_origins": len(origin_nodes),
            "n_shelters": len(safe_shelters),
            "pop_total": round(float(totals["pop_total"]), 2),
            "elderly_65_plus": round(float(totals["elderly_65_plus"]), 2),
            "disability_pop": round(float(totals["disability_pop"]), 2),
            "zero_vehicle_households": round(float(totals["zero_vehicle_households"]), 2),
            "occupied_households": round(float(totals["occupied_households"]), 2),
            "assisted_pickup_demand_residents": int(sum(vm.demand_residents for vm in village_meta.values())),
        },
        "fire_inputs_provenance": {
            "sat_stack_tier": sat_stack_tier,
            "n_viirs_375m": n_viirs,
            "n_cell_bounds_U_s": n_cb,
            "n_agency_points": n_pts,
            "n_goes18_fdcc": n_fdcc,
            "n_l1_goes18_fdcm2_1min": n_l1_fdcm2,
            "n_total_raw_detections": int(len(fire_t_arr)),
            "l1_loaded": bool(n_l1_fdcm2 > 0),
            "l2_loaded": bool(l2_loaded),
            "vh_default_m": float(sc["vh_default_m"]),
            "wind_source": f"data_exp9/{fire_id}/era5_hourly.json (ERA5 gusts)",
            "dem_source": str(DEM_ROOT / spec["dem_file"]),
        },
        "limitations": [
            "All CTM traffic, queue, entrapment-exposure, passability, and rescue numbers are strictly model outputs on reconstructed fire timing in simulated scenarios.",
            "ERA5 hourly reanalysis gusts and single-wave logistic departure mobilization simplify delayed alert waves (e.g., Eaton west-of-Lake +719 min).",
            *(
                ["Palisades 2025 uses cached causal VIIRS + perimeter detections (no precomputed M03 L1*/L2* .npz in sat_cache)."]
                if not l2_loaded
                else []
            ),
        ],
    }


def load_uiseong_fire_bundle() -> dict[str, Any]:
    """Load Uiseong-Andong 2025 (23,158 nodes / 43,826 edges), real HRSL+MOIS, KMA ASOS, & GK-2A M03."""
    sc = EXP9_SCENARIO_INPUTS["uiseong_yeongdeok_2025"]
    snap = load_uiseong_andong_snapshot("2025-03-25T05:00:00Z", source="choi_raster", H=8 * 3600, tau_load=600)
    g = snap.graph
    vpop = {nid: float(vm.pop_total) for nid, vm in snap.village_meta.items()}
    vuln_by_node = {
        nid: {
            "elderly_65_plus": float(vm.residents65),
            "disability_pop": 0.0,
            "zero_vehicle_households": 0.0,
        }
        for nid, vm in snap.village_meta.items()
    }

    rn = json.loads(KOREA_ROADNAMES_PATH.read_text(encoding="utf-8"))
    corridor_paths: dict[str, list[int]] = {}
    for cname, ref, axis, rev in (
        ("SeosanYeongdeok_Exp30_EB", "30", "x", False),
        ("SeosanYeongdeok_Exp30_WB", "30", "x", True),
        ("Jungang_Exp55_NB", "55", "y", False),
        ("Jungang_Exp55_SB", "55", "y", True),
        ("Route5_NB", "5", "y", False),
        ("Route34_EB", "34", "x", False),
    ):
        edges, _, _ = build_ref_corridor(snap, rn, ref, axis, reverse_dir=rev)
        corridor_paths[cname] = edges

    # Real Choi 375 m arrival oracle
    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g, source_label="choi_375m_toa_uiseong_2025_1400kst", use_burnout=True
    )

    # Real M03 [L1*+L2*] satellite stream: VIIRS/AHI/MODIS discs + GK-2A AMI 2-min + L2* moisture
    korea = load_korea_dataset()
    kma = KoreaKMAWindV3()
    dem = KoreaTerrainDEM()
    sat = _load_sat_layers()

    sim_epoch = datetime(2025, 3, 25, 5, 0, tzinfo=UTC).timestamp()  # 14:00 KST
    H = int(g.H)
    t_min_u = sim_epoch - 6.0 * 3600.0
    t_max_u = sim_epoch + float(H) + 3600.0

    # Base discs from fire_discs.json
    d_xy = np.asarray(korea["disc_xy"], dtype=float)
    d_t = np.asarray(korea["disc_t_s"], dtype=float)
    d_rad = np.asarray(korea["disc_rad"], dtype=float)
    d_el = np.asarray(korea["disc_elev"], dtype=float)
    keep_base = (d_t >= t_min_u) & (d_t <= t_max_u)

    xs: list[float] = d_xy[keep_base, 0].tolist()
    ys: list[float] = d_xy[keep_base, 1].tolist()
    ts_rel: list[float] = (d_t[keep_base] - sim_epoch).tolist()
    rads: list[float] = d_rad[keep_base].tolist()
    elevs: list[float] = d_el[keep_base].tolist()
    n_base = int(np.sum(keep_base))

    # L1* GK-2A AMI 2-min raw MIR-TIR detections + L2* MODIS NDII & ERA5-Land moisture
    sat_dir = _find_sat_cache_dir("uiseong_2025")
    n_l1_gk2a = 0
    l2_layer = None
    l2_loaded = False
    if sat_dir is not None:
        p_gk2a = sat_dir / "l1_gk2a_la_2min.npz"
        if p_gk2a.exists():
            alo, ala, atu, _ = sat.detect_l1_mir_tir_anomalies(
                p_gk2a, tz_offset_hours=+9.0, inner_bbox=UISEONG_FIRE_BBOX
            )
            if len(atu) > 0:
                ax, ay = TO_5179.transform(alo, ala)
                for xi, yi, loi, lai, tui in zip(
                    np.asarray(ax).tolist(),
                    np.asarray(ay).tolist(),
                    np.asarray(alo).tolist(),
                    np.asarray(ala).tolist(),
                    np.asarray(atu).tolist(),
                ):
                    if t_min_u <= tui <= t_max_u:
                        el, _ = dem.elev_and_slope_pct(loi, lai)
                        xs.append(float(xi))
                        ys.append(float(yi))
                        ts_rel.append(float(tui - sim_epoch))
                        rads.append(float(GEO_R_PIX_M))
                        elevs.append(el if el is not None else float("nan"))
                        n_l1_gk2a += 1
        if (sat_dir / "l2_era5_hourly.npz").exists():
            l2_layer = sat.L2MoistureLayer(sat_dir)
            l2_loaded = True

    fire_xy_arr = np.column_stack([xs, ys]).astype(float) if xs else np.zeros((0, 2), dtype=float)
    fire_t_arr = np.asarray(ts_rel, dtype=float)
    fire_rad_arr = np.asarray(rads, dtype=float)
    fire_el_arr = np.asarray(elevs, dtype=float)

    def _dem_5179(x: float, y: float) -> tuple[float | None, float]:
        lo, la = TO_LL5179.transform(x, y)
        return dem.elev_and_slope_pct(lo, la)

    ref_xy = snap.fire_head_xy
    def _wind_fn(t_s: float) -> tuple[float, float]:
        ws, wd, _ = kma.at(sim_epoch + float(t_s), ref_xy, mode="gust")
        return float(ws), float(wd)

    sat_stack_tier = (
        f"{sat.mask_to_code(sat.DEFAULT_PRODUCTION_SAT_MASK)} [L1*+L2*]"
        if (n_l1_gk2a > 0 and l2_loaded)
        else "viirs_ahi_modis_causal"
    )
    pass4_adapter = PASS4G4SpottingAdapter(
        fire_xy=fire_xy_arr,
        fire_t_s=fire_t_arr,
        fire_radius_m=fire_rad_arr,
        fire_elev_m=fire_el_arr,
        wind_fn=_wind_fn,
        dem=_dem_5179,
        l2_layer=l2_layer,
        xy_to_lonlat=lambda x, y: TO_LL5179.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": float(sc["vh_default_m"])},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class=str(sc["fuel_class"]),
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(H),
    )

    return {
        "fire_id": "uiseong_yeongdeok_2025",
        "display_name": "Uiseong-Andong & Yeongdeok 2025 (North Gyeongsang, KR)",
        "region": sc["region"],
        "biome": sc["biome"],
        "snapshot_label": "2025-03-25 14:00 KST (Choi 375 m raster, H = 8 h, vh = 15.0 m)",
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "corridor_paths": corridor_paths,
        "oracle_adapter": oracle_adapter,
        "pass4_adapter": pass4_adapter,
        "pass4_adapter_key": "pass4_g4_spotting_m03",
        "sat_stack_tier": sat_stack_tier,
        "t_mob_s": int(sc["t_mob_s"]),
        "occupancy": float(sc["occupancy"]),
        "vh_default_m": float(sc["vh_default_m"]),
        "demographics_overlay": {
            "is_real_data": True,
            "source": "HRSL Voronoi 2 km + MOIS 65+ elderly counts (wildfireguardian-forecast, read-only)",
            "file": "wildfireguardian-forecast/research/kcf-defend/population.csv",
            "n_origins": len(snap.village_meta),
            "n_shelters": len(snap.task.shelters),
            "pop_total": round(float(sum(vpop.values())), 2),
            "elderly_65_plus": round(float(sum(vm.residents65 for vm in snap.village_meta.values())), 2),
            "disability_pop": None,
            "zero_vehicle_households": None,
            "occupied_households": None,
            "assisted_pickup_demand_residents": int(sum(vm.demand_residents for vm in snap.village_meta.values())),
        },
        "fire_inputs_provenance": {
            "sat_stack_tier": sat_stack_tier,
            "n_base_discs_viirs_ahi_modis": n_base,
            "n_l1_gk2a_2min": n_l1_gk2a,
            "n_total_raw_detections": int(len(fire_t_arr)),
            "l1_loaded": bool(n_l1_gk2a > 0),
            "l2_loaded": bool(l2_loaded),
            "vh_default_m": float(sc["vh_default_m"]),
            "wind_source": "KMA ASOS exact stations 136/276/277/278 (gusts)",
            "dem_source": "KoreaTerrainDEM (read-only)",
        },
        "limitations": [
            "All CTM traffic, queue, entrapment-exposure, passability, and rescue numbers are strictly model outputs on reconstructed fire timing in simulated scenarios.",
            "Uiseong-Andong 2025 uses real HRSL + MOIS 65+ population (`47,423` pop, `10,388` 65+); disability and zero-vehicle household counts are unavailable locally.",
            "GK-2A AMI 2-min `L1*` active-fire detections are deduplicated per pixel via `causal_slice_dedup` to prevent 64.3x temporal accumulation overhead.",
        ],
    }


def load_korea_exp9_fire_bundle(fire_id: str) -> dict[str, Any]:
    """Load Uljin-Samcheok 2022 or Gangneung 2023 OSM graph, published-summary pop, VIIRS & ERA5."""
    spec = KR_EXP9_SPECS[fire_id]
    sc = EXP9_SCENARIO_INPUTS[fire_id]
    data_dir = DATA_EXP9 / fire_id

    osm_cache = _find_exp9_raw_file(spec["osm_raw"])
    osm_payload = json.loads(osm_cache.read_text(encoding="utf-8"))
    raw_g, _ = build_graph_from_overpass_elements(osm_payload.get("elements", []), H=spec["horizon_s"])

    era5_json = json.loads((data_dir / "era5_hourly.json").read_text(encoding="utf-8"))
    wind = ERA5WindKST(era5_json)

    firms_path = ROOT / spec["firms_csv"]
    f_xy, f_t, f_r = load_firms_viirs_csv(firms_path)
    n_viirs = int(len(f_t))
    ign_xy, ign_t, ign_r = [], [], []
    for lo, la, tkst, _ in spec["ignitions"]:
        x, y = TO_5179.transform(lo, la)
        ign_xy.append((x, y))
        ign_t.append(parse_kst(tkst).timestamp())
        ign_r.append(150.0)
    f_xy_all = np.vstack([f_xy, np.asarray(ign_xy, dtype=float)]) if n_viirs > 0 else np.asarray(ign_xy, dtype=float)
    f_t_all = np.concatenate([f_t, np.asarray(ign_t, dtype=float)]) if n_viirs > 0 else np.asarray(ign_t, dtype=float)
    f_r_all = np.concatenate([f_r, np.asarray(ign_r, dtype=float)]) if n_viirs > 0 else np.asarray(ign_r, dtype=float)

    sim_epoch = parse_kst(spec["sim_start_kst"]).timestamp()
    H = int(spec["horizon_s"])
    grid = raw_g["grid"]
    x0, y0, res, gw, gh = grid["x0"], grid["y0"], grid["resolution"], grid["width"], grid["height"]
    cell_close_s: dict[int, int] = {}
    for (fx, fy), ft in zip(f_xy_all, f_t_all):
        dt_s = math.ceil(float(ft) - sim_epoch)
        if dt_s > H:
            continue
        cc = int((fx - x0) // res)
        rr = int((fy - y0) // res)
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if abs(dr) + abs(dc) > 1:
                    continue
                nr, nc = rr + dr, cc + dc
                if 0 <= nr < gh and 0 <= nc < gw:
                    cid = nr * gw + nc
                    val = max(0, dt_s)
                    if cid not in cell_close_s or val < cell_close_s[cid]:
                        cell_close_s[cid] = val

    _, _, node_xy, node_cell = build_dynamic_graph_from_json(raw_g, H=H, cell_close_s=cell_close_s)
    tree = cKDTree(np.asarray(node_xy, dtype=float))

    origin_pops: dict[int, float] = defaultdict(float)
    origin_names: dict[int, str] = {}
    origin_areas: dict[int, str] = {}
    for oname, olo, ola, opop, _ in spec["published_summary_origins"]:
        ox, oy = TO_5179.transform(olo, ola)
        _, idxs = tree.query([ox, oy], k=min(8, len(node_xy)))
        chosen = [int(i) for i in (idxs if hasattr(idxs, "__iter__") else [idxs])][:8]
        share = float(opop) / len(chosen)
        for k_i, nid in enumerate(chosen):
            origin_pops[nid] += share
            origin_names.setdefault(nid, f"{oname} #{k_i + 1}")
            origin_areas.setdefault(nid, oname)

    shelter_nodes: list[int] = []
    shelter_meta: dict[int, ShelterMeta] = {}
    for sname, slo, sla in spec["shelter_anchors_ll"]:
        sx, sy = TO_5179.transform(slo, sla)
        sn = nearest_node_xy(node_xy, (sx, sy))
        if sn in shelter_meta:
            continue
        bs = cell_close_s.get(node_cell[sn])
        shelter_nodes.append(sn)
        shelter_meta[sn] = ShelterMeta(
            node=sn, shelter_id=f"sh_{len(shelter_meta)}", name=sname, capacity=400,
            lonlat=TO_LL5179.transform(*node_xy[sn]), xy=node_xy[sn], fire_arrival_s=bs,
        )
    safe_shelters = [
        sn for sn in shelter_nodes
        if shelter_meta[sn].fire_arrival_s is None or shelter_meta[sn].fire_arrival_s > DWELL_SHELTER_S
    ]
    if not safe_shelters:
        safe_shelters = list(shelter_nodes)

    origin_nodes = sorted(origin_pops.keys())
    g, _, node_xy, node_cell = build_dynamic_graph_from_json(
        raw_g, H=H, cell_close_s=cell_close_s, origin_nodes=origin_nodes, shelter_nodes=safe_shelters
    )

    village_meta: dict[int, VillageMeta] = {}
    vuln_by_node: dict[int, dict[str, float]] = {}
    vpop: dict[int, float] = {}
    for nid in origin_nodes:
        xy = node_xy[nid]
        ll = TO_LL5179.transform(*xy)
        bv = cell_close_s.get(node_cell[nid])
        p = float(origin_pops[nid])
        r65_est = 0.25 * p
        dem = max(2, min(40, int(round(0.10 * r65_est))))
        village_meta[nid] = VillageMeta(
            node=nid, place_id=f"n_{nid}", name=origin_names[nid], area=origin_areas[nid],
            demand_residents=dem, pop_total=round(p, 4), residents65=round(r65_est, 2),
            vulnerable=False, lonlat=(float(ll[0]), float(ll[1])), xy=xy, fire_arrival_s=bv,
        )
        vpop[nid] = p
        vuln_by_node[nid] = {
            "elderly_65_plus": r65_est,
            "disability_pop": 0.0,
            "zero_vehicle_households": 0.0,
        }

    staging = safe_shelters[:2] if len(safe_shelters) >= 2 else safe_shelters
    task = RoundTripTask(depot=staging[0], villages=origin_nodes, tau_load=600, depot_ready_t=0, shelters=safe_shelters)
    snap = RealSnapshot(
        event=fire_id, snapshot_id=f"{fire_id}_t0", issue_label=f"{spec['sim_start_kst']} KST",
        data_source="osm_overpass_firms_viirs", graph=g, task=task,
        staging_depots=staging, staging_names={s: shelter_meta[s].name for s in staging},
        village_meta=village_meta, shelter_meta=shelter_meta,
        fire_head_xy=TO_5179.transform(*spec["center_ll"]),
        human_review_required=True,
        human_review_reason="Wind-driven Korean east-coast wildfire; ERA5 reanalysis wind + published-summary pop.",
    )

    corridor_paths: dict[str, list[int]] = {}
    for cname, (lo1, la1), (lo2, la2), prefs, _ in spec["corridor_anchors_ll"]:
        s_xy = TO_5179.transform(lo1, la1)
        d_xy = TO_5179.transform(lo2, la2)
        _, s_cands = tree.query(s_xy, k=min(8, len(node_xy)))
        _, d_cands = tree.query(d_xy, k=min(8, len(node_xy)))
        s_list = [int(i) for i in (s_cands if hasattr(s_cands, "__iter__") else [s_cands])]
        d_list = [int(i) for i in (d_cands if hasattr(d_cands, "__iter__") else [d_cands])]
        best_edges: list[int] = []
        best_score = (1e18, 1e18)
        for sn in s_list:
            for dn in d_list:
                if sn == dn:
                    continue
                es, tf, lm = shortest_free_path(g, sn, dn, preferred_name_substrs=prefs, off_name_penalty=2.5)
                if es and lm > 500.0:
                    sc_t = (tf, lm)
                    if sc_t < best_score:
                        best_score = sc_t
                        best_edges = es
        corridor_paths[cname] = best_edges

    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g, source_label=f"firms_viirs_kfs_toa_{fire_id}", use_burnout=True
    )
    pass4_adapter = PASS4G4SpottingAdapter(
        fire_xy=f_xy_all,
        fire_t_s=f_t_all - sim_epoch,
        fire_radius_m=f_r_all,
        fire_elev_m=None,
        wind_fn=lambda t_s: wind.at(sim_epoch + t_s, use_gust=True),
        dem=None,
        l2_layer=None,
        xy_to_lonlat=lambda x, y: TO_LL5179.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": float(sc["vh_default_m"])},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class=str(sc["fuel_class"]),
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(H),
    )

    return {
        "fire_id": fire_id,
        "display_name": spec["display_name"],
        "region": sc["region"],
        "biome": sc["biome"],
        "snapshot_label": f"{spec['sim_start_kst']} KST (H = {H // 3600} h, vh = {sc['vh_default_m']} m)",
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "corridor_paths": corridor_paths,
        "oracle_adapter": oracle_adapter,
        "pass4_adapter": pass4_adapter,
        "pass4_adapter_key": "pass4_g4_spotting_viirs",
        "sat_stack_tier": "viirs_kfs_causal",
        "t_mob_s": int(sc["t_mob_s"]),
        "occupancy": float(sc["occupancy"]),
        "vh_default_m": float(sc["vh_default_m"]),
        "demographics_overlay": {
            "is_real_data": False,
            "status": "published_summary_pending_kosis_csv",
            "source": "Published MOIS eup/myeon/dong summary totals (pending machine-readable KOSIS CSV; see NEEDS.md)",
            "n_origins": len(origin_nodes),
            "n_shelters": len(safe_shelters),
            "pop_total": round(float(sum(vpop.values())), 2),
            "elderly_65_plus": None,
            "disability_pop": None,
            "zero_vehicle_households": None,
            "occupied_households": None,
            "assisted_pickup_demand_residents": int(sum(vm.demand_residents for vm in village_meta.values())),
        },
        "fire_inputs_provenance": {
            "sat_stack_tier": "viirs_kfs_causal",
            "n_viirs_375m": n_viirs,
            "n_kfs_ignitions": len(ign_t),
            "n_total_raw_detections": int(len(f_t_all)),
            "l1_loaded": False,
            "l2_loaded": False,
            "vh_default_m": float(sc["vh_default_m"]),
            "wind_source": f"data_exp9/{fire_id}/era5_hourly.json (ERA5 gusts)",
            "dem_source": None,
        },
        "limitations": [
            "All CTM traffic, queue, entrapment-exposure, passability, and rescue numbers are strictly model outputs on reconstructed fire timing in simulated scenarios.",
            "Demographics use published eup/myeon/dong summary totals (`is_real_data = false`, pending KOSIS CSV) with assumed 25% age-65+ share.",
            "No M03 geostationary L1*/L2* archive or local DEM is cached for this fire; PASS4G4SpottingAdapter runs on polar FIRMS VIIRS 375 m + KFS ignition anchors + ERA5 gusts.",
        ],
    }


def load_fire_bundle(fire_id: str) -> dict[str, Any]:
    if fire_id in ("palisades_2025", "eaton_2025"):
        return load_la_fire_bundle(fire_id)
    if fire_id == "uiseong_yeongdeok_2025":
        return load_uiseong_fire_bundle()
    if fire_id in ("uljin_samcheok_2022", "gangneung_2023"):
        return load_korea_exp9_fire_bundle(fire_id)
    raise ValueError(f"Unsupported Phase 2 fire_id={fire_id!r}")


# ---------------------------------------------------------------------------
# Strategy Serialization & Benchmark Execution
# ---------------------------------------------------------------------------

def _strategy_to_dict(
    res: StrategySimulationResult,
    g,
    corridor_paths: Mapping[str, Sequence[int]],
) -> dict[str, Any]:
    corr_civ = {}
    corr_van = {}
    for cn, edges in corridor_paths.items():
        if not edges:
            continue
        ev_c = evaluate_corridor_td_travel(g, res.d_td_civ, list(edges))
        ev_v = evaluate_corridor_td_travel(g, res.d_td_van, list(edges))
        corr_civ[cn] = {k: v for k, v in ev_c.items() if k != "series_15m"}
        corr_van[cn] = {k: v for k, v in ev_v.items() if k != "series_15m"}

    rescue_dict = None
    if res.rescue is not None:
        r = res.rescue
        rescue_dict = {
            "residents_transported": r.residents_transported,
            "total_demand_residents": r.total_demand_residents,
            "trips_completed": r.trips_completed,
            "vulnerable_origins_served": r.vulnerable_origins_served,
            "total_origins_with_demand": r.total_origins_with_demand,
            "elderly_65_plus_covered": r.elderly_65_plus_covered,
            "disability_pop_covered": r.disability_pop_covered,
            "zero_veh_hh_covered": r.zero_veh_hh_covered,
            "mean_rescue_margin_s": r.mean_rescue_margin_s,
            "min_rescue_margin_s": r.min_rescue_margin_s,
            "van_entrapments": r.van_entrapments,
            "fleet_wall_s": r.fleet_wall_s,
        }

    return {
        "strategy": res.strategy,
        "adapter_name": res.adapter_name,
        "civilian_ctm": {
            "total_demand_vehicles": res.total_demand_vehicles,
            "total_injected_vehicles": res.total_injected_vehicles,
            "total_arrived_vehicles": res.total_arrived_vehicles,
            "arrival_rate": res.arrival_rate,
            "total_remaining_vehicles": res.total_remaining_vehicles,
            "fire_stranded_in_cells_vehicles": res.fire_stranded_in_cells_vehicles,
            "origin_buf_stranded_vehicles": res.origin_buf_stranded_vehicles,
            "total_simulated_entrapped_vehicles": res.total_simulated_entrapped_vehicles,
            "uninjected_burned_demand_vehicles": res.uninjected_burned_demand_vehicles,
            "hazard_exposure_veh_s": res.hazard_exposure_veh_s,
            "high_risk_exposure_veh_s": res.high_risk_exposure_veh_s,
            "peak_network_queue_vehicles": res.peak_network_queue_vehicles,
            "peak_queue_time_s": res.peak_queue_time_s,
            "mean_peak_multiplier_loaded": res.mean_peak_multiplier_loaded,
            "max_travel_time_multiplier": res.max_travel_time_multiplier,
            "spillback_junction_steps": res.spillback_junction_steps,
            "spillback_cells_count": res.spillback_cells_count,
        },
        "dispersion_and_hysteresis": {
            "corridor_entropy_bits": res.corridor_entropy_bits,
            "corridor_flow_shares": res.corridor_flow_shares,
            "route_switches_total": res.route_switches_total,
            "mean_switches_per_cohort": res.mean_switches_per_cohort,
            "last_exit_protection_activations": res.last_exit_protection_activations,
            "false_last_exit_lockouts": res.false_last_exit_lockouts,
            "human_review_ticks": res.human_review_ticks,
        },
        "emergency_corridor_gate": {
            "total_gate_ticks": int(res.gate_pass_ticks + res.gate_fail_ticks),
            "gate_pass_ticks": int(res.gate_pass_ticks),
            "gate_fail_ticks": int(res.gate_fail_ticks),
            "reservation_releases": int(res.reservation_releases),
            "min_clearance_prob_when_reserved": res.min_clearance_prob_when_reserved,
            "fallback_contraflow_active_ticks": int(res.fallback_contraflow_active_ticks),
            "fallback_thermal_emg_active_ticks": int(res.fallback_thermal_emg_active_ticks),
            "gate_trace_sample": res.gate_trace[:16],
        },
        "invariants_and_runtime": {
            "max_mass_conservation_rel_err": res.max_mass_conservation_rel_err,
            "fifo_violations_civ": res.fifo_violations_civ,
            "fifo_violations_van": res.fifo_violations_van,
            "monotonicity_violations": res.monotonicity_violations,
            "false_last_exit_lockouts": res.false_last_exit_lockouts,
            "routing_update_median_s": res.routing_update_median_s,
            "routing_update_p95_s": res.routing_update_p95_s,
            "routing_update_max_s": res.routing_update_max_s,
            "sim_wall_s": res.sim_wall_s,
        },
        "corridor_travel_times_civ": corr_civ,
        "corridor_travel_times_van": corr_van,
        "assisted_rescue_F4_C8_tau600": rescue_dict,
    }


def run_single_fire(fire_id: str) -> dict[str, Any]:
    t_start = time.perf_counter()
    print(f"\n==================== [Exp 10 Phase 2: {fire_id}] ====================")
    bundle = load_fire_bundle(fire_id)
    snap: RealSnapshot = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]

    cfg = make_frozen_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    fleet_cfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): float(pop) / float(cfg.occupancy)
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    origin_fire_s = {
        nid: vm.fire_arrival_s
        for nid, vm in snap.village_meta.items()
        if vm.fire_arrival_s is not None
    }

    t_c0 = time.perf_counter()
    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg.max_corridors
    )
    corr_wall = time.perf_counter() - t_c0
    print(
        f"  Graph: N={g.n_nodes}, E={g.n_edges}, origins={len(origin_veh)}, shelters={len(snap.task.shelters)} | "
        f"corridors={len(corridors)} ({corr_wall:.3f} s)"
    )

    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )
    print(f"  Shared Dynamic CTM: {len(sctm.cells)} cells covering {sctm.n_candidate_edges} candidate edges")

    # Union of edges needed for CTM routing, corridors, reverse lanes, and VAN rescue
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
    eval_edges = sorted(eval_edge_set)

    adapters_list = [
        ("historical_oracle", bundle["oracle_adapter"]),
        (bundle["pass4_adapter_key"], bundle["pass4_adapter"]),
    ]

    # Gate (G2): Explicit 1-core single-update benchmark on FULL UNPRUNED graph
    bench_ticks = (0.0, 1800.0, 3600.0, 7200.0)
    full_bench: dict[str, Any] = {
        "n_nodes": int(g.n_nodes),
        "n_edges": int(g.n_edges),
        "single_core_env": {
            k: os.environ.get(k)
            for k in (
                "OMP_NUM_THREADS",
                "OPENBLAS_NUM_THREADS",
                "MKL_NUM_THREADS",
                "VECLIB_MAXIMUM_THREADS",
                "NUMEXPR_NUM_THREADS",
            )
        },
        "adapters": {},
        "router_s4_full_graph": {},
    }
    for ad_name, ad in adapters_list:
        ad_walls = []
        rt_walls = []
        ad_mono = 0
        r_full = DynamicEvacuationRouter(
            g, origin_veh, snap.task.shelters, strategy="S4", corridors=corridors, cfg=cfg
        )
        for tb in bench_ticks:
            ta0 = time.perf_counter()
            hz_full = ad.evaluate_tick(g, tb)
            ad_walls.append(time.perf_counter() - ta0)
            ad_mono += count_monotonicity_violations(hz_full)
            upd_full = r_full.compute_routing_update(tb, hz_full)
            rt_walls.append(upd_full.wall_s)
        full_bench["adapters"][ad_name] = {
            "median_s": round(float(np.median(ad_walls)), 4),
            "max_s": round(float(np.max(ad_walls)), 4),
            "monotonicity_violations": int(ad_mono),
            "per_tick_s": [round(x, 4) for x in ad_walls],
        }
        full_bench["router_s4_full_graph"][ad_name] = {
            "median_s": round(float(np.median(rt_walls)), 4),
            "max_s": round(float(np.max(rt_walls)), 4),
            "per_tick_s": [round(x, 4) for x in rt_walls],
        }
        print(
            f"  [G2 1-core E={g.n_edges}] {ad_name}: "
            f"adapter med={full_bench['adapters'][ad_name]['median_s']:.3f}s max={full_bench['adapters'][ad_name]['max_s']:.3f}s | "
            f"S4 router med={full_bench['router_s4_full_graph'][ad_name]['median_s']:.3f}s max={full_bench['router_s4_full_graph'][ad_name]['max_s']:.3f}s"
        )

    # Full 4-strategy comparison (S1-S4) on identical pre-computed hazard streams
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]
    adapter_runs: dict[str, Any] = {}

    for ad_key, adapter in adapters_list:
        print(f"  [Adapter: {ad_key}] Evaluating stream ({len(ticks)} ticks x {len(eval_edges)} edges)...")
        ts0 = time.perf_counter()
        stream = adapter.evaluate_stream(g, ticks, edge_ids=eval_edges)
        stream_wall = time.perf_counter() - ts0
        stream_mono = sum(count_monotonicity_violations(m) for m in stream.values())
        print(f"    Stream ready in {stream_wall:.2f} s (mono_viol={stream_mono})")

        g_van_civ = build_van_passable_graph(g, stream, allow_thermal_van_corridors=False)
        g_van_s4 = build_van_passable_graph(g, stream, allow_thermal_van_corridors=True)

        strat_results: dict[str, StrategySimulationResult] = {}
        strat_dicts: dict[str, Any] = {}

        for s in ("S1", "S2", "S3", "S4"):
            res = run_strategy_simulation(
                g,
                vpop,
                snap.task.shelters,
                stream,
                strategy=s,
                adapter_name=ad_key,
                corridors=corridors,
                shared_ctm=sctm,
                origin_fire_s=origin_fire_s,
                cfg=cfg,
            )
            g_van_use = g_van_s4 if s == "S4" else g_van_civ
            res.rescue = solve_deadline_aware_rescue(
                snap,
                g_van_use,
                res.d_td_van,
                fleet_cfg=fleet_cfg,
                vulnerability_by_node=vuln_by_node,
            )
            strat_results[s] = res
            strat_dicts[s] = _strategy_to_dict(res, g, bundle["corridor_paths"])
            print(
                f"    {s}: arr={res.total_arrived_vehicles:7.1f}/{res.total_demand_vehicles:.0f} ({res.arrival_rate:.3f}) | "
                f"peak_q={res.peak_network_queue_vehicles:7.1f} | mult={res.mean_peak_multiplier_loaded:.3f} | "
                f"ent={res.total_simulated_entrapped_vehicles:6.1f} | haz={res.hazard_exposure_veh_s/1e6:6.2f}M | "
                f"sw={res.route_switches_total:4d} | gate={res.gate_pass_ticks}/{res.gate_pass_ticks+res.gate_fail_ticks}(rel={res.reservation_releases}) | "
                f"van={res.rescue.residents_transported}/{res.rescue.total_demand_residents}(ent={res.rescue.van_entrapments}) | "
                f"mass={res.max_mass_conservation_rel_err:.2e} fifo={res.fifo_violations_civ}/{res.fifo_violations_van}"
            )

        r1, r2, r3, r4 = strat_results["S1"], strat_results["S2"], strat_results["S3"], strat_results["S4"]

        def _rel_pct(new: float, old: float) -> float:
            if abs(old) < 1.0e-9:
                return 0.0 if abs(new) < 1.0e-9 else 100.0
            return round(100.0 * (new - old) / old, 2)

        cmp = {
            "S3_vs_S1": {
                "peak_queue_delta_pct": _rel_pct(r3.peak_network_queue_vehicles, r1.peak_network_queue_vehicles),
                "mean_congestion_mult_delta_pct": _rel_pct(r3.mean_peak_multiplier_loaded, r1.mean_peak_multiplier_loaded),
                "entrapped_vehicles_delta_pct": _rel_pct(r3.total_simulated_entrapped_vehicles, r1.total_simulated_entrapped_vehicles),
                "entrapped_vehicles_delta": round(r3.total_simulated_entrapped_vehicles - r1.total_simulated_entrapped_vehicles, 2),
                "hazard_exposure_delta_pct": _rel_pct(r3.hazard_exposure_veh_s, r1.hazard_exposure_veh_s),
                "arrived_vehicles_delta": round(r3.total_arrived_vehicles - r1.total_arrived_vehicles, 1),
                "corridor_entropy_delta_bits": round(r3.corridor_entropy_bits - r1.corridor_entropy_bits, 4),
            },
            "S3_vs_S2": {
                "peak_queue_delta_pct": _rel_pct(r3.peak_network_queue_vehicles, r2.peak_network_queue_vehicles),
                "mean_congestion_mult_delta_pct": _rel_pct(r3.mean_peak_multiplier_loaded, r2.mean_peak_multiplier_loaded),
                "entrapped_vehicles_delta_pct": _rel_pct(r3.total_simulated_entrapped_vehicles, r2.total_simulated_entrapped_vehicles),
                "entrapped_vehicles_delta": round(r3.total_simulated_entrapped_vehicles - r2.total_simulated_entrapped_vehicles, 2),
                "hazard_exposure_delta_pct": _rel_pct(r3.hazard_exposure_veh_s, r2.hazard_exposure_veh_s),
                "arrived_vehicles_delta": round(r3.total_arrived_vehicles - r2.total_arrived_vehicles, 1),
                "corridor_entropy_delta_bits": round(r3.corridor_entropy_bits - r2.corridor_entropy_bits, 4),
            },
            "S4_vs_S3": {
                "entrapped_vehicles_delta": round(r4.total_simulated_entrapped_vehicles - r3.total_simulated_entrapped_vehicles, 2),
                "peak_queue_delta": round(r4.peak_network_queue_vehicles - r3.peak_network_queue_vehicles, 2),
                "arrived_vehicles_delta": round(r4.total_arrived_vehicles - r3.total_arrived_vehicles, 2),
                "rescue_residents_delta": int(r4.rescue.residents_transported - r3.rescue.residents_transported),
                "rescue_trips_delta": int(r4.rescue.trips_completed - r3.rescue.trips_completed),
                "gate_triggered_ticks": int(r4.gate_pass_ticks),
                "gate_auto_releases": int(r4.reservation_releases),
                "gate_no_civ_entrapment_increase": bool(
                    r4.total_simulated_entrapped_vehicles <= r3.total_simulated_entrapped_vehicles + 1.0e-6
                ),
            },
        }

        adapter_runs[ad_key] = {
            "stream_eval_wall_s": round(stream_wall, 3),
            "stream_ticks": len(ticks),
            "stream_edges_evaluated": len(eval_edges),
            "stream_monotonicity_violations": int(stream_mono),
            "strategies": strat_dicts,
            "comparisons": cmp,
        }

    # Evaluate Hard Verification Gates (G1, G2, G3) strictly and honestly
    all_strats = [
        adapter_runs[ad]["strategies"][s]
        for ad in adapter_runs
        for s in ("S1", "S2", "S3", "S4")
    ]
    max_mass_err = max(x["invariants_and_runtime"]["max_mass_conservation_rel_err"] for x in all_strats)
    tot_fifo_viol = sum(
        x["invariants_and_runtime"]["fifo_violations_civ"] + x["invariants_and_runtime"]["fifo_violations_van"]
        for x in all_strats
    )
    tot_mono_viol = (
        sum(x["invariants_and_runtime"]["monotonicity_violations"] for x in all_strats)
        + sum(adapter_runs[ad]["stream_monotonicity_violations"] for ad in adapter_runs)
        + sum(full_bench["adapters"][ad]["monotonicity_violations"] for ad in full_bench["adapters"])
    )
    tot_false_lockouts = sum(x["invariants_and_runtime"]["false_last_exit_lockouts"] for x in all_strats)
    tot_van_entrap = sum(x["assisted_rescue_F4_C8_tau600"]["van_entrapments"] for x in all_strats)
    max_inj_diff = max(
        max(adapter_runs[ad]["strategies"][s]["civilian_ctm"]["total_injected_vehicles"] for s in ("S1", "S2", "S3", "S4"))
        - min(adapter_runs[ad]["strategies"][s]["civilian_ctm"]["total_injected_vehicles"] for s in ("S1", "S2", "S3", "S4"))
        for ad in adapter_runs
    )

    g1_pass = (
        tot_fifo_viol == 0
        and max_mass_err < 1.0e-12
        and tot_mono_viol == 0
        and tot_false_lockouts == 0
        and tot_van_entrap == 0
        and max_inj_diff <= 1.0e-6
    )

    max_routing_upd_s = max(
        [full_bench["router_s4_full_graph"][ad]["max_s"] for ad in full_bench["router_s4_full_graph"]]
        + [x["invariants_and_runtime"]["routing_update_max_s"] for x in all_strats]
    )
    max_adapter_upd_s = max(full_bench["adapters"][ad]["max_s"] for ad in full_bench["adapters"])
    # Gate (G2) per Phase 2 Addendum: S4 routing update <= 10.0 s on 1 core (report adapter latency alongside)
    g2_pass = max_routing_upd_s <= 10.0

    def _adapter_g3(ad_key: str) -> dict[str, Any]:
        c = adapter_runs[ad_key]["comparisons"]
        s3_beats_s1 = (
            c["S3_vs_S1"]["peak_queue_delta_pct"] < 0.0
            or c["S3_vs_S1"]["mean_congestion_mult_delta_pct"] < 0.0
            or c["S3_vs_S1"]["entrapped_vehicles_delta"] < -1.0e-6
            or c["S3_vs_S1"]["hazard_exposure_delta_pct"] < 0.0
            or c["S3_vs_S1"]["arrived_vehicles_delta"] > 1.0e-6
        )
        s3_beats_s2 = (
            c["S3_vs_S2"]["peak_queue_delta_pct"] < 0.0
            or c["S3_vs_S2"]["mean_congestion_mult_delta_pct"] < 0.0
            or c["S3_vs_S2"]["entrapped_vehicles_delta"] < -1.0e-6
            or c["S3_vs_S2"]["hazard_exposure_delta_pct"] < 0.0
            or c["S3_vs_S2"]["arrived_vehicles_delta"] > 1.0e-6
        )
        s4_safe = bool(c["S4_vs_S3"]["gate_no_civ_entrapment_increase"])
        return {
            "s3_improves_vs_s1": bool(s3_beats_s1),
            "s3_improves_vs_s2": bool(s3_beats_s2),
            "s4_no_civ_entrapment_increase_on_gate": s4_safe,
            "pass": bool(s3_beats_s1 and s3_beats_s2 and s4_safe),
        }

    g3_by_adapter = {ad: _adapter_g3(ad) for ad in adapter_runs}
    g3_gating_safe = all(v["s4_no_civ_entrapment_increase_on_gate"] for v in g3_by_adapter.values())
    g3_pass = all(v["pass"] for v in g3_by_adapter.values())

    gates = {
        "G1_invariants": {
            "pass": g1_pass,
            "fifo_violations_total": int(tot_fifo_viol),
            "max_mass_conservation_rel_err": float(max_mass_err),
            "monotonicity_violations_total": int(tot_mono_viol),
            "false_last_exit_lockouts_total": int(tot_false_lockouts),
            "van_entrapments_total": int(tot_van_entrap),
            "max_injected_demand_diff_across_strategies": round(float(max_inj_diff), 6),
        },
        "G2_runtime_1core": {
            "pass": g2_pass,
            "threshold_s": 10.0,
            "max_full_graph_routing_update_s": round(float(max_routing_upd_s), 4),
            "max_full_graph_adapter_eval_s": round(float(max_adapter_upd_s), 4),
            "adapter_eval_under_10s": bool(max_adapter_upd_s <= 10.0),
        },
        "G3_routing_gain": {
            "pass": g3_pass,
            "gating_safety_pass": g3_gating_safe,
            "by_adapter": g3_by_adapter,
        },
    }

    summary = {
        "schema_version": "exp10.phase2.v1",
        "protocol_path": "results_exp10/PROTOCOL_EXP10_PHASE2_ADDENDUM.md",
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "region": bundle["region"],
        "biome": bundle["biome"],
        "snapshot_label": bundle["snapshot_label"],
        "generated_utc": utc_now_iso(),
        "total_wall_s": round(time.perf_counter() - t_start, 2),
        "zero_per_fire_router_tuning": True,
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "network_stats": {
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "n_origins": int(len(origin_veh)),
            "n_shelters": int(len(snap.task.shelters)),
            "horizon_s": int(g.H),
        },
        "demographics_overlay": bundle["demographics_overlay"],
        "fire_inputs_provenance": bundle["fire_inputs_provenance"],
        "router_config": {
            "update_interval_s": cfg.update_interval_s,
            "dt_s": cfg.dt_s,
            "knot_step_s": cfg.knot_step_s,
            "mobilization_horizon_s": cfg.mobilization_horizon_s,
            "occupancy": cfg.occupancy,
            "n_dispersion_batches": cfg.n_dispersion_batches,
            "min_dwell_s": cfg.min_dwell_s,
            "switch_threshold_frac": cfg.switch_threshold_frac,
            "gate_prob_threshold": cfg.gate_prob_threshold,
            "evac_clearance_horizon_s": cfg.evac_clearance_horizon_s,
            "fleet_config": {"F": fleet_cfg.F, "C_van": fleet_cfg.C_van, "tau_load": fleet_cfg.tau_load},
        },
        "enumerated_exit_corridors": [
            {
                "corridor_id": c.corridor_id,
                "name": c.name,
                "n_edges": len(c.edges),
                "n_reverse_edges": len(c.reverse_edges),
                "length_km": round(c.length_m / 1000.0, 3),
                "free_flow_min": round(c.free_flow_s / 60.0, 2),
                "bottleneck_cap_vps": c.bottleneck_cap_vps,
            }
            for c in corridors
        ],
        "shared_ctm_network": {
            "n_cells": len(sctm.cells),
            "n_candidate_edges": sctm.n_candidate_edges,
            "dt_s": sctm.dt_s,
            "H": sctm.H,
        },
        "full_graph_1core_benchmark": full_bench,
        "adapter_evaluations": adapter_runs,
        "verification_gates": gates,
        "limitations": bundle["limitations"],
    }

    out_path = RESULTS_EXP10 / fire_id / "summary.json"
    save_json(out_path, summary)
    print(
        f"  Saved {out_path} in {summary['total_wall_s']} s | "
        f"G1={g1_pass} | G2={g2_pass} (max_rt={max_routing_upd_s:.3f}s, max_ad={max_adapter_upd_s:.3f}s) | "
        f"G3={g3_pass} (gate_safe={g3_gating_safe})"
    )
    return summary


def build_all_fires_summary() -> dict[str, Any]:
    """Load all 6 per-fire summaries (including Camp Fire Phase 1) into unified `all_fires_summary.json`."""
    fires_table: dict[str, Any] = {}
    g1_all_pass = True
    g2_all_pass = True
    g3_gating_all_safe = True
    g3_all_gain_pass = True

    tot_fifo = 0
    tot_mono = 0
    tot_lockouts = 0
    tot_van_ent = 0
    max_mass_err = 0.0
    max_inj_diff = 0.0
    uiseong_g2_summary: dict[str, Any] | None = None

    for fid in ALL_SIX_FIRES:
        p = RESULTS_EXP10 / fid / "summary.json"
        if not p.exists():
            raise FileNotFoundError(f"Missing per-fire summary {p}")
        d = json.loads(p.read_text(encoding="utf-8"))
        fb = d["full_graph_1core_benchmark"]
        vg = d["verification_gates"]
        g1 = vg["G1_invariants"]
        g2 = vg["G2_runtime_1core"]
        g3 = vg["G3_routing_gain"]

        g1_all_pass = g1_all_pass and bool(g1["pass"])
        g2_all_pass = g2_all_pass and bool(g2["pass"])
        g3_all_gain_pass = g3_all_gain_pass and bool(g3["pass"])
        g3_gate_ok = all(
            bool(v["s4_no_civ_entrapment_increase_on_gate"])
            for v in g3["by_adapter"].values()
        )
        g3_gating_all_safe = g3_gating_all_safe and g3_gate_ok

        tot_fifo += int(g1["fifo_violations_total"])
        tot_mono += int(g1["monotonicity_violations_total"])
        tot_lockouts += int(g1["false_last_exit_lockouts_total"])
        tot_van_ent += int(g1["van_entrapments_total"])
        max_mass_err = max(max_mass_err, float(g1["max_mass_conservation_rel_err"]))
        max_inj_diff = max(max_inj_diff, float(g1["max_injected_demand_diff_across_strategies"]))

        ad_compact: dict[str, Any] = {}
        for ad_key, ad_val in d["adapter_evaluations"].items():
            st_compact = {}
            for s in ("S1", "S2", "S3", "S4"):
                sv = ad_val["strategies"][s]
                ctm = sv["civilian_ctm"]
                dh = sv["dispersion_and_hysteresis"]
                eg = sv["emergency_corridor_gate"]
                rs = sv["assisted_rescue_F4_C8_tau600"]
                st_compact[s] = {
                    "total_demand_vehicles": ctm["total_demand_vehicles"],
                    "total_injected_vehicles": ctm["total_injected_vehicles"],
                    "total_arrived_vehicles": ctm["total_arrived_vehicles"],
                    "arrival_rate": ctm["arrival_rate"],
                    "peak_network_queue_vehicles": ctm["peak_network_queue_vehicles"],
                    "mean_peak_multiplier_loaded": ctm["mean_peak_multiplier_loaded"],
                    "total_simulated_entrapped_vehicles": ctm["total_simulated_entrapped_vehicles"],
                    "hazard_exposure_veh_s": ctm["hazard_exposure_veh_s"],
                    "corridor_entropy_bits": dh["corridor_entropy_bits"],
                    "route_switches_total": dh["route_switches_total"],
                    "last_exit_protection_activations": dh["last_exit_protection_activations"],
                    "false_last_exit_lockouts": dh["false_last_exit_lockouts"],
                    "human_review_ticks": dh["human_review_ticks"],
                    "gate_total_ticks": int(eg["gate_pass_ticks"] + eg["gate_fail_ticks"]),
                    "gate_pass_ticks": int(eg["gate_pass_ticks"]),
                    "reservation_releases": int(eg["reservation_releases"]),
                    "min_clearance_prob_when_reserved": eg["min_clearance_prob_when_reserved"],
                    "fallback_contraflow_active_ticks": int(eg["fallback_contraflow_active_ticks"]),
                    "fallback_thermal_emg_active_ticks": int(eg["fallback_thermal_emg_active_ticks"]),
                    "van_residents_transported": int(rs["residents_transported"]),
                    "van_total_demand_residents": int(rs["total_demand_residents"]),
                    "van_trips_completed": int(rs["trips_completed"]),
                    "van_entrapments": int(rs["van_entrapments"]),
                }
            ad_compact[ad_key] = {
                "full_graph_1core_adapter_median_s": fb["adapters"][ad_key]["median_s"],
                "full_graph_1core_adapter_max_s": fb["adapters"][ad_key]["max_s"],
                "full_graph_1core_s4_router_median_s": fb["router_s4_full_graph"][ad_key]["median_s"],
                "full_graph_1core_s4_router_max_s": fb["router_s4_full_graph"][ad_key]["max_s"],
                "strategies": st_compact,
                "comparisons": ad_val["comparisons"],
                "g3_adapter_verdict": g3["by_adapter"][ad_key],
            }

        demo = d["demographics_overlay"]
        is_real = demo.get("is_real_data", True if fid == "camp_fire_2018" else None)
        sat_tier = (
            "M03_0011 [L1*+L2*]"
            if fid == "camp_fire_2018"
            else d.get("fire_inputs_provenance", {}).get("sat_stack_tier", "unknown")
        )
        fires_table[fid] = {
            "display_name": d["display_name"],
            "region": d.get("region", "CA" if fid == "camp_fire_2018" else "unknown"),
            "biome": d.get("biome", "Foothill chaparral / timber" if fid == "camp_fire_2018" else "unknown"),
            "n_nodes": int(fb["n_nodes"]),
            "n_edges": int(fb["n_edges"]),
            "n_origins": int(demo["n_origins"]),
            "n_shelters": int(demo["n_shelters"]),
            "pop_total": float(demo["pop_total"]),
            "is_real_demographics": is_real,
            "sat_stack_tier": sat_tier,
            "t_mob_s": int(d["router_config"]["mobilization_horizon_s"]),
            "occupancy": float(d["router_config"]["occupancy"]),
            "n_enumerated_corridors": len(d["enumerated_exit_corridors"]),
            "gates": vg,
            "adapters": ad_compact,
            "summary_path": f"results_exp10/{fid}/summary.json",
        }

        if fid == "uiseong_yeongdeok_2025":
            uiseong_g2_summary = {
                "n_nodes": int(fb["n_nodes"]),
                "n_edges": int(fb["n_edges"]),
                "threshold_s": 10.0,
                "pass": bool(g2["pass"]),
                "max_full_graph_routing_update_s": g2["max_full_graph_routing_update_s"],
                "max_full_graph_adapter_eval_s": g2["max_full_graph_adapter_eval_s"],
                "by_adapter": {
                    ak: {
                        "adapter_median_s": fb["adapters"][ak]["median_s"],
                        "adapter_max_s": fb["adapters"][ak]["max_s"],
                        "s4_router_median_s": fb["router_s4_full_graph"][ak]["median_s"],
                        "s4_router_max_s": fb["router_s4_full_graph"][ak]["max_s"],
                    }
                    for ak in fb["adapters"]
                },
            }

    unified = {
        "schema_version": "exp10.phase2.all_fires.v1",
        "protocol_path": "results_exp10/PROTOCOL_EXP10_PHASE2_ADDENDUM.md",
        "generated_utc": utc_now_iso(),
        "zero_per_fire_router_tuning": True,
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "n_fires": len(fires_table),
        "fire_order": list(ALL_SIX_FIRES),
        "overall_gates": {
            "G1_invariants_all_fires": {
                "pass": g1_all_pass,
                "fifo_violations_total": tot_fifo,
                "max_mass_conservation_rel_err": max_mass_err,
                "monotonicity_violations_total": tot_mono,
                "false_last_exit_lockouts_total": tot_lockouts,
                "van_entrapments_total": tot_van_ent,
                "max_injected_demand_diff": round(max_inj_diff, 6),
            },
            "G2_runtime_1core_all_fires": {
                "pass": g2_all_pass,
                "threshold_s": 10.0,
                "uiseong_43826_edges_highlight": uiseong_g2_summary,
            },
            "G3_cross_fire_gating_safety": {
                "gating_never_increases_civ_entrapment_all_fires": g3_gating_all_safe,
                "s3_beats_s1_and_s2_all_fire_adapters": g3_all_gain_pass,
            },
        },
        "fires": fires_table,
    }
    out_all = RESULTS_EXP10 / "all_fires_summary.json"
    save_json(out_all, unified)
    print(f"\n[Exp 10 Phase 2] Saved unified 6-fire summary -> {out_all}")
    print(
        f"  ALL-6 GATES: G1={g1_all_pass} | G2={g2_all_pass} | "
        f"G3_gate_safe={g3_gating_all_safe} | G3_all_gain={g3_all_gain_pass}"
    )
    return unified


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Experiment 10 Phase 2 multi-biome 6-fire benchmark.")
    parser.add_argument(
        "--fires",
        nargs="+",
        choices=list(PHASE2_FIRES),
        default=list(PHASE2_FIRES),
        help="Subset of remaining Phase 2 fires to execute.",
    )
    parser.add_argument(
        "--aggregate-only",
        action="store_true",
        help="Skip simulations and only rebuild results_exp10/all_fires_summary.json from existing per-fire JSONs.",
    )
    parser.add_argument(
        "--skip-aggregate",
        action="store_true",
        help="Do not build all_fires_summary.json after running a subset.",
    )
    args = parser.parse_args()

    if not args.aggregate_only:
        for fid in args.fires:
            run_single_fire(fid)
    if not args.skip_aggregate:
        build_all_fires_summary()


if __name__ == "__main__":
    main()
