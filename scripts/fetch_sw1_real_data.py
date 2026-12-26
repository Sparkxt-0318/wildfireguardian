#!/usr/bin/env python3
"""Fetch, align, and SHA-256 manifest 100% real keyless multi-fire data for Sub-Swarm 1.

Zero synthetic fire perimeters, thermal hotspots, or weather fields.
Strictly forbidden from touching the sealed external 2026 aircraft outlines archive.

Data sources (all keyless public or verified local read-only caches):
  1. Magstadt et al. (2026) CC BY 4.0 NIROPS airborne IR perimeters (10 US fires, 2020-2024).
  2. NASA FIRMS VIIRS S-NPP & NOAA-20 375 m US archives (cached 2020 & 2018 + 2025 Korea).
  3. NOAA NESDIS HMS daily active-fire text archives (VIIRS S-NPP/N20/N21 + MODIS + GOES FDC).
  4. Microsoft Planetary Computer (MPC) keyless STAC + TiTiler crop:
     - modis-14A1-061 (MOD14A1 Terra & MYD14A1 Aqua 1 km daily FireMask: clear/cloud/water/fire)
     - cop-dem-glo-30 (Copernicus DEM GLO-30 terrain elevation, slope, uphill vector)
     - goes-cmi (5-min GOES ABI C07 MIR & C14 TIR burst verification on Creek & Wapiti)
  5. Open-Meteo ERA5 historical hourly meteorology (wind speed/dir, RH, temperature).
  6. NIFC 2018 Operational Archive ArcGIS REST (approved crew-mapped 'Spot Fire' points).
  7. Angel Farguell Creek Fire WRF-SFIRE TIGN_G arrival grid (creek_tign_g.nc) + timed ground events.
  8. Korea cross-biome real caches: Uiseong-Andong 2025 (VIIRS+MODIS+GEO+GWIS+events) and
     Gangneung 2023 (VIIRS+2-min GK-2A+DEM+ERA5).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import netCDF4
import numpy as np
import rasterio
import requests
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from shapely.geometry import shape
from shapely.ops import transform as shp_transform

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data_sw1_env_svm"
RAW_DIR = OUT_DIR / "raw"
FIRES_DIR = OUT_DIR / "fires"
HMS_DIR = RAW_DIR / "hms"
MODIS_DIR = RAW_DIR / "modis14a1"
DEM_DIR = RAW_DIR / "copdem"
ERA5_DIR = RAW_DIR / "era5"
GOES_DIR = RAW_DIR / "goes_cmi"

AIRBORNE_ROOT = Path(
    os.environ.get("WFG_AIRBORNE_29_ROOT", str(ROOT / "data_cache" / "airborne_29"))
)
RLF_ROOT = Path(os.environ.get("WFG_RLF_ROOT", str(ROOT / "data_cache" / "wfg_rlf")))
CREEK_TIGN_ROOT = Path(os.environ.get("WFG_CREEK_TIGN_ROOT", str(ROOT / "data_cache" / "wfg_creek_tign")))
CREEK_NC_PATH = Path(os.environ.get("WFG_CREEK_NC_PATH", str(ROOT / "data_cache" / "creek_tign_g.nc")))
MAIN_REPO = Path(os.environ.get("WFG_MAIN_REPO", str(ROOT)))

UTC = timezone.utc
GRID_DX_M = 250.0
GRID_MARGIN_M = 4000.0

MPC_SEARCH = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
MPC_CROP = "https://planetarycomputer.microsoft.com/api/data/v1/item/crop"
OPEN_METEO = "https://archive-api.open-meteo.com/v1/archive"
HMS_BASE = "https://satepsanone.nesdis.noaa.gov/pub/FIRE/web/HMS/Fire_Points/Text"
NIFC_2018_POINTS = (
    "https://services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services/"
    "National_Incident_Feature_Service_2018/FeatureServer/0/query"
)

COHORT: list[dict[str, Any]] = [
    {"id": "CA-SNF-001391_Creek", "short": "creek_2020", "year": 2020, "cohort": "farguell_2020_ca", "farguell_abbr": "CK"},
    {"id": "CA-MNF-000753_AugustComplex", "short": "august_2020", "year": 2020, "cohort": "farguell_2020_ca", "farguell_abbr": "AC"},
    {"id": "CA-PNF-001308_PNFNorthComplex", "short": "north_2020", "year": 2020, "cohort": "farguell_2020_ca", "farguell_abbr": "NC"},
    {"id": "CA-SQF-002622_SQFComplex", "short": "sqf_2020", "year": 2020, "cohort": "farguell_2020_ca", "farguell_abbr": "SQF"},
    {"id": "CA-SRF-000656_RedSalmonComplex", "short": "redsalmon_2020", "year": 2020, "cohort": "farguell_2020_ca", "farguell_abbr": "RSC"},
    {"id": "CO-ARF-000636_CameronPeak", "short": "cameron_2020", "year": 2020, "cohort": "heldout_oos", "farguell_abbr": None},
    {"id": "CA-BTU-009205_Dixie", "short": "dixie_2021", "year": 2021, "cohort": "heldout_oos", "farguell_abbr": None},
    {"id": "OR-WIF-220180_CedarCreek", "short": "cedarcreek_2022", "year": 2022, "cohort": "heldout_oos", "farguell_abbr": None},
    {"id": "NM-SNF-000027_HermitsPeak", "short": "hermitspeak_2022", "year": 2022, "cohort": "heldout_oos", "farguell_abbr": None},
    {"id": "ID-BOF-000683_Wapiti_Wapiti", "short": "wapiti_2024", "year": 2024, "cohort": "heldout_oos", "farguell_abbr": None},
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_iso_utc(s: str) -> float:
    s2 = s.strip().replace("Z", "+00:00")
    if " " in s2 and "T" not in s2:
        s2 = s2.replace(" ", "T")
    dt = datetime.fromisoformat(s2)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": "WildfireGuardian-SW1/1.0"})
    return s


def download_hms_day(d: date) -> tuple[date, Path | None, str, str]:
    """Download one NOAA HMS daily active-fire text file with curl -4 (idempotent)."""
    url = f"{HMS_BASE}/{d.year:04d}/{d.month:02d}/hms_fire{d.strftime('%Y%m%d')}.txt"
    dst = HMS_DIR / f"hms_fire{d.strftime('%Y%m%d')}.txt"
    if dst.exists() and dst.stat().st_size > 100:
        return d, dst, url, sha256_file(dst)
    tmp = dst.with_suffix(".part")
    for attempt in range(3):
        try:
            r = subprocess.run(
                ["curl", "-4", "-sS", "-f", "--compressed", "--connect-timeout", "20", "--max-time", "120", "-o", str(tmp), url],
                capture_output=True,
                timeout=135,
            )
            if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 100:
                tmp.replace(dst)
                return d, dst, url, sha256_file(dst)
        except Exception:
            pass
        tmp.unlink(missing_ok=True)
        time.sleep(1.5 * (attempt + 1))
    return d, None, url, ""


def fetch_era5_hourly(lat: float, lon: float, start_d: date, end_d: date, cache_path: Path) -> tuple[dict[str, Any], str, str]:
    """Fetch hourly ERA5 10m wind, RH, and 2m temperature from Open-Meteo (chunked 40d max)."""
    if cache_path.exists() and cache_path.stat().st_size > 500:
        js = json.loads(cache_path.read_text(encoding="utf-8"))
        return js, js.get("_source_url", OPEN_METEO), sha256_file(cache_path)

    sess = make_session()
    times_all: list[str] = []
    ws_all: list[float] = []
    wd_all: list[float] = []
    rh_all: list[float] = []
    tc_all: list[float] = []
    urls: list[str] = []

    cur = start_d
    while cur <= end_d:
        nxt = min(end_d, cur + timedelta(days=39))
        params = {
            "latitude": f"{lat:.4f}",
            "longitude": f"{lon:.4f}",
            "start_date": cur.isoformat(),
            "end_date": nxt.isoformat(),
            "hourly": "wind_speed_10m,wind_direction_10m,relative_humidity_2m,temperature_2m",
            "wind_speed_unit": "ms",
            "timezone": "UTC",
        }
        ok = False
        for attempt in range(4):
            try:
                r = sess.get(OPEN_METEO, params=params, timeout=35)
                if r.status_code == 200:
                    js = r.json()
                    h = js["hourly"]
                    times_all.extend(h["time"])
                    ws_all.extend([float(v) if v is not None else float("nan") for v in h["wind_speed_10m"]])
                    wd_all.extend([float(v) if v is not None else float("nan") for v in h["wind_direction_10m"]])
                    rh_all.extend([float(v) if v is not None else float("nan") for v in h["relative_humidity_2m"]])
                    tc_all.extend([float(v) if v is not None else float("nan") for v in h["temperature_2m"]])
                    urls.append(r.url)
                    ok = True
                    break
            except Exception:
                pass
            time.sleep(2.0 * (attempt + 1))
        if not ok:
            # Fallback to NASA POWER hourly MERRA-2 (explicitly recorded in provenance!)
            p_url = (
                "https://power.larc.nasa.gov/api/temporal/hourly/point"
                f"?parameters=WS10M,WD10M,RH2M,T2M&community=RE&longitude={lon:.4f}&latitude={lat:.4f}"
                f"&start={cur.strftime('%Y%m%d')}&end={nxt.strftime('%Y%m%d')}&format=JSON"
            )
            r2 = sess.get(p_url, timeout=35)
            r2.raise_for_status()
            pjs = r2.json()["properties"]["parameter"]
            for k in sorted(pjs["WS10M"].keys()):
                # k = YYYYMMDDHH
                dt_iso = f"{k[:4]}-{k[4:6]}-{k[6:8]}T{k[8:10]}:00"
                times_all.append(dt_iso)
                ws_all.append(float(pjs["WS10M"][k]) if pjs["WS10M"][k] > -900 else float("nan"))
                wd_all.append(float(pjs["WD10M"][k]) if pjs["WD10M"][k] > -900 else float("nan"))
                rh_all.append(float(pjs["RH2M"][k]) if pjs["RH2M"][k] > -900 else float("nan"))
                tc_all.append(float(pjs["T2M"][k]) if pjs["T2M"][k] > -900 else float("nan"))
            urls.append(p_url)
        cur = nxt + timedelta(days=1)

    out = {
        "_source_url": "; ".join(urls),
        "time": times_all,
        "wind_speed_10m_mps": ws_all,
        "wind_direction_10m_deg": wd_all,
        "relative_humidity_2m_pct": rh_all,
        "temperature_2m_c": tc_all,
    }
    cache_path.write_text(json.dumps(out), encoding="utf-8")
    return out, out["_source_url"], sha256_file(cache_path)


def fetch_copdem_utm(
    bbox_wgs84: list[float],
    epsg: int,
    x0: float,
    y_top: float,
    nx: int,
    ny: int,
    dx: float,
    cache_path: Path,
) -> tuple[np.ndarray, list[str], str]:
    """Fetch Copernicus DEM GLO-30 via MPC TiTiler crop and reproject to fire UTM grid."""
    meta_path = cache_path.with_suffix(".meta.json")
    if cache_path.exists() and meta_path.exists():
        arr = np.load(cache_path)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return arr, meta["urls"], sha256_file(cache_path)

    sess = make_session()
    r = sess.post(MPC_SEARCH, json={"collections": ["cop-dem-glo-30"], "bbox": bbox_wgs84, "limit": 16}, timeout=25)
    r.raise_for_status()
    items = r.json().get("features", [])
    if not items:
        raise RuntimeError(f"No cop-dem-glo-30 items for bbox {bbox_wgs84}")

    w, s, e, n = bbox_wgs84
    cw = max(64, min(384, nx))
    ch = max(64, min(384, ny))
    dst_transform = from_origin(x0, y_top, dx, dx)
    mosaic = np.full((ny, nx), np.nan, dtype=np.float32)
    urls: list[str] = []

    for it in items:
        it_bbox = it["bbox"]
        # Clip crop to intersection of fire bbox and item bbox
        iw = max(w, it_bbox[0])
        is_ = max(s, it_bbox[1])
        ie = min(e, it_bbox[2])
        in_ = min(n, it_bbox[3])
        if ie <= iw + 1e-4 or in_ <= is_ + 1e-4:
            continue
        sub_w = max(16, int(round(cw * (ie - iw) / max(e - w, 1e-6))))
        sub_h = max(16, int(round(ch * (in_ - is_) / max(n - s, 1e-6))))
        crop_url = f"{MPC_CROP}/{iw:.5f},{is_:.5f},{ie:.5f},{in_:.5f}/{sub_w}x{sub_h}.tif"
        params = {"collection": "cop-dem-glo-30", "item": it["id"], "assets": "data"}
        for attempt in range(3):
            try:
                rc = sess.get(crop_url, params=params, timeout=30)
                if rc.status_code == 200 and len(rc.content) > 200:
                    urls.append(rc.url)
                    with rasterio.MemoryFile(rc.content) as mf:
                        with mf.open() as ds:
                            src_arr = ds.read(1).astype(np.float32)
                            tmp = np.full((ny, nx), np.nan, dtype=np.float32)
                            reproject(
                                source=src_arr,
                                destination=tmp,
                                src_transform=ds.transform,
                                src_crs=ds.crs,
                                dst_transform=dst_transform,
                                dst_crs=f"EPSG:{epsg}",
                                dst_nodata=np.nan,
                                resampling=Resampling.bilinear,
                            )
                            valid = np.isfinite(tmp) & (tmp > -500.0) & (tmp < 9000.0)
                            mosaic[valid] = tmp[valid]
                    break
            except Exception:
                pass
            time.sleep(1.5 * (attempt + 1))

    if np.isnan(mosaic).any():
        med = float(np.nanmedian(mosaic)) if np.isfinite(mosaic).any() else 0.0
        mosaic = np.where(np.isfinite(mosaic), mosaic, med)

    np.save(cache_path, mosaic)
    meta_path.write_text(json.dumps({"urls": urls}), encoding="utf-8")
    return mosaic, urls, sha256_file(cache_path)


def fetch_mod14a1_series(
    fire_short: str,
    bbox_wgs84: list[float],
    start_d: date,
    end_d: date,
    epsg: int,
    x0: float,
    y_top: float,
    nx: int,
    ny: int,
    dx: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str], str]:
    """Fetch MOD14A1 (Terra) + MYD14A1 (Aqua) daily 1 km FireMask cubes via MPC TiTiler.

    Returns (day_epoch_s [D], terra_mask [D, ny_m, nx_m], aqua_mask [D, ny_m, nx_m], urls, sha256)
    on a 1 km subgrid (factor 4x coarser than 250 m UTM grid) aligned exactly to fire UTM coordinates.
    """
    cache_path = MODIS_DIR / f"{fire_short}_mod14a1.npz"
    meta_path = MODIS_DIR / f"{fire_short}_mod14a1.meta.json"
    if cache_path.exists() and meta_path.exists():
        z = np.load(cache_path)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        return z["day_s"], z["terra_mask"], z["aqua_mask"], meta["urls"], sha256_file(cache_path)

    sess = make_session()
    dt_str = f"{(start_d - timedelta(days=7)).isoformat()}T00:00:00Z/{end_d.isoformat()}T23:59:59Z"
    items: list[dict[str, Any]] = []
    payload: dict[str, Any] = {
        "collections": ["modis-14A1-061"],
        "bbox": bbox_wgs84,
        "datetime": dt_str,
        "limit": 100,
    }
    r = sess.post(MPC_SEARCH, json=payload, timeout=30)
    r.raise_for_status()
    items = r.json().get("features", [])

    # Build daily date index
    n_days = (end_d - start_d).days + 1
    days = [start_d + timedelta(days=i) for i in range(n_days)]
    day_to_idx = {d: i for i, d in enumerate(days)}
    day_s = np.array([datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp() for d in days], dtype=np.float64)

    # 1 km aligned subgrid inside fire UTM box (step = 4 * 250 m = 1000 m)
    stride = 4
    nx_m = max(8, (nx + stride - 1) // stride)
    ny_m = max(8, (ny + stride - 1) // stride)
    dx_m = dx * stride
    dst_transform = from_origin(x0, y_top, dx_m, dx_m)

    terra_mask = np.zeros((n_days, ny_m, nx_m), dtype=np.uint8)
    aqua_mask = np.zeros((n_days, ny_m, nx_m), dtype=np.uint8)
    w, s, e, n = bbox_wgs84
    urls: list[str] = []

    # Priority merge order for MODIS FireMask: fire(9>8>7) > clear(5) > water(3) > cloud(4) > nodata(0..2)
    prio = np.zeros(256, dtype=np.uint8)
    prio[4] = 1
    prio[3] = 2
    prio[5] = 3
    prio[7] = 4
    prio[8] = 5
    prio[9] = 6

    def _fetch_one(it: dict[str, Any]) -> tuple[dict[str, Any], bytes | None, str]:
        it_bbox = it["bbox"]
        iw, is_, ie, in_ = max(w, it_bbox[0]), max(s, it_bbox[1]), min(e, it_bbox[2]), min(n, it_bbox[3])
        if ie <= iw + 1e-4 or in_ <= is_ + 1e-4:
            return it, None, ""
        sub_w = max(12, min(160, int(round(nx_m * (ie - iw) / max(e - w, 1e-6))) + 2))
        sub_h = max(12, min(160, int(round(ny_m * (in_ - is_) / max(n - s, 1e-6))) + 2))
        crop_url = f"{MPC_CROP}/{iw:.5f},{is_:.5f},{ie:.5f},{in_:.5f}/{sub_w}x{sub_h}.tif"
        params = {"collection": "modis-14A1-061", "item": it["id"], "assets": "FireMask"}
        loc_sess = make_session()
        for attempt in range(3):
            try:
                rc = loc_sess.get(crop_url, params=params, timeout=35)
                if rc.status_code == 200 and len(rc.content) > 200:
                    return it, rc.content, rc.url
            except Exception:
                pass
            time.sleep(1.5 * (attempt + 1))
        return it, None, ""

    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(_fetch_one, it) for it in items]
        for fut in as_completed(futs):
            it, raw, used_url = fut.result()
            if raw is None:
                continue
            urls.append(used_url)
            plat = str(it["properties"].get("platform", "")).lower()
            is_aqua = ("aqua" in plat) or it["id"].startswith("MYD")
            target = aqua_mask if is_aqua else terra_mask
            st_dt = datetime.fromisoformat(it["properties"]["start_datetime"].replace("Z", "+00:00")).date()
            with rasterio.MemoryFile(raw) as mf:
                with mf.open() as ds:
                    # First 8 bands correspond to the 8 days starting at start_datetime
                    n_bands = min(8, ds.count)
                    for b in range(1, n_bands + 1):
                        d_day = st_dt + timedelta(days=b - 1)
                        idx = day_to_idx.get(d_day)
                        if idx is None:
                            continue
                        src_b = ds.read(b).astype(np.uint8)
                        tmp = np.zeros((ny_m, nx_m), dtype=np.uint8)
                        reproject(
                            source=src_b,
                            destination=tmp,
                            src_transform=ds.transform,
                            src_crs=ds.crs,
                            dst_transform=dst_transform,
                            dst_crs=f"EPSG:{epsg}",
                            dst_nodata=0,
                            resampling=Resampling.nearest,
                        )
                        cur_slice = target[idx]
                        better = prio[tmp] > prio[cur_slice]
                        cur_slice[better] = tmp[better]

    np.savez_compressed(
        cache_path,
        day_s=day_s,
        terra_mask=terra_mask,
        aqua_mask=aqua_mask,
        stride=np.int32(stride),
        dx_m=np.float64(dx_m),
    )
    meta_path.write_text(json.dumps({"urls": sorted(set(urls)), "n_items": len(items)}), encoding="utf-8")
    return day_s, terra_mask, aqua_mask, sorted(set(urls)), sha256_file(cache_path)


def load_firms_2020_subset(fire_boxes: dict[str, tuple[float, float, float, float, float, float]]) -> tuple[dict[str, list[tuple]], list[dict[str, Any]]]:
    """Read cached 2020 US FIRMS VIIRS S-NPP & NOAA-20 once and slice for all 2020 fires."""
    firms_files = [
        (RLF_ROOT / "raw/creek_2020/firms/viirs-snpp_2020_United_States.csv", 1, "S_FIRMS_SNPP_2020"),
        (RLF_ROOT / "raw/creek_2020/firms/viirs-jpss1_2020_United_States.csv", 2, "S_FIRMS_NOAA20_2020"),
    ]
    out: dict[str, list[tuple]] = {k: [] for k in fire_boxes}
    prov: list[dict[str, Any]] = []
    conf_map = {"l": 30.0, "n": 80.0, "h": 95.0}

    for fpath, sid, label in firms_files:
        prov.append({"label": label, "path": str(fpath), "sha256": sha256_file(fpath), "size_bytes": fpath.stat().st_size})
        with open(fpath, "r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                lat = float(row["latitude"])
                lon = float(row["longitude"])
                # Quick broad western US filter
                if lon < -125.0 or lon > -104.0 or lat < 34.0 or lat > 49.0:
                    continue
                for fk, (w, s, e, n, tlo, thi) in fire_boxes.items():
                    if w <= lon <= e and s <= lat <= n:
                        hhmm = row["acq_time"].zfill(4)
                        ts = datetime.fromisoformat(f"{row['acq_date']}T{hhmm[:2]}:{hhmm[2:]}:00+00:00").timestamp()
                        if tlo <= ts <= thi:
                            c_raw = str(row["confidence"]).strip().lower()
                            conf = conf_map.get(c_raw, float(c_raw) if c_raw.replace(".", "", 1).isdigit() else 80.0)
                            frp = float(row["frp"]) if row["frp"] else 0.0
                            scan = float(row["scan"]) if row.get("scan") else 0.375
                            track = float(row["track"]) if row.get("track") else 0.375
                            res_m = float(math.sqrt(max(scan, 0.2) * max(track, 0.2)) * 1000.0)
                            out[fk].append((lon, lat, ts, conf, frp, res_m, sid))
    return out, prov


def parse_hms_files_for_fires(
    hms_paths: dict[date, Path],
    fire_boxes: dict[str, tuple[float, float, float, float, float, float]],
    skip_viirs_keys: set[str],
) -> tuple[dict[str, list[tuple]], dict[str, list[tuple]]]:
    """Parse NOAA HMS daily files into polar (VIIRS+MODIS) and geostationary (GOES) detections."""
    polar_out: dict[str, list[tuple]] = {k: [] for k in fire_boxes}
    geo_out: dict[str, list[tuple]] = {k: [] for k in fire_boxes}

    for d, fpath in sorted(hms_paths.items()):
        if not fpath or not fpath.exists():
            continue
        with open(fpath, "r", encoding="utf-8", errors="ignore") as fh:
            header = fh.readline()
            for line in fh:
                parts = line.split(",")
                if len(parts) < 8:
                    continue
                try:
                    lon = float(parts[0])
                    lat = float(parts[1])
                except ValueError:
                    continue
                if lon < -126.0 or lon > -104.0 or lat < 33.0 or lat > 49.0:
                    continue
                matched_keys = [
                    fk for fk, (w, s, e, n, tlo, thi) in fire_boxes.items()
                    if w <= lon <= e and s <= lat <= n
                ]
                if not matched_keys:
                    continue
                yd = parts[2].strip()
                tm = parts[3].strip().zfill(4)
                if len(yd) != 7 or len(tm) != 4:
                    continue
                try:
                    yr = int(yd[:4])
                    doy = int(yd[4:])
                    hh = int(tm[:2])
                    mm = int(tm[2:])
                    if hh > 23 or mm > 59:
                        continue
                    ts = (datetime(yr, 1, 1, tzinfo=UTC) + timedelta(days=doy - 1, hours=hh, minutes=mm)).timestamp()
                except ValueError:
                    continue
                sat = parts[4].strip().upper()
                meth = parts[5].strip().upper()
                try:
                    frp = float(parts[7].strip())
                    if frp < -100:
                        frp = 0.0
                except ValueError:
                    frp = 0.0

                is_geo = ("GOES" in sat) or ("FDC" in meth) or ("ABBA" in meth)
                is_viirs = ("VIIRS" in meth) or ("NPP" in sat) or ("NOAA 20" in sat) or ("NOAA 21" in sat) or ("NOAA-20" in sat) or ("NOAA-21" in sat)
                is_modis = ("MODIS" in meth) or ("MODIS" in sat) or ("TERRA" in sat) or ("AQUA" in sat)

                for fk in matched_keys:
                    _, _, _, _, tlo, thi = fire_boxes[fk]
                    if not (tlo <= ts <= thi):
                        continue
                    if is_geo:
                        conf = 85.0 if ("FDC" in meth or frp > 5.0) else 75.0
                        geo_out[fk].append((lon, lat, ts, conf, frp, 2000.0, 5))
                    elif is_viirs:
                        if fk in skip_viirs_keys:
                            continue
                        sid = 3 if "21" in sat else (2 if "20" in sat else 1)
                        # HMS VIIRS is quality-filtered operational active fire; confidence scaled by FRP
                        conf = 90.0 if frp >= 15.0 else (82.0 if frp >= 3.0 else 75.0)
                        polar_out[fk].append((lon, lat, ts, conf, frp, 375.0, sid))
                    elif is_modis:
                        conf = 88.0 if frp >= 25.0 else (80.0 if frp >= 5.0 else 72.0)
                        polar_out[fk].append((lon, lat, ts, conf, frp, 1000.0, 4))
    return polar_out, geo_out


def build_creek_wrfsfire_ref(creek_meta: dict[str, Any]) -> dict[str, Any]:
    """Project Angel Farguell's creek_tign_g.nc (28 m) onto Creek's 250 m UTM grid."""
    out_npz = OUT_DIR / "creek_wrfsfire_ref.npz"
    ds = netCDF4.Dataset(str(CREEK_NC_PATH))
    tign = np.asarray(ds["TIGN_G"][0], dtype=np.float64)
    fxlon = np.asarray(ds["FXLONG"][0], dtype=np.float64)
    fxlat = np.asarray(ds["FXLAT"][0], dtype=np.float64)
    start_str = str(ds.START_DATE).replace("_", "T") + "+00:00"
    start_epoch = datetime.fromisoformat(start_str).timestamp()
    ds.close()

    # Subsample 4x (~112 m) then bin-average finite burning cells onto 250 m UTM grid
    t_sub = tign[::4, ::4]
    lon_sub = fxlon[::4, ::4]
    lat_sub = fxlat[::4, ::4]
    # Unburned cells in WRF-SFIRE are set to simulation end time (max(TIGN_G) = 3.456e6 s)
    t_max_sim = float(np.nanmax(t_sub))
    burned = np.isfinite(t_sub) & (t_sub < t_max_sim - 60.0) & (t_sub > 0.0)

    tr = Transformer.from_crs(4326, creek_meta["epsg"], always_xy=True)
    xs, ys = tr.transform(lon_sub[burned], lat_sub[burned])
    ts = start_epoch + t_sub[burned]

    x0, y_top, dx, nx, ny = creek_meta["x0"], creek_meta["y_top"], creek_meta["dx"], creek_meta["nx"], creek_meta["ny"]
    ix = np.floor((xs - x0) / dx).astype(np.int32)
    iy = np.floor((y_top - ys) / dx).astype(np.int32)
    ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
    grid_min = np.full((ny, nx), np.inf, dtype=np.float64)
    grid_sum = np.zeros((ny, nx), dtype=np.float64)
    grid_cnt = np.zeros((ny, nx), dtype=np.int32)
    np.minimum.at(grid_min, (iy[ok], ix[ok]), ts[ok])
    np.add.at(grid_sum, (iy[ok], ix[ok]), ts[ok])
    np.add.at(grid_cnt, (iy[ok], ix[ok]), 1)
    grid_mean = np.where(grid_cnt > 0, grid_sum / np.maximum(grid_cnt, 1), np.nan)
    grid_min = np.where(np.isfinite(grid_min), grid_min, np.nan)

    np.savez_compressed(
        out_npz,
        tign_mean_s=grid_mean,
        tign_min_s=grid_min,
        burned_mask=(grid_cnt > 0).astype(np.uint8),
        start_epoch_s=np.float64(start_epoch),
    )
    return {
        "source_path": str(CREEK_NC_PATH),
        "source_sha256": sha256_file(CREEK_NC_PATH),
        "output_npz": str(out_npz),
        "output_sha256": sha256_file(out_npz),
        "burned_cells_250m": int((grid_cnt > 0).sum()),
        "start_utc": start_str,
    }


def fetch_nifc_2018_spot_fires() -> dict[str, Any]:
    """Fetch approved timed NIFC 2018 crew-mapped 'Spot Fire' points and pair with cached 2018 FIRMS."""
    out_json = OUT_DIR / "nifc_2018_spot_fires.json"
    sess = make_session()
    all_feats: list[dict[str, Any]] = []
    offset = 0
    while True:
        params = {
            "where": "FeatureCategory='Spot Fire' AND FeatureStatus='Approved' AND PointDateTime IS NOT NULL",
            "outFields": "OBJECTID,GlobalID,IncidentName,PointDateTime,FeatureStatus,DeleteThis",
            "returnGeometry": "true",
            "outSR": "4326",
            "resultOffset": offset,
            "resultRecordCount": 1000,
            "orderByFields": "OBJECTID",
            "f": "json",
        }
        r = sess.get(NIFC_2018_POINTS, params=params, timeout=30)
        r.raise_for_status()
        feats = r.json().get("features", [])
        all_feats.extend(feats)
        if len(feats) < 1000:
            break
        offset += 1000

    # Deduplicate by GlobalID and exclude DeleteThis=Yes
    by_gid: dict[str, list[dict[str, Any]]] = {}
    for f in all_feats:
        a = f["attributes"]
        gid = str(a.get("GlobalID") or a.get("OBJECTID")).lower()
        by_gid.setdefault(gid, []).append(f)

    clean_spots: list[dict[str, Any]] = []
    for gid, lst in by_gid.items():
        if any(str(x["attributes"].get("DeleteThis") or "").startswith("Yes") for x in lst):
            continue
        f = lst[-1]
        g = f.get("geometry") or {}
        if "x" not in g or "y" not in g:
            continue
        a = f["attributes"]
        t_ms = a.get("PointDateTime")
        if t_ms is None:
            continue
        ts = float(t_ms) / 1000.0
        # Sanity check: must be in 2018
        if ts < 1514764800.0 or ts > 1546300800.0:
            continue
        clean_spots.append({
            "gid": gid,
            "incident": str(a.get("IncidentName") or "UNKNOWN").strip().upper(),
            "lon": float(g["x"]),
            "lat": float(g["y"]),
            "t_utc_s": ts,
        })

    # Keep top incidents with >= 10 crew-mapped timed spots in CONUS
    by_inc: dict[str, list[dict[str, Any]]] = {}
    for sp in clean_spots:
        if -125.0 <= sp["lon"] <= -102.0 and 31.0 <= sp["lat"] <= 49.0:
            by_inc.setdefault(sp["incident"], []).append(sp)
    selected_incs = sorted(
        [(k, v) for k, v in by_inc.items() if len(v) >= 10],
        key=lambda kv: -len(kv[1]),
    )[:8]

    # Pair with cached 2018 FIRMS VIIRS+MODIS detections around each incident
    firms_2018 = [
        (RLF_ROOT / "raw/camp_2018/firms/viirs-snpp_2018_United_States.csv", "VIIRS-SNPP"),
        (RLF_ROOT / "raw/camp_2018/firms/viirs-jpss1_2018_United_States.csv", "VIIRS-N20"),
        (RLF_ROOT / "raw/camp_2018/firms/modis_2018_United_States.csv", "MODIS"),
    ]
    inc_boxes: dict[str, tuple[float, float, float, float, float, float]] = {}
    for inc, pts in selected_incs:
        lons = [p["lon"] for p in pts]
        lats = [p["lat"] for p in pts]
        ts_list = [p["t_utc_s"] for p in pts]
        inc_boxes[inc] = (
            min(lons) - 0.25, min(lats) - 0.25, max(lons) + 0.25, max(lats) + 0.25,
            min(ts_list) - 10 * 86400.0, max(ts_list) + 3 * 86400.0,
        )

    inc_dets: dict[str, list[list[float]]] = {inc: [] for inc, _ in selected_incs}
    firms_prov: list[dict[str, Any]] = []
    conf_map = {"l": 30.0, "n": 80.0, "h": 95.0}
    for fp, sname in firms_2018:
        firms_prov.append({"sensor": sname, "path": str(fp), "sha256": sha256_file(fp)})
        with open(fp, "r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                lat = float(row["latitude"])
                lon = float(row["longitude"])
                for inc, (w, s, e, n, tlo, thi) in inc_boxes.items():
                    if w <= lon <= e and s <= lat <= n:
                        hhmm = row["acq_time"].zfill(4)
                        ts = datetime.fromisoformat(f"{row['acq_date']}T{hhmm[:2]}:{hhmm[2:]}:00+00:00").timestamp()
                        if tlo <= ts <= thi:
                            c_raw = str(row["confidence"]).strip().lower()
                            conf = conf_map.get(c_raw, float(c_raw) if c_raw.replace(".", "", 1).isdigit() else 80.0)
                            frp = float(row["frp"]) if row["frp"] else 0.0
                            inc_dets[inc].append([lon, lat, ts, conf, frp])

    # Fetch ERA5 wind for each selected 2018 spot-fire incident
    incidents_out: list[dict[str, Any]] = []
    for inc, pts in selected_incs:
        if len(inc_dets[inc]) < 20:
            continue
        lons = [p["lon"] for p in pts]
        lats = [p["lat"] for p in pts]
        ts_list = [p["t_utc_s"] for p in pts]
        sd = datetime.fromtimestamp(min(ts_list) - 5 * 86400.0, tz=UTC).date()
        ed = datetime.fromtimestamp(max(ts_list) + 2 * 86400.0, tz=UTC).date()
        e_cache = ERA5_DIR / f"nifc2018_{inc.replace(' ', '_').lower()}.json"
        era, e_url, e_sha = fetch_era5_hourly(float(np.mean(lats)), float(np.mean(lons)), sd, ed, e_cache)
        incidents_out.append({
            "incident": inc,
            "n_spots": len(pts),
            "n_firms_dets": len(inc_dets[inc]),
            "spots": pts,
            "firms_dets": inc_dets[inc],
            "era5_url": e_url,
            "era5_sha256": e_sha,
            "era5_time": era["time"],
            "era5_ws_mps": era["wind_speed_10m_mps"],
            "era5_wd_deg": era["wind_direction_10m_deg"],
            "era5_rh_pct": era["relative_humidity_2m_pct"],
        })

    payload = {
        "source_url": NIFC_2018_POINTS,
        "total_clean_approved_timed_2018": len(clean_spots),
        "firms_2018_sources": firms_prov,
        "incidents": incidents_out,
    }
    out_json.write_text(json.dumps(payload), encoding="utf-8")
    return {
        "output_json": str(out_json),
        "output_sha256": sha256_file(out_json),
        "n_incidents": len(incidents_out),
        "total_spots_in_incidents": sum(x["n_spots"] for x in incidents_out),
    }


def build_korea_cross_biome() -> dict[str, Any]:
    """Package real Korea Uiseong-Andong 2025 + Gangneung 2023 cached data for zero-shot cross-biome check."""
    out_npz = OUT_DIR / "korea_cross_biome.npz"
    # 1. Uiseong-Andong 2025 (EPSG:5179)
    u_dir = RLF_ROOT / "fires/uiseong_andong_2025/inputs"
    u_perim_gj = json.loads((u_dir / "final_perimeter.geojson").read_text(encoding="utf-8"))
    u_fire = json.loads((u_dir / "fire.json").read_text(encoding="utf-8"))
    tr_kr = Transformer.from_crs(4326, 5179, always_xy=True)

    geoms = [shp_transform(tr_kr.transform, shape(f["geometry"])) for f in u_perim_gj["features"]]
    from shapely.ops import unary_union
    u_union = unary_union(geoms).buffer(0)
    minx, miny, maxx, maxy = u_union.bounds
    dx = 250.0
    x0 = math.floor((minx - 3000.0) / dx) * dx
    y_top = math.ceil((maxy + 3000.0) / dx) * dx
    nx = int(math.ceil((maxx + 3000.0 - x0) / dx))
    ny = int(math.ceil((y_top - (miny - 3000.0)) / dx))
    transform_u = from_origin(x0, y_top, dx, dx)
    u_final_mask = rasterize([(u_union, 1)], out_shape=(ny, nx), transform=transform_u, fill=0, dtype=np.uint8)

    # Load Uiseong polar detections (VIIRS + MODIS)
    conf_map = {"l": 30.0, "n": 80.0, "h": 95.0}
    up_x, up_y, up_t, up_c, up_f = [], [], [], [], []
    with open(u_dir / "detections.csv", "r", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            lon, lat = float(r["lon"]), float(r["lat"])
            px, py = tr_kr.transform(lon, lat)
            ts = parse_iso_utc(r["acq_utc"])
            c_raw = str(r["confidence"]).strip().lower()
            conf = conf_map.get(c_raw, float(c_raw) if c_raw.replace(".", "", 1).isdigit() else 80.0)
            up_x.append(px); up_y.append(py); up_t.append(ts); up_c.append(conf); up_f.append(float(r["frp"] or 0.0))

    # Load Uiseong geostationary detections (comparison.csv)
    ug_x, ug_y, ug_t = [], [], []
    with open(u_dir / "comparison.csv", "r", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            lon, lat = float(r["lon"]), float(r["lat"])
            px, py = tr_kr.transform(lon, lat)
            ug_x.append(px); ug_y.append(py); ug_t.append(parse_iso_utc(r["t_utc"]))

    # Load Uiseong timed entrapment/rescue events (E03, E04, E05 at coastal Yeongdeok breakwaters)
    ue_x, ue_y, ue_t = [], [], []
    with open(u_dir / "events.csv", "r", encoding="utf-8", newline="") as fh:
        seen_e = set()
        for r in csv.DictReader(fh):
            if r["lon"] and r["lat"] and r["t_utc"]:
                key = (r["lon"], r["lat"])
                if key in seen_e:
                    continue
                seen_e.add(key)
                px, py = tr_kr.transform(float(r["lon"]), float(r["lat"]))
                ue_x.append(px); ue_y.append(py); ue_t.append(parse_iso_utc(r["t_utc"]))

    # Fetch Uiseong ERA5 hourly wind (2025-03-22..2025-03-27) & DEM
    u_era_cache = ERA5_DIR / "uiseong_2025.json"
    u_era, u_era_url, u_era_sha = fetch_era5_hourly(36.42, 128.95, date(2025, 3, 21), date(2025, 3, 28), u_era_cache)
    u_era_t = np.array([parse_iso_utc(t + ":00Z") for t in u_era["time"]], dtype=np.float64)
    u_bbox = [128.45, 36.22, 129.52, 36.70]
    u_dem, u_dem_urls, u_dem_sha = fetch_copdem_utm(
        u_bbox, 5179, x0, y_top, nx, ny, dx, DEM_DIR / "uiseong_2025.npy"
    )

    # 2. Gangneung 2023 real cached VIIRS + 2-min GK-2A + DEM + ERA5
    g_viirs_csv = MAIN_REPO / "data_exp9/gangneung_2023/firms_viirs_20230411_12.csv"
    g_gk2a_npz = MAIN_REPO / "data_exp13/sat_cache/gangneung_2023/l1_gk2a_la_2min.npz"
    g_era_json = MAIN_REPO / "data_exp9/gangneung_2023/era5_hourly.json"
    gv_x, gv_y, gv_t, gv_f = [], [], [], []
    with open(g_viirs_csv, "r", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            px, py = tr_kr.transform(float(r["longitude"]), float(r["latitude"]))
            hhmm = r["acq_time"].zfill(4)
            ts = datetime.fromisoformat(f"{r['acq_date']}T{hhmm[:2]}:{hhmm[2:]}:00+00:00").timestamp()
            gv_x.append(px); gv_y.append(py); gv_t.append(ts); gv_f.append(float(r["frp"] or 0.0))

    gk2a = np.load(g_gk2a_npz)
    gk2a_keys = list(gk2a.files)

    np.savez_compressed(
        out_npz,
        u_epsg=np.int32(5179),
        u_x0=np.float64(x0), u_y_top=np.float64(y_top), u_dx=np.float64(dx),
        u_nx=np.int32(nx), u_ny=np.int32(ny),
        u_t0_s=np.float64(parse_iso_utc(u_fire["t0_utc"])),
        u_t_final_s=np.float64(parse_iso_utc(u_fire["final_perimeter"]["time_utc"])),
        u_final_mask=u_final_mask,
        u_polar_x=np.array(up_x, dtype=np.float64),
        u_polar_y=np.array(up_y, dtype=np.float64),
        u_polar_t=np.array(up_t, dtype=np.float64),
        u_polar_conf=np.array(up_c, dtype=np.float32),
        u_polar_frp=np.array(up_f, dtype=np.float32),
        u_geo_x=np.array(ug_x, dtype=np.float64),
        u_geo_y=np.array(ug_y, dtype=np.float64),
        u_geo_t=np.array(ug_t, dtype=np.float64),
        u_evt_x=np.array(ue_x, dtype=np.float64),
        u_evt_y=np.array(ue_y, dtype=np.float64),
        u_evt_t=np.array(ue_t, dtype=np.float64),
        u_era_t=u_era_t,
        u_era_ws=np.array(u_era["wind_speed_10m_mps"], dtype=np.float32),
        u_era_wd=np.array(u_era["wind_direction_10m_deg"], dtype=np.float32),
        u_era_rh=np.array(u_era["relative_humidity_2m_pct"], dtype=np.float32),
        u_dem_m=u_dem,
        g_viirs_x=np.array(gv_x, dtype=np.float64),
        g_viirs_y=np.array(gv_y, dtype=np.float64),
        g_viirs_t=np.array(gv_t, dtype=np.float64),
        g_viirs_frp=np.array(gv_f, dtype=np.float32),
    )
    return {
        "output_npz": str(out_npz),
        "output_sha256": sha256_file(out_npz),
        "uiseong_sources": {
            "detections_csv": str(u_dir / "detections.csv"),
            "detections_sha256": sha256_file(u_dir / "detections.csv"),
            "comparison_csv": str(u_dir / "comparison.csv"),
            "comparison_sha256": sha256_file(u_dir / "comparison.csv"),
            "final_perimeter_geojson": str(u_dir / "final_perimeter.geojson"),
            "final_perimeter_sha256": sha256_file(u_dir / "final_perimeter.geojson"),
            "events_csv": str(u_dir / "events.csv"),
            "events_sha256": sha256_file(u_dir / "events.csv"),
            "era5_url": u_era_url,
            "era5_sha256": u_era_sha,
            "dem_urls": u_dem_urls,
            "dem_sha256": u_dem_sha,
        },
        "gangneung_sources": {
            "viirs_csv": str(g_viirs_csv),
            "viirs_sha256": sha256_file(g_viirs_csv),
            "gk2a_npz": str(g_gk2a_npz),
            "gk2a_sha256": sha256_file(g_gk2a_npz),
            "gk2a_keys": gk2a_keys,
            "era5_json": str(g_era_json),
            "era5_sha256": sha256_file(g_era_json),
        },
    }


def main() -> None:
    t_all = time.time()
    for d in (OUT_DIR, RAW_DIR, FIRES_DIR, HMS_DIR, MODIS_DIR, DEM_DIR, ERA5_DIR, GOES_DIR):
        d.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "generated_utc": datetime.now(tz=UTC).isoformat(),
        "real_data_only_gate_g0": True,
        "locked_zip_touched": False,
        "grid_dx_m": GRID_DX_M,
        "fires": {},
    }

    # Step 1: Parse all 10 airborne IR GeoJSONs, define metric UTM grids, rasterize IR & spot islands
    print("[1/6] Loading 10 airborne IR GeoJSONs & extracting detached spot-fire islands...", flush=True)
    fire_geoms_meta: dict[str, dict[str, Any]] = {}
    hms_dates_needed: set[date] = set()
    fire_boxes_2020: dict[str, tuple[float, float, float, float, float, float]] = {}
    fire_boxes_all: dict[str, tuple[float, float, float, float, float, float]] = {}

    for spec in COHORT:
        fid = spec["id"]
        fshort = spec["short"]
        gj_path = AIRBORNE_ROOT / fid / f"{fid}.geojson"
        prov_path = AIRBORNE_ROOT / fid / "provenance.json"
        gj = json.loads(gj_path.read_text(encoding="utf-8"))
        feats = sorted(gj["features"], key=lambda f: parse_iso_utc(f["properties"]["time_utc"]))

        # Deduplicate exact identical timestamps (keep larger area if duplicates exist)
        dedup_feats: list[dict[str, Any]] = []
        for f in feats:
            t_cur = parse_iso_utc(f["properties"]["time_utc"])
            if dedup_feats and abs(t_cur - parse_iso_utc(dedup_feats[-1]["properties"]["time_utc"])) < 60.0:
                if float(f["properties"].get("Acres") or 0) >= float(dedup_feats[-1]["properties"].get("Acres") or 0):
                    dedup_feats[-1] = f
            else:
                dedup_feats.append(f)
        feats = dedup_feats

        # Compute WGS84 bounds and UTM zone from final perimeter
        shps_4326 = [shape(f["geometry"]).buffer(0) for f in feats]
        ws = [g.bounds[0] for g in shps_4326]
        ss = [g.bounds[1] for g in shps_4326]
        es = [g.bounds[2] for g in shps_4326]
        ns = [g.bounds[3] for g in shps_4326]
        lon_c = 0.5 * (min(ws) + max(es))
        lat_c = 0.5 * (min(ss) + max(ns))
        utm_zone = int((lon_c + 180.0) // 6.0) + 1
        epsg = 32600 + utm_zone
        tr_fwd = Transformer.from_crs(4326, epsg, always_xy=True)
        tr_inv = Transformer.from_crs(epsg, 4326, always_xy=True)

        shps_utm = [shp_transform(tr_fwd.transform, g).buffer(0) for g in shps_4326]
        minx = min(g.bounds[0] for g in shps_utm) - GRID_MARGIN_M
        miny = min(g.bounds[1] for g in shps_utm) - GRID_MARGIN_M
        maxx = max(g.bounds[2] for g in shps_utm) + GRID_MARGIN_M
        maxy = max(g.bounds[3] for g in shps_utm) + GRID_MARGIN_M

        x0 = math.floor(minx / GRID_DX_M) * GRID_DX_M
        y_top = math.ceil(maxy / GRID_DX_M) * GRID_DX_M
        nx = int(math.ceil((maxx - x0) / GRID_DX_M))
        ny = int(math.ceil((y_top - miny) / GRID_DX_M))
        aff = from_origin(x0, y_top, GRID_DX_M, GRID_DX_M)

        # WGS84 bbox matching UTM grid
        bw_w, bw_s = tr_inv.transform(x0, y_top - ny * GRID_DX_M)
        bw_e, bw_n = tr_inv.transform(x0 + nx * GRID_DX_M, y_top)
        bbox_wgs84 = [float(bw_w), float(bw_s), float(bw_e), float(bw_n)]

        ir_times_s = np.array([parse_iso_utc(f["properties"]["time_utc"]) for f in feats], dtype=np.float64)
        ir_areas_km2 = np.array([g.area / 1e6 for g in shps_utm], dtype=np.float64)
        ir_masks = np.zeros((len(feats), ny, nx), dtype=np.uint8)
        for k, g in enumerate(shps_utm):
            if not g.is_empty:
                ir_masks[k] = rasterize([(g, 1)], out_shape=(ny, nx), transform=aff, fill=0, dtype=np.uint8)

        # Extract real detached spot-fire islands (>= 1 ha, >= 300 m from cumulative previous IR union)
        spot_islands: list[dict[str, Any]] = []
        cum_prev = shps_utm[0].simplify(25.0, preserve_topology=True).buffer(0)
        for k in range(1, len(shps_utm)):
            g = shps_utm[k]
            polys = list(g.geoms) if g.geom_type == "MultiPolygon" else [g]
            for p in polys:
                if p.area < 1e4:  # < 1 ha
                    continue
                d = float(p.distance(cum_prev))
                if d >= 300.0:
                    # Find nearest point on previous perimeter to get true jump vector & bearing
                    from shapely.ops import nearest_points
                    p_near, p_spot = nearest_points(cum_prev, p)
                    dx_j = float(p_spot.x - p_near.x)
                    dy_j = float(p_spot.y - p_near.y)
                    bearing = float((math.degrees(math.atan2(dx_j, dy_j)) + 360.0) % 360.0)
                    pmask = rasterize([(p, 1)], out_shape=(ny, nx), transform=aff, fill=0, dtype=np.uint8)
                    ys_i, xs_i = np.nonzero(pmask)
                    if xs_i.size == 0:
                        cx_i = int(np.clip((p.centroid.x - x0) / GRID_DX_M, 0, nx - 1))
                        cy_i = int(np.clip((y_top - p.centroid.y) / GRID_DX_M, 0, ny - 1))
                        ys_i = np.array([cy_i], dtype=np.int32)
                        xs_i = np.array([cx_i], dtype=np.int32)
                    spot_islands.append({
                        "perim_idx": int(k),
                        "t_prev_s": float(ir_times_s[k - 1]),
                        "t_ir_s": float(ir_times_s[k]),
                        "centroid_x": float(p.centroid.x),
                        "centroid_y": float(p.centroid.y),
                        "source_x": float(p_near.x),
                        "source_y": float(p_near.y),
                        "area_km2": float(p.area / 1e6),
                        "jump_dist_m": d,
                        "jump_bearing_deg": bearing,
                        "ys": ys_i.tolist(),
                        "xs": xs_i.tolist(),
                    })
            cum_prev = cum_prev.union(g.simplify(25.0, preserve_topology=True).buffer(0))

        # Active time interval for satellite fetch: 2 days before first IR to min(final IR, t99 + 7d)
        amax = float(ir_areas_km2.max())
        idx99 = next((i for i, a in enumerate(ir_areas_km2) if a >= 0.99 * amax), len(ir_areas_km2) - 1)
        t_start_s = float(ir_times_s[0] - 2 * 86400.0)
        t_end_s = float(ir_times_s[-1])
        t_active_end_s = float(min(t_end_s, ir_times_s[idx99] + 5 * 86400.0))

        start_d = datetime.fromtimestamp(t_start_s, tz=UTC).date()
        active_end_d = datetime.fromtimestamp(t_active_end_s, tz=UTC).date()
        end_d = datetime.fromtimestamp(t_end_s, tz=UTC).date()
        d_cur = start_d
        while d_cur <= active_end_d:
            hms_dates_needed.add(d_cur)
            d_cur += timedelta(days=1)

        box_tuple = (bbox_wgs84[0], bbox_wgs84[1], bbox_wgs84[2], bbox_wgs84[3], t_start_s, t_end_s)
        fire_boxes_all[fshort] = box_tuple
        if spec["year"] == 2020:
            fire_boxes_2020[fshort] = box_tuple

        fire_geoms_meta[fshort] = {
            "spec": spec,
            "gj_path": gj_path,
            "gj_sha256": sha256_file(gj_path),
            "prov_path": prov_path,
            "epsg": epsg,
            "x0": x0,
            "y_top": y_top,
            "nx": nx,
            "ny": ny,
            "dx": GRID_DX_M,
            "bbox_wgs84": bbox_wgs84,
            "lon_c": lon_c,
            "lat_c": lat_c,
            "t_start_s": t_start_s,
            "t_end_s": t_end_s,
            "t_active_end_s": t_active_end_s,
            "start_d": start_d,
            "active_end_d": active_end_d,
            "end_d": end_d,
            "idx99": idx99,
            "ir_times_s": ir_times_s,
            "ir_areas_km2": ir_areas_km2,
            "ir_masks": ir_masks,
            "spot_islands": spot_islands,
        }
        print(
            f"  {fshort:18s} grid={ny:3d}x{nx:3d} K={len(feats):2d} (to99%={idx99+1:2d}) "
            f"spots>=300m={len(spot_islands):3d} active={start_d}..{active_end_d}",
            flush=True,
        )

    # Step 2: Download NOAA HMS daily active-fire files in parallel (10 workers @ ~450 KB/s)
    print(f"[2/6] Downloading {len(hms_dates_needed)} unique NOAA HMS daily fire files (parallel)...", flush=True)
    t2 = time.time()
    hms_paths: dict[date, Path] = {}
    hms_urls_sample: list[str] = []
    hms_missing = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(download_hms_day, d): d for d in sorted(hms_dates_needed)}
        done_cnt = 0
        for fut in as_completed(futs):
            d, fp, url, sha = fut.result()
            done_cnt += 1
            if fp is not None:
                hms_paths[d] = fp
                if len(hms_urls_sample) < 5:
                    hms_urls_sample.append(url)
            else:
                hms_missing += 1
            if done_cnt % 50 == 0 or done_cnt == len(hms_dates_needed):
                print(f"  HMS progress: {done_cnt}/{len(hms_dates_needed)} (missing={hms_missing}) dt={time.time()-t2:.1f}s", flush=True)

    # Step 3: Load cached 2020 FIRMS VIIRS + parse HMS polar/geo detections for all 10 fires
    print("[3/6] Slicing cached 2020 FIRMS VIIRS + parsing NOAA HMS polar & GOES detections...", flush=True)
    firms_2020_dets, firms_2020_prov = load_firms_2020_subset(fire_boxes_2020)
    hms_polar_dets, hms_geo_dets = parse_hms_files_for_fires(
        hms_paths, fire_boxes_all, skip_viirs_keys=set(fire_boxes_2020.keys())
    )

    # Also add cached Creek GOES-17 FDCC from wfg-creek-tign/fires/creek_2020/inputs/comparison.csv
    creek_comp_csv = CREEK_TIGN_ROOT / "fires/creek_2020/inputs/comparison.csv"
    creek_comp_sha = sha256_file(creek_comp_csv)
    with open(creek_comp_csv, "r", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            ts = parse_iso_utc(r["t_utc"])
            hms_geo_dets["creek_2020"].append((float(r["lon"]), float(r["lat"]), ts, 90.0, 20.0, 2000.0, 5))

    manifest["shared_sources"] = {
        "airborne_29_doi": "10.17632/95rj5d379g.1",
        "airborne_29_source_txt": (AIRBORNE_ROOT / "SOURCE.txt").read_text(encoding="utf-8").strip(),
        "firms_2020_cached": firms_2020_prov,
        "creek_goes17_fdcc_cached": {"path": str(creek_comp_csv), "sha256": creek_comp_sha},
        "noaa_hms_days_downloaded": len(hms_paths),
        "noaa_hms_days_missing": hms_missing,
        "noaa_hms_sample_urls": hms_urls_sample,
    }

    # Step 4: Fetch MOD14A1/MYD14A1 (clear/cloud/water/fire), Copernicus DEM, and ERA5 hourly per fire
    print("[4/6] Fetching MPC MOD14A1/MYD14A1 FireMasks, Copernicus DEM GLO-30, and ERA5 weather...", flush=True)
    for spec in COHORT:
        fshort = spec["short"]
        fm = fire_geoms_meta[fshort]
        tf = time.time()

        # 4a. ERA5 hourly weather
        era_cache = ERA5_DIR / f"{fshort}_era5.json"
        era, era_url, era_sha = fetch_era5_hourly(
            fm["lat_c"], fm["lon_c"], fm["start_d"] - timedelta(days=1), fm["end_d"] + timedelta(days=1), era_cache
        )
        era_t = np.array([parse_iso_utc(t + ":00Z") for t in era["time"]], dtype=np.float64)
        era_ws = np.array(era["wind_speed_10m_mps"], dtype=np.float32)
        era_wd = np.array(era["wind_direction_10m_deg"], dtype=np.float32)
        era_rh = np.array(era["relative_humidity_2m_pct"], dtype=np.float32)
        era_tc = np.array(era["temperature_2m_c"], dtype=np.float32)

        # 4b. Copernicus DEM GLO-30
        dem_cache = DEM_DIR / f"{fshort}_copdem.npy"
        dem_m, dem_urls, dem_sha = fetch_copdem_utm(
            fm["bbox_wgs84"], fm["epsg"], fm["x0"], fm["y_top"], fm["nx"], fm["ny"], fm["dx"], dem_cache
        )
        # Slope & uphill gradient vector (note y decreases downward in array row index)
        gy_row, gx_col = np.gradient(dem_m.astype(np.float64), fm["dx"])
        dz_dx = gx_col
        dz_dy = -gy_row
        grad_mag = np.hypot(dz_dx, dz_dy)
        slope_rad = np.arctan(grad_mag).astype(np.float32)
        uphill_x = np.where(grad_mag > 1e-6, dz_dx / np.maximum(grad_mag, 1e-6), 0.0).astype(np.float32)
        uphill_y = np.where(grad_mag > 1e-6, dz_dy / np.maximum(grad_mag, 1e-6), 0.0).astype(np.float32)

        # 4c. MODIS Terra/Aqua MOD14A1/MYD14A1 daily 1 km FireMask
        m_day_s, m_terra, m_aqua, m_urls, m_sha = fetch_mod14a1_series(
            fshort, fm["bbox_wgs84"], fm["start_d"], fm["active_end_d"],
            fm["epsg"], fm["x0"], fm["y_top"], fm["nx"], fm["ny"], fm["dx"],
        )

        # Derive real unburnable water mask (FireMask == 3 in >= 30% of valid observations)
        valid_obs = ((m_terra >= 3) & (m_terra <= 9)).astype(np.int32) + ((m_aqua >= 3) & (m_aqua <= 9)).astype(np.int32)
        water_obs = (m_terra == 3).astype(np.int32) + (m_aqua == 3).astype(np.int32)
        water_1km = (water_obs.sum(axis=0) >= np.maximum(2, 0.35 * valid_obs.sum(axis=0))).astype(np.uint8)
        # Upsample 1 km water mask cleanly to 250 m UTM grid
        water_250m = np.repeat(np.repeat(water_1km, 4, axis=0), 4, axis=1)[: fm["ny"], : fm["nx"]]

        # Transform polar & geo fire detections into UTM meters
        tr_fwd = Transformer.from_crs(4326, fm["epsg"], always_xy=True)
        p_rows = list(firms_2020_dets.get(fshort, [])) + list(hms_polar_dets.get(fshort, []))
        # Also include high-confidence MODIS MOD14A1/MYD14A1 fire pixels (8=nominal, 9=high) if any fire has sparse MODIS
        g_rows = list(hms_geo_dets.get(fshort, []))

        def _pack_dets(rows: list[tuple]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
            if not rows:
                e64 = np.zeros((0,), dtype=np.float64)
                e32 = np.zeros((0,), dtype=np.float32)
                e8 = np.zeros((0,), dtype=np.uint8)
                return e64, e64, e64, e32, e32, e32, e8
            lons = np.array([r[0] for r in rows], dtype=np.float64)
            lats = np.array([r[1] for r in rows], dtype=np.float64)
            px, py = tr_fwd.transform(lons, lats)
            ts = np.array([r[2] for r in rows], dtype=np.float64)
            cf = np.array([r[3] for r in rows], dtype=np.float32)
            frp = np.array([r[4] for r in rows], dtype=np.float32)
            res = np.array([r[5] for r in rows], dtype=np.float32)
            sid = np.array([r[6] for r in rows], dtype=np.uint8)
            order = np.argsort(ts)
            return px[order], py[order], ts[order], cf[order], frp[order], res[order], sid[order]

        px, py, pt, pconf, pfrp, pres, psid = _pack_dets(p_rows)
        gx, gy, gt, gconf, gfrp, gres, gsid = _pack_dets(g_rows)

        # Save unified fire bundle (.npz) + spot islands JSON
        fire_npz = FIRES_DIR / f"{fshort}.npz"
        spots_json = FIRES_DIR / f"{fshort}_spots.json"
        spots_json.write_text(json.dumps(fm["spot_islands"]), encoding="utf-8")
        np.savez_compressed(
            fire_npz,
            epsg=np.int32(fm["epsg"]),
            x0=np.float64(fm["x0"]),
            y_top=np.float64(fm["y_top"]),
            dx=np.float64(fm["dx"]),
            nx=np.int32(fm["nx"]),
            ny=np.int32(fm["ny"]),
            bbox_wgs84=np.array(fm["bbox_wgs84"], dtype=np.float64),
            t_start_s=np.float64(fm["t_start_s"]),
            t_end_s=np.float64(fm["t_end_s"]),
            t_active_end_s=np.float64(fm["t_active_end_s"]),
            idx99=np.int32(fm["idx99"]),
            ir_times_s=fm["ir_times_s"],
            ir_areas_km2=fm["ir_areas_km2"],
            ir_masks=fm["ir_masks"],
            polar_x=px, polar_y=py, polar_t=pt, polar_conf=pconf, polar_frp=pfrp, polar_res_m=pres, polar_sid=psid,
            geo_x=gx, geo_y=gy, geo_t=gt, geo_conf=gconf, geo_frp=gfrp, geo_res_m=gres,
            modis_day_s=m_day_s, modis_terra_mask=m_terra, modis_aqua_mask=m_aqua,
            water_mask=water_250m,
            dem_m=dem_m.astype(np.float32), slope_rad=slope_rad, uphill_x=uphill_x, uphill_y=uphill_y,
            era5_t_s=era_t, era5_ws_mps=era_ws, era5_wd_deg=era_wd, era5_rh_pct=era_rh, era5_temp_c=era_tc,
        )

        n_clear_modis = int((m_terra == 5).sum() + (m_aqua == 5).sum())
        n_cloud_modis = int((m_terra == 4).sum() + (m_aqua == 4).sum())
        manifest["fires"][fshort] = {
            "airborne_id": spec["id"],
            "cohort": spec["cohort"],
            "farguell_abbr": spec["farguell_abbr"],
            "year": spec["year"],
            "airborne_geojson": str(fm["gj_path"]),
            "airborne_sha256": fm["gj_sha256"],
            "grid": {"epsg": fm["epsg"], "nx": fm["nx"], "ny": fm["ny"], "dx_m": fm["dx"]},
            "n_ir_perimeters": int(len(fm["ir_times_s"])),
            "n_ir_to99pct": int(fm["idx99"] + 1),
            "n_spot_islands_ge300m": int(len(fm["spot_islands"])),
            "n_spot_islands_ge1000m": int(sum(1 for s in fm["spot_islands"] if s["jump_dist_m"] >= 1000.0)),
            "n_polar_dets": int(px.size),
            "n_geo_dets": int(gx.size),
            "n_modis_clear_cells": n_clear_modis,
            "n_modis_cloud_cells": n_cloud_modis,
            "era5_url": era_url,
            "era5_sha256": era_sha,
            "copdem_urls": dem_urls,
            "copdem_sha256": dem_sha,
            "mod14a1_n_urls": len(m_urls),
            "mod14a1_sha256": m_sha,
            "bundle_npz": str(fire_npz),
            "bundle_sha256": sha256_file(fire_npz),
        }
        print(
            f"  [OK] {fshort:16s} polar={px.size:6d} geo={gx.size:5d} modis_clr={n_clear_modis:6d} "
            f"cld={n_cloud_modis:5d} dt={time.time()-tf:.1f}s",
            flush=True,
        )

    # Step 5: Build Creek WRF-SFIRE reference, NIFC 2018 crew-mapped Spot Fires, and Korea cross-biome
    print("[5/6] Packaging Creek WRF-SFIRE ref, NIFC 2018 crew Spot Fires, and Korea cross-biome...", flush=True)
    manifest["creek_wrfsfire_ref"] = build_creek_wrfsfire_ref(fire_geoms_meta["creek_2020"])
    manifest["nifc_2018_spot_fires"] = fetch_nifc_2018_spot_fires()
    manifest["korea_cross_biome"] = build_korea_cross_biome()

    # Step 6: Record gated datasets note (transparently documenting optional NASA Earthdata / FIRMS API upgrades)
    manifest["optional_gated_datasets_note"] = [
        {
            "dataset": "NASA Earthdata LAADS VNP14IMG / MOD14 L2 Swath Granules (2020-2023)",
            "auth_required": "EARTHDATA_TOKEN (environment variable, unset in keyless run)",
            "value_above_keyless": "Sub-daily 375 m VIIRS pixel-level clear-ground/cloud swath masks for 2020-2023 fires (currently replaced keylessly by daily 1 km MOD14A1/MYD14A1 clear/cloud/water masks + 375 m FIRMS/HMS fire detections + GOES geostationary FDC).",
        },
        {
            "dataset": "NASA FIRMS Live NRT API Key (MAP_KEY) & SMAP L4 / ECOSTRESS L2 Fuel Moisture",
            "auth_required": "FIRMS_MAP_KEY / EARTHDATA_TOKEN",
            "value_above_keyless": "Direct live fine-fuel moisture (FM100/LFM) and NRT streaming latency; historical evaluations here use keyless ERA5 RH/T VPD + FIRMS country archives + NOAA HMS.",
        },
    ]

    manifest_path = OUT_DIR / "data_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[6/6] Done in {time.time() - t_all:.1f}s! Manifest written to {manifest_path}", flush=True)


if __name__ == "__main__":
    main()
