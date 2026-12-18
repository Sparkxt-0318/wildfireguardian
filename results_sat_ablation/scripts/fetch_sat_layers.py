#!/usr/bin/env python3
"""Fetch and cache strictly causal, cropped real satellite rasters for L2*, L3, L4* (+ Lahaina DEM).

Uses Microsoft Planetary Computer's official server-side TiTiler Data API
(`/api/data/v1/item/crop/...`, zero auth required) for all MPC collections — avoiding
slow multi-MB direct COG tile reads while returning exact EPSG:4326-warped native-DN
(or float32 RTC) rasters. Meta/WRI GEDI-calibrated CHM is fetched via tiled COG overview
on AWS S3; ERA5-Land hourly via Open-Meteo archive API; LANDFIRE via USGS LFPS v2.
"""
from __future__ import annotations

import io
import json
import math
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
import requests
from rasterio.errors import WindowError
from rasterio.warp import Resampling as WarpResampling, reproject, transform_bounds
from rasterio.windows import from_bounds
from shapely.geometry import Point, box, shape

ROOT = Path(__file__).resolve().parents[2]
CACHE_ROOT = ROOT / "results_sat_ablation" / "sat_cache"
MPC_SEARCH = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
MPC_CROP = "https://planetarycomputer.microsoft.com/api/data/v1/item/crop"
OPEN_METEO = "https://archive-api.open-meteo.com/v1/archive"

FIRES: dict[str, dict[str, Any]] = {
    "camp_2018": {
        "bbox": [-121.74, 39.65, -121.38, 39.88],
        "center": (-121.62, 39.76),
        "t0_utc": "2018-11-08T14:15:00Z",
        "era5_dates": ("2018-11-07", "2018-11-10"),
        "era5_grid": (3, 3),
        "modis_dt": "2018-10-15T00:00:00Z/2018-11-07T23:59:59Z",
        "hls_dt": "2018-09-15T00:00:00Z/2018-11-07T23:59:59Z",
        "landsat_dt": "2018-08-15T00:00:00Z/2018-11-07T23:59:59Z",
        "s1_dt": "2018-10-20T00:00:00Z/2018-11-10T23:59:59Z",
        "s1_pre_date": "2018-10-28",
        "s1_mid_date": "2018-11-09",
        "s1_rel_orbit": 115,
        "s1_shape": (640, 800),     # ~40 m x 40 m (4x multi-looked 10 m RTC)
        "opt_shape": (420, 520),    # ~60 m (lwir11 native 100 m; 150 m patch median)
        "meta_quadkeys": [],        # Excluded: GEDI/Maxar 2018-2020 post-dates Camp Fire Nov 2018
        "use_worldcover": False,    # Excluded: 2020/2021 post-dates Camp Fire Nov 2018
        "need_copdem": False,
    },
    "uiseong_2025": {
        "bbox": [128.50, 36.26, 129.48, 36.66],
        "center": (128.75, 36.38),
        "t0_utc": "2025-03-22T02:24:00Z",
        "era5_dates": ("2025-03-24", "2025-03-26"),
        "era5_grid": (5, 3),
        "modis_dt": "2025-02-25T00:00:00Z/2025-03-21T23:59:59Z",
        "hls_dt": "2025-02-15T00:00:00Z/2025-03-21T23:59:59Z",
        "landsat_dt": "2025-02-01T00:00:00Z/2025-03-21T23:59:59Z",
        "s1_dt": "2025-02-25T00:00:00Z/2025-03-21T23:59:59Z",
        "s1_pre_date": "2025-03-09",
        "s1_mid_date": None,        # 0 mid-fire S1 passes Mar 22-28 (verified MPC + CDSE)
        "s1_rel_orbit": 54,
        "s1_shape": (500, 1024),    # ~85 m (83x40 km domain, pre-fire mask)
        "opt_shape": (400, 820),    # ~100 m (matches native 100 m TIRS)
        "meta_quadkeys": ["132112111", "132113000"],
        "use_worldcover": True,
        "need_copdem": False,
    },
    "lahaina_2023": {
        "bbox": [-156.73, 20.80, -156.59, 20.95],
        "center": (-156.675, 20.878),
        "t0_utc": "2023-08-08T16:34:00Z",
        "era5_dates": ("2023-08-08", "2023-08-10"),
        "era5_grid": (3, 3),
        "modis_dt": "2023-07-10T00:00:00Z/2023-08-07T23:59:59Z",
        "hls_dt": "2023-07-10T00:00:00Z/2023-08-08T22:00:00Z",
        "landsat_dt": "2023-05-15T00:00:00Z/2023-08-07T23:59:59Z",
        "s1_dt": "2023-07-25T00:00:00Z/2023-08-08T23:59:59Z",
        "s1_pre_date": "2023-08-06",
        "s1_mid_date": None,        # 2023-08-09 asc 22 swath missed West Maui
        "s1_rel_orbit": 160,
        "s1_shape": (550, 480),     # ~30 m (3x3 multi-looked 10 m RTC)
        "opt_shape": (380, 330),    # ~45 m
        "meta_quadkeys": ["022300003"],
        "use_worldcover": True,
        "need_copdem": True,
    },
    "eaton_2025": {
        "bbox": [-118.20, 34.13, -118.00, 34.26],
        "center": (-118.105, 34.192),
        "t0_utc": "2025-01-08T02:11:00Z",
        "era5_dates": ("2025-01-07", "2025-01-10"),
        "era5_grid": (3, 3),
        "modis_dt": "2024-12-10T00:00:00Z/2025-01-07T23:59:59Z",
        "hls_dt": "2024-11-15T00:00:00Z/2025-01-07T23:59:59Z",
        "landsat_dt": "2024-10-15T00:00:00Z/2025-01-07T23:59:59Z",
        "s1_dt": "2024-12-20T00:00:00Z/2025-01-09T12:00:00Z",
        "s1_pre_date": "2024-12-28",
        "s1_mid_date": "2025-01-09",
        "s1_rel_orbit": 64,
        "s1_shape": (480, 620),     # ~30 m (3x3 multi-looked 10 m RTC)
        "opt_shape": (320, 420),    # ~45 m
        "meta_quadkeys": [],
        "use_worldcover": False,
        "need_copdem": False,
    },
}

