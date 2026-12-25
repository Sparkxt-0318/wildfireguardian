"""Pure Himawari-9 AHI L1B Band 7 (3.9 um) / Band 14 (11.2 um) Brightness-Temperature Reader.

Decodes real JMA Himawari Standard Data (HSD) v1.3 Full Disk (`AHI-L1b-FLDK`, 2 km R20)
segments directly from AWS Open Data (`s3://noaa-himawari9/AHI-L1b-FLDK/`) or local `.DAT`/`.DAT.bz2`
files and emits the exact 5-array NPZ schema consumed by frozen M03 (`detect_l1_mir_tir_anomalies`
in `results_sat_ablation/scripts/sat_layers.py`):

  - `t_end_utc_s`: `(n_t,)` float64  — scan observation end time in UTC Unix seconds
  - `t_mir_k`:     `(n_t, ny, nx)` float32 — Band 7 (3.9 um) brightness temperature (K)
  - `t_tir_k`:     `(n_t, ny, nx)` float32 — Band 14 (11.2 um) brightness temperature (K)
  - `lon`:         `(ny, nx)` float32 — WGS84 pixel center longitudes (deg)
  - `lat`:         `(ny, nx)` float32 — WGS84 pixel center latitudes (deg)

Strictly read-only sensor decoding — contains zero routing, traffic, or fire-spread parameters.
"""
from __future__ import annotations

import bz2
import hashlib
import math
import re
import struct
import subprocess
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from pyproj import Proj

UTC = timezone.utc

# Modified Julian Date epoch: 1858-11-17T00:00:00Z in Unix seconds
MJD_UNIX_EPOCH_S: float = -3506716800.0
SECONDS_PER_DAY: float = 86400.0

HIMAWARI9_S3_BUCKET: str = "noaa-himawari9"
HIMAWARI9_FLDK_PREFIX: str = "AHI-L1b-FLDK"
HIMAWARI9_R20_LINES_PER_SEG: int = 550
HIMAWARI9_R20_TOTAL_SEGMENTS: int = 10
HIMAWARI9_R20_TOTAL_LINES: int = 5500
HIMAWARI9_R20_TOTAL_COLS: int = 5500

# Official nominal JMA Himawari-8/9 AHI 2 km (R20) Full Disk GEOS projection parameters
HIMAWARI9_NOMINAL_R20_PROJ: dict[str, float] = {
    "sub_lon_deg": 140.7,
    "cfac": 20466275.0,
    "lfac": 20466275.0,
    "coff": 2750.5,
    "loff": 2750.5,
    "dist_center_km": 42164.0,
    "r_eq_km": 6378.137,
    "r_pol_km": 6356.7523,
}

# Expected frozen M03 L1B schema (identical to GOES-16/18/19 and GK-2A readers)
M03_L1_REQUIRED_KEYS: tuple[str, ...] = (
    "t_end_utc_s",
    "t_mir_k",
    "t_tir_k",
    "lon",
    "lat",
)

HSD_KEY_RE = re.compile(
    r"HS_H0([89])_(\d{8})_(\d{4})_B(\d{2})_FLDK_R20_S(\d{2})(\d{2})\.DAT(?:\.bz2)?$"
)


@dataclass(frozen=True)
class HSDHeader:
    """Parsed JMA Himawari Standard Data (HSD) v1.3 binary header (Blocks 1-11)."""

    satellite_name: str
    obs_start_mjd: float
    obs_end_mjd: float
    obs_start_utc_s: float
    obs_end_utc_s: float
    total_header_len: int
    data_len: int
    bits_per_pixel: int
    n_cols: int
    n_lines: int
    sub_lon_deg: float
    cfac: float
    lfac: float
    coff: float
    loff: float
    dist_center_km: float
    r_eq_km: float
    r_pol_km: float
    band_no: int
    central_wavelength_um: float
    valid_bits: int
    err_val: int
    out_val: int
    gain: float
    const: float
    c0: float
    c1: float
    c2: float
    c_light: float
    h_planck: float
    k_boltz: float
    total_segments: int
    segment_no: int
    first_line_no: int


def mjd_to_unix_s(mjd: float) -> float:
    """Convert Modified Julian Date (days since 1858-11-17T00:00:00Z) to UTC Unix seconds."""
    return MJD_UNIX_EPOCH_S + float(mjd) * SECONDS_PER_DAY


def _build_geos_proj(
    *,
    sub_lon_deg: float,
    dist_center_km: float,
    r_eq_km: float,
    r_pol_km: float,
) -> tuple[Proj, float]:
    h_m = (float(dist_center_km) - float(r_eq_km)) * 1000.0
    pr = Proj(
        proj="geos",
        h=h_m,
        lon_0=float(sub_lon_deg),
        sweep="y",
        a=float(r_eq_km) * 1000.0,
        b=float(r_pol_km) * 1000.0,
    )
    return pr, h_m


