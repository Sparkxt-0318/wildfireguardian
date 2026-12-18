#!/usr/bin/env python3
"""Strictly causal satellite-layer loaders, L1* anomaly detector, and PASS-4 v3 fusion helpers.

Frozen equations match `results_sat_ablation/PROTOCOL_SAT_ABLATION.md`.
Zero modifications to `src/pass4.py`, `src/pass4_v3.py`, `src/pass4_memory_v2.py`,
`src/korean_fuel_physics.py`, `data_cache/`, or `results/`.
"""
from __future__ import annotations

import csv
import dataclasses
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer
from scipy.ndimage import label as nd_label, uniform_filter

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.korean_fuel_physics import (  # noqa: E402
    HEAT_CONTENT_CENTRAL_KJ_KG,
    KOREAN_FUEL_STANDS,
    ROTHERMEL_MX_DEFAULT,
    rothermel_moisture_spread_multiplier,
    van_wagner_active_crown_ros_ms,
    van_wagner_cfb,
    van_wagner_crown_initiation_kw_m,
)
from src.pass4_v3 import (  # noqa: E402
    BACK_SPREAD_RATIO,
    DEBRIS_P_PASSABLE_RANGE,
    FLAMING_RESIDENCE_S,
    FLANK_SPREAD_RATIO,
    MIN_HEAD_SPREAD_MPS,
    WIND_SPREAD_RULE_FRAC,
    HazardMechanism,
    PASS4Evaluation,
    PASS4V3Config,
    PassabilityStatus,
    UpstreamFront,
    VehicleClass,
    evaluate_pass4_v3_point,
    wind_from_deg_to_downwind_unit,
)
from src.satellite_uncertainty import GEO_R_PIX_M  # noqa: E402

CACHE_ROOT = ROOT / "results_sat_ablation" / "sat_cache"
RLF_ROOT = Path("/Users/jp/Desktop/wfg-road-lost-first")
SWMAX_ROOT = Path("/Users/jp/Desktop/wfg-software-max")
UTC = timezone.utc
PST = timezone(timedelta(hours=-8))
HST = timezone(timedelta(hours=-10))
KST = timezone(timedelta(hours=9))

KEEP_STD = frozenset({10, 11, 12, 13, 14, 30, 31, 32, 33, 34})
KEEP_LOW = frozenset({15, 35})

LAYER_NAMES = ("L1", "L2", "L3", "L4")
LAYER_LABELS = ("L1*", "L2*", "L3", "L4*")  # Explicit * where real open-access proxy is used

# Locked default production satellite stack from 2^4 ablation (Pareto knee: M03_0011 [L1*+L2*])
DEFAULT_PRODUCTION_SAT_MASK = 0b0011
DEFAULT_PRODUCTION_SAT_LAYERS = ("L1", "L2")
OPTIONAL_OUTAGE_FALLBACK_LAYER = "L3"  # Optional blackout-only confirmation; dropped from normal scoring
DEFERRED_SAT_LAYERS = ("L4",)          # Deferred pending native SMAP/ECOSTRESS keys


def mask_to_flags(mask: int) -> dict[str, bool]:
    return {
        "L1": bool(mask & 1),
        "L2": bool(mask & 2),
        "L3": bool(mask & 4),
        "L4": bool(mask & 8),
    }


def mask_to_name(mask: int) -> str:
    if mask == 0:
        return "Baseline []"
    active = [LAYER_NAMES[i] for i in range(4) if (mask & (1 << i))]
    return "[" + "+".join(active) + "]"


def mask_to_code(mask: int) -> str:
    return f"M{mask:02d}_{mask:04b}"


# ---------------------------------------------------------------------------
# Generic WGS84 Regular-Grid Sampler
# ---------------------------------------------------------------------------

class Grid2D:
    """Fast bilinear/nearest/patch sampler over a regular EPSG:4326 raster."""

    def __init__(self, arr: np.ndarray, bounds: np.ndarray | list[float]) -> None:
        self.arr = np.asarray(arr, dtype=np.float32)
        self.xmin, self.ymin, self.xmax, self.ymax = [float(x) for x in bounds]
        self.h, self.w = self.arr.shape
        self.dx = (self.xmax - self.xmin) / max(1, self.w)
        self.dy = (self.ymax - self.ymin) / max(1, self.h)

    def _rc(self, lon: float, lat: float) -> tuple[int, int] | None:
        c = int(math.floor((lon - self.xmin) / self.dx))
        r = int(math.floor((self.ymax - lat) / self.dy))
        if 0 <= r < self.h and 0 <= c < self.w:
            return r, c
        return None

    def sample_nearest(self, lon: float, lat: float) -> float:
        rc = self._rc(lon, lat)
        if rc is None:
            return float("nan")
        v = float(self.arr[rc[0], rc[1]])
        return v

    def patch_values(self, lon: float, lat: float, radius_m: float) -> np.ndarray:
        rc = self._rc(lon, lat)
        if rc is None:
            return np.zeros((0,), dtype=np.float32)
        r0_c, c0_c = rc
        m_per_deg_lat = 111320.0
        m_per_deg_lon = 111320.0 * max(0.2, math.cos(math.radians(lat)))
        pr = max(1, int(round(radius_m / (self.dy * m_per_deg_lat))))
        pc = max(1, int(round(radius_m / (self.dx * m_per_deg_lon))))
        ra, rb = max(0, r0_c - pr), min(self.h, r0_c + pr + 1)
        ca, cb = max(0, c0_c - pc), min(self.w, c0_c + pc + 1)
        sub = self.arr[ra:rb, ca:cb]
        return sub[np.isfinite(sub)]


