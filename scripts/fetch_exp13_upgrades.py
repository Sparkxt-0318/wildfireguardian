#!/usr/bin/env python3
"""Experiment 13 Step 0: Public Data Upgrades & Portable Cloud Bundle Packager.

Reuses the repository's verified fetchers (`src/real_demographics_us.py`,
`src/exp9_common.py`, `results_sat_ablation/scripts/fetch_sat_layers.py`, and
`results_sat_ablation/scripts/fetch_l1_fast_geo.py`) to materialize strictly causal
Step 0 upgrades under `data_exp13/` without modifying any frozen directory:
  1. Lahaina 2023 (`lahaina_2023`, HI):
     - Maui County (`STATE='15', COUNTY='009'`) 2020 TIGERweb Census tract GeoJSON polygons
     - US Census ACS 5-year tract tables (`B01001`, `B18101`, `B25044`) mapped onto
       Lahaina's 42 origins (`data_exp13/lahaina_2023/lahaina_2023_demographics_mapped.json`)
  2. Palisades 2025 (`palisades_2025`, CA):
     - 5-min GOES-18 ABI `C07/C14` brightness-temperature patches (`l1_goes18_radc_5min.npz`)
     - Hourly 3x3 ERA5-Land moisture/wind grid (`l2_era5_hourly.npz`) + pre-fire MODIS
       `MOD09A1` NDII (`l2_modis_ndii.npz`)
  3. Uljin-Samcheok 2022 (`uljin_samcheok_2022`, KR) & Gangneung 2023 (`gangneung_2023`, KR):
     - 30 m Copernicus DEM GLO-30 (`base_copdem30.npz`)
     - Korea GK-2A AMI L1B LA (`sw038` + `ir105`) regional geostationary scans
       (`l1_gk2a_la_2min.npz`) via `s3_list` + `gk2a_read_tbb`
     - Hourly ERA5-Land moisture/wind grid (`l2_era5_hourly.npz`) + pre-fire MODIS
       `MOD09A1` NDII (`l2_modis_ndii.npz`)
  4. Optional `--stage-cloud-bundle`:
     - Copies required read-only sibling datasets on macOS into `data_exp13/cloud_stage/`
       for 100% self-contained execution on Ubuntu 24.04 GCP Spot VMs.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import shutil
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.exp9_common import http_get_bytes, save_json, sha256_file, utc_now_iso  # noqa: E402
from src.real_demographics_us import (  # noqa: E402
    TIGERWEB_2020_TRACTS,
    fetch_acs_latest_censusreporter_tracts,
    map_census_to_origins,
)

DATA_EXP13 = ROOT / "data_exp13"
SAT_CACHE_EXP13 = DATA_EXP13 / "sat_cache"
GEO_TMP_EXP13 = DATA_EXP13 / "geo_tmp"
CLOUD_STAGE_DIR = DATA_EXP13 / "cloud_stage"
UTC = timezone.utc

STEP0_SAT_SPECS: dict[str, dict[str, Any]] = {
    "palisades_2025": {
        "bbox": [-118.68, 34.00, -118.42, 34.16],
        "t0_utc": "2025-01-07T18:23:00Z",
        "era5_dates": ("2025-01-07", "2025-01-09"),
        "era5_grid": (3, 3),
        "modis_dt": "2024-12-05T00:00:00Z/2025-01-06T23:59:59Z",
        "goes_dt": "2025-01-07T17:30:00Z/2025-01-08T07:00:00Z",
        "goes_sat": "G18",
        "need_copdem": False,
        "s1_shape": (480, 620),
    },
    "uljin_samcheok_2022": {
        "bbox": [129.00, 36.92, 129.46, 37.65],
        "t0_utc": "2022-03-04T02:17:00Z",
        "era5_dates": ("2022-03-04", "2022-03-06"),
        "era5_grid": (4, 3),
        "modis_dt": "2022-02-01T00:00:00Z/2022-03-03T23:59:59Z",
        "gk2a_start_utc": "2022-03-04T01:30:00Z",
        "gk2a_end_utc": "2022-03-05T03:00:00Z",
        "need_copdem": True,
        "s1_shape": (960, 560),
    },
    "gangneung_2023": {
        "bbox": [128.82, 37.73, 128.95, 37.85],
        "t0_utc": "2023-04-10T23:30:00Z",
        "era5_dates": ("2023-04-10", "2023-04-12"),
        "era5_grid": (3, 3),
        "modis_dt": "2023-03-10T00:00:00Z/2023-04-10T23:00:00Z",
        "gk2a_start_utc": "2023-04-10T22:30:00Z",
        "gk2a_end_utc": "2023-04-11T08:00:00Z",
        "need_copdem": True,
        "s1_shape": (450, 390),
    },
}


def _load_repo_script(mod_name: str, rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. Lahaina 2023 US Census TIGERweb + ACS 5-Year Tract Overlay
# ---------------------------------------------------------------------------

def fetch_maui_tigerweb_2020_geojson(cache_geojson: Path) -> dict[str, Any]:
    """Fetch official 2020 Census tract polygons + POP100/HU100 for Maui County (15009)
    directly from `TIGERWEB_2020_TRACTS` as EPSG:4326 GeoJSON."""
    if cache_geojson.exists() and cache_geojson.stat().st_size > 1000:
        gj = json.loads(cache_geojson.read_text(encoding="utf-8"))
        return {
            "geojson": gj,
            "provenance": {
                "path": str(cache_geojson),
                "cached": True,
                "sha256": sha256_file(cache_geojson),
                "n_features": len(gj.get("features", [])),
            },
        }

    params = urllib.parse.urlencode({
        "where": "STATE='15' AND COUNTY='009'",
        "outFields": "GEOID,NAME,POP100,HU100,AREALAND,CENTLAT,CENTLON",
        "returnGeometry": "true",
        "outSR": "4326",
        "f": "geojson",
    })
    query_endpoint = f"{TIGERWEB_2020_TRACTS}?{params}"
    code, body, _ = http_get_bytes(query_endpoint, timeout_s=30.0)
    if code != 200:
        raise RuntimeError(f"TIGERweb HTTP {code} for Maui County (STATE=15, COUNTY=009)")
    gj = json.loads(body.decode("utf-8"))
    feats = gj.get("features", [])
    if not feats:
        raise RuntimeError("TIGERweb returned 0 tract features for Maui County (STATE=15, COUNTY=009)")
    gj["retrieved_utc"] = utc_now_iso()
    save_json(cache_geojson, gj)
    return {
        "geojson": gj,
        "provenance": {
            "path": str(cache_geojson),
            "cached": False,
            "sha256": sha256_file(cache_geojson),
            "n_features": len(feats),
            "retrieved_utc": gj["retrieved_utc"],
        },
    }


def upgrade_lahaina_demographics() -> dict[str, Any]:
    """Build exact Census-tract-mapped demographics overlay for Lahaina's 42 origins."""
    out_dir = DATA_EXP13 / "lahaina_2023"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_mapped = out_dir / "lahaina_2023_demographics_mapped.json"
    if out_mapped.exists() and out_mapped.stat().st_size > 1000:
        d = json.loads(out_mapped.read_text(encoding="utf-8"))
        tot = d["mapping_acs"]["totals"]
        print(
            f"[Lahaina ACS] cached ({d['acs_vintage']}): pop={tot['pop_total']:.0f}, "
            f"65+={tot['elderly_65_plus']:.0f}, disab={tot['disability_pop']:.0f}, "
            f"zv_hh={tot['zero_vehicle_households']:.0f}",
            flush=True,
        )
        return {
            "cached": True,
            "path": str(out_mapped.relative_to(ROOT)),
            "sha256": sha256_file(out_mapped),
            "acs_vintage": d["acs_vintage"],
            "totals": tot,
        }

    meta_path = ROOT / "data_cache" / "lahaina" / "lahaina_meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Missing {meta_path}; build Lahaina static cache first.")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    origins = meta["origins"]

    tw = fetch_maui_tigerweb_2020_geojson(out_dir / "maui_tracts_2020_tigerweb.geojson")
    prelim = map_census_to_origins(origins, tw["geojson"], {}, max_nearest_deg=0.015)
    occ_gids = [r["geoid"] for r in prelim["occupied_tracts"]]

    acs = fetch_acs_latest_censusreporter_tracts(
        occ_gids,
        cache_json=out_dir / "maui_acs_censusreporter_tracts.json",
    )
    mapping = map_census_to_origins(origins, tw["geojson"], acs["tracts"], max_nearest_deg=0.015)
    payload = {
        "fire_id": "lahaina_2023",
        "acs_source": acs["source"],
        "acs_vintage": acs["vintage"],
        "tigerweb_2020_provenance": tw["provenance"],
        "mapping_acs": mapping,
        "retrieved_utc": utc_now_iso(),
    }
    save_json(out_mapped, payload)
    tot = mapping["totals"]
    print(
        f"[Lahaina ACS] SAVED ({acs['vintage']}): matched={mapping['n_origins_matched']}/{mapping['n_origins_input']} "
        f"across {mapping['n_occupied_tracts']} tracts | pop={tot['pop_total']:.0f}, "
        f"65+={tot['elderly_65_plus']:.0f}, disab={tot['disability_pop']:.0f}, "
        f"zv_hh={tot['zero_vehicle_households']:.0f}, pickup_demand={tot['assisted_pickup_demand_residents']}",
        flush=True,
    )
    return {
        "cached": False,
        "path": str(out_mapped.relative_to(ROOT)),
        "sha256": sha256_file(out_mapped),
        "acs_vintage": acs["vintage"],
        "totals": tot,
    }


