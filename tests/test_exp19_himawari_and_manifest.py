"""Unit and invariant tests for Experiment 19:
1. Pure Himawari-9 AHI L1B Band 7 (3.9 um) / Band 14 (11.2 um) HSD reader
   (`src/satellite/himawari9_ahi_reader.py`) and exact frozen M03 schema emission.
2. Gate G0 real-data provenance manifest validation (fail-closed, zero synthetic data).
3. Gate G2 zero-retuning / isolation audit on `src/satellite/himawari9_ahi_reader.py`.
"""
from __future__ import annotations

import ast
import bz2
import hashlib
import importlib.util
import json
import math
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.satellite.himawari9_ahi_reader import (
    HIMAWARI9_NOMINAL_R20_PROJ,
    M03_L1_REQUIRED_KEYS,
    ahi_col_line_to_lonlat,
    build_m03_l1_patch_from_hsd_pairs,
    compute_bbox_window,
    counts_to_brightness_temp_k,
    decode_hsd_band_window,
    lonlat_to_ahi_col_line,
    mjd_to_unix_s,
    parse_hsd_header,
    read_hsd_segment,
    save_m03_l1_npz,
    select_segments_for_bbox,
    validate_m03_l1_schema,
)


def _radiance_from_tbb(tbb_k: np.ndarray, *, wl_um: float, c0: float, c1: float, c2: float) -> np.ndarray:
    """Invert Block 5 Planck + quadratic T_eff correction to W / (m^2 sr um)."""
    c_light = 2.99792458e8
    h_planck = 6.62606957e-34
    k_boltz = 1.3806488e-23
    # Solve c2 * te^2 + c1 * te + (c0 - tbb) = 0 (take physical root near tbb)
    t = np.asarray(tbb_k, dtype=np.float64)
    if abs(c2) < 1e-15:
        te = (t - c0) / c1
    else:
        disc = np.maximum(0.0, c1 * c1 - 4.0 * c2 * (c0 - t))
        te = (-c1 + np.sqrt(disc)) / (2.0 * c2)
    wl_m = wl_um * 1.0e-6
    c1_p = 2.0 * h_planck * (c_light ** 2)
    c2_p = h_planck * c_light / k_boltz
    rad_si = c1_p / ((wl_m ** 5) * np.expm1(c2_p / (wl_m * te)))
    return rad_si * 1.0e-6