class CopDEM30:
    """Copernicus DEM GLO-30 WGS84 elevation & central-difference slope reader (Lahaina)."""

    def __init__(self, path: Path) -> None:
        with np.load(path) as d:
            self.grid = Grid2D(d["z"], d["bounds"])

    def elev_m(self, lon: float, lat: float) -> float | None:
        v = self.grid.sample_nearest(lon, lat)
        return v if math.isfinite(v) else None

    def elev_and_slope_pct(self, lon: float, lat: float) -> tuple[float | None, float]:
        rc = self.grid._rc(lon, lat)
        if rc is None:
            return None, 0.0
        r, c = rc
        h0 = float(self.grid.arr[r, c])
        if not math.isfinite(h0):
            return None, 0.0
        if 0 < r < self.grid.h - 1 and 0 < c < self.grid.w - 1:
            dx_m = 2.0 * self.grid.dx * 111320.0 * math.cos(math.radians(lat))
            dy_m = 2.0 * self.grid.dy * 111320.0
            hp_x, hm_x = float(self.grid.arr[r, c + 1]), float(self.grid.arr[r, c - 1])
            hp_y, hm_y = float(self.grid.arr[r - 1, c]), float(self.grid.arr[r + 1, c])
            if all(math.isfinite(v) for v in (hp_x, hm_x, hp_y, hm_y)):
                dz_dx = (hp_x - hm_x) / max(1.0, dx_m)
                dz_dy = (hp_y - hm_y) / max(1.0, dy_m)
                return h0, float(min(120.0, 100.0 * math.hypot(dz_dx, dz_dy)))
        return h0, 0.0


# ---------------------------------------------------------------------------
# L1*: Frozen Causal Contextual + Temporal MIR-TIR Active-Fire Detector
# ---------------------------------------------------------------------------

