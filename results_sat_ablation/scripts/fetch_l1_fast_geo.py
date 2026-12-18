#!/usr/bin/env python3
"""Fetch and cache strictly causal fast-geostationary L1* patches & local GOES-18 L2 FDCC/FDCM2.

Features:
  - Resumable per-scan checkpoint files under `geo_tmp/scans_<fire>/` (~4 KB each).
  - GK-2A AMI L1B LA (2-min, ~450 KB/file, single-chunk gzip): parallel `curl -4` (modest
    concurrency `workers=4` to avoid stalling on bandwidth-limited links) + strictly
    sequential `h5py` reads on the main thread (no libhdf5 thread deadlock on macOS).
  - GOES-16 / GOES-18 ABI-L1b-RadC (5-min, ~3.8 MB/file, 250x250 chunked HDF5): fetches
    1 reference C07+C14 pair in full for exact projection/Planck constants, then reads
    ONLY the fire's tiny spatial window over HTTP range requests via GDAL's HDF5 driver
    (`GDAL_SKIP=netCDF`, isolated subprocess workers) — ~50 KB per file instead of 3.8 MB.
  - Local GOES-18 L2 FDCC (Lahaina, Eaton) and native 1-min FDCM2 (Eaton) parsed from
    read-only `/Users/jp/Desktop/wfg-road-lost-first/raw/`.
"""
from __future__ import annotations

import json
import io
import math
import re
import subprocess
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import h5py
import numpy as np
from pyproj import Proj

ROOT = Path(__file__).resolve().parents[2]
CACHE_ROOT = ROOT / "results_sat_ablation" / "sat_cache"
TMP_DIR = Path("/Users/jp/.gemini/antigravity/brain/25191d7c-353b-4786-bf30-5d5cf958a008/scratch/geo_tmp")
RLF_RAW = Path("/Users/jp/Desktop/wfg-road-lost-first/raw")
UTC = timezone.utc

GOES_T_RE = re.compile(r"_s(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})(\d)_e(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})(\d)_")
GK2A_T_RE = re.compile(r"_(\d{12})\.nc$")

KEEP_STD = frozenset({10, 11, 12, 13, 14, 30, 31, 32, 33, 34})
KEEP_LOW = frozenset({10, 11, 12, 13, 14, 15, 30, 31, 32, 33, 34, 35})


def s3_list(bucket: str, prefix: str) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
    tok = None
    while True:
        url = f"https://{bucket}.s3.amazonaws.com/?list-type=2&prefix={urllib.parse.quote(prefix, safe='/')}"
        if tok:
            url += "&continuation-token=" + urllib.parse.quote(tok, safe="")
        with urllib.request.urlopen(url, timeout=45) as r:
            xml = r.read().decode("utf-8")
        root = ET.fromstring(xml)
        for c in root.findall(".//s:Contents", ns):
            ke = c.find("s:Key", ns)
            se = c.find("s:Size", ns)
            if ke is not None and ke.text:
                out.append((ke.text, int(se.text) if se is not None and se.text else 0))
        nt = root.find(".//s:NextContinuationToken", ns)
        if nt is None or not nt.text:
            break
        tok = nt.text
    return out


def parse_goes_times(key: str) -> tuple[float, float] | None:
    m = GOES_T_RE.search(key)
    if not m:
        return None
    g = [int(v) for v in m.groups()]
    s = datetime(g[0], 1, 1, tzinfo=UTC) + timedelta(days=g[1] - 1, hours=g[2], minutes=g[3], seconds=g[4] + g[5] / 10.0)
    e = datetime(g[6], 1, 1, tzinfo=UTC) + timedelta(days=g[7] - 1, hours=g[8], minutes=g[9], seconds=g[10] + g[11] / 10.0)
    return s.timestamp(), e.timestamp()


def curl_download(url: str, dst: Path, expected_size: int = 0, max_time: int = 240) -> bool:
    if dst.exists() and (expected_size <= 0 or dst.stat().st_size == expected_size):
        return True
    tmp = dst.with_suffix(dst.suffix + ".part")
    for attempt in range(3):
        try:
            res = subprocess.run(
                [
                    "curl", "-sS", "-4", "-f",
                    "--connect-timeout", "30",
                    "--speed-limit", "256", "--speed-time", "45",
                    "--max-time", str(max_time),
                    "-o", str(tmp), url,
                ],
                capture_output=True,
                timeout=max_time + 15,
            )
            if res.returncode == 0 and tmp.exists() and (expected_size <= 0 or tmp.stat().st_size == expected_size):
                tmp.replace(dst)
                return True
        except Exception:
            pass
        tmp.unlink(missing_ok=True)
        time.sleep(2.0 * (attempt + 1))
    return False


