#!/usr/bin/env python3
"""Experiment 13: Unified 7-Fire, 3-Biome Hardened Routing & Exact MILP Rescue Benchmark.

Executes the pre-registered protocol (`results_exp13/PROTOCOL_EXP13_UNIFIED_BENCHMARK.md`)
across all 7 historical wildfires spanning 3 distinct biomes:
  1. camp_fire_2018          (CA montane conifer / chaparral, 14,440 N / 32,722 E)
  2. palisades_2025          (CA coastal chaparral / Santa Ana WUI, 15,052 N / 34,433 E)
  3. eaton_2025              (CA foothill chaparral / Santa Ana WUI, 15,378 N / 35,395 E)
  4. lahaina_2023            (HI coastal C4 grass / downslope wind, West & Central Maui)
  5. uiseong_yeongdeok_2025  (KR temperate mountain Pinus densiflora, 23,158 N / 43,826 E)
  6. uljin_samcheok_2022     (KR coastal mountain Pinus densiflora, 2,454 N / 3,655 E)
  7. gangneung_2023          (KR coastal pine / urban WUI, 1,591 N / 3,033 E)

Evaluates:
  - Up to 3 sensor tiers per fire: `historical_oracle`, `pass4_viirs_polar`, `pass4_geo_m03`
  - Locked Unified Hardened Layer 3 Protocol (`lag_safety_buffer_s = 1800.0`,
    `gate_hold_horizon_s = 300.0`, Bellman Stage B safe-escape potentials, mid-transit CTM
    vehicle cut protection, causal graph-edge burnout cooldown) across `{S1, S2, S3, S4}`
  - Paired unbuffered (`0.0 s`) ablation on `{S3, S4}`
  - Hub-and-Layer Corridor-Lift (`G_lift`, `B = 10` risk buckets) reverse routing, buffered
    backward leave-by frontier, and common-cause corridor cut stranding alerts
  - Exact HiGHS Time-Dependent MILP rescue (`solve_milp_deadline_rescue`) across
    `F in {2, 4, 8}` (`C_van = 8, tau_load = 600 s`) + `verify_td_trips_valid` edge-by-edge
    trip certification + legacy Greedy comparator (`F = 4`)
  - Partial driver compliance sweep `p in {0.25, 0.50, 0.75, 1.00}`
  - Forecast arrival-lag shift robustness `lag_min in {-30, 0, +30}`
  - Dedicated 1-core-pinned Gate `G2` full-graph latency audit across all 7 fires

All traffic, routing, passability, queue, entrapment-exposure, leave-by, and assisted-rescue
metrics are strictly model outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import os

# Strict 1-thread pinning per process BEFORE importing NumPy / SciPy / HiGHS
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
import importlib.util
import json
import math
import pickle
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from pyproj import Transformer

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATA_EXP13 = ROOT / "data_exp13"
RESULTS_EXP13 = ROOT / "results_exp13"
STREAM_CACHE_EXP13 = RESULTS_EXP13 / "_stream_cache"
UTC = timezone.utc
HST = timezone(timedelta(hours=-10))
KST = timezone(timedelta(hours=+9))

TO_UTM04 = Transformer.from_crs(4326, 32604, always_xy=True)
TO_LL04 = Transformer.from_crs(32604, 4326, always_xy=True)

LOCKED_LAG_SAFETY_BUFFER_S = 1800.0
LOCKED_GATE_HOLD_HORIZON_S = 300.0
FLEET_F_SWEEP: tuple[int, ...] = (2, 4, 8)
COMPLIANCE_SWEEP: tuple[float, ...] = (0.25, 0.50, 0.75, 1.00)
LAG_SHIFT_MINUTES: tuple[int, ...] = (-30, 0, +30)

ALL_SEVEN_FIRES: tuple[str, ...] = (
    "camp_fire_2018",
    "palisades_2025",
    "eaton_2025",
    "lahaina_2023",
    "uiseong_yeongdeok_2025",
    "uljin_samcheok_2022",
    "gangneung_2023",
)

PALISADES_FIRE_BBOX = [-118.68, 34.00, -118.42, 34.16]
EATON_FIRE_BBOX = [-118.20, 34.13, -118.00, 34.26]
LAHAINA_FIRE_BBOX = [-156.73, 20.80, -156.59, 20.95]
UISEONG_FIRE_BBOX = [128.50, 36.26, 129.48, 36.66]
ULJIN_FIRE_BBOX = [129.00, 36.92, 129.46, 37.65]
GANGNEUNG_FIRE_BBOX = [128.82, 37.73, 128.95, 37.85]


def _configure_runtime_data_roots() -> Path | None:
    """Remap sibling Mac read-only paths to `WFG_CLOUD_STAGE_DIR` when running on Linux GCP VMs."""
    stage_env = os.environ.get("WFG_CLOUD_STAGE_DIR")
    stage = Path(stage_env) if stage_env else (DATA_EXP13 / "cloud_stage")
    if not stage.exists():
        return None

    import src.data_loader as dl_mod
    import scripts.run_exp6_pass4_v2 as p4v2_mod
    import scripts.run_exp6_pass4_v3 as p4v3_mod
    import scripts.run_exp9_stage2_ca as ca_mod
    import scripts.run_exp10_pilot_camp as camp_mod
    import scripts.run_exp10_multifire as mf_mod

    st_rlf = stage / "wfg-road-lost-first"
    st_swmax = stage / "wfg-software-max"
    st_korea = stage / "wildfireguardian-forecast"
    st_wfdata = stage / "wildfire-data"
    st_sat = stage / "sat_cache"
    st_raw = stage / "exp9_raw"

    if st_rlf.exists() and not ca_mod.WFGRL_ROOT.exists():
        ca_mod.WFGRL_ROOT = st_rlf
        mf_mod.WFGRL_ROOT = st_rlf
        camp_mod.RLF_ROOT = st_rlf
        camp_mod.CAMP_FDCC_CSV = st_rlf / "raw/camp_2018/goes/goes16_fdcc_pixels_bbox.csv"
        camp_mod.CAMP_VIIRS_CSV = st_rlf / "fires/camp_2018/inputs/detections.csv"

    if st_swmax.exists():
        dem_dir = st_swmax / "cache/F1-Da/dem"
        if dem_dir.exists() and not ca_mod.DEM_ROOT.exists():
            ca_mod.DEM_ROOT = dem_dir
            mf_mod.DEM_ROOT = dem_dir
        c_dem = dem_dir / "camp_2018_dem.npz"
        if c_dem.exists() and not p4v3_mod.CAMP_DEM_PATH.exists():
            p4v3_mod.CAMP_DEM_PATH = c_dem
            camp_mod.CAMP_DEM_PATH = c_dem
            p4v3_mod.CampCopernicusDEM.__init__.__defaults__ = (c_dem,)
        c_wind = st_swmax / "cache/F-b/wind/rlf_camp_2018.json"
        if c_wind.exists() and not p4v2_mod.CAMP_WIND_PATH.exists():
            p4v2_mod.CAMP_WIND_PATH = c_wind
            p4v2_mod.CampWindLookup.__init__.__defaults__ = (c_wind,)

    if st_korea.exists() and not dl_mod.WFG_REPO.exists():
        dl_mod.WFG_REPO = st_korea
        p4v2_mod.KOREA_ROOT = st_korea
        p4v2_mod.KOREA_DISCS_PATH = st_korea / "research/kcf-replay/fire_discs.json"
        p4v2_mod.KOREA_KMA_PATH = st_korea / "research/kcf-gust/work/kma_asos_hourly.json"
        p4v2_mod.KOREA_TERRAIN_PATH = st_korea / "planner/public/kcf-scene/data/terrain.js"
        p4v2_mod.KOREA_ROADNAMES_PATH = st_korea / "research/kcf-defend/roadnames.json"
        p4v2_mod.KOREA_VALIDATION_JSON = st_korea / "research/kcf-roadcut/validation.json"
        p4v3_mod.KOREA_KMA_PATH = p4v2_mod.KOREA_KMA_PATH
        p4v2_mod.KoreaTerrainDEM.__init__.__defaults__ = (p4v2_mod.KOREA_TERRAIN_PATH, 12)
        p4v2_mod.KoreaKMAWind.__init__.__defaults__ = (p4v2_mod.KOREA_KMA_PATH,)
        p4v3_mod.KoreaKMAWindV3.__init__.__defaults__ = (
            p4v2_mod.KOREA_KMA_PATH,
            p4v3_mod.EXACT_KMA_STATIONS_LL,
        )
        mf_mod.KOREA_ROOT = st_korea
        mf_mod.KOREA_ROADNAMES_PATH = p4v2_mod.KOREA_ROADNAMES_PATH

    if st_wfdata.exists() and not dl_mod.WILDFIRE_DATA.exists():
        dl_mod.WILDFIRE_DATA = st_wfdata

    if st_sat.exists():
        mf_mod.SAT_CACHE_ROOTS = (DATA_EXP13 / "sat_cache", st_sat) + tuple(mf_mod.SAT_CACHE_ROOTS)
        camp_mod.SAT_CACHE_CANDIDATES = (st_sat / "camp_2018",) + tuple(camp_mod.SAT_CACHE_CANDIDATES)
    else:
        mf_mod.SAT_CACHE_ROOTS = (DATA_EXP13 / "sat_cache",) + tuple(mf_mod.SAT_CACHE_ROOTS)

    if st_raw.exists():
        mf_mod.EXP9_RAW_ROOTS = (st_raw,) + tuple(mf_mod.EXP9_RAW_ROOTS)

    return stage


_ACTIVE_STAGE = _configure_runtime_data_roots()

from scripts.run_exp6_pass4_v2 import CampWindLookup  # noqa: E402
from scripts.run_exp6_pass4_v3 import CampCopernicusDEM  # noqa: E402
from scripts.run_exp9_stage1_camp import build_camp_corridors  # noqa: E402
from scripts.run_exp9_stage2_ca import TO_LL11, TO_UTM11, parse_utc  # noqa: E402
from scripts.run_exp9_stage3bc_korea import SPECS as KR_EXP9_SPECS, TO_5179, TO_LL5179, ERA5WindKST, load_firms_viirs_csv, parse_kst  # noqa: E402
from scripts.run_exp10_multifire import (  # noqa: E402
    MODEL_OUTPUT_DISCLAIMER,
    load_korea_exp9_fire_bundle,
    load_la_fire_bundle,
    load_uiseong_fire_bundle,
    make_frozen_router_config,
)
from scripts.run_exp10_pilot_camp import (  # noqa: E402
    CAMP_DEMO_PATH,
    ISSUE_PST_OFFSET_S,
    ISSUE_UTC_S,
    TO_LL10,
    TO_UTM10,
    load_camp_m03_satellite_inputs,
)
from scripts.run_exp10_stress_tests import perturb_p1_time_shift  # noqa: E402
from src.corridor_lift_router import (  # noqa: E402
    CorridorLiftConfig,
    bucket_layered_backward_leave_by,
    bucket_layered_reverse_routing_tree,
    build_corridor_lifted_graph,
    detect_corridor_cut_stranding,
    run_partial_compliance_simulation,
)
from src.data_loader import RealSnapshot, load_camp_fire_snapshot  # noqa: E402
from src.dynamic_router import (  # noqa: E402
    AssistedRescueResult,
    DynamicEvacuationRouter,
    ExitCorridor,
    RouterConfig,
    StrategySimulationResult,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
    solve_milp_deadline_rescue,
)
from src.exp9_common import evaluate_corridor_td_travel, save_json, shortest_free_path, utc_now_iso  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.fleet_milp import verify_td_trips_valid  # noqa: E402
from src.hazard_interface import (  # noqa: E402
    EXP8_CALIBRATED_SPOTTING_CFG,
    EdgeHazardState,
    HistoricalOracleAdapter,
    PASS4G4SpottingAdapter,
    count_monotonicity_violations,
)
from src.lahaina_loader import LAHAINA_FIRE_ANCHORS, load_lahaina_snapshot  # noqa: E402
from src.real_demographics_us import apply_census_overlay_to_snapshot  # noqa: E402
from src.satellite_uncertainty import GEO_R_PIX_M  # noqa: E402


def _load_sat_layers():
    path = ROOT / "results_sat_ablation" / "scripts" / "sat_layers.py"
    spec = importlib.util.spec_from_file_location("exp13_sat_layers", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _find_sat_dir_any(fire_keys: Sequence[str]) -> Path | None:
    import scripts.run_exp10_multifire as mf_mod

    roots = (
        DATA_EXP13 / "sat_cache",
        ROOT / "results_sat_ablation" / "sat_cache",
        *mf_mod.SAT_CACHE_ROOTS,
    )
    for fk in fire_keys:
        for r in roots:
            d = r / fk
            if d.exists() and any(d.glob("*.npz")):
                return d
    return None


def make_exp13_locked_router_config(*, t_mob_s: int, occupancy: float) -> RouterConfig:
    """Return the locked Experiment 13 hardened RouterConfig (zero per-fire tuning)."""
    base = make_frozen_router_config(t_mob_s=t_mob_s, occupancy=occupancy)
    return dataclasses.replace(
        base,
        lag_safety_buffer_s=LOCKED_LAG_SAFETY_BUFFER_S,
        gate_hold_horizon_s=LOCKED_GATE_HOLD_HORIZON_S,
    )


# ---------------------------------------------------------------------------
# 1. Unified 7-Fire x 3-Tier Bundle Builders
# ---------------------------------------------------------------------------

def load_exp13_camp_bundle() -> dict[str, Any]:
    import scripts.run_exp10_pilot_camp as camp_mod

    snap_base = load_camp_fire_snapshot("08:00", H=8 * 3600, tau_load=600)
    demo = json.loads(CAMP_DEMO_PATH.read_text(encoding="utf-8"))
    mapping = demo["mapping_2018_acs"]
    snap, vpop = apply_census_overlay_to_snapshot(snap_base, mapping)
    g = snap.graph

    po = mapping["per_origin"]
    vuln_by_node = {
        nid: {
            "elderly_65_plus": float(po.get(vm.place_id, {}).get("elderly_65_plus", vm.residents65)),
            "disability_pop": float(po.get(vm.place_id, {}).get("disability_pop", 0.0)),
            "zero_vehicle_households": float(po.get(vm.place_id, {}).get("zero_vehicle_households", 0.0)),
        }
        for nid, vm in snap.village_meta.items()
    }
    corridor_paths, _ = build_camp_corridors(snap)
    key_corridors = {
        k: corridor_paths.get(k, [])
        for k in (
            "Skyway_full",
            "Clark_Rd_full",
            "Pentz_Rd_full",
            "Neal_Rd_full",
            "Clark_Wagstaff_to_Skyway_Neal_TD058",
        )
    }

    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g, source_label="nist_tn2135_2252_rbf_camp_0800pst", use_burnout=True
    )

    # Tier 2: Polar VIIRS 375 m only (without GOES-16 5-min L1* or L2*)
    import scripts.run_exp6_pass4_v2 as p4v2_mod

    wind = CampWindLookup(p4v2_mod.CAMP_WIND_PATH)
    dem = CampCopernicusDEM(camp_mod.CAMP_DEM_PATH)
    t_min_utc = ISSUE_UTC_S - 6.0 * 3600.0
    t_max_utc = ISSUE_UTC_S + 9.0 * 3600.0
    v_xs, v_ys, v_ts, v_rads = [], [], [], []
    with open(camp_mod.CAMP_VIIRS_CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            tu = datetime.fromisoformat(r["acq_utc"].strip().replace("Z", "+00:00")).timestamp()
            if t_min_utc <= tu <= t_max_utc:
                x, y = TO_UTM10.transform(float(r["lon"]), float(r["lat"]))
                v_xs.append(x)
                v_ys.append(y)
                v_ts.append(tu - ISSUE_UTC_S)
                v_rads.append(375.0)
    v_xy = np.column_stack([v_xs, v_ys]).astype(float) if v_xs else np.zeros((0, 2), dtype=float)
    v_el = dem.elev_array_utm(v_xy) if len(v_xs) > 0 else np.zeros((0,), dtype=float)

    viirs_adapter = PASS4G4SpottingAdapter(
        fire_xy=v_xy,
        fire_t_s=np.asarray(v_ts, dtype=float),
        fire_radius_m=np.asarray(v_rads, dtype=float),
        fire_elev_m=v_el,
        wind_fn=lambda t_s: wind.at(ISSUE_PST_OFFSET_S + t_s),
        dem=lambda x, y: dem.elev_and_slope_pct_utm(x, y),
        l2_layer=None,
        xy_to_lonlat=lambda x, y: TO_LL10.transform(x, y),
        epoch_utc_s=ISSUE_UTC_S,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": 15.0},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class="chaparral_shrub",
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(g.H),
    )

    # Tier 3: Full Geostationary M03 [L1*+L2*] (GOES-16 5-min + FDCC + VIIRS + L2* moisture)
    m03 = load_camp_m03_satellite_inputs()
    geo_adapter = PASS4G4SpottingAdapter(
        fire_xy=m03["fire_xy"],
        fire_t_s=m03["fire_t_s"],
        fire_radius_m=m03["fire_radius_m"],
        fire_elev_m=m03["fire_elev_m"],
        wind_fn=lambda t_s: m03["wind"].at(ISSUE_PST_OFFSET_S + t_s),
        dem=lambda x, y: m03["dem"].elev_and_slope_pct_utm(x, y),
        l2_layer=m03["l2_layer"],
        xy_to_lonlat=lambda x, y: TO_LL10.transform(x, y),
        epoch_utc_s=ISSUE_UTC_S,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": 15.0},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class="chaparral_shrub",
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(g.H),
    )

    tot = mapping["totals"]
    return {
        "fire_id": "camp_fire_2018",
        "display_name": "Camp Fire 2018 (Paradise / Magalia / Concow, CA)",
        "region": "CA",
        "biome": "Montane conifer / foothill chaparral",
        "snapshot_label": "2018-11-08 08:00 PST (H = 8 h, vh = 15.0 m)",
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "corridor_paths": key_corridors,
        "t_mob_s": 3600,
        "occupancy": 1.8,
        "vh_default_m": 15.0,
        "demographics_overlay": {
            "is_real_data": True,
            "source": demo["acs2018_source"],
            "n_origins": len(snap.village_meta),
            "n_shelters": len(snap.task.shelters),
            "pop_total": round(float(tot["pop_total"]), 2),
            "elderly_65_plus": round(float(tot["elderly_65_plus"]), 2),
            "disability_pop": round(float(tot["disability_pop"]), 2),
            "zero_vehicle_households": round(float(tot["zero_vehicle_households"]), 2),
            "assisted_pickup_demand_residents": int(tot["assisted_pickup_demand_residents"]),
        },
        "adapters": {
            "historical_oracle": oracle_adapter,
            "pass4_viirs_polar": viirs_adapter,
            "pass4_geo_m03": geo_adapter,
        },
        "sensor_provenance": {
            "viirs_count": len(v_ts),
            "m03": m03["provenance"],
            "geo_upgrade_available": bool(m03["provenance"]["l1_loaded"]),
        },
    }


def load_exp13_la_bundle(fire_id: str) -> dict[str, Any]:
    """Load Palisades 2025 or Eaton 2025 with BOTH polar VIIRS tier and GOES-18 M03 tier."""
    import scripts.run_exp9_stage2_ca as ca_mod

    base = load_la_fire_bundle(fire_id)
    snap: RealSnapshot = base["snap"]
    g = snap.graph
    spec = ca_mod.FIRE_SPECS[fire_id]
    sim_epoch = parse_utc(spec["sim_start_utc"]).timestamp()
    H = int(spec["horizon_s"])
    dem_tuple = ca_mod.load_dem_npz(ca_mod.DEM_ROOT / spec["dem_file"])
    era5_json = json.loads((ROOT / "data_exp9" / fire_id / "era5_hourly.json").read_text(encoding="utf-8"))
    wind = ca_mod.ERA5WindLookup(era5_json)

    def _dem_xy(x: float, y: float) -> tuple[float | None, float]:
        lo, la = TO_LL11.transform(x, y)
        return ca_mod.dem_elev_slope_ll(dem_tuple, lo, la)

    # Extract polar-only fire stream (VIIRS + causal cell_bounds / agency points)
    fire_dir = ca_mod.WFGRL_ROOT / "fires" / fire_id
    t0_epoch = parse_utc(spec["t0_utc"]).timestamp()
    p_xy: list[tuple[float, float]] = []
    p_t: list[float] = []
    p_r: list[float] = []
    p_el: list[float] = []
    n_viirs = 0

    with open(fire_dir / "inputs/detections.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            tu = parse_utc(r["acq_utc"]).timestamp()
            if sim_epoch - 6 * 3600 <= tu <= sim_epoch + H + 3600:
                lo, la = float(r["lon"]), float(r["lat"])
                x, y = TO_UTM11.transform(lo, la)
                el, _ = ca_mod.dem_elev_slope_ll(dem_tuple, lo, la)
                p_xy.append((x, y))
                p_t.append(tu - sim_epoch)
                p_r.append(187.5)
                p_el.append(el if el is not None else float("nan"))
                n_viirs += 1

    with open(fire_dir / "out/cell_bounds.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["U_s"]:
                tu = t0_epoch + float(r["U_s"])
                if sim_epoch - 6 * 3600 <= tu <= sim_epoch + H + 3600:
                    cx, cy = float(r["cx"]), float(r["cy"])
                    lo, la = TO_LL11.transform(cx, cy)
                    el, _ = ca_mod.dem_elev_slope_ll(dem_tuple, lo, la)
                    p_xy.append((cx, cy))
                    p_t.append(tu - sim_epoch)
                    p_r.append(187.5)
                    p_el.append(el if el is not None else float("nan"))

    pts_csv = fire_dir / "inputs/points.csv"
    if pts_csv.exists():
        with open(pts_csv, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                ts_s = r.get("t_utc") or r.get("time_utc") or r.get("acq_utc")
                if not ts_s:
                    continue
                try:
                    tu = parse_utc(ts_s).timestamp()
                    lo, la = float(r["lon"]), float(r["lat"])
                except Exception:
                    continue
                if sim_epoch - 6 * 3600 <= tu <= sim_epoch + H + 3600:
                    x, y = TO_UTM11.transform(lo, la)
                    el, _ = ca_mod.dem_elev_slope_ll(dem_tuple, lo, la)
                    p_xy.append((x, y))
                    p_t.append(tu - sim_epoch)
                    p_r.append(187.5)
                    p_el.append(el if el is not None else float("nan"))

    viirs_adapter = PASS4G4SpottingAdapter(
        fire_xy=np.asarray(p_xy, dtype=float) if p_xy else np.zeros((0, 2), dtype=float),
        fire_t_s=np.asarray(p_t, dtype=float),
        fire_radius_m=np.asarray(p_r, dtype=float),
        fire_elev_m=np.asarray(p_el, dtype=float),
        wind_fn=lambda t_s: wind.at(sim_epoch + t_s, use_gust=True),
        dem=_dem_xy,
        l2_layer=None,
        xy_to_lonlat=lambda x, y: TO_LL11.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": 4.0},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class="chaparral_shrub",
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(H),
    )

    # Tier 3: Geostationary GOES-18 M03 [L1*+L2*] (Eaton 1-min FDCM2/FDCC or Palisades Step 0 5-min CMI)
    sat = _load_sat_layers()
    sat_dir = _find_sat_dir_any([fire_id])
    g_xy = list(p_xy)
    g_t = list(p_t)
    g_r = list(p_r)
    g_el = list(p_el)
    n_geo_l1 = 0
    l2_layer = None
    bbox = EATON_FIRE_BBOX if fire_id == "eaton_2025" else PALISADES_FIRE_BBOX

    if sat_dir is not None:
        p_radc = sat_dir / "l1_goes18_radc_5min.npz"
        if p_radc.exists():
            alo, ala, atu, _ = sat.detect_l1_mir_tir_anomalies(
                p_radc, tz_offset_hours=-8.0, inner_bbox=bbox
            )
            if len(atu) > 0:
                xs_g, ys_g = TO_UTM11.transform(alo, ala)
                for xi, yi, loi, lai, tui in zip(
                    np.asarray(xs_g).tolist(),
                    np.asarray(ys_g).tolist(),
                    alo.tolist(),
                    ala.tolist(),
                    atu.tolist(),
                ):
                    if sim_epoch - 6 * 3600 <= tui <= sim_epoch + H + 3600:
                        el, _ = ca_mod.dem_elev_slope_ll(dem_tuple, loi, lai)
                        g_xy.append((float(xi), float(yi)))
                        g_t.append(float(tui - sim_epoch))
                        g_r.append(float(GEO_R_PIX_M))
                        g_el.append(el if el is not None else float("nan"))
                        n_geo_l1 += 1

        w, s_b, e_b, n_b = bbox
        for npz_name in ("base_goes18_fdcc.npz", "l1_goes18_fdcm2_1min.npz"):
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
                    el, _ = ca_mod.dem_elev_slope_ll(dem_tuple, loi, lai)
                    g_xy.append((float(xi), float(yi)))
                    g_t.append(float(tui - sim_epoch))
                    g_r.append(float(GEO_R_PIX_M))
                    g_el.append(el if el is not None else float("nan"))
                    n_geo_l1 += 1

        if (sat_dir / "l2_era5_hourly.npz").exists():
            l2_layer = sat.L2MoistureLayer(sat_dir)

    adapters: dict[str, Any] = {
        "historical_oracle": base["oracle_adapter"],
        "pass4_viirs_polar": viirs_adapter,
    }
    has_geo = (n_geo_l1 > 0) or (l2_layer is not None)
    if has_geo:
        adapters["pass4_geo_m03"] = PASS4G4SpottingAdapter(
            fire_xy=np.asarray(g_xy, dtype=float) if g_xy else np.zeros((0, 2), dtype=float),
            fire_t_s=np.asarray(g_t, dtype=float),
            fire_radius_m=np.asarray(g_r, dtype=float),
            fire_elev_m=np.asarray(g_el, dtype=float),
            wind_fn=lambda t_s: wind.at(sim_epoch + t_s, use_gust=True),
            dem=_dem_xy,
            l2_layer=l2_layer,
            xy_to_lonlat=lambda x, y: TO_LL11.transform(x, y),
            epoch_utc_s=sim_epoch,
            upstream_mode="wind_ellipse",
            g4_overrides={"vh_default_m": 4.0},
            spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
            spotting_dt_s=1800.0,
            fuel_class="chaparral_shrub",
            spatial_cell_m=250.0,
            max_hazard_range_m=12000.0,
            horizon_s=float(H),
        )

    return {
        "fire_id": fire_id,
        "display_name": base["display_name"],
        "region": base["region"],
        "biome": base["biome"],
        "snapshot_label": base["snapshot_label"],
        "snap": snap,
        "vpop": base["vpop"],
        "vuln_by_node": base["vuln_by_node"],
        "corridor_paths": base["corridor_paths"],
        "t_mob_s": base["t_mob_s"],
        "occupancy": base["occupancy"],
        "vh_default_m": base["vh_default_m"],
        "demographics_overlay": base["demographics_overlay"],
        "adapters": adapters,
        "sensor_provenance": {
            "viirs_count": n_viirs,
            "geo_l1_detections": n_geo_l1,
            "l2_loaded": l2_layer is not None,
            "geo_upgrade_available": has_geo,
            "sat_dir": str(sat_dir) if sat_dir else None,
        },
    }


def load_exp13_lahaina_bundle() -> dict[str, Any]:
    """Load Fire #4: 8 August 2023 Lahaina, Maui (3rd Biome: Tropical C4 Grass + Downslope Wind)."""
    snap_base = load_lahaina_snapshot("15:00", H=8 * 3600, tau_load=600)
    demo_path = DATA_EXP13 / "lahaina_2023" / "lahaina_2023_demographics_mapped.json"

    if demo_path.exists():
        demo = json.loads(demo_path.read_text(encoding="utf-8"))
        mapping = demo["mapping_acs"]
        snap, vpop = apply_census_overlay_to_snapshot(snap_base, mapping)
        po = mapping["per_origin"]
        tot = mapping["totals"]
        vuln_by_node = {
            nid: {
                "elderly_65_plus": float(po.get(vm.place_id, {}).get("elderly_65_plus", vm.residents65)),
                "disability_pop": float(po.get(vm.place_id, {}).get("disability_pop", 0.0)),
                "zero_vehicle_households": float(po.get(vm.place_id, {}).get("zero_vehicle_households", 0.0)),
            }
            for nid, vm in snap.village_meta.items()
        }
        demo_meta = {
            "is_real_data": True,
            "source": demo["acs_source"],
            "acs_vintage": demo["acs_vintage"],
            "n_origins": len(snap.village_meta),
            "n_shelters": len(snap.task.shelters),
            "pop_total": round(float(tot["pop_total"]), 2),
            "elderly_65_plus": round(float(tot["elderly_65_plus"]), 2),
            "disability_pop": round(float(tot["disability_pop"]), 2),
            "zero_vehicle_households": round(float(tot["zero_vehicle_households"]), 2),
            "assisted_pickup_demand_residents": int(tot["assisted_pickup_demand_residents"]),
        }
    else:
        snap = snap_base
        vpop = {nid: float(vm.pop_total) for nid, vm in snap.village_meta.items()}
        vuln_by_node = {
            nid: {
                "elderly_65_plus": float(vm.residents65),
                "disability_pop": 0.0,
                "zero_vehicle_households": 0.0,
            }
            for nid, vm in snap.village_meta.items()
        }
        demo_meta = {
            "is_real_data": True,
            "source": "US Census 2020 Lahaina CDP (12,702) + adjacent West Maui evacuation corridor",
            "n_origins": len(snap.village_meta),
            "n_shelters": len(snap.task.shelters),
            "pop_total": round(float(sum(vpop.values())), 2),
            "elderly_65_plus": round(float(sum(vm.residents65 for vm in snap.village_meta.values())), 2),
            "disability_pop": None,
            "zero_vehicle_households": None,
            "assisted_pickup_demand_residents": int(sum(vm.demand_residents for vm in snap.village_meta.values())),
        }

    g = snap.graph
    node_xy = list(g.node_xy) if g.node_xy else [(0.0, 0.0)] * g.n_nodes

    def _near(lon: float, lat: float) -> int:
        tx, ty = TO_UTM04.transform(lon, lat)
        return min(range(len(node_xy)), key=lambda i: (node_xy[i][0] - tx) ** 2 + (node_xy[i][1] - ty) ** 2)

    corridor_paths: dict[str, list[int]] = {}
    for cname, (lo1, la1), (lo2, la2), prefs in (
        ("Honoapiilani_Hwy_NB", (-156.6770, 20.8775), (-156.6865, 20.9545), ("honoapiilani",)),
        ("Honoapiilani_Hwy_SB", (-156.6753, 20.8758), (-156.5036, 20.7969), ("honoapiilani",)),
        ("Lahaina_Bypass_SB", (-156.6780, 20.8850), (-156.6580, 20.8520), ("lahaina bypass",)),
        ("Front_St_NB", (-156.6777, 20.8718), (-156.6840, 20.8895), ("front",)),
    ):
        edges, _, _ = shortest_free_path(g, _near(lo1, la1), _near(lo2, la2), preferred_name_substrs=prefs, off_name_penalty=2.0)
        corridor_paths[cname] = edges

    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g, source_label="fsri_phase1_mfd_rbf_lahaina_1500hst", use_burnout=True
    )

    # 2023-08-08 15:00 HST = 2023-08-09 01:00 UTC
    sim_epoch = datetime(2023, 8, 9, 1, 0, tzinfo=UTC).timestamp()
    t0_hst_day_epoch = datetime(2023, 8, 8, 0, 0, tzinfo=HST).timestamp()
    sat = _load_sat_layers()
    sat_dir = _find_sat_dir_any(["lahaina_2023"])

    copdem = sat.CopDEM30(sat_dir / "base_copdem30.npz") if (sat_dir and (sat_dir / "base_copdem30.npz").exists()) else None

    def _dem_04(x: float, y: float) -> tuple[float | None, float]:
        if copdem is None:
            return None, 0.0
        lo, la = TO_LL04.transform(x, y)
        return copdem.elev_and_slope_pct(lo, la)

    # Hurricane Dora ENE-to-WSW downslope gusts (blowing FROM 65 deg ENE at 28.5 m/s)
    def _wind_fn(_t_s: float) -> tuple[float, float]:
        return 28.5, 65.0

    # Tier 2: Non-geostationary causal baseline (documented causal FSRI/MFD ground timeline anchors)
    a_xy, a_t, a_r, a_el = [], [], [], []
    for anc in LAHAINA_FIRE_ANCHORS:
        tu = t0_hst_day_epoch + float(anc["t_min_hst"]) * 60.0
        ax, ay = TO_UTM04.transform(float(anc["lon"]), float(anc["lat"]))
        el = copdem.elev_m(float(anc["lon"]), float(anc["lat"])) if copdem else None
        a_xy.append((float(ax), float(ay)))
        a_t.append(float(tu - sim_epoch))
        a_r.append(150.0)
        a_el.append(el if el is not None else float("nan"))

    polar_adapter = PASS4G4SpottingAdapter(
        fire_xy=np.asarray(a_xy, dtype=float),
        fire_t_s=np.asarray(a_t, dtype=float),
        fire_radius_m=np.asarray(a_r, dtype=float),
        fire_elev_m=np.asarray(a_el, dtype=float) if copdem else None,
        wind_fn=_wind_fn,
        dem=_dem_04 if copdem else None,
        l2_layer=None,
        xy_to_lonlat=lambda x, y: TO_LL04.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": 2.0},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class="chaparral_shrub",
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(g.H),
    )

    # Tier 3: GOES-18 5-min C07/C14 L1* + FDCC + L2* moisture + CopDEM30
    g_xy = list(a_xy[:2])  # Strictly pre-15:05 ignition seeds + live GOES-18 geostationary feed
    g_t = list(a_t[:2])
    g_r = list(a_r[:2])
    g_el = list(a_el[:2])
    n_geo_l1 = 0
    l2_layer = None
    if sat_dir is not None:
        p_radc = sat_dir / "l1_goes18_radc_5min.npz"
        if p_radc.exists():
            alo, ala, atu, _ = sat.detect_l1_mir_tir_anomalies(
                p_radc, tz_offset_hours=-10.0, inner_bbox=LAHAINA_FIRE_BBOX
            )
            if len(atu) > 0:
                xs_g, ys_g = TO_UTM04.transform(alo, ala)
                for xi, yi, loi, lai, tui in zip(
                    np.asarray(xs_g).tolist(),
                    np.asarray(ys_g).tolist(),
                    alo.tolist(),
                    ala.tolist(),
                    atu.tolist(),
                ):
                    if sim_epoch - 3600 <= tui <= sim_epoch + g.H + 3600:
                        el = copdem.elev_m(loi, lai) if copdem else None
                        g_xy.append((float(xi), float(yi)))
                        g_t.append(float(tui - sim_epoch))
                        g_r.append(float(GEO_R_PIX_M))
                        g_el.append(el if el is not None else float("nan"))
                        n_geo_l1 += 1
        p_fdcc = sat_dir / "base_goes18_fdcc.npz"
        if p_fdcc.exists():
            with np.load(p_fdcc) as d:
                lo_a = np.asarray(d["lon"], dtype=float)
                la_a = np.asarray(d["lat"], dtype=float)
                tu_a = np.asarray(d["t_end_utc_s"], dtype=float)
                mk_a = np.asarray(d["mask"], dtype=np.int32)
            w, s_b, e_b, n_b = LAHAINA_FIRE_BBOX
            keep = (
                (lo_a >= w) & (lo_a <= e_b) & (la_a >= s_b) & (la_a <= n_b)
                & (tu_a >= sim_epoch - 3600) & (tu_a <= sim_epoch + g.H + 3600)
                & np.isin(mk_a, list(sat.KEEP_STD | sat.KEEP_LOW))
            )
            if np.any(keep):
                xs_g, ys_g = TO_UTM04.transform(lo_a[keep], la_a[keep])
                for xi, yi, loi, lai, tui in zip(
                    np.asarray(xs_g).tolist(),
                    np.asarray(ys_g).tolist(),
                    lo_a[keep].tolist(),
                    la_a[keep].tolist(),
                    tu_a[keep].tolist(),
                ):
                    el = copdem.elev_m(loi, lai) if copdem else None
                    g_xy.append((float(xi), float(yi)))
                    g_t.append(float(tui - sim_epoch))
                    g_r.append(float(GEO_R_PIX_M))
                    g_el.append(el if el is not None else float("nan"))
                    n_geo_l1 += 1
        if (sat_dir / "l2_era5_hourly.npz").exists():
            l2_layer = sat.L2MoistureLayer(sat_dir)

    adapters: dict[str, Any] = {
        "historical_oracle": oracle_adapter,
        "pass4_viirs_polar": polar_adapter,
    }
    has_geo = (n_geo_l1 > 0) or (l2_layer is not None)
    if has_geo:
        adapters["pass4_geo_m03"] = PASS4G4SpottingAdapter(
            fire_xy=np.asarray(g_xy, dtype=float),
            fire_t_s=np.asarray(g_t, dtype=float),
            fire_radius_m=np.asarray(g_r, dtype=float),
            fire_elev_m=np.asarray(g_el, dtype=float) if copdem else None,
            wind_fn=_wind_fn,
            dem=_dem_04 if copdem else None,
            l2_layer=l2_layer,
            xy_to_lonlat=lambda x, y: TO_LL04.transform(x, y),
            epoch_utc_s=sim_epoch,
            upstream_mode="wind_ellipse",
            g4_overrides={"vh_default_m": 2.0},
            spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
            spotting_dt_s=1800.0,
            fuel_class="chaparral_shrub",
            spatial_cell_m=250.0,
            max_hazard_range_m=12000.0,
            horizon_s=float(g.H),
        )

    return {
        "fire_id": "lahaina_2023",
        "display_name": "Lahaina Fire 2023 (West Maui, HI)",
        "region": "HI",
        "biome": "Tropical C4 non-native grass / downslope wind WUI",
        "snapshot_label": "2023-08-08 15:00 HST (H = 8 h, vh = 2.0 m)",
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "corridor_paths": corridor_paths,
        "t_mob_s": 3600,
        "occupancy": 2.2,
        "vh_default_m": 2.0,
        "demographics_overlay": demo_meta,
        "adapters": adapters,
        "sensor_provenance": {
            "fsri_anchors": len(a_t),
            "goes18_l1_detections": n_geo_l1,
            "l2_loaded": l2_layer is not None,
            "copdem30_loaded": copdem is not None,
            "geo_upgrade_available": has_geo,
        },
    }


