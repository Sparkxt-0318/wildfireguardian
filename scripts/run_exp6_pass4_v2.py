#!/usr/bin/env python3
"""Experiment 6 PASS-4 v2 Benchmark & Telemetry-Dropout Stress Test.

Compares:
  1. Frozen binary baselines (`M0`, `MR` on Camp Fire; `MEASURED`, `Raw-Disc` on Korea),
  2. Naive PASS-4 (draft semantics: missing/future-only -> OPEN, coupled class tau_res,
     binary p in {0, 1}, no HazardMemory),
  3. PASS-4 v2 (decoupled physical tau_res, continuous p_passable, fail-safe UNKNOWN_UNOBSERVED,
     conservative HazardMemory, vehicle classes CIV/VAN/ENG),
plus component ablations (`-slope_wind`, `-smoke`, `-burnout`, `-vehicle_classes`,
`-hazard_persistence`) and telemetry-dropout stress tests (30 / 60 / 120 min blackouts under
Mode 1 total feed drop and Mode 2 frozen pre-blackout buffer aging, plus 25% / 50% random
packet drops) on both Camp Fire 2018 and March 2025 Korea (`RD1-RD12`).

All inputs are read-only; all outputs are written strictly under `results_exp6/`.
All results are model output in retrospective replay scenarios.
"""
from __future__ import annotations

import base64
import copy
import csv
import hashlib
import heapq
import io
import json
import math
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from pyproj import Transformer
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.korean_fuel_physics import (  # noqa: E402
    DEFAULT_FLAME_TEMP_K,
    FLAME_TEMP_HIGH_K,
    radiant_heat_flux_kw_m2,
)
from src.pass4 import (  # noqa: E402
    BACK_SPREAD_RATIO,
    CONVECTIVE_ATTACH_LF_MULT,
    DEBRIS_CLEARANCE_S,
    ENG_DEBRIS_SPEED_FACTOR,
    FLANK_SPREAD_RATIO,
    MIN_HEAD_SPREAD_MPS,
    Q_CRIT_KW_M2,
    THERMAL_SSD_MULT,
    UPHILL_CONVECTIVE_SLOPE_PCT,
    VAN_DEBRIS_SPEED_FACTOR,
    VIS_CRIT_M,
    WIND_SPREAD_RULE_FRAC,
    HazardMechanism,
    HazardMemory,
    PASS4Config,
    PASS4Evaluation,
    PassabilityStatus,
    VehicleClass,
    campbell_butler_delta_vec,
    evaluate_corridor_tcp,
    evaluate_pass4_point,
    finite_flame_emissivity,
    gaussian_puff_visibility_m,
    regime_flame_length_m,
    smoke_speed_factor,
    wind_from_deg_to_downwind_unit,
)

# Read-only data roots (strictly per PROTOCOL_EXP6.md & PROTOCOL_EXP6_PASS4_V2.md)
CAMP_DIR = Path("/Users/jp/Desktop/wildfire-route-evidence/_work/wildfireguardian/research/kcf-camp")
CAMP_WIND_PATH = Path("/Users/jp/Desktop/wfg-software-max/cache/F-b/wind/rlf_camp_2018.json")
PARADISE_GRAPH_PATH = ROOT / "data_cache/paradise_graph.json"
PARADISE_ROADNAMES_PATH = ROOT / "data_cache/paradise_roadnames.json"

KOREA_ROOT = Path("/Users/jp/wildfireguardian-forecast")
KOREA_DISCS_PATH = KOREA_ROOT / "research/kcf-replay/fire_discs.json"
KOREA_KMA_PATH = KOREA_ROOT / "research/kcf-gust/work/kma_asos_hourly.json"
KOREA_TERRAIN_PATH = KOREA_ROOT / "planner/public/kcf-scene/data/terrain.js"
KOREA_ROADNAMES_PATH = KOREA_ROOT / "research/kcf-defend/roadnames.json"
KOREA_VALIDATION_JSON = KOREA_ROOT / "research/kcf-roadcut/validation.json"

OUT_DIR = ROOT / "results_exp6"
OUT_JSON = OUT_DIR / "exp6_pass4_v2_results.json"

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
PST = timezone(timedelta(hours=-8))

TO_UTM10 = Transformer.from_crs(4326, 32610, always_xy=True)
TO_LL5179 = Transformer.from_crs(5179, 4326, always_xy=True)
TO_5179 = Transformer.from_crs(4326, 5179, always_xy=True)

# Frozen Camp Fire deterministic class-matching phrases from PROTOCOL_EXP6.md Section 3.1
CIV_CLEAR_PHRASES = (
    "traffic full speed",
    "traffic flowing",
    "clears up",
    "burned over already",
    "is safe",
    "past peak",
)
ENG_OVERRIDE_PHRASES = (
    "driving through flames",
    "drove through fire",
    "drove through flames",
    "engine",
)


# ---------------------------------------------------------------------------
# 0. Statistics Helpers
# ---------------------------------------------------------------------------

def wilson_ci(k: int, n: int, z: float = 1.96) -> list[float]:
    if n <= 0:
        return [0.0, 1.0]
    p = k / n
    den = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / den
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / den
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def calibration_metrics(probs: list[float], labels: list[int], n_bins: int = 5) -> dict[str, Any]:
    """Compute Brier score, balanced Brier score, ECE, and equal-width reliability bins."""
    p = np.asarray(probs, dtype=float)
    y = np.asarray(labels, dtype=float)
    if len(p) == 0:
        return {"n": 0, "brier": None, "balanced_brier": None, "ece": None, "bins": []}

    sq = (p - y) ** 2
    brier = float(np.mean(sq))
    pos = y == 1.0
    neg = y == 0.0
    brier_pos = float(np.mean(sq[pos])) if np.any(pos) else None
    brier_neg = float(np.mean(sq[neg])) if np.any(neg) else None
    if brier_pos is not None and brier_neg is not None:
        bal_brier = 0.5 * (brier_pos + brier_neg)
    else:
        bal_brier = brier

    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    bins_out = []
    n_tot = len(p)
    for b in range(n_bins):
        lo, hi = float(edges[b]), float(edges[b + 1])
        if b < n_bins - 1:
            mask = (p >= lo) & (p < hi)
        else:
            mask = (p >= lo) & (p <= hi)
        cnt = int(np.sum(mask))
        if cnt > 0:
            mean_p = float(np.mean(p[mask]))
            emp_y = float(np.mean(y[mask]))
            ece += (cnt / n_tot) * abs(mean_p - emp_y)
            bins_out.append({
                "bin": f"[{lo:.1f}, {hi:.1f}{']' if b == n_bins - 1 else ')'}",
                "count": cnt,
                "mean_p_passable": round(mean_p, 4),
                "empirical_passable_rate": round(emp_y, 4),
                "abs_gap": round(abs(mean_p - emp_y), 4),
            })
        else:
            bins_out.append({
                "bin": f"[{lo:.1f}, {hi:.1f}{']' if b == n_bins - 1 else ')'}",
                "count": 0,
                "mean_p_passable": None,
                "empirical_passable_rate": None,
                "abs_gap": None,
            })

    return {
        "n": int(n_tot),
        "n_passable": int(np.sum(pos)),
        "n_blocked": int(np.sum(neg)),
        "brier": round(brier, 5),
        "brier_passable": round(brier_pos, 5) if brier_pos is not None else None,
        "brier_blocked": round(brier_neg, 5) if brier_neg is not None else None,
        "balanced_brier": round(bal_brier, 5),
        "ece": round(float(ece), 5),
        "bins": bins_out,
    }


def classify_camp_passable_row(text: str) -> VehicleClass:
    low = text.lower()
    if any(p in low for p in CIV_CLEAR_PHRASES) and not any(p in low for p in ENG_OVERRIDE_PHRASES):
        return VehicleClass.CIV
    return VehicleClass.ENG


# ---------------------------------------------------------------------------
# 1. Naive PASS-4 Comparator (Exact Draft Semantics: Missing -> OPEN, No Memory)
# ---------------------------------------------------------------------------