def _pack_test_hsd_segment(
    *,
    band_no: int,
    wl_um: float,
    tbb_grid: np.ndarray,
    first_line_no: int,
    segment_no: int,
    obs_end_mjd: float,
    n_cols: int = 5500,
    n_lines: int = 550,
    gain: float = -0.00073938191,
    const: float = 12.088894,
    c0: float = -0.462794,
    c1: float = 1.0014326,
    c2: float = -9.01426e-7,
    c0_slice: int = 2800,
    r_local_slice: int = 175,
    err_pixels: tuple[tuple[int, int], ...] = (),
    out_pixels: tuple[tuple[int, int], ...] = (),
    compress_bz2: bool = False,
) -> bytes:
    """Build a spec-exact JMA HSD v1.3 binary segment (Blocks 1-11 + uint16 counts)."""
    b1 = bytearray(282)
    b1[0] = 1
    struct.pack_into("<H", b1, 1, 282)
    b1[6:16] = b"Himawari-9"
    struct.pack_into("<d", b1, 46, obs_end_mjd - 600.0 / 86400.0)
    struct.pack_into("<d", b1, 54, obs_end_mjd)

    b2 = bytearray(50)
    b2[0] = 2
    struct.pack_into("<H", b2, 1, 50)
    struct.pack_into("<HHH", b2, 3, 16, n_cols, n_lines)

    b3 = bytearray(127)
    b3[0] = 3
    struct.pack_into("<H", b3, 1, 127)
    struct.pack_into("<d", b3, 3, HIMAWARI9_NOMINAL_R20_PROJ["sub_lon_deg"])
    struct.pack_into("<II", b3, 11, int(HIMAWARI9_NOMINAL_R20_PROJ["cfac"]), int(HIMAWARI9_NOMINAL_R20_PROJ["lfac"]))
    struct.pack_into("<ff", b3, 19, HIMAWARI9_NOMINAL_R20_PROJ["coff"], HIMAWARI9_NOMINAL_R20_PROJ["loff"])
    struct.pack_into(
        "<ddd",
        b3,
        27,
        HIMAWARI9_NOMINAL_R20_PROJ["dist_center_km"],
        HIMAWARI9_NOMINAL_R20_PROJ["r_eq_km"],
        HIMAWARI9_NOMINAL_R20_PROJ["r_pol_km"],
    )

    b4 = bytearray(139)
    b4[0] = 4
    struct.pack_into("<H", b4, 1, 139)

    b5 = bytearray(147)
    b5[0] = 5
    struct.pack_into("<H", b5, 1, 147)
    struct.pack_into("<H", b5, 3, band_no)
    struct.pack_into("<d", b5, 5, wl_um)
    struct.pack_into("<HHH", b5, 13, 14, 65535, 65534)
    struct.pack_into("<dd", b5, 19, gain, const)
    struct.pack_into("<ddd", b5, 35, c0, c1, c2)
    struct.pack_into("<ddd", b5, 83, 2.99792458e8, 6.62606957e-34, 1.3806488e-23)

    b6 = bytearray(259)
    b6[0] = 6
    struct.pack_into("<H", b6, 1, 259)

    b7 = bytearray(47)
    b7[0] = 7
    struct.pack_into("<H", b7, 1, 47)
    b7[3] = 10
    b7[4] = segment_no
    struct.pack_into("<H", b7, 5, first_line_no)

    b8 = bytearray(47)
    b8[0] = 8
    struct.pack_into("<H", b8, 1, 47)
    b9 = bytearray(47)
    b9[0] = 9
    struct.pack_into("<H", b9, 1, 47)
    b10 = bytearray(47)
    b10[0] = 10
    struct.pack_into("<H", b10, 1, 47)
    b11 = bytearray(259)
    b11[0] = 11
    struct.pack_into("<H", b11, 1, 259)

    hdr_all = b1 + b2 + b3 + b4 + b5 + b6 + b7 + b8 + b9 + b10 + b11
    total_hdr_len = len(hdr_all)
    data_len = n_lines * n_cols * 2
    struct.pack_into("<II", hdr_all, 70, total_hdr_len, data_len)

    # Fill background with 295 K equivalent counts, then write target patch
    bg_rad = float(_radiance_from_tbb(np.array([295.0]), wl_um=wl_um, c0=c0, c1=c1, c2=c2)[0])
    bg_dn = int(np.clip(round((bg_rad - const) / gain), 1, 16380))
    counts = np.full((n_lines, n_cols), bg_dn, dtype="<u2")

    rad_p = _radiance_from_tbb(tbb_grid, wl_um=wl_um, c0=c0, c1=c1, c2=c2)
    dn_p = np.clip(np.rint((rad_p - const) / gain), 1, 16380).astype("<u2")
    ph, pw = tbb_grid.shape
    counts[r_local_slice : r_local_slice + ph, c0_slice : c0_slice + pw] = dn_p
    for rr, cc in err_pixels:
        counts[r_local_slice + rr, c0_slice + cc] = 65535
    for rr, cc in out_pixels:
        counts[r_local_slice + rr, c0_slice + cc] = 65534

    raw = bytes(hdr_all) + counts.tobytes()
    return bz2.compress(raw) if compress_bz2 else raw


def test_himawari9_geolocation_roundtrip_and_segment_selection() -> None:
    """CGMS/JMA GEOS projection round-trip must be < 1e-4 deg and select segment 9 for Pomonal."""
    test_pts = [
        (142.615, -37.195),  # Pomonal, Victoria, AU
        (142.540, -37.170),  # Lake Bellfield, Grampians
        (151.209, -33.868),  # Sydney, AU
        (140.700, 0.000),    # Sub-satellite nadir
    ]
    lons = np.array([p[0] for p in test_pts])
    lats = np.array([p[1] for p in test_pts])
    cols, lins = lonlat_to_ahi_col_line(lons, lats)
    lons_rt, lats_rt = ahi_col_line_to_lonlat(cols, lins)
    assert float(np.max(np.abs(lons_rt - lons))) < 1.0e-4
    assert float(np.max(np.abs(lats_rt - lats))) < 1.0e-4

    pomonal_bbox = [142.20, -37.50, 142.90, -36.90]
    segs = select_segments_for_bbox(pomonal_bbox, pad_px=8)
    assert segs == [9], f"Expected single segment [9] for Pomonal, got {segs}"

    # A bbox spanning the S0810/S0910 boundary (~line 4400) must select both [8, 9]
    boundary_bbox = [142.0, -37.2, 143.0, -32.0]
    segs_multi = select_segments_for_bbox(boundary_bbox, pad_px=8)
    assert 8 in segs_multi and 9 in segs_multi