SESS = requests.Session()
SESS.headers.update({"User-Agent": "WildfireGuardian-Research/1.0"})


def mpc_search(collection: str, bbox: list[float], dt: str | None = None, limit: int = 30) -> list[dict]:
    payload: dict[str, Any] = {"collections": [collection], "bbox": bbox, "limit": limit}
    if dt:
        payload["datetime"] = dt
    r = SESS.post(MPC_SEARCH, json=payload, timeout=30)
    r.raise_for_status()
    return r.json().get("features", [])


def read_mpc_crop(
    collection: str,
    item_id: str,
    assets: list[str],
    bbox: list[float],
    height: int,
    width: int,
    resampling: str = "average",
    return_mask: bool = True,
) -> tuple[list[np.ndarray], np.ndarray | None]:
    """Fetch server-side cropped/warped EPSG:4326 GeoTIFF from MPC TiTiler Data API."""
    w, s, e, n = bbox
    url = f"{MPC_CROP}/{w},{s},{e},{n}.tif"
    params: list[tuple[str, str]] = [
        ("collection", collection),
        ("item", item_id),
        ("dst_crs", "epsg:4326"),
        ("coord_crs", "epsg:4326"),
        ("width", str(width)),
        ("height", str(height)),
        ("resampling", resampling),
        ("return_mask", "true" if return_mask else "false"),
    ]
    for a in assets:
        params.append(("assets", a))
    last_err = None
    for attempt in range(4):
        try:
            r = SESS.get(url, params=params, timeout=120)
            if r.status_code == 400 or r.status_code == 404:
                # Tile outside crop bounds -> empty
                return [np.full((height, width), np.nan, dtype=np.float32) for _ in assets], np.zeros((height, width), dtype=bool)
            r.raise_for_status()
            with rasterio.MemoryFile(r.content) as mf, mf.open() as ds:
                bands = [ds.read(i).astype(np.float32) for i in range(1, len(assets) + 1)]
                mask = None
                if return_mask and ds.count > len(assets):
                    mask = ds.read(len(assets) + 1) > 0
                elif ds.nodata is not None and math.isfinite(float(ds.nodata)):
                    nd = float(ds.nodata)
                    mask = bands[0] != nd
                return bands, mask
        except Exception as exc:
            last_err = exc
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"TiTiler crop failed {collection}/{item_id} {assets}: {last_err}")