def load_exp13_uiseong_bundle() -> dict[str, Any]:
    """Load Fire #5: Uiseong-Andong & Yeongdeok 2025 (43,826 edges) across all 3 tiers."""
    import scripts.run_exp6_pass4_v2 as p4v2_mod
    import scripts.run_exp6_pass4_v3 as p4v3_mod

    base = load_uiseong_fire_bundle()
    snap: RealSnapshot = base["snap"]
    g = snap.graph
    korea = p4v2_mod.load_korea_dataset()
    kma = p4v3_mod.KoreaKMAWindV3()
    dem = p4v2_mod.KoreaTerrainDEM()
    sim_epoch = datetime(2025, 3, 25, 5, 0, tzinfo=UTC).timestamp()
    H = int(g.H)

    d_xy = np.asarray(korea["disc_xy"], dtype=float)
    d_t = np.asarray(korea["disc_t_s"], dtype=float)
    d_rad = np.asarray(korea["disc_rad"], dtype=float)
    d_el = np.asarray(korea["disc_elev"], dtype=float)
    keep_polar = (d_t >= sim_epoch - 6 * 3600) & (d_t <= sim_epoch + H + 3600) & (d_rad <= 500.0)

    def _dem_5179(x: float, y: float) -> tuple[float | None, float]:
        lo, la = TO_LL5179.transform(x, y)
        return dem.elev_and_slope_pct(lo, la)

    ref_xy = snap.fire_head_xy

    def _wind_fn(t_s: float) -> tuple[float, float]:
        ws, wd, _ = kma.at(sim_epoch + float(t_s), ref_xy, mode="gust")
        return float(ws), float(wd)

    viirs_adapter = PASS4G4SpottingAdapter(
        fire_xy=d_xy[keep_polar],
        fire_t_s=d_t[keep_polar] - sim_epoch,
        fire_radius_m=d_rad[keep_polar],
        fire_elev_m=d_el[keep_polar],
        wind_fn=_wind_fn,
        dem=_dem_5179,
        l2_layer=None,
        xy_to_lonlat=lambda x, y: TO_LL5179.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": 15.0},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class="korean_pinus_densiflora",
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(H),
    )

    return {
        "fire_id": "uiseong_yeongdeok_2025",
        "display_name": base["display_name"],
        "region": base["region"],
        "biome": base["biome"],
        "snapshot_label": base["snapshot_label"],
        "snap": snap,
        "vpop": base["vpop"],
        "vuln_by_node": base["vuln_by_node"],
        "corridor_paths": base["corridor_paths"],
        "t_mob_s": base["t_mob_s"],
        "occupancy": base["occupancy"],
        "vh_default_m": base["vh_default_m"],
        "demographics_overlay": base["demographics_overlay"],
        "adapters": {
            "historical_oracle": base["oracle_adapter"],
            "pass4_viirs_polar": viirs_adapter,
            "pass4_geo_m03": base["pass4_adapter"],
        },
        "sensor_provenance": {
            "polar_viirs_sub500m_discs": int(np.sum(keep_polar)),
            "m03": base["fire_inputs_provenance"],
            "geo_upgrade_available": bool(base["fire_inputs_provenance"].get("l1_loaded")),
        },
    }