def _raw_to_bt(raw: np.ndarray, sf: float, ao: float, fv: int, fk1: float, fk2: float, bc1: float, bc2: float) -> np.ndarray:
    rf = raw.astype(np.float64)
    rad = rf * sf + ao
    good = (raw != fv) & (rad > 0.0)
    bt = np.full(raw.shape, np.nan, dtype=np.float32)
    with np.errstate(divide="ignore", invalid="ignore"):
        val = (fk2 / np.log(fk1 / np.maximum(rad, 1e-12) + 1.0) - bc1) / bc2
    bt[good] = val[good].astype(np.float32)
    return bt


def goes_rad_to_bt_h5(f: h5py.File, r0: int, r1: int, c0: int, c1: int) -> np.ndarray:
    rv = f["Rad"]
    raw = rv[r0:r1, c0:c1]
    sf = float(rv.attrs["scale_factor"][0])
    ao = float(rv.attrs["add_offset"][0])
    fv = int(rv.attrs["_FillValue"][0])
    bt = _raw_to_bt(raw, sf, ao, fv, float(f["planck_fk1"][()]), float(f["planck_fk2"][()]), float(f["planck_bc1"][()]), float(f["planck_bc2"][()]))
    if "DQF" in f:
        dqf = f["DQF"][r0:r1, c0:c1]
        bt[~((dqf == 0) | (dqf == 1))] = np.nan
    return bt


def goes_window_and_lonlat(f: h5py.File, bbox: list[float], pad_px: int = 8) -> tuple[int, int, int, int, np.ndarray, np.ndarray]:
    p = f["goes_imager_projection"].attrs
    h = float(p["perspective_point_height"][0])
    lon0 = float(p["longitude_of_projection_origin"][0])
    sweep = p["sweep_angle_axis"].decode() if isinstance(p["sweep_angle_axis"], bytes) else str(p["sweep_angle_axis"])
    pr = Proj(proj="geos", h=h, lon_0=lon0, sweep=sweep, a=float(p["semi_major_axis"][0]), b=float(p["semi_minor_axis"][0]))
    w, s, e, n = bbox
    lons_b = np.concatenate([np.linspace(w, e, 40), np.full(40, e), np.linspace(w, e, 40), np.full(40, w)])
    lats_b = np.concatenate([np.full(40, s), np.linspace(s, n, 40), np.full(40, n), np.linspace(s, n, 40)])
    X, Y = pr(lons_b, lats_b)
    X, Y = np.asarray(X) / h, np.asarray(Y) / h
    xv, yv = f["x"], f["y"]
    x = xv[:].astype(np.float64) * float(xv.attrs["scale_factor"][0]) + float(xv.attrs["add_offset"][0])
    y = yv[:].astype(np.float64) * float(yv.attrs["scale_factor"][0]) + float(yv.attrs["add_offset"][0])
    cols = np.nonzero((x >= X.min()) & (x <= X.max()))[0]
    rows = np.nonzero((y >= Y.min()) & (y <= Y.max()))[0]
    r0, r1 = max(0, int(rows.min()) - pad_px), min(len(y), int(rows.max()) + 1 + pad_px)
    c0, c1 = max(0, int(cols.min()) - pad_px), min(len(x), int(cols.max()) + 1 + pad_px)
    XX, YY = np.meshgrid(x[c0:c1] * h, y[r0:r1] * h)
    lon_g, lat_g = pr(XX, YY, inverse=True)
    return r0, r1, c0, c1, lon_g.astype(np.float32), lat_g.astype(np.float32)


