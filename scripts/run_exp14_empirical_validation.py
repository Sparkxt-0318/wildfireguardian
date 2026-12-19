#!/usr/bin/env python3
"""Experiment 14: Multi-Fire Empirical Evacuation Traffic & Route-Decision Validation Beyond Camp Fire.

Executes the pre-registered protocol (`results_exp14/PROTOCOL_EXP14_EMPIRICAL_VALIDATION.md`)
with strict separation of two scientific tracks:
  - Track 1 (Empirical Hindcast Fidelity - Model vs. Real Sensor Data):
      Evaluates frozen `SharedDynamicCTMNetwork` under unguided/myopic baselines (`S1`, `S2`,
      and Carr 2018 empirically calibrated departure-CDF sensitivity) against all 64 matched
      Caltrans PeMS 5-minute loop-detector stations across Kincade 2019, Glass 2020, and
      Silverado 2020 (zero cherry-picking), plus Uiseong-Andong 2025 KEC Dataset 148 VDS
      tables, Carr 2018 Evacuee Survey behavioral distributions, and Lahaina 2023 official
      UL FSRI / Hawaii AG timeline anchors.
  - Track 2 (Counterfactual Locked-Protocol Routing & Exact MILP Rescue Evaluation):
      Runs Experiment 13's exact locked Layer 3 hardened protocol (`lag_safety_buffer_s = 1800.0`,
      `gate_hold_horizon_s = 300.0`, `n_dispersion_batches = 6`, `gate_prob_threshold = 0.90`,
      `G_lift` `B = 10`, `FleetConfig(F=4, C_van=8, tau_load=600)`, `F in {2, 4, 8}`, zero
      per-fire retuning) across `S1..S4`, lag shifts `{-30, 0, +30} min`, and exact HiGHS MILP
      rescue on `kincade_2019`, `glass_2020`, `silverado_2020`, and `uiseong_yeongdeok_2025`.
      Every Track 2 output is strictly a counterfactual model output in simulated scenarios.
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
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from pyproj import Transformer
from scipy.spatial import cKDTree
from scipy.stats import pearsonr, spearmanr
from shapely.geometry import Point, shape
from shapely.ops import transform as shp_transform, unary_union
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json  # noqa: E402
from scripts.fetch_exp14_empirical_data import FIRE_SPECS  # noqa: E402
from scripts.run_exp10_multifire import (  # noqa: E402
    load_uiseong_fire_bundle,
    make_frozen_router_config,
)
from scripts.run_exp10_stress_tests import perturb_p1_time_shift  # noqa: E402
from scripts.run_exp13_unified_benchmark import (  # noqa: E402
    FLEET_F_SWEEP,
    LAG_SHIFT_MINUTES,
    LOCKED_GATE_HOLD_HORIZON_S,
    LOCKED_LAG_SAFETY_BUFFER_S,
    _compute_eval_edges,
    _rescue_to_dict,
    _strategy_to_dict,
    _verify_milp_schedule,
    load_exp13_lahaina_bundle,
    make_exp13_locked_router_config,
)
from src.corridor_lift_router import (  # noqa: E402
    CorridorLiftConfig,
    bucket_layered_backward_leave_by,
    bucket_layered_reverse_routing_tree,
    build_corridor_lifted_graph,
    detect_corridor_cut_stranding,
)
from src.ctm_traffic import (  # noqa: E402
    K_JAM_VEH_PER_M_PER_LANE,
    ROAD_CLASS_LANES,
    ROAD_CLASS_SAT_FLOW_VPS_PER_LANE,
    _scurve_departure_weights,
)
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta  # noqa: E402
from src.dynamic_router import (  # noqa: E402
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
from src.exp9_common import utc_now_iso  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.hazard_interface import (  # noqa: E402
    EXP8_CALIBRATED_SPOTTING_CFG,
    EdgeHazardState,
    HistoricalOracleAdapter,
    PASS4G4SpottingAdapter,
)
from src.model import DynamicGraph, RoundTripTask  # noqa: E402
from src.satellite_uncertainty import GEO_R_PIX_M  # noqa: E402

DATA_EXP14 = ROOT / "data_exp14"
RESULTS_EXP14 = ROOT / "results_exp14"
STREAM_CACHE_EXP14 = RESULTS_EXP14 / "_stream_cache"
UTC = timezone.utc

COUNTERFACTUAL_DISCLAIMER = (
    "All Track 2 routing, corridor redistribution, queue reduction, entrapment-exposure, "
    "leave-by, and MILP assisted-rescue metrics are strictly counterfactual model outputs "
    "in simulated scenarios; they are not claims of real-world lives saved."
)

CA_EXP14_FIRES: tuple[str, ...] = ("kincade_2019", "glass_2020", "silverado_2020")


def _load_sat_layers():
    path = ROOT / "results_sat_ablation" / "scripts" / "sat_layers.py"
    spec = importlib.util.spec_from_file_location("exp14_sat_layers", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. Empirical Weather & DEM Lookups for New California Fires
# ---------------------------------------------------------------------------

class ERA5HourlyWindCA:
    """Hourly ERA5-Land wind lookup for CA fires (supports gust speed & exact azimuth)."""

    def __init__(self, era5_json: dict[str, Any]) -> None:
        h = era5_json["hourly"]
        self.t_utc = np.array(
            [datetime.fromisoformat(s).replace(tzinfo=UTC).timestamp() for s in h["time"]],
            dtype=np.float64,
        )
        self.ws = np.array([float(v) if v is not None else 5.0 for v in h["wind_speed_10m"]], dtype=float)
        self.wg = np.array(
            [float(v) if v is not None else float(self.ws[i]) * 1.4 for i, v in enumerate(h.get("wind_gusts_10m", self.ws))],
            dtype=float,
        )
        self.wd = np.array([float(v) if v is not None else 0.0 for v in h["wind_direction_10m"]], dtype=float)

    def at(self, t_utc_s: float, use_gust: bool = True) -> tuple[float, float]:
        idx = int(np.clip(np.searchsorted(self.t_utc, float(t_utc_s)) - 1, 0, len(self.t_utc) - 1))
        spd = float(self.wg[idx] if use_gust else self.ws[idx])
        # Meteorological FROM deg -> spread azimuth TOWARD deg
        az_toward = (float(self.wd[idx]) + 180.0) % 360.0
        return max(1.0, spd), az_toward


class CopDEM30Lookup:
    """Bilinear elevation & slope (%) lookup from `base_copdem30.npz`."""

    def __init__(self, npz_path: Path, to_ll: Transformer) -> None:
        self.to_ll = to_ll
        with np.load(npz_path) as d:
            self.z = np.asarray(d["z"], dtype=np.float32)
            self.bounds = np.asarray(d["bounds"], dtype=np.float64)  # [w, s, e, n]
        gh, gw = self.z.shape
        w, s, e, n = [float(x) for x in self.bounds]
        self.w, self.s, self.e, self.n = w, s, e, n
        self.gh, self.gw = gh, gw
        mid_lat = 0.5 * (s + n)
        dx_m = max(1.0, (e - w) * 111320.0 * math.cos(math.radians(mid_lat)) / max(1, gw - 1))
        dy_m = max(1.0, (n - s) * 111320.0 / max(1, gh - 1))
        z_fill = np.where(np.isfinite(self.z), self.z, float(np.nanmedian(self.z)))
        gz_y, gz_x = np.gradient(z_fill, dy_m, dx_m)
        self.slope_pct = np.hypot(gz_x, gz_y) * 100.0

    def elev_and_slope(self, x: float, y: float) -> tuple[float | None, float]:
        lo, la = self.to_ll.transform(x, y)
        if not (self.w <= lo <= self.e and self.s <= la <= self.n):
            return None, 0.0
        fx = (lo - self.w) / max(1e-9, self.e - self.w) * (self.gw - 1)
        fy = (self.n - la) / max(1e-9, self.n - self.s) * (self.gh - 1)
        ix = int(np.clip(round(fx), 0, self.gw - 1))
        iy = int(np.clip(round(fy), 0, self.gh - 1))
        zv = float(self.z[iy, ix])
        sp = float(self.slope_pct[iy, ix])
        return (zv if math.isfinite(zv) else None), (sp if math.isfinite(sp) else 0.0)


# ---------------------------------------------------------------------------
# 2. Carr 2018 Evacuee Survey Empirical Behavioral Validation (Zenodo 4408243)
# ---------------------------------------------------------------------------

def run_carr_2018_survey_validation() -> dict[str, Any]:
    """Compute empirical departure-delay CDF, route-class shares, GPS compliance,
    household vehicles, and assistance rates from Wong et al. (2021) Carr Fire dataset."""
    csv_path = DATA_EXP14 / "raw" / "carr_2018" / "Wong_Carr_Wildfire_Dataset.csv"
    if not csv_path.exists():
        raise FileNotFoundError(f"Missing Carr survey CSV: {csv_path}")

    with csv_path.open(encoding="utf-8-sig") as f:
        r = csv.reader(f)
        h1 = next(r)
        _h2 = next(r)
        _h3 = next(r)
        rows = list(r)
    idx = {c: i for i, c in enumerate(h1)}

    def _parse_dt(d_str: str, t_str: str) -> datetime | None:
        d_str, t_str = d_str.strip(), t_str.strip()
        if not d_str or not t_str:
            return None
        m_d = re.search(r"(July|August)\s+(\d+)", d_str)
        if not m_d:
            return None
        mon = 7 if m_d.group(1) == "July" else 8
        day = int(m_d.group(2))
        m_t = re.search(r"(\d{1,2}):(\d{2})\s*(AM|PM)", t_str, re.I)
        if not m_t:
            return None
        hr, mn, ap = int(m_t.group(1)), int(m_t.group(2)), m_t.group(3).upper()
        if ap == "PM" and hr != 12:
            hr += 12
        if ap == "AM" and hr == 12:
            hr = 0
        return datetime(2018, mon, day, hr, mn)

    delays_all_h: list[float] = []
    delays_nonneg_h: list[float] = []
    delays_0_12_h: list[float] = []
    for row in rows:
        dt_o = _parse_dt(row[idx["Q6.2"]], row[idx["Q6.3"]])
        dt_d = _parse_dt(row[idx["Q13.3"]], row[idx["Q13.4"]])
        if dt_o and dt_d:
            dh = (dt_d - dt_o).total_seconds() / 3600.0
            if -48.0 <= dh <= 48.0:
                delays_all_h.append(dh)
                if dh >= 0.0:
                    delays_nonneg_h.append(dh)
                    if dh <= 12.0:
                        delays_0_12_h.append(dh)

    # Hourly empirical CDF over 0..12 h post-mandatory-order
    # Note: Qualtrics time options are hourly ("6:00 PM", "7:00 PM"), so dh == 0.0 means departed within [0, 1) h.
    arr12 = np.asarray(delays_0_12_h, dtype=float)
    hourly_edges_h = list(range(0, 13))
    # Map hourly rounded bin k -> cumulative fraction departing by end of hour (k + 1), i.e., t = 1..12 h
    emp_cdf_by_hour: dict[str, float] = {}
    emp_pdf_12h: list[float] = []
    for hr in range(12):
        cnt = int(np.sum((arr12 >= hr) & (arr12 < hr + 1))) if hr < 11 else int(np.sum(arr12 >= 11))
        emp_pdf_12h.append(cnt / max(1, len(arr12)))
    cum = 0.0
    for hr, p in enumerate(emp_pdf_12h):
        cum += p
        emp_cdf_by_hour[f"<= {hr + 1}h"] = round(min(1.0, cum), 4)

    # Compare empirical post-order CDF (evaluated at t = 1..12 h) against logistic S-curve t_mob sweep
    scurve_fits: dict[str, Any] = {}
    n_steps_12h = (12 * 3600) // 15
    emp_cdf_vec = np.array([emp_cdf_by_hour[f"<= {h}h"] for h in range(1, 13)], dtype=float)
    for t_mob_s in (1800, 3600, 5400, 7200, 10800):
        w_sc = _scurve_departure_weights(n_steps_12h, 15, t_mob_s=t_mob_s)
        cdf_sc = np.cumsum(w_sc)
        sc_hr = np.array([float(cdf_sc[min(n_steps_12h - 1, h * 240 - 1)]) for h in range(1, 13)], dtype=float)
        diff = np.abs(sc_hr - emp_cdf_vec)
        scurve_fits[f"t_mob_{t_mob_s}s"] = {
            "t_mob_s": t_mob_s,
            "ks_max_abs_diff": round(float(np.max(diff)), 4),
            "cdf_rmse": round(float(np.sqrt(np.mean(diff ** 2))), 4),
            "scurve_cdf_1h_to_6h": [round(float(x), 4) for x in sc_hr[:6]],
        }

    # Road class route shares (Q14.3_1..4)
    road_shares = {}
    for col, label in (
        ("Q14.3_1", "highways"),
        ("Q14.3_2", "major_local_roads"),
        ("Q14.3_3", "minor_local_roads"),
        ("Q14.3_4", "rural_roads"),
    ):
        vals = [float(row[idx[col]]) for row in rows if row[idx[col]].strip().replace(".", "", 1).isdigit()]
        road_shares[label] = {
            "n": len(vals),
            "mean_pct": round(float(np.mean(vals)), 2),
            "median_pct": round(float(np.median(vals)), 2),
        }

    # Mode & vehicles per household (Q13.7 & Q32.8_1)
    mode_cnt = Counter(row[idx["Q13.7"]].strip() for row in rows if row[idx["Q13.7"]].strip())
    n_mode = sum(mode_cnt.values())
    personal_veh_cnt = (
        mode_cnt["One personal vehicle"]
        + mode_cnt["Two personal vehicles"]
        + mode_cnt["More than two personal vehicles"]
    )
    est_veh_per_hh_list = []
    occ_ratios = []
    for row in rows:
        m_s = row[idx["Q13.7"]].strip()
        v_n = None
        if m_s == "One personal vehicle":
            v_n = 1.0
        elif m_s == "Two personal vehicles":
            v_n = 2.0
        elif m_s == "More than two personal vehicles":
            v_n = 3.0
        if v_n is not None:
            est_veh_per_hh_list.append(v_n)
            hh_s = row[idx["Q32.8_1"]].strip()
            if hh_s.isdigit() and int(hh_s) > 0:
                occ_ratios.append(float(int(hh_s)) / v_n)

    # GPS / smartphone navigation adoption (Q14.4)
    gps_cnt = Counter(row[idx["Q14.4"]].strip() for row in rows if row[idx["Q14.4"]].strip())
    n_gps = sum(gps_cnt.values())

    # Vulnerability & non-driving / shared transport assistance (Q32.8_4/5, Q35.10)
    hh_65 = [int(row[idx["Q32.8_4"]].strip()) for row in rows if row[idx["Q32.8_4"]].strip().isdigit()]
    hh_dis = [int(row[idx["Q32.8_5"]].strip()) for row in rows if row[idx["Q32.8_5"]].strip().isdigit()]
    ride_dur = Counter(row[idx["Q35.10"]].strip() for row in rows if row[idx["Q35.10"]].strip())
    n_ride = sum(ride_dur.values())

    # Self-reported evacuation duration (Q14.7)
    durs = []
    for row in rows:
        try:
            v = float(row[idx["Q14.7"]].strip())
            if 0.0 < v <= 24.0:
                durs.append(v)
        except Exception:
            pass

    out = {
        "schema_version": "exp14.carr_survey_validation.v1",
        "generated_utc": utc_now_iso(),
        "source": "Zenodo 4408243 (Wong, Walker & Shaheen 2021, Wong_Carr_Wildfire_Dataset.csv)",
        "n_total_respondents": len(rows),
        "n_evacuees_mode_reported": n_mode,
        "departure_delay_empirical": {
            "n_paired_order_and_departure": len(delays_all_h),
            "n_pre_order_shadow_evacuees": sum(1 for x in delays_all_h if x < 0.0),
            "pre_order_shadow_share": round(sum(1 for x in delays_all_h if x < 0.0) / max(1, len(delays_all_h)), 4),
            "n_post_order_0_to_12h": len(delays_0_12_h),
            "post_order_0_12h_p50_h": round(float(np.percentile(arr12, 50)), 2),
            "post_order_0_12h_p75_h": round(float(np.percentile(arr12, 75)), 2),
            "post_order_0_12h_p90_h": round(float(np.percentile(arr12, 90)), 2),
            "post_order_0_12h_mean_h": round(float(np.mean(arr12)), 2),
            "empirical_pdf_hourly_0_to_12h": [round(float(x), 4) for x in emp_pdf_12h],
            "empirical_cdf_by_hour": emp_cdf_by_hour,
            "scurve_mobilization_comparison": scurve_fits,
            "best_matching_scurve": min(scurve_fits.values(), key=lambda x: x["cdf_rmse"]),
        },
        "route_class_shares": road_shares,
        "gps_navigation_compliance": {
            "n": n_gps,
            "did_not_use_count": int(gps_cnt["No"]),
            "did_not_use_share": round(gps_cnt["No"] / max(1, n_gps), 4),
            "frequently_followed_count": int(gps_cnt["Yes, and I frequently followed the instructions"]),
            "frequently_followed_share": round(gps_cnt["Yes, and I frequently followed the instructions"] / max(1, n_gps), 4),
            "rarely_followed_count": int(gps_cnt["Yes, but I rarely followed the instructions"]),
            "rarely_followed_share": round(gps_cnt["Yes, but I rarely followed the instructions"] / max(1, n_gps), 4),
            "behavioral_implication": (
                "87.3% did not use smartphone/GPS routing; validates unguided S1 static familiar routing "
                "as the empirical baseline and motivates partial-compliance sweeps (p < 1.0)."
            ),
        },
        "vehicle_and_occupancy": {
            "n": n_mode,
            "personal_vehicle_share": round(personal_veh_cnt / max(1, n_mode), 4),
            "one_vehicle_share": round(mode_cnt["One personal vehicle"] / max(1, n_mode), 4),
            "two_vehicle_share": round(mode_cnt["Two personal vehicles"] / max(1, n_mode), 4),
            "gt_two_vehicle_share": round(mode_cnt["More than two personal vehicles"] / max(1, n_mode), 4),
            "non_personal_or_assisted_share": round((n_mode - personal_veh_cnt) / max(1, n_mode), 4),
            "mean_vehicles_per_evac_hh": round(float(np.mean(est_veh_per_hh_list)), 3),
            "empirical_residents_per_vehicle_mean": round(float(np.mean(occ_ratios)), 3) if occ_ratios else None,
            "empirical_residents_per_vehicle_median": round(float(np.median(occ_ratios)), 3) if occ_ratios else None,
        },
        "vulnerability_and_shared_assistance": {
            "hh_with_65_plus_share": round(sum(1 for x in hh_65 if x > 0) / max(1, len(hh_65)), 4),
            "hh_with_disability_share": round(sum(1 for x in hh_dis if x > 0) / max(1, len(hh_dis)), 4),
            "n_shared_transport_resp": n_ride,
            "provided_non_hh_ride_during_evac_share": round(ride_dur["Yes, provided"] / max(1, n_ride), 4),
            "offered_or_provided_non_hh_ride_share": round(
                (ride_dur["Yes, provided"] + ride_dur["Yes, offered but did not provide"]) / max(1, n_ride), 4
            ),
        },
        "self_reported_evacuation_duration_h": {
            "n": len(durs),
            "p25": round(float(np.percentile(durs, 25)), 2),
            "p50": round(float(np.percentile(durs, 50)), 2),
            "p75": round(float(np.percentile(durs, 75)), 2),
            "p90": round(float(np.percentile(durs, 90)), 2),
            "mean": round(float(np.mean(durs)), 2),
        },
    }
    atomic_write_json(RESULTS_EXP14 / "carr_2018_survey_validation.json", out)
    return out


def build_carr_empirical_departure_weights(n_steps: int, dt_s: int, carr_out: dict[str, Any]) -> np.ndarray:
    """Convert Carr 2018 empirical hourly post-order PDF (0..12 h) into smooth 15-s step weights."""
    pdf_hr = np.asarray(carr_out["departure_delay_empirical"]["empirical_pdf_hourly_0_to_12h"], dtype=float)
    w = np.zeros(n_steps, dtype=float)
    steps_per_hr = max(1, 3600 // dt_s)
    for h_idx, p_h in enumerate(pdf_hr):
        i0 = h_idx * steps_per_hr
        i1 = min(n_steps, (h_idx + 1) * steps_per_hr)
        if i0 < n_steps and i1 > i0:
            # Smooth triangular ramp within hour 0 to avoid an unphysical step discontinuity at t = 0
            seg_n = i1 - i0
            if h_idx == 0:
                ramp = np.linspace(0.25, 1.0, seg_n)
                w[i0:i1] = p_h * (ramp / ramp.sum())
            else:
                w[i0:i1] = p_h / float(seg_n)
    s = float(w.sum())
    return (w / s) if s > 0.0 else _scurve_departure_weights(n_steps, dt_s, t_mob_s=3600)


# ---------------------------------------------------------------------------
# 3. Grounded California Fire Bundle Builder (`kincade_2019`, `glass_2020`, `silverado_2020`)
# ---------------------------------------------------------------------------

def load_exp14_ca_fire_bundle(fire_id: str) -> dict[str, Any]:
    """Construct complete RealSnapshot, matched detector metadata, historical_oracle adapter,
    and causal PASS4G4SpottingAdapter (`pass4_geo_m03`) for an Exp 14 California fire."""
    spec = FIRE_SPECS[fire_id]
    fdir = DATA_EXP14 / fire_id
    sat_dir = DATA_EXP14 / "sat_cache" / fire_id

    g_raw = json.loads((fdir / "graph.json").read_text(encoding="utf-8"))
    demo_raw = json.loads((fdir / "demographics_mapped.json").read_text(encoding="utf-8"))
    snap_det = json.loads((fdir / "detectors_snapped.json").read_text(encoding="utf-8"))
    pems_raw = json.loads((fdir / "pems_parsed.json").read_text(encoding="utf-8"))
    era5_raw = json.loads((fdir / "era5_hourly.json").read_text(encoding="utf-8"))
    perim_gj = json.loads((fdir / "calfire_perimeter.geojson").read_text(encoding="utf-8"))

    epsg = int(spec["epsg"])
    to_utm = Transformer.from_crs(4326, epsg, always_xy=True)
    to_ll = Transformer.from_crs(epsg, 4326, always_xy=True)
    H = int(spec["horizon_s"])
    sim_epoch = datetime.fromisoformat(spec["sim_start_utc"].replace("Z", "+00:00")).timestamp()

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

    # Project CAL FIRE FRAP historical burned area perimeter into UTM
    perim_ll = unary_union([shape(ft["geometry"]) for ft in perim_gj["features"]])
    perim_utm = shp_transform(lambda x, y, z=None: to_utm.transform(x, y), perim_ll)
    perim_road_buf = prep(perim_utm.buffer(180.0))  # 180 m radiant heat / flame-impingement road blockage envelope
    perim_4km_buf = prep(perim_utm.buffer(4000.0))

    # Load GOES-17 ABI-L2-FDCC active-fire detections for both historical_oracle timing and causal M03 stream
    fdcc_npz = np.load(sat_dir / "base_goes17_fdcc.npz")
    fd_lo = np.asarray(fdcc_npz["lon"], dtype=float)
    fd_la = np.asarray(fdcc_npz["lat"], dtype=float)
    fd_t = np.asarray(fdcc_npz["t_end_utc_s"], dtype=float)
    fd_x, fd_y = to_utm.transform(fd_lo, fd_la)
    fd_xy_all = np.column_stack([fd_x, fd_y]) if len(fd_t) else np.zeros((0, 2), dtype=float)

    # Filter detections near burned area perimeter for historical_oracle arrival reconstruction
    perim_2500_buf = prep(perim_utm.buffer(2500.0))
    in_fire_idx = [i for i in range(len(fd_t)) if perim_2500_buf.contains(Point(float(fd_x[i]), float(fd_y[i])))]
    if in_fire_idx:
        ora_xy = fd_xy_all[in_fire_idx]
        ora_t_rel = fd_t[in_fire_idx] - sim_epoch
        # Earliest detection per spatial point using KDTree radius query (2.2 km GOES pixel footprint)
        ora_tree = cKDTree(ora_xy)
    else:
        ora_xy = np.zeros((0, 2), dtype=float)
        ora_t_rel = np.zeros(0, dtype=float)
        ora_tree = None

    def _oracle_arrival_s(px: float, py: float) -> int | None:
        if ora_tree is None or len(ora_t_rel) == 0:
            return None
        nbrs = ora_tree.query_ball_point([px, py], r=2400.0)
        if nbrs:
            t_min = float(np.min(ora_t_rel[nbrs]))
        else:
            dist, idx_nn = ora_tree.query([px, py], k=1)
            t_min = float(ora_t_rel[int(idx_nn)]) + float(dist) / 1.2
        if t_min >= H:
            return None
        return int(max(0, round(t_min)))

    # Build ground-truth edge blockage intervals B[e] and node blockage VBlock[v]
    B: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    VBlock: list[list[tuple[int, int]]] = [[] for _ in range(N)]
    n_edges_burned = 0
    n_edges_chp_blocked = 0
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
        # Documented CHP tollway blockages on Silverado Fire (SR-133/241/261 blocked ~07:00 PDT = t=1800 s)
        if fire_id == "silverado_2020" and t_blk is None:
            ref_s = str(edges_list[e].get("ref") or "")
            if any(tok in ref_s for tok in ("241", "261", "133")) and perim_4km_buf.contains(pt):
                t_blk = 1800
                n_edges_chp_blocked += 1
        if t_blk is not None and t_blk < H:
            B[e] = [(t_blk, H)]

    for v in range(N):
        pt = Point(node_xy[v][0], node_xy[v][1])
        if perim_road_buf.contains(pt):
            tv = _oracle_arrival_s(node_xy[v][0], node_xy[v][1])
            if tv is not None and tv < H:
                VBlock[v] = [(tv, H)]

    # Snap shelter anchors strictly outside burned area perimeter to nearest unburned road node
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
                capacity=10000,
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

    # Build VillageMeta, origin_pop, and vuln_by_node from exact mapped ACS 5-yr demographics
    mapping = demo_raw["mapping_acs"]
    per_orig = mapping["per_origin"]
    village_meta: dict[int, VillageMeta] = {}
    vpop: dict[int, float] = {}
    vuln_by_node: dict[int, dict[str, float]] = {}
    villages: list[int] = []
    demands: dict[int, int] = {}

    # Aggregate if two origin clusters happen to share the same graph node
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
                "name": oid,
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
        fa = VBlock[v][0][0] if VBlock[v] else None
        villages.append(v)
        dem_v = int(rec["demand_residents"])
        demands[v] = dem_v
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
            area=fire_id,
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
        snapshot_id=f"{fire_id}_{spec['eval_date_local']}",
        issue_label=spec["sim_start_utc"],
        data_source=f"CAL FIRE FRAP + GOES-17 FDCC ({fire_id})",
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

    # Causal PASS4G4SpottingAdapter (`pass4_geo_m03`: GOES-17 FDCC + GOES-16 CMI + L2* ERA5/MODIS + CopDEM 30 m)
    sat = _load_sat_layers()
    wind = ERA5HourlyWindCA(era5_raw)
    dem = CopDEM30Lookup(sat_dir / "base_copdem30.npz", to_ll)
    l2_layer = sat.L2MoistureLayer(sat_dir) if (sat_dir / "l2_era5_hourly.npz").exists() else None

    g_xy: list[tuple[float, float]] = []
    g_t: list[float] = []
    g_r: list[float] = []
    g_el: list[float] = []
    n_fdcc_used = 0
    n_cmi_used = 0

    for i in range(len(fd_t)):
        t_rel = float(fd_t[i] - sim_epoch)
        if -12 * 3600.0 <= t_rel <= H + 3600.0:
            xi, yi = float(fd_x[i]), float(fd_y[i])
            el, _ = dem.elev_and_slope(xi, yi)
            g_xy.append((xi, yi))
            g_t.append(t_rel)
            g_r.append(float(GEO_R_PIX_M))
            g_el.append(el if el is not None else float("nan"))
            n_fdcc_used += 1

    p_radc = sat_dir / "l1_goes17_radc_5min.npz"
    if p_radc.exists():
        try:
            alo, ala, atu, _ = sat.detect_l1_mir_tir_anomalies(
                p_radc, tz_offset_hours=float(spec["tz_offset_h"]), inner_bbox=spec["core_evac_bbox_wse_n"]
            )
            if len(atu) > 0:
                xs_c, ys_c = to_utm.transform(alo, ala)
                for xi, yi, tui in zip(np.asarray(xs_c).tolist(), np.asarray(ys_c).tolist(), atu.tolist()):
                    t_rel = float(tui - sim_epoch)
                    if -6 * 3600.0 <= t_rel <= H + 3600.0:
                        el, _ = dem.elev_and_slope(float(xi), float(yi))
                        g_xy.append((float(xi), float(yi)))
                        g_t.append(t_rel)
                        g_r.append(float(GEO_R_PIX_M))
                        g_el.append(el if el is not None else float("nan"))
                        n_cmi_used += 1
        except Exception:
            pass

    oracle_adapter = HistoricalOracleAdapter()
    geo_adapter = PASS4G4SpottingAdapter(
        fire_xy=np.asarray(g_xy, dtype=float) if g_xy else np.zeros((0, 2), dtype=float),
        fire_t_s=np.asarray(g_t, dtype=float),
        fire_radius_m=np.asarray(g_r, dtype=float),
        fire_elev_m=np.asarray(g_el, dtype=float),
        wind_fn=lambda t_s: wind.at(sim_epoch + t_s, use_gust=True),
        dem=lambda x, y: dem.elev_and_slope(x, y),
        l2_layer=l2_layer,
        xy_to_lonlat=lambda x, y: to_ll.transform(x, y),
        epoch_utc_s=sim_epoch,
        upstream_mode="wind_ellipse",
        g4_overrides={"vh_default_m": 8.0},
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class="chaparral_shrub",
        spatial_cell_m=300.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(H),
    )

    return {
        "fire_id": fire_id,
        "display_name": spec["display_name"],
        "biome": spec["biome"],
        "eval_date_local": spec["eval_date_local"],
        "sim_start_utc": spec["sim_start_utc"],
        "tz_offset_h": float(spec["tz_offset_h"]),
        "horizon_s": H,
        "snap": snap,
        "vpop": vpop,
        "vuln_by_node": vuln_by_node,
        "t_mob_s": 3600,
        "occupancy": 1.8,
        "detectors_snapped": snap_det,
        "pems_parsed": pems_raw,
        "adapters": {
            "historical_oracle": oracle_adapter,
            "pass4_geo_m03": geo_adapter,
        },
        "graph_and_hazard_stats": {
            "n_nodes": N,
            "n_edges": E,
            "n_origins": len(villages),
            "n_shelters": len(shelters),
            "n_edges_burned_oracle": n_edges_burned,
            "n_edges_chp_blocked_oracle": n_edges_chp_blocked,
            "goes17_fdcc_pixels_used": n_fdcc_used,
            "goes16_cmi_anomalies_used": n_cmi_used,
            "l2_moisture_loaded": l2_layer is not None,
        },
        "demographics_totals": mapping["totals"],
    }


# ---------------------------------------------------------------------------
# 4. Track 1 Empirical Hindcast Fidelity Metrics (All Matched Stations, Zero Cherry-Picking)
# ---------------------------------------------------------------------------

def _first_sustained_onset_min(speeds: np.ndarray, threshold_kmh: float, min_consec: int = 2) -> float | None:
    """Return first timestamp (minutes from sim start) with `>= min_consec` consecutive bins below threshold."""
    run = 0
    for i, v in enumerate(speeds):
        if math.isfinite(float(v)) and float(v) < threshold_kmh:
            run += 1
            if run >= min_consec:
                return float((i - min_consec + 1) * 5)
        else:
            run = 0
    return None


def evaluate_track1_pems_hindcast(
    bundle: dict[str, Any],
    sim_res: StrategySimulationResult,
    *,
    label: str,
) -> dict[str, Any]:
    """Compare simulated 5-minute CTM edge telemetry against ALL matched PeMS detector stations."""
    matched = bundle["detectors_snapped"]["matched"]
    pems_stations = bundle["pems_parsed"]["stations"]
    sim_start_utc = datetime.fromisoformat(bundle["sim_start_utc"].replace("Z", "+00:00"))
    tz_off = timedelta(hours=float(bundle["tz_offset_h"]))
    sim_start_local = (sim_start_utc + tz_off).replace(tzinfo=None)
    H_min = bundle["horizon_s"] // 60
    n_bins = H_min // 5

    # Build target local HH:MM strings for each 5-min bin in [0, H)
    target_tods = [(sim_start_local + timedelta(minutes=5 * k)).strftime("%Y-%m-%d %H:%M") for k in range(n_bins)]

    per_station: list[dict[str, Any]] = []
    obs_dir_flow: dict[str, float] = defaultdict(float)
    sim_dir_flow: dict[str, float] = defaultdict(float)
    obs_dir_peak_flow: dict[str, float] = defaultdict(float)
    sim_dir_peak_flow: dict[str, float] = defaultdict(float)

    for m in matched:
        det = m["detector"]
        e_idx = int(m["edge_idx"])
        direction = m["direction"]
        sim_pts = sim_res.edge_timeseries.get(e_idx, [])
        pems_ser = pems_stations.get(det, {}).get("series", [])
        obs_by_t = {pt["t_local"]: pt for pt in pems_ser}

        obs_spd, sim_spd = [], []
        obs_flw, sim_flw = [], []
        rout_spd = []
        for k, t_loc in enumerate(target_tods):
            if k >= len(sim_pts) or t_loc not in obs_by_t:
                continue
            op = obs_by_t[t_loc]
            sp = sim_pts[k]
            obs_spd.append(float(op["speed_kmh"]))
            sim_spd.append(float(sp["speed_kmh"]))
            obs_flw.append(float(op["flow_vph_total"]))
            sim_flw.append(float(sp["flow_vph_total"]))
            if op.get("routine_speed_kmh") is not None:
                rout_spd.append(float(op["routine_speed_kmh"]))

        if len(obs_spd) < 10:
            continue

        o_v = np.asarray(obs_spd, dtype=float)
        s_v = np.asarray(sim_spd, dtype=float)
        o_q = np.asarray(obs_flw, dtype=float)
        s_q = np.asarray(sim_flw, dtype=float)

        # Normalize flows to [0, 1] peak shape for waveform correlation
        o_qn = o_q / max(1.0, float(np.max(o_q)))
        s_qn = s_q / max(1.0, float(np.max(s_q)))

        rmse_v = float(np.sqrt(np.mean((s_v - o_v) ** 2)))
        mae_v = float(np.mean(np.abs(s_v - o_v)))
        min_v_obs = float(np.min(o_v))
        min_v_sim = float(np.min(s_v))
        min_v_err = min_v_sim - min_v_obs

        # Congestion onset: sustained drop below 75% of free-flow/routine median (capped at 80 km/h)
        ff_obs = float(np.median(rout_spd)) if rout_spd else float(np.percentile(o_v, 90))
        ff_sim = float(np.percentile(s_v, 95)) if np.max(s_v) > 0 else 105.0
        thr_obs = min(80.0, 0.75 * ff_obs)
        thr_sim = min(80.0, 0.75 * ff_sim)
        onset_obs = _first_sustained_onset_min(o_v, thr_obs, min_consec=2)
        onset_sim = _first_sustained_onset_min(s_v, thr_sim, min_consec=2)
        onset_err = (onset_sim - onset_obs) if (onset_obs is not None and onset_sim is not None) else None

        def _safe_corr(a: np.ndarray, b: np.ndarray):
            if np.std(a) < 1e-6 or np.std(b) < 1e-6:
                return None, None
            sp_r = float(spearmanr(a, b).statistic)
            pe_r = float(pearsonr(a, b).statistic)
            return (round(sp_r, 4) if math.isfinite(sp_r) else None), (round(pe_r, 4) if math.isfinite(pe_r) else None)

        spd_spear, spd_pears = _safe_corr(o_v, s_v)
        flw_spear, flw_pears = _safe_corr(o_qn, s_qn)

        # Accumulate directional corridor totals (all 12h + peak 4h)
        obs_dir_flow[direction] += float(np.mean(o_q))
        sim_dir_flow[direction] += float(np.mean(s_q))
        obs_dir_peak_flow[direction] += float(np.max(o_q))
        sim_dir_peak_flow[direction] += float(np.max(s_q))

        per_station.append({
            "detector": det,
            "pems_vds_id": m["pems_vds_id"],
            "direction": direction,
            "edge_id": m["edge_id"],
            "edge_idx": e_idx,
            "snap_distance_m": m["snap_distance_m"],
            "n_aligned_5min_bins": len(o_v),
            "speed_rmse_kmh": round(rmse_v, 2),
            "speed_mae_kmh": round(mae_v, 2),
            "min_speed_obs_kmh": round(min_v_obs, 2),
            "min_speed_sim_kmh": round(min_v_sim, 2),
            "min_speed_err_kmh": round(min_v_err, 2),
            "mean_flow_obs_vph": round(float(np.mean(o_q)), 1),
            "mean_flow_sim_vph": round(float(np.mean(s_q)), 1),
            "peak_flow_obs_vph": round(float(np.max(o_q)), 1),
            "peak_flow_sim_vph": round(float(np.max(s_q)), 1),
            "onset_obs_min": onset_obs,
            "onset_sim_min": onset_sim,
            "onset_err_min": round(onset_err, 1) if onset_err is not None else None,
            "obs_congested": onset_obs is not None,
            "sim_congested": onset_sim is not None,
            "speed_spearman": spd_spear,
            "speed_pearson": spd_pears,
            "norm_flow_spearman": flw_spear,
            "norm_flow_pearson": flw_pears,
        })

    # Aggregate across ALL matched stations (strictly no cherry-picking)
    rmses = [x["speed_rmse_kmh"] for x in per_station]
    min_errs = [abs(x["min_speed_err_kmh"]) for x in per_station]
    flw_sp = [x["norm_flow_spearman"] for x in per_station if x["norm_flow_spearman"] is not None]
    flw_pe = [x["norm_flow_pearson"] for x in per_station if x["norm_flow_pearson"] is not None]
    spd_sp = [x["speed_spearman"] for x in per_station if x["speed_spearman"] is not None]
    onset_errs = [x["onset_err_min"] for x in per_station if x["onset_err_min"] is not None]
    abs_onset_errs = [abs(e) for e in onset_errs]

    # Directional corridor flow-share MAE (N vs S)
    tot_obs = sum(obs_dir_flow.values())
    tot_sim = sum(sim_dir_flow.values())
    obs_shares = {d: round(obs_dir_flow[d] / max(1e-9, tot_obs), 4) for d in ("N", "S")}
    sim_shares = {d: round(sim_dir_flow[d] / max(1e-9, tot_sim), 4) for d in ("N", "S")} if tot_sim > 0 else {"N": 0.0, "S": 0.0}
    dir_share_mae = round(float(np.mean([abs(sim_shares[d] - obs_shares[d]) for d in ("N", "S")])), 4)

    # Fundamental diagram comparison (measured routine vs evacuation vs frozen CTM)
    fd_raw = bundle["pems_parsed"]["fundamental_diagram"]
    fd_rout = fd_raw.get("routine", {})
    fd_evac = fd_raw.get("evacuation", {})
    ctm_mw_q_cap = round(ROAD_CLASS_SAT_FLOW_VPS_PER_LANE["motorway"] * 3600.0, 1)  # 1980.0 veh/h/lane
    ctm_k_jam = round(K_JAM_VEH_PER_M_PER_LANE * 1000.0, 1)  # 135.0 veh/km/lane
    evac_vs_rout_speed_deltas = {}
    for bk, ev_b in fd_evac.get("bins", {}).items():
        rt_b = fd_rout.get("bins", {}).get(bk)
        if rt_b:
            evac_vs_rout_speed_deltas[bk] = round(ev_b["speed_mean_kmh"] - rt_b["speed_mean_kmh"], 2)

    return {
        "hindcast_label": label,
        "strategy": sim_res.strategy,
        "n_matched_stations_evaluated": len(per_station),
        "n_obs_congested_stations": sum(1 for x in per_station if x["obs_congested"]),
        "n_sim_congested_stations": sum(1 for x in per_station if x["sim_congested"]),
        "n_both_congested_stations": len(onset_errs),
        "speed_rmse_kmh_median": round(float(np.median(rmses)), 2) if rmses else None,
        "speed_rmse_kmh_iqr": [round(float(np.percentile(rmses, 25)), 2), round(float(np.percentile(rmses, 75)), 2)] if rmses else None,
        "speed_rmse_kmh_mean": round(float(np.mean(rmses)), 2) if rmses else None,
        "peak_congestion_min_speed_mae_kmh": round(float(np.mean(min_errs)), 2) if min_errs else None,
        "onset_err_min_median": round(float(np.median(onset_errs)), 1) if onset_errs else None,
        "onset_abs_err_min_median": round(float(np.median(abs_onset_errs)), 1) if abs_onset_errs else None,
        "onset_abs_err_min_iqr": [round(float(np.percentile(abs_onset_errs, 25)), 1), round(float(np.percentile(abs_onset_errs, 75)), 1)] if abs_onset_errs else None,
        "norm_flow_spearman_median": round(float(np.median(flw_sp)), 4) if flw_sp else None,
        "norm_flow_spearman_iqr": [round(float(np.percentile(flw_sp, 25)), 4), round(float(np.percentile(flw_sp, 75)), 4)] if flw_sp else None,
        "norm_flow_pearson_median": round(float(np.median(flw_pe)), 4) if flw_pe else None,
        "speed_spearman_median": round(float(np.median(spd_sp)), 4) if spd_sp else None,
        "n_stations_with_valid_speed_corr": len(spd_sp),
        "corridor_direction_flow_shares": {
            "observed_mean_flow_share": obs_shares,
            "simulated_mean_flow_share": sim_shares,
            "direction_flow_share_mae": dir_share_mae,
        },
        "fundamental_diagram_comparison": {
            "measured_routine_free_flow_kmh": fd_rout.get("free_flow_v_k_lt_10_kmh"),
            "measured_evac_free_flow_kmh": fd_evac.get("free_flow_v_k_lt_10_kmh"),
            "measured_routine_q_p99_vph_lane": fd_rout.get("q_p99_vph_lane"),
            "measured_evac_q_p99_vph_lane": fd_evac.get("q_p99_vph_lane"),
            "measured_evac_k_p99_vpkml": fd_evac.get("k_p99_vpkml"),
            "evac_minus_routine_speed_by_density_bin_kmh": evac_vs_rout_speed_deltas,
            "frozen_ctm_motorway_q_cap_vph_lane": ctm_mw_q_cap,
            "frozen_ctm_k_jam_vpkml": ctm_k_jam,
            "ctm_vs_measured_q_cap_ratio": (
                round(ctm_mw_q_cap / float(fd_evac["q_p99_vph_lane"]), 3)
                if fd_evac.get("q_p99_vph_lane")
                else None
            ),
        },
        "per_station_all": per_station,
    }


def summarize_counterfactual_detector_impact(
    bundle: dict[str, Any],
    s1_res: StrategySimulationResult,
    s3_res: StrategySimulationResult,
    s4_res: StrategySimulationResult,
    track1_s1: dict[str, Any],
) -> dict[str, Any]:
    """Compare counterfactual S3/S4 vs. unguided S1 queue & speed at empirically congested PeMS stations."""
    obs_cong_dets = {x["detector"] for x in track1_s1["per_station_all"] if x["obs_congested"]}
    matched_by_det = {m["detector"]: m for m in bundle["detectors_snapped"]["matched"]}

    rows = []
    for det in sorted(obs_cong_dets):
        m = matched_by_det.get(det)
        if not m:
            continue
        e_idx = int(m["edge_idx"])
        def _stats(res: StrategySimulationResult):
            pts = res.edge_timeseries.get(e_idx, [])
            if not pts:
                return {"min_speed_kmh": None, "peak_queue_veh": 0.0, "congested_min": 0, "peak_flow_vph": 0.0}
            spds = [p["speed_kmh"] for p in pts]
            qs = [p["queue_veh"] for p in pts]
            flws = [p["flow_vph_total"] for p in pts]
            return {
                "min_speed_kmh": round(float(min(spds)), 2),
                "peak_queue_veh": round(float(max(qs)), 2),
                "congested_min": int(sum(5 for v in spds if v < 75.0)),
                "peak_flow_vph": round(float(max(flws)), 1),
            }
        st1, st3, st4 = _stats(s1_res), _stats(s3_res), _stats(s4_res)
        rows.append({
            "detector": det,
            "direction": m["direction"],
            "edge_id": m["edge_id"],
            "S1": st1,
            "S3": st3,
            "S4": st4,
        })

    return {
        "disclaimer": COUNTERFACTUAL_DISCLAIMER,
        "n_empirically_congested_stations": len(rows),
        "sum_peak_queue_veh_S1": round(sum(r["S1"]["peak_queue_veh"] for r in rows), 2),
        "sum_peak_queue_veh_S3": round(sum(r["S3"]["peak_queue_veh"] for r in rows), 2),
        "sum_peak_queue_veh_S4": round(sum(r["S4"]["peak_queue_veh"] for r in rows), 2),
        "sum_congested_station_min_S1": int(sum(r["S1"]["congested_min"] for r in rows)),
        "sum_congested_station_min_S3": int(sum(r["S3"]["congested_min"] for r in rows)),
        "sum_congested_station_min_S4": int(sum(r["S4"]["congested_min"] for r in rows)),
        "stations": rows,
    }


# ---------------------------------------------------------------------------
# 5. Full Single California Fire Runner (Track 1 + Track 2)
# ---------------------------------------------------------------------------

def _load_or_eval_stream_exp14(
    fire_id: str,
    tier_key: str,
    adapter: Any,
    g: DynamicGraph,
    ticks: Sequence[float],
    eval_edges: Sequence[int],
) -> tuple[dict[float, dict[int, EdgeHazardState]], float, bool]:
    STREAM_CACHE_EXP14.mkdir(parents=True, exist_ok=True)
    ck = STREAM_CACHE_EXP14 / f"{fire_id}__{tier_key}__t{len(ticks)}_e{len(eval_edges)}.pkl"
    if ck.exists() and ck.stat().st_size > 100:
        t0 = time.perf_counter()
        with ck.open("rb") as f:
            st = pickle.load(f)
        return st, time.perf_counter() - t0, True
    t0 = time.perf_counter()
    st = adapter.evaluate_stream(g, ticks, edge_ids=eval_edges)
    wall = time.perf_counter() - t0
    tmp = ck.with_suffix(".pkl.tmp")
    with tmp.open("wb") as f:
        pickle.dump(st, f, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(ck)
    return st, wall, False


def run_single_ca_fire_exp14(fire_id: str, carr_out: dict[str, Any], *, resume: bool = True) -> dict[str, Any]:
    out_path = RESULTS_EXP14 / fire_id / "summary.json"
    if resume and out_path.exists() and out_path.stat().st_size > 1000:
        print(f"[Exp 14] Resuming cached {out_path.relative_to(ROOT)}", flush=True)
        return json.loads(out_path.read_text(encoding="utf-8"))

    t_start = time.perf_counter()
    print(f"\n================ [Exp 14 Run: {fire_id}] ================", flush=True)
    bundle = load_exp14_ca_fire_bundle(fire_id)
    snap: RealSnapshot = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    vuln_by_node = bundle["vuln_by_node"]
    matched_edges = [int(m["edge_idx"]) for m in bundle["detectors_snapped"]["matched"]]

    cfg_locked = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
    sh_set = set(snap.task.shelters)
    origin_veh = {
        int(v): max(1.0, float(pop) / float(cfg_locked.occupancy))
        for v, pop in vpop.items()
        if float(pop) > 0.0 and int(v) not in sh_set
    }
    origin_fire_s = {
        nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None
    }

    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors
    )
    sctm = build_shared_dynamic_ctm_network(
        g,
        origin_veh,
        snap.task.shelters,
        corridors,
        dt_s=cfg_locked.dt_s,
        target_cell_len_m=cfg_locked.target_cell_len_m,
        extra_monitor_edges=matched_edges,
    )
    mon_in_ctm = sum(1 for e in matched_edges if e in sctm.edge_to_cell)
    print(
        f"  [{fire_id}] N={g.n_nodes}, E={g.n_edges}, origins={len(origin_veh)}, corridors={len(corridors)}, "
        f"ctm_cells={len(sctm.cells)}, matched_detectors_in_ctm={mon_in_ctm}/{len(matched_edges)}",
        flush=True,
    )

    eval_edges = _compute_eval_edges(g, sctm, corridors)
    eval_edges = sorted(set(eval_edges) | set(matched_edges))
    ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]
    n_steps = max(1, g.H // cfg_locked.dt_s)
    carr_dep_w = build_carr_empirical_departure_weights(n_steps, cfg_locked.dt_s, carr_out)

    track1_results: dict[str, Any] = {}
    track2_tiers: dict[str, Any] = {}
    fleet_f4 = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    lift_cfg = CorridorLiftConfig(n_risk_buckets=10, lag_bound_s=int(LOCKED_LAG_SAFETY_BUFFER_S))
    lifted = build_corridor_lifted_graph(
        g, list(origin_veh.keys()), snap.task.shelters, corridors=corridors, allowed_edges=sctm.allowed_edges
    )

    for tier_key in ("historical_oracle", "pass4_geo_m03"):
        adapter = bundle["adapters"][tier_key]
        stream, st_wall, from_ck = _load_or_eval_stream_exp14(fire_id, tier_key, adapter, g, ticks, eval_edges)
        print(
            f"  [{fire_id}/{tier_key}] stream ready ({len(ticks)} ticks x {len(eval_edges)} edges, "
            f"{st_wall:.2f}s, cached={from_ck})",
            flush=True,
        )

        # Run S1, S2, S3, S4 with locked Exp 13 Layer 3 config & detector monitoring
        strat_res: dict[str, StrategySimulationResult] = {}
        for strat in ("S1", "S2", "S3", "S4"):
            strat_res[strat] = run_strategy_simulation(
                g,
                vpop,
                snap.task.shelters,
                stream,
                strategy=strat,
                adapter_name=tier_key,
                corridors=corridors,
                shared_ctm=sctm,
                origin_fire_s=origin_fire_s,
                cfg=cfg_locked,
                monitor_edges=matched_edges,
            )

        # Track 1 Empirical Hindcast (on historical_oracle: S1, S2, and Carr-CDF S1 sensitivity)
        if tier_key == "historical_oracle":
            s1_carr = run_strategy_simulation(
                g,
                vpop,
                snap.task.shelters,
                stream,
                strategy="S1",
                adapter_name=f"{tier_key}_carr_cdf",
                corridors=corridors,
                shared_ctm=sctm,
                origin_fire_s=origin_fire_s,
                cfg=cfg_locked,
                monitor_edges=matched_edges,
                departure_weights_override=carr_dep_w,
            )
            track1_results["S1_default_scurve"] = evaluate_track1_pems_hindcast(bundle, strat_res["S1"], label="S1_default_scurve")
            track1_results["S2_default_scurve"] = evaluate_track1_pems_hindcast(bundle, strat_res["S2"], label="S2_default_scurve")
            track1_results["S1_carr_empirical_cdf"] = evaluate_track1_pems_hindcast(bundle, s1_carr, label="S1_carr_empirical_cdf")
            print(
                f"  [{fire_id} TRACK 1] S1 med_speed_RMSE={track1_results['S1_default_scurve']['speed_rmse_kmh_median']} km/h, "
                f"flow_Spearman={track1_results['S1_default_scurve']['norm_flow_spearman_median']}, "
                f"dir_MAE={track1_results['S1_default_scurve']['corridor_direction_flow_shares']['direction_flow_share_mae']} | "
                f"Carr-CDF RMSE={track1_results['S1_carr_empirical_cdf']['speed_rmse_kmh_median']} km/h",
                flush=True,
            )

        # Track 2: G_lift (B = 10) reverse routing & stranding audit on S4 (exact Exp 13 pattern)
        t_mid = 1800.0 if 1800.0 in stream else sorted(stream.keys())[len(stream) // 2]
        hz_mid = stream[t_mid]
        blk_mid = np.array(
            [hz_mid[e].p_passable_civ < cfg_locked.block_threshold if e in hz_mid else False for e in range(g.n_edges)],
            dtype=bool,
        )
        rev_res = bucket_layered_reverse_routing_tree(
            lifted, snap.task.shelters, g.D, hz_mid, cfg=lift_cfg, blocked_mask=blk_mid, origins=list(origin_veh.keys())
        )
        glift_tree_wall = float(rev_res.wall_s)
        bw_res = bucket_layered_backward_leave_by(
            lifted, snap.task.shelters, strat_res["S4"].d_td_civ, hz_mid, cfg=lift_cfg, t_eval_s=t_mid
        )
        glift_lb_wall = float(bw_res.wall_s)
        cut_alerts = detect_corridor_cut_stranding(
            lifted, list(origin_veh.keys()), snap.task.shelters, hz_mid, strat_res["S4"].d_td_civ,
            epoch_t_s=int(t_mid), cfg=lift_cfg,
        )

        # Track 2: Exact HiGHS MILP rescue (F in {2, 4, 8}) + Greedy comparator (F = 4) + edge certification (exact Exp 13 protocol)
        g_van_civ = build_van_passable_graph(
            g, stream, allow_thermal_van_corridors=False, block_threshold=cfg_locked.block_threshold
        )
        g_van_s4 = build_van_passable_graph(
            g, stream, allow_thermal_van_corridors=True, block_threshold=cfg_locked.block_threshold
        )
        milp_f4_by_strat: dict[str, Any] = {}
        milp_cert_by_strat: dict[str, bool] = {}
        greedy_f4_by_strat: dict[str, Any] = {}
        fleet_sweep_s3_s4: dict[str, dict[str, Any]] = {"S3": {}, "S4": {}}

        for strat in ("S1", "S2", "S3", "S4"):
            gv = g_van_s4 if strat == "S4" else g_van_civ
            greedy_f4_by_strat[strat] = solve_deadline_aware_rescue(
                snap, gv, strat_res[strat].d_td_van, fleet_cfg=fleet_f4, vulnerability_by_node=vuln_by_node
            )

        for strat in ("S1", "S2"):
            ml_r = solve_milp_deadline_rescue(
                snap,
                g_van_civ,
                strat_res[strat].d_td_van,
                fleet_cfg=fleet_f4,
                vulnerability_by_node=vuln_by_node,
                additional_incumbents=[greedy_f4_by_strat[strat].certified_trips],
            )
            milp_f4_by_strat[strat] = ml_r
            milp_cert_by_strat[strat] = _verify_milp_schedule(snap, g_van_civ, strat_res[strat].d_td_van, fleet_f4, ml_r)

        for f_sz in FLEET_F_SWEEP:
            f_cfg = FleetConfig(F=f_sz, C_van=8, tau_load=600, shelter_constrained=False, K=0)
            inc_s3 = [greedy_f4_by_strat["S3"].certified_trips] if f_sz == 4 else None
            inc_s4 = [greedy_f4_by_strat["S4"].certified_trips] if f_sz == 4 else None
            m_s3 = solve_milp_deadline_rescue(
                snap,
                g_van_civ,
                strat_res["S3"].d_td_van,
                fleet_cfg=f_cfg,
                vulnerability_by_node=vuln_by_node,
                additional_incumbents=inc_s3,
            )
            m_s4 = solve_milp_deadline_rescue(
                snap,
                g_van_s4,
                strat_res["S4"].d_td_van,
                fleet_cfg=f_cfg,
                vulnerability_by_node=vuln_by_node,
                baseline_incumbent=m_s3.certified_trips,
                additional_incumbents=inc_s4,
            )
            ok3 = _verify_milp_schedule(snap, g_van_civ, strat_res["S3"].d_td_van, f_cfg, m_s3)
            ok4 = _verify_milp_schedule(snap, g_van_s4, strat_res["S4"].d_td_van, f_cfg, m_s4)
            fleet_sweep_s3_s4["S3"][f"F={f_sz}"] = _rescue_to_dict(m_s3, ok3)
            fleet_sweep_s3_s4["S4"][f"F={f_sz}"] = _rescue_to_dict(m_s4, ok4)
            if f_sz == 4:
                milp_f4_by_strat["S3"] = m_s3
                milp_cert_by_strat["S3"] = ok3
                milp_f4_by_strat["S4"] = m_s4
                milp_cert_by_strat["S4"] = ok4

        # Track 2: Forecast timing-lag shift robustness sweep {-30, 0, +30} min on S3 vs S4
        lag_sweep: dict[str, Any] = {}
        for lm in LAG_SHIFT_MINUTES:
            if lm == 0:
                s3_l, s4_l = strat_res["S3"], strat_res["S4"]
            else:
                st_l, _ = perturb_p1_time_shift(stream, float(lm * 60))
                s3_l = run_strategy_simulation(
                    g, vpop, snap.task.shelters, st_l, strategy="S3",
                    adapter_name=f"{tier_key}_lag{lm:+d}m", corridors=corridors, shared_ctm=sctm,
                    origin_fire_s=origin_fire_s, cfg=cfg_locked,
                )
                s4_l = run_strategy_simulation(
                    g, vpop, snap.task.shelters, st_l, strategy="S4",
                    adapter_name=f"{tier_key}_lag{lm:+d}m", corridors=corridors, shared_ctm=sctm,
                    origin_fire_s=origin_fire_s, cfg=cfg_locked,
                )
            lag_sweep[f"lag_{lm:+d}m"] = {
                "lag_min": lm,
                "S3_entrapped_veh": s3_l.total_simulated_entrapped_vehicles,
                "S4_entrapped_veh": s4_l.total_simulated_entrapped_vehicles,
                "S4_le_S3_pass": bool(s4_l.total_simulated_entrapped_vehicles <= s3_l.total_simulated_entrapped_vehicles + 1.0e-6),
                "S3_arrived_veh": s3_l.total_arrived_vehicles,
                "S4_arrived_veh": s4_l.total_arrived_vehicles,
                "S4_gate_pass_ticks": int(s4_l.gate_pass_ticks),
                "S4_false_lockouts": int(s4_l.false_last_exit_lockouts),
                "S3_mass_err": float(s3_l.max_mass_conservation_rel_err),
                "S4_mass_err": float(s4_l.max_mass_conservation_rel_err),
            }

        det_cf = (
            summarize_counterfactual_detector_impact(
                bundle, strat_res["S1"], strat_res["S3"], strat_res["S4"], track1_results["S1_default_scurve"]
            )
            if "S1_default_scurve" in track1_results
            else None
        )

        track2_tiers[tier_key] = {
            "disclaimer": COUNTERFACTUAL_DISCLAIMER,
            "stream_eval_wall_s": round(float(st_wall), 3),
            "strategies": {
                s: _strategy_to_dict(strat_res[s], g, {}, milp_f4_by_strat[s], milp_cert_by_strat[s])
                for s in ("S1", "S2", "S3", "S4")
            },
            "greedy_comparator_F4": {
                s: _rescue_to_dict(greedy_f4_by_strat[s]) for s in ("S1", "S2", "S3", "S4")
            },
            "milp_fleet_sweep_S3_S4": fleet_sweep_s3_s4,
            "lag_shift_robustness": lag_sweep,
            "corridor_lift_G_lift_B10": {
                "eval_tick_s": float(t_mid),
                "n_risk_buckets": 10,
                "lifted_nodes": int(lifted.n_lift_nodes),
                "lifted_edges": int(lifted.n_lift_edges),
                "reverse_routing_tree_wall_s": round(float(glift_tree_wall), 4),
                "backward_leave_by_wall_s": round(float(glift_lb_wall), 4),
                "origins_with_pareto_route": int(len(rev_res.node_best_route_cost)),
                "cut_stranding_alerts_triggered": int(sum(1 for a in cut_alerts if a.trigger_rescue_dispatch)),
            },
            "detector_station_counterfactual_impact": det_cf,
        }
        print(
            f"  [{fire_id}/{tier_key} TRACK 2] S1/S3/S4 ent="
            f"{strat_res['S1'].total_simulated_entrapped_vehicles:.1f}/"
            f"{strat_res['S3'].total_simulated_entrapped_vehicles:.1f}/"
            f"{strat_res['S4'].total_simulated_entrapped_vehicles:.1f} veh | "
            f"MILP(F=4) S3={milp_f4_by_strat['S3'].residents_transported} S4={milp_f4_by_strat['S4'].residents_transported} "
            f"(Greedy S4={greedy_f4_by_strat['S4'].residents_transported}) | "
            f"G_lift={glift_tree_wall:.3f}s",
            flush=True,
        )

    out = {
        "schema_version": "exp14.ca_fire_validation.v1",
        "generated_utc": utc_now_iso(),
        "fire_id": fire_id,
        "display_name": bundle["display_name"],
        "biome": bundle["biome"],
        "eval_date_local": bundle["eval_date_local"],
        "sim_start_utc": bundle["sim_start_utc"],
        "horizon_s": bundle["horizon_s"],
        "locked_layer3_protocol": {
            "lag_safety_buffer_s": LOCKED_LAG_SAFETY_BUFFER_S,
            "gate_hold_horizon_s": LOCKED_GATE_HOLD_HORIZON_S,
            "n_dispersion_batches": cfg_locked.n_dispersion_batches,
            "gate_prob_threshold": cfg_locked.gate_prob_threshold,
            "mobilization_horizon_s": cfg_locked.mobilization_horizon_s,
            "occupancy": cfg_locked.occupancy,
            "zero_per_fire_retuning": True,
        },
        "graph_and_hazard_stats": bundle["graph_and_hazard_stats"],
        "demographics_totals": bundle["demographics_totals"],
        "detector_snapping_summary": {
            k: v for k, v in bundle["detectors_snapped"].items() if k not in ("matched", "rejected")
        },
        "track1_empirical_hindcast": track1_results,
        "track2_counterfactual_evaluation": track2_tiers,
        "wall_s": round(time.perf_counter() - t_start, 2),
    }
    atomic_write_json(out_path, out)
    print(f"[Exp 14] Saved {out_path.relative_to(ROOT)} ({out['wall_s']:.1f}s)", flush=True)
    return out


# ---------------------------------------------------------------------------
# 6. Korea Uiseong-Andong 2025 VDS Hindcast & Locked-Protocol Evaluation
# ---------------------------------------------------------------------------

def run_uiseong_2025_vds_validation(*, resume: bool = True) -> dict[str, Any]:
    out_path = RESULTS_EXP14 / "uiseong_yeongdeok_2025" / "summary.json"
    if resume and out_path.exists() and out_path.stat().st_size > 1000:
        print(f"[Exp 14] Resuming cached {out_path.relative_to(ROOT)}", flush=True)
        return json.loads(out_path.read_text(encoding="utf-8"))

    t0 = time.perf_counter()
    print("\n================ [Exp 14 Run: uiseong_yeongdeok_2025 VDS Hindcast] ================", flush=True)
    vds_root = Path("/Users/jp/wildfireguardian-forecast/research/kcf-validate/out/vds")
    kec_root = Path("/Users/jp/wildfireguardian-forecast/research/kcf-validate/out")

    if (vds_root / "vds2_summary.json").exists():
        vds_summary = json.loads((vds_root / "vds2_summary.json").read_text(encoding="utf-8"))
        with (vds_root / "vds2_vs_model_RD.csv").open(encoding="utf-8-sig") as f:
            rd_rows = list(csv.DictReader(f))
        with (vds_root / "vds2_vs_official_events.csv").open(encoding="utf-8-sig") as f:
            off_rows = list(csv.DictReader(f))
        with (kec_root / "kec_daily_sections.csv").open(encoding="utf-8-sig") as f:
            daily_rows = list(csv.DictReader(f))

        r30_v25 = [float(r["V_25"]) for r in daily_rows if r["route"] == "030" and r["group"].startswith(("G1", "G2"))]
        r55_v25 = [float(r["V_25"]) for r in daily_rows if r["route"] == "055" and r["group"].startswith(("G3",))]
        r30_r25 = [float(r["r_25"]) for r in daily_rows if r["route"] == "030" and r["group"].startswith(("G1", "G2"))]
        r55_r25 = [float(r["r_25"]) for r in daily_rows if r["route"] == "055" and r["group"].startswith(("G3",))]
        r30_r26 = [float(r["r_26"]) for r in daily_rows if r["route"] == "030" and r["group"].startswith(("G1", "G2"))]
        r55_r26 = [float(r["r_26"]) for r in daily_rows if r["route"] == "055" and r["group"].startswith(("G3",))]
        ctrl_r25 = [float(r["r_25"]) for r in daily_rows if r["group"].startswith("G0")]

        mean_r30 = float(np.mean(r30_v25)) if r30_v25 else 0.0
        mean_r55 = float(np.mean(r55_v25)) if r55_v25 else 0.0
        obs_exp_shares = {
            "seosan_yeongdeok_route30": round(mean_r30 / max(1.0, mean_r30 + mean_r55), 4),
            "jungang_route55": round(mean_r55 / max(1.0, mean_r30 + mean_r55), 4),
        }
        emp_kec_archive = {
            "conzones_with_data": vds_summary["conzones_with_data"],
            "blockage_runs_detected": vds_summary["closure_runs"],
            "covered_official_sections_with_run": vds_summary["covered_by_an_official_closure_section"],
            "unblocked_controls_with_run": vds_summary["not_covered_(controls)"],
            "mar25_volume_ratio_vs_baseline": {
                "seosan_yeongdeok_route30_median": round(float(np.median(r30_r25)), 3),
                "jungang_route55_median": round(float(np.median(r55_r25)), 3),
                "controls_G0_median": round(float(np.median(ctrl_r25)), 3),
            },
            "mar26_post_blockage_volume_ratio": {
                "seosan_yeongdeok_route30_median": round(float(np.median(r30_r26)), 3),
                "jungang_route55_median": round(float(np.median(r55_r26)), 3),
            },
            "observed_mar25_expressway_flow_shares": obs_exp_shares,
            "rd_rows": rd_rows,
            "n_off_rows": len(off_rows),
        }
    elif out_path.exists():
        prev_emp = json.loads(out_path.read_text(encoding="utf-8"))["empirical_kec_vds_archive"]
        obs_exp_shares = prev_emp["observed_mar25_expressway_flow_shares"]
        rd_rows = prev_emp["rd1_to_rd8_model_vs_vds_onset"]["rows"]
        emp_kec_archive = {
            **{k: v for k, v in prev_emp.items() if k not in ("rd1_to_rd8_model_vs_vds_onset", "n_official_kec_events_audited")},
            "rd_rows": rd_rows,
            "n_off_rows": prev_emp["n_official_kec_events_audited"],
        }
    else:
        raise FileNotFoundError(f"Missing KEC VDS root {vds_root} and no cached {out_path}")

    # Load verified Uiseong-Andong graph + adapters from Exp 10/13
    base = load_uiseong_fire_bundle()
    snap: RealSnapshot = base["snap"]
    g = snap.graph
    vpop = base["vpop"]
    vuln_by_node = base["vuln_by_node"]
    cfg_locked = make_exp13_locked_router_config(t_mob_s=base["t_mob_s"], occupancy=base["occupancy"])

    # Identify ALL motorway & ramp edges on Seosan-Yeongdeok (route 30) and Jungang (route 55) Expressways
    r30_edges = [
        e for e in range(g.n_edges)
        if g.edge_classes and g.edge_classes[e] in ("motorway", "motorway_link")
        and g.edge_names and g.edge_names[e]
        and any(k in str(g.edge_names[e]) for k in ("서산영덕", "당진영덕", "청주영덕", "상주영덕", "Seosan"))
    ]
    r55_edges = [
        e for e in range(g.n_edges)
        if g.edge_classes and g.edge_classes[e] in ("motorway", "motorway_link")
        and g.edge_names and g.edge_names[e]
        and any(k in str(g.edge_names[e]) for k in ("중앙고속", "중앙선", "Jungang"))
    ]

    sh_set = set(snap.task.shelters)
    origin_veh = {int(v): max(1.0, float(p) / cfg_locked.occupancy) for v, p in vpop.items() if float(p) > 0 and int(v) not in sh_set}
    origin_fire_s = {nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None}
    corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors)
    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors,
        dt_s=cfg_locked.dt_s, target_cell_len_m=cfg_locked.target_cell_len_m,
        extra_monitor_edges=sorted(set(r30_edges) | set(r55_edges)),
    )
    mon_r30 = [e for e in r30_edges if e in sctm.edge_to_cell]
    mon_r55 = [e for e in r55_edges if e in sctm.edge_to_cell]
    mon_all = sorted(set(mon_r30) | set(mon_r55))
    eval_edges = sorted(set(_compute_eval_edges(g, sctm, corridors)) | set(mon_all))
    ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]
    stream, st_wall, _ = _load_or_eval_stream_exp14("uiseong_yeongdeok_2025", "historical_oracle", base["oracle_adapter"], g, ticks, eval_edges)

    strat_res: dict[str, StrategySimulationResult] = {}
    for strat in ("S1", "S2", "S3", "S4"):
        strat_res[strat] = run_strategy_simulation(
            g, vpop, snap.task.shelters, stream, strategy=strat, adapter_name="historical_oracle",
            corridors=corridors, shared_ctm=sctm, origin_fire_s=origin_fire_s, cfg=cfg_locked,
            monitor_edges=mon_all,
        )

    def _corridor_vph(res: StrategySimulationResult, edges_sub: Sequence[int]) -> float:
        # Deduplicate by CTM cell so multi-edge cells are not double-counted
        by_cell: dict[int, float] = {}
        for e in edges_sub:
            cid_e = sctm.edge_to_cell.get(e)
            if cid_e is not None and e in res.edge_timeseries and res.edge_timeseries[e] and cid_e not in by_cell:
                mv = float(np.mean([p["flow_vph_total"] for p in res.edge_timeseries[e]]))
                if mv > 0.0:
                    by_cell[cid_e] = mv
        return float(np.mean(list(by_cell.values()))) if by_cell else 0.0

    sim_shares_by_strat = {}
    exit_corr_jungang_by_strat = {}
    for strat in ("S1", "S2", "S3", "S4"):
        f30 = _corridor_vph(strat_res[strat], mon_r30)
        f55 = _corridor_vph(strat_res[strat], mon_r55)
        tot = f30 + f55
        sh = {
            "seosan_yeongdeok_route30": round(f30 / max(1e-9, tot), 4) if tot > 0 else 0.0,
            "jungang_route55": round(f55 / max(1e-9, tot), 4) if tot > 0 else 0.0,
        }
        mae = round(0.5 * (abs(sh["seosan_yeongdeok_route30"] - obs_exp_shares["seosan_yeongdeok_route30"]) + abs(sh["jungang_route55"] - obs_exp_shares["jungang_route55"])), 4)
        c1_share = round(
            sum(v for k, v in strat_res[strat].corridor_flow_shares.items() if "중앙고속" in k or "Jungang" in k),
            4,
        )
        c1_abs_err = round(abs(c1_share - obs_exp_shares["jungang_route55"]), 4)
        exit_corr_jungang_by_strat[strat] = c1_share
        sim_shares_by_strat[strat] = {
            "mean_vph_r30": round(f30, 1),
            "mean_vph_r55": round(f55, 1),
            "shares": sh,
            "mae_vs_kec_mar25": mae,
            "exit_corridor_c1_jungang_share": c1_share,
            "exit_corridor_c1_vs_kec_mar25_abs_err": c1_abs_err,
        }

    # RD1-RD8 timing audit from verified KEC VDS table
    rd_leads_min = [float(r["bound_issue_minus_median_onset_min"]) for r in rd_rows if r.get("bound_issue_minus_median_onset_min")]
    early_rd = sum(1 for x in rd_leads_min if x <= 0)

    # Track 2 MILP F=4 verification on S3/S4
    g_van_civ = build_van_passable_graph(g, stream, allow_thermal_van_corridors=False, block_threshold=cfg_locked.block_threshold)
    g_van_s4 = build_van_passable_graph(g, stream, allow_thermal_van_corridors=True, block_threshold=cfg_locked.block_threshold)
    fleet_f4 = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    gr_s3 = solve_deadline_aware_rescue(snap, g_van_civ, strat_res["S3"].d_td_van, fleet_cfg=fleet_f4, vulnerability_by_node=vuln_by_node)
    gr_s4 = solve_deadline_aware_rescue(snap, g_van_s4, strat_res["S4"].d_td_van, fleet_cfg=fleet_f4, vulnerability_by_node=vuln_by_node)
    milp_s3 = solve_milp_deadline_rescue(
        snap, g_van_civ, strat_res["S3"].d_td_van, fleet_cfg=fleet_f4, vulnerability_by_node=vuln_by_node,
        additional_incumbents=[gr_s3.certified_trips],
    )
    milp_s4 = solve_milp_deadline_rescue(
        snap, g_van_s4, strat_res["S4"].d_td_van, fleet_cfg=fleet_f4, vulnerability_by_node=vuln_by_node,
        baseline_incumbent=milp_s3.certified_trips, additional_incumbents=[gr_s4.certified_trips],
    )

    out = {
        "schema_version": "exp14.uiseong_vds_validation.v1",
        "generated_utc": utc_now_iso(),
        "fire_id": "uiseong_yeongdeok_2025",
        "empirical_kec_vds_archive": {
            "conzones_with_data": emp_kec_archive["conzones_with_data"],
            "blockage_runs_detected": emp_kec_archive["blockage_runs_detected"],
            "covered_official_sections_with_run": emp_kec_archive["covered_official_sections_with_run"],
            "unblocked_controls_with_run": emp_kec_archive["unblocked_controls_with_run"],
            "mar25_volume_ratio_vs_baseline": emp_kec_archive["mar25_volume_ratio_vs_baseline"],
            "mar26_post_blockage_volume_ratio": emp_kec_archive["mar26_post_blockage_volume_ratio"],
            "observed_mar25_expressway_flow_shares": obs_exp_shares,
            "rd1_to_rd8_model_vs_vds_onset": {
                "n_events": len(rd_rows),
                "n_model_warned_at_or_before_vds_onset": early_rd,
                "median_model_minus_vds_onset_min": round(float(np.median(rd_leads_min)), 1) if rd_leads_min else None,
                "rows": rd_rows,
            },
            "n_official_kec_events_audited": emp_kec_archive["n_off_rows"],
        },
        "track1_ctm_expressway_hindcast": {
            "n_monitored_route30_edges": len(mon_r30),
            "n_monitored_route55_edges": len(mon_r55),
            "exit_corridor_c1_jungang_shares": exit_corr_jungang_by_strat,
            "by_strategy": sim_shares_by_strat,
        },
        "track2_counterfactual_locked_protocol": {
            "disclaimer": COUNTERFACTUAL_DISCLAIMER,
            "strategies": {s: _strategy_to_dict(strat_res[s], g, {}) for s in ("S1", "S2", "S3", "S4")},
            "milp_F4_S3": _rescue_to_dict(milp_s3, _verify_milp_schedule(snap, g_van_civ, strat_res["S3"].d_td_van, fleet_f4, milp_s3)),
            "milp_F4_S4": _rescue_to_dict(milp_s4, _verify_milp_schedule(snap, g_van_s4, strat_res["S4"].d_td_van, fleet_f4, milp_s4)),
        },
        "wall_s": round(time.perf_counter() - t0, 2),
    }
    atomic_write_json(out_path, out)
    print(
        f"  [uiseong VDS] obs_shares={obs_exp_shares}, S1_shares={sim_shares_by_strat['S1']['shares']} "
        f"(MAE={sim_shares_by_strat['S1']['mae_vs_kec_mar25']}), RD_early={early_rd}/{len(rd_rows)} ({out['wall_s']:.1f}s)",
        flush=True,
    )
    return out


# ---------------------------------------------------------------------------
# 7. Lahaina 2023 Official UL FSRI / Hawaii AG Timeline Anchor Cross-Check
# ---------------------------------------------------------------------------

def run_lahaina_2023_timeline_crosscheck(*, resume: bool = True) -> dict[str, Any]:
    out_path = RESULTS_EXP14 / "lahaina_2023" / "summary.json"
    if resume and out_path.exists() and out_path.stat().st_size > 1000:
        print(f"[Exp 14] Resuming cached {out_path.relative_to(ROOT)}", flush=True)
        return json.loads(out_path.read_text(encoding="utf-8"))

    t0 = time.perf_counter()
    print("\n================ [Exp 14 Run: lahaina_2023 Official Timeline Cross-Check] ================", flush=True)
    bundle = load_exp13_lahaina_bundle()
    snap: RealSnapshot = bundle["snap"]
    g = snap.graph
    vpop = bundle["vpop"]
    cfg_locked = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])

    lah_meta = json.loads((ROOT / "data_cache" / "lahaina" / "lahaina_meta.json").read_text(encoding="utf-8"))
    anchors = lah_meta["fire_anchors"]
    to_utm04 = Transformer.from_crs(4326, 32604, always_xy=True)

    # Match key arterial/highway timeline anchors to nearest graph edges
    edge_mid = np.array(
        [[0.5 * (g.node_xy[g.tail[e]][0] + g.node_xy[g.head[e]][0]),
          0.5 * (g.node_xy[g.tail[e]][1] + g.node_xy[g.head[e]][1])] for e in range(g.n_edges)],
        dtype=float,
    )
    e_tree = cKDTree(edge_mid)
    anchor_edges: list[dict[str, Any]] = []
    mon_edges: list[int] = []
    for anc in anchors:
        ax, ay = to_utm04.transform(float(anc["lon"]), float(anc["lat"]))
        dist, ei = e_tree.query([ax, ay], k=1)
        ei = int(ei)
        mon_edges.append(ei)
        anchor_edges.append({
            "anchor_id": anc["id"],
            "location": anc["location"],
            "official_hhmm_hst": anc["hhmm_hst"],
            "official_t_since_1500_min": int(anc["t_min_hst"]) - 900,
            "nearest_edge_idx": ei,
            "edge_name": g.edge_names[ei] if g.edge_names else None,
            "snap_distance_m": round(float(dist), 1),
            "graph_block_t_min": round(g.B[ei][0][0] / 60.0, 1) if g.B[ei] else None,
        })

    sh_set = set(snap.task.shelters)
    origin_veh = {int(v): max(1.0, float(p) / cfg_locked.occupancy) for v, p in vpop.items() if float(p) > 0 and int(v) not in sh_set}
    origin_fire_s = {nid: vm.fire_arrival_s for nid, vm in snap.village_meta.items() if vm.fire_arrival_s is not None}
    corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg_locked.max_corridors)
    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap.task.shelters, corridors, dt_s=cfg_locked.dt_s, target_cell_len_m=cfg_locked.target_cell_len_m,
        extra_monitor_edges=mon_edges,
    )
    eval_edges = sorted(set(_compute_eval_edges(g, sctm, corridors)) | set(mon_edges))
    ticks = [float(t) for t in range(0, g.H + 1, cfg_locked.update_interval_s)]
    stream, _, _ = _load_or_eval_stream_exp14("lahaina_2023", "historical_oracle", bundle["adapters"]["historical_oracle"], g, ticks, eval_edges)

    s1 = run_strategy_simulation(
        g, vpop, snap.task.shelters, stream, strategy="S1", adapter_name="historical_oracle",
        corridors=corridors, shared_ctm=sctm, origin_fire_s=origin_fire_s, cfg=cfg_locked,
        monitor_edges=mon_edges,
    )

    block_errs_min = []
    for row in anchor_edges:
        ei = row["nearest_edge_idx"]
        pts = s1.edge_timeseries.get(ei, [])
        if pts:
            spds = np.array([p["speed_kmh"] for p in pts], dtype=float)
            row["sim_S1_min_speed_kmh"] = round(float(np.min(spds)), 2)
            row["sim_S1_congestion_onset_min"] = _first_sustained_onset_min(spds, 0.75 * max(20.0, float(np.percentile(spds, 95))), min_consec=1)
            row["sim_S1_first_blocked_min"] = next((round(p["t_s"] / 60.0, 1) for p in pts if p["open_frac"] < 0.5), None)
        else:
            row["sim_S1_min_speed_kmh"] = None
            row["sim_S1_congestion_onset_min"] = None
            row["sim_S1_first_blocked_min"] = None
        if row["graph_block_t_min"] is not None and row["official_t_since_1500_min"] >= 0:
            err = row["graph_block_t_min"] - row["official_t_since_1500_min"]
            row["block_time_err_min"] = round(float(err), 1)
            block_errs_min.append(abs(float(err)))

    out = {
        "schema_version": "exp14.lahaina_timeline_crosscheck.v1",
        "generated_utc": utc_now_iso(),
        "fire_id": "lahaina_2023",
        "eval_interval_hst": "2023-08-08 15:00-18:00 HST (UL FSRI / Hawaii AG Phase 1-2 Timeline)",
        "n_official_anchors": len(anchor_edges),
        "median_abs_block_timing_err_min": round(float(np.median(block_errs_min)), 2) if block_errs_min else None,
        "S1_peak_network_queue_veh": s1.peak_network_queue_vehicles,
        "S1_peak_queue_time_min_after_1500": round(s1.peak_queue_time_s / 60.0, 1),
        "S1_simulated_entrapped_veh": s1.total_simulated_entrapped_vehicles,
        "S1_mass_conservation_rel_err": s1.max_mass_conservation_rel_err,
        "anchors": anchor_edges,
        "wall_s": round(time.perf_counter() - t0, 2),
    }
    atomic_write_json(out_path, out)
    print(
        f"  [lahaina timeline] {len(anchor_edges)} anchors, med_abs_block_err={out['median_abs_block_timing_err_min']} min, "
        f"S1 peak_q={s1.peak_network_queue_vehicles:.1f} veh at +{out['S1_peak_queue_time_min_after_1500']} min ({out['wall_s']:.1f}s)",
        flush=True,
    )
    return out


# ---------------------------------------------------------------------------
# 8. Contention-Free 1-Core Gate G2 Latency Audit on All New External CA Fires
# ---------------------------------------------------------------------------

def run_g2_1core_latency_audit(fires: Sequence[str] = CA_EXP14_FIRES) -> dict[str, Any]:
    print("\n================ [Exp 14 Gate G2: Contention-Free 1-Core Latency Audit] ================", flush=True)
    results: dict[str, Any] = {}
    all_pass = True
    for fid in fires:
        bundle = load_exp14_ca_fire_bundle(fid)
        snap: RealSnapshot = bundle["snap"]
        g = snap.graph
        vpop = bundle["vpop"]
        cfg = make_exp13_locked_router_config(t_mob_s=bundle["t_mob_s"], occupancy=bundle["occupancy"])
        sh_set = set(snap.task.shelters)
        origin_veh = {int(v): max(1.0, float(p) / cfg.occupancy) for v, p in vpop.items() if float(p) > 0 and int(v) not in sh_set}
        corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), snap.task.shelters, max_corridors=cfg.max_corridors)
        sctm = build_shared_dynamic_ctm_network(g, origin_veh, snap.task.shelters, corridors, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m)
        eval_edges = _compute_eval_edges(g, sctm, corridors)
        hz0 = bundle["adapters"]["historical_oracle"].evaluate_tick(g, 0.0, edge_ids=eval_edges)

        router = DynamicEvacuationRouter(
            g, origin_veh, snap.task.shelters, strategy="S4", corridors=corridors, cfg=cfg, allowed_edges=sctm.allowed_edges
        )
        edge_mult = np.ones(g.n_edges, dtype=float)
        # Warmup + 3 timed full-graph S4 ticks
        _ = router.compute_routing_update(
            t_eval_s=0.0,
            hazard_states=hz0,
            live_ctm_mult=edge_mult,
            remaining_origin_demand_veh=origin_veh,
            rem_evac_interval_s=float(cfg.evac_clearance_horizon_s),
        )
        s4_times = []
        for k in range(3):
            t0 = time.perf_counter()
            router.compute_routing_update(
                t_eval_s=float((k + 1) * 300),
                hazard_states=hz0,
                live_ctm_mult=edge_mult,
                remaining_origin_demand_veh=origin_veh,
                rem_evac_interval_s=float(cfg.evac_clearance_horizon_s),
            )
            s4_times.append(time.perf_counter() - t0)

        lift_cfg = CorridorLiftConfig(n_risk_buckets=10, lag_bound_s=int(LOCKED_LAG_SAFETY_BUFFER_S))
        lifted = build_corridor_lifted_graph(
            g, list(origin_veh.keys()), snap.task.shelters, corridors=corridors, allowed_edges=sctm.allowed_edges
        )
        blk0 = np.array([hz0[e].p_passable_civ < cfg.block_threshold if e in hz0 else False for e in range(g.n_edges)], dtype=bool)
        gl_times = []
        for _ in range(3):
            rr = bucket_layered_reverse_routing_tree(
                lifted, snap.task.shelters, g.D, hz0, cfg=lift_cfg, blocked_mask=blk0, origins=list(origin_veh.keys())
            )
            gl_times.append(float(rr.wall_s))

        s4_med = float(np.median(s4_times))
        s4_max = float(np.max(s4_times))
        gl_med = float(np.median(gl_times))
        gl_max = float(np.max(gl_times))
        ok = (s4_max <= 10.0) and (gl_max <= 1.0)
        all_pass = all_pass and ok
        results[fid] = {
            "n_nodes": g.n_nodes,
            "n_edges": g.n_edges,
            "n_origins": len(origin_veh),
            "n_corridors": len(corridors),
            "s4_update_median_s": round(s4_med, 4),
            "s4_update_max_s": round(s4_max, 4),
            "s4_budget_s": 10.0,
            "glift_B10_median_s": round(gl_med, 4),
            "glift_B10_max_s": round(gl_max, 4),
            "glift_budget_s": 1.0,
            "gate_g2_pass": ok,
        }
        print(
            f"  [G2 1-core] {fid} (N={g.n_nodes}, E={g.n_edges}): S4 max={s4_max:.3f}s (<=10s), "
            f"G_lift(B=10) max={gl_max:.4f}s (<=1s) -> {'PASS' if ok else 'FAIL'}",
            flush=True,
        )

    out = {
        "schema_version": "exp14.g2_1core_latency_audit.v1",
        "generated_utc": utc_now_iso(),
        "thread_env": {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")},
        "all_fires_pass": all_pass,
        "per_fire": results,
    }
    atomic_write_json(RESULTS_EXP14 / "g2_1core_latency_audit.json", out)
    return out


# ---------------------------------------------------------------------------
# 9. Master Gate Scorecard Aggregator
# ---------------------------------------------------------------------------

def aggregate_exp14_summary(
    ca_results: dict[str, dict[str, Any]],
    carr_out: dict[str, Any],
    uiseong_out: dict[str, Any] | None,
    lahaina_out: dict[str, Any] | None,
    g2_out: dict[str, Any],
) -> dict[str, Any]:
    g1_max_mass = 0.0
    g1_fifo = 0
    g1_mono = 0
    g1_lockouts = 0
    g1_van_ent = 0
    g1_all_certs = True

    g3_lag_total = 0
    g3_lag_pass = 0
    g3_milp_s4_ge_s3_total = 0
    g3_milp_s4_ge_s3_pass = 0
    g3_milp_ge_greedy_total = 0
    g3_milp_ge_greedy_pass = 0

    g4_total_matched = 0
    g4_all_rmses = []

    for fid, fobj in ca_results.items():
        t1 = fobj["track1_empirical_hindcast"]["S1_default_scurve"]
        g4_total_matched += int(t1["n_matched_stations_evaluated"])
        g4_all_rmses.extend([x["speed_rmse_kmh"] for x in t1["per_station_all"]])
        for tkey, tobj in fobj["track2_counterfactual_evaluation"].items():
            for strat, sobj in tobj["strategies"].items():
                inv = sobj["invariants_and_runtime"]
                g1_max_mass = max(g1_max_mass, float(inv["max_mass_conservation_rel_err"]))
                g1_fifo += int(inv["fifo_violations_civ"]) + int(inv["fifo_violations_van"])
                g1_mono += int(inv["monotonicity_violations"])
                g1_lockouts += int(inv["false_last_exit_lockouts"])
                m4 = sobj["assisted_rescue_milp_F4_C8_tau600"]
                if m4 is not None:
                    g1_van_ent += int(m4["van_entrapments"])
                    g1_all_certs = g1_all_certs and bool(m4.get("independent_edge_cert_ok", False))
                    gr4 = tobj["greedy_comparator_F4"][strat]
                    g3_milp_ge_greedy_total += 1
                    if int(m4["residents_transported"]) >= int(gr4["residents_transported"]):
                        g3_milp_ge_greedy_pass += 1
            for fkey in ("F=2", "F=4", "F=8"):
                m_s3 = tobj["milp_fleet_sweep_S3_S4"]["S3"][fkey]
                m_s4 = tobj["milp_fleet_sweep_S3_S4"]["S4"][fkey]
                g1_van_ent += int(m_s3["van_entrapments"]) + int(m_s4["van_entrapments"])
                g1_all_certs = g1_all_certs and bool(m_s3.get("independent_edge_cert_ok")) and bool(m_s4.get("independent_edge_cert_ok"))
                g3_milp_s4_ge_s3_total += 1
                if int(m_s4["residents_transported"]) >= int(m_s3["residents_transported"]):
                    g3_milp_s4_ge_s3_pass += 1
            for lkey, lobj in tobj["lag_shift_robustness"].items():
                g1_max_mass = max(g1_max_mass, float(lobj["S3_mass_err"]), float(lobj["S4_mass_err"]))
                g1_lockouts += int(lobj["S4_false_lockouts"])
                g3_lag_total += 1
                if bool(lobj["S4_le_S3_pass"]):
                    g3_lag_pass += 1

    if uiseong_out is not None:
        t2u = uiseong_out["track2_counterfactual_locked_protocol"]
        for sobj in t2u["strategies"].values():
            inv = sobj["invariants_and_runtime"]
            g1_max_mass = max(g1_max_mass, float(inv["max_mass_conservation_rel_err"]))
            g1_fifo += int(inv["fifo_violations_civ"]) + int(inv["fifo_violations_van"])
            g1_mono += int(inv["monotonicity_violations"])
            g1_lockouts += int(inv["false_last_exit_lockouts"])
        for mk in ("milp_F4_S3", "milp_F4_S4"):
            g1_van_ent += int(t2u[mk]["van_entrapments"])
            g1_all_certs = g1_all_certs and bool(t2u[mk].get("independent_edge_cert_ok", False))

    gates = {
        "G1_physical_mathematical_invariants": {
            "pass": bool(g1_max_mass < 1e-12 and g1_fifo == 0 and g1_mono == 0 and g1_lockouts == 0 and g1_van_ent == 0 and g1_all_certs),
            "max_mass_conservation_rel_err": g1_max_mass,
            "fifo_violations_total": g1_fifo,
            "monotonicity_violations_total": g1_mono,
            "false_last_exit_lockouts_total": g1_lockouts,
            "van_entrapments_total": g1_van_ent,
            "independent_edge_cert_100pct": g1_all_certs,
        },
        "G2_1core_operational_latency": {
            "pass": bool(g2_out["all_fires_pass"]),
            "per_fire": g2_out["per_fire"],
        },
        "G3_out_of_sample_safety_and_milp_dominance": {
            "pass": bool(
                g3_lag_pass == g3_lag_total
                and g3_milp_s4_ge_s3_pass == g3_milp_s4_ge_s3_total
                and g3_milp_ge_greedy_pass == g3_milp_ge_greedy_total
                and g3_lag_total > 0
            ),
            "zero_per_fire_retuning": True,
            "s4_le_s3_lag_runs_passed": f"{g3_lag_pass}/{g3_lag_total}",
            "milp_s4_ge_s3_fleet_runs_passed": f"{g3_milp_s4_ge_s3_pass}/{g3_milp_s4_ge_s3_total}",
            "milp_ge_greedy_F4_passed": f"{g3_milp_ge_greedy_pass}/{g3_milp_ge_greedy_total}",
        },
        "G4_honest_empirical_hindcast_reporting": {
            "pass": bool(g4_total_matched == 64),
            "total_matched_ca_pems_stations_reported": g4_total_matched,
            "zero_cherry_picking": True,
            "pooled_64station_S1_speed_rmse_median_kmh": round(float(np.median(g4_all_rmses)), 2) if g4_all_rmses else None,
            "pooled_64station_S1_speed_rmse_iqr_kmh": [
                round(float(np.percentile(g4_all_rmses, 25)), 2),
                round(float(np.percentile(g4_all_rmses, 75)), 2),
            ] if g4_all_rmses else None,
        },
    }

    summary = {
        "schema_version": "exp14.all_empirical_summary.v1",
        "generated_utc": utc_now_iso(),
        "protocol_doc": "results_exp14/PROTOCOL_EXP14_EMPIRICAL_VALIDATION.md",
        "disclaimer": COUNTERFACTUAL_DISCLAIMER,
        "gates": gates,
        "all_gates_pass": all(g["pass"] for g in gates.values()),
        "ca_fires_overview": {
            fid: {
                "n_nodes": fobj["graph_and_hazard_stats"]["n_nodes"],
                "n_edges": fobj["graph_and_hazard_stats"]["n_edges"],
                "matched_stations": fobj["detector_snapping_summary"]["n_matched"],
                "track1_S1_speed_rmse_med_kmh": fobj["track1_empirical_hindcast"]["S1_default_scurve"]["speed_rmse_kmh_median"],
                "track1_S1_flow_spearman_med": fobj["track1_empirical_hindcast"]["S1_default_scurve"]["norm_flow_spearman_median"],
                "track1_S1_dir_share_mae": fobj["track1_empirical_hindcast"]["S1_default_scurve"]["corridor_direction_flow_shares"]["direction_flow_share_mae"],
                "track1_S2_speed_rmse_med_kmh": fobj["track1_empirical_hindcast"]["S2_default_scurve"]["speed_rmse_kmh_median"],
                "track1_carr_cdf_speed_rmse_med_kmh": fobj["track1_empirical_hindcast"]["S1_carr_empirical_cdf"]["speed_rmse_kmh_median"],
                "track2_oracle_S1_S3_S4_ent": [
                    fobj["track2_counterfactual_evaluation"]["historical_oracle"]["strategies"][s]["civilian_ctm"]["total_simulated_entrapped_vehicles"]
                    for s in ("S1", "S3", "S4")
                ],
                "track2_oracle_MILP_F4_S3_S4": [
                    fobj["track2_counterfactual_evaluation"]["historical_oracle"]["strategies"][s]["assisted_rescue_milp_F4_C8_tau600"]["residents_transported"]
                    for s in ("S3", "S4")
                ],
                "wall_s": fobj["wall_s"],
            }
            for fid, fobj in ca_results.items()
        },
        "carr_2018_key_metrics": {
            "n_paired_delays": carr_out["departure_delay_empirical"]["n_paired_order_and_departure"],
            "pre_order_shadow_share": carr_out["departure_delay_empirical"]["pre_order_shadow_share"],
            "gps_non_adoption_share": carr_out["gps_navigation_compliance"]["did_not_use_share"],
            "highway_route_mean_pct": carr_out["route_class_shares"]["highways"]["mean_pct"],
            "mean_vehicles_per_hh": carr_out["vehicle_and_occupancy"]["mean_vehicles_per_evac_hh"],
            "empirical_residents_per_vehicle_mean": carr_out["vehicle_and_occupancy"]["empirical_residents_per_vehicle_mean"],
        },
        "uiseong_2025_vds_overview": (
            {
                "n_monitored_route30_edges": uiseong_out["track1_ctm_expressway_hindcast"]["n_monitored_route30_edges"],
                "n_monitored_route55_edges": uiseong_out["track1_ctm_expressway_hindcast"]["n_monitored_route55_edges"],
                "observed_mar25_expressway_shares": uiseong_out["empirical_kec_vds_archive"]["observed_mar25_expressway_flow_shares"],
                "S1_expressway_shares": uiseong_out["track1_ctm_expressway_hindcast"]["by_strategy"]["S1"]["shares"],
                "S1_share_mae": uiseong_out["track1_ctm_expressway_hindcast"]["by_strategy"]["S1"]["mae_vs_kec_mar25"],
                "S2_expressway_shares": uiseong_out["track1_ctm_expressway_hindcast"]["by_strategy"]["S2"]["shares"],
                "S2_share_mae": uiseong_out["track1_ctm_expressway_hindcast"]["by_strategy"]["S2"]["mae_vs_kec_mar25"],
                "exit_corridor_c1_jungang_shares": uiseong_out["track1_ctm_expressway_hindcast"]["exit_corridor_c1_jungang_shares"],
                "S1_jungang_corridor_abs_err": uiseong_out["track1_ctm_expressway_hindcast"]["by_strategy"]["S1"]["exit_corridor_c1_vs_kec_mar25_abs_err"],
                "S2_jungang_corridor_abs_err": uiseong_out["track1_ctm_expressway_hindcast"]["by_strategy"]["S2"]["exit_corridor_c1_vs_kec_mar25_abs_err"],
                "S3_S4_jungang_corridor_abs_err": uiseong_out["track1_ctm_expressway_hindcast"]["by_strategy"]["S4"]["exit_corridor_c1_vs_kec_mar25_abs_err"],
                "rd_early_count": uiseong_out["empirical_kec_vds_archive"]["rd1_to_rd8_model_vs_vds_onset"]["n_model_warned_at_or_before_vds_onset"],
            }
            if uiseong_out is not None
            else None
        ),
        "lahaina_2023_timeline_overview": (
            {
                "n_anchors": lahaina_out["n_official_anchors"],
                "median_abs_block_timing_err_min": lahaina_out["median_abs_block_timing_err_min"],
                "S1_peak_queue_veh": lahaina_out["S1_peak_network_queue_veh"],
                "S1_peak_queue_min_after_1500": lahaina_out["S1_peak_queue_time_min_after_1500"],
            }
            if lahaina_out is not None
            else None
        ),
    }
    atomic_write_json(RESULTS_EXP14 / "all_exp14_empirical_summary.json", summary)
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Experiment 14 Multi-Fire Empirical Evacuation Validation")
    ap.add_argument("--fires", nargs="*", default=list(CA_EXP14_FIRES))
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--no-resume", action="store_true")
    ap.add_argument("--skip-uiseong", action="store_true")
    ap.add_argument("--skip-lahaina", action="store_true")
    ap.add_argument("--skip-g2", action="store_true")
    ap.add_argument("--only-g2", action="store_true")
    args = ap.parse_args(argv)

    RESULTS_EXP14.mkdir(parents=True, exist_ok=True)
    if args.only_g2:
        run_g2_1core_latency_audit(args.fires)
        return 0

    t_all = time.perf_counter()
    carr_out = run_carr_2018_survey_validation()
    print(
        f"[Carr 2018 Survey] n={carr_out['n_total_respondents']}, paired_delay_n={carr_out['departure_delay_empirical']['n_paired_order_and_departure']}, "
        f"GPS_non_use={carr_out['gps_navigation_compliance']['did_not_use_share']*100:.1f}%, "
        f"res_per_veh={carr_out['vehicle_and_occupancy']['empirical_residents_per_vehicle_mean']}",
        flush=True,
    )

    resume = not args.no_resume
    ca_results: dict[str, dict[str, Any]] = {}
    if args.workers > 1 and len(args.fires) > 1:
        with ProcessPoolExecutor(max_workers=min(args.workers, len(args.fires))) as ex:
            futs = {ex.submit(run_single_ca_fire_exp14, fid, carr_out, resume=resume): fid for fid in args.fires}
            for fut in as_completed(futs):
                fid = futs[fut]
                ca_results[fid] = fut.result()
    else:
        for fid in args.fires:
            ca_results[fid] = run_single_ca_fire_exp14(fid, carr_out, resume=resume)

    uiseong_out = None if args.skip_uiseong else run_uiseong_2025_vds_validation(resume=resume)
    lahaina_out = None if args.skip_lahaina else run_lahaina_2023_timeline_crosscheck(resume=resume)

    # Always run G2 sequentially with zero contention (after multi-worker pool exits!)
    g2_out = (
        json.loads((RESULTS_EXP14 / "g2_1core_latency_audit.json").read_text(encoding="utf-8"))
        if (args.skip_g2 and (RESULTS_EXP14 / "g2_1core_latency_audit.json").exists())
        else run_g2_1core_latency_audit(args.fires)
    )

    if set(args.fires) >= set(CA_EXP14_FIRES):
        summary = aggregate_exp14_summary(ca_results, carr_out, uiseong_out, lahaina_out, g2_out)
        print(
            f"\n[Exp 14 DONE in {time.perf_counter() - t_all:.1f}s] all_gates_pass={summary['all_gates_pass']} | "
            f"G1={summary['gates']['G1_physical_mathematical_invariants']['pass']}, "
            f"G2={summary['gates']['G2_1core_operational_latency']['pass']}, "
            f"G3={summary['gates']['G3_out_of_sample_safety_and_milp_dominance']['pass']}, "
            f"G4={summary['gates']['G4_honest_empirical_hindcast_reporting']['pass']}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