def load_exp13_korea_coastal_bundle(fire_id: str) -> dict[str, Any]:
    """Load Fires #6 & #7 (Uljin-Samcheok 2022 & Gangneung 2023) with Step 0 CopDEM30 & GK-2A M03."""
    base = load_korea_exp9_fire_bundle(fire_id)
    snap: RealSnapshot = base["snap"]
    g = snap.graph
    spec = KR_EXP9_SPECS[fire_id]
    sim_epoch = parse_kst(spec["sim_start_kst"]).timestamp()
    H = int(spec["horizon_s"])
    era5_json = json.loads((ROOT / "data_exp9" / fire_id / "era5_hourly.json").read_text(encoding="utf-8"))
    wind = ERA5WindKST(era5_json)

    f_xy, f_t, f_r = load_firms_viirs_csv(ROOT / spec["firms_csv"])
    ign_xy, ign_t, ign_r = [], [], []
    for lo, la, tkst, _ in spec["ignitions"]:
        x, y = TO_5179.transform(lo, la)
        ign_xy.append((x, y))
        ign_t.append(parse_kst(tkst).timestamp())
        ign_r.append(150.0)
    p_xy = np.vstack([f_xy, np.asarray(ign_xy, dtype=float)]) if len(f_t) > 0 else np.asarray(ign_xy, dtype=float)
    p_t = np.concatenate([f_t, np.asarray(ign_t, dtype=float)]) if len(f_t) > 0 else np.asarray(ign_t, dtype=float)
    p_r = np.concatenate([f_r, np.asarray(ign_r, dtype=float)]) if len(f_t) > 0 else np.asarray(ign_r, dtype=float)

    sat = _load_sat_layers()
    sat_dir = _find_sat_dir_any([fire_id])
    copdem = sat.CopDEM30(sat_dir / "base_copdem30.npz") if (sat_dir and (sat_dir / "base_copdem30.npz").exists()) else None

    def _dem_5179(x: float, y: float) -> tuple[float | None, float]:
        if copdem is None:
            return None, 0.0
        lo, la = TO_LL5179.transform(x, y)
        return copdem.elev_and_slope_pct(lo, la)

    p_el = None
    if copdem is not None and len(p_t) > 0:
        els = []
        for fx, fy in p_xy:
            lo, la = TO_LL5179.transform(float(fx), float(fy))
            ev = copdem.elev_m(lo, la)
            els.append(ev if ev is not None else float("nan"))
        p_el = np.asarray(els, dtype=float)

    viirs_adapter = PASS4G4SpottingAdapter(
        fire_xy=p_xy,
        fire_t_s=p_t - sim_epoch,
        fire_radius_m=p_r,
        fire_elev_m=p_el,
        wind_fn=lambda t_s: wind.at(sim_epoch + t_s, use_gust=True),
        dem=_dem_5179 if copdem is not None else None,
        l2_layer=None,
        xy_to_lonlat=lambda x, y: TO_LL5179.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": 15.0},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class="korean_pinus_densiflora",
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(H),
    )

    # Tier 3: Step 0 GK-2A AMI L1* + L2* moisture + CopDEM30
    g_xy_l = p_xy.tolist()
    g_t_l = (p_t - sim_epoch).tolist()
    g_r_l = p_r.tolist()
    g_el_l = p_el.tolist() if p_el is not None else [float("nan")] * len(p_t)
    n_gk2a = 0
    l2_layer = None
    bbox = ULJIN_FIRE_BBOX if fire_id == "uljin_samcheok_2022" else GANGNEUNG_FIRE_BBOX
    if sat_dir is not None:
        p_gk2a = sat_dir / "l1_gk2a_la_2min.npz"
        if p_gk2a.exists():
            alo, ala, atu, _ = sat.detect_l1_mir_tir_anomalies(
                p_gk2a, tz_offset_hours=+9.0, inner_bbox=bbox
            )
            if len(atu) > 0:
                ax, ay = TO_5179.transform(alo, ala)
                for xi, yi, loi, lai, tui in zip(
                    np.asarray(ax).tolist(),
                    np.asarray(ay).tolist(),
                    alo.tolist(),
                    ala.tolist(),
                    atu.tolist(),
                ):
                    if sim_epoch - 6 * 3600 <= tui <= sim_epoch + H + 3600:
                        el = copdem.elev_m(loi, lai) if copdem else None
                        g_xy_l.append([float(xi), float(yi)])
                        g_t_l.append(float(tui - sim_epoch))
                        g_r_l.append(float(GEO_R_PIX_M))
                        g_el_l.append(el if el is not None else float("nan"))
                        n_gk2a += 1
        if (sat_dir / "l2_era5_hourly.npz").exists():
            l2_layer = sat.L2MoistureLayer(sat_dir)

    adapters: dict[str, Any] = {
        "historical_oracle": base["oracle_adapter"],
        "pass4_viirs_polar": viirs_adapter,
    }
    has_geo = (n_gk2a > 0) or (l2_layer is not None)
    if has_geo:
        adapters["pass4_geo_m03"] = PASS4G4SpottingAdapter(
            fire_xy=np.asarray(g_xy_l, dtype=float) if g_xy_l else np.zeros((0, 2), dtype=float),
            fire_t_s=np.asarray(g_t_l, dtype=float),
            fire_radius_m=np.asarray(g_r_l, dtype=float),
            fire_elev_m=np.asarray(g_el_l, dtype=float) if copdem is not None else None,
            wind_fn=lambda t_s: wind.at(sim_epoch + t_s, use_gust=True),
            dem=_dem_5179 if copdem is not None else None,
            l2_layer=l2_layer,
            xy_to_lonlat=lambda x, y: TO_LL5179.transform(x, y),
            epoch_utc_s=sim_epoch,
            upstream_mode="wind_ellipse",
            g4_overrides={"vh_default_m": 15.0},
            spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
            spotting_dt_s=1800.0,
            fuel_class="korean_pinus_densiflora",
            spatial_cell_m=250.0,
            max_hazard_range_m=12000.0,
            horizon_s=float(H),
        )

    return {
        "fire_id": fire_id,
        "display_name": base["display_name"],
        "region": base["region"],
        "biome": base["biome"],
        "snapshot_label": base["snapshot_label"],
        "snap": snap,
        "vpop": base["vpop"],
        "vuln_by_node": base["vuln_by_node"],
        "corridor_paths": base["corridor_paths"],
        "t_mob_s": base["t_mob_s"],
        "occupancy": base["occupancy"],
        "vh_default_m": base["vh_default_m"],
        "demographics_overlay": base["demographics_overlay"],
        "adapters": adapters,
        "sensor_provenance": {
            "viirs_375m_count": int(len(f_t)),
            "kfs_ignitions": len(ign_t),
            "gk2a_l1_detections": n_gk2a,
            "l2_loaded": l2_layer is not None,
            "copdem30_loaded": copdem is not None,
            "geo_upgrade_available": has_geo,
            "sat_dir": str(sat_dir) if sat_dir else None,
        },
    }