def evaluate_naive_pass4_point(
    road_xy: tuple[float, float],
    t_eval_s: float,
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    *,
    wind_mps: float,
    wind_from_deg: float,
    vehicle_class: VehicleClass = VehicleClass.CIV,
    road_elev_m: float | None = None,
    road_slope_pct: float = 0.0,
    fire_elev_m: np.ndarray | None = None,
    fire_radius_m: np.ndarray | None = None,
    cfg: PASS4Config = PASS4Config(),
) -> PASS4Evaluation:
    """Faithful reproduction of the unfixed draft PASS-4 (missing data -> OPEN,
    coupled class-dependent tau_res 3600/3600/1800 s, binary p in {0, 1}, no HazardMemory)."""
    eff_cls = vehicle_class if cfg.use_vehicle_classes else VehicleClass.CIV
    fire_t_arr = np.asarray(fire_t_s, dtype=float)
    if fire_t_arr.size == 0 or not np.any(fire_t_arr <= t_eval_s):
        return PASS4Evaluation(
            vehicle_class=vehicle_class, blocked=False, status=PassabilityStatus.OPEN,
            dominant_mechanism=HazardMechanism.NONE, speed_factor=1.0,
            p_passable=1.0, p_blocked=0.0, telemetry_observed=True, requires_human_review=False,
            delta_cb2022=1.0, radiant_flux_kw_m2=0.0, visibility_m=10000.0,
            min_front_dist_m=float("inf"), active_sources_count=0,
        )

    causal_mask = fire_t_arr <= t_eval_s
    f_xy = np.asarray(fire_xy, dtype=float)[causal_mask]
    f_t = fire_t_arr[causal_mask]
    f_rad = (
        np.full(len(f_t), 187.5, dtype=float)
        if fire_radius_m is None
        else np.asarray(fire_radius_m, dtype=float)[causal_mask]
    )
    f_elev = None if fire_elev_m is None else np.asarray(fire_elev_m, dtype=float)[causal_mask]
    ages_s = t_eval_s - f_t

    # Draft Bug 2 preserved verbatim for comparator: ENG artificially cut flaming duration in half
    tau_res = 1800.0 if eff_cls == VehicleClass.ENG else 3600.0
    active_mask = (ages_s <= tau_res) if cfg.use_burnout else np.ones(len(f_t), dtype=bool)

    ux, uy = wind_from_deg_to_downwind_unit(wind_from_deg)
    rx = float(road_xy[0]) - f_xy[:, 0]
    ry = float(road_xy[1]) - f_xy[:, 1]
    dist = np.hypot(rx, ry)
    safe_dist = np.maximum(dist, 1.0)
    along = rx * ux + ry * uy
    cross = np.abs(-rx * uy + ry * ux)
    cos_w = along / safe_dist

    v_head = max(MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC * max(0.0, float(wind_mps)))
    if cfg.use_directional_advection:
        dir_speed = np.where(
            cos_w >= 0.0,
            v_head * (FLANK_SPREAD_RATIO + (1.0 - FLANK_SPREAD_RATIO) * cos_w),
            v_head * (FLANK_SPREAD_RATIO + (BACK_SPREAD_RATIO - FLANK_SPREAD_RATIO) * (-cos_w)),
        )
        adv_reach = dir_speed * np.minimum(ages_s, cfg.advect_horizon_s)
    else:
        adv_reach = np.zeros_like(dist)

    front_dist_all = np.maximum(0.0, dist - f_rad - adv_reach)
    n_active = int(np.sum(active_mask))
    is_thermal_blocked = False
    thermal_mech = HazardMechanism.NONE
    max_delta = 1.0
    max_q_rad = 0.0
    min_active_front_dist = float("inf")
    vis_m = 10000.0

    l_f = regime_flame_length_m(cfg.byram_intensity_kw_m, cfg.is_crown_fire and wind_mps >= 4.5)
    eps_f = finite_flame_emissivity(cfg.flame_depth_m)
    t_flame = FLAME_TEMP_HIGH_K if (cfg.is_crown_fire and wind_mps >= 8.9) else DEFAULT_FLAME_TEMP_K

    if n_active > 0:
        d_act = dist[active_mask]
        fd_act = front_dist_all[active_mask]
        cos_act = cos_w[active_mask]
        along_act = along[active_mask]
        cross_act = cross[active_mask]
        rad_act = f_rad[active_mask]

        if cfg.use_slope_wind:
            if road_elev_m is not None and f_elev is not None:
                dz = float(road_elev_m) - f_elev[active_mask]
                path_slope = np.where(dz > 0.0, 100.0 * dz / np.maximum(d_act, 30.0), 0.0)
                eff_slope = np.where(dz >= 0.0, np.maximum(road_slope_pct, path_slope), 0.0)
            else:
                eff_slope = np.where(cos_act > 0.0, max(0.0, float(road_slope_pct)), 0.0)
            eff_wind = float(wind_mps) * np.maximum(0.0, cos_act)
            deltas = campbell_butler_delta_vec(eff_slope, eff_wind, cfg.burn_condition)
            conv_reach = np.where(eff_slope > UPHILL_CONVECTIVE_SLOPE_PCT, CONVECTIVE_ATTACH_LF_MULT * l_f, 0.0)
        else:
            eff_slope = np.zeros_like(d_act)
            deltas = np.ones_like(d_act)
            conv_reach = np.zeros_like(d_act)

        ssd_base = 8.0 * cfg.vh_default_m * deltas
        cls_mult = THERMAL_SSD_MULT[eff_cls]
        d_therm = np.maximum(ssd_base * cls_mult, conv_reach * (1.0 if eff_cls != VehicleClass.ENG else 0.5))
        if eff_cls == VehicleClass.ENG:
            d_therm = np.maximum(d_therm, 2.0 * l_f)

        margins = fd_act - d_therm
        best_i = int(np.argmin(margins))
        min_active_front_dist = float(fd_act[best_i])
        max_delta = float(deltas[best_i])
        max_q_rad = radiant_heat_flux_kw_m2(
            d_m=max(1.0, min_active_front_dist),
            flame_length_m=l_f,
            front_width_m=max(20.0, 3.5 * l_f),
            flame_temp_k=t_flame,
            emissivity=eps_f,
        )
        q_eff = max_q_rad * max(1.0, max_delta / 1.5) if cfg.use_slope_wind else max_q_rad
        if margins[best_i] <= 0.0 or q_eff >= Q_CRIT_KW_M2[eff_cls]:
            is_thermal_blocked = True
            thermal_mech = (
                HazardMechanism.HEAT_CONV
                if (eff_slope[best_i] > UPHILL_CONVECTIVE_SLOPE_PCT or max_delta >= 3.0)
                else HazardMechanism.HEAT_RAD
            )

        if cfg.use_smoke:
            vis_m = gaussian_puff_visibility_m(
                along_wind_m=along_act,
                cross_wind_m=cross_act,
                wind_mps=wind_mps,
                emission_g_s=cfg.smoke_emission_g_s,
                source_radii_m=rad_act,
            )

    is_smoke_blocked = cfg.use_smoke and (vis_m < VIS_CRIT_M[eff_cls])
    if is_thermal_blocked:
        return PASS4Evaluation(
            vehicle_class=vehicle_class, blocked=True, status=PassabilityStatus.BLOCKED,
            dominant_mechanism=thermal_mech, speed_factor=0.0,
            p_passable=0.0, p_blocked=1.0, telemetry_observed=True, requires_human_review=False,
            delta_cb2022=round(max_delta, 3), radiant_flux_kw_m2=round(max_q_rad, 3),
            visibility_m=round(vis_m, 1), min_front_dist_m=round(min_active_front_dist, 1),
            active_sources_count=n_active,
        )
    if is_smoke_blocked:
        return PASS4Evaluation(
            vehicle_class=vehicle_class, blocked=True, status=PassabilityStatus.BLOCKED,
            dominant_mechanism=HazardMechanism.SMOKE_VIS, speed_factor=0.0,
            p_passable=0.0, p_blocked=1.0, telemetry_observed=True, requires_human_review=False,
            delta_cb2022=round(max_delta, 3), radiant_flux_kw_m2=round(max_q_rad, 3),
            visibility_m=round(vis_m, 1), min_front_dist_m=round(min_active_front_dist, 1),
            active_sources_count=n_active,
        )
    if cfg.use_burnout:
        burned_here = (dist <= f_rad + 250.0) & (~active_mask)
        if np.any(burned_here):
            most_recent_burn_age = float(np.min(ages_s[burned_here]))
            if most_recent_burn_age <= tau_res + DEBRIS_CLEARANCE_S:
                if eff_cls == VehicleClass.CIV:
                    return PASS4Evaluation(
                        vehicle_class=vehicle_class, blocked=True, status=PassabilityStatus.POST_FRONT_DEBRIS,
                        dominant_mechanism=HazardMechanism.DEBRIS_POST, speed_factor=0.0,
                        p_passable=0.0, p_blocked=1.0, telemetry_observed=True, requires_human_review=False,
                        delta_cb2022=round(max_delta, 3), radiant_flux_kw_m2=round(max_q_rad, 3),
                        visibility_m=round(vis_m, 1), min_front_dist_m=round(min_active_front_dist, 1),
                        active_sources_count=n_active,
                    )
                spd_deb = VAN_DEBRIS_SPEED_FACTOR if eff_cls == VehicleClass.VAN else ENG_DEBRIS_SPEED_FACTOR
                spd_vis = smoke_speed_factor(vis_m, VIS_CRIT_M[eff_cls]) if cfg.use_smoke else 1.0
                return PASS4Evaluation(
                    vehicle_class=vehicle_class, blocked=False, status=PassabilityStatus.POST_FRONT_DEBRIS,
                    dominant_mechanism=HazardMechanism.DEBRIS_POST, speed_factor=round(min(spd_deb, spd_vis), 3),
                    p_passable=1.0, p_blocked=0.0, telemetry_observed=True, requires_human_review=False,
                    delta_cb2022=round(max_delta, 3), radiant_flux_kw_m2=round(max_q_rad, 3),
                    visibility_m=round(vis_m, 1), min_front_dist_m=round(min_active_front_dist, 1),
                    active_sources_count=n_active,
                )

    spd = smoke_speed_factor(vis_m, VIS_CRIT_M[eff_cls]) if cfg.use_smoke else 1.0
    status = PassabilityStatus.DEGRADED_SPEED if spd < 0.99 else PassabilityStatus.OPEN
    mech = HazardMechanism.SMOKE_VIS if spd < 0.99 else HazardMechanism.NONE
    return PASS4Evaluation(
        vehicle_class=vehicle_class, blocked=False, status=status,
        dominant_mechanism=mech, speed_factor=round(spd, 3),
        p_passable=1.0, p_blocked=0.0, telemetry_observed=True, requires_human_review=False,
        delta_cb2022=round(max_delta, 3), radiant_flux_kw_m2=round(max_q_rad, 3),
        visibility_m=round(vis_m, 1), min_front_dist_m=round(min_active_front_dist, 1),
        active_sources_count=n_active,
    )


# ---------------------------------------------------------------------------
# 2. Camp Fire 2018 Data Loader & Benchmark
# ---------------------------------------------------------------------------

def _camp_minutes(day: str, hhmm: str) -> float:
    h, m = hhmm.split(":")
    return (0.0 if day == "11-08" else 1440.0) + int(h) * 60.0 + int(m)


def _camp_parse_closure_min(val: str) -> float:
    s = (val or "").strip()
    if not s:
        return math.inf
    if " " in s:
        day, hm = s.split(" ", 1)
        return _camp_minutes(day, hm)
    return _camp_minutes("11-08", s)


class CampWindLookup:
    """Hourly 10-m wind from rlf_camp_2018.json (GMT -> PST = UTC-8)."""

    def __init__(self, path: Path = CAMP_WIND_PATH) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        h = raw["hourly"]
        t0_pst = datetime(2018, 11, 8, 0, 0, tzinfo=PST)
        self.t_s = np.array([
            (datetime.fromisoformat(ts).replace(tzinfo=UTC) - t0_pst).total_seconds()
            for ts in h["time"]
        ], dtype=float)
        self.ws = np.array(h["wind_speed_10m"], dtype=float)
        self.wd = np.array(h["wind_direction_10m"], dtype=float)

    def at(self, t_pst_s: float) -> tuple[float, float]:
        idx = int(np.searchsorted(self.t_s, t_pst_s, side="right")) - 1
        idx = max(0, min(len(self.t_s) - 1, idx))
        return float(self.ws[idx]), float(self.wd[idx])