def fetch_modis_ndii(fn: str, cfg: dict[str, Any], fdir: Path) -> dict[str, Any]:
    out_p = fdir / "l2_modis_ndii.npz"
    if out_p.exists():
        return {"cached": True, "file_bytes": out_p.stat().st_size}
    feats = mpc_search("modis-09A1-061", cfg["bbox"], cfg["modis_dt"], limit=24)
    t0_iso = cfg["t0_utc"]
    strict = [f for f in feats if (f["properties"].get("end_datetime") or f["properties"].get("datetime") or "9999") < t0_iso]
    if strict:
        feats = strict
    feats.sort(key=lambda f: (f["properties"].get("start_datetime") or "", 1 if f["id"].startswith("MOD09A1") else 0))
    if not feats:
        return {"status": "missing"}
    latest = feats[-1]["properties"].get("start_datetime")
    chosen = [f for f in feats if f["properties"].get("start_datetime") == latest]
    mods = [f for f in chosen if f["id"].startswith("MOD09A1")]
    if mods:
        chosen = mods
    w, s, e, n = cfg["bbox"]
    gw = max(16, int(round((e - w) / 0.0045)))
    gh = max(16, int(round((n - s) / 0.0045)))
    b2_mos = np.full((gh, gw), np.nan, dtype=np.float32)
    b6_mos = np.full((gh, gw), np.nan, dtype=np.float32)
    ids = []
    for f in chosen:
        (b2, b6), msk = read_mpc_crop("modis-09A1-061", f["id"], ["sur_refl_b02", "sur_refl_b06"], cfg["bbox"], gh, gw, resampling="bilinear")
        ok = (b2 > -100) & (b2 < 16000) & (b6 > -100) & (b6 < 16000)
        if msk is not None:
            ok &= msk
        if np.any(ok):
            ids.append(f["id"])
            fill = np.isnan(b2_mos) & ok
            b2_mos[fill] = b2[fill] * 0.0001
            b6_mos[fill] = b6[fill] * 0.0001
    ndii = np.clip((b2_mos - b6_mos) / np.maximum(b2_mos + b6_mos, 1e-4), -1.0, 1.0).astype(np.float32)
    np.savez_compressed(out_p, ndii=ndii, b2=b2_mos, b6=b6_mos, bounds=np.array(cfg["bbox"], dtype=np.float64))
    print(f"  [MODIS] {fn}: {ids} shape={ndii.shape} NDII med={float(np.nanmedian(ndii)):.3f} valid={float(np.isfinite(ndii).mean()):.3f}", flush=True)
    return {"collection": "modis-09A1-061", "item_ids": ids, "shape": list(ndii.shape), "ndii_median": round(float(np.nanmedian(ndii)), 4), "file_bytes": out_p.stat().st_size}