def load_exp13_fire_bundle(fire_id: str) -> dict[str, Any]:
    if fire_id == "camp_fire_2018":
        return load_exp13_camp_bundle()
    if fire_id in ("palisades_2025", "eaton_2025"):
        return load_exp13_la_bundle(fire_id)
    if fire_id == "lahaina_2023":
        return load_exp13_lahaina_bundle()
    if fire_id == "uiseong_yeongdeok_2025":
        return load_exp13_uiseong_bundle()
    if fire_id in ("uljin_samcheok_2022", "gangneung_2023"):
        return load_exp13_korea_coastal_bundle(fire_id)
    raise ValueError(f"Unknown Experiment 13 fire_id={fire_id!r}")


# ---------------------------------------------------------------------------
# 2. Serialization & Per-Fire Execution Engine
# ---------------------------------------------------------------------------

def _compute_eval_edges(g, sctm, corridors: Sequence[ExitCorridor]) -> list[int]:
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
    return sorted(eval_edge_set)


def _load_or_eval_stream(
    fire_id: str,
    tier_key: str,
    adapter: Any,
    g: Any,
    ticks: Sequence[float],
    eval_edges: Sequence[int],
    use_cache: bool = True,
) -> tuple[dict[float, dict[int, EdgeHazardState]], float, bool]:
    if use_cache:
        STREAM_CACHE_EXP13.mkdir(parents=True, exist_ok=True)
        ck = STREAM_CACHE_EXP13 / f"{fire_id}__{tier_key}__t{len(ticks)}_e{len(eval_edges)}.pkl"
        if ck.exists() and ck.stat().st_size > 100:
            t0 = time.perf_counter()
            with open(ck, "rb") as f:
                st = pickle.load(f)
            return st, time.perf_counter() - t0, True
    else:
        ck = None

    t0 = time.perf_counter()
    st = adapter.evaluate_stream(g, ticks, edge_ids=eval_edges)
    wall = time.perf_counter() - t0
    if ck is not None:
        tmp = ck.with_suffix(".pkl.tmp")
        with open(tmp, "wb") as f:
            pickle.dump(st, f, protocol=pickle.HIGHEST_PROTOCOL)
        tmp.replace(ck)
    return st, wall, False


def _rescue_to_dict(r: AssistedRescueResult, cert_ok: bool | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {
        "residents_transported": int(r.residents_transported),
        "total_demand_residents": int(r.total_demand_residents),
        "trips_completed": int(r.trips_completed),
        "vulnerable_origins_served": int(r.vulnerable_origins_served),
        "total_origins_with_demand": int(r.total_origins_with_demand),
        "elderly_65_plus_covered": round(float(r.elderly_65_plus_covered), 2),
        "disability_pop_covered": round(float(r.disability_pop_covered), 2),
        "zero_veh_hh_covered": round(float(r.zero_veh_hh_covered), 2),
        "mean_rescue_margin_s": round(float(r.mean_rescue_margin_s), 2),
        "min_rescue_margin_s": r.min_rescue_margin_s,
        "van_entrapments": int(r.van_entrapments),
        "fleet_wall_s": round(float(r.fleet_wall_s), 4),
    }
    if cert_ok is not None:
        d["independent_edge_cert_ok"] = bool(cert_ok)
    if r.milp_meta:
        d["milp_meta"] = dict(r.milp_meta)
    return d


def _strategy_to_dict(
    res: StrategySimulationResult,
    g: Any,
    corridor_paths: Mapping[str, Sequence[int]],
    milp_primary: AssistedRescueResult | None = None,
    milp_cert_ok: bool | None = None,
) -> dict[str, Any]:
    corr_civ = {}
    corr_van = {}
    for cn, edges in corridor_paths.items():
        if edges:
            ev_c = evaluate_corridor_td_travel(g, res.d_td_civ, list(edges))
            ev_v = evaluate_corridor_td_travel(g, res.d_td_van, list(edges))
            corr_civ[cn] = {k: v for k, v in ev_c.items() if k != "series_15m"}
            corr_van[cn] = {k: v for k, v in ev_v.items() if k != "series_15m"}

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
            "gate_pass_ticks": int(res.gate_pass_ticks),
            "gate_fail_ticks": int(res.gate_fail_ticks),
            "reservation_releases": int(res.reservation_releases),
            "min_clearance_prob_when_reserved": res.min_clearance_prob_when_reserved,
            "fallback_contraflow_active_ticks": int(res.fallback_contraflow_active_ticks),
            "fallback_thermal_emg_active_ticks": int(res.fallback_thermal_emg_active_ticks),
        },
        "invariants_and_runtime": {
            "max_mass_conservation_rel_err": float(res.max_mass_conservation_rel_err),
            "fifo_violations_civ": int(res.fifo_violations_civ),
            "fifo_violations_van": int(res.fifo_violations_van),
            "monotonicity_violations": int(res.monotonicity_violations),
            "false_last_exit_lockouts": int(res.false_last_exit_lockouts),
            "routing_update_median_s": float(res.routing_update_median_s),
            "routing_update_p95_s": float(res.routing_update_p95_s),
            "routing_update_max_s": float(res.routing_update_max_s),
            "sim_wall_s": float(res.sim_wall_s),
        },
        "corridor_travel_times_civ": corr_civ,
        "corridor_travel_times_van": corr_van,
        "assisted_rescue_milp_F4_C8_tau600": (
            _rescue_to_dict(milp_primary, milp_cert_ok) if milp_primary is not None else None
        ),
    }


def _verify_milp_schedule(snap: RealSnapshot, g_van: Any, d_td_van: Any, fleet_cfg: FleetConfig, res: AssistedRescueResult) -> bool:
    depot_by_van = {f: int(snap.task.depot) for f in range(int(fleet_cfg.F))}
    demands_by_v = {
        int(v): int(snap.village_meta[int(v)].demand_residents)
        for v in snap.task.villages
        if int(v) in snap.village_meta and snap.village_meta[int(v)].demand_residents > 0
    }
    ok, _ = verify_td_trips_valid(
        g_van,
        d_td_van,
        res.certified_trips,
        tau_load=int(fleet_cfg.tau_load),
        C_van=int(fleet_cfg.C_van),
        depot_by_van=depot_by_van,
        depot_ready_t=int(snap.task.depot_ready_t),
        village_demands=demands_by_v,
    )
    return bool(ok)


def _rel_pct(new: float, old: float) -> float:
    if abs(old) < 1.0e-9:
        return 0.0 if abs(new) < 1.0e-9 else 100.0
    return round(100.0 * (new - old) / old, 2)