def load_camp_dataset() -> dict[str, Any]:
    with open(CAMP_DIR / "data/observations_dedup.csv", encoding="utf-8") as f:
        obs_all = list(csv.DictReader(f))
    with open(CAMP_DIR / "data/classes_final.csv", encoding="utf-8") as f:
        cls_map = {r["obs_id"]: r["class_final"] for r in csv.DictReader(f)}

    obs = {}
    for r in obs_all:
        if ":" not in r["time"]:
            continue
        oid = r["obs_id"]
        x, y = TO_UTM10.transform(float(r["lon"]), float(r["lat"]))
        obs[oid] = {
            **r,
            "cls": cls_map[oid],
            "t_min": _camp_minutes(r["day"], r["time"]),
            "t_s": _camp_minutes(r["day"], r["time"]) * 60.0,
            "x": x,
            "y": y,
        }

    fire_all = [r for r in obs.values() if r["cls"] == "FIRE_ARRIVAL"]
    scored_all = [r for r in obs.values() if r["cls"] in ("ROAD_CLOSED", "ROAD_PASSABLE")]

    # Exact strict 500 m / +/-60 min holdout filter matching kcf-camp/score_tests12.py
    fx = np.array([[r["x"], r["y"], r["t_min"]] for r in fire_all], dtype=float)
    sx = np.array([[r["x"], r["y"], r["t_min"]] for r in scored_all], dtype=float)
    near = np.zeros(len(fire_all), dtype=bool)
    for x, y, t in sx:
        near |= (np.hypot(fx[:, 0] - x, fx[:, 1] - y) <= 500.0) & (np.abs(fx[:, 2] - t) <= 60.0)

    fire_strict = [r for r, rm in zip(fire_all, near) if not rm]
    fire_strict_xy = np.array([[r["x"], r["y"]] for r in fire_strict], dtype=float)
    fire_strict_t_s = np.array([r["t_s"] for r in fire_strict], dtype=float)

    # Load exact 195 placed ROAD_CLOSED + 23 placed ROAD_PASSABLE from test1_road_state.csv
    with open(CAMP_DIR / "out/test1_road_state.csv", encoding="utf-8") as f:
        t1_rows = list(csv.DictReader(f))
    placed_rows = []
    for r in t1_rows:
        if r["class"] not in ("ROAD_CLOSED", "ROAD_PASSABLE") or not r["cell"].strip():
            continue
        x, y = TO_UTM10.transform(float(r["lon"]), float(r["lat"]))
        t_min = _camp_minutes(r["day"], r["time"])
        placed_rows.append({
            "obs_id": r["obs_id"],
            "raw_class": r["class"],
            "is_passable": r["class"] == "ROAD_PASSABLE",
            "day": r["day"],
            "time": r["time"],
            "t_min": t_min,
            "t_s": t_min * 60.0,
            "x": x,
            "y": y,
            "text": r["text"],
            "state_M0_strict": r["state_M0_strict"],
            "state_MR_strict": r["state_MR_strict"],
            "C_MR_strict_min": _camp_parse_closure_min(r["C_MR_strict"]),
            "matched_vc": classify_camp_passable_row(r["text"]) if r["class"] == "ROAD_PASSABLE" else VehicleClass.CIV,
        })

    # Load 23 NIST TN 2252 burnover sites and resolve coordinates cleanly
    pg = json.loads(PARADISE_GRAPH_PATH.read_text(encoding="utf-8"))
    prn = json.loads(PARADISE_ROADNAMES_PATH.read_text(encoding="utf-8"))
    nodes_xy = {n["id"]: (float(n["x"]), float(n["y"])) for n in pg["nodes"]}
    pts_by_name: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for e in pg["edges"]:
        nm = prn.get(str(e["source_way"]), {}).get("name")
        if nm and e["id"].endswith(":f"):
            ux, uy = nodes_xy[e["u"]]
            vx, vy = nodes_xy[e["v"]]
            pts_by_name[nm].append((ux, uy))
            pts_by_name[nm].append((0.5 * (ux + vx), 0.5 * (uy + vy)))
            pts_by_name[nm].append((vx, vy))
    pts_arr = {k: np.unique(np.round(np.array(v, dtype=float), 1), axis=0) for k, v in pts_by_name.items()}

    def _find_jct(n1: str, n2: str) -> tuple[float, float] | None:
        a, b = pts_arr.get(n1), pts_arr.get(n2)
        if a is None or b is None:
            return None
        d, _ = cKDTree(b).query(a)
        i = int(np.argmin(d))
        return (float(a[i, 0]), float(a[i, 1]))

    st37 = [r for r in obs.values() if "station 37" in r["text"].lower()]
    with open(CAMP_DIR / "data/burnovers_tn2252.csv", encoding="utf-8") as f:
        bos_raw = list(csv.DictReader(f))
    burnovers = []
    for b in bos_raw:
        t0_min = _camp_minutes(b["date"][5:], b["initiation"])
        meth = b["loc_method"]
        name = b["loc_road"]
        cxy: tuple[float, float] | None = None
        if meth == "point":
            cxy = TO_UTM10.transform(float(b["loc_lon"]), float(b["loc_lat"]))
        elif meth == "obs_point":
            r0 = min(st37, key=lambda r: r["t_min"])
            cxy = (r0["x"], r0["y"])
        elif meth == "road_centroid" and name in pts_arr:
            p = pts_arr[name]
            m = p.mean(axis=0)
            i = int(np.argmin(np.hypot(p[:, 0] - m[0], p[:, 1] - m[1])))
            cxy = (float(p[i, 0]), float(p[i, 1]))
        elif meth == "junction":
            cxy = _find_jct(name, b["loc_road2"])
        elif meth == "between":
            a = TO_UTM10.transform(float(b["loc_lon"]), float(b["loc_lat"]))
            bb = TO_UTM10.transform(-121.585289, 39.798183)
            cxy = (0.5 * (a[0] + bb[0]), 0.5 * (a[1] + bb[1]))
        elif meth == "between_junctions":
            r1, r2 = b["loc_road2"].split("|")
            a = _find_jct(name, r1)
            bb = _find_jct(name, r2)
            if a is not None and bb is not None:
                cxy = (0.5 * (a[0] + bb[0]), 0.5 * (a[1] + bb[1]))
        if cxy is not None:
            # Per-burnover strict 500 m / +/-60 min holdout matching kcf-camp/score_tests12.py
            keep = ~((np.hypot(fx[:, 0] - cxy[0], fx[:, 1] - cxy[1]) <= 500.0) & (np.abs(fx[:, 2] - t0_min) <= 60.0))
            burnovers.append({
                "bo_id": b["bo_id"],
                "location": b["location"],
                "t0_s": t0_min * 60.0,
                "xy": cxy,
                "fire_xy": fx[keep, :2],
                "fire_t_s": fx[keep, 2] * 60.0,
            })

    return {
        "fire_total": len(fire_all),
        "fire_removed_strict": int(near.sum()),
        "fire_strict_xy": fire_strict_xy,
        "fire_strict_t_s": fire_strict_t_s,
        "placed_rows": placed_rows,
        "burnovers": burnovers,
        "wind": CampWindLookup(),
    }


def run_camp_benchmark(camp: dict[str, Any]) -> dict[str, Any]:
    rows = camp["placed_rows"]
    fire_xy = camp["fire_strict_xy"]
    fire_t_s = camp["fire_strict_t_s"]
    wind: CampWindLookup = camp["wind"]

    blocked_rows = [r for r in rows if not r["is_passable"]]
    passable_rows = [r for r in rows if r["is_passable"]]
    assert len(blocked_rows) == 195 and len(passable_rows) == 23

    # Fixed hourly grid for false-block hours across 23 passable locations:
    # 2018-11-08 07:00 PST (420 min) to 2018-11-09 23:00 PST (2820 min) = 41 hours x 23 = 943 site-hours
    hourly_min = [420.0 + 60.0 * h for h in range(41)]

    # 1. Frozen Binary Baselines (M0 and MR verbatim from test1_road_state.csv)
    m0_hits = sum(r["state_M0_strict"] == "HIT" for r in blocked_rows)
    m0_ok = sum(r["state_M0_strict"] == "OK_OPEN" for r in passable_rows)
    mr_hits = sum(r["state_MR_strict"] == "HIT" for r in blocked_rows)
    mr_ok = sum(r["state_MR_strict"] == "OK_OPEN" for r in passable_rows)

    mr_probs = []
    mr_labels = []
    for r in rows:
        mr_labels.append(1 if r["is_passable"] else 0)
        if not r["is_passable"]:
            mr_probs.append(0.0 if r["state_MR_strict"] == "HIT" else 1.0)
        else:
            mr_probs.append(1.0 if r["state_MR_strict"] == "OK_OPEN" else 0.0)

    mr_fb_hours = 0
    for r in passable_rows:
        c_min = r["C_MR_strict_min"]
        for hm in hourly_min:
            if c_min <= hm:
                mr_fb_hours += 1

    # 2. Evaluator helper for Naive PASS-4 and PASS-4 v2 (plus ablations)
    def _eval_model(
        name: str,
        fn,
        cfg: PASS4Config,
        use_memory: bool = False,
    ) -> dict[str, Any]:
        # Pointwise evaluations on the 218 placed observations
        per_cls_blocked_hits: dict[str, int] = {}
        per_cls_pass_ok: dict[str, int] = {}
        per_cls_cal: dict[str, Any] = {}
        per_cls_mech_blocked: dict[str, dict[str, int]] = {}
        per_cls_unobs_count: dict[str, int] = {}

        eval_store: dict[tuple[str, str], PASS4Evaluation] = {}
        for vc in VehicleClass:
            b_hits = 0
            p_ok = 0
            probs = []
            labels = []
            mech_cnt: Counter[str] = Counter()
            unobs_cnt = 0
            for r in rows:
                ws, wd = wind.at(r["t_s"])
                ev = fn(
                    road_xy=(r["x"], r["y"]),
                    t_eval_s=r["t_s"],
                    fire_xy=fire_xy,
                    fire_t_s=fire_t_s,
                    wind_mps=ws,
                    wind_from_deg=wd,
                    vehicle_class=vc,
                    cfg=cfg,
                )
                eval_store[(r["obs_id"], vc.name)] = ev
                probs.append(ev.p_passable)
                labels.append(1 if r["is_passable"] else 0)
                if not ev.telemetry_observed:
                    unobs_cnt += 1
                if not r["is_passable"]:
                    if ev.blocked:
                        b_hits += 1
                        mech_cnt[ev.dominant_mechanism.value] += 1
                else:
                    if not ev.blocked:
                        p_ok += 1
            per_cls_blocked_hits[vc.name] = b_hits
            per_cls_pass_ok[vc.name] = p_ok
            per_cls_cal[vc.name] = calibration_metrics(probs, labels)
            per_cls_mech_blocked[vc.name] = dict(mech_cnt)
            per_cls_unobs_count[vc.name] = unobs_cnt

        # Check unconditional class monotonicity across all 218 observations
        mono_viol = 0
        for r in rows:
            p_c = eval_store[(r["obs_id"], "CIV")].p_passable
            p_v = eval_store[(r["obs_id"], "VAN")].p_passable
            p_e = eval_store[(r["obs_id"], "ENG")].p_passable
            if p_c > p_v + 1.0e-12 or p_v > p_e + 1.0e-12:
                mono_viol += 1

        # Class-matched scoring on 218 rows (blocked -> CIV; passable -> CIV_CLEAR or ENG_RESPONDER)
        cm_pass_ok = 0
        cm_probs = []
        cm_labels = []
        civ_clear_n = 0
        civ_clear_ok = 0
        eng_resp_n = 0
        eng_resp_ok = 0
        for r in rows:
            vc_name = r["matched_vc"].name if r["is_passable"] else "CIV"
            ev = eval_store[(r["obs_id"], vc_name)]
            cm_probs.append(ev.p_passable)
            cm_labels.append(1 if r["is_passable"] else 0)
            if r["is_passable"]:
                if r["matched_vc"] == VehicleClass.CIV:
                    civ_clear_n += 1
                    if not ev.blocked:
                        civ_clear_ok += 1
                        cm_pass_ok += 1
                else:
                    eng_resp_n += 1
                    if not ev.blocked:
                        eng_resp_ok += 1
                        cm_pass_ok += 1

        # False-block hours across 23 passable locations (41 h x 23 = 943 site-hours)
        fb_hours: dict[str, int] = {vc.name: 0 for vc in VehicleClass}
        fb_hours["class_matched"] = 0
        for vc in VehicleClass:
            mem = HazardMemory(cfg) if use_memory else None
            for idx_s, r in enumerate(passable_rows):
                seg_id = f"camp_pass_{idx_s}"
                for hm in hourly_min:
                    t_s = hm * 60.0
                    ws, wd = wind.at(t_s)
                    ev = fn(
                        road_xy=(r["x"], r["y"]),
                        t_eval_s=t_s,
                        fire_xy=fire_xy,
                        fire_t_s=fire_t_s,
                        wind_mps=ws,
                        wind_from_deg=wd,
                        vehicle_class=vc,
                        cfg=cfg,
                    )
                    if mem is not None:
                        ev = mem.update(seg_id, t_s, ev)
                    if ev.blocked:
                        fb_hours[vc.name] += 1
                        if vc == r["matched_vc"]:
                            fb_hours["class_matched"] += 1

        # Burnover recall on 23 NIST TN 2252 burnover sites (CIV at t and at t - 30 min)
        bo_at_t = 0
        bo_at_t30 = 0
        for bo in camp["burnovers"]:
            ws_t, wd_t = wind.at(bo["t0_s"])
            ev_t = fn(
                road_xy=bo["xy"], t_eval_s=bo["t0_s"],
                fire_xy=bo["fire_xy"], fire_t_s=bo["fire_t_s"],
                wind_mps=ws_t, wind_from_deg=wd_t, vehicle_class=VehicleClass.CIV, cfg=cfg,
            )
            if ev_t.blocked:
                bo_at_t += 1
            ws_30, wd_30 = wind.at(bo["t0_s"] - 1800.0)
            ev_30 = fn(
                road_xy=bo["xy"], t_eval_s=bo["t0_s"] - 1800.0,
                fire_xy=bo["fire_xy"], fire_t_s=bo["fire_t_s"],
                wind_mps=ws_30, wind_from_deg=wd_30, vehicle_class=VehicleClass.CIV, cfg=cfg,
            )
            if ev_30.blocked:
                bo_at_t30 += 1

        return {
            "model": name,
            "sensitivity_195": {
                vc.name: {
                    "hits": per_cls_blocked_hits[vc.name],
                    "n": 195,
                    "rate": round(per_cls_blocked_hits[vc.name] / 195.0, 4),
                    "ci95": wilson_ci(per_cls_blocked_hits[vc.name], 195),
                }
                for vc in VehicleClass
            },
            "specificity_23": {
                vc.name: {
                    "ok_open": per_cls_pass_ok[vc.name],
                    "n": 23,
                    "rate": round(per_cls_pass_ok[vc.name] / 23.0, 4),
                    "ci95": wilson_ci(per_cls_pass_ok[vc.name], 23),
                }
                for vc in VehicleClass
            },
            "class_matched_specificity_23": {
                "ok_open": cm_pass_ok,
                "n": 23,
                "rate": round(cm_pass_ok / 23.0, 4),
                "ci95": wilson_ci(cm_pass_ok, 23),
                "civ_clear_ok": civ_clear_ok,
                "civ_clear_n": civ_clear_n,
                "eng_responder_ok": eng_resp_ok,
                "eng_responder_n": eng_resp_n,
            },
            "false_block_hours_943": fb_hours,
            "calibration": {
                **per_cls_cal,
                "class_matched": calibration_metrics(cm_probs, cm_labels),
            },
            "burnovers_23": {
                "n": len(camp["burnovers"]),
                "blocked_at_t": bo_at_t,
                "rate_at_t": round(bo_at_t / max(1, len(camp["burnovers"])), 4),
                "blocked_at_t_minus_30": bo_at_t30,
                "rate_at_t_minus_30": round(bo_at_t30 / max(1, len(camp["burnovers"])), 4),
            },
            "dominant_mechanisms_blocked": per_cls_mech_blocked,
            "unobserved_count_218": per_cls_unobs_count,
            "class_monotonicity_violations": mono_viol,
        }

    cfg_full = PASS4Config()
    naive_res = _eval_model("Naive PASS-4 (draft)", evaluate_naive_pass4_point, cfg_full, use_memory=False)
    v2_res = _eval_model("PASS-4 v2", evaluate_pass4_point, cfg_full, use_memory=False)
    v2_mem_res = _eval_model("PASS-4 v2 (+HazardMemory)", evaluate_pass4_point, cfg_full, use_memory=True)

    # Clean component ablations
    ablations = {
        "full_v2": v2_res,
        "no_slope_wind": _eval_model("PASS-4 v2 (-slope_wind)", evaluate_pass4_point, PASS4Config(use_slope_wind=False)),
        "no_smoke": _eval_model("PASS-4 v2 (-smoke)", evaluate_pass4_point, PASS4Config(use_smoke=False)),
        "no_burnout": _eval_model("PASS-4 v2 (-burnout)", evaluate_pass4_point, PASS4Config(use_burnout=False)),
        "no_vehicle_classes": _eval_model("PASS-4 v2 (-vehicle_classes)", evaluate_pass4_point, PASS4Config(use_vehicle_classes=False)),
    }

    return {
        "dataset_summary": {
            "fire_arrival_total": camp["fire_total"],
            "fire_removed_strict_500m_60min": camp["fire_removed_strict"],
            "fire_kept_strict": len(fire_t_s),
            "placed_blocked": len(blocked_rows),
            "placed_passable": len(passable_rows),
            "burnovers_placed": len(camp["burnovers"]),
            "false_block_site_hours_total": len(passable_rows) * len(hourly_min),
        },
        "baselines": {
            "M0_strict": {
                "sensitivity_195": {"hits": m0_hits, "n": 195, "rate": round(m0_hits / 195.0, 4), "ci95": wilson_ci(m0_hits, 195)},
                "specificity_23": {"ok_open": m0_ok, "n": 23, "rate": round(m0_ok / 23.0, 4), "ci95": wilson_ci(m0_ok, 23)},
            },
            "MR_strict": {
                "sensitivity_195": {"hits": mr_hits, "n": 195, "rate": round(mr_hits / 195.0, 4), "ci95": wilson_ci(mr_hits, 195)},
                "specificity_23": {"ok_open": mr_ok, "n": 23, "rate": round(mr_ok / 23.0, 4), "ci95": wilson_ci(mr_ok, 23)},
                "false_block_hours_943": mr_fb_hours,
                "calibration": calibration_metrics(mr_probs, mr_labels),
            },
        },
        "naive_pass4": naive_res,
        "pass4_v2": v2_res,
        "pass4_v2_with_memory": v2_mem_res,
        "ablations": ablations,
    }