def fetch_s1_rtc(fn: str, cfg: dict[str, Any], fdir: Path) -> dict[str, Any]:
    out_p = fdir / "l3_sentinel1_rtc.npz"
    if out_p.exists():
        return {"cached": True, "file_bytes": out_p.stat().st_size}
    feats = mpc_search("sentinel-1-rtc", cfg["bbox"], cfg["s1_dt"], limit=30)
    pt = Point(*cfg["center"])
    gh, gw = cfg["s1_shape"]

    def _pick(date_prefix: str | None) -> dict | None:
        if not date_prefix:
            return None
        cands = [f for f in feats if f["properties"]["datetime"].startswith(date_prefix) and f["properties"].get("sat:relative_orbit") == cfg["s1_rel_orbit"]]
        cin = [f for f in cands if shape(f["geometry"]).contains(pt)]
        return cin[0] if cin else (cands[0] if cands else None)

    def _read(f: dict) -> tuple[np.ndarray, np.ndarray]:
        (vv,), _ = read_mpc_crop("sentinel-1-rtc", f["id"], ["vv"], cfg["bbox"], gh, gw, resampling="average", return_mask=False)
        (vh,), _ = read_mpc_crop("sentinel-1-rtc", f["id"], ["vh"], cfg["bbox"], gh, gw, resampling="average", return_mask=False)
        return np.where((vv > 0) & np.isfinite(vv), vv, np.nan).astype(np.float32), np.where((vh > 0) & np.isfinite(vh), vh, np.nan).astype(np.float32)

    f_pre = _pick(cfg["s1_pre_date"])
    f_mid = _pick(cfg["s1_mid_date"])
    if f_pre is None:
        return {"status": "missing"}
    vv_pre, vh_pre = _read(f_pre)
    if fn == "uiseong_2025":
        others = [f for f in feats if f["properties"]["datetime"].startswith(cfg["s1_pre_date"]) and f["id"] != f_pre["id"]]
        for fo in others:
            vv2, vh2 = _read(fo)
            vv_pre = np.where(np.isfinite(vv_pre), vv_pre, vv2)
            vh_pre = np.where(np.isfinite(vh_pre), vh_pre, vh2)
    arrays: dict[str, np.ndarray] = {"vv_pre": vv_pre, "vh_pre": vh_pre, "bounds": np.array(cfg["bbox"], dtype=np.float64)}
    meta: dict[str, Any] = {
        "pre_id": f_pre["id"], "pre_datetime_utc": f_pre["properties"]["datetime"],
        "relative_orbit": cfg["s1_rel_orbit"], "shape": [gh, gw],
        "pre_valid_frac": round(float(np.isfinite(vh_pre).mean()), 4),
        "mid_id": None, "mid_datetime_utc": None,
    }
    if f_mid is not None:
        vv_mid, vh_mid = _read(f_mid)
        arrays["vv_mid"] = vv_mid; arrays["vh_mid"] = vh_mid
        meta["mid_id"] = f_mid["id"]; meta["mid_datetime_utc"] = f_mid["properties"]["datetime"]
        meta["mid_valid_frac"] = round(float(np.isfinite(vh_mid).mean()), 4)
        dv = 10.0 * np.log10(np.maximum(vh_mid, 1e-6)) - 10.0 * np.log10(np.maximum(vh_pre, 1e-6))
        val = np.isfinite(vh_mid) & np.isfinite(vh_pre)
        meta["mid_dvh_drop_2p5db_frac"] = round(float((dv[val] <= -2.5).mean()), 4) if np.any(val) else 0.0
    np.savez_compressed(out_p, **arrays)
    meta["file_bytes"] = out_p.stat().st_size
    print(f"  [S1] {fn}: pre={meta['pre_datetime_utc'][:16]} valid={meta['pre_valid_frac']} mid={str(meta['mid_datetime_utc'])[:16]} shape={meta['shape']} size={meta['file_bytes']//1024}KB", flush=True)
    return meta