def test_himawari9_mjd_conversion_and_hsd_planck_decoding(tmp_path: Path) -> None:
    """Verify MJD->UTC timestamp, Planck Tbb recovery, NaN masking, and bz2 decompression."""
    # 2024-02-13T04:00:00Z = MJD 60353.166666666664
    t_utc = mjd_to_unix_s(60353.0 + 4.0 / 24.0)
    assert abs(t_utc - 1707796800.0) < 1.0e-3

    # Build a Band 7 bz2 segment containing a 390 K fire core over 300 K background + error/out pixels
    tbb_in = np.full((30, 40), 300.0, dtype=np.float64)
    tbb_in[15, 20] = 390.0
    tbb_in[15, 21] = 345.0
    seg_bytes = _pack_test_hsd_segment(
        band_no=7,
        wl_um=3.82890,
        tbb_grid=tbb_in,
        first_line_no=4401,
        segment_no=9,
        obs_end_mjd=60353.173,
        c0_slice=2800,
        r_local_slice=175,
        err_pixels=((0, 0),),
        out_pixels=((0, 1),),
        compress_bz2=True,
    )
    seg_file = tmp_path / "HS_H09_20240213_0400_B07_FLDK_R20_S0910.DAT.bz2"
    seg_file.write_bytes(seg_bytes)

    hdr, bt = read_hsd_segment(
        seg_file,
        expected_band=7,
        row_slice_full=(4400 + 175, 4400 + 205),
        col_slice_full=(2800, 2840),
    )
    assert hdr.satellite_name == "Himawari-9"
    assert hdr.band_no == 7
    assert hdr.segment_no == 9
    assert bt.shape == (30, 40)
    assert bt.dtype == np.float32
    assert np.isnan(bt[0, 0])  # err_val masked
    assert np.isnan(bt[0, 1])  # out_val masked
    # Quantization error of 14-bit DN is < 0.25 K
    assert abs(float(bt[15, 20]) - 390.0) < 0.25
    assert abs(float(bt[15, 21]) - 345.0) < 0.25
    assert abs(float(bt[5, 5]) - 300.0) < 0.25

    # Wrong band expectation must fail closed
    with pytest.raises(ValueError, match="Expected AHI Band 14"):
        read_hsd_segment(seg_file, expected_band=14)