def _read_goes_scan_vsicurl(task: tuple[Any, ...]) -> tuple[int, bool, str]:
    """Subprocess worker reading one (C07, C14) spatial window via GDAL HDF5 /vsicurl/."""
    import rasterio
    from rasterio.windows import Window

    km, url7, url14, te, r0, r1, c0, c1, c7_cal, c14_cal, ckpt_path = task
    ck = Path(ckpt_path)
    if ck.exists():
        return km, True, "cached"
    env = {
        "GDAL_SKIP": "netCDF",
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
        "GDAL_HTTP_TIMEOUT": "180",
        "GDAL_HTTP_CONNECTTIMEOUT": "30",
        "GDAL_HTTP_LOW_SPEED_LIMIT": "256",
        "GDAL_HTTP_LOW_SPEED_TIME": "45",
        "GDAL_HTTP_MAX_RETRY": "3",
        "GDAL_HTTP_RETRY_DELAY": "3",
        "CPL_VSIL_CURL_USE_HEAD": "NO",
        "CPL_VSIL_CURL_CHUNK_SIZE": "32768",
        "VSI_CACHE": "TRUE",
    }
    win = Window(col_off=c0, row_off=r0, width=(c1 - c0), height=(r1 - r0))
    for attempt in range(2):
        try:
            with rasterio.Env(**env):
                with rasterio.open(f'HDF5:"/vsicurl/{url7}"://Rad') as s7:
                    raw7 = s7.read(1, window=win)
                with rasterio.open(f'HDF5:"/vsicurl/{url14}"://Rad') as s14:
                    raw14 = s14.read(1, window=win)
            bt7 = _raw_to_bt(raw7, *c7_cal)
            bt14 = _raw_to_bt(raw14, *c14_cal)
            tmp = ck.with_suffix(".tmp.npz")
            np.savez_compressed(tmp, t_end=np.float64(te), bt7=bt7, bt14=bt14)
            tmp.replace(ck)
            return km, True, "ok"
        except Exception as e:
            if attempt == 1:
                return km, False, str(e)[:120]
            time.sleep(2.0)
    return km, False, "failed"