# ---------------------------------------------------------------------------
# 2. L2* ERA5-Land Hourly Grid, MODIS MOD09A1 NDII, & 30 m Copernicus DEM
# ---------------------------------------------------------------------------

def fetch_l2_era5_grid_npz(fsl_mod: Any, fire_id: str, cfg: dict[str, Any], fdir: Path) -> dict[str, Any]:
    """Fetch regular `(ny, nx, nt)` ERA5-Land hourly grid matching `L2MoistureLayer` schema."""
    out_p = fdir / "l2_era5_hourly.npz"
    if out_p.exists() and out_p.stat().st_size > 500:
        return {"cached": True, "file_bytes": out_p.stat().st_size, "sha256": sha256_file(out_p)}

    w, s, e, n = cfg["bbox"]
    ny, nx = cfg["era5_grid"]
    lats = np.linspace(s, n, ny, dtype=np.float64)
    lons = np.linspace(w, e, nx, dtype=np.float64)
    start_d, end_d = cfg["era5_dates"]

    t_utc_arr: np.ndarray | None = None
    t2m_g: np.ndarray | None = None
    rh_g: np.ndarray | None = None
    sm_g: np.ndarray | None = None
    ws_g: np.ndarray | None = None
    wd_g: np.ndarray | None = None

    for iy, la in enumerate(lats):
        for ix, lo in enumerate(lons):
            params = {
                "latitude": f"{la:.4f}",
                "longitude": f"{lo:.4f}",
                "start_date": start_d,
                "end_date": end_d,
                "hourly": (
                    "temperature_2m,relative_humidity_2m,soil_moisture_0_to_7cm,"
                    "wind_speed_10m,wind_direction_10m"
                ),
                "wind_speed_unit": "ms",
                "timezone": "UTC",
            }
            resp = fsl_mod.SESS.get(fsl_mod.OPEN_METEO, params=params, timeout=30)
            resp.raise_for_status()
            h = resp.json()["hourly"]
            if t_utc_arr is None:
                t_utc_arr = np.array(
                    [datetime.fromisoformat(ts).replace(tzinfo=UTC).timestamp() for ts in h["time"]],
                    dtype=np.float64,
                )
                nt = len(t_utc_arr)
                t2m_g = np.full((ny, nx, nt), np.nan, dtype=np.float32)
                rh_g = np.full((ny, nx, nt), np.nan, dtype=np.float32)
                sm_g = np.full((ny, nx, nt), np.nan, dtype=np.float32)
                ws_g = np.full((ny, nx, nt), np.nan, dtype=np.float32)
                wd_g = np.full((ny, nx, nt), np.nan, dtype=np.float32)
            assert t2m_g is not None and rh_g is not None and sm_g is not None and ws_g is not None and wd_g is not None
            t2m_g[iy, ix, :] = [float(v) if v is not None else np.nan for v in h["temperature_2m"]]
            rh_g[iy, ix, :] = [float(v) if v is not None else np.nan for v in h["relative_humidity_2m"]]
            sm_raw = h.get("soil_moisture_0_to_7cm") or [0.15] * len(t_utc_arr)
            sm_g[iy, ix, :] = [float(v) if v is not None else 0.15 for v in sm_raw]
            ws_g[iy, ix, :] = [float(v) if v is not None else np.nan for v in h["wind_speed_10m"]]
            wd_g[iy, ix, :] = [float(v) if v is not None else np.nan for v in h["wind_direction_10m"]]
            time.sleep(0.15)

    assert t_utc_arr is not None and t2m_g is not None and rh_g is not None and sm_g is not None and ws_g is not None and wd_g is not None
    fdir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out_p,
        t_utc_s=t_utc_arr,
        lons=lons,
        lats=lats,
        temperature_2m=t2m_g,
        relative_humidity_2m=rh_g,
        soil_moisture_0_to_7cm=sm_g,
        wind_speed_10m=ws_g,
        wind_direction_10m=wd_g,
    )
    print(
        f"  [ERA5-L2*] {fire_id}: shape={t2m_g.shape} RH_min={float(np.nanmin(rh_g)):.1f}% "
        f"SM_med={float(np.nanmedian(sm_g)):.3f}",
        flush=True,
    )
    return {
        "cached": False,
        "grid_shape": list(t2m_g.shape),
        "rh_min_pct": round(float(np.nanmin(rh_g)), 2),
        "sm_median": round(float(np.nanmedian(sm_g)), 4),
        "file_bytes": out_p.stat().st_size,
        "sha256": sha256_file(out_p),
    }