def run_single_fire_exp13(fire_id: str, *, resume: bool = True, use_stream_cache: bool = True) -> dict[str, Any]:
    out_path = RESULTS_EXP13 / fire_id / "summary.json"
    if resume and out_path.exists() and out_path.stat().st_size > 1000:
        print(f"[Exp 13] Resuming from completed checkpoint {out_path}", flush=True)
        return json.loads(out_path.read_text(encoding="utf-8"))

    t_start = time.perf_counter()
    _configure_runtime_data_roots()
    bundle = load_exp13_fire_bundle(fire_id)
    snap: RealSnapshot = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]

    cfg_locked = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    cfg_unbuf = make_frozen_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])

    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): max(1.0, float(pop) / float(cfg_locked.occupancy))
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    origin_fire_s = {
        nid: vm.fire_arrival_s
        for nid, vm in snap.village_meta.items()
        if vm.fire_arrival_s is not None
    }

    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors
    )
    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors, dt_s=cfg_locked.dt_s, target_cell_len_m=cfg_locked.target_cell_len_m
    )
    lifted = build_corridor_lifted_graph(g, corridors=corridors)
    lift_cfg = CorridorLiftConfig(
        n_risk_buckets=10,
        lag_bound_s=int(LOCKED_LAG_SAFETY_BUFFER_S),
        replan_interval_s=int(LOCKED_GATE_HOLD_HORIZON_S),
    )

    eval_edges = _compute_eval_edges(g, sctm, corridors)
    ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]

    print(
        f"\n================ [Exp 13 Unified Benchmark: {fire_id}] "
        f"(N={g.n_nodes}, E={g.n_edges}, V={len(origin_veh)}, S={len(snap.task.shelters)}, tiers={list(bundle['adapters'].keys())}) ================",
        flush=True,
    )

    primary_sensor_tier = "pass4_geo_m03" if "pass4_geo_m03" in bundle["adapters"] else "pass4_viirs_polar"
    stress_tiers = {"historical_oracle", primary_sensor_tier}

    tiers_out: dict[str, Any] = {}
    g1_ok_all = True
    g3_civ_ok_all = True
    g3_milp_ok_all = True
    max_mass_err = 0.0
    tot_fifo_viol = 0
    tot_mono_viol = 0
    tot_false_lockouts = 0
    tot_van_entrap = 0
    max_glift_rev_s = 0.0

    for tier_key, adapter in bundle["adapters"].items():
        stream, stream_s, cached = _load_or_eval_stream(
            fire_id, tier_key, adapter, g, ticks, eval_edges, use_cache=use_stream_cache
        )
        stream_mono = sum(count_monotonicity_violations(m) for m in stream.values())
        tot_mono_viol += int(stream_mono)

        g_van_civ = build_van_passable_graph(g, stream, allow_thermal_van_corridors=False, block_threshold=cfg_locked.block_threshold)
        g_van_s4 = build_van_passable_graph(g, stream, allow_thermal_van_corridors=True, block_threshold=cfg_locked.block_threshold)

        # 1. Locked Hardened Protocol across S1, S2, S3, S4
        strat_res: dict[str, StrategySimulationResult] = {}
        for s in ("S1", "S2", "S3", "S4"):
            strat_res[s] = run_strategy_simulation(
                g, vpop, snap.task.shelters, stream,
                strategy=s, adapter_name=f"{tier_key}:locked",
                corridors=corridors, shared_ctm=sctm,
                origin_fire_s=origin_fire_s, cfg=cfg_locked,
            )

        # Exact HiGHS TD MILP Rescue across F in {2, 4, 8} + F=4 for S1/S2 + Greedy F=4 comparator
        fcfg4 = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
        milp_by_s_f4: dict[str, tuple[AssistedRescueResult, bool]] = {}
        for s in ("S1", "S2"):
            mr = solve_milp_deadline_rescue(snap, g_van_civ, strat_res[s].d_td_van, fleet_cfg=fcfg4, vulnerability_by_node=vuln_by_node)
            ok_c = _verify_milp_schedule(snap, g_van_civ, strat_res[s].d_td_van, fcfg4, mr)
            milp_by_s_f4[s] = (mr, ok_c)
            tot_van_entrap += int(mr.van_entrapments)
            g1_ok_all = g1_ok_all and ok_c and (mr.van_entrapments == 0)

        gr_s3 = solve_deadline_aware_rescue(snap, g_van_civ, strat_res["S3"].d_td_van, fleet_cfg=fcfg4, vulnerability_by_node=vuln_by_node)
        gr_s4 = solve_deadline_aware_rescue(snap, g_van_s4, strat_res["S4"].d_td_van, fleet_cfg=fcfg4, vulnerability_by_node=vuln_by_node)

        milp_sweep: dict[str, Any] = {}
        for f_vans in FLEET_F_SWEEP:
            fcfg = FleetConfig(F=f_vans, C_van=8, tau_load=600, shelter_constrained=False, K=0)
            inc_s3 = [gr_s3.certified_trips] if f_vans == 4 else None
            inc_s4 = [gr_s4.certified_trips] if f_vans == 4 else None
            m_s3 = solve_milp_deadline_rescue(
                snap, g_van_civ, strat_res["S3"].d_td_van, fleet_cfg=fcfg,
                vulnerability_by_node=vuln_by_node, additional_incumbents=inc_s3,
            )
            m_s4 = solve_milp_deadline_rescue(
                snap, g_van_s4, strat_res["S4"].d_td_van, fleet_cfg=fcfg,
                vulnerability_by_node=vuln_by_node, baseline_incumbent=m_s3.certified_trips,
                additional_incumbents=inc_s4,
            )
            ok3 = _verify_milp_schedule(snap, g_van_civ, strat_res["S3"].d_td_van, fcfg, m_s3)
            ok4 = _verify_milp_schedule(snap, g_van_s4, strat_res["S4"].d_td_van, fcfg, m_s4)
            tot_van_entrap += int(m_s3.van_entrapments + m_s4.van_entrapments)
            g1_ok_all = g1_ok_all and ok3 and ok4 and (m_s3.van_entrapments == 0) and (m_s4.van_entrapments == 0)
            g3_milp_ok_all = g3_milp_ok_all and (m_s4.residents_transported >= m_s3.residents_transported)
            if f_vans == 4:
                milp_by_s_f4["S3"] = (m_s3, ok3)
                milp_by_s_f4["S4"] = (m_s4, ok4)
            milp_sweep[f"F{f_vans}"] = {
                "F": f_vans,
                "S3": _rescue_to_dict(m_s3, ok3),
                "S4": _rescue_to_dict(m_s4, ok4),
                "delta_s4_minus_s3_residents": int(m_s4.residents_transported - m_s3.residents_transported),
            }

        m3_f4, _ = milp_by_s_f4["S3"]
        m4_f4, _ = milp_by_s_f4["S4"]
        g3_milp_ok_all = (
            g3_milp_ok_all
            and (m3_f4.residents_transported >= gr_s3.residents_transported)
            and (m4_f4.residents_transported >= gr_s4.residents_transported)
        )

        strat_dicts = {
            s: _strategy_to_dict(strat_res[s], g, bundle["corridor_paths"], milp_by_s_f4[s][0], milp_by_s_f4[s][1])
            for s in ("S1", "S2", "S3", "S4")
        }

        for s in ("S1", "S2", "S3", "S4"):
            r = strat_res[s]
            max_mass_err = max(max_mass_err, float(r.max_mass_conservation_rel_err))
            tot_fifo_viol += int(r.fifo_violations_civ + r.fifo_violations_van)
            tot_mono_viol += int(r.monotonicity_violations)
            tot_false_lockouts += int(r.false_last_exit_lockouts)
            g1_ok_all = (
                g1_ok_all
                and (r.max_mass_conservation_rel_err < 1.0e-12)
                and (r.fifo_violations_civ == 0)
                and (r.fifo_violations_van == 0)
                and (r.monotonicity_violations == 0)
                and (r.false_last_exit_lockouts == 0)
            )
        inj_vals = [strat_res[s].total_injected_vehicles for s in ("S1", "S2", "S3", "S4")]
        g1_ok_all = g1_ok_all and ((max(inj_vals) - min(inj_vals)) <= 1.0e-6)

        r1, r2, r3, r4 = strat_res["S1"], strat_res["S2"], strat_res["S3"], strat_res["S4"]
        s4_civ_safe = bool(r4.total_simulated_entrapped_vehicles <= r3.total_simulated_entrapped_vehicles + 1.0e-6)
        g3_civ_ok_all = g3_civ_ok_all and s4_civ_safe

        # 2. Paired Unbuffered (0.0 s) Comparator on S3 & S4
        ub_s3 = run_strategy_simulation(
            g, vpop, snap.task.shelters, stream,
            strategy="S3", adapter_name=f"{tier_key}:unbuf",
            corridors=corridors, shared_ctm=sctm, origin_fire_s=origin_fire_s, cfg=cfg_unbuf,
        )
        ub_s4 = run_strategy_simulation(
            g, vpop, snap.task.shelters, stream,
            strategy="S4", adapter_name=f"{tier_key}:unbuf",
            corridors=corridors, shared_ctm=sctm, origin_fire_s=origin_fire_s, cfg=cfg_unbuf,
        )
        unbuf_comp = {
            "unbuf_s3_entrapped_veh": ub_s3.total_simulated_entrapped_vehicles,
            "unbuf_s4_entrapped_veh": ub_s4.total_simulated_entrapped_vehicles,
            "unbuf_s4_minus_s3_entrapped_veh": round(ub_s4.total_simulated_entrapped_vehicles - ub_s3.total_simulated_entrapped_vehicles, 4),
            "unbuf_s4_gate_pass_ticks": int(ub_s4.gate_pass_ticks),
            "locked_s4_entrapped_veh": r4.total_simulated_entrapped_vehicles,
            "locked_s4_minus_s3_entrapped_veh": round(r4.total_simulated_entrapped_vehicles - r3.total_simulated_entrapped_vehicles, 4),
            "locked_s4_gate_pass_ticks": int(r4.gate_pass_ticks),
            "locked_minus_unbuf_s4_entrapped_veh": round(r4.total_simulated_entrapped_vehicles - ub_s4.total_simulated_entrapped_vehicles, 4),
        }

        # 3. Hub-and-Layer Corridor-Lift (`G_lift`) Audit at representative mid-run tick t = 1800 s
        t_mid = 1800.0 if 1800.0 in stream else sorted(stream.keys())[len(stream) // 2]
        hz_mid = stream[t_mid]
        blk_mid = np.array([hz_mid[e].p_passable_civ < cfg_locked.block_threshold if e in hz_mid else False for e in range(g.n_edges)], dtype=bool)
        rev_res = bucket_layered_reverse_routing_tree(
            lifted, snap.task.shelters, g.D, hz_mid,
            cfg=lift_cfg, blocked_mask=blk_mid, origins=list(origin_veh.keys()),
        )
        max_glift_rev_s = max(max_glift_rev_s, float(rev_res.wall_s))
        bw_res = bucket_layered_backward_leave_by(
            lifted, snap.task.shelters, r4.d_td_civ, hz_mid,
            cfg=lift_cfg, t_eval_s=t_mid,
        )
        cut_alerts = detect_corridor_cut_stranding(
            lifted, list(origin_veh.keys()), snap.task.shelters, hz_mid, r4.d_td_civ,
            epoch_t_s=int(t_mid), cfg=lift_cfg,
        )
        glift_audit = {
            "eval_tick_s": float(t_mid),
            "n_lift_nodes": int(lifted.n_lift_nodes),
            "n_lift_edges": int(lifted.n_lift_edges),
            "n_risk_buckets": int(lift_cfg.n_risk_buckets),
            "reverse_routing_wall_s": float(rev_res.wall_s),
            "reverse_states_settled": int(rev_res.states_settled),
            "reverse_states_pruned_dominance": int(rev_res.states_pruned_dominance),
            "origins_with_pareto_route": int(len(rev_res.node_best_route_cost)),
            "backward_leave_by_wall_s": float(bw_res.wall_s),
            "cut_stranding_alerts_triggered": int(sum(1 for a in cut_alerts if a.trigger_rescue_dispatch)),
            "single_corridor_cut_origins": int(sum(1 for a in cut_alerts if a.reason == "single_corridor_cut_stranding")),
        }

        # 4. Partial Compliance & Arrival-Lag Robustness on Oracle & Primary Sensor Tier
        compliance_out: dict[str, Any] | None = None
        lag_shift_out: dict[str, Any] | None = None
        if tier_key in stress_tiers:
            compliance_out = {}
            for p_comp in COMPLIANCE_SWEEP:
                pc_res = run_partial_compliance_simulation(
                    g, vpop, snap.task.shelters, stream,
                    compliance_frac=p_comp, adapter_name=f"{tier_key}:p{int(round(p_comp*100))}",
                    corridors=corridors, shared_ctm=sctm, origin_fire_s=origin_fire_s, cfg=cfg_locked,
                )
                max_mass_err = max(max_mass_err, float(pc_res.max_mass_conservation_rel_err))
                tot_fifo_viol += int(pc_res.fifo_violations_civ + pc_res.fifo_violations_van)
                g1_ok_all = (
                    g1_ok_all
                    and (pc_res.max_mass_conservation_rel_err < 1.0e-12)
                    and (pc_res.fifo_violations_civ == 0)
                    and (pc_res.fifo_violations_van == 0)
                )
                compliance_out[f"p_{int(round(p_comp * 100)):03d}"] = {
                    "compliance_frac": p_comp,
                    "arrived_vehicles": pc_res.total_arrived_vehicles,
                    "arrival_rate": pc_res.arrival_rate,
                    "peak_queue_vehicles": pc_res.peak_network_queue_vehicles,
                    "mean_congestion_mult": pc_res.mean_peak_multiplier_loaded,
                    "entrapped_vehicles": pc_res.total_simulated_entrapped_vehicles,
                    "hazard_exposure_veh_s": pc_res.hazard_exposure_veh_s,
                    "corridor_entropy_bits": pc_res.corridor_entropy_bits,
                    "max_mass_err": float(pc_res.max_mass_conservation_rel_err),
                }

            lag_shift_out = {}
            for lag_m in LAG_SHIFT_MINUTES:
                if lag_m == 0:
                    ls_s3, ls_s4 = r3, r4
                else:
                    sh_stream, _ = perturb_p1_time_shift(stream, float(lag_m * 60))
                    ls_s3 = run_strategy_simulation(
                        g, vpop, snap.task.shelters, sh_stream,
                        strategy="S3", adapter_name=f"{tier_key}:lag{lag_m:+d}m",
                        corridors=corridors, shared_ctm=sctm, origin_fire_s=origin_fire_s, cfg=cfg_locked,
                    )
                    ls_s4 = run_strategy_simulation(
                        g, vpop, snap.task.shelters, sh_stream,
                        strategy="S4", adapter_name=f"{tier_key}:lag{lag_m:+d}m",
                        corridors=corridors, shared_ctm=sctm, origin_fire_s=origin_fire_s, cfg=cfg_locked,
                    )
                d_ent_l = round(ls_s4.total_simulated_entrapped_vehicles - ls_s3.total_simulated_entrapped_vehicles, 4)
                safe_l = bool(d_ent_l <= 1.0e-6)
                g3_civ_ok_all = g3_civ_ok_all and safe_l
                max_mass_err = max(max_mass_err, float(ls_s3.max_mass_conservation_rel_err), float(ls_s4.max_mass_conservation_rel_err))
                tot_fifo_viol += int(ls_s3.fifo_violations_civ + ls_s3.fifo_violations_van + ls_s4.fifo_violations_civ + ls_s4.fifo_violations_van)
                lag_shift_out[f"{lag_m:+d}m"] = {
                    "lag_min": lag_m,
                    "s3_entrapped_vehicles": ls_s3.total_simulated_entrapped_vehicles,
                    "s4_entrapped_vehicles": ls_s4.total_simulated_entrapped_vehicles,
                    "s4_minus_s3_entrapped_vehicles": d_ent_l,
                    "s4_gate_pass_ticks": int(ls_s4.gate_pass_ticks),
                    "s4_safe_no_entrapment_increase": safe_l,
                }

        comparisons = {
            "S3_vs_S1": {
                "peak_queue_delta_pct": _rel_pct(r3.peak_network_queue_vehicles, r1.peak_network_queue_vehicles),
                "mean_congestion_mult_delta_pct": _rel_pct(r3.mean_peak_multiplier_loaded, r1.mean_peak_multiplier_loaded),
                "entrapped_vehicles_delta": round(r3.total_simulated_entrapped_vehicles - r1.total_simulated_entrapped_vehicles, 2),
                "hazard_exposure_delta_pct": _rel_pct(r3.hazard_exposure_veh_s, r1.hazard_exposure_veh_s),
                "arrived_vehicles_delta": round(r3.total_arrived_vehicles - r1.total_arrived_vehicles, 2),
                "corridor_entropy_delta_bits": round(r3.corridor_entropy_bits - r1.corridor_entropy_bits, 4),
            },
            "S3_vs_S2": {
                "peak_queue_delta_pct": _rel_pct(r3.peak_network_queue_vehicles, r2.peak_network_queue_vehicles),
                "mean_congestion_mult_delta_pct": _rel_pct(r3.mean_peak_multiplier_loaded, r2.mean_peak_multiplier_loaded),
                "entrapped_vehicles_delta": round(r3.total_simulated_entrapped_vehicles - r2.total_simulated_entrapped_vehicles, 2),
                "hazard_exposure_delta_pct": _rel_pct(r3.hazard_exposure_veh_s, r2.hazard_exposure_veh_s),
                "arrived_vehicles_delta": round(r3.total_arrived_vehicles - r2.total_arrived_vehicles, 2),
                "corridor_entropy_delta_bits": round(r3.corridor_entropy_bits - r2.corridor_entropy_bits, 4),
            },
            "S4_vs_S3": {
                "entrapped_vehicles_delta": round(r4.total_simulated_entrapped_vehicles - r3.total_simulated_entrapped_vehicles, 4),
                "peak_queue_delta": round(r4.peak_network_queue_vehicles - r3.peak_network_queue_vehicles, 2),
                "arrived_vehicles_delta": round(r4.total_arrived_vehicles - r3.total_arrived_vehicles, 2),
                "milp_F4_residents_delta": int(m4_f4.residents_transported - m3_f4.residents_transported),
                "greedy_F4_residents_delta": int(gr_s4.residents_transported - gr_s3.residents_transported),
                "gate_pass_ticks": int(r4.gate_pass_ticks),
                "gate_no_civ_entrapment_increase": s4_civ_safe,
            },
        }

        print(
            f"  [{fire_id} | {tier_key:17s}] "
            f"S1->S3->S4 peakQ={r1.peak_network_queue_vehicles:.0f}->{r3.peak_network_queue_vehicles:.0f}->{r4.peak_network_queue_vehicles:.0f} | "
            f"ent={r1.total_simulated_entrapped_vehicles:.1f}->{r3.total_simulated_entrapped_vehicles:.1f}->{r4.total_simulated_entrapped_vehicles:.1f} | "
            f"MILP(F4) S3={m3_f4.residents_transported}->S4={m4_f4.residents_transported} (vsGr {gr_s3.residents_transported}->{gr_s4.residents_transported}) | "
            f"Glift={rev_res.wall_s*1000:.1f}ms",
            flush=True,
        )

        tiers_out[tier_key] = {
            "stream_eval_wall_s": round(stream_s, 3),
            "stream_from_cache": bool(cached),
            "stream_monotonicity_violations": int(stream_mono),
            "strategies_locked": strat_dicts,
            "comparisons": comparisons,
            "milp_fleet_sweep": milp_sweep,
            "greedy_F4_comparator": {
                "S3": _rescue_to_dict(gr_s3),
                "S4": _rescue_to_dict(gr_s4),
                "milp_minus_greedy_S3_residents": int(m3_f4.residents_transported - gr_s3.residents_transported),
                "milp_minus_greedy_S4_residents": int(m4_f4.residents_transported - gr_s4.residents_transported),
            },
            "unbuffered_0s_comparator": unbuf_comp,
            "corridor_lift_g_lift_audit": glift_audit,
            "partial_compliance_sweep": compliance_out,
            "arrival_lag_shift_robustness": lag_shift_out,
        }

    summary = {
        "schema_version": "exp13.unified.v1",
        "protocol_path": "results_exp13/PROTOCOL_EXP13_UNIFIED_BENCHMARK.md",
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "region": bundle["region"],
        "biome": bundle["biome"],
        "snapshot_label": bundle["snapshot_label"],
        "generated_utc": utc_now_iso(),
        "total_wall_s": round(time.perf_counter() - t_start, 2),
        "zero_per_fire_router_tuning": True,
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "locked_protocol_config": {
            "lag_safety_buffer_s": LOCKED_LAG_SAFETY_BUFFER_S,
            "gate_hold_horizon_s": LOCKED_GATE_HOLD_HORIZON_S,
            "mobilization_horizon_s": cfg_locked.mobilization_horizon_s,
            "occupancy": cfg_locked.occupancy,
            "update_interval_s": cfg_locked.update_interval_s,
            "dt_s": cfg_locked.dt_s,
            "gate_prob_threshold": cfg_locked.gate_prob_threshold,
            "n_dispersion_batches": cfg_locked.n_dispersion_batches,
            "g_lift_risk_buckets": 10,
            "primary_fleet": {"F": 4, "C_van": 8, "tau_load": 600},
        },
        "network_stats": {
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "n_origins": int(len(origin_veh)),
            "n_shelters": int(len(snap.task.shelters)),
            "n_enumerated_corridors": int(len(corridors)),
            "n_shared_ctm_cells": int(len(sctm.cells)),
            "horizon_s": int(g.H),
        },
        "demographics_overlay": bundle["demographics_overlay"],
        "sensor_provenance": bundle["sensor_provenance"],
        "primary_sensor_tier": primary_sensor_tier,
        "sensor_tiers": tiers_out,
        "fire_gates": {
            "G1_invariants": {
                "pass": bool(g1_ok_all),
                "max_mass_conservation_rel_err": float(max_mass_err),
                "fifo_violations_total": int(tot_fifo_viol),
                "monotonicity_violations_total": int(tot_mono_viol),
                "false_last_exit_lockouts_total": int(tot_false_lockouts),
                "van_entrapments_total": int(tot_van_entrap),
            },
            "G3_safety_and_milp_monotonicity": {
                "pass": bool(g3_civ_ok_all and g3_milp_ok_all),
                "civ_gating_never_increases_entrapment": bool(g3_civ_ok_all),
                "milp_s4_ge_s3_and_beats_greedy": bool(g3_milp_ok_all),
            },
            "max_glift_reverse_routing_s": round(float(max_glift_rev_s), 5),
        },
    }
    save_json(out_path, summary)
    print(f"[Exp 13] Saved {out_path} in {summary['total_wall_s']}s (G1={g1_ok_all}, G3_civ={g3_civ_ok_all}, G3_milp={g3_milp_ok_all})", flush=True)
    return summary


# ---------------------------------------------------------------------------
# 3. Dedicated Contention-Free 1-Core Gate `G2` Full-Graph Latency Audit
# ---------------------------------------------------------------------------

def run_g2_1core_latency_audit(fires: Sequence[str] = ALL_SEVEN_FIRES) -> dict[str, Any]:
    """Benchmark full-graph S4 router + G_lift reverse routing strictly sequentially on 1 CPU core."""
    t0 = time.perf_counter()
    _configure_runtime_data_roots()
    bench_ticks = (0.0, 1800.0, 3600.0, 7200.0)
    per_fire: dict[str, Any] = {}
    max_s4_router_s = 0.0
    max_glift_s = 0.0
    max_adapter_s = 0.0

    print("\n================ [Exp 13 Gate G2: Contention-Free 1-Core Full-Graph Latency Audit] ================", flush=True)
    for fid in fires:
        bundle = load_exp13_fire_bundle(fid)
        snap = bundle["snap"]
        g = snap.graph
        cfg_locked = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
        sh_set = set(snap.task.shelters)
        origin_veh = {
            int(v): max(1.0, float(pop) / float(cfg_locked.occupancy))
            for v, pop in bundle["vpop"].items()
            if float(pop) > 0.0 and int(v) not in sh_set
        }
        corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors)
        lifted = build_corridor_lifted_graph(g, corridors=corridors)
        lift_cfg = CorridorLiftConfig(n_risk_buckets=10, lag_bound_s=int(LOCKED_LAG_SAFETY_BUFFER_S), replan_interval_s=int(LOCKED_GATE_HOLD_HORIZON_S))

        tier_key = "pass4_geo_m03" if "pass4_geo_m03" in bundle["adapters"] else "pass4_viirs_polar"
        ad_rows: dict[str, Any] = {}
        for tk in ("historical_oracle", tier_key):
            ad = bundle["adapters"][tk]
            r_full = DynamicEvacuationRouter(
                g, origin_veh, snap.task.shelters, strategy="S4", corridors=corridors, cfg=cfg_locked
            )
            ad_w, rt_w, gl_w = [], [], []
            for tb in bench_ticks:
                if tb > g.H:
                    continue
                ta0 = time.perf_counter()
                hz_full = ad.evaluate_tick(g, tb)
                ad_w.append(time.perf_counter() - ta0)
                upd = r_full.compute_routing_update(tb, hz_full)
                rt_w.append(upd.wall_s)
                blk = np.array([hz_full[e].p_passable_civ < cfg_locked.block_threshold if e in hz_full else False for e in range(g.n_edges)], dtype=bool)
                gl_res = bucket_layered_reverse_routing_tree(
                    lifted, snap.task.shelters, g.D, hz_full, cfg=lift_cfg, blocked_mask=blk, origins=list(origin_veh.keys())
                )
                gl_w.append(gl_res.wall_s)

            max_s4_router_s = max(max_s4_router_s, float(np.max(rt_w)))
            max_glift_s = max(max_glift_s, float(np.max(gl_w)))
            max_adapter_s = max(max_adapter_s, float(np.max(ad_w)))
            ad_rows[tk] = {
                "adapter_median_s": round(float(np.median(ad_w)), 4),
                "adapter_max_s": round(float(np.max(ad_w)), 4),
                "s4_router_median_s": round(float(np.median(rt_w)), 4),
                "s4_router_max_s": round(float(np.max(rt_w)), 4),
                "glift_reverse_median_s": round(float(np.median(gl_w)), 5),
                "glift_reverse_max_s": round(float(np.max(gl_w)), 5),
            }
            print(
                f"  [G2 1-core {fid:22s} E={g.n_edges:5d} | {tk:17s}] "
                f"ad_max={ad_rows[tk]['adapter_max_s']:.3f}s | S4_max={ad_rows[tk]['s4_router_max_s']:.3f}s | "
                f"Glift_max={ad_rows[tk]['glift_reverse_max_s']*1000:.1f}ms",
                flush=True,
            )

        per_fire[fid] = {
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "tiers": ad_rows,
        }

    g2_pass = (max_s4_router_s <= 10.0) and (max_glift_s <= 1.0)
    payload = {
        "schema_version": "exp13.g2_1core.v1",
        "generated_utc": utc_now_iso(),
        "single_core_env": {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")},
        "pass": bool(g2_pass),
        "s4_router_threshold_s": 10.0,
        "glift_threshold_s": 1.0,
        "max_s4_router_full_graph_s": round(max_s4_router_s, 4),
        "max_glift_reverse_full_graph_s": round(max_glift_s, 5),
        "max_adapter_eval_full_graph_s": round(max_adapter_s, 4),
        "total_wall_s": round(time.perf_counter() - t0, 2),
        "fires": per_fire,
    }
    out_p = RESULTS_EXP13 / "g2_1core_latency_audit.json"
    save_json(out_p, payload)
    print(f"[Exp 13 G2] Saved {out_p} | PASS={g2_pass} (max_S4={max_s4_router_s:.3f}s, max_Glift={max_glift_s*1000:.1f}ms)", flush=True)
    return payload


# ---------------------------------------------------------------------------
# 4. Unified Aggregation & Auto-Report Writer
# ---------------------------------------------------------------------------

def aggregate_all_7fires(fires: Sequence[str] = ALL_SEVEN_FIRES) -> dict[str, Any]:
    g2_path = RESULTS_EXP13 / "g2_1core_latency_audit.json"
    g2_data = json.loads(g2_path.read_text(encoding="utf-8")) if g2_path.exists() else None

    fires_map: dict[str, Any] = {}
    g1_all = True
    g3_civ_all = True
    g3_milp_all = True
    max_mass_err = 0.0
    tot_fifo = 0
    tot_mono = 0
    tot_lockouts = 0
    tot_van_ent = 0
    max_milp_f4_wall_s = 0.0
    n_fire_tier_pairs = 0

    tot_milp_s3 = 0
    tot_milp_s4 = 0
    tot_greedy_s3 = 0
    tot_greedy_s4 = 0

    for fid in fires:
        p = RESULTS_EXP13 / fid / "summary.json"
        if not p.exists():
            raise FileNotFoundError(f"Missing per-fire summary {p}")
        d = json.loads(p.read_text(encoding="utf-8"))
        fires_map[fid] = d
        fg1 = d["fire_gates"]["G1_invariants"]
        fg3 = d["fire_gates"]["G3_safety_and_milp_monotonicity"]
        g1_all = g1_all and bool(fg1["pass"])
        g3_civ_all = g3_civ_all and bool(fg3["civ_gating_never_increases_entrapment"])
        g3_milp_all = g3_milp_all and bool(fg3["milp_s4_ge_s3_and_beats_greedy"])
        max_mass_err = max(max_mass_err, float(fg1["max_mass_conservation_rel_err"]))
        tot_fifo += int(fg1["fifo_violations_total"])
        tot_mono += int(fg1["monotonicity_violations_total"])
        tot_lockouts += int(fg1["false_last_exit_lockouts_total"])
        tot_van_ent += int(fg1["van_entrapments_total"])

        for tv in d["sensor_tiers"].values():
            n_fire_tier_pairs += 1
            mf4 = tv["milp_fleet_sweep"]["F4"]
            gf4 = tv["greedy_F4_comparator"]
            max_milp_f4_wall_s = max(max_milp_f4_wall_s, float(mf4["S3"]["fleet_wall_s"]), float(mf4["S4"]["fleet_wall_s"]))
            tot_milp_s3 += int(mf4["S3"]["residents_transported"])
            tot_milp_s4 += int(mf4["S4"]["residents_transported"])
            tot_greedy_s3 += int(gf4["S3"]["residents_transported"])
            tot_greedy_s4 += int(gf4["S4"]["residents_transported"])

    g2_pass = bool(g2_data["pass"]) if g2_data is not None else False
    unified = {
        "schema_version": "exp13.all_7fires.v1",
        "protocol_path": "results_exp13/PROTOCOL_EXP13_UNIFIED_BENCHMARK.md",
        "generated_utc": utc_now_iso(),
        "zero_per_fire_router_tuning": True,
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "n_fires": len(fires_map),
        "n_fire_tier_pairs": n_fire_tier_pairs,
        "fire_order": list(fires),
        "overall_gates": {
            "G1_invariants": {
                "pass": g1_all,
                "max_mass_conservation_rel_err": max_mass_err,
                "fifo_violations_total": tot_fifo,
                "monotonicity_violations_total": tot_mono,
                "false_last_exit_lockouts_total": tot_lockouts,
                "van_entrapments_total": tot_van_ent,
            },
            "G2_1core_latency": {
                "pass": g2_pass,
                "max_s4_router_full_graph_s": g2_data["max_s4_router_full_graph_s"] if g2_data else None,
                "max_glift_reverse_full_graph_s": g2_data["max_glift_reverse_full_graph_s"] if g2_data else None,
                "max_milp_F4_1core_wall_s": round(max_milp_f4_wall_s, 4),
            },
            "G3_universal_safety_and_monotonicity": {
                "pass": bool(g3_civ_all and g3_milp_all),
                "civ_s4_le_s3_all_pairs_and_lags": g3_civ_all,
                "milp_s4_ge_s3_and_beats_greedy_all_pairs": g3_milp_all,
                "pooled_milp_F4_s3_residents": tot_milp_s3,
                "pooled_milp_F4_s4_residents": tot_milp_s4,
                "pooled_greedy_F4_s3_residents": tot_greedy_s3,
                "pooled_greedy_F4_s4_residents": tot_greedy_s4,
            },
        },
        "fires": {
            fid: {
                "display_name": d["display_name"],
                "region": d["region"],
                "biome": d["biome"],
                "network_stats": d["network_stats"],
                "demographics_overlay": d["demographics_overlay"],
                "sensor_provenance": d["sensor_provenance"],
                "primary_sensor_tier": d["primary_sensor_tier"],
                "fire_gates": d["fire_gates"],
                "summary_path": f"results_exp13/{fid}/summary.json",
                "tiers_overview": {
                    tk: {
                        "S1_peak_q": tv["strategies_locked"]["S1"]["civilian_ctm"]["peak_network_queue_vehicles"],
                        "S3_peak_q": tv["strategies_locked"]["S3"]["civilian_ctm"]["peak_network_queue_vehicles"],
                        "S4_peak_q": tv["strategies_locked"]["S4"]["civilian_ctm"]["peak_network_queue_vehicles"],
                        "S1_entrapped": tv["strategies_locked"]["S1"]["civilian_ctm"]["total_simulated_entrapped_vehicles"],
                        "S2_entrapped": tv["strategies_locked"]["S2"]["civilian_ctm"]["total_simulated_entrapped_vehicles"],
                        "S3_entrapped": tv["strategies_locked"]["S3"]["civilian_ctm"]["total_simulated_entrapped_vehicles"],
                        "S4_entrapped": tv["strategies_locked"]["S4"]["civilian_ctm"]["total_simulated_entrapped_vehicles"],
                        "S4_gate_pass_ticks": tv["strategies_locked"]["S4"]["emergency_corridor_gate"]["gate_pass_ticks"],
                        "milp_F4_S3": tv["milp_fleet_sweep"]["F4"]["S3"]["residents_transported"],
                        "milp_F4_S4": tv["milp_fleet_sweep"]["F4"]["S4"]["residents_transported"],
                        "greedy_F4_S3": tv["greedy_F4_comparator"]["S3"]["residents_transported"],
                        "greedy_F4_S4": tv["greedy_F4_comparator"]["S4"]["residents_transported"],
                        "glift_reverse_ms": round(tv["corridor_lift_g_lift_audit"]["reverse_routing_wall_s"] * 1000.0, 2),
                        "cut_alerts": tv["corridor_lift_g_lift_audit"]["cut_stranding_alerts_triggered"],
                    }
                    for tk, tv in d["sensor_tiers"].items()
                },
            }
            for fid, d in fires_map.items()
        },
    }
    out_all = RESULTS_EXP13 / "all_7fires_unified_summary.json"
    save_json(out_all, unified)
    print(f"\n[Exp 13] Saved unified 7-fire summary -> {out_all}", flush=True)
    return unified


def write_exp13_markdown_report(unified: Mapping[str, Any]) -> Path:
    og = unified["overall_gates"]
    g1 = og["G1_invariants"]
    g2 = og["G2_1core_latency"]
    g3 = og["G3_universal_safety_and_monotonicity"]

    lines: list[str] = [
        "# Experiment 13 Report: Unified 7-Fire, 3-Biome Hardened Routing & Exact MILP Rescue Benchmark",
        "",
        f"- **Generated UTC:** `{unified['generated_utc']}`",
        f"- **Pre-Registered Protocol:** `{unified['protocol_path']}`",
        f"- **Fires Evaluated:** `{unified['n_fires']}` historical wildfires (`{unified['n_fire_tier_pairs']}` fire-sensor pairs across `3` biomes)",
        "- **Locked Layer 3 Safety Hardening:** `lag_safety_buffer_s = 1800.0 s` (`30 min`), `gate_hold_horizon_s = 300.0 s` (`5 min`), Bellman Stage B safe-escape potentials, mid-transit CTM vehicle cut protection, causal graph-edge burnout cooldown, `G_lift` (`B = 10` risk buckets), and Exact HiGHS Space-Time MILP (`F in {2, 4, 8}`, primary `F = 4, C_van = 8, tau_load = 600 s`), with zero per-fire retuning.",
        f"- **Model-Output Disclaimer:** {unified['model_output_disclaimer']}",
        "",
        "## 1. Hard Verification Gates Scorecard",
        "",
        "| Gate | Criterion | Measured Value | Verdict |",
        "|---|---|---|---|",
        f"| `G1` | CTM mass error `< 1e-12`, `0` FIFO / monotonicity / false-lockout / VAN-entrapment errors, `100%` edge-by-edge MILP trip certification | `max_mass_err = {g1['max_mass_conservation_rel_err']:.2e}`, `fifo = {g1['fifo_violations_total']}`, `mono = {g1['monotonicity_violations_total']}`, `lockouts = {g1['false_last_exit_lockouts_total']}`, `van_entrap = {g1['van_entrapments_total']}` | `{'PASS' if g1['pass'] else 'FAIL'}` |",
        f"| `G2` | Single-core full-graph `S4` update `<= 10.0 s` & `G_lift` reverse routing `<= 1.0 s` (up to `43,826` edges) | `max_S4 = {g2['max_s4_router_full_graph_s']} s`, `max_Glift = {g2['max_glift_reverse_full_graph_s']} s`, `max_MILP_F4 = {g2['max_milp_F4_1core_wall_s']} s` | `{'PASS' if g2['pass'] else 'FAIL'}` |",
        f"| `G3` | `S4_entrap <= S3_entrap` across all pairs & `[-30, 0, +30] min` lag shifts; `MILP_S4 >= MILP_S3` & `MILP >= Greedy` | `civ_safe = {g3['civ_s4_le_s3_all_pairs_and_lags']}`, `milp_mono = {g3['milp_s4_ge_s3_and_beats_greedy_all_pairs']}`, pooled `MILP F4: {g3['pooled_milp_F4_s3_residents']} -> {g3['pooled_milp_F4_s4_residents']}` (vs. Greedy `{g3['pooled_greedy_F4_s3_residents']} -> {g3['pooled_greedy_F4_s4_residents']}`) | `{'PASS' if g3['pass'] else 'FAIL'}` |",
        "",
        "## 2. Primary Cross-Biome 7-Fire Matrix (Locked Hardened Protocol)",
        "",
        "| Fire (`Region / Biome`) | `N / E` | Sensor Tier | `S1 -> S3 -> S4` Peak Queue (veh) | `S1 -> S2 -> S3 -> S4` Entrapped (veh) | `S4` Gate Ticks | `MILP F=4` (`S3 -> S4`) | `Greedy F=4` (`S3 -> S4`) | `G_lift` Rev (ms) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    for fid in unified["fire_order"]:
        f = unified["fires"][fid]
        ns = f["network_stats"]
        for tk, tv in f["tiers_overview"].items():
            lines.append(
                f"| `{fid}` ({f['region']}) | `{ns['n_nodes']}/{ns['n_edges']}` | `{tk}` | "
                f"`{tv['S1_peak_q']:.0f} -> {tv['S3_peak_q']:.0f} -> {tv['S4_peak_q']:.0f}` | "
                f"`{tv['S1_entrapped']:.1f} -> {tv['S2_entrapped']:.1f} -> {tv['S3_entrapped']:.1f} -> {tv['S4_entrapped']:.1f}` | "
                f"`{tv['S4_gate_pass_ticks']}` | `{tv['milp_F4_S3']} -> {tv['milp_F4_S4']}` | "
                f"`{tv['greedy_F4_S3']} -> {tv['greedy_F4_S4']}` | `{tv['glift_reverse_ms']:.1f}` |"
            )

    lines.extend([
        "",
        "## 3. Provenance & Scientific Limitations",
        "",
        "- Every civilian queue, travel-time multiplier, simulated entrapment count, leave-by deadline, and assisted-rescue count is strictly a model output on reconstructed timing in simulated scenarios.",
        "- All 7 fires share the identical locked Layer 3 configuration (`lag_safety_buffer_s = 1800.0 s`, `gate_hold_horizon_s = 300.0 s`, `B = 10` risk buckets on `G_lift`) without per-fire retuning.",
        "- Full per-fire JSON summaries (`results_exp13/<fire_id>/summary.json`) store the complete `F in {2, 4, 8}` MILP sweep, unbuffered `0 s` ablation, partial-compliance `p in {0.25, 0.50, 0.75, 1.00}` curves, and `[-30, 0, +30] min` arrival-lag shift audits.",
    ])

    rep_path = RESULTS_EXP13 / "EXP13_UNIFIED_7FIRE_REPORT.md"
    rep_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[Exp 13] Wrote Markdown report -> {rep_path}", flush=True)
    return rep_path


def refresh_fire_tier_milp(
    fire_id: str,
    tier_key: str,
    *,
    use_stream_cache: bool = True,
) -> dict[str, Any]:
    """Re-evaluate locked CTM + exact HiGHS TD MILP (`F in {2, 4, 8}`) & Greedy `F=4` for one `(fire_id, tier_key)`.

    Asserts `<= 1e-6` civilian CTM parity against existing `results_exp13/<fire_id>/summary.json`
    so non-MILP stress blocks (`unbuffered_0s_comparator`, `partial_compliance_sweep`,
    `arrival_lag_shift_robustness`) remain 100% consistent without redundant re-simulation.
    """
    t0 = time.perf_counter()
    _configure_runtime_data_roots()
    summary_path = RESULTS_EXP13 / fire_id / "summary.json"
    if not summary_path.exists():
        raise FileNotFoundError(f"Cannot --refresh-milp without existing {summary_path}")
    prev_summary = json.loads(summary_path.read_text(encoding="utf-8"))
    prev_tier = prev_summary["sensor_tiers"][tier_key]

    bundle = load_exp13_fire_bundle(fire_id)
    snap: RealSnapshot = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]
    cfg_locked = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])

    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): max(1.0, float(pop) / float(cfg_locked.occupancy))
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    origin_fire_s = {
        nid: vm.fire_arrival_s
        for nid, vm in snap.village_meta.items()
        if vm.fire_arrival_s is not None
    }
    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors
    )
    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors, dt_s=cfg_locked.dt_s, target_cell_len_m=cfg_locked.target_cell_len_m
    )
    eval_edges = _compute_eval_edges(g, sctm, corridors)
    ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]

    adapter = bundle["adapters"][tier_key]
    stream, stream_s, cached = _load_or_eval_stream(
        fire_id, tier_key, adapter, g, ticks, eval_edges, use_cache=use_stream_cache
    )
    g_van_civ = build_van_passable_graph(g, stream, allow_thermal_van_corridors=False, block_threshold=cfg_locked.block_threshold)
    g_van_s4 = build_van_passable_graph(g, stream, allow_thermal_van_corridors=True, block_threshold=cfg_locked.block_threshold)

    strat_res: dict[str, StrategySimulationResult] = {}
    for s in ("S1", "S2", "S3", "S4"):
        strat_res[s] = run_strategy_simulation(
            g, vpop, snap.task.shelters, stream,
            strategy=s, adapter_name=f"{tier_key}:locked",
            corridors=corridors, shared_ctm=sctm,
            origin_fire_s=origin_fire_s, cfg=cfg_locked,
        )
        old_civ = prev_tier["strategies_locked"][s]["civilian_ctm"]
        for metric_k, new_v in (
            ("total_arrived_vehicles", strat_res[s].total_arrived_vehicles),
            ("total_simulated_entrapped_vehicles", strat_res[s].total_simulated_entrapped_vehicles),
            ("peak_network_queue_vehicles", strat_res[s].peak_network_queue_vehicles),
        ):
            diff = abs(float(new_v) - float(old_civ[metric_k]))
            if diff > 1.0e-5:
                raise AssertionError(
                    f"[{fire_id} | {tier_key} | {s}] CTM drift on {metric_k}: new={new_v} vs old={old_civ[metric_k]}"
                )

    fcfg4 = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    tot_van_entrap = 0
    g1_milp_ok = True
    g3_milp_ok = True

    milp_by_s_f4_dict: dict[str, dict[str, Any]] = {}
    for s in ("S1", "S2"):
        mr = solve_milp_deadline_rescue(snap, g_van_civ, strat_res[s].d_td_van, fleet_cfg=fcfg4, vulnerability_by_node=vuln_by_node)
        ok_c = _verify_milp_schedule(snap, g_van_civ, strat_res[s].d_td_van, fcfg4, mr)
        milp_by_s_f4_dict[s] = _rescue_to_dict(mr, ok_c)
        tot_van_entrap += int(mr.van_entrapments)
        g1_milp_ok = g1_milp_ok and ok_c and (mr.van_entrapments == 0)

    gr_s3 = solve_deadline_aware_rescue(snap, g_van_civ, strat_res["S3"].d_td_van, fleet_cfg=fcfg4, vulnerability_by_node=vuln_by_node)
    gr_s4 = solve_deadline_aware_rescue(snap, g_van_s4, strat_res["S4"].d_td_van, fleet_cfg=fcfg4, vulnerability_by_node=vuln_by_node)

    milp_sweep: dict[str, Any] = {}
    m3_f4_res = 0
    m4_f4_res = 0
    for f_vans in FLEET_F_SWEEP:
        fcfg = FleetConfig(F=f_vans, C_van=8, tau_load=600, shelter_constrained=False, K=0)
        inc_s3 = [gr_s3.certified_trips] if f_vans == 4 else None
        inc_s4 = [gr_s4.certified_trips] if f_vans == 4 else None
        m_s3 = solve_milp_deadline_rescue(
            snap, g_van_civ, strat_res["S3"].d_td_van, fleet_cfg=fcfg,
            vulnerability_by_node=vuln_by_node, additional_incumbents=inc_s3,
        )
        m_s4 = solve_milp_deadline_rescue(
            snap, g_van_s4, strat_res["S4"].d_td_van, fleet_cfg=fcfg,
            vulnerability_by_node=vuln_by_node, baseline_incumbent=m_s3.certified_trips,
            additional_incumbents=inc_s4,
        )
        ok3 = _verify_milp_schedule(snap, g_van_civ, strat_res["S3"].d_td_van, fcfg, m_s3)
        ok4 = _verify_milp_schedule(snap, g_van_s4, strat_res["S4"].d_td_van, fcfg, m_s4)
        tot_van_entrap += int(m_s3.van_entrapments + m_s4.van_entrapments)
        g1_milp_ok = g1_milp_ok and ok3 and ok4 and (m_s3.van_entrapments == 0) and (m_s4.van_entrapments == 0)
        g3_milp_ok = g3_milp_ok and (m_s4.residents_transported >= m_s3.residents_transported)
        d3 = _rescue_to_dict(m_s3, ok3)
        d4 = _rescue_to_dict(m_s4, ok4)
        if f_vans == 4:
            milp_by_s_f4_dict["S3"] = d3
            milp_by_s_f4_dict["S4"] = d4
            m3_f4_res = int(m_s3.residents_transported)
            m4_f4_res = int(m_s4.residents_transported)
        milp_sweep[f"F{f_vans}"] = {
            "F": f_vans,
            "S3": d3,
            "S4": d4,
            "delta_s4_minus_s3_residents": int(m_s4.residents_transported - m_s3.residents_transported),
        }

    g3_milp_ok = (
        g3_milp_ok
        and (m3_f4_res >= gr_s3.residents_transported)
        and (m4_f4_res >= gr_s4.residents_transported)
    )
    wall_s = round(time.perf_counter() - t0, 2)
    print(
        f"  [MILP-Refresh {fire_id} | {tier_key:17s}] "
        f"MILP(F4) S3={m3_f4_res}->S4={m4_f4_res} (vsGr {gr_s3.residents_transported}->{gr_s4.residents_transported}) | "
        f"g1_milp={g1_milp_ok} g3_milp={g3_milp_ok} | wall={wall_s}s",
        flush=True,
    )
    return {
        "fire_id": fire_id,
        "tier_key": tier_key,
        "wall_s": wall_s,
        "stream_eval_wall_s": round(stream_s, 3),
        "stream_from_cache": bool(cached),
        "milp_by_s_f4": milp_by_s_f4_dict,
        "milp_fleet_sweep": milp_sweep,
        "greedy_F4_comparator": {
            "S3": _rescue_to_dict(gr_s3),
            "S4": _rescue_to_dict(gr_s4),
            "milp_minus_greedy_S3_residents": int(m3_f4_res - gr_s3.residents_transported),
            "milp_minus_greedy_S4_residents": int(m4_f4_res - gr_s4.residents_transported),
        },
        "milp_F4_residents_delta": int(m4_f4_res - m3_f4_res),
        "greedy_F4_residents_delta": int(gr_s4.residents_transported - gr_s3.residents_transported),
        "tot_van_entrap": int(tot_van_entrap),
        "g1_milp_ok": bool(g1_milp_ok),
        "g3_milp_ok": bool(g3_milp_ok),
    }