def fetch_landsat_tvdi(fn: str, cfg: dict[str, Any], fdir: Path) -> dict[str, Any]:
    out_p = fdir / "l4_landsat_tvdi.npz"
    if out_p.exists():
        return {"cached": True, "file_bytes": out_p.stat().st_size}
    feats = mpc_search("landsat-c2-l2", cfg["bbox"], cfg["landsat_dt"], limit=40)
    feats = [f for f in feats if "lwir11" in f.get("assets", {}) and "L2SP" in f["id"]]
    feats.sort(key=lambda f: (0 if f["id"].startswith(("LC08", "LC09")) else 1, float(f["properties"].get("eo:cloud_cover", 100.0))))
    if not feats:
        return {"status": "missing"}
    gh, gw = cfg["opt_shape"]
    lst_mos = np.full((gh, gw), np.nan, dtype=np.float32)
    ndvi_mos = np.full((gh, gw), np.nan, dtype=np.float32)
    used = []
    roi = box(*cfg["bbox"])
    for f in feats:
        if f.get("geometry") and not shape(f["geometry"]).intersects(roi):
            continue
        if len(used) >= 6:
            break
        (st, red, nir, qa), msk = read_mpc_crop("landsat-c2-l2", f["id"], ["lwir11", "red", "nir08", "qa_pixel"], cfg["bbox"], gh, gw, resampling="nearest")
        st_k = np.where((st > 0) & np.isfinite(st), st * 0.00341802 + 149.0, np.nan)
        r_sr = np.where((red > 0) & np.isfinite(red), red * 0.0000275 - 0.2, np.nan)
        n_sr = np.where((nir > 0) & np.isfinite(nir), nir * 0.0000275 - 0.2, np.nan)
        qai = np.where(np.isfinite(qa), qa, 0).astype(np.uint16)
        clear = ((qai & ((1 << 1) | (1 << 2) | (1 << 3) | (1 << 4))) == 0) & (st_k > 255.0) & (st_k < 360.0)
        if msk is not None:
            clear &= msk
        ndvi = np.clip((n_sr - r_sr) / np.maximum(n_sr + r_sr, 1e-4), -1.0, 1.0)
        fill = np.isnan(lst_mos) & clear & np.isfinite(ndvi)
        if np.sum(fill) > 0:
            lst_mos[fill] = st_k[fill]; ndvi_mos[fill] = ndvi[fill]
            used.append(f"{f['id'][:26]} (cc={f['properties'].get('eo:cloud_cover',-1):.1f}%)")
        if np.isfinite(lst_mos).mean() >= 0.90:
            break
    valid = np.isfinite(lst_mos) & np.isfinite(ndvi_mos) & (ndvi_mos >= 0.05) & (ndvi_mos <= 0.90)
    bx, bmax, bmin = [], [], []
    if np.sum(valid) > 200:
        nv, lv = ndvi_mos[valid], lst_mos[valid]
        for lo in np.arange(0.05, 0.85, 0.05):
            m = (nv >= lo) & (nv < lo + 0.05)
            if np.sum(m) >= 40:
                bx.append(lo + 0.025); bmax.append(float(np.percentile(lv[m], 95))); bmin.append(float(np.percentile(lv[m], 5)))
    if len(bx) >= 3:
        bxa = np.array(bx)
        a_max, b_max = np.polyfit(bxa, bmax, 1)
        a_min, b_min = np.polyfit(bxa, bmin, 1)
        tvdi = np.clip((lst_mos - (a_min * ndvi_mos + b_min)) / np.maximum((a_max - a_min) * ndvi_mos + (b_max - b_min), 2.0), 0.0, 1.0).astype(np.float32)
    else:
        a_max = b_max = a_min = b_min = 0.0
        tvdi = np.full_like(lst_mos, 0.5, dtype=np.float32)
    np.savez_compressed(out_p, lst_k=lst_mos, ndvi=ndvi_mos, tvdi=tvdi, bounds=np.array(cfg["bbox"], dtype=np.float64))
    vf = float(np.isfinite(lst_mos).mean())
    print(f"  [LANDSAT] {fn}: {len(used)} scenes valid={vf:.3f} LST_med={float(np.nanmedian(lst_mos)):.1f}K TVDI_med={float(np.nanmedian(tvdi)):.3f}", flush=True)
    return {"collection": "landsat-c2-l2", "items": used, "valid_frac": round(vf, 4), "dry_edge": [round(float(a_max), 3), round(float(b_max), 3)], "wet_edge": [round(float(a_min), 3), round(float(b_min), 3)], "file_bytes": out_p.stat().st_size}


def fetch_hls_ndvi(fn: str, cfg: dict[str, Any], fdir: Path) -> dict[str, Any]:
    out_p = fdir / "l4_hls_ndvi.npz"
    if out_p.exists():
        return {"cached": True, "file_bytes": out_p.stat().st_size}
    feats = mpc_search("hls2-s30", cfg["bbox"], cfg["hls_dt"], limit=25)
    feats.sort(key=lambda f: float(f["properties"].get("eo:cloud_cover", 100.0)))
    gh, gw = cfg["opt_shape"]
    ndvi_mos = np.full((gh, gw), np.nan, dtype=np.float32)
    used = []
    roi = box(*cfg["bbox"])
    for f in feats:
        if f.get("geometry") and not shape(f["geometry"]).intersects(roi):
            continue
        assets = f.get("assets", {})
        if "B04" not in assets or "B8A" not in assets:
            continue
        if len(used) >= 6:
            break
        want = ["B04", "B8A", "Fmask"] if "Fmask" in assets else ["B04", "B8A"]
        bands, msk = read_mpc_crop("hls2-s30", f["id"], want, cfg["bbox"], gh, gw, resampling="nearest")
        red, nir = bands[0], bands[1]
        r_sr = np.where((red > 0) & (red < 15000), red * 0.0001, np.nan)
        n_sr = np.where((nir > 0) & (nir < 15000), nir * 0.0001, np.nan)
        ndvi = np.clip((n_sr - r_sr) / np.maximum(n_sr + r_sr, 1e-4), -1.0, 1.0)
        clear = np.isfinite(ndvi)
        if msk is not None:
            clear &= msk
        if len(bands) == 3:
            fmi = np.where(np.isfinite(bands[2]), bands[2], 255).astype(np.uint8)
            clear &= (fmi & ((1 << 1) | (1 << 2) | (1 << 3))) == 0
        fill = np.isnan(ndvi_mos) & clear
        if np.sum(fill) > 0:
            ndvi_mos[fill] = ndvi[fill]
            used.append(f["id"][:34])
        if np.isfinite(ndvi_mos).mean() >= 0.90:
            break
    np.savez_compressed(out_p, ndvi=ndvi_mos, bounds=np.array(cfg["bbox"], dtype=np.float64))
    vf = float(np.isfinite(ndvi_mos).mean())
    print(f"  [HLS] {fn}: {len(used)} scenes valid={vf:.3f} NDVI_med={float(np.nanmedian(ndvi_mos)):.3f}", flush=True)
    return {"collection": "hls2-s30", "items": used, "valid_frac": round(vf, 4), "file_bytes": out_p.stat().st_size}