def fetch_korea_gk2a_patch_via_repo(
    fl1_mod: Any,
    fire_id: str,
    cfg: dict[str, Any],
    fdir: Path,
    *,
    stride_min: int = 2,
    workers: int = 6,
) -> dict[str, Any]:
    """Fetch Korea GK-2A AMI L1B LA (`sw038` + `ir105`) using `fetch_l1_fast_geo` helpers."""
    import h5py
    from pyproj import Proj

    out_p = fdir / "l1_gk2a_la_2min.npz"
    if out_p.exists() and out_p.stat().st_size > 1000:
        with np.load(out_p) as d:
            return {
                "cached": True,
                "n_scans_ok": int(len(d["t_end_utc_s"])),
                "file_bytes": out_p.stat().st_size,
                "sha256": sha256_file(out_p),
            }

    t_dt0 = datetime.fromisoformat(cfg["gk2a_start_utc"].replace("Z", "+00:00"))
    t_dt1 = datetime.fromisoformat(cfg["gk2a_end_utc"].replace("Z", "+00:00"))
    t_min_u = t_dt0.timestamp()
    t_max_u = t_dt1.timestamp()

    cur_hr = t_dt0.replace(minute=0, second=0, microsecond=0)
    end_hr = t_dt1.replace(minute=0, second=0, microsecond=0)
    hour_prefixes: list[tuple[str, str, int]] = []
    while cur_hr <= end_hr:
        hour_prefixes.append((cur_hr.strftime("%Y%m"), cur_hr.strftime("%d"), cur_hr.hour))
        cur_hr += timedelta(hours=1)

    bucket_name = "noaa-gk2a-pds"
    s3_host = f"{bucket_name}.s3.amazonaws.com"
    proto = "https"

    sw_map: dict[str, tuple[str, int, float]] = {}
    ir_map: dict[str, tuple[str, int, float]] = {}
    for ym, dd, hr in hour_prefixes:
        for ch, target in (("sw038", sw_map), ("ir105", ir_map)):
            pref = f"AMI/L1B/LA/{ym}/{dd}/{hr:02d}/gk2a_ami_le1b_{ch}_la020ge_"
            try:
                items = fl1_mod.s3_list(bucket_name, pref)
            except Exception:
                items = []
            for k, sz in items:
                m = fl1_mod.GK2A_T_RE.search(k)
                if not m:
                    continue
                stamp = m.group(1)
                dt_s = datetime.strptime(stamp, "%Y%m%d%H%M").replace(tzinfo=UTC)
                if stride_min > 2 and (dt_s.minute % stride_min) != 0:
                    continue
                ts = dt_s.timestamp()
                if t_min_u <= ts <= t_max_u:
                    target[stamp] = (k, sz, ts + 82.0)

    common = sorted(set(sw_map) & set(ir_map))
    print(f"  [GK2A-L1*] {fire_id}: {len(common)} paired scans listed (stride={stride_min}m)", flush=True)
    if not common:
        return {
            "status": "empty_on_archive",
            "bucket": bucket_name,
            "hours_probed": len(hour_prefixes),
            "n_scans_ok": 0,
        }

    scan_dir = GEO_TMP_EXP13 / f"scans_{fire_id}"
    scan_dir.mkdir(parents=True, exist_ok=True)
    dl_tmp = GEO_TMP_EXP13 / f"dl_{fire_id}"
    dl_tmp.mkdir(parents=True, exist_ok=True)
    geom_p = scan_dir / "_geom.npz"
    geom_cache = None
    if geom_p.exists():
        with np.load(geom_p) as gd:
            r0, r1, c0, c1 = [int(v) for v in gd["rc"]]
            geom_cache = (r0, r1, c0, c1, gd["lon"], gd["lat"])

    pending = [st for st in common if not (scan_dir / f"{st}.npz").exists()]
    t0 = time.time()
    batch_sz = 16
    bbox = cfg["bbox"]
    for bi in range(0, len(pending), batch_sz):
        batch = pending[bi : bi + batch_sz]
        dl_map = []
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {}
            for st in batch:
                ks, szs, tes = sw_map[st]
                ki, szi, tei = ir_map[st]
                ps = dl_tmp / Path(ks).name
                pi = dl_tmp / Path(ki).name
                u_s = f"{proto}://{s3_host}/{ks}"
                u_i = f"{proto}://{s3_host}/{ki}"
                futs[ex.submit(fl1_mod.curl_download, u_s, ps, szs, 180)] = (st, "s")
                futs[ex.submit(fl1_mod.curl_download, u_i, pi, szi, 180)] = (st, "i")
                dl_map.append((st, ps, pi, max(tes, tei)))
            ok_set = {futs[f] for f in as_completed(futs) if f.result()}

        for st, ps, pi, te in dl_map:
            if (st, "s") not in ok_set or (st, "i") not in ok_set:
                ps.unlink(missing_ok=True)
                pi.unlink(missing_ok=True)
                continue
            try:
                with h5py.File(ps, "r") as fs, h5py.File(pi, "r") as fi:
                    if geom_cache is None:
                        sub_lon = math.degrees(float(fs.attrs["sub_longitude"][0]))
                        a_eq = float(fs.attrs["earth_equatorial_radius"][0])
                        b_po = float(fs.attrs["earth_polar_radius"][0])
                        h_sat = float(fs.attrs["nominal_satellite_height"][0]) - a_eq
                        ulx = float(fs.attrs["image_upperleft_x"][0])
                        uly = float(fs.attrs["image_upperleft_y"][0])
                        lrx = float(fs.attrs["image_lowerright_x"][0])
                        lry = float(fs.attrs["image_lowerright_y"][0])
                        ny, nx = fs["image_pixel_values"].shape
                        pr = Proj(proj="geos", h=h_sat, lon_0=sub_lon, sweep="y", a=a_eq, b=b_po)
                        w, s, e, n = bbox
                        xs = np.linspace(ulx, lrx, nx)
                        ys = np.linspace(uly, lry, ny)
                        lons_b = np.concatenate([np.linspace(w, e, 40), np.full(40, e), np.linspace(w, e, 40), np.full(40, w)])
                        lats_b = np.concatenate([np.full(40, s), np.linspace(s, n, 40), np.full(40, n), np.linspace(s, n, 40)])
                        Xb, Yb = pr(lons_b, lats_b)
                        Xb, Yb = np.asarray(Xb) / h_sat, np.asarray(Yb) / h_sat
                        cols = np.nonzero((xs >= Xb.min()) & (xs <= Xb.max()))[0]
                        rows = np.nonzero((ys >= Yb.min()) & (ys <= Yb.max()))[0]
                        r0, r1 = max(0, int(rows.min()) - 8), min(ny, int(rows.max()) + 9)
                        c0, c1 = max(0, int(cols.min()) - 8), min(nx, int(cols.max()) + 9)
                        XX, YY = np.meshgrid(xs[c0:c1] * h_sat, ys[r0:r1] * h_sat)
                        lon_g, lat_g = pr(XX, YY, inverse=True)
                        geom_cache = (r0, r1, c0, c1, lon_g.astype(np.float32), lat_g.astype(np.float32))
                        np.savez_compressed(geom_p, rc=np.array([r0, r1, c0, c1]), lon=geom_cache[4], lat=geom_cache[5])
                    r0, r1, c0, c1, _, _ = geom_cache
                    bt38 = fl1_mod.gk2a_read_tbb(fs, r0, r1, c0, c1, 2613.2)
                    bt105 = fl1_mod.gk2a_read_tbb(fi, r0, r1, c0, c1, 966.2)
                    np.savez_compressed(scan_dir / f"{st}.npz", t_end=np.float64(te), bt38=bt38, bt105=bt105)
            except Exception as exc:
                print(f"    gk2a err {fire_id} {st}: {exc}", flush=True)
            finally:
                ps.unlink(missing_ok=True)
                pi.unlink(missing_ok=True)
        n_done = sum(1 for st in common if (scan_dir / f"{st}.npz").exists())
        if (bi // batch_sz) % 3 == 0 or bi + batch_sz >= len(pending):
            print(f"    {fire_id} gk2a {n_done}/{len(common)} ok ({time.time()-t0:.1f}s)", flush=True)

    if geom_cache is None:
        return {"status": "failed_no_geom", "n_scans_ok": 0}
    t_end_list, t_mir_list, t_tir_list = [], [], []
    for st in common:
        ck = scan_dir / f"{st}.npz"
        if ck.exists():
            with np.load(ck) as sd:
                t_end_list.append(float(sd["t_end"]))
                t_mir_list.append(sd["bt38"])
                t_tir_list.append(sd["bt105"])
    if not t_end_list:
        return {"status": "failed_no_scans", "n_scans_ok": 0}
    t_mir = np.stack(t_mir_list, axis=0)
    t_tir = np.stack(t_tir_list, axis=0)
    fdir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out_p,
        t_end_utc_s=np.array(t_end_list, dtype=np.float64),
        t_mir_k=t_mir,
        t_tir_k=t_tir,
        lon=geom_cache[4],
        lat=geom_cache[5],
    )
    max_k = round(float(np.nanmax(t_mir)), 2) if np.any(np.isfinite(t_mir)) else None
    print(f"  [GK2A-L1*] {fire_id} SAVED: {len(t_end_list)}/{len(common)} scans, max_T38={max_k}K", flush=True)
    return {
        "cached": False,
        "bucket": bucket_name,
        "product": "AMI/L1B/LA",
        "cadence_s": stride_min * 60,
        "n_scans_listed": len(common),
        "n_scans_ok": len(t_end_list),
        "patch_shape": list(t_mir.shape),
        "max_t_mir_k": max_k,
        "file_bytes": out_p.stat().st_size,
        "sha256": sha256_file(out_p),
    }