# ---------------------------------------------------------------------------
# 3. March 2025 Korea Data Loader (DEM, KMA Wind, RD1-RD12 Corridors) & Benchmark
# ---------------------------------------------------------------------------

class KoreaTerrainDEM:
    """Decode real Mapzen zoom-12 Terrarium PNG tiles from `terrain.js` for elevation & slope."""

    def __init__(self, path: Path = KOREA_TERRAIN_PATH, z: int = 12) -> None:
        raw = path.read_text(encoding="utf-8")
        s = raw[raw.index("{", raw.index("terrain=")):]
        data = json.loads(s.rstrip(";\n "))
        self.z = z
        self.tiles: dict[tuple[int, int], np.ndarray] = {}
        prefix = f"{z}/"
        for k, b64 in data["tiles"].items():
            if not k.startswith(prefix):
                continue
            _, tx_s, ty_s = k.split("/")
            im = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
            arr = np.asarray(im, dtype=np.float64)
            elev = arr[..., 0] * 256.0 + arr[..., 1] + arr[..., 2] / 256.0 - 32768.0
            self.tiles[(int(tx_s), int(ty_s))] = elev

    def _lonlat_to_tile_px(self, lon: float, lat: float) -> tuple[int, int, int, int]:
        n = 1 << self.z
        fx = (lon + 180.0) / 360.0 * n
        lat_r = math.radians(lat)
        fy = (1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n
        tx, ty = int(math.floor(fx)), int(math.floor(fy))
        px = min(255, max(0, int((fx - tx) * 256.0)))
        py = min(255, max(0, int((fy - ty) * 256.0)))
        return tx, ty, px, py

    def elev_m(self, lon: float, lat: float) -> float:
        tx, ty, px, py = self._lonlat_to_tile_px(lon, lat)
        tile = self.tiles.get((tx, ty))
        if tile is None:
            return 100.0
        return float(tile[py, px])

    def elev_and_slope_pct(self, lon: float, lat: float) -> tuple[float, float]:
        h0 = self.elev_m(lon, lat)
        # Central finite difference over ~35 m (z12 pixel spacing at 36.4 N is ~30.8 m)
        d_lat = 35.0 / 111320.0
        d_lon = 35.0 / (111320.0 * math.cos(math.radians(lat)))
        dz_dx = (self.elev_m(lon + d_lon, lat) - self.elev_m(lon - d_lon, lat)) / 70.0
        dz_dy = (self.elev_m(lon, lat + d_lat) - self.elev_m(lon, lat - d_lat)) / 70.0
        slope_pct = 100.0 * math.hypot(dz_dx, dz_dy)
        return h0, float(min(120.0, slope_pct))


class KoreaKMAWind:
    """Nearest live KMA ASOS hourly wind station (Andong 136, Cheongsong 276, Yeongdeok 277, Uiseong 278)."""

    STATIONS_LL = {
        278: (128.75, 36.25),  # Uiseong
        136: (128.75, 36.50),  # Andong
        276: (129.00, 36.50),  # Cheongsong (drops out 21:00-02:00 KST on 25-26 Mar!)
        277: (129.25, 36.50),  # Yeongdeok
    }

    def __init__(self, path: Path = KOREA_KMA_PATH) -> None:
        rows = json.loads(path.read_text(encoding="utf-8"))
        self.stn_xy = {stn: TO_5179.transform(lon, lat) for stn, (lon, lat) in self.STATIONS_LL.items()}
        self.by_hour: dict[str, list[tuple[int, float, float]]] = defaultdict(list)
        for r in rows:
            ws = float(r["ws"])
            wd_raw = float(r["wd"])
            if ws < 0 or wd_raw < 0:
                continue
            # KMA ASOS `wd` is in tens of degrees (0..36 -> 0..360 deg meteorological FROM)
            wd_deg = (wd_raw * 10.0) % 360.0
            self.by_hour[r["tm"]].append((int(r["stn"]), ws, wd_deg))

    def at(self, t_utc_s: float, xy_5179: tuple[float, float]) -> tuple[float, float]:
        dt_kst = datetime.fromtimestamp(t_utc_s, tz=UTC).astimezone(KST)
        # Strictly causal: use latest hourly stamp <= dt_kst
        dt_hr = dt_kst.replace(minute=0, second=0, microsecond=0)
        for back_h in range(6):
            key = (dt_hr - timedelta(hours=back_h)).strftime("%Y%m%d%H00")
            cands = self.by_hour.get(key)
            if cands:
                best = min(
                    cands,
                    key=lambda item: math.hypot(
                        self.stn_xy[item[0]][0] - xy_5179[0],
                        self.stn_xy[item[0]][1] - xy_5179[1],
                    ),
                )
                return best[1], best[2]
        return 3.0, 270.0


def _dijkstra_edges(adj: dict[str, list[tuple[str, int, dict]]], a: str, b: str) -> list[dict]:
    dist = {a: 0}
    prev: dict[str, tuple[str, dict]] = {}
    pq: list[tuple[int, str]] = [(0, a)]
    while pq:
        d, u = heapq.heappop(pq)
        if u == b:
            break
        if d != dist.get(u):
            continue
        for v, w, e in adj[u]:
            nd = d + w
            if nd < dist.get(v, 1 << 60):
                dist[v] = nd
                prev[v] = (u, e)
                heapq.heappush(pq, (nd, v))
    if b not in dist:
        return []
    out = []
    cur = b
    while cur != a:
        u, e = prev[cur]
        out.append(e)
        cur = u
    return out[::-1]


def load_korea_dataset() -> dict[str, Any]:
    rn = json.loads(KOREA_ROADNAMES_PATH.read_text(encoding="utf-8"))
    dem = KoreaTerrainDEM()
    kma = KoreaKMAWind()
    val_json = json.loads(KOREA_VALIDATION_JSON.read_text(encoding="utf-8"))
    val_roads = {r["id"]: r for r in val_json["roads"]}

    discs_raw = json.loads(KOREA_DISCS_PATH.read_text(encoding="utf-8"))["discs"]
    disc_xy = np.array([[float(d["x"]), float(d["y"])] for d in discs_raw], dtype=float)
    disc_t_s = np.array([datetime.fromisoformat(d["t_utc"]).timestamp() for d in discs_raw], dtype=float)
    disc_rad = np.array([float(d["r_m"]) for d in discs_raw], dtype=float)
    disc_elev = np.array([
        dem.elev_m(*TO_LL5179.transform(float(d["x"]), float(d["y"])))
        for d in discs_raw
    ], dtype=float)

    # Load both region road graphs
    regs: dict[str, dict[str, Any]] = {}
    for rname in ("uiseong_andong_2025", "yeongdeok_2025"):
        raw = json.loads((KOREA_ROOT / f"data/routing/graphs/{rname}/graph.json").read_text(encoding="utf-8"))
        g = raw["grid"]
        xy = {n["id"]: (float(n["x"]), float(n["y"])) for n in raw["nodes"]}
        adj: dict[str, list[tuple[str, int, dict]]] = defaultdict(list)
        for e in raw["edges"]:
            adj[e["u"]].append((e["v"], int(e["travel_ticks"]), e))
        feats = json.loads((KOREA_ROOT / f"planner/public/data/regions/{rname}/places.geojson").read_text(encoding="utf-8"))["features"]
        places = {
            f["properties"]["name"]: f["properties"]
            for f in feats
            if f["properties"].get("role") == "origin" and f["properties"].get("checkable") and f["properties"].get("name")
        }
        regs[rname] = {"grid": g, "xy": xy, "edges": raw["edges"], "adj": adj, "places": places}

    def _cell_center(g: dict, c: int) -> tuple[float, float]:
        r, col = divmod(int(c), int(g["width"]))
        return (g["x0"] + (col + 0.5) * g["resolution"], g["y0"] + (r + 0.5) * g["resolution"])

    def _edges_to_points(rname: str, edges: list[dict]) -> list[dict[str, Any]]:
        g = regs[rname]["grid"]
        cells = sorted({int(s["cell"]) for e in edges for s in e["segments"]})
        pts = []
        for c in cells:
            x, y = _cell_center(g, c)
            lon, lat = TO_LL5179.transform(x, y)
            el, slp = dem.elev_and_slope_pct(lon, lat)
            pts.append({"cell_id": f"{rname}:{c}", "xy": (x, y), "elev_m": el, "slope_pct": slp})
        return pts

    def _ref_points(ref: str, east_of_andong_jc: bool = False) -> list[dict[str, Any]]:
        all_pts = []
        for rname, R in regs.items():
            es = [e for e in R["edges"] if ref in (rn.get(str(e["source_way"]), {}).get("refs") or [])]
            if east_of_andong_jc:
                jc = [e for e in R["edges"] if "안동JC" in (rn.get(str(e["source_way"]), {}).get("name") or "")]
                if not jc:
                    continue
                xj = float(np.mean([R["xy"][e["u"]][0] for e in jc]))
                es = [e for e in es if min(R["xy"][e["u"]][0], R["xy"][e["v"]][0]) >= xj]
            all_pts.extend(_edges_to_points(rname, es))
        return all_pts

    R_yd = regs["yeongdeok_2025"]

    def _path_points(n1: str, n2: str) -> list[dict[str, Any]]:
        es = _dijkstra_edges(R_yd["adj"], R_yd["places"][n1]["entry"]["node"], R_yd["places"][n2]["entry"]["node"])
        return _edges_to_points("yeongdeok_2025", es)

    def _hwangjangjae_points() -> list[dict[str, Any]]:
        xh = R_yd["xy"][R_yd["places"]["황장리"]["entry"]["node"]][0]
        es = [
            e for e in R_yd["edges"]
            if "34" in (rn.get(str(e["source_way"]), {}).get("refs") or [])
            and R_yd["xy"][e["u"]][0] < xh
        ]
        return _edges_to_points("yeongdeok_2025", es)

    specs = [
        ("RD1", "2025-03-25 15:30", True, _ref_points("30", east_of_andong_jc=True)),
        ("RD2", "2025-03-25 17:00", True, _ref_points("30", east_of_andong_jc=False)),
        ("RD3", "2025-03-25 17:00", True, _ref_points("55", east_of_andong_jc=False)),
        ("RD4", "2025-03-25 18:00", True, _ref_points("55", east_of_andong_jc=False)),
        ("RD5", "2025-03-25 18:00", True, _ref_points("30", east_of_andong_jc=False)),
        ("RD6", "2025-03-25 22:00", True, _ref_points("30", east_of_andong_jc=False)),
        ("RD7", "2025-03-25 22:00", True, _ref_points("55", east_of_andong_jc=False)),
        ("RD8", "2025-03-26 07:55", True, _ref_points("55", east_of_andong_jc=False)),
        ("RD9", "2025-03-25 19:09", False, _path_points("황장리", "화매리")),
        ("RD10", "2025-03-25 18:25", False, _hwangjangjae_points()),
        ("RD11", "2025-03-25 18:58", False, _path_points("구미리", "황장리")),
        ("RD12", "2025-03-25 19:04", False, _path_points("도계리", "화매리")),
    ]

    corridors = []
    for rid, rec_kst, is_exp, pts in specs:
        dt_rec = datetime.strptime(rec_kst, "%Y-%m-%d %H:%M").replace(tzinfo=KST)
        corridors.append({
            "id": rid,
            "what": val_roads[rid]["what"],
            "recorded_kst": rec_kst,
            "recorded_t_s": dt_rec.astimezone(UTC).timestamp(),
            "is_expressway": is_exp,
            "points": pts,
            "val_measured_status": val_roads[rid]["MEASURED"]["status"],
            "val_measured_err_min": val_roads[rid]["MEASURED"]["error_min"],
        })

    return {
        "corridors": corridors,
        "disc_xy": disc_xy,
        "disc_t_s": disc_t_s,
        "disc_rad": disc_rad,
        "disc_elev": disc_elev,
        "wind": kma,
    }


def _korea_measured_r5_m(disc_xy: np.ndarray, disc_t_s: np.ndarray, disc_rad: np.ndarray, t_s: float) -> float:
    """Exact prior-3 h spread class R(5 h) from MEASURED_RULE.md (in meters)."""
    cut = t_s - 3.0 * 3600.0
    prior = disc_t_s < cut
    new = (disc_t_s >= cut) & (disc_t_s <= t_s)
    if not np.any(prior):
        return 3800.0
    px, py, pr = disc_xy[prior, 0], disc_xy[prior, 1], disc_rad[prior]
    spread = 0.0
    for idx in np.where(new)[0]:
        dd = max(0.0, float(np.min(np.hypot(px - disc_xy[idx, 0], py - disc_xy[idx, 1]) - pr)))
        if dd <= 5000.0:
            spread = max(spread, dd)
    km = spread / 1000.0
    if km < 1.0:
        return 2600.0
    if km < 3.0:
        return 5000.0
    return 7600.0


def _causal_slice_for_tick(
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    fire_rad: np.ndarray | None,
    fire_elev: np.ndarray | None,
    t_eval_s: float,
    cfg: PASS4Config,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None]:
    """Bit-for-bit identical causal pre-slice for one evaluation timestamp `t_eval_s`.

    When `cfg.use_burnout` is True, sources older than `tau_res + tau_debris` contribute zero
    active flaming and zero post-front debris; retaining at least one causal observation when any
    exist preserves `telemetry_observed=True` identically.
    """
    causal = fire_t_s <= t_eval_s
    if not np.any(causal):
        return (
            np.zeros((0, 2), dtype=float),
            np.zeros((0,), dtype=float),
            None if fire_rad is None else np.zeros((0,), dtype=float),
            None if fire_elev is None else np.zeros((0,), dtype=float),
        )
    if cfg.use_burnout:
        max_age = float(cfg.flaming_residence_s) + float(cfg.debris_clearance_s)
        recent = causal & ((t_eval_s - fire_t_s) <= max_age)
        if np.any(recent):
            mask = recent
        else:
            idx = int(np.argmax(np.where(causal, fire_t_s, -np.inf)))
            mask = np.zeros(len(fire_t_s), dtype=bool)
            mask[idx] = True
    else:
        mask = causal
    return (
        fire_xy[mask],
        fire_t_s[mask],
        None if fire_rad is None else fire_rad[mask],
        None if fire_elev is None else fire_elev[mask],
    )


def run_korea_benchmark(kor: dict[str, Any]) -> dict[str, Any]:
    corridors = kor["corridors"]
    disc_xy = kor["disc_xy"]
    disc_t_s = kor["disc_t_s"]
    disc_rad = kor["disc_rad"]
    disc_elev = kor["disc_elev"]
    wind: KoreaKMAWind = kor["wind"]

    t_start = datetime(2025, 3, 25, 6, 0, tzinfo=KST).astimezone(UTC).timestamp()
    t_end = datetime(2025, 3, 26, 8, 0, tzinfo=KST).astimezone(UTC).timestamp()
    step_s = 600.0  # 10-min resolution -> 157 steps
    times = np.arange(t_start, t_end + 1.0, step_s)

    # Pre-cache unique cell coordinates to evaluate each unique cell once per step
    unique_pts: dict[str, dict[str, Any]] = {}
    for corr in corridors:
        for p in corr["points"]:
            unique_pts[p["cell_id"]] = p

    # 1. Permanent Baselines: Raw-Disc and MEASURED (R5 isotropic permanent buffer)
    def _eval_permanent_baseline(use_measured_buf: bool) -> dict[str, Any]:
        # Precompute blocked(cell_id, t_idx)
        r5_by_t = [
            _korea_measured_r5_m(disc_xy, disc_t_s, disc_rad, float(t)) if use_measured_buf else 0.0
            for t in times
        ]
        cell_blocked: dict[str, list[bool]] = {}
        for cid, p in unique_pts.items():
            px, py = p["xy"]
            d_all = np.hypot(disc_xy[:, 0] - px, disc_xy[:, 1] - py) - disc_rad
            seq = []
            for ti, t in enumerate(times):
                mask = disc_t_s <= t
                if not np.any(mask):
                    seq.append(False)
                else:
                    seq.append(bool(np.min(d_all[mask]) <= r5_by_t[ti]))
            cell_blocked[cid] = seq

        per_road = {}
        det_total = det_exp = det_loc = det_loc_tight = 0
        exp_fb_all_h = 0.0
        exp_fb_dedup_h = 0.0
        cal_p_buf, cal_y_buf = [], []
        cal_p_all, cal_y_all = [], []

        for corr in corridors:
            rid = corr["id"]
            cids = [p["cell_id"] for p in corr["points"]]
            rec_t = corr["recorded_t_s"]
            blocked_seq = [any(cell_blocked[c][ti] for c in cids) for ti in range(len(times))]

            # Pre-blocking false-block hours (06:00 KST up to recorded_t_s)
            pre_fb_steps = sum(1 for ti, t in enumerate(times) if t < rec_t and blocked_seq[ti])
            pre_fb_h = pre_fb_steps * (step_s / 3600.0)
            if corr["is_expressway"]:
                exp_fb_all_h += pre_fb_h
                if rid in ("RD1", "RD2", "RD3"):
                    exp_fb_dedup_h += pre_fb_h

            # Detection near recorded_t_s: blocked within [rec_t - 120m, rec_t + 30m] or already blocked at rec_t
            rec_idx = int(np.argmin(np.abs(times - rec_t)))
            interval_indices = [
                ti for ti, t in enumerate(times)
                if (rec_t - 7200.0) <= t <= (rec_t + 1800.0) and blocked_seq[ti]
            ]
            # Earliest onset on March 25-26
            first_idx = next((ti for ti, b in enumerate(blocked_seq) if b), None)
            # Local-onset time nearest to recorded time (transition False -> True, or first_idx if always blocked)
            onsets = [
                ti for ti in range(len(blocked_seq))
                if blocked_seq[ti] and (ti == 0 or not blocked_seq[ti - 1])
            ]
            if onsets:
                best_onset = min(onsets, key=lambda ti: abs(times[ti] - rec_t))
                err_min = round((times[best_onset] - rec_t) / 60.0, 1)
            else:
                best_onset = None
                err_min = None

            detected = bool(blocked_seq[rec_idx] or len(interval_indices) > 0)
            detected_tight = bool(best_onset is not None and -120.0 <= (times[best_onset] - rec_t) / 60.0 <= 30.0)
            if detected:
                det_total += 1
                if corr["is_expressway"]:
                    det_exp += 1
                else:
                    det_loc += 1
            if (not corr["is_expressway"]) and detected_tight:
                det_loc_tight += 1

            # Hourly calibration grid (06:00 KST .. recorded_t_s)
            for ti, t in enumerate(times):
                if t > rec_t + 1.0:
                    break
                if int(round((t - t_start) / 60.0)) % 60 == 0 and t < rec_t:
                    p_val = 0.0 if blocked_seq[ti] else 1.0
                    cal_p_all.append(p_val)
                    cal_y_all.append(1)
                    if t < rec_t - 1800.0:
                        cal_p_buf.append(p_val)
                        cal_y_buf.append(1)
            p_rec = 0.0 if blocked_seq[rec_idx] else 1.0
            cal_p_all.append(p_rec)
            cal_y_all.append(0)
            cal_p_buf.append(p_rec)
            cal_y_buf.append(0)

            per_road[rid] = {
                "recorded_kst": corr["recorded_kst"],
                "is_expressway": corr["is_expressway"],
                "n_cells": len(cids),
                "detected": detected,
                "detected_tight_m120_p30": detected_tight,
                "blocked_at_recorded": blocked_seq[rec_idx],
                "first_blocked_kst": datetime.fromtimestamp(times[first_idx], tz=UTC).astimezone(KST).strftime("%m-%d %H:%M") if first_idx is not None else None,
                "nearest_onset_error_min": err_min,
                "pre_blocking_false_block_hours": round(pre_fb_h, 2),
            }

        return {
            "detected_total_12": det_total,
            "detected_expressway_8": det_exp,
            "detected_local_4": det_loc,
            "detected_local_tight_4": det_loc_tight,
            "expressway_pre_blocking_false_block_hours_all8": round(exp_fb_all_h, 2),
            "expressway_pre_blocking_false_block_hours_dedup3": round(exp_fb_dedup_h, 2),
            "calibration_buffered_30m": calibration_metrics(cal_p_buf, cal_y_buf),
            "calibration_unbuffered": calibration_metrics(cal_p_all, cal_y_all),
            "per_road": per_road,
        }

    base_raw = _eval_permanent_baseline(use_measured_buf=False)
    base_measured = _eval_permanent_baseline(use_measured_buf=True)

    # 2. PASS-4 Evaluator on Korea (Naive vs v2 vs ablations)
    def _eval_pass4_korea(name: str, fn, cfg: PASS4Config, use_memory: bool = False) -> dict[str, Any]:
        # Pre-slice causal discs once per tick (bit-for-bit identical, >20x faster)
        tick_slices = [
            _causal_slice_for_tick(disc_xy, disc_t_s, disc_rad, disc_elev, float(t), cfg)
            for t in times
        ]
        # Precompute per-(cell_id, vc) across all 157 timestamps
        cell_evals: dict[tuple[str, str], list[PASS4Evaluation]] = {}
        for cid, p in unique_pts.items():
            px, py = p["xy"]
            el = p["elev_m"]
            slp = p["slope_pct"]
            wind_seq = [wind.at(float(t), (px, py)) for t in times]
            for vc in VehicleClass:
                mem = HazardMemory(cfg) if use_memory else None
                seq = []
                for ti, t in enumerate(times):
                    ws, wd = wind_seq[ti]
                    f_xy_t, f_t_t, f_rad_t, f_el_t = tick_slices[ti]
                    ev = fn(
                        road_xy=(px, py),
                        t_eval_s=float(t),
                        fire_xy=f_xy_t,
                        fire_t_s=f_t_t,
                        wind_mps=ws,
                        wind_from_deg=wd,
                        vehicle_class=vc,
                        road_elev_m=el,
                        road_slope_pct=slp,
                        fire_elev_m=f_el_t,
                        fire_radius_m=f_rad_t,
                        cfg=cfg,
                    )
                    if mem is not None:
                        ev = mem.update(cid, float(t), ev)
                    seq.append(ev)
                cell_evals[(cid, vc.name)] = seq

        per_cls_out: dict[str, Any] = {}
        mono_viol = 0
        for cid in unique_pts:
            for ti in range(len(times)):
                p_c = cell_evals[(cid, "CIV")][ti].p_passable
                p_v = cell_evals[(cid, "VAN")][ti].p_passable
                p_e = cell_evals[(cid, "ENG")][ti].p_passable
                if p_c > p_v + 1.0e-12 or p_v > p_e + 1.0e-12:
                    mono_viol += 1

        for vc in VehicleClass:
            per_road = {}
            det_total = det_exp = det_loc = det_loc_tight = 0
            exp_fb_all_h = 0.0
            exp_fb_dedup_h = 0.0
            mech_counts: Counter[str] = Counter()
            cal_p_buf, cal_y_buf = [], []
            cal_p_all, cal_y_all = [], []

            for corr in corridors:
                rid = corr["id"]
                cids = [p["cell_id"] for p in corr["points"]]
                rec_t = corr["recorded_t_s"]
                corr_seq = [
                    evaluate_corridor_tcp(
                        [cell_evals[(c, vc.name)][ti] for c in cids],
                        is_expressway=corr["is_expressway"],
                        vehicle_class=vc,
                        cfg=cfg,
                    )
                    for ti in range(len(times))
                ]
                blocked_seq = [ev.blocked for ev in corr_seq]
                pre_fb_steps = sum(1 for ti, t in enumerate(times) if t < rec_t and blocked_seq[ti])
                pre_fb_h = pre_fb_steps * (step_s / 3600.0)
                if corr["is_expressway"]:
                    exp_fb_all_h += pre_fb_h
                    if rid in ("RD1", "RD2", "RD3"):
                        exp_fb_dedup_h += pre_fb_h

                rec_idx = int(np.argmin(np.abs(times - rec_t)))
                # Count detections: blocked at recorded time OR blocked within [-120, +30] min
                win_blocked = [
                    ti for ti, t in enumerate(times)
                    if (rec_t - 7200.0) <= t <= (rec_t + 1800.0) and blocked_seq[ti]
                ]
                onsets = [
                    ti for ti in range(len(blocked_seq))
                    if blocked_seq[ti] and (ti == 0 or not blocked_seq[ti - 1])
                ]
                if onsets:
                    best_onset = min(onsets, key=lambda ti: abs(times[ti] - rec_t))
                    err_min = round((times[best_onset] - rec_t) / 60.0, 1)
                else:
                    best_onset = None
                    err_min = None

                detected = bool(blocked_seq[rec_idx] or len(win_blocked) > 0)
                detected_tight = bool(best_onset is not None and -120.0 <= (times[best_onset] - rec_t) / 60.0 <= 30.0)
                if detected:
                    det_total += 1
                    if corr["is_expressway"]:
                        det_exp += 1
                    else:
                        det_loc += 1
                    ev_det = corr_seq[rec_idx] if blocked_seq[rec_idx] else corr_seq[win_blocked[0]]
                    mech_counts[ev_det.dominant_mechanism.value] += 1
                if (not corr["is_expressway"]) and detected_tight:
                    det_loc_tight += 1

                for ti, t in enumerate(times):
                    if t > rec_t + 1.0:
                        break
                    if int(round((t - t_start) / 60.0)) % 60 == 0 and t < rec_t:
                        p_val = corr_seq[ti].p_passable
                        cal_p_all.append(p_val)
                        cal_y_all.append(1)
                        if t < rec_t - 1800.0:
                            cal_p_buf.append(p_val)
                            cal_y_buf.append(1)
                cal_p_all.append(corr_seq[rec_idx].p_passable)
                cal_y_all.append(0)
                cal_p_buf.append(corr_seq[rec_idx].p_passable)
                cal_y_buf.append(0)

                per_road[rid] = {
                    "recorded_kst": corr["recorded_kst"],
                    "is_expressway": corr["is_expressway"],
                    "n_cells": len(cids),
                    "detected": detected,
                    "detected_tight_m120_p30": detected_tight,
                    "blocked_at_recorded": blocked_seq[rec_idx],
                    "p_passable_at_recorded": round(corr_seq[rec_idx].p_passable, 4),
                    "dominant_mechanism_at_recorded": corr_seq[rec_idx].dominant_mechanism.value,
                    "nearest_onset_error_min": err_min,
                    "pre_blocking_false_block_hours": round(pre_fb_h, 2),
                }

            per_cls_out[vc.name] = {
                "detected_total_12": det_total,
                "detected_expressway_8": det_exp,
                "detected_local_4": det_loc,
                "detected_local_tight_4": det_loc_tight,
                "expressway_pre_blocking_false_block_hours_all8": round(exp_fb_all_h, 2),
                "expressway_pre_blocking_false_block_hours_dedup3": round(exp_fb_dedup_h, 2),
                "dominant_mechanisms_detected": dict(mech_counts),
                "calibration_buffered_30m": calibration_metrics(cal_p_buf, cal_y_buf),
                "calibration_unbuffered": calibration_metrics(cal_p_all, cal_y_all),
                "per_road": per_road,
            }

        return {
            "model": name,
            "class_monotonicity_violations": mono_viol,
            "by_class": per_cls_out,
        }

    cfg_full = PASS4Config()
    naive_res = _eval_pass4_korea("Naive PASS-4 (draft)", evaluate_naive_pass4_point, cfg_full, use_memory=False)
    v2_res = _eval_pass4_korea("PASS-4 v2", evaluate_pass4_point, cfg_full, use_memory=False)
    v2_mem_res = _eval_pass4_korea("PASS-4 v2 (+HazardMemory)", evaluate_pass4_point, cfg_full, use_memory=True)

    ablations = {
        "full_v2": v2_res,
        "no_slope_wind": _eval_pass4_korea("PASS-4 v2 (-slope_wind)", evaluate_pass4_point, PASS4Config(use_slope_wind=False)),
        "no_smoke": _eval_pass4_korea("PASS-4 v2 (-smoke)", evaluate_pass4_point, PASS4Config(use_smoke=False)),
        "no_burnout": _eval_pass4_korea("PASS-4 v2 (-burnout)", evaluate_pass4_point, PASS4Config(use_burnout=False)),
        "no_vehicle_classes": _eval_pass4_korea("PASS-4 v2 (-vehicle_classes)", evaluate_pass4_point, PASS4Config(use_vehicle_classes=False)),
    }

    return {
        "dataset_summary": {
            "n_corridors": len(corridors),
            "n_unique_cells": len(unique_pts),
            "n_fire_discs": len(disc_t_s),
            "n_timesteps_10min": len(times),
            "timeline_kst": "2025-03-25 06:00 to 2025-03-26 08:00",
        },
        "baselines": {
            "Raw_Disc": base_raw,
            "MEASURED": base_measured,
        },
        "naive_pass4": naive_res,
        "pass4_v2": v2_res,
        "pass4_v2_with_memory": v2_mem_res,
        "ablations": ablations,
    }


# ---------------------------------------------------------------------------
# 4. Telemetry-Dropout & Packet-Drop Stress Tests (Camp Fire + Korea)
# ---------------------------------------------------------------------------

def run_dropout_stress_test(camp: dict[str, Any], kor: dict[str, Any]) -> dict[str, Any]:
    """Run 30 / 60 / 120 min blackout (Modes 1 & 2) and 25% / 50% packet-drop stress tests."""
    cfg = PASS4Config()

    def _run_blackout_suite(
        label: str,
        segments: list[dict[str, Any]],
        fire_xy: np.ndarray,
        fire_t_s: np.ndarray,
        fire_rad: np.ndarray | None,
        fire_elev: np.ndarray | None,
        wind_fn,
        times: np.ndarray,
        anchors_s: list[float],
    ) -> dict[str, Any]:
        # Precompute baseline live blocking per segment & class to know which segments were
        # previously blocked right before blackout onset.
        results: dict[str, Any] = {}
        empty_xy = np.zeros((0, 2), dtype=float)
        empty_t = np.zeros((0,), dtype=float)

        # Precompute causal tick slices and healthy reference trajectory ONCE for all anchors
        live_slices = [
            _causal_slice_for_tick(fire_xy, fire_t_s, fire_rad, fire_elev, float(t), cfg)
            for t in times
        ]
        wind_cache = [
            [wind_fn(float(t), seg["xy"]) for seg in segments]
            for t in times
        ]

        # Precompute healthy reference replay (saves re-simulating pre-blackout ticks 6x per anchor)
        anchor_mem_snapshots: dict[float, tuple[HazardMemory, dict[tuple[str, str], bool]]] = {}
        ref_blocked_by_tick: list[dict[tuple[str, str], bool]] = []
        mem_ref_live = HazardMemory(cfg)
        for ti, t in enumerate(times):
            tf = float(t)
            f_xy_t, f_t_t, f_rad_t, f_el_t = live_slices[ti]
            tick_blk: dict[tuple[str, str], bool] = {}
            for si, seg in enumerate(segments):
                sid = seg["id"]
                ws, wd = wind_cache[ti][si]
                for vc in VehicleClass:
                    ev_r = evaluate_pass4_point(
                        road_xy=seg["xy"], t_eval_s=tf,
                        fire_xy=f_xy_t, fire_t_s=f_t_t,
                        wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                        road_elev_m=seg.get("elev_m"), road_slope_pct=seg.get("slope_pct", 0.0),
                        fire_elev_m=f_el_t, fire_radius_m=f_rad_t,
                        telemetry_alive=True, telemetry_last_update_s=tf, cfg=cfg,
                    )
                    ev_rm = mem_ref_live.update(sid, tf, ev_r, telemetry_last_update_s=tf)
                    tick_blk[(sid, vc.name)] = ev_rm.blocked
            ref_blocked_by_tick.append(tick_blk)
            for anc in anchors_s:
                if abs(tf - anc) < 1.0:
                    anchor_mem_snapshots[anc] = (copy.deepcopy(mem_ref_live), dict(tick_blk))

        for mode in ("mode1_total_feed_drop", "mode2_frozen_buffer_aging"):
            mode_res: dict[str, Any] = {}
            for dur_min in (30, 60, 120):
                dur_s = dur_min * 60.0
                stats = {
                    m: {
                        "previously_blocked_ticks": 0,
                        "silent_false_open_ticks": 0,
                        "burnout_cap_violations": 0,
                        "stale_ticks_gt_30m": 0,
                        "stale_human_review_ticks": 0,
                        "by_class": {vc.name: {"prev_blocked": 0, "silent_false_open": 0} for vc in VehicleClass},
                    }
                    for m in ("naive_pass4", "v2_no_memory", "v2_with_memory")
                }
                mono_viol_v2_mem = 0

                for t_out in anchors_s:
                    t_rec = t_out + dur_s
                    mem_base, prev_blocked_map = anchor_mem_snapshots[t_out]
                    mem_v2 = copy.deepcopy(mem_base)

                    for ti, t in enumerate(times):
                        tf = float(t)
                        if tf <= t_out or tf > t_rec:
                            continue
                        stale_gt_30m = (tf - t_out) > cfg.telemetry_timeout_s

                        if mode == "mode1_total_feed_drop":
                            f_xy_cur = empty_xy
                            f_t_cur = empty_t
                            f_rad_cur = None
                            f_el_cur = None
                            alive_cur = False
                            tel_last = t_out
                        else:
                            # Mode 2: pre-blackout buffer cached, no new observations arrive
                            max_age = float(cfg.flaming_residence_s) + float(cfg.debris_clearance_s)
                            mask_pre = (fire_t_s <= t_out) & ((tf - fire_t_s) <= max_age)
                            if not np.any(mask_pre) and np.any(fire_t_s <= t_out):
                                idx0 = int(np.argmax(np.where(fire_t_s <= t_out, fire_t_s, -np.inf)))
                                mask_pre = np.zeros(len(fire_t_s), dtype=bool)
                                mask_pre[idx0] = True
                            f_xy_cur = fire_xy[mask_pre]
                            f_t_cur = fire_t_s[mask_pre]
                            f_rad_cur = None if fire_rad is None else fire_rad[mask_pre]
                            f_el_cur = None if fire_elev is None else fire_elev[mask_pre]
                            alive_cur = True
                            tel_last = t_out

                        for si, seg in enumerate(segments):
                            sid = seg["id"]
                            ws, wd = wind_cache[ti][si]
                            p_v2_mem_cls = {}
                            for vc in VehicleClass:
                                ev_n = evaluate_naive_pass4_point(
                                    road_xy=seg["xy"], t_eval_s=tf,
                                    fire_xy=f_xy_cur, fire_t_s=f_t_cur,
                                    wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                                    road_elev_m=seg.get("elev_m"), road_slope_pct=seg.get("slope_pct", 0.0),
                                    fire_elev_m=f_el_cur, fire_radius_m=f_rad_cur, cfg=cfg,
                                )
                                ev_v2 = evaluate_pass4_point(
                                    road_xy=seg["xy"], t_eval_s=tf,
                                    fire_xy=f_xy_cur, fire_t_s=f_t_cur,
                                    wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                                    road_elev_m=seg.get("elev_m"), road_slope_pct=seg.get("slope_pct", 0.0),
                                    fire_elev_m=f_el_cur, fire_radius_m=f_rad_cur,
                                    telemetry_alive=alive_cur, telemetry_last_update_s=tel_last, cfg=cfg,
                                )
                                rec_before = mem_v2.get_record(sid, vc)
                                cap_before = mem_v2.burnout_cap(rec_before, tf, vc) if rec_before else 1.0
                                ev_m = mem_v2.update(sid, tf, ev_v2, telemetry_last_update_s=tel_last)
                                p_v2_mem_cls[vc.name] = ev_m.p_passable

                                was_blk = prev_blocked_map.get((sid, vc.name), False)
                                for m_key, ev_cur in (
                                    ("naive_pass4", ev_n),
                                    ("v2_no_memory", ev_v2),
                                    ("v2_with_memory", ev_m),
                                ):
                                    st = stats[m_key]
                                    if was_blk:
                                        st["previously_blocked_ticks"] += 1
                                        st["by_class"][vc.name]["prev_blocked"] += 1
                                        if not ev_cur.blocked:
                                            st["silent_false_open_ticks"] += 1
                                            st["by_class"][vc.name]["silent_false_open"] += 1
                                        if ev_cur.p_passable > cap_before + 1.0e-9:
                                            st["burnout_cap_violations"] += 1
                                    if stale_gt_30m:
                                        st["stale_ticks_gt_30m"] += 1
                                        if ev_cur.requires_human_review and not ev_cur.telemetry_observed:
                                            st["stale_human_review_ticks"] += 1

                            if (
                                p_v2_mem_cls["CIV"] > p_v2_mem_cls["VAN"] + 1.0e-12
                                or p_v2_mem_cls["VAN"] > p_v2_mem_cls["ENG"] + 1.0e-12
                            ):
                                mono_viol_v2_mem += 1

                # Compute rates
                summary_dur: dict[str, Any] = {"v2_mem_class_monotonicity_violations": mono_viol_v2_mem}
                for m_key, st in stats.items():
                    denom = max(1, st["previously_blocked_ticks"])
                    stale_d = max(1, st["stale_ticks_gt_30m"])
                    summary_dur[m_key] = {
                        "previously_blocked_ticks": st["previously_blocked_ticks"],
                        "silent_false_open_ticks": st["silent_false_open_ticks"],
                        "silent_false_open_rate": round(st["silent_false_open_ticks"] / denom, 5),
                        "burnout_cap_violations": st["burnout_cap_violations"],
                        "stale_ticks_gt_30m": st["stale_ticks_gt_30m"],
                        "stale_human_review_rate": round(st["stale_human_review_ticks"] / stale_d, 5) if st["stale_ticks_gt_30m"] > 0 else None,
                        "by_class": {
                            c: {
                                "prev_blocked": v["prev_blocked"],
                                "silent_false_open": v["silent_false_open"],
                                "rate": round(v["silent_false_open"] / max(1, v["prev_blocked"]), 5),
                            }
                            for c, v in st["by_class"].items()
                        },
                    }
                mode_res[f"{dur_min}min"] = summary_dur
            results[mode] = mode_res

        # Random packet drops (25% and 50%, seed 20261214)
        pkt_res: dict[str, Any] = {}
        for p_drop in (0.25, 0.50):
            rng = np.random.default_rng(20261214 + int(round(p_drop * 100)))
            stats = {
                m: {
                    "ref_blocked_ticks": 0,
                    "silent_false_open_ticks": 0,
                    "unblocked_ticks": 0,
                    "burnout_cap_violations": 0,
                    "by_class": {vc.name: {"ref_blocked": 0, "silent_false_open": 0, "unblocked": 0} for vc in VehicleClass},
                }
                for m in ("naive_pass4", "v2_no_memory", "v2_with_memory")
            }
            mem_v2 = HazardMemory(cfg)
            mono_viol_pkt = 0

            for ti, t in enumerate(times):
                tf = float(t)
                f_xy_t, f_t_t, f_rad_t, f_el_t = live_slices[ti]
                n_live = len(f_t_t)
                if n_live > 0:
                    keep_draw = rng.random(n_live) >= p_drop
                    f_xy_drop = f_xy_t[keep_draw]
                    f_t_drop = f_t_t[keep_draw]
                    f_rad_drop = None if f_rad_t is None else f_rad_t[keep_draw]
                    f_el_drop = None if f_el_t is None else f_el_t[keep_draw]
                else:
                    f_xy_drop, f_t_drop, f_rad_drop, f_el_drop = f_xy_t, f_t_t, f_rad_t, f_el_t

                ref_blk_t = ref_blocked_by_tick[ti]
                for si, seg in enumerate(segments):
                    sid = seg["id"]
                    ws, wd = wind_cache[ti][si]
                    p_mem_cls = {}
                    for vc in VehicleClass:
                        ev_n = evaluate_naive_pass4_point(
                            road_xy=seg["xy"], t_eval_s=tf,
                            fire_xy=f_xy_drop, fire_t_s=f_t_drop,
                            wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                            road_elev_m=seg.get("elev_m"), road_slope_pct=seg.get("slope_pct", 0.0),
                            fire_elev_m=f_el_drop, fire_radius_m=f_rad_drop, cfg=cfg,
                        )
                        ev_v2 = evaluate_pass4_point(
                            road_xy=seg["xy"], t_eval_s=tf,
                            fire_xy=f_xy_drop, fire_t_s=f_t_drop,
                            wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                            road_elev_m=seg.get("elev_m"), road_slope_pct=seg.get("slope_pct", 0.0),
                            fire_elev_m=f_el_drop, fire_radius_m=f_rad_drop, cfg=cfg,
                        )
                        rec_before = mem_v2.get_record(sid, vc)
                        was_prev_blocked_in_mem = bool(rec_before and rec_before.has_active_hazard and rec_before.hazard_was_blocked)
                        cap_before = mem_v2.burnout_cap(rec_before, tf, vc) if rec_before else 1.0
                        ev_m = mem_v2.update(sid, tf, ev_v2)
                        p_mem_cls[vc.name] = ev_m.p_passable

                        if was_prev_blocked_in_mem and ref_blk_t.get((sid, vc.name), False):
                            for m_key, ev_cur in (
                                ("naive_pass4", ev_n),
                                ("v2_no_memory", ev_v2),
                                ("v2_with_memory", ev_m),
                            ):
                                st = stats[m_key]
                                st["ref_blocked_ticks"] += 1
                                st["by_class"][vc.name]["ref_blocked"] += 1
                                if ev_cur.status == PassabilityStatus.OPEN:
                                    st["silent_false_open_ticks"] += 1
                                    st["by_class"][vc.name]["silent_false_open"] += 1
                                if not ev_cur.blocked:
                                    st["unblocked_ticks"] += 1
                                    st["by_class"][vc.name]["unblocked"] += 1
                                if ev_cur.p_passable > cap_before + 1.0e-9:
                                    st["burnout_cap_violations"] += 1
                    if (
                        p_mem_cls["CIV"] > p_mem_cls["VAN"] + 1.0e-12
                        or p_mem_cls["VAN"] > p_mem_cls["ENG"] + 1.0e-12
                    ):
                        mono_viol_pkt += 1

            pkt_res[f"drop_{int(p_drop * 100)}pct"] = {
                "v2_mem_class_monotonicity_violations": mono_viol_pkt,
                **{
                    m_key: {
                        "previously_blocked_active_ticks": st["ref_blocked_ticks"],
                        "silent_false_open_ticks": st["silent_false_open_ticks"],
                        "silent_false_open_rate": round(st["silent_false_open_ticks"] / max(1, st["ref_blocked_ticks"]), 5),
                        "unblocked_ticks": st["unblocked_ticks"],
                        "unblocked_rate": round(st["unblocked_ticks"] / max(1, st["ref_blocked_ticks"]), 5),
                        "burnout_cap_violations": st["burnout_cap_violations"],
                        "by_class": {
                            c: {
                                "ref_blocked": v["ref_blocked"],
                                "silent_false_open": v["silent_false_open"],
                                "silent_false_open_rate": round(v["silent_false_open"] / max(1, v["ref_blocked"]), 5),
                                "unblocked": v["unblocked"],
                                "unblocked_rate": round(v["unblocked"] / max(1, v["ref_blocked"]), 5),
                            }
                            for c, v in st["by_class"].items()
                        },
                    }
                    for m_key, st in stats.items()
                },
            }

        results["random_packet_drops"] = pkt_res
        return results

    # Camp Fire stress segments: all 218 road locations, 10-min ticks 07:30-16:00 PST
    camp_segs = [{"id": r["obs_id"], "xy": (r["x"], r["y"])} for r in camp["placed_rows"]]
    camp_times = np.arange(450.0 * 60.0, 960.0 * 60.0 + 1.0, 600.0)
    camp_anchors = [540.0 * 60.0, 630.0 * 60.0]  # 09:00 PST, 10:30 PST
    camp_wind = camp["wind"]

    camp_stress = _run_blackout_suite(
        "camp_fire",
        camp_segs,
        camp["fire_strict_xy"],
        camp["fire_strict_t_s"],
        None,
        None,
        lambda t, _xy: camp_wind.at(t),
        camp_times,
        camp_anchors,
    )

    # Korea stress segments: representative cell of each corridor + all unique corridor cells
    # Use the 12 corridor representative cells closest to active fire (and full unique cell set ->
    # ~350 cells across 73 ticks is fast; let's use all unique corridor cells for complete coverage!).
    kor_unique: dict[str, dict[str, Any]] = {}
    for corr in kor["corridors"]:
        for p in corr["points"]:
            kor_unique[p["cell_id"]] = {
                "id": p["cell_id"],
                "xy": p["xy"],
                "elev_m": p["elev_m"],
                "slope_pct": p["slope_pct"],
            }
    kor_segs = list(kor_unique.values())
    kor_t0 = datetime(2025, 3, 25, 14, 0, tzinfo=KST).astimezone(UTC).timestamp()
    kor_t1 = datetime(2025, 3, 26, 2, 0, tzinfo=KST).astimezone(UTC).timestamp()
    kor_times = np.arange(kor_t0, kor_t1 + 1.0, 600.0)
    kor_anchors = [
        datetime(2025, 3, 25, 17, 30, tzinfo=KST).astimezone(UTC).timestamp(),
        datetime(2025, 3, 25, 19, 0, tzinfo=KST).astimezone(UTC).timestamp(),
    ]
    kor_wind = kor["wind"]

    kor_stress = _run_blackout_suite(
        "korea_2025",
        kor_segs,
        kor["disc_xy"],
        kor["disc_t_s"],
        kor["disc_rad"],
        kor["disc_elev"],
        lambda t, xy: kor_wind.at(t, xy),
        kor_times,
        kor_anchors,
    )

    return {
        "camp_fire": camp_stress,
        "korea_2025": kor_stress,
    }


# ---------------------------------------------------------------------------
# 5. Frozen Protocol Verdict Evaluation (`PROTOCOL_EXP6_PASS4_V2.md` Section 5)
# ---------------------------------------------------------------------------

def evaluate_protocol_verdicts(
    camp_res: dict[str, Any],
    kor_res: dict[str, Any],
    stress_res: dict[str, Any],
) -> dict[str, Any]:
    # V2-2 Camp Fire
    c_v2 = camp_res["pass4_v2"]
    c_mr = camp_res["baselines"]["MR_strict"]
    v2_2_checks = {
        "civ_sensitivity_ge_0.75": c_v2["sensitivity_195"]["CIV"]["rate"] >= 0.75,
        "eng_specificity_ge_0.50": c_v2["specificity_23"]["ENG"]["rate"] >= 0.50,
        "class_matched_specificity_ge_0.55": c_v2["class_matched_specificity_23"]["rate"] >= 0.55,
        "lower_false_block_hours_vs_MR": c_v2["false_block_hours_943"]["class_matched"] < c_mr["false_block_hours_943"],
        "lower_brier_vs_MR": c_v2["calibration"]["class_matched"]["brier"] < c_mr["calibration"]["brier"],
        "lower_balanced_brier_vs_MR": c_v2["calibration"]["class_matched"]["balanced_brier"] < c_mr["calibration"]["balanced_brier"],
    }

    # V2-3 Korea RD1-RD12
    k_v2 = kor_res["pass4_v2"]["by_class"]["CIV"]
    k_meas = kor_res["baselines"]["MEASURED"]
    fb_red_all8 = 1.0 - (
        k_v2["expressway_pre_blocking_false_block_hours_all8"]
        / max(1e-9, k_meas["expressway_pre_blocking_false_block_hours_all8"])
    )
    v2_3_checks = {
        "detect_ge_10_of_12": k_v2["detected_total_12"] >= 10,
        "detect_local_ge_3_of_4_tight": k_v2["detected_local_tight_4"] >= 3,
        "expressway_fb_reduction_ge_50pct": fb_red_all8 >= 0.50,
        "lower_brier_vs_MEASURED": (
            k_v2["calibration_buffered_30m"]["brier"]
            < k_meas["calibration_buffered_30m"]["brier"]
        ),
    }

    # V2-4 Telemetry-Dropout Resilience
    max_false_open_v2_mem = 0.0
    total_cap_viol_v2_mem = 0
    min_stale_review_rate = 1.0
    total_mono_viol = (
        camp_res["pass4_v2"]["class_monotonicity_violations"]
        + camp_res["pass4_v2_with_memory"]["class_monotonicity_violations"]
        + kor_res["pass4_v2"]["class_monotonicity_violations"]
        + kor_res["pass4_v2_with_memory"]["class_monotonicity_violations"]
    )
    max_false_open_blackout_v2_mem = 0.0
    max_false_open_pkt_v2_mem = 0.0
    for ds_name in ("camp_fire", "korea_2025"):
        ds = stress_res[ds_name]
        for mode in ("mode1_total_feed_drop", "mode2_frozen_buffer_aging"):
            for dur in ("30min", "60min", "120min"):
                blk = ds[mode][dur]
                total_mono_viol += blk["v2_mem_class_monotonicity_violations"]
                vm = blk["v2_with_memory"]
                max_false_open_blackout_v2_mem = max(max_false_open_blackout_v2_mem, vm["silent_false_open_rate"])
                max_false_open_v2_mem = max(max_false_open_v2_mem, vm["silent_false_open_rate"])
                total_cap_viol_v2_mem += vm["burnout_cap_violations"]
                if vm["stale_human_review_rate"] is not None:
                    min_stale_review_rate = min(min_stale_review_rate, vm["stale_human_review_rate"])
        for drop_k in ("drop_25pct", "drop_50pct"):
            total_mono_viol += ds["random_packet_drops"][drop_k]["v2_mem_class_monotonicity_violations"]
            vm = ds["random_packet_drops"][drop_k]["v2_with_memory"]
            max_false_open_pkt_v2_mem = max(max_false_open_pkt_v2_mem, vm["silent_false_open_rate"])
            max_false_open_v2_mem = max(max_false_open_v2_mem, vm["silent_false_open_rate"])
            total_cap_viol_v2_mem += vm["burnout_cap_violations"]

    v2_4_checks = {
        "zero_silent_false_open_all_blackouts": max_false_open_blackout_v2_mem == 0.0,
        "zero_silent_false_open_all_blackouts_and_drops": max_false_open_v2_mem == 0.0,
        "zero_burnout_cap_violations": total_cap_viol_v2_mem == 0,
        "100pct_human_review_on_stale_blackouts": min_stale_review_rate == 1.0,
        "zero_class_monotonicity_violations": total_mono_viol == 0,
    }

    return {
        "V2-2_Camp_Fire": {
            "verdict": "PASS" if all(v2_2_checks.values()) else "FAIL",
            "checks": v2_2_checks,
        },
        "V2-3_Korea_RD1_RD12": {
            "verdict": "PASS" if all(v2_3_checks.values()) else "FAIL",
            "expressway_fb_reduction_all8_frac": round(fb_red_all8, 4),
            "checks": v2_3_checks,
        },
        "V2-4_Telemetry_Dropout_Resilience": {
            "verdict": "PASS" if all(v2_4_checks.values()) else "FAIL",
            "max_silent_false_open_rate_v2_mem": max_false_open_v2_mem,
            "total_burnout_cap_violations_v2_mem": total_cap_viol_v2_mem,
            "min_stale_human_review_rate_v2_mem": min_stale_review_rate,
            "total_class_monotonicity_violations": total_mono_viol,
            "checks": v2_4_checks,
        },
    }


def main() -> None:
    t0 = time.perf_counter()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/4] Loading Camp Fire 2018 (strict 500 m / +/-60 min holdout)...")
    camp = load_camp_dataset()
    print(f"      Camp strict fire obs: {len(camp['fire_strict_t_s'])}/{camp['fire_total']}, "
          f"road rows: {len(camp['placed_rows'])}, burnovers: {len(camp['burnovers'])}")

    print("[2/4] Running Camp Fire 2018 benchmark & component ablations...")
    camp_res = run_camp_benchmark(camp)

    print("[3/4] Loading & running March 2025 Korea RD1-RD12 benchmark (Mapzen z12 DEM + KMA ASOS wind)...")
    kor = load_korea_dataset()
    kor_res = run_korea_benchmark(kor)

    print("[4/4] Running Telemetry-Dropout (30/60/120 min, Modes 1 & 2) & Packet-Drop (25%/50%) stress tests...")
    stress_res = run_dropout_stress_test(camp, kor)

    verdicts = evaluate_protocol_verdicts(camp_res, kor_res, stress_res)
    elapsed_s = round(time.perf_counter() - t0, 2)

    payload = {
        "protocol": "results_exp6/PROTOCOL_EXP6_PASS4_V2.md",
        "scope_note": "All numbers are strictly model output in retrospective replay scenarios on read-only reconstructed inputs.",
        "runtime_s": elapsed_s,
        "camp_fire": camp_res,
        "korea_2025": kor_res,
        "telemetry_dropout_stress": stress_res,
        "verdicts": verdicts,
    }
    blob = json.dumps(payload, indent=2, ensure_ascii=False)
    OUT_JSON.write_text(blob + "\n", encoding="utf-8")
    digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    print(f"\nSaved {OUT_JSON} (SHA-256: {digest[:16]}..., elapsed: {elapsed_s:.2f} s)")
    print("Protocol Verdicts:")
    for k, v in verdicts.items():
        print(f"  {k}: {v['verdict']} -> {v['checks']}")


if __name__ == "__main__":
    main()