def test_himawari9_emits_exact_m03_schema_and_triggers_frozen_detector(tmp_path: Path) -> None:
    """Emit exact GOES/GK-2A NPZ schema and verify frozen M03 `detect_l1_mir_tir_anomalies`
    detects a Band 7 / Band 14 fire anomaly with zero edits to frozen `sat_layers.py`."""
    pomonal_bbox = [142.35, -37.35, 142.75, -37.05]
    r0, r1, c0, c1, _, _ = compute_bbox_window(pomonal_bbox, pad_px=8)
    ny, nx = r1 - r0, c1 - c0
    r_loc = r0 - 4400  # Segment 9 starts at 0-based row 4400

    # Create 4 chronological 10-min scans: 3 pre-fire baseline scans + 1 active fire scan (385 K MIR / 302 K TIR)
    scan_pairs = []
    for k in range(4):
        mjd = 60353.125 + k * (600.0 / 86400.0)
        b7_grid = np.full((ny, nx), 302.0, dtype=np.float64)
        b14_grid = np.full((ny, nx), 298.0, dtype=np.float64)
        if k == 3:
            # Fire pixel at center of Pomonal ROI
            b7_grid[ny // 2, nx // 2] = 385.0
            b14_grid[ny // 2, nx // 2] = 304.0
        s7 = _pack_test_hsd_segment(
            band_no=7,
            wl_um=3.82890,
            tbb_grid=b7_grid,
            first_line_no=4401,
            segment_no=9,
            obs_end_mjd=mjd,
            c0_slice=c0,
            r_local_slice=r_loc,
        )
        s14 = _pack_test_hsd_segment(
            band_no=14,
            wl_um=11.2432,
            tbb_grid=b14_grid,
            first_line_no=4401,
            segment_no=9,
            obs_end_mjd=mjd,
            gain=-0.004425,
            const=17.5,
            c0=-0.22,
            c1=1.0005,
            c2=-1.0e-7,
            c0_slice=c0,
            r_local_slice=r_loc,
        )
        scan_pairs.append(([s7], [s14]))

    arrays = build_m03_l1_patch_from_hsd_pairs(scan_pairs, pomonal_bbox, pad_px=8)
    assert tuple(arrays.keys()) == M03_L1_REQUIRED_KEYS
    validate_m03_l1_schema(arrays)
    out_npz = save_m03_l1_npz(tmp_path / "l1_himawari9_fldk_10min.npz", arrays)

    # Load frozen sat_layers.py read-only and verify direct drop-in M03 anomaly detection
    sat_path = ROOT / "results_sat_ablation" / "scripts" / "sat_layers.py"
    spec = importlib.util.spec_from_file_location("test_exp19_sat_layers", sat_path)
    assert spec is not None and spec.loader is not None
    sat = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sat)

    d_lon, d_lat, d_t, stats = sat.detect_l1_mir_tir_anomalies(
        out_npz, tz_offset_hours=11.0, inner_bbox=pomonal_bbox
    )
    assert stats["n_scans"] == 4
    assert stats["n_detections"] == 1
    assert pomonal_bbox[0] <= float(d_lon[0]) <= pomonal_bbox[2]
    assert pomonal_bbox[1] <= float(d_lat[0]) <= pomonal_bbox[3]
    assert abs(float(d_t[0]) - float(arrays["t_end_utc_s"][3])) < 1.0


def test_himawari9_reader_is_pure_sensor_decoder_zero_routing_imports() -> None:
    """Gate G2: src/satellite/himawari9_ahi_reader.py must have zero routing/CTM/PASS-4 imports."""
    src_path = ROOT / "src" / "satellite" / "himawari9_ahi_reader.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    forbidden = {
        "dynamic_router",
        "ctm_traffic",
        "exp16_reachability_and_traffic_shift",
        "exp17_dual_map_coupling",
        "exp18_adaptive_multiepoch_synthesis",
        "pass4",
        "pass4_v3",
        "spotting_kernel",
        "fleet_milp",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not (set(alias.name.split(".")) & forbidden)
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not (set(node.module.split(".")) & forbidden)


def validate_real_data_manifest_entry(entry: dict, root: Path) -> list[str]:
    """Reusable Gate G0 provenance validator for `results_exp19/data_manifest.json` entries."""
    errs: list[str] = []
    forbidden_tokens = ("synthetic", "mock", "placeholder", "fabricated", "simulated_sensor")
    src_url = str(entry.get("source_url") or "")
    if not (src_url.startswith("https://") or src_url.startswith("http://") or src_url.startswith("s3://")):
        errs.append(f"Invalid or missing external source_url: {src_url!r}")
    if any(tok in src_url.lower() for tok in forbidden_tokens):
        errs.append(f"Forbidden synthetic token in source_url: {src_url!r}")
    sha = str(entry.get("sha256") or "")
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha.lower()):
        errs.append(f"Invalid SHA-256 hex digest: {sha!r}")
    rel_path = entry.get("path")
    if rel_path:
        fp = root / rel_path
        if not fp.exists():
            errs.append(f"Missing file on disk: {rel_path}")
        else:
            h = hashlib.sha256(fp.read_bytes()).hexdigest()
            if h != sha.lower():
                errs.append(f"SHA-256 mismatch on {rel_path}: expected {sha}, got {h}")
    if entry.get("is_synthetic") is True:
        errs.append("Entry flagged is_synthetic=True (violates G0 hard real-data-only rule)")
    return errs


def test_g0_manifest_validator_rejects_synthetic_and_bad_sha(tmp_path: Path) -> None:
    """Gate G0 validator must pass verified real files and fail closed on missing URLs/bad SHA/synthetic flags."""
    real_f = tmp_path / "real.json"
    real_f.write_text('{"obs": 1}', encoding="utf-8")
    good_sha = hashlib.sha256(real_f.read_bytes()).hexdigest()

    good_entry = {
        "path": "real.json",
        "source_url": "https://noaa-himawari9.s3.amazonaws.com/AHI-L1b-FLDK/2024/02/13/0400/test",
        "sha256": good_sha,
        "is_synthetic": False,
    }
    assert validate_real_data_manifest_entry(good_entry, tmp_path) == []

    bad_url = {**good_entry, "source_url": "local://generated"}
    assert validate_real_data_manifest_entry(bad_url, tmp_path)

    bad_sha = {**good_entry, "sha256": "0" * 64}
    assert validate_real_data_manifest_entry(bad_sha, tmp_path)

    bad_synth = {**good_entry, "is_synthetic": True}
    assert validate_real_data_manifest_entry(bad_synth, tmp_path)