def lonlat_to_ahi_col_line(
    lon: np.ndarray | float,
    lat: np.ndarray | float,
    proj_params: Mapping[str, float] = HIMAWARI9_NOMINAL_R20_PROJ,
) -> tuple[np.ndarray, np.ndarray]:
    """Convert WGS84 `(lon, lat)` degrees to 1-based AHI Full Disk `(col_1, line_1)`."""
    pr, h_m = _build_geos_proj(
        sub_lon_deg=proj_params["sub_lon_deg"],
        dist_center_km=proj_params["dist_center_km"],
        r_eq_km=proj_params["r_eq_km"],
        r_pol_km=proj_params["r_pol_km"],
    )
    lon_arr = np.asarray(lon, dtype=np.float64)
    lat_arr = np.asarray(lat, dtype=np.float64)
    x_m, y_m = pr(lon_arr, lat_arr)
    x_deg = np.degrees(np.asarray(x_m, dtype=np.float64) / h_m)
    y_deg = np.degrees(np.asarray(y_m, dtype=np.float64) / h_m)
    col_1 = float(proj_params["coff"]) + x_deg * float(proj_params["cfac"]) / 65536.0
    line_1 = float(proj_params["loff"]) - y_deg * float(proj_params["lfac"]) / 65536.0
    return np.asarray(col_1, dtype=np.float64), np.asarray(line_1, dtype=np.float64)


def ahi_col_line_to_lonlat(
    col_1: np.ndarray | float,
    line_1: np.ndarray | float,
    proj_params: Mapping[str, float] = HIMAWARI9_NOMINAL_R20_PROJ,
) -> tuple[np.ndarray, np.ndarray]:
    """Convert 1-based AHI Full Disk `(col_1, line_1)` to WGS84 `(lon, lat)` degrees."""
    pr, h_m = _build_geos_proj(
        sub_lon_deg=proj_params["sub_lon_deg"],
        dist_center_km=proj_params["dist_center_km"],
        r_eq_km=proj_params["r_eq_km"],
        r_pol_km=proj_params["r_pol_km"],
    )
    c_arr = np.asarray(col_1, dtype=np.float64)
    l_arr = np.asarray(line_1, dtype=np.float64)
    x_deg = (c_arr - float(proj_params["coff"])) * 65536.0 / float(proj_params["cfac"])
    y_deg = (float(proj_params["loff"]) - l_arr) * 65536.0 / float(proj_params["lfac"])
    x_m = np.radians(x_deg) * h_m
    y_m = np.radians(y_deg) * h_m
    lon, lat = pr(x_m, y_m, inverse=True)
    lon_arr = np.asarray(lon, dtype=np.float64)
    lat_arr = np.asarray(lat, dtype=np.float64)
    bad = (~np.isfinite(lon_arr)) | (~np.isfinite(lat_arr)) | (np.abs(lon_arr) > 360.0) | (np.abs(lat_arr) > 90.0)
    if np.any(bad):
        lon_arr = np.where(bad, np.nan, lon_arr)
        lat_arr = np.where(bad, np.nan, lat_arr)
    return lon_arr, lat_arr


def compute_bbox_window(
    bbox: Sequence[float],
    *,
    pad_px: int = 8,
    proj_params: Mapping[str, float] = HIMAWARI9_NOMINAL_R20_PROJ,
    total_lines: int = HIMAWARI9_R20_TOTAL_LINES,
    total_cols: int = HIMAWARI9_R20_TOTAL_COLS,
) -> tuple[int, int, int, int, np.ndarray, np.ndarray]:
    """Compute 0-based Full Disk `[r0, r1) x [c0, c1)` slice and WGS84 `(lon, lat)` grids for `bbox`.

    `bbox` is `[west_lon, south_lat, east_lon, north_lat]`.
    Adds `pad_px` pixels on each side (default 8) to preserve the 2..6-pixel spatial background
    annulus required by frozen `detect_l1_mir_tir_anomalies`.
    """
    w, s, e, n = [float(v) for v in bbox]
    if not (w < e and s < n):
        raise ValueError(f"Invalid bbox [w, s, e, n]: {bbox!r}")
    lons_b = np.concatenate([
        np.linspace(w, e, 40),
        np.full(40, e),
        np.linspace(w, e, 40),
        np.full(40, w),
    ])
    lats_b = np.concatenate([
        np.full(40, s),
        np.linspace(s, n, 40),
        np.full(40, n),
        np.linspace(s, n, 40),
    ])
    cols_1, lins_1 = lonlat_to_ahi_col_line(lons_b, lats_b, proj_params=proj_params)
    valid = np.isfinite(cols_1) & np.isfinite(lins_1)
    if not np.any(valid):
        raise ValueError(f"Bounding box {bbox!r} falls outside the Himawari-9 Full Disk view")
    cols_0 = cols_1[valid] - 1.0
    lins_0 = lins_1[valid] - 1.0
    r0 = max(0, int(math.floor(float(np.min(lins_0)))) - int(pad_px))
    r1 = min(int(total_lines), int(math.ceil(float(np.max(lins_0)))) + 1 + int(pad_px))
    c0 = max(0, int(math.floor(float(np.min(cols_0)))) - int(pad_px))
    c1 = min(int(total_cols), int(math.ceil(float(np.max(cols_0)))) + 1 + int(pad_px))
    cc, rr = np.meshgrid(
        np.arange(c0 + 1, c1 + 1, dtype=np.float64),
        np.arange(r0 + 1, r1 + 1, dtype=np.float64),
    )
    lon_g, lat_g = ahi_col_line_to_lonlat(cc, rr, proj_params=proj_params)
    return r0, r1, c0, c1, lon_g.astype(np.float32), lat_g.astype(np.float32)


