#!/usr/bin/env python3
"""Isolated subprocess worker for a single (fire, bitmask) cell of the 2^4 = 16 ablation.

Runs in a fresh Python process so `resource.getrusage(RUSAGE_SELF).ru_maxrss` and
`tracemalloc.get_traced_memory()[1]` reflect uncontaminated peak memory for the
exact active layer subset.

Bitmask convention (0..15):
  bit 0 (1): L1 / L1*  Fast Geostationary Active-Fire Upgrade
  bit 1 (2): L2*       Moisture / VWC (MODIS MOD09A1 NDII + ERA5-Land SM & T/RH)
  bit 2 (4): L3        ESA Sentinel-1 C-band SAR (10/30 m RTC)
  bit 3 (8): L4*       30 m Canopy Structure (VH, CBH, CBD) + Landsat TVDI

All metrics are strictly model output in retrospective replay scenarios.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import resource
import sys
import time
import tracemalloc
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from scripts.run_exp6_pass4_v2 import (  # noqa: E402
    KOREA_DISCS_PATH,
    KST,
    PST,
    TO_5179,
    TO_LL5179,
    TO_UTM10,
    UTC,
    calibration_metrics,
    load_camp_dataset,
    load_korea_dataset,
    wilson_ci,
)
from scripts.run_exp6_pass4_v3 import (  # noqa: E402
    EXACT_KMA_STATIONS_LL,
    TO_LL10,
    CampCopernicusDEM,
    KoreaKMAWindV3,
)
from src.pass4_v3 import (  # noqa: E402
    HazardMechanism,
    PASS4Evaluation,
    PASS4V3Config,
    PassabilityStatus,
    UpstreamFront,
    VehicleClass,
    evaluate_corridor_tcp,
    evaluate_pass4_v3_point,
)
from src.satellite_uncertainty import GEO_R_PIX_M  # noqa: E402

from sat_layers import (  # noqa: E402
    CACHE_ROOT,
    HST,
    KEEP_LOW,
    KEEP_STD,
    RLF_ROOT,
    SWMAX_ROOT,
    CopDEM30,
    L2MoistureLayer,
    L3Sentinel1Layer,
    L4CanopyThermalLayer,
    apply_sar_burn_confirmation,
    build_local_pass4_config,
    causal_slice_fast,
    detect_l1_mir_tir_anomalies,
    load_fire_wind_era5,
    mask_to_code,
    mask_to_flags,
    mask_to_name,
    propagate_fire_front_scaled,
)

# Projection transformers for Lahaina (UTM 4N) and Eaton (UTM 11N)
TO_UTM4 = Transformer.from_crs(4326, 32604, always_xy=True)
TO_UTM11 = Transformer.from_crs(4326, 32611, always_xy=True)

CAMP_EPOCH_UTC = datetime(2018, 11, 8, 8, 0, tzinfo=UTC).timestamp()  # 2018-11-08 00:00 PST
KOREA_EVAL_START_UTC = datetime(2025, 3, 25, 6, 0, tzinfo=KST).astimezone(UTC).timestamp()
LAHAINA_EVAL_START_UTC = datetime(2023, 8, 8, 14, 0, tzinfo=HST).astimezone(UTC).timestamp()
LAHAINA_EVAL_END_UTC = datetime(2023, 8, 9, 2, 30, tzinfo=HST).astimezone(UTC).timestamp()
EATON_EVAL_START_UTC = datetime(2025, 1, 7, 18, 0, tzinfo=PST).astimezone(UTC).timestamp()
EATON_EVAL_END_UTC = datetime(2025, 1, 8, 19, 0, tzinfo=PST).astimezone(UTC).timestamp()

FIRE_BBOX = {
    "camp_2018": [-121.74, 39.65, -121.38, 39.88],
    "uiseong_2025": [128.50, 36.26, 129.48, 36.66],
    "lahaina_2023": [-156.73, 20.80, -156.59, 20.95],
    "eaton_2025": [-118.20, 34.13, -118.00, 34.26],
}

# Verified causal mid-fire Sentinel-1 RTC acquisition timestamps (None where 0 mid-fire passes exist)
S1_MID_UTC = {
    "camp_2018": "2018-11-09T14:15:13Z",
    "uiseong_2025": None,
    "lahaina_2023": None,
    "eaton_2025": "2025-01-09T01:50:19Z",
}

CAMP_FDCC_CSV = RLF_ROOT / "raw/camp_2018/goes/goes16_fdcc_pixels_bbox.csv"
CAMP_VIIRS_CSV = RLF_ROOT / "fires/camp_2018/inputs/detections.csv"
LAHAINA_EVENTS_CSV = RLF_ROOT / "fires/lahaina_2023/inputs/events.csv"
LAHAINA_VIIRS_CSV = RLF_ROOT / "fires/lahaina_2023/inputs/detections_after_final_time.csv"
EATON_EVENTS_CSV = RLF_ROOT / "fires/eaton_2025/inputs/events.csv"
EATON_VIIRS_CSV = RLF_ROOT / "fires/eaton_2025/inputs/detections.csv"
EATON_DEM_PATH = SWMAX_ROOT / "cache/F1-Da/dem/eaton_2025_dem.npz"

DEFAULT_CFG = PASS4V3Config()
ORDERED_VCS = (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG)


def _parse_iso_utc(s: str) -> float:
    return datetime.fromisoformat(s.strip().replace("Z", "+00:00")).timestamp()


def _rss_mb() -> float:
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes; Linux reports kilobytes
    return raw / (1024.0 * 1024.0) if sys.platform == "darwin" else raw / 1024.0


def _read_s1_mid_utc(fire: str) -> str | None:
    mp = CACHE_ROOT / "static_manifest.json"
    if mp.exists():
        try:
            m = json.loads(mp.read_text(encoding="utf-8"))
            val = m.get(fire, {}).get("l3_s1", {}).get("mid_datetime_utc")
            if val is not None:
                return str(val)
        except Exception:
            pass
    return S1_MID_UTC.get(fire)


def _confusion_summary(tp: int, fn: int, fp: int, tn: int) -> dict[str, Any]:
    n_pos = tp + fn
    n_neg = fp + tn
    recall = tp / n_pos if n_pos > 0 else None
    fnr = fn / n_pos if n_pos > 0 else None
    spec = tn / n_neg if n_neg > 0 else None
    fpr = fp / n_neg if n_neg > 0 else None
    prec = tp / (tp + fp) if (tp + fp) > 0 else None
    f1 = (2.0 * tp / (2.0 * tp + fp + fn)) if (2 * tp + fp + fn) > 0 else 0.0
    return {
        "TP": int(tp),
        "FN": int(fn),
        "FP": int(fp),
        "TN": int(tn),
        "n_pos": int(n_pos),
        "n_neg": int(n_neg),
        "fnr": round(fnr, 4) if fnr is not None else None,
        "recall": round(recall, 4) if recall is not None else None,
        "recall_ci95": wilson_ci(tp, n_pos) if n_pos > 0 else None,
        "fnr_ci95": wilson_ci(fn, n_pos) if n_pos > 0 else None,
        "fpr": round(fpr, 4) if fpr is not None else None,
        "specificity": round(spec, 4) if spec is not None else None,
        "specificity_ci95": wilson_ci(tn, n_neg) if n_neg > 0 else None,
        "precision": round(prec, 4) if prec is not None else None,
        "f1": round(f1, 4),
    }


def _lead_stats(leads_min: list[float | None]) -> dict[str, Any]:
    vals = [float(x) for x in leads_min if x is not None and math.isfinite(x)]
    if not vals:
        return {
            "n_detected": 0,
            "n_missed": len(leads_min),
            "n_early": 0,
            "n_late": 0,
            "median_min": None,
            "mean_min": None,
            "p05_min": None,
            "p95_min": None,
            "median_positive_lag_s": 1800,
        }
    arr = np.asarray(vals, dtype=float)
    # Positive lag = max(0, -lead) = late detection delay in seconds
    lags_s = np.maximum(0.0, -arr * 60.0)
    return {
        "n_detected": len(vals),
        "n_missed": len(leads_min) - len(vals),
        "n_early": int(np.sum(arr >= 0.0)),
        "n_late": int(np.sum(arr < 0.0)),
        "median_min": round(float(np.median(arr)), 2),
        "mean_min": round(float(np.mean(arr)), 2),
        "p05_min": round(float(np.percentile(arr, 5)), 2),
        "p95_min": round(float(np.percentile(arr, 95)), 2),
        "median_positive_lag_s": int(max(60, round(float(np.median(lags_s))))),
    }


def _l1_false_alarm_audit(l1_xy: np.ndarray, base_xy: np.ndarray) -> dict[str, Any]:
    if len(l1_xy) == 0 or len(base_xy) == 0:
        return {"n_l1_px": int(len(l1_xy)), "n_outside_10km": 0, "frac_outside_10km": 0.0}
    tree = cKDTree(base_xy)
    d, _ = tree.query(l1_xy)
    n_out = int(np.sum(d > 10_000.0))
    return {
        "n_l1_px": int(len(l1_xy)),
        "n_outside_10km": n_out,
        "frac_outside_10km": round(n_out / max(1, len(l1_xy)), 4),
        "max_dist_to_baseline_m": round(float(np.max(d)), 1),
    }


def _eval_three_classes(
    road_xy: tuple[float, float],
    t_eval_s: float,
    front: UpstreamFront,
    ws: float,
    wd: float,
    road_elev_m: float | None,
    road_slope_pct: float,
    cfg: PASS4V3Config,
    sar_burn: bool,
) -> tuple[PASS4Evaluation, PASS4Evaluation, PASS4Evaluation]:
    ev_c = apply_sar_burn_confirmation(
        evaluate_pass4_v3_point(
            road_xy, t_eval_s, front, wind_mps=ws, wind_from_deg=wd,
            vehicle_class=VehicleClass.CIV, road_elev_m=road_elev_m,
            road_slope_pct=road_slope_pct, cfg=cfg,
        ),
        sar_burn, VehicleClass.CIV,
    )
    ev_v = apply_sar_burn_confirmation(
        evaluate_pass4_v3_point(
            road_xy, t_eval_s, front, wind_mps=ws, wind_from_deg=wd,
            vehicle_class=VehicleClass.VAN, road_elev_m=road_elev_m,
            road_slope_pct=road_slope_pct, cfg=cfg,
        ),
        sar_burn, VehicleClass.VAN,
    )
    ev_e = apply_sar_burn_confirmation(
        evaluate_pass4_v3_point(
            road_xy, t_eval_s, front, wind_mps=ws, wind_from_deg=wd,
            vehicle_class=VehicleClass.ENG, road_elev_m=road_elev_m,
            road_slope_pct=road_slope_pct, cfg=cfg,
        ),
        sar_burn, VehicleClass.ENG,
    )
    return ev_c, ev_v, ev_e


def _load_static_layers(
    fire: str, flags: dict[str, bool]
) -> tuple[L2MoistureLayer | None, L3Sentinel1Layer | None, L4CanopyThermalLayer | None, list[Path], dict[str, Any]]:
    fdir = CACHE_ROOT / fire
    extra_files: list[Path] = []
    status: dict[str, Any] = {}
    l2 = l3 = l4 = None
    if flags["L2"]:
        if (fdir / "l2_era5_hourly.npz").exists():
            l2 = L2MoistureLayer(fdir)
            extra_files.extend([p for p in l2.files if p.exists()])
            status["L2"] = {"loaded": True, "has_modis": l2.ndii is not None}
        else:
            status["L2"] = {"loaded": False, "reason": "missing_era5"}
    if flags["L3"]:
        if (fdir / "l3_sentinel1_rtc.npz").exists():
            mid_utc = _read_s1_mid_utc(fire)
            l3 = L3Sentinel1Layer(fdir, mid_datetime_utc=mid_utc)
            extra_files.extend([p for p in l3.files if p.exists()])
            status["L3"] = {"loaded": True, "has_mid": l3.has_mid, "mid_datetime_utc": mid_utc}
        else:
            status["L3"] = {"loaded": False, "reason": "missing_s1"}
    if flags["L4"]:
        l4 = L4CanopyThermalLayer(fire, fdir)
        extra_files.extend([p for p in l4.files if p.exists()])
        status["L4"] = {
            "loaded": len(l4.files) > 0,
            "has_ch": l4.ch_m is not None,
            "has_cbh": l4.cbh_m is not None,
            "has_cbd": l4.cbd_kg_m3 is not None,
            "has_tvdi": l4.tvdi is not None,
            "has_hls": l4.hls_ndvi is not None,
            "has_wc": l4.wc is not None,
        }
    return l2, l3, l4, extra_files, status


def _load_viirs_csv(
    csv_path: Path,
    transformer: Transformer,
    t_max_utc: float,
    t_min_utc: float = 0.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    xs, ys, ts = [], [], []
    with open(csv_path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            tu = _parse_iso_utc(r["acq_utc"])
            if tu < t_min_utc or tu > t_max_utc:
                continue
            lo, la = float(r["lon"]), float(r["lat"])
            x, y = transformer.transform(lo, la)
            xs.append(x)
            ys.append(y)
            ts.append(tu)
    if not ts:
        return np.zeros((0, 2), dtype=float), np.zeros((0,), dtype=float), np.zeros((0,), dtype=float)
    xy = np.column_stack([xs, ys]).astype(float)
    ta = np.asarray(ts, dtype=float)
    rad = np.full(len(ta), 375.0, dtype=float)
    return xy, ta, rad


def _disk_bytes(paths: list[Path]) -> int:
    seen: set[Path] = set()
    tot = 0
    for p in paths:
        rp = p.resolve()
        if rp not in seen and rp.exists():
            seen.add(rp)
            tot += rp.stat().st_size
    return tot


def _digest_evals(evals: list[PASS4Evaluation]) -> str:
    h = hashlib.sha256()
    for ev in evals:
        h.update(f"{int(ev.blocked)}:{int(ev.telemetry_observed)}:{ev.p_passable:.6f}|".encode("ascii"))
    return h.hexdigest()[:16]


def _latency_summary(ms_list: list[float]) -> dict[str, Any]:
    if not ms_list:
        return {"n_updates": 0, "med_ms": 0.0, "mean_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
    a = np.asarray(ms_list, dtype=float)
    return {
        "n_updates": int(len(a)),
        "med_ms": round(float(np.median(a)), 3),
        "mean_ms": round(float(np.mean(a)), 3),
        "p95_ms": round(float(np.percentile(a, 95)), 3),
        "max_ms": round(float(np.max(a)), 3),
    }


def _score_binary_list(
    evals: list[PASS4Evaluation],
    is_blocked_true: list[bool],
) -> dict[str, Any]:
    """Compute both observed-detection and fail-safe confusion matrices + calibration."""
    tp = fn = fp = tn = 0
    fs_tp = fs_fn = fs_fp = fs_tn = 0
    unobs_pos = unobs_neg = 0
    probs_all, y_all = [], []
    probs_obs, y_obs = [], []
    for ev, true_blk in zip(evals, is_blocked_true):
        obs_pred = bool(ev.blocked and ev.telemetry_observed)
        fs_pred = bool(ev.blocked)
        if true_blk:
            if obs_pred:
                tp += 1
            else:
                fn += 1
            if fs_pred:
                fs_tp += 1
            else:
                fs_fn += 1
            if not ev.telemetry_observed:
                unobs_pos += 1
        else:
            if obs_pred:
                fp += 1
            else:
                tn += 1
            if fs_pred:
                fs_fp += 1
            else:
                fs_tn += 1
            if not ev.telemetry_observed:
                unobs_neg += 1
        probs_all.append(float(ev.p_passable))
        y_all.append(0 if true_blk else 1)  # matches PASS-4 p_passable: 1 = passable, 0 = blocked
        if ev.telemetry_observed:
            probs_obs.append(float(ev.p_passable))
            y_obs.append(0 if true_blk else 1)
    return {
        "observed_detection": _confusion_summary(tp, fn, fp, tn),
        "fail_safe_all": _confusion_summary(fs_tp, fs_fn, fs_fp, fs_tn),
        "unobserved_pos": unobs_pos,
        "unobserved_neg": unobs_neg,
        "calibration_all": calibration_metrics(probs_all, y_all),
        "calibration_observed_only": calibration_metrics(probs_obs, y_obs),
    }


def _cfg_for_point(
    lon: float,
    lat: float,
    t_utc_s: float,
    ws: float,
    l2: L2MoistureLayer | None,
    l3: L3Sentinel1Layer | None,
    l4: L4CanopyThermalLayer | None,
) -> tuple[PASS4V3Config, float, bool]:
    if l2 is None and l3 is None and l4 is None:
        return DEFAULT_CFG, 1.0, False
    return build_local_pass4_config(lon, lat, t_utc_s, ws, l2, l3, l4)


# ---------------------------------------------------------------------------
# Fire 1: Camp Fire 2018 (strictly satellite inputs, NO NIST FIRE_ARRIVAL)
# ---------------------------------------------------------------------------

def run_camp(mask: int) -> dict[str, Any]:
    flags = mask_to_flags(mask)
    camp = load_camp_dataset()
    rows = camp["placed_rows"]
    dem = CampCopernicusDEM()
    wind = camp["wind"]

    pts_ll = [TO_LL10.transform(r["x"], r["y"]) for r in rows]
    pts_el_slp = [dem.elev_and_slope_pct_utm(r["x"], r["y"]) for r in rows]
    bo_ll = [TO_LL10.transform(b["xy"][0], b["xy"][1]) for b in camp["burnovers"]]
    bo_el_slp = [dem.elev_and_slope_pct_utm(b["xy"][0], b["xy"][1]) for b in camp["burnovers"]]

    tracemalloc.start()
    t_ing0 = time.perf_counter()

    # Baseline GOES-16 FDCC (masks 10-14, 30-34) + VIIRS 375 m
    base_files = [CAMP_FDCC_CSV, CAMP_VIIRS_CSV, dem.path]
    bx, by, bt, br = [], [], [], []
    lx, ly, lt, lr = [], [], [], []
    with open(CAMP_FDCC_CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            mk = int(r["mask"])
            tu = _parse_iso_utc(r["scan_end_utc"])
            x, y = TO_UTM10.transform(float(r["lon"]), float(r["lat"]))
            ts_rel = tu - CAMP_EPOCH_UTC
            if mk in KEEP_STD:
                bx.append(x); by.append(y); bt.append(ts_rel); br.append(GEO_R_PIX_M)
            elif mk in KEEP_LOW and flags["L1"]:
                lx.append(x); ly.append(y); lt.append(ts_rel); lr.append(GEO_R_PIX_M)

    t_max_utc = datetime(2018, 11, 10, 12, 0, tzinfo=UTC).timestamp()
    v_xy, v_tu, v_rad = _load_viirs_csv(CAMP_VIIRS_CSV, TO_UTM10, t_max_utc)
    if len(v_tu) > 0:
        bx.extend(v_xy[:, 0].tolist()); by.extend(v_xy[:, 1].tolist())
        bt.extend((v_tu - CAMP_EPOCH_UTC).tolist()); br.extend(v_rad.tolist())

    base_xy = np.column_stack([bx, by]).astype(float)
    base_t = np.asarray(bt, dtype=float)
    base_r = np.asarray(br, dtype=float)

    extra_files: list[Path] = []
    l1_stats: dict[str, Any] = {"active": flags["L1"]}
    if flags["L1"]:
        p_radc = CACHE_ROOT / "camp_2018" / "l1_goes16_radc_5min.npz"
        if p_radc.exists():
            extra_files.append(p_radc)
            alo, ala, atu, st = detect_l1_mir_tir_anomalies(p_radc, tz_offset_hours=-8.0, inner_bbox=FIRE_BBOX["camp_2018"])
            l1_stats["radc_detector"] = st
            l1_stats["fdcc_low_conf_added"] = len(lt)
            if len(atu) > 0:
                ax, ay = TO_UTM10.transform(alo, ala)
                lx.extend(np.asarray(ax).tolist()); ly.extend(np.asarray(ay).tolist())
                lt.extend((atu - CAMP_EPOCH_UTC).tolist()); lr.extend([GEO_R_PIX_M] * len(atu))
                l1_stats["false_alarm_audit"] = _l1_false_alarm_audit(np.column_stack([ax, ay]), base_xy)
            else:
                l1_stats["false_alarm_audit"] = {"n_l1_px": 0, "n_outside_10km": 0, "frac_outside_10km": 0.0}
        else:
            l1_stats["radc_detector"] = {"loaded": False}
            l1_stats["fdcc_low_conf_added"] = len(lt)

    if lx:
        fire_xy = np.vstack([base_xy, np.column_stack([lx, ly]).astype(float)])
        fire_t = np.concatenate([base_t, np.asarray(lt, dtype=float)])
        fire_r = np.concatenate([base_r, np.asarray(lr, dtype=float)])
    else:
        fire_xy, fire_t, fire_r = base_xy, base_t, base_r
    fire_el = dem.elev_array_utm(fire_xy)

    l2, l3, l4, st_files, layer_status = _load_static_layers("camp_2018", flags)
    extra_files.extend(st_files)
    ingest_s = time.perf_counter() - t_ing0
    _, tm_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()  # Stop before timed inference loop to avoid ~12x Python hook overhead

    # Shared cached UpstreamFront builder keyed by (t_s, round(m_ros, 2), round(ws, 1), round(wd, 1))
    slice_cache: dict[float, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]] = {}
    front_cache: dict[tuple[float, float, float, float], UpstreamFront] = {}

    def _get_front(t_s: float, m_ros: float, ws: float, wd: float) -> UpstreamFront:
        fk = (t_s, round(m_ros, 2), round(ws, 1), round(wd, 1))
        fr = front_cache.get(fk)
        if fr is not None:
            return fr
        sl = slice_cache.get(t_s)
        if sl is None:
            sl = causal_slice_fast(fire_xy, fire_t, fire_r, fire_el, t_s, 14400.0)
            slice_cache[t_s] = sl
        fr = propagate_fire_front_scaled(
            sl[0], sl[1], t_s, fire_radius_m=sl[2], fire_elev_m=sl[3],
            wind_mps=ws, wind_from_deg=wd, m_ros=fk[1], flaming_residence_s=3600.0,
        )
        front_cache[fk] = fr
        return fr

    # 1. Primary 218 placed observations (195 blocked + 23 passable)
    evals_cls: dict[str, list[PASS4Evaluation]] = {vc.name: [] for vc in ORDERED_VCS}
    true_blk = [not r["is_passable"] for r in rows]
    mono_viol = 0
    sar_confirm_218 = 0
    m_ros_vals: list[float] = []
    vh_vals: list[float] = []
    mech_counts: Counter[str] = Counter()

    for i, r in enumerate(rows):
        t_s = float(r["t_s"])
        t_utc = CAMP_EPOCH_UTC + t_s
        ws, wd = wind.at(t_s)
        lon, lat = pts_ll[i]
        el, slp = pts_el_slp[i]
        cfg, m_ros, sar_b = _cfg_for_point(lon, lat, t_utc, ws, l2, l3, l4)
        m_ros_vals.append(m_ros)
        vh_vals.append(cfg.vh_default_m)
        if sar_b:
            sar_confirm_218 += 1
        fr = _get_front(t_s, m_ros, ws, wd)
        ec, ev, ee = _eval_three_classes((r["x"], r["y"]), t_s, fr, ws, wd, el, slp, cfg, sar_b)
        evals_cls["CIV"].append(ec); evals_cls["VAN"].append(ev); evals_cls["ENG"].append(ee)
        if ec.p_passable > ev.p_passable + 1e-12 or ev.p_passable > ee.p_passable + 1e-12:
            mono_viol += 1
        if (not r["is_passable"]) and ec.blocked and ec.telemetry_observed:
            mech_counts[ec.dominant_mechanism.value] += 1

    # Class-matched 218 (CIV for blocked, matched_vc for passable)
    cm_evals = [
        evals_cls[r["matched_vc"].name][i] if r["is_passable"] else evals_cls["CIV"][i]
        for i, r in enumerate(rows)
    ]

    # 2. Timed 41 hourly network updates (all 218 points x 3 classes) + 943 site-hours + pre-blocking negatives
    hourly_s = [(420.0 + 60.0 * h) * 60.0 for h in range(41)]
    pass_idx = [i for i, r in enumerate(rows) if r["is_passable"]]
    blk_idx = [i for i, r in enumerate(rows) if not r["is_passable"]]
    fb_obs = {vc.name: 0 for vc in ORDERED_VCS}
    fb_obs["CM"] = 0
    fb_fs = {vc.name: 0 for vc in ORDERED_VCS}
    pre_neg_evals: list[PASS4Evaluation] = []
    update_ms: list[float] = []
    sar_confirm_943 = 0

    for t_s in hourly_s:
        # Clear slice/front cache for this tick so latency measures honest real-time per-tick work
        t_u0 = time.perf_counter()
        t_utc = CAMP_EPOCH_UTC + t_s
        ws, wd = wind.at(t_s)
        sl = causal_slice_fast(fire_xy, fire_t, fire_r, fire_el, t_s, 14400.0)
        tick_fronts: dict[float, UpstreamFront] = {}
        for i, r in enumerate(rows):
            lon, lat = pts_ll[i]
            el, slp = pts_el_slp[i]
            cfg, m_ros, sar_b = _cfg_for_point(lon, lat, t_utc, ws, l2, l3, l4)
            mk = round(m_ros, 2)
            fr = tick_fronts.get(mk)
            if fr is None:
                fr = propagate_fire_front_scaled(
                    sl[0], sl[1], t_s, fire_radius_m=sl[2], fire_elev_m=sl[3],
                    wind_mps=ws, wind_from_deg=wd, m_ros=mk, flaming_residence_s=3600.0,
                )
                tick_fronts[mk] = fr
            ec, ev, ee = _eval_three_classes((r["x"], r["y"]), t_s, fr, ws, wd, el, slp, cfg, sar_b)
            if ec.p_passable > ev.p_passable + 1e-12 or ev.p_passable > ee.p_passable + 1e-12:
                mono_viol += 1
            if r["is_passable"]:
                if sar_b:
                    sar_confirm_943 += 1
                for vcn, eo in (("CIV", ec), ("VAN", ev), ("ENG", ee)):
                    if eo.blocked:
                        fb_fs[vcn] += 1
                        if eo.telemetry_observed:
                            fb_obs[vcn] += 1
                em = {"CIV": ec, "VAN": ev, "ENG": ee}[r["matched_vc"].name]
                if em.blocked and em.telemetry_observed:
                    fb_obs["CM"] += 1
            elif t_s <= r["t_s"] - 3600.0:
                pre_neg_evals.append(ec)
        update_ms.append((time.perf_counter() - t_u0) * 1000.0)

    pre_neg_fp = sum(1 for e in pre_neg_evals if e.blocked and e.telemetry_observed)

    # 3. 23 NIST TN 2252 burnovers (CIV at t and t-30)
    bo_t = bo_t30 = bo_t_fs = 0
    for bi, bo in enumerate(camp["burnovers"]):
        lon, lat = bo_ll[bi]
        el, slp = bo_el_slp[bi]
        for off_s, is_t0 in ((0.0, True), (-1800.0, False)):
            tq = float(bo["t0_s"]) + off_s
            ws, wd = wind.at(tq)
            cfg, m_ros, sar_b = _cfg_for_point(lon, lat, CAMP_EPOCH_UTC + tq, ws, l2, l3, l4)
            fr = _get_front(tq, m_ros, ws, wd)
            ec = apply_sar_burn_confirmation(
                evaluate_pass4_v3_point(
                    bo["xy"], tq, fr, wind_mps=ws, wind_from_deg=wd,
                    vehicle_class=VehicleClass.CIV, road_elev_m=el, road_slope_pct=slp, cfg=cfg,
                ),
                sar_b, VehicleClass.CIV,
            )
            if ec.blocked:
                if is_t0:
                    bo_t_fs += 1
                if ec.telemetry_observed:
                    if is_t0:
                        bo_t += 1
                    else:
                        bo_t30 += 1

    # 4. Lead time over 195 blocked roads (5-min causal scan from 06:00 PST to t_rec + 180 min)
    scan_max_s = max(float(rows[i]["t_s"]) for i in blk_idx) + 10800.0
    scan_ticks = np.arange(360.0 * 60.0, scan_max_s + 1.0, 300.0)
    first_blk: dict[int, float] = {}
    remaining = set(blk_idx)
    for ts in scan_ticks:
        if not remaining:
            break
        tf = float(ts)
        # Drop any road already past t_rec + 180 min
        expired = [i for i in remaining if tf > float(rows[i]["t_s"]) + 10800.0]
        for i in expired:
            remaining.remove(i)
        if not remaining:
            break
        ws, wd = wind.at(tf)
        t_utc = CAMP_EPOCH_UTC + tf
        sl = causal_slice_fast(fire_xy, fire_t, fire_r, fire_el, tf, 14400.0)
        if len(sl[1]) == 0 and (l3 is None or not l3.has_mid or (l3.mid_t_utc_s is not None and t_utc < l3.mid_t_utc_s)):
            continue
        tf_cache: dict[float, UpstreamFront] = {}
        hit_now = []
        for i in remaining:
            lon, lat = pts_ll[i]
            el, slp = pts_el_slp[i]
            cfg, m_ros, sar_b = _cfg_for_point(lon, lat, t_utc, ws, l2, l3, l4)
            mk = round(m_ros, 2)
            fr = tf_cache.get(mk)
            if fr is None:
                fr = propagate_fire_front_scaled(
                    sl[0], sl[1], tf, fire_radius_m=sl[2], fire_elev_m=sl[3],
                    wind_mps=ws, wind_from_deg=wd, m_ros=mk, flaming_residence_s=3600.0,
                )
                tf_cache[mk] = fr
            ec = apply_sar_burn_confirmation(
                evaluate_pass4_v3_point(
                    (rows[i]["x"], rows[i]["y"]), tf, fr, wind_mps=ws, wind_from_deg=wd,
                    vehicle_class=VehicleClass.CIV, road_elev_m=el, road_slope_pct=slp, cfg=cfg,
                ),
                sar_b, VehicleClass.CIV,
            )
            if ec.blocked and ec.telemetry_observed:
                first_blk[i] = tf
                hit_now.append(i)
        for i in hit_now:
            remaining.remove(i)

    leads = [((float(rows[i]["t_s"]) - first_blk[i]) / 60.0) if i in first_blk else None for i in blk_idx]

    base_b = _disk_bytes(base_files)
    ext_b = _disk_bytes(extra_files)
    return {
        "fire": "camp_2018",
        "mask": mask,
        "code": mask_to_code(mask),
        "name": mask_to_name(mask),
        "flags": flags,
        "layer_status": layer_status,
        "l1_stats": l1_stats,
        "n_fire_detections": int(len(fire_t)),
        "primary_civ": _score_binary_list(evals_cls["CIV"], true_blk),
        "classes": {
            "CIV": _score_binary_list(evals_cls["CIV"], true_blk)["observed_detection"],
            "VAN": _score_binary_list(evals_cls["VAN"], true_blk)["observed_detection"],
            "ENG": _score_binary_list(evals_cls["ENG"], true_blk)["observed_detection"],
            "CM": _score_binary_list(cm_evals, true_blk),
        },
        "lead_time": _lead_stats(leads),
        "burnovers_23": {"obs_at_t": bo_t, "obs_at_t30": bo_t30, "fs_at_t": bo_t_fs, "n": len(camp["burnovers"])},
        "false_block_hours_943_obs": fb_obs,
        "false_block_hours_943_fs": fb_fs,
        "pre_blocking_hourly_neg": {
            "fp": pre_neg_fp,
            "n": len(pre_neg_evals),
            "fpr": round(pre_neg_fp / max(1, len(pre_neg_evals)), 4),
        },
        "dominant_mechanisms_civ": dict(mech_counts),
        "diagnostics": {
            "m_ros_med": round(float(np.median(m_ros_vals)), 4),
            "m_ros_min": round(float(np.min(m_ros_vals)), 4),
            "m_ros_max": round(float(np.max(m_ros_vals)), 4),
            "vh_med_m": round(float(np.median(vh_vals)), 2),
            "sar_confirm_218": sar_confirm_218,
            "sar_confirm_943": sar_confirm_943,
            "digest_civ": _digest_evals(evals_cls["CIV"]),
        },
        "class_monotonicity_violations": mono_viol,
        "compute": {
            "ingest_preprocess_s": round(ingest_s, 4),
            "update_latency": _latency_summary(update_ms),
            "peak_rss_mb": round(_rss_mb(), 2),
            "tracemalloc_peak_mb": round(tm_peak / (1024.0 * 1024.0), 2),
            "disk_cache_total_mb": round((base_b + ext_b) / (1024.0 * 1024.0), 3),
            "disk_cache_base_mb": round(base_b / (1024.0 * 1024.0), 3),
            "disk_cache_delta_mb": round(ext_b / (1024.0 * 1024.0), 3),
        },
    }


# ---------------------------------------------------------------------------
# Fire 2: Uiseong-Andong 2025 (incl. Yeongdeok RD9-RD12)
# ---------------------------------------------------------------------------

def run_korea(mask: int, no_modis: bool = False) -> dict[str, Any]:
    flags = mask_to_flags(mask)
    kor = load_korea_dataset()
    corridors = kor["corridors"]
    unique_pts = {p["cell_id"]: p for c in corridors for p in c["points"]}
    cids_sorted = sorted(unique_pts.keys())
    pts_ll = {cid: TO_LL5179.transform(unique_pts[cid]["xy"][0], unique_pts[cid]["xy"][1]) for cid in cids_sorted}
    kma = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)

    tracemalloc.start()
    t_ing0 = time.perf_counter()

    base_files = [KOREA_DISCS_PATH]
    # Re-parse raw fire_discs.json inside timed/traced window for fair baseline ingest vs Camp/Lahaina/Eaton
    _raw_discs = json.loads(KOREA_DISCS_PATH.read_text(encoding="utf-8"))["discs"]
    base_xy = np.array([[float(d["x"]), float(d["y"])] for d in _raw_discs], dtype=float)
    base_t = np.array([datetime.fromisoformat(d["t_utc"]).timestamp() for d in _raw_discs], dtype=float)
    base_r = np.array([float(d["r_m"]) for d in _raw_discs], dtype=float)
    base_el = kor["disc_elev"].copy()
    if no_modis:
        keep = base_r != 1000.0
        base_xy, base_t, base_r, base_el = base_xy[keep], base_t[keep], base_r[keep], base_el[keep]

    extra_files: list[Path] = []
    l1_stats: dict[str, Any] = {"active": flags["L1"]}
    if flags["L1"]:
        p_gk = CACHE_ROOT / "uiseong_2025" / "l1_gk2a_la_2min.npz"
        if p_gk.exists():
            extra_files.append(p_gk)
            alo, ala, atu, st = detect_l1_mir_tir_anomalies(p_gk, tz_offset_hours=9.0, inner_bbox=FIRE_BBOX["uiseong_2025"])
            l1_stats["gk2a_detector"] = st
            if len(atu) > 0:
                ax, ay = TO_5179.transform(alo, ala)
                l1_xy = np.column_stack([ax, ay]).astype(float)
                # Nearest baseline disc elevation (avoids reloading full Terrarium PNG map)
                tree_el = cKDTree(base_xy)
                _, idx_el = tree_el.query(l1_xy)
                l1_el = base_el[idx_el]
                l1_stats["false_alarm_audit"] = _l1_false_alarm_audit(l1_xy, base_xy)
                fire_xy = np.vstack([base_xy, l1_xy])
                fire_t = np.concatenate([base_t, atu])
                fire_r = np.concatenate([base_r, np.full(len(atu), 2000.0, dtype=float)])
                fire_el = np.concatenate([base_el, l1_el])
            else:
                l1_stats["false_alarm_audit"] = {"n_l1_px": 0, "n_outside_10km": 0, "frac_outside_10km": 0.0}
                fire_xy, fire_t, fire_r, fire_el = base_xy, base_t, base_r, base_el
        else:
            l1_stats["gk2a_detector"] = {"loaded": False}
            fire_xy, fire_t, fire_r, fire_el = base_xy, base_t, base_r, base_el
    else:
        fire_xy, fire_t, fire_r, fire_el = base_xy, base_t, base_r, base_el

    l2, l3, l4, st_files, layer_status = _load_static_layers("uiseong_2025", flags)
    extra_files.extend(st_files)
    ingest_s = time.perf_counter() - t_ing0
    _, tm_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()  # Stop before timed inference loop to avoid ~12x Python hook overhead

    step_s = 600.0
    n_t = 157
    times = np.array([KOREA_EVAL_START_UTC + i * step_s for i in range(n_t)], dtype=float)

    cell_evals: dict[tuple[str, str], list[PASS4Evaluation]] = {
        (cid, vc.name): [None] * n_t  # type: ignore[list-item]
        for cid in cids_sorted for vc in ORDERED_VCS
    }
    update_ms: list[float] = []
    mono_viol = 0
    m_ros_vals: list[float] = []
    vh_vals: list[float] = []
    corr_cids = {c["id"]: [p["cell_id"] for p in c["points"]] for c in corridors}

    for ti, tf in enumerate(times):
        t_u0 = time.perf_counter()
        tf_f = float(tf)
        sl = causal_slice_fast(fire_xy, fire_t, fire_r, fire_el, tf_f, 14400.0)
        tick_fronts: dict[tuple[float, float, float], UpstreamFront] = {}
        for cid in cids_sorted:
            p = unique_pts[cid]
            px, py = p["xy"]
            lon, lat = pts_ll[cid]
            ws, wd, _stn = kma.at(tf_f, (px, py), mode="sustained")
            cfg, m_ros, sar_b = _cfg_for_point(lon, lat, tf_f, ws, l2, l3, l4)
            if ti % 12 == 0:
                m_ros_vals.append(m_ros)
                vh_vals.append(cfg.vh_default_m)
            fk = (round(m_ros, 2), round(ws, 1), round(wd, 1))
            fr = tick_fronts.get(fk)
            if fr is None:
                fr = propagate_fire_front_scaled(
                    sl[0], sl[1], tf_f, fire_radius_m=sl[2], fire_elev_m=sl[3],
                    wind_mps=ws, wind_from_deg=wd, m_ros=fk[0], flaming_residence_s=3600.0,
                )
                tick_fronts[fk] = fr
            ec, ev, ee = _eval_three_classes((px, py), tf_f, fr, ws, wd, p["elev_m"], p["slope_pct"], cfg, sar_b)
            cell_evals[(cid, "CIV")][ti] = ec
            cell_evals[(cid, "VAN")][ti] = ev
            cell_evals[(cid, "ENG")][ti] = ee
            if ec.p_passable > ev.p_passable + 1e-12 or ev.p_passable > ee.p_passable + 1e-12:
                mono_viol += 1
        update_ms.append((time.perf_counter() - t_u0) * 1000.0)

    # Aggregate corridor TCP metrics (exact Exp 6 v3 logic)
    per_cls_metrics: dict[str, Any] = {}
    per_road_civ: dict[str, Any] = {}
    leads_all_civ: list[float | None] = []
    leads_loc_civ: list[float | None] = []
    mech_counts_civ: Counter[str] = Counter()

    for vc in ORDERED_VCS:
        vcn = vc.name
        det_total = det_exp = det_loc = det_loc_tight = det_at_rec = 0
        exp_fb_all_h = exp_fb_dedup_h = loc_fb_all_h = 0.0
        cal_p_buf, cal_y_buf, cal_p_obs, cal_y_obs = [], [], [], []
        neg_buf_fp = neg_buf_n = neg_buf_unobs = 0
        pos_unobs = 0

        for corr in corridors:
            rid = corr["id"]
            cids = corr_cids[rid]
            rec_t = float(corr["recorded_t_s"])
            corr_seq = [
                evaluate_corridor_tcp(
                    [cell_evals[(c, vcn)][ti] for c in cids],
                    is_expressway=corr["is_expressway"],
                    vehicle_class=vc,
                    cfg=DEFAULT_CFG,  # type: ignore[arg-type]
                )
                for ti in range(n_t)
            ]
            obs_blk = [bool(ev.blocked and ev.telemetry_observed) for ev in corr_seq]
            pre_fb_h = sum(1 for ti, t in enumerate(times) if t < rec_t and obs_blk[ti]) * (step_s / 3600.0)
            if corr["is_expressway"]:
                exp_fb_all_h += pre_fb_h
                if rid in ("RD1", "RD2", "RD3"):
                    exp_fb_dedup_h += pre_fb_h
            else:
                loc_fb_all_h += pre_fb_h

            rec_idx = int(np.argmin(np.abs(times - rec_t)))
            if not corr_seq[rec_idx].telemetry_observed:
                pos_unobs += 1
            if obs_blk[rec_idx]:
                det_at_rec += 1
            iv_blk = [ti for ti, t in enumerate(times) if (rec_t - 7200.0) <= t <= (rec_t + 1800.0) and obs_blk[ti]]
            onsets = [ti for ti in range(n_t) if obs_blk[ti] and (ti == 0 or not obs_blk[ti - 1])]
            if onsets:
                best_on = min(onsets, key=lambda ti: abs(times[ti] - rec_t))
                lead_min = round((rec_t - float(times[best_on])) / 60.0, 1)  # positive = early warning
            else:
                best_on = None
                lead_min = None

            detected = bool(obs_blk[rec_idx] or len(iv_blk) > 0)
            detected_tight = bool(best_on is not None and -120.0 <= (times[best_on] - rec_t) / 60.0 <= 30.0)
            if detected:
                det_total += 1
                if corr["is_expressway"]:
                    det_exp += 1
                else:
                    det_loc += 1
                if vc == VehicleClass.CIV:
                    ev_det = corr_seq[rec_idx] if obs_blk[rec_idx] else corr_seq[iv_blk[0]]
                    mech_counts_civ[ev_det.dominant_mechanism.value] += 1
            if (not corr["is_expressway"]) and detected_tight:
                det_loc_tight += 1

            # Buffered hourly corridor calibration grid (exact Exp 6 n = 176: 164 neg >= 30 min before rec, 12 pos)
            for ti, t in enumerate(times):
                if t > rec_t + 1.0:
                    break
                if int(round((t - KOREA_EVAL_START_UTC) / 60.0)) % 60 == 0 and t < rec_t - 1800.0:
                    ev_h = corr_seq[ti]
                    neg_buf_n += 1
                    if not ev_h.telemetry_observed:
                        neg_buf_unobs += 1
                    if obs_blk[ti]:
                        neg_buf_fp += 1
                    cal_p_buf.append(float(ev_h.p_passable))
                    cal_y_buf.append(1)
                    if ev_h.telemetry_observed:
                        cal_p_obs.append(float(ev_h.p_passable))
                        cal_y_obs.append(1)
            cal_p_buf.append(float(corr_seq[rec_idx].p_passable))
            cal_y_buf.append(0)
            if corr_seq[rec_idx].telemetry_observed:
                cal_p_obs.append(float(corr_seq[rec_idx].p_passable))
                cal_y_obs.append(0)

            if vc == VehicleClass.CIV:
                leads_all_civ.append(lead_min)
                if not corr["is_expressway"]:
                    leads_loc_civ.append(lead_min)
                per_road_civ[rid] = {
                    "is_expressway": corr["is_expressway"],
                    "detected": detected,
                    "blocked_at_rec": obs_blk[rec_idx],
                    "detected_tight": detected_tight,
                    "lead_min": lead_min,
                    "pre_fb_h": round(pre_fb_h, 2),
                    "p_passable_at_rec": round(float(corr_seq[rec_idx].p_passable), 4),
                    "dom_mech_at_rec": corr_seq[rec_idx].dominant_mechanism.value,
                }

        per_cls_metrics[vcn] = {
            "observed_detection": _confusion_summary(det_total, 12 - det_total, neg_buf_fp, neg_buf_n - neg_buf_fp),
            "at_recorded_exact": det_at_rec,
            "det_exp_8": det_exp,
            "det_loc_4": det_loc,
            "det_loc_tight_4": det_loc_tight,
            "exp_fb_all8_h": round(exp_fb_all_h, 2),
            "exp_fb_dedup3_h": round(exp_fb_dedup_h, 2),
            "loc_fb_all4_h": round(loc_fb_all_h, 2),
            "unobserved_pos": pos_unobs,
            "unobserved_neg": neg_buf_unobs,
            "calibration_all": calibration_metrics(cal_p_buf, cal_y_buf),
            "calibration_observed_only": calibration_metrics(cal_p_obs, cal_y_obs),
        }

    # Determinism digest over RD1-RD12 CIV p_passable at recorded index
    dig = hashlib.sha256(json.dumps(per_road_civ, sort_keys=True).encode("utf-8")).hexdigest()[:16]

    base_b = _disk_bytes(base_files)
    ext_b = _disk_bytes(extra_files)
    return {
        "fire": "uiseong_2025",
        "no_modis": no_modis,
        "mask": mask,
        "code": mask_to_code(mask),
        "name": mask_to_name(mask),
        "flags": flags,
        "layer_status": layer_status,
        "l1_stats": l1_stats,
        "n_fire_detections": int(len(fire_t)),
        "primary_civ": per_cls_metrics["CIV"],
        "classes": {k: v["observed_detection"] for k, v in per_cls_metrics.items()},
        "per_road_civ": per_road_civ,
        "lead_time": _lead_stats(leads_all_civ),
        "lead_time_local_4": _lead_stats(leads_loc_civ),
        "dominant_mechanisms_civ": dict(mech_counts_civ),
        "diagnostics": {
            "m_ros_med": round(float(np.median(m_ros_vals)), 4),
            "m_ros_min": round(float(np.min(m_ros_vals)), 4),
            "m_ros_max": round(float(np.max(m_ros_vals)), 4),
            "vh_med_m": round(float(np.median(vh_vals)), 2),
            "digest_civ": dig,
        },
        "class_monotonicity_violations": mono_viol,
        "compute": {
            "ingest_preprocess_s": round(ingest_s, 4),
            "update_latency": _latency_summary(update_ms),
            "peak_rss_mb": round(_rss_mb(), 2),
            "tracemalloc_peak_mb": round(tm_peak / (1024.0 * 1024.0), 2),
            "disk_cache_total_mb": round((base_b + ext_b) / (1024.0 * 1024.0), 3),
            "disk_cache_base_mb": round(base_b / (1024.0 * 1024.0), 3),
            "disk_cache_delta_mb": round(ext_b / (1024.0 * 1024.0), 3),
        },
    }


# ---------------------------------------------------------------------------
# Fire 3: Lahaina 2023 (and Fire 4: Eaton 2025 Supplemental)
# ---------------------------------------------------------------------------

def _run_event_csv_fire(fire: str, mask: int) -> dict[str, Any]:
    flags = mask_to_flags(mask)
    is_lahaina = fire == "lahaina_2023"
    fdir = CACHE_ROOT / fire
    tr = TO_UTM4 if is_lahaina else TO_UTM11
    events_csv = LAHAINA_EVENTS_CSV if is_lahaina else EATON_EVENTS_CSV
    viirs_csv = LAHAINA_VIIRS_CSV if is_lahaina else EATON_VIIRS_CSV
    t_eval0 = LAHAINA_EVAL_START_UTC if is_lahaina else EATON_EVAL_START_UTC
    t_eval1 = LAHAINA_EVAL_END_UTC if is_lahaina else EATON_EVAL_END_UTC
    tz_h = -10.0 if is_lahaina else -8.0

    with open(events_csv, encoding="utf-8-sig") as f:
        all_rows = list(csv.DictReader(f))
    pos_rows = []
    pos_all_fire = []
    ctrl_pts = []
    for r in all_rows:
        if r["lon"].strip() and r["lat"].strip():
            lo, la = float(r["lon"]), float(r["lat"])
            x, y = tr.transform(lo, la)
            if is_lahaina and r["event_id"] in ("LAH-E075", "LAH-E077", "LAH-E062"):
                ctrl_pts.append({"id": r["event_id"], "lon": lo, "lat": la, "xy": (x, y)})
            if r["t_utc"].strip() and r["cause_fire"].strip().lower() == "yes":
                tu = _parse_iso_utc(r["t_utc"])
                item = {"id": r["event_id"], "type": r["type"].strip(), "lon": lo, "lat": la, "xy": (x, y), "t_utc": tu}
                pos_all_fire.append(item)
                if (not is_lahaina) or item["type"] == "ROAD_BLOCKED":
                    pos_rows.append(item)

    wind_fn = load_fire_wind_era5(fire)
    if is_lahaina:
        dem_p = fdir / "base_copdem30.npz"
        dem_obj = CopDEM30(dem_p) if dem_p.exists() else None
        def _el_slp(lo, la):
            return dem_obj.elev_and_slope_pct(lo, la) if dem_obj is not None else (None, 0.0)
        def _el_only(lo, la):
            return dem_obj.elev_m(lo, la) if dem_obj is not None else None
    else:
        dem_p = EATON_DEM_PATH
        dem_e = CampCopernicusDEM(dem_p)
        def _el_slp(lo, la):
            return dem_e.elev_and_slope_pct_ll(lo, la)
        def _el_only(lo, la):
            return dem_e.elev_m(lo, la)

    tracemalloc.start()
    t_ing0 = time.perf_counter()

    fdcc_p = fdir / "base_goes18_fdcc.npz"
    base_files = [fdcc_p, viirs_csv] + ([dem_p] if dem_p.exists() else [])
    with np.load(fdcc_p) as d:
        g_lo = np.asarray(d["lon"], dtype=float)
        g_la = np.asarray(d["lat"], dtype=float)
        g_t = np.asarray(d["t_end_utc_s"], dtype=float)
        g_mk = np.asarray(d["mask"], dtype=int)
    std_m = np.isin(g_mk, list(KEEP_STD)) & (g_t <= t_eval1 + 14400.0)
    gx, gy = tr.transform(g_lo[std_m], g_la[std_m])
    base_xy = np.column_stack([gx, gy]).astype(float) if len(gx) else np.zeros((0, 2), dtype=float)
    base_t = g_t[std_m].astype(float)
    base_r = np.full(len(base_t), GEO_R_PIX_M, dtype=float)
    base_ll = list(zip(g_lo[std_m].tolist(), g_la[std_m].tolist()))

    v_xy, v_t, v_r = _load_viirs_csv(viirs_csv, tr, t_eval1 + 14400.0)
    if len(v_t) > 0:
        base_xy = np.vstack([base_xy, v_xy]) if len(base_xy) else v_xy
        base_t = np.concatenate([base_t, v_t])
        base_r = np.concatenate([base_r, v_r])
        with open(viirs_csv, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                tu = _parse_iso_utc(r["acq_utc"])
                if tu <= t_eval1 + 14400.0:
                    base_ll.append((float(r["lon"]), float(r["lat"])))

    extra_files: list[Path] = []
    l1_stats: dict[str, Any] = {"active": flags["L1"]}
    l1_xy_parts, l1_t_parts, l1_r_parts, l1_ll = [], [], [], []
    if flags["L1"]:
        low_m = np.isin(g_mk, list(KEEP_LOW)) & (g_t <= t_eval1 + 14400.0)
        if np.any(low_m):
            lx, ly = tr.transform(g_lo[low_m], g_la[low_m])
            l1_xy_parts.append(np.column_stack([lx, ly]).astype(float))
            l1_t_parts.append(g_t[low_m].astype(float))
            l1_r_parts.append(np.full(int(np.sum(low_m)), GEO_R_PIX_M, dtype=float))
            l1_ll.extend(zip(g_lo[low_m].tolist(), g_la[low_m].tolist()))
        l1_stats["fdcc_low_conf_added"] = int(np.sum(low_m))
        if is_lahaina:
            p_rad = fdir / "l1_goes18_radc_5min.npz"
            if p_rad.exists():
                extra_files.append(p_rad)
                alo, ala, atu, st = detect_l1_mir_tir_anomalies(p_rad, tz_offset_hours=tz_h, inner_bbox=FIRE_BBOX[fire])
                l1_stats["radc_detector"] = st
                if len(atu) > 0:
                    ax, ay = tr.transform(alo, ala)
                    l1_xy_parts.append(np.column_stack([ax, ay]).astype(float))
                    l1_t_parts.append(atu.astype(float))
                    l1_r_parts.append(np.full(len(atu), GEO_R_PIX_M, dtype=float))
                    l1_ll.extend(zip(alo.tolist(), ala.tolist()))
                    l1_stats["false_alarm_audit"] = _l1_false_alarm_audit(np.column_stack([ax, ay]), base_xy)
                else:
                    l1_stats["false_alarm_audit"] = {"n_l1_px": 0, "n_outside_10km": 0, "frac_outside_10km": 0.0}
            else:
                l1_stats["radc_detector"] = {"loaded": False}
        else:
            p_m2 = fdir / "l1_goes18_fdcm2_1min.npz"
            if p_m2.exists():
                extra_files.append(p_m2)
                with np.load(p_m2) as dm:
                    mlo = np.asarray(dm["lon"], dtype=float)
                    mla = np.asarray(dm["lat"], dtype=float)
                    mt = np.asarray(dm["t_end_utc_s"], dtype=float)
                    mmk = np.asarray(dm["mask"], dtype=int)
                km = np.isin(mmk, list(KEEP_STD | KEEP_LOW)) & (mt <= t_eval1 + 14400.0)
                if np.any(km):
                    mx, my = tr.transform(mlo[km], mla[km])
                    mxy = np.column_stack([mx, my]).astype(float)
                    l1_xy_parts.append(mxy)
                    l1_t_parts.append(mt[km].astype(float))
                    l1_r_parts.append(np.full(len(mx), GEO_R_PIX_M, dtype=float))
                    l1_ll.extend(zip(mlo[km].tolist(), mla[km].tolist()))
                    l1_stats["fdcm2_1min"] = {
                        "n_hits": int(len(mx)),
                        "first_utc": datetime.fromtimestamp(float(mt[km].min()), tz=UTC).isoformat(),
                        "last_utc": datetime.fromtimestamp(float(mt[km].max()), tz=UTC).isoformat(),
                    }
                    l1_stats["false_alarm_audit"] = _l1_false_alarm_audit(mxy, base_xy)

    if l1_xy_parts:
        fire_xy = np.vstack([base_xy] + l1_xy_parts)
        fire_t = np.concatenate([base_t] + l1_t_parts)
        fire_r = np.concatenate([base_r] + l1_r_parts)
        all_ll = base_ll + l1_ll
    else:
        fire_xy, fire_t, fire_r, all_ll = base_xy, base_t, base_r, base_ll

    fire_el = np.array([v if v is not None else float("nan") for v in (_el_only(lo, la) for lo, la in all_ll)], dtype=float)

    l2, l3, l4, st_files, layer_status = _load_static_layers(fire, flags)
    extra_files.extend(st_files)
    ingest_s = time.perf_counter() - t_ing0
    _, tm_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()  # Stop before timed inference loop to avoid ~12x Python hook overhead

    # 1. Evaluate positives at t_rec and negatives (pre-fire hourly >= 60 min before t_rec + 3 Lahaina control pts)
    queries: list[tuple[dict[str, Any], float, bool, str]] = []
    for p in pos_rows:
        queries.append((p, p["t_utc"], True, "pos_primary"))
        th = t_eval0
        while th <= p["t_utc"] - 3600.0 + 1.0:
            queries.append((p, th, False, "neg_prefire"))
            th += 3600.0
    for cp in ctrl_pts:
        th = t_eval0
        while th <= LAHAINA_EVAL_END_UTC - 1800.0 + 1.0:  # 14:00..02:00 HST (13 ticks)
            queries.append((cp, th, False, "neg_control"))
            th += 3600.0

    slice_cache: dict[float, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]] = {}
    front_cache: dict[tuple[float, float, float, float], UpstreamFront] = {}

    def _get_front(tf: float, m_ros: float, ws: float, wd: float) -> UpstreamFront:
        fk = (tf, round(m_ros, 2), round(ws, 1), round(wd, 1))
        fr = front_cache.get(fk)
        if fr is not None:
            return fr
        sl = slice_cache.get(tf)
        if sl is None:
            sl = causal_slice_fast(fire_xy, fire_t, fire_r, fire_el, tf, 14400.0)
            slice_cache[tf] = sl
        fr = propagate_fire_front_scaled(
            sl[0], sl[1], tf, fire_radius_m=sl[2], fire_elev_m=sl[3],
            wind_mps=ws, wind_from_deg=wd, m_ros=fk[1], flaming_residence_s=3600.0,
        )
        front_cache[fk] = fr
        return fr

    evals_cls: dict[str, list[PASS4Evaluation]] = {vc.name: [] for vc in ORDERED_VCS}
    true_blk = [q[2] for q in queries]
    mono_viol = 0
    m_ros_vals: list[float] = []
    vh_vals: list[float] = []
    mech_counts: Counter[str] = Counter()
    ctrl_fp_obs = ctrl_n = 0
    pre_fp_obs = pre_n = 0

    for item, tf, is_pos, kind in queries:
        lo, la = item["lon"], item["lat"]
        el, slp = _el_slp(lo, la)
        ws, wd = wind_fn(tf, lo, la)
        cfg, m_ros, sar_b = _cfg_for_point(lo, la, tf, ws, l2, l3, l4)
        if is_pos:
            m_ros_vals.append(m_ros)
            vh_vals.append(cfg.vh_default_m)
        fr = _get_front(tf, m_ros, ws, wd)
        ec, ev, ee = _eval_three_classes(item["xy"], tf, fr, ws, wd, el, slp, cfg, sar_b)
        evals_cls["CIV"].append(ec); evals_cls["VAN"].append(ev); evals_cls["ENG"].append(ee)
        if ec.p_passable > ev.p_passable + 1e-12 or ev.p_passable > ee.p_passable + 1e-12:
            mono_viol += 1
        if is_pos and ec.blocked and ec.telemetry_observed:
            mech_counts[ec.dominant_mechanism.value] += 1
        elif kind == "neg_control":
            ctrl_n += 1
            if ec.blocked and ec.telemetry_observed:
                ctrl_fp_obs += 1
        elif kind == "neg_prefire":
            pre_n += 1
            if ec.blocked and ec.telemetry_observed:
                pre_fp_obs += 1

    # Secondary: all cause_fire=yes timed+placed on Lahaina (28)
    sec_all_hits = None
    if is_lahaina:
        sh = 0
        for item in pos_all_fire:
            lo, la, tf = item["lon"], item["lat"], item["t_utc"]
            el, slp = _el_slp(lo, la)
            ws, wd = wind_fn(tf, lo, la)
            cfg, m_ros, sar_b = _cfg_for_point(lo, la, tf, ws, l2, l3, l4)
            fr = _get_front(tf, m_ros, ws, wd)
            ec = apply_sar_burn_confirmation(
                evaluate_pass4_v3_point(item["xy"], tf, fr, wind_mps=ws, wind_from_deg=wd, vehicle_class=VehicleClass.CIV, road_elev_m=el, road_slope_pct=slp, cfg=cfg),
                sar_b, VehicleClass.CIV,
            )
            if ec.blocked and ec.telemetry_observed:
                sh += 1
        sec_all_hits = {"hits": sh, "n": len(pos_all_fire), "recall": round(sh / max(1, len(pos_all_fire)), 4)}

    # 2. Timed 5-min network updates across all (pos_rows + ctrl_pts) + lead time scan
    net_pts = pos_rows + ctrl_pts
    net_geom = [_el_slp(p["lon"], p["lat"]) for p in net_pts]
    n_pos = len(pos_rows)
    first_blk: dict[int, float] = {}
    update_ms: list[float] = []
    scan_end = max(t_eval1, max(p["t_utc"] for p in pos_rows) + 10800.0)
    tick_s = t_eval0
    while tick_s <= scan_end + 1.0:
        t_u0 = time.perf_counter()
        sl = causal_slice_fast(fire_xy, fire_t, fire_r, fire_el, tick_s, 14400.0)
        tf_cache: dict[tuple[float, float, float], UpstreamFront] = {}
        for idx, p in enumerate(net_pts):
            lo, la = p["lon"], p["lat"]
            el, slp = net_geom[idx]
            ws, wd = wind_fn(tick_s, lo, la)
            cfg, m_ros, sar_b = _cfg_for_point(lo, la, tick_s, ws, l2, l3, l4)
            fk = (round(m_ros, 2), round(ws, 1), round(wd, 1))
            fr = tf_cache.get(fk)
            if fr is None:
                fr = propagate_fire_front_scaled(
                    sl[0], sl[1], tick_s, fire_radius_m=sl[2], fire_elev_m=sl[3],
                    wind_mps=ws, wind_from_deg=wd, m_ros=fk[0], flaming_residence_s=3600.0,
                )
                tf_cache[fk] = fr
            ec, ev, ee = _eval_three_classes(p["xy"], tick_s, fr, ws, wd, el, slp, cfg, sar_b)
            if ec.p_passable > ev.p_passable + 1e-12 or ev.p_passable > ee.p_passable + 1e-12:
                mono_viol += 1
            if idx < n_pos and idx not in first_blk and ec.blocked and ec.telemetry_observed:
                if tick_s <= pos_rows[idx]["t_utc"] + 10800.0:
                    first_blk[idx] = tick_s
        if tick_s <= t_eval1 + 1.0:
            update_ms.append((time.perf_counter() - t_u0) * 1000.0)
        tick_s += 300.0

    leads = [((pos_rows[i]["t_utc"] - first_blk[i]) / 60.0) if i in first_blk else None for i in range(n_pos)]

    base_b = _disk_bytes(base_files)
    ext_b = _disk_bytes(extra_files)
    return {
        "fire": fire,
        "mask": mask,
        "code": mask_to_code(mask),
        "name": mask_to_name(mask),
        "flags": flags,
        "layer_status": layer_status,
        "l1_stats": l1_stats,
        "n_fire_detections": int(len(fire_t)),
        "primary_civ": _score_binary_list(evals_cls["CIV"], true_blk),
        "classes": {vc.name: _score_binary_list(evals_cls[vc.name], true_blk)["observed_detection"] for vc in ORDERED_VCS},
        "secondary_all_fire_events": sec_all_hits,
        "neg_breakdown": {
            "prefire_fp": pre_fp_obs, "prefire_n": pre_n,
            "control_fp": ctrl_fp_obs, "control_n": ctrl_n,
        },
        "lead_time": _lead_stats(leads),
        "dominant_mechanisms_civ": dict(mech_counts),
        "diagnostics": {
            "m_ros_med": round(float(np.median(m_ros_vals)), 4) if m_ros_vals else 1.0,
            "m_ros_min": round(float(np.min(m_ros_vals)), 4) if m_ros_vals else 1.0,
            "m_ros_max": round(float(np.max(m_ros_vals)), 4) if m_ros_vals else 1.0,
            "vh_med_m": round(float(np.median(vh_vals)), 2) if vh_vals else 15.0,
            "digest_civ": _digest_evals(evals_cls["CIV"]),
        },
        "class_monotonicity_violations": mono_viol,
        "compute": {
            "ingest_preprocess_s": round(ingest_s, 4),
            "update_latency": _latency_summary(update_ms),
            "peak_rss_mb": round(_rss_mb(), 2),
            "tracemalloc_peak_mb": round(tm_peak / (1024.0 * 1024.0), 2),
            "disk_cache_total_mb": round((base_b + ext_b) / (1024.0 * 1024.0), 3),
            "disk_cache_base_mb": round(base_b / (1024.0 * 1024.0), 3),
            "disk_cache_delta_mb": round(ext_b / (1024.0 * 1024.0), 3),
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fire", choices=["camp_2018", "uiseong_2025", "lahaina_2023", "eaton_2025"])
    ap.add_argument("--mask", type=int, default=0)
    ap.add_argument("--out", type=str, required=True)
    ap.add_argument("--no-modis", action="store_true")
    ap.add_argument("--empty-baseline", action="store_true")
    args = ap.parse_args()

    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    if args.empty_baseline:
        res = {"empty_baseline": True, "peak_rss_mb": round(_rss_mb(), 2)}
        out_p.write_text(json.dumps(res, indent=2), encoding="utf-8")
        return

    if not args.fire or not (0 <= args.mask <= 15):
        raise SystemExit("Require --fire and --mask 0..15")
    if args.fire == "camp_2018":
        res = run_camp(args.mask)
    elif args.fire == "uiseong_2025":
        res = run_korea(args.mask, no_modis=args.no_modis)
    else:
        res = _run_event_csv_fire(args.fire, args.mask)
    out_p.write_text(json.dumps(res, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