def test_exp19_data_manifest_if_present() -> None:
    """If `results_exp19/data_manifest.json` exists, verify Gate G0 on 100% of recorded files."""
    mp = ROOT / "results_exp19" / "data_manifest.json"
    if not mp.exists():
        pytest.skip("results_exp19/data_manifest.json not yet generated")
    manifest = json.loads(mp.read_text(encoding="utf-8"))
    files = manifest.get("verified_files", [])
    assert len(files) >= 16, f"Expected >= 16 verified real files across 4 fires, got {len(files)}"
    all_errs: list[str] = []
    for entry in files:
        all_errs.extend(validate_real_data_manifest_entry(entry, ROOT))
    assert not all_errs, f"Gate G0 provenance failures: {all_errs[:10]}"


def test_pems_d7_parser_matches_exp14_schema_and_fails_closed(tmp_path: Path) -> None:
    """Verify Exp 19 PeMS D7 5-min parser emits exact Exp 14 schema and fails closed without raw files."""
    import gzip
    from scripts.run_exp19_pems_d7 import (
        discover_local_pems_d7_files,
        load_d7_station_catalog,
        parse_pems_d7_station_5min_files,
    )

    # 1. Fail-closed discovery on an empty directory returns no files (never fabricates)
    ev_f, rt_f = discover_local_pems_d7_files("palisades_2025", [tmp_path])
    assert ev_f == [] and rt_f == []

    # 2. Verify real local ca_meta.csv yields verified District 7 stations for Palisades & Sandy
    pal_cat = load_d7_station_catalog("palisades_2025")
    san_cat = load_d7_station_catalog("sandy_2026")
    assert len(pal_cat) >= 50
    assert len(san_cat) >= 50

    # 3. Feed minimal Caltrans PeMS D7 CSV format rows and verify exact Exp 14 `pems_parsed.json` schema
    sample_sid = next(iter(pal_cat.keys()))
    ev_path = tmp_path / "d07_text_station_5min_2025_01_07.txt.gz"
    rt_path = tmp_path / "d07_text_station_5min_2024_12_10.txt.gz"
    ev_line = (
        f"01/07/2025 10:30:00,{sample_sid},7,10,W,ML,0.5,40,100,250,0.085,35.0,"
        "10,80,0.08,36.0,1,10,85,0.09,34.0,1,10,85,0.085,35.0,1\n"
    )
    rt_line = (
        f"12/10/2024 10:30:00,{sample_sid},7,10,W,ML,0.5,40,100,180,0.045,65.0,"
        "10,60,0.04,65.0,1,10,60,0.05,65.0,1,10,60,0.045,65.0,1\n"
    )
    with gzip.open(ev_path, "wt", encoding="utf-8") as fh:
        fh.write(ev_line)
    with gzip.open(rt_path, "wt", encoding="utf-8") as fh:
        fh.write(rt_line)

    parsed = parse_pems_d7_station_5min_files(
        "palisades_2025",
        [ev_path],
        routine_files=[rt_path],
        station_catalog={sample_sid: pal_cat[sample_sid]},
        eval_date_local="2025-01-07",
    )
    for k in ("fire_id", "source_xlsx", "source_sha256", "eval_date_local", "all_evac_days", "all_routine_days", "fundamental_diagram", "stations"):
        assert k in parsed
    assert sample_sid in parsed["stations"]
    st = parsed["stations"][sample_sid]
    assert st["pems_lanes"] == 3
    assert st["n_eval_day_bins"] == 1
    pt = st["series"][0]
    assert pt["t_local"] == "2025-01-07 10:30"
    assert pt["tod"] == "10:30"
    assert abs(pt["speed_kmh"] - round(35.0 * 1.609344, 2)) < 0.05
    assert abs(pt["flow_vph_total"] - 3000.0) < 0.05
    assert abs(pt["routine_speed_kmh"] - round(65.0 * 1.609344, 2)) < 0.05