def select_segments_for_rows(
    r0: int,
    r1: int,
    *,
    lines_per_seg: int = HIMAWARI9_R20_LINES_PER_SEG,
    total_segments: int = HIMAWARI9_R20_TOTAL_SEGMENTS,
) -> list[int]:
    """Return sorted 1-based HSD segment indices (`1..10`) intersecting 0-based rows `[r0, r1)`."""
    if r1 <= r0:
        return []
    s_first = max(1, (int(r0) // int(lines_per_seg)) + 1)
    s_last = min(int(total_segments), ((int(r1) - 1) // int(lines_per_seg)) + 1)
    return list(range(s_first, s_last + 1))


def select_segments_for_bbox(
    bbox: Sequence[float],
    *,
    pad_px: int = 8,
    proj_params: Mapping[str, float] = HIMAWARI9_NOMINAL_R20_PROJ,
) -> list[int]:
    """Return sorted 1-based HSD segment numbers covering `bbox` with `pad_px` context border."""
    r0, r1, _, _, _, _ = compute_bbox_window(bbox, pad_px=pad_px, proj_params=proj_params)
    return select_segments_for_rows(r0, r1)


def parse_hsd_header(raw_bytes: bytes | memoryview) -> HSDHeader:
    """Parse JMA Himawari Standard Data (HSD) v1.3 header blocks 1-11 from uncompressed bytes."""
    buf = memoryview(raw_bytes)
    if len(buf) < 282:
        raise ValueError(f"HSD buffer too short ({len(buf)} bytes)")
    pos = 0
    blocks: dict[int, memoryview] = {}
    for _ in range(11):
        if pos + 3 > len(buf):
            raise ValueError(f"Truncated HSD header at byte offset {pos}")
        bnum = int(buf[pos])
        blen = int(struct.unpack_from("<H", buf, pos + 1)[0])
        if blen < 3 or pos + blen > len(buf):
            raise ValueError(f"Invalid HSD block {bnum} length {blen} at offset {pos}")
        blocks[bnum] = buf[pos : pos + blen]
        pos += blen
        if bnum == 11:
            break
    for req in (1, 2, 3, 5, 7):
        if req not in blocks:
            raise ValueError(f"Missing required HSD header block {req}")

    b1, b2, b3, b5, b7 = blocks[1], blocks[2], blocks[3], blocks[5], blocks[7]
    sat_name = bytes(b1[6:22]).decode("ascii", errors="ignore").strip("\x00 ")
    obs_start_mjd = float(struct.unpack_from("<d", b1, 46)[0])
    obs_end_mjd = float(struct.unpack_from("<d", b1, 54)[0])
    total_header_len = int(struct.unpack_from("<I", b1, 70)[0])
    data_len = int(struct.unpack_from("<I", b1, 74)[0])

    bits_per_pixel, n_cols, n_lines = struct.unpack_from("<HHH", b2, 3)

    sub_lon_deg = float(struct.unpack_from("<d", b3, 3)[0])
    cfac, lfac = struct.unpack_from("<II", b3, 11)
    coff, loff = struct.unpack_from("<ff", b3, 19)
    dist_center_km, r_eq_km, r_pol_km = struct.unpack_from("<ddd", b3, 27)

    band_no = int(struct.unpack_from("<H", b5, 3)[0])
    central_wl_um = float(struct.unpack_from("<d", b5, 5)[0])
    valid_bits, err_val, out_val = struct.unpack_from("<HHH", b5, 13)
    gain, const = struct.unpack_from("<dd", b5, 19)
    c0, c1, c2 = struct.unpack_from("<ddd", b5, 35)
    c_light, h_planck, k_boltz = struct.unpack_from("<ddd", b5, 83)

    total_segments = int(b7[3])
    segment_no = int(b7[4])
    first_line_no = int(struct.unpack_from("<H", b7, 5)[0])

    return HSDHeader(
        satellite_name=sat_name,
        obs_start_mjd=obs_start_mjd,
        obs_end_mjd=obs_end_mjd,
        obs_start_utc_s=mjd_to_unix_s(obs_start_mjd),
        obs_end_utc_s=mjd_to_unix_s(obs_end_mjd),
        total_header_len=total_header_len,
        data_len=data_len,
        bits_per_pixel=int(bits_per_pixel),
        n_cols=int(n_cols),
        n_lines=int(n_lines),
        sub_lon_deg=sub_lon_deg,
        cfac=float(cfac),
        lfac=float(lfac),
        coff=float(coff),
        loff=float(loff),
        dist_center_km=float(dist_center_km),
        r_eq_km=float(r_eq_km),
        r_pol_km=float(r_pol_km),
        band_no=band_no,
        central_wavelength_um=central_wl_um,
        valid_bits=int(valid_bits),
        err_val=int(err_val),
        out_val=int(out_val),
        gain=float(gain),
        const=float(const),
        c0=float(c0),
        c1=float(c1),
        c2=float(c2),
        c_light=float(c_light),
        h_planck=float(h_planck),
        k_boltz=float(k_boltz),
        total_segments=total_segments,
        segment_no=segment_no,
        first_line_no=first_line_no,
    )


def counts_to_brightness_temp_k(counts: np.ndarray, hdr: HSDHeader) -> np.ndarray:
    """Convert raw 16-bit AHI IR counts to brightness temperature (K) via Block 5 Planck law."""
    cnt = np.asarray(counts, dtype=np.uint16)
    rad = cnt.astype(np.float64) * hdr.gain + hdr.const
    good = (cnt != hdr.err_val) & (cnt != hdr.out_val) & (rad > 0.0)
    wl_m = hdr.central_wavelength_um * 1.0e-6
    rad_si = np.maximum(rad * 1.0e6, 1.0e-12)
    tbb = np.full(cnt.shape, np.nan, dtype=np.float32)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        c1_planck = 2.0 * hdr.h_planck * (hdr.c_light ** 2)
        c2_planck = hdr.h_planck * hdr.c_light / hdr.k_boltz
        te = (c2_planck / wl_m) / np.log(c1_planck / ((wl_m ** 5) * rad_si) + 1.0)
        val = hdr.c0 + hdr.c1 * te + hdr.c2 * (te ** 2)
    valid = good & np.isfinite(val) & (val > 50.0) & (val < 600.0)
    tbb[valid] = val[valid].astype(np.float32)
    return tbb


def decompress_hsd_bytes(data: bytes) -> bytes:
    """Decompress `.DAT.bz2` bytes if bzip2-compressed, else return raw `.DAT` bytes unchanged."""
    if len(data) >= 3 and data[:3] == b"BZh":
        return bz2.decompress(data)
    return data


def read_hsd_segment(
    source: Path | str | bytes,
    *,
    expected_band: int | None = None,
    row_slice_full: tuple[int, int] | None = None,
    col_slice_full: tuple[int, int] | None = None,
) -> tuple[HSDHeader, np.ndarray]:
    """Read one HSD segment (`.DAT` or `.DAT.bz2`) and return `(header, tbb_k_float32)`.

    If `row_slice_full=(r0, r1)` and `col_slice_full=(c0, c1)` are provided in 0-based Full Disk
    coordinates, only the intersecting sub-window is converted to brightness temperature.
    """
    raw_in = source if isinstance(source, (bytes, bytearray)) else Path(source).read_bytes()
    raw = decompress_hsd_bytes(bytes(raw_in))
    hdr = parse_hsd_header(raw)
    if expected_band is not None and hdr.band_no != int(expected_band):
        raise ValueError(f"Expected AHI Band {expected_band}, got Band {hdr.band_no}")
    if hdr.bits_per_pixel != 16:
        raise ValueError(f"Expected 16-bit HSD counts, got {hdr.bits_per_pixel} bits")
    expected_bytes = hdr.total_header_len + hdr.n_lines * hdr.n_cols * 2
    if len(raw) < expected_bytes:
        raise ValueError(f"Truncated HSD payload: got {len(raw)} bytes, need {expected_bytes}")

    counts = np.frombuffer(
        raw,
        dtype="<u2",
        offset=hdr.total_header_len,
        count=hdr.n_lines * hdr.n_cols,
    ).reshape(hdr.n_lines, hdr.n_cols)

    seg_r0 = hdr.first_line_no - 1
    seg_r1 = seg_r0 + hdr.n_lines
    if row_slice_full is not None:
        r0 = max(seg_r0, int(row_slice_full[0]))
        r1 = min(seg_r1, int(row_slice_full[1]))
        lr0, lr1 = r0 - seg_r0, max(r0 - seg_r0, r1 - seg_r0)
    else:
        lr0, lr1 = 0, hdr.n_lines

    if col_slice_full is not None:
        c0 = max(0, int(col_slice_full[0]))
        c1 = min(hdr.n_cols, int(col_slice_full[1]))
    else:
        c0, c1 = 0, hdr.n_cols

    sub = counts[lr0:lr1, c0:c1]
    return hdr, counts_to_brightness_temp_k(sub, hdr)


def decode_hsd_band_window(
    segment_sources: Sequence[Path | str | bytes],
    *,
    expected_band: int,
    r0: int,
    r1: int,
    c0: int,
    c1: int,
) -> tuple[float, np.ndarray, HSDHeader]:
    """Assemble a `(r1 - r0, c1 - c0)` brightness-temperature window from >=1 HSD segments."""
    if not segment_sources:
        raise ValueError("segment_sources must be non-empty")
    out = np.full((r1 - r0, c1 - c0), np.nan, dtype=np.float32)
    t_end_max = -math.inf
    ref_hdr: HSDHeader | None = None
    for src in segment_sources:
        hdr, patch = read_hsd_segment(
            src,
            expected_band=expected_band,
            row_slice_full=(r0, r1),
            col_slice_full=(c0, c1),
        )
        if ref_hdr is None:
            ref_hdr = hdr
        t_end_max = max(t_end_max, hdr.obs_end_utc_s)
        seg_r0 = hdr.first_line_no - 1
        seg_r1 = seg_r0 + hdr.n_lines
        ov_r0 = max(r0, seg_r0)
        ov_r1 = min(r1, seg_r1)
        if ov_r1 > ov_r0 and patch.shape == (ov_r1 - ov_r0, c1 - c0):
            out[ov_r0 - r0 : ov_r1 - r0, :] = patch
    assert ref_hdr is not None
    return float(t_end_max), out, ref_hdr


def build_m03_l1_patch_from_hsd_pairs(
    scan_pairs: Sequence[tuple[Sequence[Path | str | bytes], Sequence[Path | str | bytes]]],
    bbox: Sequence[float],
    *,
    pad_px: int = 8,
) -> dict[str, np.ndarray]:
    """Decode paired Band 7 (3.9 um) + Band 14 (11.2 um) HSD scans into the exact M03 L1B schema.

    Parameters
    ----------
    scan_pairs:
        Sequence of `(b07_segment_sources, b14_segment_sources)` tuples (one per 10-min scan).
    bbox:
        `[west_lon, south_lat, east_lon, north_lat]` in WGS84 degrees.
    pad_px:
        Spatial context border in pixels (default 8, matching GOES/GK-2A).

    Returns
    -------
    dict with keys `t_end_utc_s`, `t_mir_k`, `t_tir_k`, `lon`, `lat` matching GOES/GK-2A NPZ schema.
    """
    if not scan_pairs:
        raise ValueError("scan_pairs must contain at least one paired (B07, B14) scan")

    # Derive exact projection parameters from the first real Band 7 header
    first_b07 = scan_pairs[0][0][0]
    first_raw = decompress_hsd_bytes(
        bytes(first_b07) if isinstance(first_b07, (bytes, bytearray)) else Path(first_b07).read_bytes()
    )
    h0 = parse_hsd_header(first_raw)
    proj_params = {
        "sub_lon_deg": h0.sub_lon_deg,
        "cfac": h0.cfac,
        "lfac": h0.lfac,
        "coff": h0.coff,
        "loff": h0.loff,
        "dist_center_km": h0.dist_center_km,
        "r_eq_km": h0.r_eq_km,
        "r_pol_km": h0.r_pol_km,
    }
    r0, r1, c0, c1, lon_g, lat_g = compute_bbox_window(bbox, pad_px=pad_px, proj_params=proj_params)

    records: list[tuple[float, np.ndarray, np.ndarray]] = []
    for b07_segs, b14_segs in scan_pairs:
        t7, bt7, _ = decode_hsd_band_window(b07_segs, expected_band=7, r0=r0, r1=r1, c0=c0, c1=c1)
        t14, bt14, _ = decode_hsd_band_window(b14_segs, expected_band=14, r0=r0, r1=r1, c0=c0, c1=c1)
        records.append((max(t7, t14), bt7, bt14))

    records.sort(key=lambda rec: rec[0])
    out = {
        "t_end_utc_s": np.array([rec[0] for rec in records], dtype=np.float64),
        "t_mir_k": np.stack([rec[1] for rec in records], axis=0).astype(np.float32),
        "t_tir_k": np.stack([rec[2] for rec in records], axis=0).astype(np.float32),
        "lon": lon_g.astype(np.float32),
        "lat": lat_g.astype(np.float32),
    }
    validate_m03_l1_schema(out)
    return out


def validate_m03_l1_schema(arrays: Mapping[str, np.ndarray]) -> None:
    """Validate that an L1B array mapping matches the exact frozen GOES/GK-2A M03 schema."""
    for key in M03_L1_REQUIRED_KEYS:
        if key not in arrays:
            raise ValueError(f"Missing required M03 L1B key {key!r}")
    t_end = np.asarray(arrays["t_end_utc_s"])
    t_mir = np.asarray(arrays["t_mir_k"])
    t_tir = np.asarray(arrays["t_tir_k"])
    lon = np.asarray(arrays["lon"])
    lat = np.asarray(arrays["lat"])
    if t_end.ndim != 1 or t_end.dtype != np.float64:
        raise ValueError(f"t_end_utc_s must be 1D float64, got shape={t_end.shape} dtype={t_end.dtype}")
    if t_mir.ndim != 3 or t_mir.dtype != np.float32:
        raise ValueError(f"t_mir_k must be 3D float32, got shape={t_mir.shape} dtype={t_mir.dtype}")
    if t_tir.shape != t_mir.shape or t_tir.dtype != np.float32:
        raise ValueError(f"t_tir_k shape/dtype mismatch: {t_tir.shape}/{t_tir.dtype} vs {t_mir.shape}/float32")
    n_t, ny, nx = t_mir.shape
    if len(t_end) != n_t:
        raise ValueError(f"t_end_utc_s length {len(t_end)} != n_t {n_t}")
    if lon.shape != (ny, nx) or lon.dtype != np.float32:
        raise ValueError(f"lon must be {(ny, nx)} float32, got {lon.shape}/{lon.dtype}")
    if lat.shape != (ny, nx) or lat.dtype != np.float32:
        raise ValueError(f"lat must be {(ny, nx)} float32, got {lat.shape}/{lat.dtype}")
    if n_t > 1 and np.any(np.diff(t_end) < 0.0):
        raise ValueError("t_end_utc_s must be sorted non-decreasing")


def save_m03_l1_npz(out_path: Path | str, arrays: Mapping[str, np.ndarray]) -> Path:
    """Atomically write a validated M03 L1B `.npz` patch."""
    validate_m03_l1_schema(arrays)
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp.npz")
    np.savez_compressed(
        tmp,
        t_end_utc_s=np.asarray(arrays["t_end_utc_s"], dtype=np.float64),
        t_mir_k=np.asarray(arrays["t_mir_k"], dtype=np.float32),
        t_tir_k=np.asarray(arrays["t_tir_k"], dtype=np.float32),
        lon=np.asarray(arrays["lon"], dtype=np.float32),
        lat=np.asarray(arrays["lat"], dtype=np.float32),
    )
    tmp.replace(dst)
    return dst


# ---------------------------------------------------------------------------
# Public AWS S3 Fetcher (`s3://noaa-himawari9/AHI-L1b-FLDK/`)
# ---------------------------------------------------------------------------

def _s3_list_keys(bucket: str, prefix: str, timeout_s: float = 30.0) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
    tok: str | None = None
    while True:
        url = (
            f"https://{bucket}.s3.amazonaws.com/?list-type=2"
            f"&prefix={urllib.parse.quote(prefix, safe='/')}"
        )
        if tok:
            url += "&continuation-token=" + urllib.parse.quote(tok, safe="")
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            xml_txt = resp.read().decode("utf-8")
        root = ET.fromstring(xml_txt)
        for node in root.findall(".//s:Contents", ns):
            ke = node.find("s:Key", ns)
            se = node.find("s:Size", ns)
            if ke is not None and ke.text:
                out.append((ke.text, int(se.text) if (se is not None and se.text) else 0))
        nt = root.find(".//s:NextContinuationToken", ns)
        if nt is None or not nt.text:
            break
        tok = nt.text
    return out


def _curl4_download(url: str, dst: Path, expected_size: int = 0, max_time_s: int = 240) -> bool:
    if dst.exists() and (expected_size <= 0 or dst.stat().st_size == expected_size):
        return True
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    for attempt in range(3):
        try:
            res = subprocess.run(
                [
                    "curl", "-sS", "-4", "-f",
                    "--connect-timeout", "30",
                    "--speed-limit", "512", "--speed-time", "45",
                    "--max-time", str(max_time_s),
                    "-o", str(tmp),
                    url,
                ],
                capture_output=True,
                timeout=max_time_s + 15,
            )
            if res.returncode == 0 and tmp.exists() and (expected_size <= 0 or tmp.stat().st_size == expected_size):
                tmp.replace(dst)
                return True
        except Exception:
            pass
        tmp.unlink(missing_ok=True)
        time.sleep(2.0 * (attempt + 1))
    return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _gcs_list_keys(bucket: str, prefix: str, timeout_s: float = 30.0) -> list[tuple[str, int]]:
    import json as _json

    out: list[tuple[str, int]] = []
    tok: str | None = None
    while True:
        url = (
            f"https://storage.googleapis.com/storage/v1/b/{bucket}/o"
            f"?prefix={urllib.parse.quote(prefix, safe='/')}&fields=items(name,size),nextPageToken"
        )
        if tok:
            url += "&pageToken=" + urllib.parse.quote(tok, safe="")
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        for it in data.get("items", []):
            out.append((str(it["name"]), int(it.get("size", 0))))
        tok = data.get("nextPageToken")
        if not tok:
            break
    return out


def list_himawari9_fldk_scans(
    start_utc: datetime,
    end_utc: datetime,
    segments: Sequence[int],
    *,
    bucket: str = HIMAWARI9_S3_BUCKET,
    use_gcs_listing: bool = False,
) -> dict[str, dict[str, list[tuple[str, int]]]]:
    """List paired Band 7 & Band 14 Himawari-9 FLDK keys on AWS S3 (or GCS mirror) for `[start_utc, end_utc]`."""
    seg_tags = {f"S{int(s):02d}10" for s in segments}
    cur = start_utc.astimezone(UTC).replace(second=0, microsecond=0)
    cur = cur.replace(minute=(cur.minute // 10) * 10)
    end = end_utc.astimezone(UTC)

    by_stamp: dict[str, dict[str, list[tuple[str, int]]]] = {}
    if use_gcs_listing:
        all_items: list[tuple[str, int]] = []
        h_cur = cur.replace(minute=0)
        while h_cur <= end:
            pref_h = f"{HIMAWARI9_FLDK_PREFIX}/{h_cur.strftime('%Y/%m/%d/%H')}"
            try:
                all_items.extend(_gcs_list_keys(bucket, pref_h))
            except Exception:
                pass
            h_cur += timedelta(hours=1)
        tmp_map: dict[str, dict[str, list[tuple[str, int]]]] = {}
        for key, sz in all_items:
            if not any(tag in key for tag in seg_tags):
                continue
            m = re.search(r"HS_H09_(\d{8}_\d{4})_(B07|B14)_FLDK_R20_", key)
            if not m:
                continue
            stamp, band = m.group(1), m.group(2)
            dt_s = datetime.strptime(stamp, "%Y%m%d_%H%M").replace(tzinfo=UTC)
            if not (cur <= dt_s <= end):
                continue
            tmp_map.setdefault(stamp, {"B07": [], "B14": []})[band].append((key, sz))
        for stamp, dm in sorted(tmp_map.items()):
            dm["B07"].sort()
            dm["B14"].sort()
            if len(dm["B07"]) == len(seg_tags) and len(dm["B14"]) == len(seg_tags):
                by_stamp[stamp] = dm
        return by_stamp

    while cur <= end:
        ymdh = cur.strftime("%Y/%m/%d/%H%M")
        stamp = cur.strftime("%Y%m%d_%H%M")
        pref = f"{HIMAWARI9_FLDK_PREFIX}/{ymdh}/HS_H09_{stamp}_"
        b07_keys: list[tuple[str, int]] = []
        b14_keys: list[tuple[str, int]] = []
        for b_tag, dest in (("B07_FLDK_R20_", b07_keys), ("B14_FLDK_R20_", b14_keys)):
            try:
                items = _s3_list_keys(bucket, pref + b_tag)
            except Exception:
                items = []
            for key, sz in items:
                if any(tag in key for tag in seg_tags):
                    dest.append((key, sz))
        b07_keys.sort()
        b14_keys.sort()
        if len(b07_keys) == len(seg_tags) and len(b14_keys) == len(seg_tags):
            by_stamp[stamp] = {"B07": b07_keys, "B14": b14_keys}
        cur += timedelta(minutes=10)
    return by_stamp


def fetch_himawari9_l1b_patch(
    bbox: Sequence[float],
    start_utc: str | datetime,
    end_utc: str | datetime,
    out_npz_path: Path | str,
    *,
    work_dir: Path | str | None = None,
    pad_px: int = 8,
    workers: int = 8,
    keep_raw_segments: bool = False,
    bucket: str = HIMAWARI9_S3_BUCKET,
    download_base_url: str | None = None,
) -> dict[str, Any]:
    """Fetch real 10-min Himawari-9 AHI L1B B07+B14 Full Disk segments covering `bbox`
    and write the exact frozen M03 `.npz` schema to `out_npz_path`.

    Uses resumable per-scan `.npz` checkpoints under `work_dir` and records exact source S3 URLs
    and SHA-256 checksums for every downloaded `.DAT.bz2` segment.
    """
    out_p = Path(out_npz_path)
    t0_dt = datetime.fromisoformat(start_utc.replace("Z", "+00:00")) if isinstance(start_utc, str) else start_utc
    t1_dt = datetime.fromisoformat(end_utc.replace("Z", "+00:00")) if isinstance(end_utc, str) else end_utc

    segs = select_segments_for_bbox(bbox, pad_px=pad_px)
    r0, r1, c0, c1, lon_g, lat_g = compute_bbox_window(bbox, pad_px=pad_px)

    if out_p.exists() and out_p.stat().st_size > 1000:
        with np.load(out_p) as d:
            validate_m03_l1_schema({k: d[k] for k in d.files})
            return {
                "cached": True,
                "path": str(out_p),
                "bucket": bucket,
                "segments": segs,
                "n_scans_ok": int(len(d["t_end_utc_s"])),
                "patch_shape": list(d["t_mir_k"].shape),
                "max_t_mir_k": round(float(np.nanmax(d["t_mir_k"])), 2),
                "min_t_tir_k": round(float(np.nanmin(d["t_tir_k"])), 2),
                "file_bytes": int(out_p.stat().st_size),
                "sha256": _sha256_file(out_p),
            }

    wdir = Path(work_dir) if work_dir is not None else (out_p.parent / "_h09_tmp")
    scan_dir = wdir / "scans"
    dl_dir = wdir / "dl"
    scan_dir.mkdir(parents=True, exist_ok=True)
    dl_dir.mkdir(parents=True, exist_ok=True)

    use_gcs_list = bool(download_base_url and "storage.googleapis.com" in download_base_url)
    listed = list_himawari9_fldk_scans(t0_dt, t1_dt, segs, bucket=bucket, use_gcs_listing=use_gcs_list)
    stamps = sorted(listed.keys())
    if not stamps:
        return {
            "status": "empty_on_archive",
            "bucket": bucket,
            "segments": segs,
            "n_scans_listed": 0,
            "n_scans_ok": 0,
        }

    pending = [st for st in stamps if not (scan_dir / f"{st}.npz").exists()]
    raw_provenance: list[dict[str, Any]] = []
    prov_path = wdir / "raw_segment_provenance.json"
    if prov_path.exists():
        import json as _json
        try:
            raw_provenance = _json.loads(prov_path.read_text(encoding="utf-8"))
        except Exception:
            raw_provenance = []
    seen_keys = {r.get("s3_key") for r in raw_provenance}

    batch_sz = max(4, workers)
    for bi in range(0, len(pending), batch_sz):
        batch = pending[bi : bi + batch_sz]
        jobs: list[tuple[str, str, str, int, Path]] = []
        for st in batch:
            for band in ("B07", "B14"):
                for key, sz in listed[st][band]:
                    dst = dl_dir / Path(key).name
                    jobs.append((st, band, key, sz, dst))

        base_dl = (download_base_url or f"https://{bucket}.s3.amazonaws.com").rstrip("/")
        ok_paths: set[Path] = set()
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {
                ex.submit(_curl4_download, f"{base_dl}/{key}", dst, sz, 240): (st, band, key, sz, dst)
                for st, band, key, sz, dst in jobs
            }
            for fut in as_completed(futs):
                st, band, key, sz, dst = futs[fut]
                if fut.result():
                    ok_paths.add(dst)
                    if key not in seen_keys:
                        raw_provenance.append({
                            "stamp": st,
                            "band": band,
                            "s3_key": key,
                            "url": f"{base_dl}/{key}",
                            "canonical_s3_uri": f"s3://{bucket}/{key}",
                            "bytes": int(dst.stat().st_size),
                            "sha256": _sha256_file(dst),
                        })
                        seen_keys.add(key)

        for st in batch:
            b07_ps = [dl_dir / Path(k).name for k, _ in listed[st]["B07"]]
            b14_ps = [dl_dir / Path(k).name for k, _ in listed[st]["B14"]]
            if all(p in ok_paths for p in b07_ps + b14_ps):
                try:
                    t7, bt7, hdr7 = decode_hsd_band_window(b07_ps, expected_band=7, r0=r0, r1=r1, c0=c0, c1=c1)
                    t14, bt14, _ = decode_hsd_band_window(b14_ps, expected_band=14, r0=r0, r1=r1, c0=c0, c1=c1)
                    # Recompute exact lon/lat from actual file header on first scan
                    proj_p = {
                        "sub_lon_deg": hdr7.sub_lon_deg,
                        "cfac": hdr7.cfac,
                        "lfac": hdr7.lfac,
                        "coff": hdr7.coff,
                        "loff": hdr7.loff,
                        "dist_center_km": hdr7.dist_center_km,
                        "r_eq_km": hdr7.r_eq_km,
                        "r_pol_km": hdr7.r_pol_km,
                    }
                    r0_h, r1_h, c0_h, c1_h, lon_g, lat_g = compute_bbox_window(
                        bbox, pad_px=pad_px, proj_params=proj_p
                    )
                    if (r0_h, r1_h, c0_h, c1_h) != (r0, r1, c0, c1):
                        r0, r1, c0, c1 = r0_h, r1_h, c0_h, c1_h
                        t7, bt7, _ = decode_hsd_band_window(b07_ps, expected_band=7, r0=r0, r1=r1, c0=c0, c1=c1)
                        t14, bt14, _ = decode_hsd_band_window(b14_ps, expected_band=14, r0=r0, r1=r1, c0=c0, c1=c1)
                    tmp_s = scan_dir / f"{st}.tmp.npz"
                    np.savez_compressed(tmp_s, t_end=np.float64(max(t7, t14)), bt7=bt7, bt14=bt14)
                    tmp_s.replace(scan_dir / f"{st}.npz")
                except Exception as exc:
                    print(f"  [H09] decode error {st}: {exc}", flush=True)
            if not keep_raw_segments:
                for p in b07_ps + b14_ps:
                    p.unlink(missing_ok=True)

        import json as _json
        prov_path.write_text(_json.dumps(raw_provenance, indent=2), encoding="utf-8")

    t_list, mir_list, tir_list = [], [], []
    for st in stamps:
        sp = scan_dir / f"{st}.npz"
        if sp.exists():
            with np.load(sp) as sd:
                t_list.append(float(sd["t_end"]))
                mir_list.append(sd["bt7"])
                tir_list.append(sd["bt14"])
    if not t_list:
        return {
            "status": "download_failed",
            "bucket": bucket,
            "segments": segs,
            "n_scans_listed": len(stamps),
            "n_scans_ok": 0,
        }

    order = np.argsort(np.asarray(t_list, dtype=np.float64))
    arrays = {
        "t_end_utc_s": np.asarray([t_list[i] for i in order], dtype=np.float64),
        "t_mir_k": np.stack([mir_list[i] for i in order], axis=0).astype(np.float32),
        "t_tir_k": np.stack([tir_list[i] for i in order], axis=0).astype(np.float32),
        "lon": lon_g.astype(np.float32),
        "lat": lat_g.astype(np.float32),
    }
    save_m03_l1_npz(out_p, arrays)
    return {
        "cached": False,
        "path": str(out_p),
        "bucket": bucket,
        "prefix": HIMAWARI9_FLDK_PREFIX,
        "segments": segs,
        "n_scans_listed": len(stamps),
        "n_scans_ok": int(len(t_list)),
        "patch_shape": list(arrays["t_mir_k"].shape),
        "max_t_mir_k": round(float(np.nanmax(arrays["t_mir_k"])), 2),
        "min_t_tir_k": round(float(np.nanmin(arrays["t_tir_k"])), 2),
        "file_bytes": int(out_p.stat().st_size),
        "sha256": _sha256_file(out_p),
        "n_raw_segments_hashed": len(raw_provenance),
        "raw_provenance_path": str(prov_path),
    }