def fetch_goes_l1b_patch(
    fire_name: str,
    bucket: str,
    product: str,
    mode_tag: str,
    bbox: list[float],
    hours_spec: list[tuple[int, int, int]],
    t_min_utc: float,
    t_max_utc: float,
    out_name: str,
    workers: int = 3,
) -> dict[str, Any]:
    out_p = CACHE_ROOT / fire_name / out_name
    if out_p.exists():
        print(f"[GOES-L1B] {fire_name}: cached {out_p.name}", flush=True)
        with np.load(out_p) as d:
            return {"cached": True, "n_scans_ok": int(len(d["t_end_utc_s"])), "file_bytes": out_p.stat().st_size}

    c07_by_s: dict[int, tuple[str, int, float]] = {}
    c14_by_s: dict[int, tuple[str, int, float]] = {}
    for yr, doy, hr in hours_spec:
        for ch, target in (("C07", c07_by_s), ("C14", c14_by_s)):
            pref = f"{product}/{yr:04d}/{doy:03d}/{hr:02d}/OR_{product}-{mode_tag}{ch}"
            for k, sz in s3_list(bucket, pref):
                ts = parse_goes_times(k)
                if ts is None:
                    continue
                t_s, t_e = ts
                if t_min_utc <= t_s <= t_max_utc:
                    target[int(round(t_s / 60.0))] = (k, sz, t_e)
    common = sorted(set(c07_by_s) & set(c14_by_s))
    print(f"[GOES-L1B] {fire_name} ({bucket} {product} {mode_tag}): {len(common)} paired scans", flush=True)
    if not common:
        return {"status": "empty", "n_scans": 0}

    scan_dir = TMP_DIR / f"scans_{fire_name}"
    scan_dir.mkdir(parents=True, exist_ok=True)
    geom_p = scan_dir / "_geom.npz"

    # Fetch 1 reference pair in full to get exact projection + Planck calibration constants
    if not geom_p.exists():
        km0 = common[0]
        k7, sz7, te7 = c07_by_s[km0]
        k14, sz14, te14 = c14_by_s[km0]
        p7 = scan_dir / "_ref_c07.nc"
        p14 = scan_dir / "_ref_c14.nc"
        print(f"  [REF] Downloading reference pair for {fire_name} ({(sz7+sz14)/1e6:.1f} MB)...", flush=True)
        with ThreadPoolExecutor(max_workers=2) as ex:
            f7 = ex.submit(curl_download, f"https://{bucket}.s3.amazonaws.com/{k7}", p7, sz7, 600)
            f14 = ex.submit(curl_download, f"https://{bucket}.s3.amazonaws.com/{k14}", p14, sz14, 600)
            if not (f7.result() and f14.result()):
                return {"status": "ref_download_failed", "n_scans": 0}
        with h5py.File(p7, "r") as hf7, h5py.File(p14, "r") as hf14:
            r0, r1, c0, c1, lon_g, lat_g = goes_window_and_lonlat(hf7, bbox, pad_px=8)
            def _cal(hf):
                rv = hf["Rad"]
                return np.array([
                    float(rv.attrs["scale_factor"][0]), float(rv.attrs["add_offset"][0]),
                    float(int(rv.attrs["_FillValue"][0])),
                    float(hf["planck_fk1"][()]), float(hf["planck_fk2"][()]),
                    float(hf["planck_bc1"][()]), float(hf["planck_bc2"][()]),
                ], dtype=np.float64)
            c7_cal, c14_cal = _cal(hf7), _cal(hf14)
            bt7_0 = goes_rad_to_bt_h5(hf7, r0, r1, c0, c1)
            bt14_0 = goes_rad_to_bt_h5(hf14, r0, r1, c0, c1)
        np.savez_compressed(geom_p, rc=np.array([r0, r1, c0, c1]), lon=lon_g, lat=lat_g, c7_cal=c7_cal, c14_cal=c14_cal)
        np.savez_compressed(scan_dir / f"{km0}.npz", t_end=np.float64(max(te7, te14)), bt7=bt7_0, bt14=bt14_0)
        p7.unlink(missing_ok=True); p14.unlink(missing_ok=True)
        print(f"  [REF] Saved geometry patch shape={lon_g.shape}", flush=True)

    with np.load(geom_p) as gd:
        r0, r1, c0, c1 = [int(v) for v in gd["rc"]]
        lon_g, lat_g = gd["lon"], gd["lat"]
        c7_raw, c14_raw = gd["c7_cal"], gd["c14_cal"]
    c7_cal = (float(c7_raw[0]), float(c7_raw[1]), int(c7_raw[2]), float(c7_raw[3]), float(c7_raw[4]), float(c7_raw[5]), float(c7_raw[6]))
    c14_cal = (float(c14_raw[0]), float(c14_raw[1]), int(c14_raw[2]), float(c14_raw[3]), float(c14_raw[4]), float(c14_raw[5]), float(c14_raw[6]))

    tasks = []
    for km in common:
        k7, _, te7 = c07_by_s[km]
        k14, _, te14 = c14_by_s[km]
        ck = scan_dir / f"{km}.npz"
        if not ck.exists():
            tasks.append((km, f"https://{bucket}.s3.amazonaws.com/{k7}", f"https://{bucket}.s3.amazonaws.com/{k14}", max(te7, te14), r0, r1, c0, c1, c7_cal, c14_cal, str(ck)))

    t0 = time.time()
    n_ok = len(common) - len(tasks)
    n_fail = 0
    if tasks:
        print(f"  {fire_name}: fetching {len(tasks)} remaining scans ({n_ok} cached) via HDF5 /vsicurl/ ({workers} procs)...", flush=True)
        with ProcessPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_read_goes_scan_vsicurl, tk) for tk in tasks]
            done = 0
            for fut in as_completed(futs):
                km, ok, msg = fut.result()
                done += 1
                if ok:
                    n_ok += 1
                else:
                    n_fail += 1
                    print(f"    miss {km}: {msg}", flush=True)
                if done % 10 == 0 or done == len(tasks):
                    print(f"  {fire_name} {n_ok}/{len(common)} ok (fail={n_fail}) elapsed={time.time()-t0:.1f}s", flush=True)

    t_end_list, t_mir_list, t_tir_list = [], [], []
    for km in common:
        ck = scan_dir / f"{km}.npz"
        if ck.exists():
            with np.load(ck) as sd:
                t_end_list.append(float(sd["t_end"]))
                t_mir_list.append(sd["bt7"])
                t_tir_list.append(sd["bt14"])
    if not t_end_list:
        return {"status": "failed", "n_scans_ok": 0}
    t_mir = np.stack(t_mir_list, axis=0)
    t_tir = np.stack(t_tir_list, axis=0)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out_p, t_end_utc_s=np.array(t_end_list, dtype=np.float64), t_mir_k=t_mir, t_tir_k=t_tir, lon=lon_g, lat=lat_g)
    meta = {
        "bucket": bucket, "product": product, "mode": mode_tag,
        "n_scans_listed": len(common), "n_scans_ok": len(t_end_list),
        "patch_shape": list(t_mir.shape),
        "max_t_mir_k": round(float(np.nanmax(t_mir)), 2),
        "file_bytes": out_p.stat().st_size,
    }
    print(f"[GOES-L1B] {fire_name} SAVED {out_p.name}: {meta['n_scans_ok']}/{len(common)} scans, max_Tmir={meta['max_t_mir_k']}K, patch={meta['file_bytes']//1024}KB", flush=True)
    return meta