def detect_l1_mir_tir_anomalies(
    npz_path: Path,
    tz_offset_hours: float,
    inner_bbox: list[float] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]:
    """Run frozen strictly causal contextual + temporal MIR-TIR anomaly detector.

    Returns `(lon, lat, t_end_utc_s, stats)` for all triggered fire pixels.
    Only scans in `[t - 3600 s, t - 600 s]` are consulted for the temporal baseline.
    """
    with np.load(npz_path) as d:
        t_end = np.asarray(d["t_end_utc_s"], dtype=np.float64)
        t_mir = np.asarray(d["t_mir_k"], dtype=np.float32)
        t_tir = np.asarray(d["t_tir_k"], dtype=np.float32)
        lon_g = np.asarray(d["lon"], dtype=np.float32)
        lat_g = np.asarray(d["lat"], dtype=np.float32)

    n_t, ny, nx = t_mir.shape
    dt_arr = t_mir - t_tir
    # Inner region mask (excludes 8-pixel spatial-context border)
    if inner_bbox is not None:
        w, s, e, n = inner_bbox
        in_roi = (lon_g >= w) & (lon_g <= e) & (lat_g >= s) & (lat_g <= n)
    else:
        in_roi = np.ones((ny, nx), dtype=bool)
    in_roi[:2, :] = False
    in_roi[-2:, :] = False
    in_roi[:, :2] = False
    in_roi[:, -2:] = False

    flagged_hist = np.zeros((n_t, ny, nx), dtype=bool)
    out_lon: list[float] = []
    out_lat: list[float] = []
    out_t: list[float] = []
    n_abs = 0
    n_ctx = 0
    n_cloudy_px = 0

    for ti in range(n_t):
        t_cur = float(t_end[ti])
        local_hr = ((t_cur / 3600.0) + tz_offset_hours) % 24.0
        is_day = 6.5 <= local_hr <= 18.5

        mir = t_mir[ti]
        tir = t_tir[ti]
        dti = dt_arr[ti]
        valid = np.isfinite(mir) & np.isfinite(tir) & (tir >= 260.0)
        n_cloudy_px += int(np.sum(in_roi & np.isfinite(tir) & (tir < 260.0)))

        abs_thr_m = 355.0 if is_day else 320.0
        abs_thr_dt = 15.0 if is_day else 10.0
        ctx_thr_m = 305.0 if is_day else 295.0

        # Candidate pre-filter (vectorized, fast)
        cand = in_roi & valid & (mir >= ctx_thr_m)
        if not np.any(cand):
            continue

        # Background mask for spatial annulus (exclude hot & cloudy pixels)
        bg_ok = valid & (mir <= 325.0) & (dti <= 18.0)

        # Causal temporal index range [t - 3600, t - 600]
        hist_idx = np.flatnonzero((t_end >= t_cur - 3600.0) & (t_end <= t_cur - 600.0))

        rs, cs = np.nonzero(cand)
        for r, c in zip(rs, cs):
            mv = float(mir[r, c])
            dv = float(dti[r, c])
            # (a) Absolute strong fire
            if mv >= abs_thr_m and dv >= abs_thr_dt:
                flagged_hist[ti, r, c] = True
                out_lon.append(float(lon_g[r, c]))
                out_lat.append(float(lat_g[r, c]))
                out_t.append(t_cur)
                n_abs += 1
                continue
            # (b) Spatial contextual annulus (Chebyshev radius 2..6)
            ra, rb = max(0, r - 6), min(ny, r + 7)
            ca, cb = max(0, c - 6), min(nx, c + 7)
            rr = np.arange(ra, rb)[:, None] - r
            cc = np.arange(ca, cb)[None, :] - c
            cheb = np.maximum(np.abs(rr), np.abs(cc))
            ann = (cheb >= 2) & (cheb <= 6) & bg_ok[ra:rb, ca:cb]
            if int(np.sum(ann)) < 12:
                continue
            bg_dt = dti[ra:rb, ca:cb][ann]
            bg_m = mir[ra:rb, ca:cb][ann]
            med_s = float(np.median(bg_dt))
            sig_s = max(1.0, 1.4826 * float(np.median(np.abs(bg_dt - med_s))))
            med_m = float(np.median(bg_m))
            sig_m = max(1.0, 1.4826 * float(np.median(np.abs(bg_m - med_m))))
            if (dv - med_s) < max(6.0, 3.5 * sig_s):
                continue
            if (mv - med_m) < max(5.0, 3.0 * sig_m):
                continue
            # Causal temporal baseline gate (if >= 3 prior clear unflagged scans)
            if hist_idx.size >= 3:
                hd = dt_arr[hist_idx, r, c]
                ht = t_tir[hist_idx, r, c]
                hf = flagged_hist[hist_idx, r, c]
                hok = np.isfinite(hd) & np.isfinite(ht) & (ht >= 260.0) & (~hf)
                if int(np.sum(hok)) >= 3:
                    hv = hd[hok]
                    med_t = float(np.median(hv))
                    sig_t = max(0.8, 1.4826 * float(np.median(np.abs(hv - med_t))))
                    if (dv - med_t) < max(3.5, 3.0 * sig_t):
                        continue
            flagged_hist[ti, r, c] = True
            out_lon.append(float(lon_g[r, c]))
            out_lat.append(float(lat_g[r, c]))
            out_t.append(t_cur)
            n_ctx += 1

    # Collapse 4-connected identical (T_mir, T_tir) nearest-neighbor oversampled blocks (from
    # off-nadir foreshortened GOES-R ABI pixels resampled to a regular 2 km EPSG:4326 grid)
    # back to their single native pixel centroid, preventing artificial radius inflation.
    dedup_lon: list[float] = []
    dedup_lat: list[float] = []
    dedup_t: list[float] = []
    n_raw = len(out_t)
    for ti in range(n_t):
        fm = flagged_hist[ti]
        if not np.any(fm):
            continue
        t_cur = float(t_end[ti])
        mir = t_mir[ti]
        tir = t_tir[ti]
        # Quantize to 0.01 K (finer than 16-bit CMI LSB ~0.04 K) and group 4-connected equal pairs
        rs, cs = np.nonzero(fm)
        visited = np.zeros((ny, nx), dtype=bool)
        for r0, c0 in zip(rs.tolist(), cs.tolist()):
            if visited[r0, c0]:
                continue
            key = (int(round(float(mir[r0, c0]) * 100.0)), int(round(float(tir[r0, c0]) * 100.0)))
            stack = [(r0, c0)]
            visited[r0, c0] = True
            s_lon = 0.0
            s_lat = 0.0
            cnt = 0
            while stack:
                rr, cc = stack.pop()
                s_lon += float(lon_g[rr, cc])
                s_lat += float(lat_g[rr, cc])
                cnt += 1
                for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    nr, nc = rr + dr, cc + dc
                    if 0 <= nr < ny and 0 <= nc < nx and fm[nr, nc] and not visited[nr, nc]:
                        if (int(round(float(mir[nr, nc]) * 100.0)), int(round(float(tir[nr, nc]) * 100.0))) == key:
                            visited[nr, nc] = True
                            stack.append((nr, nc))
            dedup_lon.append(s_lon / cnt)
            dedup_lat.append(s_lat / cnt)
            dedup_t.append(t_cur)

    stats = {
        "n_scans": int(n_t),
        "patch_shape": [int(n_t), int(ny), int(nx)],
        "n_detections_raw": n_raw,
        "n_detections": len(dedup_t),
        "n_abs": n_abs,
        "n_ctx": n_ctx,
        "n_cloudy_roi_px": n_cloudy_px,
        "first_det_utc": datetime.fromtimestamp(min(dedup_t), tz=UTC).isoformat() if dedup_t else None,
        "last_det_utc": datetime.fromtimestamp(max(dedup_t), tz=UTC).isoformat() if dedup_t else None,
    }
    return np.array(dedup_lon, dtype=np.float64), np.array(dedup_lat, dtype=np.float64), np.array(dedup_t, dtype=np.float64), stats


# ---------------------------------------------------------------------------
# L2*: Moisture / VWC (MODIS MOD09A1 NDII + ERA5-Land Hourly SM & T/RH)
# ---------------------------------------------------------------------------

def simard_emc_fraction(temp_c: float, rh_pct: float) -> float:
    """Simard (1968) equilibrium moisture content of dead fine fuel (dry-basis fraction)."""
    tf = temp_c * 9.0 / 5.0 + 32.0
    h = min(100.0, max(0.0, float(rh_pct)))
    if h < 10.0:
        emc = 0.03229 + 0.281073 * h - 0.000578 * h * tf
    elif h < 50.0:
        emc = 2.22749 + 0.160107 * h - 0.014784 * tf
    else:
        emc = 21.0606 + 0.005565 * (h ** 2) - 0.00035 * h * tf - 0.483199 * h
    return float(min(0.30, max(0.02, emc / 100.0)))


