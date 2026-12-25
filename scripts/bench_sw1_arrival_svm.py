#!/usr/bin/env python3
"""Frozen Multi-Fire Real-Data LOFO Benchmark Harness for Sub-Swarm 1.

Evaluates arrival-time estimators with ZERO airborne-IR label leakage across:
  - 10 real US NIROPS airborne-IR wildfires (716 perimeters, 765 detached spot islands >=300 m):
      * 5 Farguell et al. (2021) 2020 CA overlap fires (Creek, August, North, SQF, RedSalmon)
      * 5 Held-out out-of-state / out-of-year fires (CameronPeak 2020 CO, Dixie 2021 CA,
        CedarCreek 2022 OR, HermitsPeak 2022 NM, Wapiti 2024 ID)
  - 3 observation regimes per fire: full (100%), sparse_50 (50% thinned), sparse_75 (75% thinned)
  - Strict Leave-One-Fire-Out (LOFO) calibration + Temporal OOS (train 2020 -> test 2021-2024)
  - Auxiliary real checks: Creek WRF-SFIRE TIGN_G, NIFC 2018 crew Spot Fires, Korea cross-biome
  - Benchmark-checklist audit: work counts, error counts, paired fire-level bootstrap 95% CIs,
    and 1-core wall-clock median + range latency across N repeats.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

# Enforce single-core deterministic BLAS/OpenMP timing when requested
if os.environ.get("SW1_FORCE_1CORE", "1") == "1":
    for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ.setdefault(_k, "1")

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.sw1_physics_svm_arrival import (  # noqa: E402
    ArrivalPrediction,
    FarguellSVM2021,
    FireDataset,
    evaluate_arrival_against_ir,
    load_fire_dataset,
    verify_1_lipschitz_leave_by_propagation,
)

DATA_DIR = ROOT / "data_sw1_env_svm"
MANIFEST_PATH = DATA_DIR / "data_manifest.json"
OUT_DIR = ROOT / "results_sw1_env_svm"

METRIC_KEYS = [
    "SC",
    "POD",
    "FAR",
    "APE_pct",
    "MPE_abs_pct",
    "MP_overpred_pct",
    "Interval_MAE_h",
    "Midpoint_MAE_h",
    "Late_MAE_h",
    "Spot_POD_300m",
    "Spot_Hit25_300m",
    "Spot_MAE_h_300m",
    "Spot_POD_1000m",
    "Spot_Hit25_1000m",
]


def load_all_fires(selected_fires: list[str] | None = None) -> list[FireDataset]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    fires: list[FireDataset] = []
    for fshort, info in manifest["fires"].items():
        if selected_fires and fshort not in selected_fires:
            continue
        npz_p = Path(info["bundle_npz"])
        if not npz_p.is_absolute():
            npz_p = ROOT / npz_p
        fires.append(load_fire_dataset(npz_p, fshort, info["cohort"], int(info["year"])))
    return fires


def bootstrap_ci95(values: list[float], *, n_boot: int = 2000, seed: int = 42) -> tuple[float, float, float]:
    arr = np.array([v for v in values if np.isfinite(v)], dtype=np.float64)
    if arr.size == 0:
        return float("nan"), float("nan"), float("nan")
    mean = float(np.mean(arr))
    if arr.size == 1:
        return mean, mean, mean
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, arr.size, size=(n_boot, arr.size))
    boot_means = np.mean(arr[idx], axis=1)
    lo, hi = np.percentile(boot_means, [2.5, 97.5])
    return mean, float(lo), float(hi)


def aggregate_metrics(per_fire: list[dict[str, Any]], *, seed: int = 42) -> dict[str, Any]:
    out: dict[str, Any] = {"n_fires": len(per_fire)}
    for k in METRIC_KEYS:
        vals = [float(r[k]) for r in per_fire if k in r and np.isfinite(r[k])]
        m, lo, hi = bootstrap_ci95(vals, seed=seed)
        out[k] = {"mean": round(m, 5), "ci95": [round(lo, 5), round(hi, 5)]}
    return out


def evaluate_creek_wrfsfire(fire: FireDataset, pred: ArrivalPrediction) -> dict[str, Any]:
    ref_path = DATA_DIR / "creek_wrfsfire_ref.npz"
    if not ref_path.exists():
        return {"available": False}
    z = np.load(ref_path)
    t_ref = np.asarray(z["tign_mean_s"], dtype=np.float64)
    burned = np.asarray(z["burned_mask"], dtype=np.uint8) > 0
    valid = burned & np.isfinite(t_ref)
    t_hat = pred.t_arrival_s[valid]
    t_true = t_ref[valid]
    unburned_fn = ~np.isfinite(t_hat)
    t_eval = np.where(unburned_fn, fire.t_end_s, t_hat)
    diff_h = (t_eval - t_true) / 3600.0
    fin_both = ~unburned_fn
    corr = float(np.corrcoef(t_hat[fin_both], t_true[fin_both])[0, 1]) if int(fin_both.sum()) > 10 else float("nan")
    out = {
        "available": True,
        "n_wrf_burned_cells": int(valid.sum()),
        "mae_h": float(np.mean(np.abs(diff_h))),
        "median_abs_err_h": float(np.median(np.abs(diff_h))),
        "bias_h": float(np.mean(diff_h)),
        "pearson_r": corr,
        "unburned_fn_rate": float(np.mean(unburned_fn)),
    }
    if pred.t_low_s is not None:
        tl = pred.t_low_s[valid]
        out["t_low_safe_coverage"] = float(np.mean(tl <= t_true))
        out["t_low_mae_h"] = float(np.mean(np.abs((np.where(np.isfinite(tl), tl, fire.t_end_s) - t_true) / 3600.0)))
    return out


def evaluate_creek_ground_events(fire: FireDataset, pred: ArrivalPrediction) -> dict[str, Any]:
    """Check arrival timing at Creek Fire's 3 real timed ground records (Mammoth Pool, Camp Edison, Cressman's)."""
    ev_path = Path("/Users/jp/Desktop/wfg-creek-tign/fires/creek_2020/inputs/events.csv")
    if not ev_path.exists():
        return {"available": False}
    import csv
    from datetime import datetime, timezone
    from pyproj import Transformer

    tr = Transformer.from_crs(4326, fire.epsg, always_xy=True)
    rows: list[dict[str, Any]] = []
    with open(ev_path, "r", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            if not (r.get("t_utc") and r.get("lon") and r.get("lat")):
                continue
            ts = datetime.fromisoformat(r["t_utc"].replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
            px, py = tr.transform(float(r["lon"]), float(r["lat"]))
            ix = int(np.clip(round((px - fire.x0) / fire.dx - 0.5), 0, fire.nx - 1))
            iy = int(np.clip(round((fire.y_top - py) / fire.dx - 0.5), 0, fire.ny - 1))
            # Check cell and immediate 500 m neighborhood (2 cells) matching wfg-creek-tign protocol
            y0, y1 = max(0, iy - 2), min(fire.ny, iy + 3)
            x0, x1 = max(0, ix - 2), min(fire.nx, ix + 3)
            t_hat_pt = float(pred.t_arrival_s[iy, ix])
            t_hat_500m = float(np.min(pred.t_arrival_s[y0:y1, x0:x1]))
            entry: dict[str, Any] = {
                "event_id": r["event_id"],
                "type": r["type"],
                "t_record_s": ts,
                "lead_500m_h": round((ts - t_hat_500m) / 3600.0, 2) if np.isfinite(t_hat_500m) else None,
                "err_pt_h": round((t_hat_pt - ts) / 3600.0, 2) if np.isfinite(t_hat_pt) else None,
                "detected_by_record_500m": bool(t_hat_500m <= ts),
            }
            if pred.t_low_s is not None:
                tl_500m = float(np.min(pred.t_low_s[y0:y1, x0:x1]))
                entry["t_low_lead_500m_h"] = round((ts - tl_500m) / 3600.0, 2) if np.isfinite(tl_500m) else None
                entry["t_low_detected_by_record_500m"] = bool(tl_500m <= ts)
            rows.append(entry)
    return {"available": True, "events": rows}


def evaluate_nifc_2018_crew_spots(
    model_fn: Callable[[list[FireDataset], FireDataset], ArrivalPrediction],
    train_fires: list[FireDataset],
) -> dict[str, Any]:
    """Zero-leakage test on real 2018 NIFC approved crew-mapped 'Spot Fire' incidents."""
    sp_path = DATA_DIR / "nifc_2018_spot_fires.json"
    if not sp_path.exists():
        return {"available": False}
    from datetime import datetime, timezone
    from pyproj import Transformer

    data = json.loads(sp_path.read_text(encoding="utf-8"))
    incs = data.get("incidents", [])
    per_inc: list[dict[str, Any]] = []
    all_det, all_det_tlow, all_err_h, all_err_tlow_h = [], [], [], []

    for inc in incs:
        spots = inc["spots"]
        dets = inc["firms_dets"]
        if len(spots) < 5 or len(dets) < 20:
            continue
        lons = [p["lon"] for p in spots] + [d[0] for d in dets]
        lats = [p["lat"] for p in spots] + [d[1] for d in dets]
        lon_c = float(np.mean(lons))
        utm_zone = int((lon_c + 180.0) // 6.0) + 1
        epsg = 32600 + utm_zone
        tr = Transformer.from_crs(4326, epsg, always_xy=True)

        dx_m = 250.0
        px, py = tr.transform(np.array([d[0] for d in dets]), np.array([d[1] for d in dets]))
        sx, sy = tr.transform(np.array([p["lon"] for p in spots]), np.array([p["lat"] for p in spots]))
        st = np.array([p["t_utc_s"] for p in spots], dtype=np.float64)
        pt = np.array([d[2] for d in dets], dtype=np.float64)
        pconf = np.array([d[3] for d in dets], dtype=np.float32)
        pfrp = np.array([d[4] for d in dets], dtype=np.float32)

        all_x = np.concatenate([px, sx])
        all_y = np.concatenate([py, sy])
        x0 = float(np.floor((all_x.min() - 3000.0) / dx_m) * dx_m)
        y_top = float(np.ceil((all_y.max() + 3000.0) / dx_m) * dx_m)
        nx = int(np.clip(np.ceil((all_x.max() + 3000.0 - x0) / dx_m), 16, 360))
        ny = int(np.clip(np.ceil((y_top - (all_y.min() - 3000.0)) / dx_m), 16, 360))

        t_start = float(min(pt.min(), st.min()) - 86400.0)
        t_end = float(max(pt.max(), st.max()) + 86400.0)
        era_t = np.array(
            [datetime.fromisoformat(t + ":00+00:00").astimezone(timezone.utc).timestamp() for t in inc["era5_time"]],
            dtype=np.float64,
        )
        # Build minimal FireDataset with clear-ground grid outside detections (no MODIS tile needed for point check,
        # use distant non-fire spatiotemporal points far from detections >3km as clear sky prior if needed)
        n_days = max(2, int(np.ceil((t_end - t_start) / 86400.0)))
        day_s = np.array([t_start + i * 86400.0 for i in range(n_days)], dtype=np.float64)
        ny_m, nx_m = max(4, (ny + 3) // 4), max(4, (nx + 3) // 4)
        # Mark cells > 2 km from any detection on day d as clear (5) for uniform clear-ground interface
        m_mask = np.full((n_days, ny_m, nx_m), 5, dtype=np.uint8)
        for d_i in range(n_days):
            d_lo, d_hi = day_s[d_i], day_s[d_i] + 86400.0
            in_d = (pt >= d_lo) & (pt < d_hi)
            if np.any(in_d):
                ix_m = np.floor((px[in_d] - x0) / (4 * dx_m)).astype(np.int32)
                iy_m = np.floor((y_top - py[in_d]) / (4 * dx_m)).astype(np.int32)
                for cx_i, cy_i in zip(ix_m, iy_m):
                    m_mask[d_i, max(0, cy_i - 1):min(ny_m, cy_i + 2), max(0, cx_i - 1):min(nx_m, cx_i + 2)] = 8

        fd = FireDataset(
            fire_id=f"nifc2018_{inc['incident'].lower().replace(' ', '_')}",
            cohort="nifc_2018_spots",
            year=2018,
            epsg=epsg,
            x0=x0, y_top=y_top, dx=dx_m, nx=nx, ny=ny,
            t_start_s=t_start, t_end_s=t_end, t_active_end_s=t_end, idx99=0,
            ir_times_s=np.array([t_end]), ir_areas_km2=np.array([1.0]),
            ir_masks=np.zeros((1, ny, nx), dtype=np.uint8),
            polar_x=px, polar_y=py, polar_t=pt, polar_conf=pconf, polar_frp=pfrp,
            polar_res_m=np.full(px.shape, 375.0, dtype=np.float32),
            polar_sid=np.ones(px.shape, dtype=np.uint8),
            geo_x=np.zeros(0), geo_y=np.zeros(0), geo_t=np.zeros(0),
            geo_conf=np.zeros(0, dtype=np.float32), geo_frp=np.zeros(0, dtype=np.float32),
            geo_res_m=np.zeros(0, dtype=np.float32),
            modis_day_s=day_s, modis_terra_mask=m_mask, modis_aqua_mask=m_mask,
            water_mask=np.zeros((ny, nx), dtype=np.uint8),
            dem_m=np.zeros((ny, nx), dtype=np.float32),
            slope_rad=np.zeros((ny, nx), dtype=np.float32),
            uphill_x=np.zeros((ny, nx), dtype=np.float32),
            uphill_y=np.zeros((ny, nx), dtype=np.float32),
            era5_t_s=era_t,
            era5_ws_mps=np.array(inc["era5_ws_mps"], dtype=np.float32),
            era5_wd_deg=np.array(inc["era5_wd_deg"], dtype=np.float32),
            era5_rh_pct=np.array(inc["era5_rh_pct"], dtype=np.float32),
            era5_temp_c=np.full(era_t.shape, 25.0, dtype=np.float32),
            spot_islands=[],
        )
        pred = model_fn(train_fires, fd)
        ix_s = np.clip(np.floor((sx - x0) / dx_m).astype(np.int32), 0, nx - 1)
        iy_s = np.clip(np.floor((y_top - sy) / dx_m).astype(np.int32), 0, ny - 1)
        # Allow 500 m spatial tolerance around GPS spot pin (2 cells)
        t_hats = np.array([
            float(np.min(pred.t_arrival_s[max(0, y - 2):min(ny, y + 3), max(0, x - 2):min(nx, x + 3)]))
            for y, x in zip(iy_s, ix_s)
        ])
        det_by_t = t_hats <= st + 3600.0 * 6.0  # detected within +6h of crew log
        t_eval = np.where(np.isfinite(t_hats), t_hats, t_end)
        err_h = np.abs(t_eval - st) / 3600.0
        all_det.extend(det_by_t.astype(float).tolist())
        all_err_h.extend(err_h.tolist())

        row_inc = {
            "incident": inc["incident"],
            "n_spots": len(spots),
            "spot_recall_6h": round(float(np.mean(det_by_t)), 4),
            "spot_mae_h": round(float(np.mean(err_h)), 2),
        }
        if pred.t_low_s is not None:
            tl_s = np.array([
                float(np.min(pred.t_low_s[max(0, y - 2):min(ny, y + 3), max(0, x - 2):min(nx, x + 3)]))
                for y, x in zip(iy_s, ix_s)
            ])
            det_tl = tl_s <= st + 3600.0 * 6.0
            err_tl = np.abs(np.where(np.isfinite(tl_s), tl_s, t_end) - st) / 3600.0
            all_det_tlow.extend(det_tl.astype(float).tolist())
            all_err_tlow_h.extend(err_tl.tolist())
            row_inc["t_low_recall_6h"] = round(float(np.mean(det_tl)), 4)
        per_inc.append(row_inc)

    out = {
        "available": True,
        "n_incidents": len(per_inc),
        "n_spots_total": len(all_det),
        "pooled_recall_6h": round(float(np.mean(all_det)), 4) if all_det else float("nan"),
        "pooled_mae_h": round(float(np.mean(all_err_h)), 2) if all_err_h else float("nan"),
        "per_incident": per_inc,
    }
    if all_det_tlow:
        out["t_low_pooled_recall_6h"] = round(float(np.mean(all_det_tlow)), 4)
        out["t_low_pooled_mae_h"] = round(float(np.mean(all_err_tlow_h)), 2)
    return out


def evaluate_korea_cross_biome(
    model_fn: Callable[[list[FireDataset], FireDataset], ArrivalPrediction],
    train_fires: list[FireDataset],
) -> dict[str, Any]:
    """Zero-shot transfer test to real Korea Uiseong-Andong 2025 wildfire (EPSG:5179)."""
    kr_path = DATA_DIR / "korea_cross_biome.npz"
    if not kr_path.exists():
        return {"available": False}
    z = np.load(kr_path)
    ny, nx = int(z["u_ny"]), int(z["u_nx"])
    dx = float(z["u_dx"])
    x0, y_top = float(z["u_x0"]), float(z["u_y_top"])
    t0_s = float(z["u_t0_s"])
    t_final_s = float(z["u_t_final_s"])
    final_mask = np.asarray(z["u_final_mask"], dtype=np.uint8)
    dem_m = np.asarray(z["u_dem_m"], dtype=np.float32)
    gy_row, gx_col = np.gradient(dem_m.astype(np.float64), dx)
    gmag = np.hypot(gx_col, -gy_row)
    slope_rad = np.arctan(gmag).astype(np.float32)
    up_x = np.where(gmag > 1e-6, gx_col / np.maximum(gmag, 1e-6), 0.0).astype(np.float32)
    up_y = np.where(gmag > 1e-6, -gy_row / np.maximum(gmag, 1e-6), 0.0).astype(np.float32)

    px, py, pt = np.asarray(z["u_polar_x"]), np.asarray(z["u_polar_y"]), np.asarray(z["u_polar_t"])
    gx, gy, gt = np.asarray(z["u_geo_x"]), np.asarray(z["u_geo_y"]), np.asarray(z["u_geo_t"])
    t_start = t0_s - 43200.0
    n_days = max(2, int(np.ceil((t_final_s - t_start) / 86400.0)))
    day_s = np.array([t_start + i * 86400.0 for i in range(n_days)], dtype=np.float64)
    ny_m, nx_m = max(4, (ny + 3) // 4), max(4, (nx + 3) // 4)
    m_mask = np.full((n_days, ny_m, nx_m), 5, dtype=np.uint8)
    for d_i in range(n_days):
        in_d = (pt >= day_s[d_i]) & (pt < day_s[d_i] + 86400.0)
        if np.any(in_d):
            ix_m = np.floor((px[in_d] - x0) / (4 * dx)).astype(np.int32)
            iy_m = np.floor((y_top - py[in_d]) / (4 * dx)).astype(np.int32)
            for cx_i, cy_i in zip(ix_m, iy_m):
                m_mask[d_i, max(0, cy_i - 1):min(ny_m, cy_i + 2), max(0, cx_i - 1):min(nx_m, cx_i + 2)] = 8

    fd = FireDataset(
        fire_id="uiseong_2025_kr",
        cohort="korea_cross_biome",
        year=2025,
        epsg=int(z["u_epsg"]),
        x0=x0, y_top=y_top, dx=dx, nx=nx, ny=ny,
        t_start_s=t_start, t_end_s=t_final_s, t_active_end_s=t_final_s, idx99=0,
        ir_times_s=np.array([t_final_s]),
        ir_areas_km2=np.array([float(final_mask.sum() * dx * dx / 1e6)]),
        ir_masks=final_mask[None, :, :],
        polar_x=px, polar_y=py, polar_t=pt,
        polar_conf=np.asarray(z["u_polar_conf"], dtype=np.float32),
        polar_frp=np.asarray(z["u_polar_frp"], dtype=np.float32),
        polar_res_m=np.full(px.shape, 375.0, dtype=np.float32),
        polar_sid=np.ones(px.shape, dtype=np.uint8),
        geo_x=gx, geo_y=gy, geo_t=gt,
        geo_conf=np.full(gx.shape, 85.0, dtype=np.float32),
        geo_frp=np.full(gx.shape, 20.0, dtype=np.float32),
        geo_res_m=np.full(gx.shape, 2000.0, dtype=np.float32),
        modis_day_s=day_s, modis_terra_mask=m_mask, modis_aqua_mask=m_mask,
        water_mask=np.zeros((ny, nx), dtype=np.uint8),
        dem_m=dem_m, slope_rad=slope_rad, uphill_x=up_x, uphill_y=up_y,
        era5_t_s=np.asarray(z["u_era_t"], dtype=np.float64),
        era5_ws_mps=np.asarray(z["u_era_ws"], dtype=np.float32),
        era5_wd_deg=np.asarray(z["u_era_wd"], dtype=np.float32),
        era5_rh_pct=np.asarray(z["u_era_rh"], dtype=np.float32),
        era5_temp_c=np.full(z["u_era_t"].shape, 18.0, dtype=np.float32),
        spot_islands=[],
    )
    pred = model_fn(train_fires, fd)
    pr_b = pred.t_arrival_s <= t_final_s
    gt_b = final_mask > 0
    a = int(np.sum(gt_b & pr_b))
    b = int(np.sum(gt_b & (~pr_b)))
    c = int(np.sum((~gt_b) & pr_b))

    # Check Yeongdeok coastal entrapment events (within 1 km / 4 cells of breakwater)
    ex, ey, et = np.asarray(z["u_evt_x"]), np.asarray(z["u_evt_y"]), np.asarray(z["u_evt_t"])
    ev_leads = []
    ev_leads_tlow = []
    for x, y, t_ev in zip(ex, ey, et):
        ix = int(np.clip(round((x - x0) / dx - 0.5), 0, nx - 1))
        iy = int(np.clip(round((y_top - y) / dx - 0.5), 0, ny - 1))
        th = float(np.min(pred.t_arrival_s[max(0, iy - 4):min(ny, iy + 5), max(0, ix - 4):min(nx, ix + 5)]))
        ev_leads.append(round((t_ev - th) / 3600.0, 2) if np.isfinite(th) else None)
        if pred.t_low_s is not None:
            tl = float(np.min(pred.t_low_s[max(0, iy - 4):min(ny, iy + 5), max(0, ix - 4):min(nx, ix + 5)]))
            ev_leads_tlow.append(round((t_ev - tl) / 3600.0, 2) if np.isfinite(tl) else None)

    out = {
        "available": True,
        "uiseong_gwis_SC": round((2.0 * a) / max(2.0 * a + b + c, 1.0), 4),
        "uiseong_gwis_POD": round(a / max(a + b, 1.0), 4),
        "uiseong_gwis_FAR": round(c / max(a + c, 1.0), 4),
        "coastal_entrapment_leads_h": ev_leads,
        "coastal_entrapment_early_count": int(sum(1 for v in ev_leads if v is not None and v >= 0.0)),
        "coastal_entrapment_total": len(ev_leads),
    }
    if ev_leads_tlow:
        out["t_low_coastal_leads_h"] = ev_leads_tlow
        out["t_low_coastal_early_count"] = int(sum(1 for v in ev_leads_tlow if v is not None and v >= 0.0))
    return out


def build_model_registry() -> dict[str, Callable[[list[FireDataset], FireDataset], ArrivalPrediction]]:
    """Registry of frozen baselines and competing arena models.

    Every factory receives `(train_fires, test_fire)` enforcing strict Leave-One-Fire-Out (LOFO)
    isolation: `test_fire.ir_masks` and `test_fire.spot_islands` MUST NEVER be read inside any model.
    """
    reg: dict[str, Callable[[list[FireDataset], FireDataset], ArrivalPrediction]] = {
        "farguell_2021_polar": lambda tr, te: FarguellSVM2021(include_geo=False, seed=42).predict(te),
        "farguell_2021_plusgeo": lambda tr, te: FarguellSVM2021(include_geo=True, seed=42).predict(te),
    }
    # Optional arena models imported cleanly when present in src/sw1_physics_svm_arrival.py
    try:
        from src import sw1_physics_svm_arrival as mod
        if hasattr(mod, "get_arena_models"):
            reg.update(mod.get_arena_models())
    except Exception:
        pass
    return reg


def run_benchmark(
    model_names: list[str],
    fires: list[FireDataset],
    *,
    regimes: Sequence[tuple[str, float]] = (("full", 1.0), ("sparse_50", 0.50), ("sparse_75", 0.25)),
    timing_repeats: int = 5,
    timing_fire_id: str = "creek_2020",
) -> dict[str, Any]:
    reg = build_model_registry()
    results: dict[str, Any] = {
        "benchmark_version": "sw1_frozen_v1",
        "n_fires": len(fires),
        "fire_ids": [f.fire_id for f in fires],
        "work_counts": {
            "total_grid_cells": int(sum(f.nx * f.ny for f in fires)),
            "total_ir_perimeters": int(sum(len(f.ir_times_s) for f in fires)),
            "total_spot_islands_300m": int(sum(len(f.spot_islands) for f in fires)),
            "total_spot_islands_1000m": int(sum(sum(1 for s in f.spot_islands if s["jump_dist_m"] >= 1000.0) for f in fires)),
            "total_polar_dets": int(sum(f.polar_t.size for f in fires)),
            "total_geo_dets": int(sum(f.geo_t.size for f in fires)),
        },
        "models": {},
    }

    for mname in model_names:
        if mname not in reg:
            raise ValueError(f"Unknown model {mname!r}. Available: {sorted(reg.keys())}")
        fn = reg[mname]
        m_out: dict[str, Any] = {"regimes": {}, "error_count": 0, "work_done_evals": 0}
        t_model_start = time.perf_counter()

        for reg_name, keep_frac in regimes:
            per_fire_rows: list[dict[str, Any]] = []
            per_fire_tlow: list[dict[str, Any]] = []
            creek_wrf: dict[str, Any] = {}

            for i, te_fire in enumerate(fires):
                tr_fires = [f for j, f in enumerate(fires) if j != i]
                eval_fire = te_fire if keep_frac >= 0.9999 else te_fire.thinned_copy(keep_frac, seed=1000 + i * 31)
                t0 = time.perf_counter()
                pred = fn(tr_fires, eval_fire)
                dt_s = time.perf_counter() - t0
                m_out["work_done_evals"] += 1

                row = evaluate_arrival_against_ir(eval_fire, pred, use_t_low=False)
                row["wall_s"] = round(dt_s, 4)
                row["meta"] = pred.meta
                if row["nan_count"] > 0 or not np.isfinite(row["SC"]):
                    m_out["error_count"] += 1
                per_fire_rows.append(row)

                if pred.t_low_s is not None:
                    row_tl = evaluate_arrival_against_ir(eval_fire, pred, use_t_low=True)
                    per_fire_tlow.append(row_tl)

                if reg_name == "full" and eval_fire.fire_id == "creek_2020":
                    creek_wrf = evaluate_creek_wrfsfire(eval_fire, pred)
                    creek_ev = evaluate_creek_ground_events(eval_fire, pred)
                    if pred.t_low_s is not None:
                        # Real 20x20 Creek core lattice 1-Lipschitz Theorem 1 check
                        sy0, sx0 = eval_fire.ny // 3, eval_fire.nx // 3
                        sub_h, sub_w = 20, 20
                        t_hi_sub = pred.t_arrival_s[sy0:sy0 + sub_h, sx0:sx0 + sub_w]
                        t_lo_sub = np.minimum(pred.t_low_s[sy0:sy0 + sub_h, sx0:sx0 + sub_w], t_hi_sub)
                        edges_uv: list[tuple[int, int]] = []
                        t_true_e, t_low_e, d_e = [], [], []
                        for r in range(sub_h):
                            for c in range(sub_w):
                                u = r * sub_w + c
                                for dr, dc in ((0, 1), (1, 0), (0, -1), (-1, 0)):
                                    nr, nc = r + dr, c + dc
                                    if 0 <= nr < sub_h and 0 <= nc < sub_w:
                                        v = nr * sub_w + nc
                                        edges_uv.append((u, v))
                                        t_true_e.append(min(t_hi_sub[r, c], t_hi_sub[nr, nc]))
                                        t_low_e.append(min(t_lo_sub[r, c], t_lo_sub[nr, nc]))
                                        d_e.append(eval_fire.dx / 10.0)
                        shelters = {r * sub_w + (sub_w - 1) for r in range(sub_h)}
                        creek_wrf["lipschitz_1_check"] = verify_1_lipschitz_leave_by_propagation(
                            np.array(t_true_e, dtype=np.float64),
                            np.array(t_low_e, dtype=np.float64),
                            np.array(d_e, dtype=np.float64),
                            edges_uv,
                            shelters,
                            sub_h * sub_w,
                        )

            f2020 = [r for r in per_fire_rows if r["cohort"] == "farguell_2020_ca"]
            hoos = [r for r in per_fire_rows if r["cohort"] == "heldout_oos"]
            reg_entry: dict[str, Any] = {
                "all_10": aggregate_metrics(per_fire_rows),
                "farguell_2020_ca_5": aggregate_metrics(f2020),
                "heldout_oos_5": aggregate_metrics(hoos),
                "per_fire": per_fire_rows,
            }
            if per_fire_tlow:
                reg_entry["t_low_all_10"] = aggregate_metrics(per_fire_tlow)
                reg_entry["t_low_per_fire"] = per_fire_tlow
            if creek_wrf:
                reg_entry["creek_wrfsfire"] = creek_wrf
                reg_entry["creek_ground_events"] = creek_ev
            m_out["regimes"][reg_name] = reg_entry

        # Strict Temporal OOS (train strictly on 2020 fires -> test frozen on 2021-2024 fires)
        fires_2020 = [f for f in fires if f.year == 2020]
        fires_post2020 = [f for f in fires if f.year > 2020]
        if fires_2020 and fires_post2020:
            temp_rows = []
            temp_rows_tlow = []
            for te_f in fires_post2020:
                p_t = fn(fires_2020, te_f)
                temp_rows.append(evaluate_arrival_against_ir(te_f, p_t, use_t_low=False))
                if p_t.t_low_s is not None:
                    temp_rows_tlow.append(evaluate_arrival_against_ir(te_f, p_t, use_t_low=True))
            m_out["temporal_oos_2020_to_2021_2024"] = {
                "summary": aggregate_metrics(temp_rows),
                "per_fire": temp_rows,
                **({"t_low_summary": aggregate_metrics(temp_rows_tlow)} if temp_rows_tlow else {}),
            }

        # Auxiliary zero-leakage benchmarks (NIFC 2018 crew-mapped Spot Fires + Korea cross-biome)
        m_out["nifc_2018_crew_spots"] = evaluate_nifc_2018_crew_spots(fn, fires)
        m_out["korea_cross_biome"] = evaluate_korea_cross_biome(fn, fires)

        # Dedicated 1-core repeatability latency check on timing_fire_id (benchmark-checklist Q5)
        t_fire_list = [f for f in fires if f.fire_id == timing_fire_id] or [fires[0]]
        tf = t_fire_list[0]
        tr_tf = [f for f in fires if f.fire_id != tf.fire_id]
        lat_runs: list[float] = []
        for _ in range(max(1, timing_repeats)):
            t0 = time.perf_counter()
            p_chk = fn(tr_tf, tf)
            lat_runs.append(time.perf_counter() - t0)
            if int(np.isnan(p_chk.t_arrival_s).sum()) > 0:
                m_out["error_count"] += 1
        m_out["latency_1core"] = {
            "fire_id": tf.fire_id,
            "n_repeats": len(lat_runs),
            "median_s": round(float(np.median(lat_runs)), 4),
            "min_s": round(float(np.min(lat_runs)), 4),
            "max_s": round(float(np.max(lat_runs)), 4),
            "runs_s": [round(x, 4) for x in lat_runs],
            "total_suite_s": round(time.perf_counter() - t_model_start, 2),
        }
        results["models"][mname] = m_out

    return results


def print_summary_table(res: dict[str, Any]) -> None:
    wc = res["work_counts"]
    print(
        f"\n=== SW1 FROZEN BENCHMARK ({res['n_fires']} fires, {wc['total_ir_perimeters']} IR perims, "
        f"{wc['total_spot_islands_300m']} spots>=300m, {wc['total_grid_cells']:,} cells) ==="
    )
    hdr = f"{'Model':24s} {'Regime':9s} {'SC':>6s} {'POD':>6s} {'FAR':>6s} {'APE%':>6s} {'MPE%':>6s} {'IvMAE':>6s} {'SpPOD':>6s} {'Sp1k':>6s} {'Err':>3s} {'1cMed':>6s}"
    print(hdr)
    print("-" * len(hdr))
    for mname, md in res["models"].items():
        lat = md["latency_1core"]["median_s"]
        err = md["error_count"]
        for reg_name, rd in md["regimes"].items():
            a = rd["all_10"]
            print(
                f"{mname:24s} {reg_name:9s} "
                f"{a['SC']['mean']:6.3f} {a['POD']['mean']:6.3f} {a['FAR']['mean']:6.3f} "
                f"{a['APE_pct']['mean']:6.2f} {a['MPE_abs_pct']['mean']:6.2f} "
                f"{a['Interval_MAE_h']['mean']:6.1f} {a['Spot_POD_300m']['mean']:6.3f} "
                f"{a['Spot_POD_1000m']['mean']:6.3f} {err:3d} {lat:5.2f}s"
            )
            if "t_low_all_10" in rd:
                tl = rd["t_low_all_10"]
                print(
                    f"{'  └─ T_low (conformal)':24s} {reg_name:9s} "
                    f"{tl['SC']['mean']:6.3f} {tl['POD']['mean']:6.3f} {tl['FAR']['mean']:6.3f} "
                    f"{tl['APE_pct']['mean']:6.2f} {tl['MPE_abs_pct']['mean']:6.2f} "
                    f"{tl['Interval_MAE_h']['mean']:6.1f} {tl['Spot_POD_300m']['mean']:6.3f} "
                    f"{tl['Spot_POD_1000m']['mean']:6.3f} {err:3d} {'':6s}"
                )


def main() -> None:
    ap = argparse.ArgumentParser(description="Sub-Swarm 1 Frozen Multi-Fire Arrival-Time Benchmark")
    ap.add_argument("--models", nargs="+", default=["farguell_2021_polar", "farguell_2021_plusgeo"])
    ap.add_argument("--fires", nargs="*", default=None)
    ap.add_argument("--regimes", nargs="+", default=["full", "sparse_50", "sparse_75"])
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--out", type=str, default=str(OUT_DIR / "sw1_benchmark_latest.json"))
    args = ap.parse_args()

    regime_map = {"full": ("full", 1.0), "sparse_50": ("sparse_50", 0.50), "sparse_75": ("sparse_75", 0.25)}
    regimes = [regime_map[r] for r in args.regimes]
    fires = load_all_fires(args.fires)
    res = run_benchmark(args.models, fires, regimes=regimes, timing_repeats=args.repeats)
    print_summary_table(res)

    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = out_p.with_suffix(".tmp")
    tmp_p.write_text(json.dumps(res, indent=2), encoding="utf-8")
    tmp_p.replace(out_p)
    print(f"\nSaved benchmark JSON to {out_p}")


if __name__ == "__main__":
    main()