def gk2a_read_tbb(f: h5py.File, r0: int, r1: int, c0: int, c1: int, nu_cm1: float) -> np.ndarray:
    v = f["image_pixel_values"]
    raw = v[r0:r1, c0:c1]
    vbits = int(v.attrs["number_of_valid_bits_per_pixel"][0])
    dqf = raw >> vbits
    dn = (raw & ((1 << vbits) - 1)).astype(np.float64)
    gain = float(f.attrs["DN_to_Radiance_Gain"][0])
    off = float(f.attrs["DN_to_Radiance_Offset"][0])
    h = float(f.attrs["Plank_constant_h"][0])
    k = float(f.attrs["Boltzmann_constant_k"][0])
    c = float(f.attrs["light_speed"][0])
    c0p = float(f.attrs["Teff_to_Tbb_c0"][0])
    c1p = float(f.attrs["Teff_to_Tbb_c1"][0])
    c2p = float(f.attrs["Teff_to_Tbb_c2"][0])
    rad = gain * dn + off
    nu_m = nu_cm1 * 100.0
    rad_si = np.maximum(rad * 1e-5, 1e-12)
    teff = (h * c * nu_m / k) / np.log((2.0 * h * c * c * (nu_m ** 3)) / rad_si + 1.0)
    tbb = (c0p + c1p * teff + c2p * teff * teff).astype(np.float32)
    tbb[(rad <= 0.0) | (dqf == 3)] = np.nan
    return tbb