def fetch_worldcover(fn: str, cfg: dict[str, Any], fdir: Path) -> dict[str, Any] | None:
    if not cfg["use_worldcover"]:
        return None
    out_p = fdir / "l4_worldcover.npz"
    if out_p.exists():
        return {"cached": True, "file_bytes": out_p.stat().st_size}
    feats = [f for f in mpc_search("esa-worldcover", cfg["bbox"], None, limit=10) if "2021" in f["id"]]
    gh, gw = cfg["opt_shape"]
    wc_mos = np.zeros((gh, gw), dtype=np.uint8)
    for f in feats:
        (arr,), msk = read_mpc_crop("esa-worldcover", f["id"], ["map"], cfg["bbox"], gh, gw, resampling="mode", return_mask=False)
        a8 = np.where(np.isfinite(arr), arr, 0).astype(np.uint8)
        wc_mos = np.where(wc_mos == 0, a8, wc_mos)
    np.savez_compressed(out_p, lc=wc_mos, bounds=np.array(cfg["bbox"], dtype=np.float64))
    print(f"  [WC] {fn}: {len(feats)} tiles tree_frac={(wc_mos==10).mean():.3f}", flush=True)
    return {"collection": "esa-worldcover-2021", "n_tiles": len(feats), "tree_frac": round(float((wc_mos == 10).mean()), 4), "file_bytes": out_p.stat().st_size}


def fetch_copdem(fn: str, cfg: dict[str, Any], fdir: Path) -> dict[str, Any] | None:
    if not cfg["need_copdem"]:
        return None
    out_p = fdir / "base_copdem30.npz"
    if out_p.exists():
        return {"cached": True, "file_bytes": out_p.stat().st_size}
    feats = mpc_search("cop-dem-glo-30", cfg["bbox"], None, limit=6)
    gh, gw = cfg["s1_shape"]  # ~30 m for Lahaina
    dem_mos = np.full((gh, gw), np.nan, dtype=np.float32)
    for f in feats:
        (arr,), _ = read_mpc_crop("cop-dem-glo-30", f["id"], ["data"], cfg["bbox"], gh, gw, resampling="bilinear", return_mask=False)
        dem_mos = np.where(np.isfinite(dem_mos), dem_mos, arr)
    np.savez_compressed(out_p, z=dem_mos, bounds=np.array(cfg["bbox"], dtype=np.float64))
    print(f"  [COPDEM] {fn}: min={float(np.nanmin(dem_mos)):.1f}m max={float(np.nanmax(dem_mos)):.1f}m shape={dem_mos.shape}", flush=True)
    return {"collection": "cop-dem-glo-30", "shape": [gh, gw], "file_bytes": out_p.stat().st_size}