def refresh_fires_milp_exp13(
    fires: Sequence[str],
    *,
    workers: int = 1,
    use_stream_cache: bool = True,
) -> list[dict[str, Any]]:
    """Refresh exact HiGHS MILP schedules across all sensor tiers of `fires` (longest-job-first)."""
    _fire_weight = {
        "eaton_2025": 300,
        "palisades_2025": 200,
        "camp_fire_2018": 100,
    }
    _tier_weight = {
        "pass4_geo_m03": 30,
        "pass4_viirs_polar": 20,
        "historical_oracle": 10,
    }
    jobs: list[tuple[int, str, str]] = []
    summaries_by_fire: dict[str, dict[str, Any]] = {}
    for fid in fires:
        p = RESULTS_EXP13 / fid / "summary.json"
        if not p.exists():
            raise FileNotFoundError(f"Missing summary {p} for --refresh-milp")
        d = json.loads(p.read_text(encoding="utf-8"))
        summaries_by_fire[fid] = d
        for tk in d["sensor_tiers"]:
            w = _fire_weight.get(fid, 50) + _tier_weight.get(tk, 5)
            jobs.append((-w, fid, tk))
    jobs.sort()

    results_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    if workers <= 1 or len(jobs) <= 1:
        for _, fid, tk in jobs:
            results_by_pair[(fid, tk)] = refresh_fire_tier_milp(fid, tk, use_stream_cache=use_stream_cache)
    else:
        with ProcessPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
            futs = {
                pool.submit(refresh_fire_tier_milp, fid, tk, use_stream_cache=use_stream_cache): (fid, tk)
                for _, fid, tk in jobs
            }
            for fut in as_completed(futs):
                pair = futs[fut]
                results_by_pair[pair] = fut.result()

    updated_summaries: list[dict[str, Any]] = []
    for fid in fires:
        d = summaries_by_fire[fid]
        tot_van_ent = 0
        g1_milp_all = True
        g3_milp_all = True
        for tk, tv in d["sensor_tiers"].items():
            res = results_by_pair[(fid, tk)]
            for s in ("S1", "S2", "S3", "S4"):
                tv["strategies_locked"][s]["assisted_rescue_milp_F4_C8_tau600"] = res["milp_by_s_f4"][s]
            tv["milp_fleet_sweep"] = res["milp_fleet_sweep"]
            tv["greedy_F4_comparator"] = res["greedy_F4_comparator"]
            tv["comparisons"]["S4_vs_S3"]["milp_F4_residents_delta"] = res["milp_F4_residents_delta"]
            tv["comparisons"]["S4_vs_S3"]["greedy_F4_residents_delta"] = res["greedy_F4_residents_delta"]
            tot_van_ent += int(res["tot_van_entrap"])
            g1_milp_all = g1_milp_all and bool(res["g1_milp_ok"])
            g3_milp_all = g3_milp_all and bool(res["g3_milp_ok"])

        fg1 = d["fire_gates"]["G1_invariants"]
        fg1["van_entrapments_total"] = int(tot_van_ent)
        fg1["pass"] = bool(
            g1_milp_all
            and float(fg1["max_mass_conservation_rel_err"]) < 1.0e-12
            and int(fg1["fifo_violations_total"]) == 0
            and int(fg1["monotonicity_violations_total"]) == 0
            and int(fg1["false_last_exit_lockouts_total"]) == 0
            and int(tot_van_ent) == 0
        )
        fg3 = d["fire_gates"]["G3_safety_and_milp_monotonicity"]
        fg3["milp_s4_ge_s3_and_beats_greedy"] = bool(g3_milp_all)
        fg3["pass"] = bool(fg3["civ_gating_never_increases_entrapment"] and g3_milp_all)
        d["generated_utc"] = utc_now_iso()
        out_p = RESULTS_EXP13 / fid / "summary.json"
        save_json(out_p, d)
        print(
            f"[Exp 13 MILP-Refresh] Updated {out_p} | G1={fg1['pass']} G3_civ={fg3['civ_gating_never_increases_entrapment']} G3_milp={fg3['milp_s4_ge_s3_and_beats_greedy']}",
            flush=True,
        )
        updated_summaries.append(d)
    return updated_summaries


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run Experiment 13 Unified 7-Fire 3-Biome Benchmark.")
    ap.add_argument("--fires", nargs="+", choices=list(ALL_SEVEN_FIRES), default=list(ALL_SEVEN_FIRES))
    ap.add_argument("--workers", type=int, default=1, help="Parallel worker processes across fires (each pinned to 1 thread).")
    ap.add_argument("--no-resume", action="store_true", help="Re-run fires even if per-fire summary.json exists.")
    ap.add_argument("--no-stream-cache", action="store_true")
    ap.add_argument("--g2-only", action="store_true", help="Run only the sequential 1-core Gate G2 latency audit.")
    ap.add_argument("--skip-g2", action="store_true", help="Skip the sequential 1-core Gate G2 latency audit.")
    ap.add_argument("--refresh-milp", action="store_true", help="Refresh MILP & Greedy rescue blocks across (fire, tier) pairs.")
    ap.add_argument("--aggregate-only", action="store_true")
    ap.add_argument("--write-report", dest="write_report", action="store_true", default=True)
    ap.add_argument("--no-write-report", dest="write_report", action="store_false")
    args = ap.parse_args(argv)

    RESULTS_EXP13.mkdir(parents=True, exist_ok=True)

    if args.g2_only:
        run_g2_1core_latency_audit(args.fires)
        return 0

    if args.refresh_milp:
        refresh_fires_milp_exp13(args.fires, workers=args.workers, use_stream_cache=not args.no_stream_cache)
        if set(args.fires) == set(ALL_SEVEN_FIRES):
            unified = aggregate_all_7fires(ALL_SEVEN_FIRES)
            if args.write_report:
                write_exp13_markdown_report(unified)
        return 0

    if not args.aggregate_only:
        if not args.skip_g2:
            run_g2_1core_latency_audit(args.fires)

        resume = not args.no_resume
        use_sc = not args.no_stream_cache
        if args.workers <= 1 or len(args.fires) <= 1:
            for fid in args.fires:
                run_single_fire_exp13(fid, resume=resume, use_stream_cache=use_sc)
        else:
            with ProcessPoolExecutor(max_workers=min(args.workers, len(args.fires))) as pool:
                futs = {
                    pool.submit(run_single_fire_exp13, fid, resume=resume, use_stream_cache=use_sc): fid
                    for fid in args.fires
                }
                for fut in as_completed(futs):
                    fid = futs[fut]
                    fut.result()
                    print(f"[Exp 13] Worker completed {fid}", flush=True)

    if set(args.fires) == set(ALL_SEVEN_FIRES) or args.aggregate_only:
        unified = aggregate_all_7fires(args.fires)
        if args.write_report:
            write_exp13_markdown_report(unified)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