def fetch_gk2a_l1b_patch(bbox: list[float], t_min_utc: float, t_max_utc: float, workers: int = 4) -> dict[str, Any]:
    out_p = CACHE_ROOT / "uiseong_2025" / "l1_gk2a_la_2min.npz"
    if out_p.exists():
        print("[GK2A] cached", flush=True)
        with np.load(out_p) as d:
            return {"cached": True, "n_scans_ok": int(len(d["t_end_utc_s"])), "file_bytes": out_p.stat().st_size}
    sw_map: dict[str, tuple[str, int, float]] = {}
    ir_map: dict[str, tuple[str, int, float]] = {}
    for hr in range(5, 12):
        for ch, target in (("sw038", sw_map), ("ir105", ir_map)):
            pref = f"AMI/L1B/LA/202503/25/{hr:02d}/gk2a_ami_le1b_{ch}_la020ge_"
            for k, sz in s3_list("noaa-gk2a-pds", pref):
                m = GK2A_T_RE.search(k)
                if not m:
                    continue
                stamp = m.group(1)
                ts = datetime.strptime(stamp, "%Y%m%d%H%M").replace(tzinfo=UTC).timestamp()
                if t_min_utc <= ts <= t_max_utc:
                    target[stamp] = (k, sz, ts + 82.0)
    common = sorted(set(sw_map) & set(ir_map))
    scan_dir = TMP_DIR / "scans_uiseong"
    scan_dir.mkdir(parents=True, exist_ok=True)
    geom_p = scan_dir / "_geom.npz"
    geom_cache = None
    if geom_p.exists():
        with np.load(geom_p) as gd:
            r0, r1, c0, c1 = [int(v) for v in gd["rc"]]
            geom_cache = (r0, r1, c0, c1, gd["lon"], gd["lat"])

    pending = [st for st in common if not (scan_dir / f"{st}.npz").exists()]
    print(f"[GK2A] 2-min LA paired scans: {len(common)} ({len(common)-len(pending)} cached, {len(pending)} to fetch)", flush=True)
    t0 = time.time()
    batch_sz = 12
    for bi in range(0, len(pending), batch_sz):
        batch = pending[bi:bi + batch_sz]
        dl_map = []
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {}
            for st in batch:
                ks, szs, tes = sw_map[st]
                ki, szi, tei = ir_map[st]
                ps = TMP_DIR / Path(ks).name
                pi = TMP_DIR / Path(ki).name
                futs[ex.submit(curl_download, f"https://noaa-gk2a-pds.s3.amazonaws.com/{ks}", ps, szs, 180)] = (st, "s")
                futs[ex.submit(curl_download, f"https://noaa-gk2a-pds.s3.amazonaws.com/{ki}", pi, szi, 180)] = (st, "i")
                dl_map.append((st, ps, pi, max(tes, tei)))
            ok_set = {futs[f] for f in as_completed(futs) if f.result()}
        for st, ps, pi, te in dl_map:
            if (st, "s") not in ok_set or (st, "i") not in ok_set:
                ps.unlink(missing_ok=True); pi.unlink(missing_ok=True)
                continue
            try:
                with h5py.File(ps, "r") as fs, h5py.File(pi, "r") as fi:
                    if geom_cache is None:
                        sub_lon = math.degrees(float(fs.attrs["sub_longitude"][0]))
                        a_eq = float(fs.attrs["earth_equatorial_radius"][0])
                        b_po = float(fs.attrs["earth_polar_radius"][0])
                        h_sat = float(fs.attrs["nominal_satellite_height"][0]) - a_eq
                        ulx, uly = float(fs.attrs["image_upperleft_x"][0]), float(fs.attrs["image_upperleft_y"][0])
                        lrx, lry = float(fs.attrs["image_lowerright_x"][0]), float(fs.attrs["image_lowerright_y"][0])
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
                    bt38 = gk2a_read_tbb(fs, r0, r1, c0, c1, 2613.2)
                    bt105 = gk2a_read_tbb(fi, r0, r1, c0, c1, 966.2)
                    np.savez_compressed(scan_dir / f"{st}.npz", t_end=np.float64(te), bt38=bt38, bt105=bt105)
            except Exception as e:
                print(f"  gk2a err {st}: {e}", flush=True)
            finally:
                ps.unlink(missing_ok=True); pi.unlink(missing_ok=True)
        n_done = sum(1 for st in common if (scan_dir / f"{st}.npz").exists())
        print(f"  gk2a {n_done}/{len(common)} ok (batch {bi+len(batch)}/{len(pending)}) elapsed={time.time()-t0:.1f}s", flush=True)

    if geom_cache is None:
        return {"status": "failed", "n_scans_ok": 0}
    t_end_list, t_mir_list, t_tir_list = [], [], []
    for st in common:
        ck = scan_dir / f"{st}.npz"
        if ck.exists():
            with np.load(ck) as sd:
                t_end_list.append(float(sd["t_end"]))
                t_mir_list.append(sd["bt38"])
                t_tir_list.append(sd["bt105"])
    if not t_end_list:
        return {"status": "failed", "n_scans_ok": 0}
    t_mir = np.stack(t_mir_list, axis=0)
    t_tir = np.stack(t_tir_list, axis=0)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out_p, t_end_utc_s=np.array(t_end_list, dtype=np.float64), t_mir_k=t_mir, t_tir_k=t_tir, lon=geom_cache[4], lat=geom_cache[5])
    meta = {
        "bucket": "noaa-gk2a-pds", "product": "AMI/L1B/LA", "cadence_s": 120,
        "n_scans_listed": len(common), "n_scans_ok": len(t_end_list),
        "patch_shape": list(t_mir.shape), "max_t_mir_k": round(float(np.nanmax(t_mir)), 2),
        "file_bytes": out_p.stat().st_size,
    }
    print(f"[GK2A] SAVED: {meta['n_scans_ok']}/{len(common)} scans, max_T38={meta['max_t_mir_k']}K, patch={meta['file_bytes']//1024}KB", flush=True)
    return meta


def parse_local_goes_fdc_dir(src_dir: Path, bbox: list[float], out_p: Path, max_files: int = 2000) -> dict[str, Any]:
    if out_p.exists():
        return {"cached": True, "file_bytes": out_p.stat().st_size}
    files = sorted(src_dir.glob("*.nc"))[:max_files]
    lons, lats, ts_e, masks, frps = [], [], [], [], []
    geom = None
    for p in files:
        pt = parse_goes_times(p.name)
        if pt is None:
            continue
        _, te = pt
        try:
            with h5py.File(p, "r") as f:
                if geom is None:
                    geom = goes_window_and_lonlat(f, bbox, pad_px=2)
                r0, r1, c0, c1, lon_g, lat_g = geom
                mk = f["Mask"][r0:r1, c0:c1]
                pw = f["Power"][r0:r1, c0:c1] if "Power" in f else None
                hits = np.isin(mk, list(KEEP_LOW))
                if np.any(hits):
                    rs, cs = np.nonzero(hits)
                    for ri, ci in zip(rs, cs):
                        lons.append(float(lon_g[ri, ci])); lats.append(float(lat_g[ri, ci]))
                        ts_e.append(te); masks.append(int(mk[ri, ci]))
                        frps.append(float(pw[ri, ci]) if pw is not None else 0.0)
        except Exception:
            continue
    out_p.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out_p, lon=np.array(lons, dtype=np.float32), lat=np.array(lats, dtype=np.float32), t_end_utc_s=np.array(ts_e, dtype=np.float64), mask=np.array(masks, dtype=np.int16), power_mw=np.array(frps, dtype=np.float32))
    return {"n_files": len(files), "n_hits_all": len(masks), "file_bytes": out_p.stat().st_size}