class L2MoistureLayer:
    def __init__(self, fdir: Path) -> None:
        self.files = [fdir / "l2_modis_ndii.npz", fdir / "l2_era5_hourly.npz"]
        self.ndii: Grid2D | None = None
        if self.files[0].exists():
            with np.load(self.files[0]) as d:
                self.ndii = Grid2D(d["ndii"], d["bounds"])
        with np.load(self.files[1]) as d:
            self.t_utc = np.asarray(d["t_utc_s"], dtype=np.float64)
            self.lons = np.asarray(d["lons"], dtype=np.float64)
            self.lats = np.asarray(d["lats"], dtype=np.float64)
            self.t2m = np.asarray(d["temperature_2m"], dtype=np.float32)
            self.rh = np.asarray(d["relative_humidity_2m"], dtype=np.float32)
            self.sm = np.asarray(d["soil_moisture_0_to_7cm"], dtype=np.float32)
        self.med_sm = float(np.nanmedian(self.sm)) if np.any(np.isfinite(self.sm)) else 0.15
        self.med_t2m = float(np.nanmedian(self.t2m)) if np.any(np.isfinite(self.t2m)) else 20.0
        self.med_rh = float(np.nanmedian(self.rh)) if np.any(np.isfinite(self.rh)) else 25.0
        self.med_ndii = float(np.nanmedian(self.ndii.arr)) if (self.ndii is not None and np.any(np.isfinite(self.ndii.arr))) else 0.15

    def query(self, lon: float, lat: float, t_utc_s: float, m_x: float = ROTHERMEL_MX_DEFAULT) -> tuple[float, float, float, str]:
        """Strictly causal `(fmc_eff, m_ros, fmc_foliar_pct, burn_condition)`."""
        ti = int(np.searchsorted(self.t_utc, t_utc_s, side="right")) - 1
        ti = max(0, min(len(self.t_utc) - 1, ti))
        ix = int(np.argmin(np.abs(self.lons - lon)))
        iy = int(np.argmin(np.abs(self.lats - lat)))
        tc = float(self.t2m[iy, ix, ti])
        rh = float(self.rh[iy, ix, ti])
        sm = float(self.sm[iy, ix, ti])
        if not math.isfinite(tc):
            tc = self.med_t2m
        if not math.isfinite(rh):
            rh = self.med_rh
        if not math.isfinite(sm):
            sm = self.med_sm
        fmc_emc = simard_emc_fraction(tc, rh)
        sm_fmc = float(min(0.28, max(0.03, 0.03 + 0.35 * sm)))
        fmc_eff = 0.6 * fmc_emc + 0.4 * sm_fmc
        m_ros = float(min(2.0, max(0.25, rothermel_moisture_spread_multiplier(fmc_eff, m_x=m_x, fmc_ref=0.10))))
        nd = self.ndii.sample_nearest(lon, lat) if self.ndii is not None else self.med_ndii
        if not math.isfinite(nd):
            nd = self.med_ndii
        fmc_foliar_pct = float(min(140.0, max(65.0, 60.0 + 180.0 * min(0.50, max(0.0, nd)))))
        if fmc_eff < 0.08:
            bcond = "extreme"
        elif fmc_eff < 0.14:
            bcond = "moderate"
        else:
            bcond = "low"
        return fmc_eff, m_ros, fmc_foliar_pct, bcond


# ---------------------------------------------------------------------------
# L3: ESA Sentinel-1 C-band SAR (10 m / 30 m RTC)
# ---------------------------------------------------------------------------

def _speckle_filter_nan(arr: np.ndarray, size: int = 3) -> np.ndarray:
    valid = np.isfinite(arr).astype(np.float32)
    filled = np.where(np.isfinite(arr), arr, 0.0).astype(np.float32)
    num = uniform_filter(filled, size=size, mode="nearest")
    den = uniform_filter(valid, size=size, mode="nearest")
    return np.where(den > 0.25, num / np.maximum(den, 1e-6), np.nan).astype(np.float32)