# ---------------------------------------------------------------------------
# 3. Portable Cloud Bundle Packager (Stages Sibling Read-Only Mac Caches)
# ---------------------------------------------------------------------------

def stage_sibling_caches_for_cloud() -> dict[str, Any]:
    """Copy exact read-only sibling files required by all 7 fires into `data_exp13/cloud_stage/`."""
    CLOUD_STAGE_DIR.mkdir(parents=True, exist_ok=True)
    copied: list[dict[str, Any]] = []
    missing: list[str] = []

    def _stage_one(src: Path, rel_dst: str, optional: bool = False) -> None:
        dst = CLOUD_STAGE_DIR / rel_dst
        if dst.exists() and dst.stat().st_size > 0:
            copied.append({"rel_path": rel_dst, "bytes": dst.stat().st_size, "cached": True})
            return
        if not src.exists():
            if not optional:
                missing.append(str(src))
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append({"rel_path": rel_dst, "bytes": dst.stat().st_size, "cached": False})

    rlf = Path("/Users/jp/Desktop/wfg-road-lost-first")
    swmax = Path("/Users/jp/Desktop/wfg-software-max")
    kroot = Path("/Users/jp/wildfireguardian-forecast")
    wfdata = Path("/Users/jp/Desktop/wildfire/data")
    sat_scratch = Path("/Users/jp/.gemini/antigravity/brain/25191d7c-353b-4786-bf30-5d5cf958a008/scratch/wt-sat-ablation/results_sat_ablation/sat_cache")
    exp9_scratch = Path("/Users/jp/.gemini/antigravity/brain/f751f125-171e-48b0-a119-61fcc28d90bf/scratch/wt-exp9-real-data/data_exp9/raw")

    for rel in (
        "raw/camp_2018/goes/goes16_fdcc_pixels_bbox.csv",
        "fires/camp_2018/inputs/detections.csv",
        "fires/palisades_2025/inputs/communities.csv",
        "fires/palisades_2025/inputs/detections.csv",
        "fires/palisades_2025/out/communities_entry.csv",
        "fires/palisades_2025/out/cell_bounds.csv",
        "scratch/palisades_2025/graph.json.gz",
        "fires/eaton_2025/inputs/communities.csv",
        "fires/eaton_2025/inputs/detections.csv",
        "fires/eaton_2025/out/communities_entry.csv",
        "fires/eaton_2025/out/cell_bounds.csv",
        "scratch/eaton_2025/graph.json.gz",
    ):
        _stage_one(rlf / rel, f"wfg-road-lost-first/{rel}")
    for opt_rel in ("fires/palisades_2025/inputs/points.csv", "fires/eaton_2025/inputs/points.csv"):
        _stage_one(rlf / opt_rel, f"wfg-road-lost-first/{opt_rel}", optional=True)

    for rel in (
        "cache/F-b/wind/rlf_camp_2018.json",
        "cache/F1-Da/dem/camp_2018_dem.npz",
        "cache/F1-Da/dem/palisades_2025_dem.npz",
        "cache/F1-Da/dem/eaton_2025_dem.npz",
    ):
        _stage_one(swmax / rel, f"wfg-software-max/{rel}")

    for rel in (
        "data/routing/graphs/uiseong_andong_2025/graph.json",
        "data/routing/graphs/yeongdeok_2025/graph.json",
        "planner/public/data/regions/uiseong_andong_2025/places.geojson",
        "planner/public/data/regions/yeongdeok_2025/places.geojson",
        "research/kcf-defend/roadnames.json",
        "research/kcf-defend/population.csv",
        "research/kcf-buildings/per_place_real.csv",
        "research/kcf-replay/fire_discs.json",
        "research/kcf-abstain/derived/hours.csv.gz",
        "research/kcf-gust/work/kma_asos_hourly.json",
        "planner/public/kcf-scene/data/terrain.js",
        "research/kcf-roadcut/validation.json",
    ):
        _stage_one(kroot / rel, f"wildfireguardian-forecast/{rel}")
    _stage_one(
        kroot / "research/harness-2026-11/data-fetch/small/choi2026_kfs01/KFS_01_pswt_ok_toa.tif",
        "wildfireguardian-forecast/research/harness-2026-11/data-fetch/small/choi2026_kfs01/KFS_01_pswt_ok_toa.tif",
        optional=True,
    )
    _stage_one(
        wfdata / "regions/uiseong_andong_2025/arrival_time_hours.tif",
        "wildfire-data/regions/uiseong_andong_2025/arrival_time_hours.tif",
        optional=True,
    )

    for sat_root in (ROOT / "results_sat_ablation" / "sat_cache", sat_scratch):
        if not sat_root.exists():
            continue
        for fkey in ("camp_2018", "eaton_2025", "lahaina_2023", "uiseong_2025"):
            fdir = sat_root / fkey
            if fdir.exists():
                for npz_p in sorted(fdir.glob("*.npz")):
                    _stage_one(npz_p, f"sat_cache/{fkey}/{npz_p.name}", optional=True)

    for raw_root in (ROOT / "data_exp9" / "raw", exp9_scratch):
        if not raw_root.exists():
            continue
        for fn in ("uj_osm_geom.json", "gn_osm_geom.json"):
            _stage_one(raw_root / fn, f"exp9_raw/{fn}", optional=True)

    tot_mb = round(sum(x["bytes"] for x in copied) / (1024.0 * 1024.0), 2)
    print(f"[Cloud Stage] Staged {len(copied)} files ({tot_mb} MB), missing_required={len(missing)}", flush=True)
    return {"staged_files_count": len(copied), "total_mb": tot_mb, "missing_required": missing}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Experiment 13 Step 0 public data upgrades & cloud packager.")
    ap.add_argument("--skip-demographics", action="store_true")
    ap.add_argument("--skip-satellite", action="store_true")
    ap.add_argument("--stage-cloud-bundle", action="store_true")
    ap.add_argument("--gk2a-uljin-stride-min", type=int, default=4, help="GK-2A cadence (min) over 25.5 h Uljin run.")
    ap.add_argument("--gk2a-gangneung-stride-min", type=int, default=2, help="GK-2A cadence (min) over 9.5 h Gangneung run.")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args(argv)

    DATA_EXP13.mkdir(parents=True, exist_ok=True)
    manifest_path = DATA_EXP13 / "step0_manifest.json"
    manifest: dict[str, Any] = (
        json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest_path.exists()
        else {"protocol": "results_exp13/PROTOCOL_EXP13_UNIFIED_BENCHMARK.md", "upgrades": {}}
    )

    if not args.skip_demographics:
        t0 = time.time()
        try:
            res_lah = upgrade_lahaina_demographics()
            res_lah["wall_s"] = round(time.time() - t0, 2)
            manifest["upgrades"]["lahaina_2023_demographics"] = res_lah
            save_json(manifest_path, manifest)
        except Exception as exc:
            print(f"[WARN] Lahaina ACS upgrade error: {exc}", flush=True)
            manifest["upgrades"]["lahaina_2023_demographics"] = {"error": str(exc)}
            save_json(manifest_path, manifest)

    if not args.skip_satellite:
        fsl_mod = _load_repo_script("exp13_fsl", "results_sat_ablation/scripts/fetch_sat_layers.py")
        fl1_mod = _load_repo_script("exp13_fl1", "results_sat_ablation/scripts/fetch_l1_fast_geo.py")
        fl1_mod.CACHE_ROOT = SAT_CACHE_EXP13

        for fid, cfg in STEP0_SAT_SPECS.items():
            print(f"\n=== [Exp 13 Step 0 Satellite & DEM Upgrade: {fid}] ===", flush=True)
            fdir = SAT_CACHE_EXP13 / fid
            fdir.mkdir(parents=True, exist_ok=True)
            f_entry: dict[str, Any] = manifest["upgrades"].get(fid, {})

            t0 = time.time()
            try:
                r_era = fetch_l2_era5_grid_npz(fsl_mod, fid, cfg, fdir)
                r_era["wall_s"] = round(time.time() - t0, 2)
                f_entry["l2_era5_hourly"] = r_era
            except Exception as exc:
                print(f"  [WARN] {fid} l2_era5_hourly error: {exc}", flush=True)
                f_entry["l2_era5_hourly"] = {"error": str(exc)}

            for key, fn in (
                ("l2_modis_ndii", fsl_mod.fetch_modis_ndii),
                ("base_copdem30", fsl_mod.fetch_copdem),
            ):
                t0 = time.time()
                try:
                    r = fn(fid, cfg, fdir)
                    if r is not None:
                        if (fdir / ("l2_modis_ndii.npz" if key == "l2_modis_ndii" else "base_copdem30.npz")).exists():
                            p_saved = fdir / ("l2_modis_ndii.npz" if key == "l2_modis_ndii" else "base_copdem30.npz")
                            r["sha256"] = sha256_file(p_saved)
                        r["wall_s"] = round(time.time() - t0, 2)
                        f_entry[key] = r
                except Exception as exc:
                    print(f"  [WARN] {fid} {key} error: {exc}", flush=True)
                    f_entry[key] = {"error": str(exc)}

            t0 = time.time()
            try:
                if fid == "palisades_2025":
                    r_l1 = fl1_mod.fetch_goes_cmi_mpc(
                        fid, cfg["bbox"], cfg["goes_dt"], cfg["goes_sat"], "l1_goes18_radc_5min.npz", workers=args.workers
                    )
                    p_l1 = fdir / "l1_goes18_radc_5min.npz"
                    if p_l1.exists():
                        r_l1["sha256"] = sha256_file(p_l1)
                else:
                    stride = args.gk2a_uljin_stride_min if fid == "uljin_samcheok_2022" else args.gk2a_gangneung_stride_min
                    r_l1 = fetch_korea_gk2a_patch_via_repo(fl1_mod, fid, cfg, fdir, stride_min=stride, workers=args.workers)
                r_l1["wall_s"] = round(time.time() - t0, 2)
                f_entry["l1_geostationary"] = r_l1
            except Exception as exc:
                print(f"  [WARN] {fid} l1_geostationary error: {exc}", flush=True)
                f_entry["l1_geostationary"] = {"error": str(exc)}

            manifest["upgrades"][fid] = f_entry
            save_json(manifest_path, manifest)

    if args.stage_cloud_bundle:
        manifest["cloud_stage"] = stage_sibling_caches_for_cloud()

    manifest["updated_utc"] = utc_now_iso()
    save_json(manifest_path, manifest)
    print(f"\n[Exp 13 Step 0] Saved {manifest_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