def fetch_goes_cmi_mpc(
    fire_name: str,
    bbox: list[float],
    dt_range: str,
    sat_tag: str,
    out_name: str,
    workers: int = 8,
) -> dict[str, Any]:
    """Fetch full-protocol 5-min GOES-R C07/C14 brightness temperature patches (K) via MPC goes-cmi TiTiler."""
    import rasterio
    import requests

    out_p = CACHE_ROOT / fire_name / out_name
    if out_p.exists():
        with np.load(out_p) as d:
            print(f"[GOES-CMI] {fire_name}: cached ({len(d['t_end_utc_s'])} scans)", flush=True)
            return {"cached": True, "n_scans_ok": int(len(d["t_end_utc_s"])), "file_bytes": out_p.stat().st_size}

    r = requests.post(
        "https://planetarycomputer.microsoft.com/api/stac/v1/search",
        json={"collections": ["goes-cmi"], "bbox": bbox, "datetime": dt_range, "limit": 200},
        timeout=30,
    )
    r.raise_for_status()
    feats = [
        f for f in r.json().get("features", [])
        if "-C-" in f["id"] and sat_tag in f["id"] and "C07_2km" in f.get("assets", {}) and "C14_2km" in f.get("assets", {})
    ]
    feats.sort(key=lambda f: f["properties"]["datetime"])
    print(f"[GOES-CMI] {fire_name} ({sat_tag} CONUS/PACUS): {len(feats)} 5-min scans", flush=True)
    if not feats:
        return {"status": "empty", "n_scans_ok": 0}

    # Pad bbox by ~0.18 deg (~8 x 2 km pixels) for the Chebyshev 2..6 spatial background annulus
    w, s, e, n = bbox[0] - 0.18, bbox[1] - 0.18, bbox[2] + 0.18, bbox[3] + 0.18
    mid_lat = 0.5 * (s + n)
    gw = max(24, int(round((e - w) * 111.32 * math.cos(math.radians(mid_lat)) / 2.0)))
    gh = max(24, int(round((n - s) * 111.32 / 2.0)))
    lon_1d = np.linspace(w + 0.5 * (e - w) / gw, e - 0.5 * (e - w) / gw, gw, dtype=np.float32)
    lat_1d = np.linspace(n - 0.5 * (n - s) / gh, s + 0.5 * (n - s) / gh, gh, dtype=np.float32)
    lon_g, lat_g = np.meshgrid(lon_1d, lat_1d)

    def _one(f: dict[str, Any]):
        fid = f["id"]
        t_start = datetime.fromisoformat(f["properties"]["datetime"].replace("Z", "+00:00")).timestamp()
        # GOES-R ABI CONUS/PACUS scan completes ~157 s after start; +158 s is strictly conservative
        t_end = t_start + 158.0
        u = f"https://planetarycomputer.microsoft.com/api/data/v1/item/crop/{w},{s},{e},{n}.tif"
        params = [
            ("collection", "goes-cmi"), ("item", fid),
            ("assets", "C07_2km"), ("assets", "C14_2km"),
            ("dst_crs", "epsg:4326"), ("coord_crs", "epsg:4326"),
            ("width", str(gw)), ("height", str(gh)),
            ("resampling", "nearest"), ("unscale", "true"), ("return_mask", "false"),
        ]
        for attempt in range(3):
            try:
                resp = requests.get(u, params=params, timeout=45)
                resp.raise_for_status()
                return fid, t_end, resp.content
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        return fid, t_end, None

    t0 = time.time()
    raw_results = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_one, f) for f in feats]
        for idx, fut in enumerate(as_completed(futs), 1):
            raw_results.append(fut.result())
            if idx % 25 == 0 or idx == len(feats):
                print(f"  {fire_name} {idx}/{len(feats)} downloaded ({time.time()-t0:.1f}s)", flush=True)
    raw_results.sort(key=lambda x: x[1])
    t_ends, mirs, tirs = [], [], []
    for fid, te, content in raw_results:
        if not content:
            continue
        with rasterio.MemoryFile(content) as mf, mf.open() as ds:
            c7 = ds.read(1).astype(np.float32)
            c14 = ds.read(2).astype(np.float32)
        c7[(c7 < 150.0) | (c7 > 500.0)] = np.nan
        c14[(c14 < 150.0) | (c14 > 500.0)] = np.nan
        t_ends.append(te); mirs.append(c7); tirs.append(c14)
    if not t_ends:
        return {"status": "failed", "n_scans_ok": 0}
    t_mir = np.stack(mirs, axis=0)
    t_tir = np.stack(tirs, axis=0)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out_p, t_end_utc_s=np.array(t_ends, dtype=np.float64), t_mir_k=t_mir, t_tir_k=t_tir, lon=lon_g, lat=lat_g)
    meta = {
        "collection": "mpc:goes-cmi", "sat": sat_tag, "dt_range": dt_range,
        "n_scans_listed": len(feats), "n_scans_ok": len(t_ends),
        "patch_shape": list(t_mir.shape), "max_t_mir_k": round(float(np.nanmax(t_mir)), 2),
        "file_bytes": out_p.stat().st_size,
    }
    print(f"[GOES-CMI] {fire_name} SAVED: {len(t_ends)}/{len(feats)} scans, max_Tmir={meta['max_t_mir_k']}K, shape={meta['patch_shape']}", flush=True)
    return meta