class L3Sentinel1Layer:
    def __init__(self, fdir: Path, mid_datetime_utc: str | None = None) -> None:
        p = fdir / "l3_sentinel1_rtc.npz"
        self.files = [p]
        with np.load(p) as d:
            bounds = np.asarray(d["bounds"], dtype=np.float64)
            vv_raw = np.asarray(d["vv_pre"], dtype=np.float32)
            vh_raw = np.asarray(d["vh_pre"], dtype=np.float32)
            # Apply 3x3 boxcar speckle filter only on fine-res (<50 m) grids; >=50 m COG overviews are already multi-looked
            mid_lat = 0.5 * (float(bounds[1]) + float(bounds[3]))
            px_m = (float(bounds[2]) - float(bounds[0])) * 111320.0 * math.cos(math.radians(mid_lat)) / max(1, vv_raw.shape[1])
            need_boxcar = px_m < 50.0
            vv_pre = _speckle_filter_nan(vv_raw, size=3) if need_boxcar else vv_raw
            vh_pre = _speckle_filter_nan(vh_raw, size=3) if need_boxcar else vh_raw
            self.vh_pre_db = Grid2D(np.where(vh_pre > 0, 10.0 * np.log10(np.maximum(vh_pre, 1e-6)), np.nan), bounds)
            self.vv_pre_db = Grid2D(np.where(vv_pre > 0, 10.0 * np.log10(np.maximum(vv_pre, 1e-6)), np.nan), bounds)
            self.rvi_pre = Grid2D(np.where((vv_pre + vh_pre) > 0, 4.0 * vh_pre / np.maximum(vv_pre + vh_pre, 1e-6), np.nan), bounds)
            self.has_mid = ("vv_mid" in d) and ("vh_mid" in d) and (mid_datetime_utc is not None)
            self.mid_t_utc_s: float | None = None
            self.burn_mask: Grid2D | None = None
            if self.has_mid and mid_datetime_utc is not None:
                self.mid_t_utc_s = datetime.fromisoformat(mid_datetime_utc.replace("Z", "+00:00")).timestamp()
                vv_m_raw = np.asarray(d["vv_mid"], dtype=np.float32)
                vh_m_raw = np.asarray(d["vh_mid"], dtype=np.float32)
                vv_mid = _speckle_filter_nan(vv_m_raw, size=3) if need_boxcar else vv_m_raw
                vh_mid = _speckle_filter_nan(vh_m_raw, size=3) if need_boxcar else vh_m_raw
                dvh = np.where((vh_mid > 0) & (vh_pre > 0), 10.0 * np.log10(np.maximum(vh_mid, 1e-6)) - self.vh_pre_db.arr, np.nan)
                dvv = np.where((vv_mid > 0) & (vv_pre > 0), 10.0 * np.log10(np.maximum(vv_mid, 1e-6)) - self.vv_pre_db.arr, np.nan)
                valid = np.isfinite(dvh) & np.isfinite(dvv)
                chg = np.where(valid, ((dvh <= -2.5) | (np.abs(dvv) >= 3.0)).astype(np.float32), np.nan)
                self.burn_mask = Grid2D(chg, bounds)
                # Keep filtered mid arrays for honest RAM footprint
                self._vv_mid = vv_mid
                self._vh_mid = vh_mid
        self._pt_cache: dict[tuple[float, float], tuple[bool, float, float]] = {}

    def _precompute_pt(self, lon: float, lat: float) -> tuple[bool, float, float]:
        key = (round(lon, 6), round(lat, 6))
        v = self._pt_cache.get(key)
        if v is not None:
            return v
        vhp = self.vh_pre_db.patch_values(lon, lat, 100.0)
        rvip = self.rvi_pre.patch_values(lon, lat, 100.0)
        if vhp.size > 0 and rvip.size > 0:
            vh_m = float(np.mean(vhp))
            rvi_m = float(np.mean(rvip))
            is_nonfuel = (vh_m < -22.0) and (rvi_m < 0.20)
        else:
            is_nonfuel = False
        burn_frac = 0.0
        if self.burn_mask is not None:
            bp = self.burn_mask.patch_values(lon, lat, 100.0)
            if bp.size > 0:
                burn_frac = float(np.mean(bp))
        # Also return mean RVI for diagnostics
        out = (is_nonfuel, burn_frac, float(np.mean(rvip)) if rvip.size > 0 else 0.5)
        self._pt_cache[key] = out
        return out

    def query(self, lon: float, lat: float, t_utc_s: float) -> tuple[bool, bool, float]:
        """Strictly causal `(is_nonfuel, sar_burn_confirmed, burn_frac)`."""
        is_nonfuel, burn_frac, _rvi = self._precompute_pt(lon, lat)
        sar_burn = False
        if self.has_mid and self.mid_t_utc_s is not None and t_utc_s >= self.mid_t_utc_s:
            sar_burn = burn_frac >= 0.20
        return is_nonfuel, sar_burn, burn_frac


# ---------------------------------------------------------------------------
# L4*: 30 m Canopy Structure (VH, CBH, CBD) + Landsat Thermal Water Stress (TVDI)
# ---------------------------------------------------------------------------