def fetch_meta_chm(fn: str, cfg: dict[str, Any], fdir: Path) -> dict[str, Any] | None:
    if not cfg["meta_quadkeys"]:
        return None
    out_p = fdir / "l4_meta_chm.npz"
    if out_p.exists():
        return {"cached": True, "file_bytes": out_p.stat().st_size}
    gh, gw = cfg["opt_shape"]
    xmin, ymin, xmax, ymax = cfg["bbox"]
    dst_tf = rasterio.transform.from_bounds(xmin, ymin, xmax, ymax, gw, gh)
    chm_mos = np.full((gh, gw), np.nan, dtype=np.float32)
    env = {
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
        "GDAL_HTTP_TIMEOUT": "300",
        "GDAL_HTTP_MAX_RETRY": "3",
        "CPL_VSIL_CURL_USE_HEAD": "NO",
        "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES": "NO",
        "VSI_CACHE": "TRUE",
    }
    ov_used = []
    for qk in cfg["meta_quadkeys"]:
        url = f"/vsicurl/https://dataforgood-fb-data.s3.amazonaws.com/forests/v1/alsgedi_global_v6_float/chm/{qk}.tif"
        with rasterio.Env(**env):
            with rasterio.open(url) as src0:
                ovs = src0.overviews(1)
            target_fac = 64 if fn == "uiseong_2025" else 32
            ov_idx = next((i for i, f in enumerate(ovs) if f >= target_fac), len(ovs) - 1)
            ov_used.append(f"{qk}:ov{ov_idx}({ovs[ov_idx]}x)")
            with rasterio.open(url, overview_level=ov_idx) as src:
                sb = transform_bounds("EPSG:4326", src.crs, xmin, ymin, xmax, ymax, densify_pts=16)
                win = from_bounds(*sb, src.transform).round_offsets().round_lengths()
                try:
                    win = win.intersection(rasterio.windows.Window(0, 0, src.width, src.height))
                except WindowError:
                    continue
                if win.width <= 0 or win.height <= 0:
                    continue
                arr = src.read(1, window=win).astype(np.float32)
                if src.nodata is not None and math.isfinite(float(src.nodata)):
                    arr[arr == float(src.nodata)] = np.nan
                dst = np.full((gh, gw), np.nan, dtype=np.float32)
                reproject(arr, dst, src_transform=src.window_transform(win), src_crs=src.crs, src_nodata=np.nan, dst_transform=dst_tf, dst_crs="EPSG:4326", dst_nodata=np.nan, resampling=WarpResampling.bilinear)
                fill = np.isnan(chm_mos) & np.isfinite(dst)
                chm_mos[fill] = dst[fill]
    chm_mos = np.clip(chm_mos, 0.0, 60.0).astype(np.float32)
    np.savez_compressed(out_p, chm_m=chm_mos, bounds=np.array(cfg["bbox"], dtype=np.float64))
    vf = float(np.isfinite(chm_mos).mean())
    print(f"  [META-CHM] {fn}: {ov_used} valid={vf:.3f} p50={float(np.nanmedian(chm_mos)):.1f}m p95={float(np.nanpercentile(chm_mos,95)):.1f}m", flush=True)
    return {"source": "Meta/WRI alsgedi_global_v6_float (GEDI-calibrated)", "quadkeys": ov_used, "valid_frac": round(vf, 4), "file_bytes": out_p.stat().st_size}


def main() -> None:
    CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {fn: {"bbox": cfg["bbox"], "t0_utc": cfg["t0_utc"]} for fn, cfg in FIRES.items()}
    mp = CACHE_ROOT / "static_manifest.json"
    if mp.exists():
        try:
            old = json.loads(mp.read_text(encoding="utf-8"))
            for fn in FIRES:
                if isinstance(old.get(fn), dict):
                    manifest[fn].update(old[fn])
        except Exception:
            pass

    for fn, cfg in FIRES.items():
        print(f"\n=== Fetching {fn} (via MPC TiTiler) ===", flush=True)
        fdir = CACHE_ROOT / fn
        fdir.mkdir(parents=True, exist_ok=True)
        for key, fn_call in [
            ("l2_modis", fetch_modis_ndii),
            ("l3_s1", fetch_s1_rtc),
            ("l4_landsat_tvdi", fetch_landsat_tvdi),
            ("l4_hls_ndvi", fetch_hls_ndvi),
            ("l4_worldcover", fetch_worldcover),
            ("base_copdem30", fetch_copdem),
            ("l4_meta_chm", fetch_meta_chm),
        ]:
            t0 = time.time()
            try:
                res = fn_call(fn, cfg, fdir)
                if res is not None:
                    if not (res.get("cached") and isinstance(manifest[fn].get(key), dict) and not manifest[fn][key].get("error")):
                        res["fetch_s"] = round(time.time() - t0, 1)
                        manifest[fn][key] = res
                    mp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            except Exception as e:
                print(f"  [ERR] {fn} {key} ({time.time()-t0:.1f}s): {e}", flush=True)
                manifest[fn][key] = {"error": str(e)}
                mp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    manifest["fetched_utc"] = datetime.now(timezone.utc).isoformat()
    mp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("\nDONE! Saved static_manifest.json", flush=True)


if __name__ == "__main__":
    main()