def main() -> None:
    manifest: dict[str, Any] = {}
    manifest["lahaina_fdcc"] = parse_local_goes_fdc_dir(RLF_RAW / "lahaina_2023/goes18_fdcc", [-156.73, 20.80, -156.59, 20.95], CACHE_ROOT / "lahaina_2023/base_goes18_fdcc.npz")
    manifest["eaton_fdcc"] = parse_local_goes_fdc_dir(RLF_RAW / "eaton_2025/goes18_fdcc", [-118.20, 34.13, -118.00, 34.26], CACHE_ROOT / "eaton_2025/base_goes18_fdcc.npz")
    manifest["eaton_fdcm2"] = parse_local_goes_fdc_dir(RLF_RAW / "eaton_2025/goes18_fdcm2", [-118.20, 34.13, -118.00, 34.26], CACHE_ROOT / "eaton_2025/l1_goes18_fdcm2_1min.npz")

    # 1. GOES-18 ABI-L2-CMI 5-min (full protocol 00:00 - 06:00 UTC = 14:00 - 20:00 HST, ~72 scans via MPC TiTiler)
    manifest["lahaina_g18_radc"] = fetch_goes_cmi_mpc(
        "lahaina_2023", [-156.73, 20.80, -156.59, 20.95],
        "2023-08-09T00:00:00Z/2023-08-09T06:00:00Z", "G18", "l1_goes18_radc_5min.npz", workers=8,
    )

    # 2. GOES-16 ABI-L2-CMI 5-min (full protocol 13:30 - 20:00 UTC = 05:30 - 12:00 PST, ~78 scans via MPC TiTiler)
    manifest["camp_g16_radc"] = fetch_goes_cmi_mpc(
        "camp_2018", [-121.74, 39.65, -121.38, 39.88],
        "2018-11-08T13:30:00Z/2018-11-08T20:00:00Z", "G16", "l1_goes16_radc_5min.npz", workers=8,
    )

    # 3. GK-2A AMI L1B 2-min LA (05:00 - 10:30 UTC = 14:00 - 19:30 KST, covers RD1-RD5 & RD9-RD12)
    t_u0 = datetime(2025, 3, 25, 5, 0, tzinfo=UTC).timestamp()
    t_u1 = datetime(2025, 3, 25, 10, 30, tzinfo=UTC).timestamp()
    manifest["uiseong_gk2a"] = fetch_gk2a_l1b_patch([128.50, 36.26, 129.48, 36.66], t_u0, t_u1, workers=4)

    manifest["fetched_utc"] = datetime.now(UTC).isoformat()
    (CACHE_ROOT / "l1_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("\nDONE! Saved l1_manifest.json", flush=True)


if __name__ == "__main__":
    main()