class L4CanopyThermalLayer:
    def __init__(self, fire_name: str, fdir: Path) -> None:
        self.fire_name = fire_name
        self.files: list[Path] = []
        self.tvdi: Grid2D | None = None
        self.hls_ndvi: Grid2D | None = None
        self.ch_m: Grid2D | None = None
        self.cbh_m: Grid2D | None = None
        self.cbd_kg_m3: Grid2D | None = None
        self.wc: Grid2D | None = None

        p_ls = fdir / "l4_landsat_tvdi.npz"
        if p_ls.exists():
            self.files.append(p_ls)
            with np.load(p_ls) as d:
                self.tvdi = Grid2D(d["tvdi"], d["bounds"])
                self._lst_k = np.asarray(d["lst_k"], dtype=np.float32)

        p_hls = fdir / "l4_hls_ndvi.npz"
        if p_hls.exists():
            self.files.append(p_hls)
            with np.load(p_hls) as d:
                self.hls_ndvi = Grid2D(d["ndvi"], d["bounds"])

        p_wc = fdir / "l4_worldcover.npz"
        if p_wc.exists():
            self.files.append(p_wc)
            with np.load(p_wc) as d:
                self.wc = Grid2D(d["lc"], d["bounds"])

        p_lf = fdir / "l4_landfire.npz"
        if p_lf.exists():
            self.files.append(p_lf)
            with np.load(p_lf, allow_pickle=True) as d:
                b = np.asarray(d["bounds"], dtype=np.float64)
                names = [str(x).upper() for x in d["band_names"]]
                for idx, nm in enumerate(names, 1):
                    arr = np.asarray(d[f"b{idx}"], dtype=np.float32)
                    arr[arr <= -1000.0] = np.nan
                    if "CBH" in nm:
                        # LANDFIRE CBH is meters * 10 (0..100 -> 0..10 m)
                        self.cbh_m = Grid2D(np.clip(arr * 0.1, 0.0, 20.0), b)
                    elif "CBD" in nm:
                        # LANDFIRE CBD is kg/m^3 * 100 (0..45 -> 0..0.45 kg/m^3)
                        self.cbd_kg_m3 = Grid2D(np.clip(arr * 0.01, 0.0, 0.8), b)
                    elif "_CH" in nm or nm.endswith("CH"):
                        # Auto-detect LANDFIRE CH units: LF2016+ is meters (p95 ~ 20-35) vs decimeters (p95 ~ 200-350)
                        fin = arr[np.isfinite(arr) & (arr > 0)]
                        scale = 0.1 if (fin.size > 0 and float(np.percentile(fin, 95)) > 65.0) else 1.0
                        self.ch_m = Grid2D(np.clip(arr * scale, 0.0, 60.0), b)

        p_meta = fdir / "l4_meta_chm.npz"
        if p_meta.exists():
            self.files.append(p_meta)
            with np.load(p_meta) as d:
                # Primary GEDI-calibrated CHM for Uiseong 2025 & Lahaina 2023
                self.ch_m = Grid2D(d["chm_m"], d["bounds"])

        self._pt_cache: dict[tuple[float, float], tuple[float, float, float, float, bool, float, float]] = {}

    def query_static(self, lon: float, lat: float) -> tuple[float, float, float, float, bool, float, float]:
        """Return `(vh_eff_m, cbh_m, cbd_kg_m3, tvdi, can_crown, w_s, m_x)` over 150 m buffer."""
        key = (round(lon, 6), round(lat, 6))
        cached = self._pt_cache.get(key)
        if cached is not None:
            return cached

        vh_vals = self.ch_m.patch_values(lon, lat, 150.0) if self.ch_m is not None else np.zeros((0,))
        vh_eff = float(min(35.0, max(1.5, float(np.percentile(vh_vals, 75))))) if vh_vals.size > 0 else 15.0

        tv_vals = self.tvdi.patch_values(lon, lat, 150.0) if self.tvdi is not None else np.zeros((0,))
        tvdi = float(np.median(tv_vals)) if tv_vals.size > 0 else 0.50

        nd_vals = self.hls_ndvi.patch_values(lon, lat, 150.0) if self.hls_ndvi is not None else np.zeros((0,))
        ndvi = float(np.median(nd_vals)) if nd_vals.size > 0 else 0.35

        if self.fire_name == "uiseong_2025":
            # WorldCover 2021 + late-March HLS NDVI separates evergreen pine from leafless oak
            wc_vals = self.wc.patch_values(lon, lat, 150.0) if self.wc is not None else np.zeros((0,))
            tree_frac = float(np.mean(wc_vals == 10)) if wc_vals.size > 0 else 0.5
            if vh_eff < 3.0 or tree_frac < 0.15:
                can_crown = False
                cbh, cbd, w_s, m_x = 0.0, 0.0, 0.35, 0.25
            elif ndvi >= 0.42:
                st = KOREAN_FUEL_STANDS["PINUS_DENSIFLORA"]
                can_crown = True
                cbh = float(max(1.5, 0.35 * vh_eff))
                cbd = float(min(0.43, max(0.05, 0.209 * (vh_eff / 14.0))))
                w_s, m_x = st.w_s("central"), st.moisture_of_extinction
            else:
                st = KOREAN_FUEL_STANDS["QUERCUS_BROADLEAF"]
                can_crown = False
                cbh, cbd = st.cbh("central"), 0.0
                w_s, m_x = st.w_s("central"), st.moisture_of_extinction
        else:
            cbh_v = self.cbh_m.patch_values(lon, lat, 150.0) if self.cbh_m is not None else np.zeros((0,))
            cbd_v = self.cbd_kg_m3.patch_values(lon, lat, 150.0) if self.cbd_kg_m3 is not None else np.zeros((0,))
            cbh_pos = cbh_v[cbh_v > 0.0]
            cbd_pos = cbd_v[cbd_v > 0.0]
            if cbd_v.size > 0 and float(np.mean(cbd_v > 0.01)) >= 0.25 and vh_eff >= 3.0:
                can_crown = True
                cbh = float(np.median(cbh_pos)) if cbh_pos.size > 0 else max(1.5, 0.30 * vh_eff)
                cbd = float(np.percentile(cbd_pos, 75)) if cbd_pos.size > 0 else 0.12
                w_s, m_x = 0.862, 0.30
            elif vh_eff >= 5.0 and self.cbh_m is None:
                can_crown = True
                cbh = max(1.5, 0.30 * vh_eff)
                cbd = float(min(0.35, max(0.05, 0.12 * (vh_eff / 12.0))))
                w_s, m_x = 0.80, 0.30
            else:
                can_crown = False
                cbh, cbd = 0.0, 0.0
                w_s = 0.50 if vh_eff >= 2.0 else 0.25
                m_x = 0.20 if vh_eff < 2.0 else 0.25

        out = (vh_eff, cbh, cbd, tvdi, can_crown, w_s, m_x)
        self._pt_cache[key] = out
        return out


# ---------------------------------------------------------------------------
# Scaled Upstream Propagation (exact m_ros=1 match to src/pass4_v3.py)
# ---------------------------------------------------------------------------

def propagate_fire_front_scaled(
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    t_eval_s: float,
    *,
    fire_radius_m: np.ndarray | None = None,
    fire_elev_m: np.ndarray | None = None,
    wind_mps: float = 0.0,
    wind_from_deg: float = 270.0,
    m_ros: float = 1.0,
    flaming_residence_s: float = FLAMING_RESIDENCE_S,
) -> UpstreamFront:
    """Decoupled wind_ellipse upstream front scaled by Rothermel moisture multiplier `m_ros`."""
    t_eval = float(t_eval_s)
    ft_arr = np.asarray(fire_t_s, dtype=float)
    if ft_arr.size == 0:
        return UpstreamFront.empty(t_eval, mode="wind_ellipse")
    causal = ft_arr <= t_eval
    if not np.any(causal):
        return UpstreamFront.empty(t_eval, mode="wind_ellipse")
    f_xy = np.asarray(fire_xy, dtype=float)[causal]
    f_t = ft_arr[causal]
    n = len(f_t)
    f_rad = np.full(n, 375.0, dtype=float) if fire_radius_m is None else np.maximum(0.0, np.asarray(fire_radius_m, dtype=float)[causal])
    f_elev = None if fire_elev_m is None else np.asarray(fire_elev_m, dtype=float)[causal]
    ages_s = np.maximum(0.0, t_eval - f_t)
    dt = np.minimum(ages_s, max(0.0, float(flaming_residence_s)))

    ux, uy = wind_from_deg_to_downwind_unit(wind_from_deg)
    v_head = max(MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC * max(0.0, float(wind_mps))) * max(0.25, float(m_ros))
    v_flank = FLANK_SPREAD_RATIO * v_head
    v_back = BACK_SPREAD_RATIO * v_head

    shift = 0.5 * (v_head - v_back) * dt
    centers = np.empty_like(f_xy)
    centers[:, 0] = f_xy[:, 0] + shift * ux
    centers[:, 1] = f_xy[:, 1] + shift * uy
    a_raw = f_rad + 0.5 * (v_head + v_back) * dt
    b_raw = f_rad + v_flank * dt
    axis = np.empty((n, 2), dtype=float)
    swap = b_raw > a_raw
    a = np.where(swap, b_raw, a_raw)
    b = np.where(swap, a_raw, b_raw)
    axis[:, 0] = np.where(swap, -uy, ux)
    axis[:, 1] = np.where(swap, ux, uy)
    return UpstreamFront(
        mode="wind_ellipse",
        t_eval_s=t_eval,
        centers_xy=centers,
        semi_major_m=a,
        semi_minor_m=b,
        axis_unit_xy=axis,
        raw_fire_xy=f_xy,
        raw_fire_t_s=f_t,
        raw_fire_radius_m=f_rad,
        raw_fire_elev_m=f_elev,
    )


def build_local_pass4_config(
    lon: float,
    lat: float,
    t_utc_s: float,
    wind_mps: float,
    l2: L2MoistureLayer | None,
    l3: L3Sentinel1Layer | None,
    l4: L4CanopyThermalLayer | None,
) -> tuple[PASS4V3Config, float, bool]:
    """Compute `(PASS4V3Config, m_ros, sar_burn_confirmed)` for a single road point & time."""
    vh_m = 15.0
    i_b = 12000.0
    is_crown = True
    bcond = "extreme"
    deb_margin = 30.0
    m_ros = 1.0
    fmc_foliar = 100.0
    m_x = ROTHERMEL_MX_DEFAULT

    l4_info = l4.query_static(lon, lat) if l4 is not None else None
    if l4_info is not None:
        m_x = l4_info[6]

    if l2 is not None:
        _fmc_eff, m_ros, fmc_foliar, bcond = l2.query(lon, lat, t_utc_s, m_x=m_x)
        i_b = 12000.0 * m_ros

    if l4_info is not None:
        vh_eff, cbh, cbd, tvdi, can_crown, w_s, _ = l4_info
        vh_m = vh_eff
        deb_margin = float(min(60.0, max(10.0, 2.0 * vh_eff)))
        fmc_foliar_eff = float(min(130.0, max(60.0, fmc_foliar * (1.15 - 0.35 * tvdi))))
        r_eff = max(MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC * max(0.0, float(wind_mps))) * m_ros
        i_s = HEAT_CONTENT_CENTRAL_KJ_KG * w_s * r_eff
        if can_crown and cbd > 0.0 and cbh > 0.0:
            i_0 = van_wagner_crown_initiation_kw_m(cbh, fmc_foliar_eff)
            r_init = i_0 / max(1.0, HEAT_CONTENT_CENTRAL_KJ_KG * w_s)
            r_act = van_wagner_active_crown_ros_ms(cbd)
            cfb = van_wagner_cfb(r_eff, r_init, r_act)
            w_c = cbd * max(0.0, vh_eff - cbh)
        else:
            cfb = 0.0
            w_c = 0.0
        i_b = float(min(50000.0, max(500.0, i_s + cfb * HEAT_CONTENT_CENTRAL_KJ_KG * w_c * r_eff)))
        is_crown = cfb >= 0.10

    sar_burn = False
    if l3 is not None:
        is_nonfuel, sar_burn, _bf = l3.query(lon, lat, t_utc_s)
        if is_nonfuel:
            vh_m = min(vh_m, 2.0)
            is_crown = False

    cfg = PASS4V3Config(
        vh_default_m=vh_m,
        byram_intensity_kw_m=i_b,
        is_crown_fire=is_crown,
        burn_condition=bcond,
        debris_impact_margin_m=deb_margin,
        use_slope_wind=True,
        use_smoke=True,
        use_burnout=True,
        use_vehicle_classes=True,
    )
    return cfg, m_ros, sar_burn


def apply_sar_burn_confirmation(ev: PASS4Evaluation, sar_burn: bool, vc: VehicleClass) -> PASS4Evaluation:
    """Apply causal Sentinel-1 SAR burn/damage confirmation preserving CIV <= VAN <= ENG."""
    if not sar_burn:
        return ev
    cap = float(DEBRIS_P_PASSABLE_RANGE[vc][0])  # 0.15 CIV, 0.55 VAN, 0.75 ENG
    if (not ev.telemetry_observed) or ev.p_passable > cap:
        new_p = cap if (not ev.telemetry_observed) else min(ev.p_passable, cap)
        new_blk = bool(ev.blocked and ev.telemetry_observed) or (new_p < 0.50) or (vc == VehicleClass.CIV)
        return dataclasses.replace(
            ev,
            blocked=new_blk,
            status=PassabilityStatus.POST_FRONT_DEBRIS,
            dominant_mechanism=HazardMechanism.DEBRIS_POST,
            p_passable=new_p,
            p_blocked=1.0 - new_p,
            telemetry_observed=True,
            speed_factor=0.0 if new_blk else min(ev.speed_factor, 0.50 if vc == VehicleClass.VAN else 0.75),
        )
    return ev


def _dedup_latest_per_pixel(
    xy: np.ndarray,
    t_s: np.ndarray,
    rad: np.ndarray,
    elev: np.ndarray | None,
    grid_m: float = 100.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
    """Collapse repeated scans of the same burning pixel to its latest causal observation."""
    n = len(t_s)
    if n <= 1:
        return xy, t_s, rad, elev
    inv = 1.0 / max(1.0, float(grid_m))
    qx = np.rint(xy[:, 0] * inv).astype(np.int64)
    qy = np.rint(xy[:, 1] * inv).astype(np.int64)
    # Keep latest timestamp per quantized pixel; break ties by largest radius
    best_idx: dict[tuple[int, int], int] = {}
    for i in range(n):
        key = (int(qx[i]), int(qy[i]))
        prev = best_idx.get(key)
        if prev is None or t_s[i] > t_s[prev] or (t_s[i] == t_s[prev] and rad[i] > rad[prev]):
            best_idx[key] = i
    keep = np.fromiter(best_idx.values(), dtype=np.intp, count=len(best_idx))
    keep.sort()
    return xy[keep], t_s[keep], rad[keep], None if elev is None else elev[keep]


def causal_slice_fast(
    xy: np.ndarray,
    t_s: np.ndarray,
    rad: np.ndarray,
    elev: np.ndarray | None,
    t_eval_s: float,
    max_age_s: float = 14400.0,
    *,
    dedup_pixels: bool = False,
    dedup_grid_m: float = 100.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
    causal = t_s <= t_eval_s
    if not np.any(causal):
        z2 = np.zeros((0, 2), dtype=float)
        z1 = np.zeros((0,), dtype=float)
        return z2, z1, z1.copy(), None if elev is None else z1.copy()
    recent = causal & ((t_eval_s - t_s) <= max_age_s)
    if np.any(recent):
        m = recent
    else:
        idx = int(np.argmax(np.where(causal, t_s, -np.inf)))
        m = np.zeros(len(t_s), dtype=bool)
        m[idx] = True
    s_xy, s_t, s_rad = xy[m], t_s[m], rad[m]
    s_el = None if elev is None else elev[m]
    if dedup_pixels:
        return _dedup_latest_per_pixel(s_xy, s_t, s_rad, s_el, grid_m=dedup_grid_m)
    return s_xy, s_t, s_rad, s_el


def causal_slice_dedup(
    xy: np.ndarray,
    t_s: np.ndarray,
    rad: np.ndarray,
    elev: np.ndarray | None,
    t_eval_s: float,
    max_age_s: float = 14400.0,
    dedup_grid_m: float = 100.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
    """Production causal slice with L1* temporal pixel deduplication enabled by default."""
    return causal_slice_fast(
        xy,
        t_s,
        rad,
        elev,
        t_eval_s,
        max_age_s=max_age_s,
        dedup_pixels=True,
        dedup_grid_m=dedup_grid_m,
    )


def load_fire_wind_era5(fire_name: str):
    """Hourly 10-m wind lookup from cached ERA5-Land grid (for Lahaina / Eaton)."""
    p = CACHE_ROOT / fire_name / "l2_era5_hourly.npz"
    with np.load(p) as d:
        t_utc = np.asarray(d["t_utc_s"], dtype=np.float64)
        lons = np.asarray(d["lons"], dtype=np.float64)
        lats = np.asarray(d["lats"], dtype=np.float64)
        ws = np.asarray(d["wind_speed_10m"], dtype=np.float32)
        wd = np.asarray(d["wind_direction_10m"], dtype=np.float32)

    def _at(t_s: float, lon: float, lat: float) -> tuple[float, float]:
        ti = int(np.searchsorted(t_utc, t_s, side="right")) - 1
        ti = max(0, min(len(t_utc) - 1, ti))
        ix = int(np.argmin(np.abs(lons - lon)))
        iy = int(np.argmin(np.abs(lats - lat)))
        s = float(ws[iy, ix, ti])
        deg = float(wd[iy, ix, ti])
        return (s if math.isfinite(s) else 5.0), (deg if math.isfinite(deg) else 270.0)

    return _at
