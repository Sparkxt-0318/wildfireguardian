#!/usr/bin/env python3
"""Experiment 14 Phase A: Empirical Data Fetcher, Directed OSM Graph Builder,
Census/ACS Demographics Mapper, Causal GOES-17 L1*+L2* Stack, and PeMS Detector Snapper.

Fetches, parses, and verifies keyless public empirical datasets for non-Camp-Fire
wildfire evacuation validation without modifying any frozen directory:
  1. 2019 Kincade Fire (`kincade_2019`, Sonoma County, CA; Zenodo 7410114)
  2. 2020 Glass Fire (`glass_2020`, Napa & Sonoma Counties, CA; Zenodo 7483487)
  3. 2020 Silverado Fire (`silverado_2020`, Irvine / Orange County, CA; Zenodo 7500333)
  4. 2018 Carr Fire Evacuee Survey (`carr_2018`, Redding, CA; Zenodo 4408243)
  5. 2025 Uiseong-Andong & Yeongdeok Fire (`uiseong_yeongdeok_2025`, KR; read-only KEC VDS)
  6. 2023 Lahaina Fire (`lahaina_2023`, Maui, HI; read-only timeline anchor cross-check)

Outputs:
  - `data_exp14/<fire_id>/graph.json` (directed OSM road network with lanes, ref, reverse edges)
  - `data_exp14/<fire_id>/demographics_mapped.json` (TIGERweb 2020 + ACS 5-yr, 0.0 conservation err)
  - `data_exp14/<fire_id>/pems_parsed.json` (parsed 5-min PeMS speed/flow/density time series)
  - `data_exp14/<fire_id>/detectors_snapped.json` (exact directed OSM edge snap audit, <= 150 m)
  - `data_exp14/<fire_id>/era5_hourly.json` & `data_exp14/sat_cache/<fire_id>/*.npz`
  - `data_exp14/exp14_data_manifest.json` (complete SHA-256 provenance manifest)
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import importlib.util
import json
import math
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import requests
from pyproj import Transformer
from scipy.spatial import cKDTree
from shapely.geometry import Point, shape
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.exp9_common import (  # noqa: E402
    fetch_open_meteo_era5,
    http_get_bytes,
    save_json,
    sha256_file,
    utc_now_iso,
)
from src.real_demographics_us import (  # noqa: E402
    TIGERWEB_2020_TRACTS,
    fetch_acs_latest_censusreporter_tracts,
    map_census_to_origins,
)

DATA_EXP14 = ROOT / "data_exp14"
RAW_EXP14 = DATA_EXP14 / "raw"
SAT_CACHE_EXP14 = DATA_EXP14 / "sat_cache"
GEO_TMP_EXP14 = DATA_EXP14 / "geo_tmp"
UTC = timezone.utc

OVERPASS_MIRRORS = (
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)

HW_CLASS_MAP: dict[str, str] = {
    "motorway": "motorway",
    "motorway_link": "motorway",
    "trunk": "trunk",
    "trunk_link": "trunk",
    "primary": "primary",
    "primary_link": "primary",
    "secondary": "secondary",
    "secondary_link": "secondary",
    "tertiary": "tertiary",
    "tertiary_link": "tertiary",
    "unclassified": "unclassified",
    "residential": "residential",
    "living_street": "living_street",
}

SPEED_KMH: dict[str, float] = {
    "motorway": 105.0,
    "motorway_link": 65.0,
    "trunk": 90.0,
    "trunk_link": 60.0,
    "primary": 75.0,
    "primary_link": 50.0,
    "secondary": 60.0,
    "secondary_link": 45.0,
    "tertiary": 50.0,
    "tertiary_link": 40.0,
    "unclassified": 40.0,
    "residential": 35.0,
    "living_street": 20.0,
}

# Verified primary-source PeMS VDS tables (RFWUI-NITY3report.pdf Tables 5 & 13 + ca_meta.csv)
GLASS_2020_PEMS_STATIONS: list[tuple[str, str, str]] = [
    ("N1-424573", "424573", "N"),
    ("N2-415667", "415667", "N"),
    ("N3-406287", "406287", "N"),
    ("N4-406553", "406553", "N"),
    ("N5-406554", "406554", "N"),
    ("N6-406557", "406557", "N"),
    ("N7-406562", "406562", "N"),
    ("N8-401598", "401598", "N"),
    ("N9-401602", "401602", "N"),
    ("N10-402129", "402129", "N"),
    ("N11-409674", "409674", "N"),
    ("N12-409673", "409673", "N"),
    ("N13-409668", "409668", "N"),
    ("S1-424611", "424611", "S"),
    ("S2-416620", "416620", "S"),
    ("S3-406577", "406577", "S"),
    ("S4-409712", "409712", "S"),
    ("S5-401766", "401766", "S"),
    ("S6-401601", "401601", "S"),
    ("S7-401599", "401599", "S"),
    ("S8-402126", "402126", "S"),
    ("S9-409722", "409722", "S"),
    ("S10-409733", "409733", "S"),
    ("S11-409728", "409728", "S"),
    ("S12-410545", "410545", "S"),
]

SILVERADO_2020_PEMS_STATIONS: list[tuple[str, str, str, float]] = [
    ("L1N", "1211107", "N", 84.518),
    ("L2N", "1204472", "N", 85.308),
    ("L3N", "1204586", "N", 89.888),
    ("L4N", "1204672", "N", 92.258),
    ("L5N", "1204861", "N", 96.308),
    ("L6N", "1204924", "N", 97.338),
    ("L7N", "1204982", "N", 98.818),
    ("L8N", "1205135", "N", 101.491),
    ("L9N", "1205175", "N", 103.051),
    ("L1S", "1204458", "S", 84.105),
    ("L2S", "1204565", "S", 89.455),
    ("L3S", "1204621", "S", 90.895),
    ("L4S", "1204701", "S", 93.145),
    ("L5S", "1204841", "S", 95.885),
    ("L6S", "1204904", "S", 97.035),
    ("L7S", "1205105", "S", 100.288),
    ("L8S", "1205182", "S", 103.088),
    ("L9S", "1205230", "S", 104.088),
]

# Kincade 2019 (Zenodo 7410114) uses anonymized L1N..L12N / L1S..L12S along the exact
# 45 km Sonoma County US-101 dual-loop corridor (Petaluma -> Windsor, Rohaert 2023b & Diss Table 6).
# Southbound L2S..L12S align 1-to-1 in South-to-North order and exact lane signature (10x3-lane +
# L12S 2-lane) with Sonoma US-101 dual-loop VDS S2..S12; Northbound L1N..L12N align in South-to-North
# order and exact lane signature (L1N 2-lane + 11x3-lane) with N3..N13 + Windsor 409678.
# Provenance is explicitly marked `corridor_ordered_sonoma_us101_dual_loop` (never conflated with
# explicit VDS IDs in Glass/Silverado).
KINCADE_2019_CORRIDOR_ANCHORS: list[tuple[str, str, str]] = [
    ("L1N", "406287", "N"),
    ("L2N", "406553", "N"),
    ("L3N", "406554", "N"),
    ("L4N", "406557", "N"),
    ("L5N", "406562", "N"),
    ("L6N", "401598", "N"),
    ("L7N", "401602", "N"),
    ("L8N", "402129", "N"),
    ("L9N", "409674", "N"),
    ("L10N", "409673", "N"),
    ("L11N", "409668", "N"),
    ("L12N", "409678", "N"),
    ("L1S", "424611", "S"),  # unlocated in ca_meta.csv -> cleanly skipped in point snap
    ("L2S", "416620", "S"),
    ("L3S", "406577", "S"),
    ("L4S", "409712", "S"),
    ("L5S", "401766", "S"),
    ("L6S", "401601", "S"),
    ("L7S", "401599", "S"),
    ("L8S", "402126", "S"),
    ("L9S", "409722", "S"),
    ("L10S", "409733", "S"),
    ("L11S", "409728", "S"),
    ("L12S", "410545", "S"),
]

FIRE_SPECS: dict[str, dict[str, Any]] = {
    "kincade_2019": {
        "display_name": "Kincade Fire 2019 (Sonoma County / Healdsburg / Windsor / Santa Rosa, CA)",
        "region": "CA",
        "biome": "Coastal oak woodland / chaparral / wine-country WUI",
        "epsg": 32610,
        "calfire_name": "KINCADE",
        "fire_year": 2019,
        "bbox_wse_n": [-122.95, 38.21, -122.58, 38.83],
        "core_evac_bbox_wse_n": [-122.91, 38.44, -122.64, 38.82],
        "counties": [("06", "097")],
        "overpass_grid": (2, 2),
        "sim_start_utc": "2019-10-26T16:00:00Z",  # 2019-10-26 09:00 PDT
        "eval_date_local": "2019-10-26",
        "tz_offset_h": -7.0,  # PDT
        "horizon_s": 12 * 3600,
        "era5_dates": ("2019-10-25", "2019-10-28"),
        "era5_grid": (3, 3),
        "modis_dt": "2019-09-25T00:00:00Z/2019-10-22T23:59:59Z",
        "goes_fdcc_start_utc": "2019-10-24T04:00:00Z",
        "goes_fdcc_end_utc": "2019-10-27T05:00:00Z",
        "goes_radc_start_utc": "2019-10-26T14:00:00Z",
        "goes_radc_end_utc": "2019-10-27T04:00:00Z",
        "center_ll": (-122.77, 38.62),
        "dem_shape": (540, 420),
        "highway_ref": "101",
        "pems_xlsx": "data_exp14/raw/kincade_2019/data_routine_evacuation.xlsx",
        "shelter_anchors_ll": [
            ("Petaluma Fairgrounds / US-101 South", -122.626, 38.241),
            ("Rohnert Park / Cotati US-101 South", -122.707, 38.302),
            ("Sebastopol / SR-116 West", -122.824, 38.402),
            ("Cloverdale / US-101 North", -122.940, 38.795),
            ("Santa Rosa Fairgrounds / SR-12 West", -122.710, 38.429),
            ("Napa Valley / SR-128 East", -122.585, 38.580),
        ],
    },
    "glass_2020": {
        "display_name": "Glass Fire 2020 (Napa & Sonoma Counties / Calistoga / St. Helena / Santa Rosa, CA)",
        "region": "CA",
        "biome": "Coastal chaparral / conifer ridge / Napa-Sonoma WUI",
        "epsg": 32610,
        "calfire_name": "GLASS",
        "fire_year": 2020,
        "bbox_wse_n": [-122.85, 38.21, -122.34, 38.69],
        "core_evac_bbox_wse_n": [-122.74, 38.41, -122.41, 38.67],
        "counties": [("06", "097"), ("06", "055")],
        "overpass_grid": (2, 2),
        "sim_start_utc": "2020-09-28T07:00:00Z",  # 2020-09-28 00:00 PDT
        "eval_date_local": "2020-09-28",
        "tz_offset_h": -7.0,  # PDT
        "horizon_s": 12 * 3600,
        "era5_dates": ("2020-09-26", "2020-10-01"),
        "era5_grid": (3, 3),
        "modis_dt": "2020-08-25T00:00:00Z/2020-09-26T23:59:59Z",
        "goes_fdcc_start_utc": "2020-09-27T10:00:00Z",
        "goes_fdcc_end_utc": "2020-09-28T20:00:00Z",
        "goes_radc_start_utc": "2020-09-28T06:00:00Z",
        "goes_radc_end_utc": "2020-09-28T19:00:00Z",
        "center_ll": (-122.56, 38.53),
        "dem_shape": (480, 480),
        "highway_ref": "101",
        "pems_xlsx": "data_exp14/raw/glass_2020/data.xlsx",
        "shelter_anchors_ll": [
            ("Petaluma / US-101 South", -122.626, 38.241),
            ("Rohnert Park / US-101 South", -122.707, 38.302),
            ("Healdsburg / Windsor US-101 North", -122.827, 38.566),
            ("Napa / SR-29 South", -122.355, 38.360),
            ("Sonoma / SR-12 South", -122.458, 38.292),
            ("Sebastopol / SR-12 West", -122.824, 38.402),
        ],
    },
    "silverado_2020": {
        "display_name": "Silverado Fire 2020 (Irvine / Lake Forest, Orange County, CA)",
        "region": "CA",
        "biome": "Coastal sage scrub / Santa Ana urban-wildland interface",
        "epsg": 32611,
        "calfire_name": "SILVERADO",
        "fire_year": 2020,
        "bbox_wse_n": [-117.88, 33.52, -117.61, 33.79],
        "core_evac_bbox_wse_n": [-117.81, 33.62, -117.64, 33.76],
        "counties": [("06", "059")],
        "overpass_grid": (2, 2),
        "sim_start_utc": "2020-10-26T13:30:00Z",  # 2020-10-26 06:30 PDT
        "eval_date_local": "2020-10-26",
        "tz_offset_h": -7.0,  # PDT
        "horizon_s": 12 * 3600,
        "era5_dates": ("2020-10-25", "2020-10-28"),
        "era5_grid": (3, 3),
        "modis_dt": "2020-09-25T00:00:00Z/2020-10-25T23:59:59Z",
        "goes_fdcc_start_utc": "2020-10-26T13:00:00Z",
        "goes_fdcc_end_utc": "2020-10-27T02:00:00Z",
        "goes_radc_start_utc": "2020-10-26T13:00:00Z",
        "goes_radc_end_utc": "2020-10-27T02:00:00Z",
        "center_ll": (-117.71, 33.71),
        "dem_shape": (360, 360),
        "highway_ref": "5",
        "pems_xlsx": "data_exp14/raw/silverado_2020/data.xlsx",
        "shelter_anchors_ll": [
            ("Mission Viejo / I-5 South", -117.674, 33.535),
            ("Costa Mesa / I-405 West", -117.872, 33.688),
            ("Santa Ana / I-5 North", -117.854, 33.755),
            ("Orange / SR-55 North", -117.835, 33.782),
            ("Newport Coast / SR-73 South", -117.845, 33.635),
            ("Laguna Niguel / SR-73 South", -117.705, 33.545),
        ],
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
# 1. Tiled Overpass OSM Directed Road Network Builder
# ---------------------------------------------------------------------------

def _query_overpass_once(q: str, timeout_s: float = 28.0) -> list[dict[str, Any]]:
    last_err: str = ""
    for mirror in OVERPASS_MIRRORS:
        max_att = 8 if "private.coffee" in mirror else 2
        for att in range(max_att):
            try:
                res = subprocess.run(
                    [
                        "curl", "-sS", "--compressed",
                        "--connect-timeout", "10",
                        "--max-time", str(int(min(timeout_s, 30.0))),
                        "-A", "WildfireGuardian-Exp14/1.0",
                        "--data-urlencode", f"data={q}",
                        mirror,
                    ],
                    capture_output=True,
                )
                if res.returncode != 0:
                    last_err = f"curl rc={res.returncode} on {mirror}: {res.stderr.decode('utf-8', 'ignore')[:80]}"
                    time.sleep(0.5)
                    continue
                txt = res.stdout.decode("utf-8", errors="ignore").lstrip()
                if not txt.startswith("{"):
                    # private.coffee load-balances across healthy workers and one broken worker (441B XML)
                    last_err = f"Non-JSON ({len(txt)}B) from {mirror}"
                    time.sleep(0.25 if "private.coffee" in mirror else 1.0)
                    continue
                obj = json.loads(txt)
                if "remark" in obj and not obj.get("elements"):
                    last_err = f"Overpass remark from {mirror}: {obj['remark'][:80]}"
                    time.sleep(0.6)
                    continue
                return obj.get("elements", [])
            except Exception as exc:
                last_err = f"{mirror}: {str(exc)[:100]}"
                time.sleep(0.5)
    raise RuntimeError(f"Overpass query failed: {last_err}")


def fetch_overture_road_elements_fallback(fire_id: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Keyless fallback: read OpenStreetMap-derived road segments from Overture Maps GeoParquet
    (AWS S3 us-west-2) when public Overpass API instances are globally overloaded.

    Converts Overture `transportation/segment` rows (preserving OSM source way IDs, highway class,
    oneway road_flags, route refs, names, and exact LineString coordinates) into the exact Overpass
    way-element schema expected by `build_directed_graph_from_overpass`.
    """
    import pyarrow.compute as pc
    import pyarrow.dataset as pads
    import pyarrow.fs as pafs
    from shapely import wkb as shp_wkb

    print(f"  [OVERTURE-FALLBACK] {fire_id}: querying Overture 2026-12-16.0 transportation segments...", flush=True)
    col = requests.get(
        "https://stac.overturemaps.org/2026-12-16.0/transportation/segment/collection.json",
        timeout=25,
    ).json()
    item_urls = [l["href"] for l in col.get("links", []) if l.get("rel") == "item"]
    w, s, e, n = spec["bbox_wse_n"]

    def _get_item(u: str):
        d = requests.get(u, timeout=20).json()
        return d["id"], d["bbox"], d["assets"]["aws"]["href"]

    with ThreadPoolExecutor(max_workers=12) as ex:
        metas = list(ex.map(_get_item, item_urls))
    hits = [m for m in metas if not (m[1][2] < w or m[1][0] > e or m[1][3] < s or m[1][1] > n)]
    keys = [
        h[2].replace("https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com/", "overturemaps-us-west-2/")
        for h in hits
    ]
    s3 = pafs.S3FileSystem(anonymous=True, region="us-west-2")
    ds = pads.dataset(keys, filesystem=s3, format="parquet")

    allowed_cls = (
        ["motorway", "trunk", "primary", "secondary", "tertiary"]
        if fire_id == "silverado_2020"
        else ["motorway", "trunk", "primary", "secondary", "tertiary", "unclassified"]
    )
    filt = (
        (pc.field("bbox", "xmin") <= e)
        & (pc.field("bbox", "xmax") >= w)
        & (pc.field("bbox", "ymin") <= n)
        & (pc.field("bbox", "ymax") >= s)
        & (pc.field("subtype") == "road")
        & pc.field("class").isin(allowed_cls)
    )
    cols = [c for c in ["id", "class", "subclass", "names", "routes", "road_flags", "sources", "geometry"] if c in ds.schema.names]
    tbl = ds.to_table(columns=cols, filter=filt)
    print(f"  [OVERTURE-FALLBACK] {fire_id}: fetched {tbl.num_rows} road segments from {len(keys)} parquet files", flush=True)

    w_c, s_c, e_c, n_c = spec["core_evac_bbox_wse_n"]
    elements: list[dict[str, Any]] = []
    # Canonical quantized endpoint node IDs (~1e-6 deg = ~0.1 m) preserve exact junction connectivity
    coord_nid: dict[tuple[int, int], int] = {}
    next_nid = 1

    def _nid(lo: float, la: float) -> int:
        nonlocal next_nid
        k = (int(round(lo * 1_000_000)), int(round(la * 1_000_000)))
        v = coord_nid.get(k)
        if v is None:
            v = next_nid
            next_nid += 1
            coord_nid[k] = v
        return v

    py_dict = tbl.to_pydict()
    for idx in range(tbl.num_rows):
        cls = str(py_dict["class"][idx] or "unclassified")
        sub = str((py_dict.get("subclass") or [None] * tbl.num_rows)[idx] or "")
        geom_b = py_dict["geometry"][idx]
        if not geom_b:
            continue
        geom = shp_wkb.loads(geom_b)
        if geom.geom_type != "LineString":
            continue
        coords = list(geom.coords)
        if len(coords) < 2:
            continue
        if fire_id == "silverado_2020" and cls == "tertiary":
            mx, my = coords[len(coords) // 2][0], coords[len(coords) // 2][1]
            if not (w_c <= mx <= e_c and s_c <= my <= n_c):
                continue

        hw = f"{cls}_link" if (sub == "link" and cls in ("motorway", "trunk", "primary", "secondary", "tertiary")) else cls
        names_obj = py_dict.get("names", [None] * tbl.num_rows)[idx]
        name = names_obj.get("primary") if isinstance(names_obj, dict) else None
        routes_obj = py_dict.get("routes", [None] * tbl.num_rows)[idx]
        ref_parts = []
        if isinstance(routes_obj, list):
            for rt in routes_obj:
                if isinstance(rt, dict) and rt.get("ref"):
                    ref_parts.append(str(rt["ref"]))
        ref = ";".join(dict.fromkeys(ref_parts)) if ref_parts else None

        # Extract oneway flag from road_flags
        oneway = "yes" if cls == "motorway" else ""
        rflags = py_dict.get("road_flags", [None] * tbl.num_rows)[idx]
        if isinstance(rflags, list):
            for rf in rflags:
                vals = rf.get("values") if isinstance(rf, dict) else None
                if isinstance(vals, list) and "is_link" in vals and not hw.endswith("_link") and cls in ("motorway", "trunk", "primary", "secondary", "tertiary"):
                    hw = f"{cls}_link"

        # Extract OSM source way ID if present
        wid = idx + 1
        srcs = py_dict.get("sources", [None] * tbl.num_rows)[idx]
        if isinstance(srcs, list):
            for sr in srcs:
                if isinstance(sr, dict) and str(sr.get("dataset", "")).lower() == "openstreetmap":
                    rid = str(sr.get("record_id") or "")
                    m_id = re.search(r"w(\d+)", rid)
                    if m_id:
                        wid = int(m_id.group(1))
                        break

        nids = [_nid(float(lo), float(la)) for lo, la in coords]
        g_pts = [{"lon": float(lo), "lat": float(la)} for lo, la in coords]
        tags: dict[str, Any] = {"highway": hw}
        if name:
            tags["name"] = name
        if ref:
            tags["ref"] = ref
        if oneway:
            tags["oneway"] = oneway
        elements.append({
            "type": "way",
            "id": wid,
            "nodes": nids,
            "geometry": g_pts,
            "tags": tags,
        })

    return {
        "fire_id": fire_id,
        "source": "Overture Maps 2026-12-16.0 (OpenStreetMap-derived transportation/segment, AWS S3 us-west-2)",
        "bbox_wse_n": spec["bbox_wse_n"],
        "tiles_ok": len(keys),
        "tiles_total": len(keys),
        "retrieved_utc": utc_now_iso(),
        "elements": elements,
    }


def fetch_overpass_road_elements(fire_id: str, spec: dict[str, Any], force: bool = False) -> dict[str, Any]:
    out_dir = DATA_EXP14 / fire_id
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_p = out_dir / "overpass_raw.json"
    if cache_p.exists() and not force and cache_p.stat().st_size > 10000:
        payload = json.loads(cache_p.read_text(encoding="utf-8"))
        print(f"  [OSM] {fire_id}: cached ({len(payload.get('elements', []))} ways)", flush=True)
        return payload

    elems: dict[int, dict[str, Any]] = {}
    tiles_ok = 0

    def _build_union_query(bs: float, bw: float, bn: float, be: float, hw_types: tuple[str, ...]) -> str:
        bb = f"({bs:.5f},{bw:.5f},{bn:.5f},{be:.5f})"
        clauses = "".join(f'way["highway"="{h}"]{bb};' for h in hw_types)
        return f"[out:json][timeout:24];({clauses});out body geom;"

    def _fetch_tile_recursive(bs: float, bw: float, bn: float, be: float, hw_types: tuple[str, ...], depth: int = 0) -> list[dict[str, Any]]:
        q = _build_union_query(bs, bw, bn, be, hw_types)
        try:
            return _query_overpass_once(q, timeout_s=28.0)
        except Exception:
            if depth >= 2:
                raise
            ms, mw = 0.5 * (bs + bn), 0.5 * (bw + be)
            out_els: list[dict[str, Any]] = []
            for s0, w0, n0, e0 in (
                (bs, bw, ms, mw),
                (bs, mw, ms, be),
                (ms, bw, bn, mw),
                (ms, mw, bn, be),
            ):
                out_els.extend(_fetch_tile_recursive(s0, w0, n0, e0, hw_types, depth + 1))
            return out_els

    def _run_tiled(bbox: list[float], grid: tuple[int, int], hw_types: tuple[str, ...], tag: str) -> int:
        nonlocal tiles_ok
        w, s, e, n = bbox
        rows_g, cols_g = grid
        dlat = (n - s) / rows_g
        dlon = (e - w) / cols_g
        jobs = [
            (r, c, s + r * dlat, w + c * dlon, s + (r + 1) * dlat, w + (c + 1) * dlon)
            for r in range(rows_g)
            for c in range(cols_g)
        ]
        t_start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=2) as ex:
            futs = {
                ex.submit(_fetch_tile_recursive, bs, bw, bn, be, hw_types, 0): (r, c)
                for r, c, bs, bw, bn, be in jobs
            }
            for fut in as_completed(futs):
                r, c = futs[fut]
                els = fut.result()
                for el in els:
                    if el.get("type") == "way":
                        elems[int(el["id"])] = el
                tiles_ok += 1
                print(
                    f"  [OSM {fire_id}:{tag}] tile ({r},{c}) -> {len(els)} ways (total={len(elems)}, {time.perf_counter()-t_start:.1f}s)",
                    flush=True,
                )
        return len(jobs)

    try:
        if fire_id == "silverado_2020":
            hw_arterial = (
                "motorway", "motorway_link", "trunk", "trunk_link",
                "primary", "primary_link", "secondary", "secondary_link",
            )
            hw_tert = ("tertiary", "tertiary_link")
            t1 = _run_tiled(spec["bbox_wse_n"], (2, 2), hw_arterial, "art")
            t2 = _run_tiled(spec["core_evac_bbox_wse_n"], (2, 2), hw_tert, "core_tert")
            tiles_total = t1 + t2
        else:
            hw_all = (
                "motorway", "motorway_link", "trunk", "trunk_link",
                "primary", "primary_link", "secondary", "secondary_link",
                "tertiary", "tertiary_link", "unclassified",
            )
            tiles_total = _run_tiled(spec["bbox_wse_n"], (2, 2), hw_all, "all")
        payload = {
            "fire_id": fire_id,
            "source": OVERPASS_MIRRORS[0],
            "bbox_wse_n": spec["bbox_wse_n"],
            "tiles_ok": tiles_ok,
            "tiles_total": tiles_total,
            "retrieved_utc": utc_now_iso(),
            "elements": list(elems.values()),
        }
    except Exception as exc:
        print(f"  [OSM] {fire_id}: Overpass failed ({str(exc)[:100]}), falling back to Overture OSM GeoParquet...", flush=True)
        payload = fetch_overture_road_elements_fallback(fire_id, spec)

    save_json(cache_p, payload, compact=True)
    return payload


def _parse_osm_lanes(tags: dict[str, Any], is_oneway: bool) -> float | None:
    raw = tags.get("lanes")
    if raw is None:
        return None
    m = re.search(r"\d+", str(raw))
    if not m:
        return None
    val = float(int(m.group(0)))
    if val <= 0:
        return None
    if not is_oneway:
        return max(1.0, val / 2.0)
    return val


def build_directed_graph_from_overpass(
    fire_id: str,
    spec: dict[str, Any],
    overpass_payload: dict[str, Any],
    *,
    res_m: float = 375.0,
) -> dict[str, Any]:
    out_p = DATA_EXP14 / fire_id / "graph.json"
    to_utm = Transformer.from_crs(4326, int(spec["epsg"]), always_xy=True)

    ways = [
        el for el in overpass_payload.get("elements", [])
        if el.get("type") == "way" and el.get("geometry") and len(el["geometry"]) >= 2
    ]
    node_deg: Counter[int] = Counter()
    node_ll: dict[int, tuple[float, float]] = {}
    for w in ways:
        nids = w.get("nodes") or []
        geom = w["geometry"]
        if len(nids) != len(geom):
            nids = [hash((round(pt["lon"], 6), round(pt["lat"], 6))) for pt in geom]
            w["_synth_nodes"] = nids
        for nid, pt in zip(nids, geom):
            node_ll[int(nid)] = (float(pt["lon"]), float(pt["lat"]))
            node_deg[int(nid)] += 1

    node_xy_map: dict[int, tuple[float, float]] = {
        nid: to_utm.transform(lo, la) for nid, (lo, la) in node_ll.items()
    }
    xs = [xy[0] for xy in node_xy_map.values()]
    ys = [xy[1] for xy in node_xy_map.values()]
    x0 = math.floor(min(xs) / res_m) * res_m
    y0 = math.floor(min(ys) / res_m) * res_m
    gw = int(math.ceil((max(xs) - x0) / res_m)) + 1
    gh = int(math.ceil((max(ys) - y0) / res_m)) + 1

    def _cell(x: float, y: float) -> int:
        c = min(max(int((x - x0) // res_m), 0), gw - 1)
        r = min(max(int((y - y0) // res_m), 0), gh - 1)
        return r * gw + c

    used_nodes: dict[int, int] = {}
    nodes_out: list[dict[str, Any]] = []

    def _reg(nid: int) -> str:
        if nid not in used_nodes:
            used_nodes[nid] = len(nodes_out)
            x, y = node_xy_map[nid]
            lo, la = node_ll[nid]
            nodes_out.append({
                "id": f"n{used_nodes[nid]}",
                "x": round(x, 2),
                "y": round(y, 2),
                "lon": round(lo, 6),
                "lat": round(la, 6),
            })
        return f"n{used_nodes[nid]}"

    edges_out: list[dict[str, Any]] = []
    eid_counter = 0

    for w in ways:
        wid = int(w["id"])
        tags = w.get("tags") or {}
        hw = str(tags.get("highway", "unclassified"))
        cls = HW_CLASS_MAP.get(hw, "unclassified")
        spd_mps = SPEED_KMH.get(hw, 40.0) / 3.6
        name = tags.get("name") or tags.get("name:en")
        ref = tags.get("ref")
        oneway_tag = str(tags.get("oneway", "")).lower()
        is_oneway = oneway_tag in ("yes", "true", "1") or hw in ("motorway", "motorway_link")
        is_rev_only = oneway_tag == "-1"
        osm_lanes = _parse_osm_lanes(tags, is_oneway or is_rev_only)

        nids = [int(x) for x in (w.get("_synth_nodes") or w["nodes"])]
        if is_rev_only:
            nids.reverse()
            is_oneway = True

        seg_start = 0
        acc_len = 0.0
        for i in range(1, len(nids)):
            x1, y1 = node_xy_map[nids[i - 1]]
            x2, y2 = node_xy_map[nids[i]]
            acc_len += math.hypot(x2 - x1, y2 - y1)
            is_split = (i == len(nids) - 1) or (node_deg[nids[i]] > 1) or (acc_len >= 400.0)
            if is_split:
                u_nid, v_nid = nids[seg_start], nids[i]
                if u_nid != v_nid and acc_len >= 1.0:
                    uid, vid = _reg(u_nid), _reg(v_nid)
                    ticks = max(1, int(round(acc_len / spd_mps)))
                    sub = nids[seg_start : i + 1]
                    cells_seen: list[int] = []
                    for sn in sub:
                        cc = _cell(*node_xy_map[sn])
                        if not cells_seen or cells_seen[-1] != cc:
                            cells_seen.append(cc)
                    nc = len(cells_seen)
                    segs_f = [{"cell": c, "end": round((k + 1) / nc, 4)} for k, c in enumerate(cells_seen)]
                    label = f"{name or ''}{f' ({ref})' if ref else ''}".strip() or None
                    ef_id = f"e{eid_counter}"
                    eid_counter += 1
                    er_id = None
                    if not is_oneway:
                        er_id = f"e{eid_counter}"
                        eid_counter += 1
                    edges_out.append({
                        "id": ef_id,
                        "u": uid,
                        "v": vid,
                        "length_m": round(acc_len, 2),
                        "travel_ticks": ticks,
                        "reverse_edge": er_id,
                        "segments": segs_f,
                        "source_way": wid,
                        "highway": cls,
                        "raw_highway": hw,
                        "lanes": osm_lanes,
                        "name": label,
                        "ref": ref,
                    })
                    if er_id is not None:
                        cells_r = list(reversed(cells_seen))
                        segs_r = [{"cell": c, "end": round((k + 1) / nc, 4)} for k, c in enumerate(cells_r)]
                        edges_out.append({
                            "id": er_id,
                            "u": vid,
                            "v": uid,
                            "length_m": round(acc_len, 2),
                            "travel_ticks": ticks,
                            "reverse_edge": ef_id,
                            "segments": segs_r,
                            "source_way": wid,
                            "highway": cls,
                            "raw_highway": hw,
                            "lanes": osm_lanes,
                            "name": label,
                            "ref": ref,
                        })
                seg_start = i
                acc_len = 0.0

    # Retain largest weakly connected component
    adj_u: dict[str, list[str]] = defaultdict(list)
    for e in edges_out:
        adj_u[e["u"]].append(e["v"])
        adj_u[e["v"]].append(e["u"])
    seen: set[str] = set()
    best_comp: set[str] = set()
    for nd in nodes_out:
        nid = nd["id"]
        if nid in seen:
            continue
        comp: set[str] = set()
        stack = [nid]
        while stack:
            cur = stack.pop()
            if cur in comp:
                continue
            comp.add(cur)
            for nb in adj_u[cur]:
                if nb not in comp:
                    stack.append(nb)
        seen |= comp
        if len(comp) > len(best_comp):
            best_comp = comp

    nodes_f = [nd for nd in nodes_out if nd["id"] in best_comp]
    edges_f = [e for e in edges_out if e["u"] in best_comp and e["v"] in best_comp]
    graph_obj = {
        "fire_id": fire_id,
        "crs": f"EPSG:{spec['epsg']}",
        "grid": {"x0": x0, "y0": y0, "res_m": res_m, "width": gw, "height": gh},
        "n_nodes": len(nodes_f),
        "n_edges": len(edges_f),
        "nodes": nodes_f,
        "edges": edges_f,
    }
    save_json(out_p, graph_obj, compact=True)
    print(f"  [GRAPH] {fire_id}: N={len(nodes_f)}, E={len(edges_f)} saved to {out_p.relative_to(ROOT)}", flush=True)
    return graph_obj


# ---------------------------------------------------------------------------
# 2. US Census TIGERweb 2020 + ACS 5-Year Tract Demographics (0.0 Conservation Err)
# ---------------------------------------------------------------------------

def fetch_county_tigerweb_tracts(state_fips: str, county_fips: str, cache_p: Path) -> dict[str, Any]:
    if cache_p.exists() and cache_p.stat().st_size > 1000:
        return json.loads(cache_p.read_text(encoding="utf-8"))
    params = urllib.parse.urlencode({
        "where": f"STATE='{state_fips}' AND COUNTY='{county_fips}'",
        "outFields": "GEOID,NAME,POP100,HU100,AREALAND,CENTLAT,CENTLON",
        "returnGeometry": "true",
        "outSR": "4326",
        "f": "geojson",
    })
    code, body, _ = http_get_bytes(f"{TIGERWEB_2020_TRACTS}?{params}", timeout_s=30.0)
    if code != 200:
        raise RuntimeError(f"TIGERweb HTTP {code} for {state_fips}{county_fips}")
    gj = json.loads(body.decode("utf-8"))
    gj["retrieved_utc"] = utc_now_iso()
    save_json(cache_p, gj, compact=True)
    return gj


def build_fire_demographics(fire_id: str, spec: dict[str, Any], graph_obj: dict[str, Any]) -> dict[str, Any]:
    out_dir = DATA_EXP14 / fire_id
    out_mapped = out_dir / "demographics_mapped.json"
    if out_mapped.exists() and out_mapped.stat().st_size > 1000:
        d = json.loads(out_mapped.read_text(encoding="utf-8"))
        tot = d["mapping_acs"]["totals"]
        print(f"  [ACS] {fire_id}: cached pop={tot['pop_total']:.0f}, 65+={tot['elderly_65_plus']:.0f}, demand={tot['assisted_pickup_demand_residents']}", flush=True)
        return d

    # Combine TIGERweb tracts across fire's counties
    all_feats = []
    for st, co in spec["counties"]:
        gj_c = fetch_county_tigerweb_tracts(st, co, out_dir / f"tracts_2020_{st}{co}.geojson")
        all_feats.extend(gj_c.get("features", []))
    combined_gj = {"type": "FeatureCollection", "features": all_feats}

    # Select well-spaced evacuation origins inside the core evacuation zone (excluding shelter buffer)
    w_c, s_c, e_c, n_c = spec["core_evac_bbox_wse_n"]
    # Build node index and filter to nodes inside core_evac_bbox on non-motorway roads
    motorway_nodes = set()
    non_mw_nodes = set()
    for ed in graph_obj["edges"]:
        if ed["highway"] == "motorway":
            motorway_nodes.add(ed["u"]); motorway_nodes.add(ed["v"])
        else:
            non_mw_nodes.add(ed["u"]); non_mw_nodes.add(ed["v"])

    # Cluster candidate nodes into ~1.8 km neighborhood origin centroids inside core evac zone
    cell_m = 1800.0
    bins: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for nd in graph_obj["nodes"]:
        lo, la = float(nd["lon"]), float(nd["lat"])
        if w_c <= lo <= e_c and s_c <= la <= n_c and nd["id"] in non_mw_nodes:
            bx = int(math.floor(float(nd["x"]) / cell_m))
            by = int(math.floor(float(nd["y"]) / cell_m))
            bins[(bx, by)].append(nd)

    origins: list[dict[str, Any]] = []
    for idx_b, ((bx, by), nds) in enumerate(sorted(bins.items())):
        cx = sum(float(x["x"]) for x in nds) / len(nds)
        cy = sum(float(x["y"]) for x in nds) / len(nds)
        best = min(nds, key=lambda x: (float(x["x"]) - cx) ** 2 + (float(x["y"]) - cy) ** 2)
        oid = f"{fire_id}_orig_{idx_b:03d}"
        origins.append({
            "id": oid,
            "place_id": oid,
            "name": f"{fire_id}_cluster_{idx_b:03d}",
            "node_id": best["id"],
            "lon": float(best["lon"]),
            "lat": float(best["lat"]),
            "x": float(best["x"]),
            "y": float(best["y"]),
            "n_cluster_nodes": len(nds),
        })

    prelim = map_census_to_origins(origins, combined_gj, {}, max_nearest_deg=0.015)
    occ_gids = [r["geoid"] for r in prelim["occupied_tracts"]]
    acs = fetch_acs_latest_censusreporter_tracts(
        occ_gids,
        cache_json=out_dir / "acs_censusreporter_tracts.json",
    )
    mapping = map_census_to_origins(origins, combined_gj, acs["tracts"], max_nearest_deg=0.015)
    # Attach node_id and coordinates back into per_origin
    orig_by_id = {o["id"]: o for o in origins}
    for oid, row in mapping["per_origin"].items():
        o_rec = orig_by_id.get(oid, {})
        row["node_id"] = o_rec.get("node_id")
        row["lon"] = o_rec.get("lon")
        row["lat"] = o_rec.get("lat")
        row["x"] = o_rec.get("x")
        row["y"] = o_rec.get("y")

    payload = {
        "fire_id": fire_id,
        "acs_source": acs["source"],
        "acs_vintage": acs["vintage"],
        "counties": spec["counties"],
        "n_origins": len(origins),
        "mapping_acs": mapping,
        "retrieved_utc": utc_now_iso(),
    }
    save_json(out_mapped, payload)
    tot = mapping["totals"]
    print(
        f"  [ACS] {fire_id} ({acs['vintage']}): {mapping['n_origins_matched']}/{len(origins)} origins across "
        f"{mapping['n_occupied_tracts']} tracts | pop={tot['pop_total']:.0f}, 65+={tot['elderly_65_plus']:.0f}, "
        f"disab={tot['disability_pop']:.0f}, zv_hh={tot['zero_vehicle_households']:.0f}, "
        f"pickup={tot['assisted_pickup_demand_residents']}, cons_err={tot['conservation_rel_err']}",
        flush=True,
    )
    return payload


# ---------------------------------------------------------------------------
# 3. Causal GOES-17 ABI-L2-FDCC + L2* ERA5 + MODIS NDII + 30 m Copernicus DEM
# ---------------------------------------------------------------------------

def _goes_xy_to_lonlat(ds_nc, rows: np.ndarray, cols: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Convert GOES-R ABI fixed-grid scan-angle indices (y, x) to WGS84 (lon, lat)."""
    proj = ds_nc["goes_imager_projection"]
    req = float(proj.semi_major_axis)
    rpol = float(proj.semi_minor_axis)
    H_sat = float(proj.perspective_point_height) + req
    lam0 = math.radians(float(proj.longitude_of_projection_origin))

    y = np.asarray(ds_nc["y"][rows], dtype=np.float64)
    x = np.asarray(ds_nc["x"][cols], dtype=np.float64)
    sin_x, cos_x = np.sin(x), np.cos(x)
    sin_y, cos_y = np.sin(y), np.cos(y)

    a = sin_x ** 2 + (cos_x ** 2) * (cos_y ** 2 + (req ** 2 / rpol ** 2) * sin_y ** 2)
    b = -2.0 * H_sat * cos_x * cos_y
    c = H_sat ** 2 - req ** 2
    disc = np.maximum(0.0, b ** 2 - 4.0 * a * c)
    rs = (-b - np.sqrt(disc)) / (2.0 * a)
    sx = rs * cos_x * cos_y
    sy = -rs * sin_x
    sz = rs * cos_x * sin_y
    lat = np.degrees(np.arctan((req ** 2 / rpol ** 2) * sz / np.sqrt((H_sat - sx) ** 2 + sy ** 2)))
    lon = np.degrees(lam0 - np.arctan(sy / (H_sat - sx)))
    return lon, lat


def fetch_goes17_fdcc(fire_id: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Fetch causal 5-min GOES-17 ABI-L2-FDCC active-fire pixels inside fire bbox."""
    import netCDF4

    sat_dir = SAT_CACHE_EXP14 / fire_id
    sat_dir.mkdir(parents=True, exist_ok=True)
    out_p = sat_dir / "base_goes17_fdcc.npz"
    if out_p.exists() and out_p.stat().st_size > 200:
        with np.load(out_p) as d:
            print(f"  [GOES17-FDCC] {fire_id}: cached ({len(d['t_end_utc_s'])} fire pixels)", flush=True)
            return {"cached": True, "n_pixels": int(len(d["t_end_utc_s"])), "sha256": sha256_file(out_p)}

    fl1 = _load_repo_script("exp14_fl1", "results_sat_ablation/scripts/fetch_l1_fast_geo.py")
    t0_dt = datetime.fromisoformat(spec["goes_fdcc_start_utc"].replace("Z", "+00:00"))
    t1_dt = datetime.fromisoformat(spec["goes_fdcc_end_utc"].replace("Z", "+00:00"))
    t0_u, t1_u = t0_dt.timestamp(), t1_dt.timestamp()

    # Enumerate hours across [t0_dt, t1_dt]
    cur = t0_dt.replace(minute=0, second=0, microsecond=0)
    end_h = t1_dt.replace(minute=0, second=0, microsecond=0)
    keys: list[tuple[str, float]] = []
    while cur <= end_h:
        doy = cur.timetuple().tm_yday
        pref = f"ABI-L2-FDCC/{cur.year}/{doy:03d}/{cur.hour:02d}/"
        try:
            items = fl1.s3_list("noaa-goes17", pref)
        except Exception:
            items = []
        for k, _ in items:
            if not k.endswith(".nc"):
                continue
            tm = fl1.parse_goes_times(k)
            if tm and t0_u <= tm[1] <= t1_u:
                keys.append((k, tm[1]))
        cur += timedelta(hours=1)

    # Sample every 10 min (or every scan if <= 180 scans) so multi-day Kincade stays fast
    if len(keys) > 220:
        keys = keys[::2]
    print(f"  [GOES17-FDCC] {fire_id}: downloading {len(keys)} scans from noaa-goes17...", flush=True)

    w, s_b, e_b, n_b = spec["bbox_wse_n"]
    # Expand bbox slightly around perimeter
    w -= 0.05; s_b -= 0.05; e_b += 0.05; n_b += 0.05
    dl_dir = GEO_TMP_EXP14 / f"fdcc_{fire_id}"
    dl_dir.mkdir(parents=True, exist_ok=True)

    def _dl(k: str) -> Path | None:
        dst = dl_dir / Path(k).name
        if dst.exists() and dst.stat().st_size > 1000:
            return dst
        url = f"https://noaa-goes17.s3.amazonaws.com/{k}"
        res = subprocess.run(
            ["curl", "-sS", "-4", "-f", "--connect-timeout", "15", "--max-time", "25", "-o", str(dst), url],
            capture_output=True,
        )
        if res.returncode == 0 and dst.exists() and dst.stat().st_size > 1000:
            return dst
        dst.unlink(missing_ok=True)
        return None

    paths: list[tuple[Path, float]] = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_dl, k): te for k, te in keys}
        for fut in as_completed(futs):
            p = fut.result()
            if p is not None:
                paths.append((p, futs[fut]))
    paths.sort(key=lambda x: x[1])

    keep_codes = set(fl1.KEEP_STD | fl1.KEEP_LOW)
    lons_o, lats_o, ts_o, mks_o, pow_o = [], [], [], [], []
    # Precompute bounding box mask on first valid NetCDF
    roi_slice = None
    for p, te in paths:
        try:
            with netCDF4.Dataset(str(p), "r") as ds:
                if roi_slice is None:
                    # Find rough row/col range for CA bbox using sparse grid
                    ny, nx = ds["Mask"].shape
                    rr = np.arange(0, ny, 8)
                    cc = np.arange(0, nx, 8)
                    RR, CC = np.meshgrid(rr, cc, indexing="ij")
                    lo_s, la_s = _goes_xy_to_lonlat(ds, RR.ravel(), CC.ravel())
                    hit = (lo_s >= w - 0.5) & (lo_s <= e_b + 0.5) & (la_s >= s_b - 0.5) & (la_s <= n_b + 0.5)
                    if np.any(hit):
                        hr = RR.ravel()[hit]; hc = CC.ravel()[hit]
                        r0, r1 = max(0, int(hr.min()) - 12), min(ny, int(hr.max()) + 13)
                        c0, c1 = max(0, int(hc.min()) - 12), min(nx, int(hc.max()) + 13)
                        roi_slice = (r0, r1, c0, c1)
                    else:
                        continue
                r0, r1, c0, c1 = roi_slice
                mk = np.asarray(ds["Mask"][r0:r1, c0:c1])
                pw = np.asarray(ds["Power"][r0:r1, c0:c1], dtype=np.float32)
                rr_h, cc_h = np.where(np.isin(mk, list(keep_codes)))
                if len(rr_h) > 0:
                    lo_h, la_h = _goes_xy_to_lonlat(ds, rr_h + r0, cc_h + c0)
                    inb = (lo_h >= w) & (lo_h <= e_b) & (la_h >= s_b) & (la_h <= n_b)
                    if np.any(inb):
                        for loi, lai, mki, pwi in zip(lo_h[inb], la_h[inb], mk[rr_h[inb], cc_h[inb]], pw[rr_h[inb], cc_h[inb]]):
                            lons_o.append(float(loi))
                            lats_o.append(float(lai))
                            ts_o.append(float(te))
                            mks_o.append(int(mki))
                            pow_o.append(float(pwi) if np.isfinite(pwi) else 0.0)
        except Exception:
            pass
        finally:
            p.unlink(missing_ok=True)

    np.savez_compressed(
        out_p,
        lon=np.asarray(lons_o, dtype=np.float32),
        lat=np.asarray(lats_o, dtype=np.float32),
        t_end_utc_s=np.asarray(ts_o, dtype=np.float64),
        mask=np.asarray(mks_o, dtype=np.int32),
        power_mw=np.asarray(pow_o, dtype=np.float32),
    )
    print(f"  [GOES17-FDCC] {fire_id}: saved {len(ts_o)} fire pixels across {len(paths)} scans", flush=True)
    return {
        "cached": False,
        "n_scans_ok": len(paths),
        "n_pixels": len(ts_o),
        "sha256": sha256_file(out_p),
    }


def fetch_sat_terrain_weather(fire_id: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Fetch ERA5-Land hourly, 30 m Copernicus DEM, MODIS NDII, and GOES-17 FDCC."""
    out_dir = DATA_EXP14 / fire_id
    sat_dir = SAT_CACHE_EXP14 / fire_id
    sat_dir.mkdir(parents=True, exist_ok=True)
    prov: dict[str, Any] = {}

    # 1. Center ERA5 hourly wind/gust JSON (for PASS-4 wind lookup)
    era5_p = out_dir / "era5_hourly.json"
    era5_res = fetch_open_meteo_era5(
        lat=spec["center_ll"][1],
        lon=spec["center_ll"][0],
        start_date=spec["era5_dates"][0],
        end_date=spec["era5_dates"][1],
        cache_path=era5_p,
    )
    prov["era5_center"] = era5_res["provenance"]

    # 2. L2* ERA5-Land 3x3 hourly grid + MODIS NDII + 30 m Copernicus DEM + GOES-17 L1* CMI via Exp 13 helpers
    fsl = _load_repo_script("exp14_fsl", "results_sat_ablation/scripts/fetch_sat_layers.py")
    fe13 = _load_repo_script("exp14_fe13", "scripts/fetch_exp13_upgrades.py")
    fl1 = _load_repo_script("exp14_fl1_cmi", "results_sat_ablation/scripts/fetch_l1_fast_geo.py")
    fl1.CACHE_ROOT = SAT_CACHE_EXP14
    sat_cfg = {
        "bbox": spec["bbox_wse_n"],
        "t0_utc": spec["sim_start_utc"],
        "era5_dates": spec["era5_dates"],
        "era5_grid": spec["era5_grid"],
        "modis_dt": spec["modis_dt"],
        "need_copdem": True,
        "s1_shape": spec["dem_shape"],
    }
    prov["l2_era5_grid"] = fe13.fetch_l2_era5_grid_npz(fsl, fire_id, sat_cfg, sat_dir)

    ndii_p = sat_dir / "l2_modis_ndii.npz"
    if ndii_p.exists() and ndii_p.stat().st_size > 200:
        prov["l2_modis_ndii"] = {"cached": True, "sha256": sha256_file(ndii_p)}
    else:
        try:
            prov["l2_modis_ndii"] = fsl.fetch_modis_ndii(fire_id, sat_cfg, sat_dir)
            if ndii_p.exists():
                prov["l2_modis_ndii"]["sha256"] = sha256_file(ndii_p)
        except Exception as exc:
            prov["l2_modis_ndii"] = {"error": str(exc)[:180]}

    dem_p = sat_dir / "base_copdem30.npz"
    if dem_p.exists() and dem_p.stat().st_size > 1000:
        prov["copdem30"] = {"cached": True, "sha256": sha256_file(dem_p)}
    else:
        try:
            res_dem = fsl.fetch_copdem(fire_id, sat_cfg, sat_dir)
            prov["copdem30"] = res_dem if res_dem is not None else {"status": "missing"}
            if dem_p.exists():
                prov["copdem30"]["sha256"] = sha256_file(dem_p)
        except Exception as exc:
            prov["copdem30"] = {"error": str(exc)[:180]}

    # 3. GOES-17 5-min ABI-L2-FDCC active-fire detections (AWS S3 noaa-goes17)
    prov["goes17_fdcc"] = fetch_goes17_fdcc(fire_id, spec)

    # 4. GOES-17 5-min ABI C07/C14 L1* brightness temperature patches (MPC goes-cmi)
    l1_p = sat_dir / "l1_goes17_radc_5min.npz"
    if l1_p.exists() and l1_p.stat().st_size > 1000:
        with np.load(l1_p) as d:
            prov["goes17_l1_radc"] = {
                "cached": True,
                "n_scans_ok": int(len(d["t_end_utc_s"])),
                "sha256": sha256_file(l1_p),
            }
    else:
        try:
            dt_range = f"{spec['goes_radc_start_utc']}/{spec['goes_radc_end_utc']}"
            res_l1 = fl1.fetch_goes_cmi_mpc(
                fire_id,
                spec["core_evac_bbox_wse_n"],
                dt_range,
                "G17",
                "l1_goes17_radc_5min.npz",
                workers=8,
            )
            if res_l1.get("n_scans_ok", 0) == 0:
                res_l1 = fl1.fetch_goes_cmi_mpc(
                    fire_id,
                    spec["core_evac_bbox_wse_n"],
                    dt_range,
                    "G16",
                    "l1_goes17_radc_5min.npz",
                    workers=8,
                )
            if l1_p.exists():
                res_l1["sha256"] = sha256_file(l1_p)
            prov["goes17_l1_radc"] = res_l1
        except Exception as exc:
            prov["goes17_l1_radc"] = {"error": str(exc)[:180]}
    return prov


# ---------------------------------------------------------------------------
# 4. PeMS Excel Parser + Directed OSM Edge Snapper (Strict <= 150 m Tolerance)
# ---------------------------------------------------------------------------

def _excel_serial_to_dt(serial_val: float) -> datetime:
    # PeMS Zenodo timestamps are local Pacific time (PDT = UTC-7 during Sep-Oct)
    base = datetime(1899, 12, 30) + timedelta(days=float(serial_val))
    # Round to nearest minute to avoid floating-point 11:04:59.9999 artifacts
    sec = round(base.second + base.microsecond / 1e6)
    base = base.replace(second=0, microsecond=0) + timedelta(seconds=sec)
    if base.second >= 30:
        base = base.replace(second=0) + timedelta(minutes=1)
    else:
        base = base.replace(second=0)
    return base


def parse_pems_excel(fire_id: str, spec: dict[str, Any]) -> dict[str, Any]:
    out_p = DATA_EXP14 / fire_id / "pems_parsed.json"
    if out_p.exists() and out_p.stat().st_size > 5000:
        d = json.loads(out_p.read_text(encoding="utf-8"))
        print(f"  [PeMS] {fire_id}: cached ({len(d['stations'])} stations)", flush=True)
        return d

    xlsx_path = ROOT / spec["pems_xlsx"]
    if not xlsx_path.exists():
        raise FileNotFoundError(f"Missing PeMS workbook: {xlsx_path}")

    with zipfile.ZipFile(xlsx_path) as z:
        sst: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            sr = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in sr.findall("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}si"):
                sst.append("".join(t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))

        hdr: list[str] | None = None
        i_tf = i_ts = i_td = i_to = i_th = -1
        lane_spd_cols: list[int] = []

        # Store per-station evacuation evaluation-day 5-min series + routine same-time-of-day baseline + FD points
        evac_day = spec["eval_date_local"]
        evac_series: dict[str, list[dict[str, Any]]] = defaultdict(list)
        rout_by_tod: dict[str, dict[str, list[tuple[float, float, float]]]] = defaultdict(lambda: defaultdict(list))
        fd_evac: list[tuple[float, float, float]] = []
        fd_rout: list[tuple[float, float, float]] = []
        lanes_seen: dict[str, int] = defaultdict(int)
        all_evac_days: set[str] = set()
        all_rout_days: set[str] = set()

        with z.open("xl/worksheets/sheet1.xml") as f:
            for ev, el in ET.iterparse(f, events=("end",)):
                if el.tag.endswith("}row"):
                    rmap: dict[int, str] = {}
                    mc = 0
                    for c in el:
                        ref = c.attrib.get("r", "")
                        ci = 0
                        for ch in ref:
                            if ch.isalpha():
                                ci = ci * 26 + (ord(ch) - 64)
                            else:
                                break
                        ci -= 1
                        if ci > mc:
                            mc = ci
                        t = c.attrib.get("t", "")
                        v = c.find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
                        rmap[ci] = "" if (v is None or v.text is None) else (sst[int(v.text)] if t == "s" else v.text)
                    vals = [rmap.get(i, "") for i in range(mc + 1)]
                    if hdr is None:
                        hdr = vals
                        i_th = hdr.index("Detector health (%)")
                        i_td = hdr.index("T Density (veh/km/lane)")
                        i_tf = hdr.index("T Flow (veh/h/lane)")
                        i_to = hdr.index("T Occupancy (-)")
                        i_ts = hdr.index("T Speed (km/h)")
                        lane_spd_cols = [
                            i for i, h in enumerate(hdr)
                            if re.match(r"^L\d+\s+Speed \(km/h\)$", h)
                        ]
                    elif len(vals) > i_ts and vals[0]:
                        dt = _excel_serial_to_dt(float(vals[0]))
                        det = vals[1]
                        scen = vals[2]
                        n_act = sum(1 for li in lane_spd_cols if li < len(vals) and vals[li] != "")
                        if n_act > lanes_seen[det]:
                            lanes_seen[det] = n_act
                        if vals[i_ts] == "" or vals[i_tf] == "" or vals[i_td] == "":
                            el.clear()
                            continue
                        spd = float(vals[i_ts])
                        flw_lane = float(vals[i_tf])
                        den_lane = float(vals[i_td])
                        occ = float(vals[i_to]) if vals[i_to] != "" else 0.0
                        hlth = float(vals[i_th]) if vals[i_th] != "" else 100.0
                        day_s = dt.strftime("%Y-%m-%d")
                        tod_s = dt.strftime("%H:%M")
                        if "evac" in scen.lower():
                            all_evac_days.add(day_s)
                            fd_evac.append((den_lane, spd, flw_lane))
                            if day_s == evac_day:
                                evac_series[det].append({
                                    "t_local": dt.strftime("%Y-%m-%d %H:%M"),
                                    "tod": tod_s,
                                    "speed_kmh": round(spd, 2),
                                    "flow_vph_lane": round(flw_lane, 2),
                                    "flow_vph_total": round(flw_lane * max(1, n_act), 2),
                                    "density_vpkml": round(den_lane, 3),
                                    "occupancy": round(occ, 4),
                                    "health_pct": round(hlth, 1),
                                    "active_lanes": int(n_act),
                                })
                        else:
                            all_rout_days.add(day_s)
                            fd_rout.append((den_lane, spd, flw_lane))
                            rout_by_tod[det][tod_s].append((spd, flw_lane * max(1, n_act), den_lane))
                    el.clear()

    # Compute empirical speed-density degradation summary (binned 5-veh/km/lane intervals)
    def _fd_profile(pts: list[tuple[float, float, float]]) -> dict[str, Any]:
        arr = np.asarray(pts, dtype=float)
        if len(arr) == 0:
            return {"n": 0}
        k, v, q = arr[:, 0], arr[:, 1], arr[:, 2]
        bins_out = {}
        for k0 in (0, 5, 10, 15, 20, 25, 30, 40):
            k1 = k0 + (5 if k0 < 30 else 10)
            m = (k >= k0) & (k < k1)
            if int(m.sum()) >= 10:
                bins_out[f"{k0}-{k1}"] = {
                    "n": int(m.sum()),
                    "speed_mean_kmh": round(float(np.mean(v[m])), 2),
                    "speed_median_kmh": round(float(np.median(v[m])), 2),
                    "flow_mean_vph_lane": round(float(np.mean(q[m])), 1),
                }
        return {
            "n": int(len(arr)),
            "free_flow_v_k_lt_10_kmh": round(float(np.median(v[k < 10.0])), 2) if np.any(k < 10.0) else None,
            "q_p99_vph_lane": round(float(np.percentile(q, 99)), 1),
            "q_max_vph_lane": round(float(np.max(q)), 1),
            "k_p99_vpkml": round(float(np.percentile(k, 99)), 2),
            "bins": bins_out,
        }

    stations_out: dict[str, Any] = {}
    for det in sorted(evac_series.keys()):
        ser = sorted(evac_series[det], key=lambda x: x["t_local"])
        # Attach routine median speed & total flow at matching time-of-day
        for pt in ser:
            rb = rout_by_tod[det].get(pt["tod"], [])
            if rb:
                pt["routine_speed_kmh"] = round(float(np.median([x[0] for x in rb])), 2)
                pt["routine_flow_vph_total"] = round(float(np.median([x[1] for x in rb])), 2)
            else:
                pt["routine_speed_kmh"] = None
                pt["routine_flow_vph_total"] = None
        stations_out[det] = {
            "detector": det,
            "pems_lanes": int(lanes_seen[det]),
            "n_eval_day_bins": len(ser),
            "series": ser,
        }

    payload = {
        "fire_id": fire_id,
        "source_xlsx": spec["pems_xlsx"],
        "source_sha256": sha256_file(xlsx_path),
        "eval_date_local": evac_day,
        "all_evac_days": sorted(all_evac_days),
        "all_routine_days": sorted(all_rout_days),
        "fundamental_diagram": {
            "routine": _fd_profile(fd_rout),
            "evacuation": _fd_profile(fd_evac),
        },
        "stations": stations_out,
    }
    save_json(out_p, payload, compact=True)
    print(f"  [PeMS] {fire_id}: parsed {len(stations_out)} stations for {evac_day} -> {out_p.relative_to(ROOT)}", flush=True)
    return payload


def _bearing_deg(x1: float, y1: float, x2: float, y2: float) -> float:
    """Azimuth in degrees [0, 360) clockwise from North (UTM y-axis)."""
    ang = math.degrees(math.atan2(x2 - x1, y2 - y1))
    return (ang + 360.0) % 360.0


def _direction_matches_bearing(direction: str, bearing_deg: float) -> bool:
    """Check whether directed OSM highway edge bearing matches PeMS travel direction (N/S)."""
    # US-101 in Sonoma & I-5 in Orange County run roughly NNW-SSE (~310..30 deg for N, ~130..210 deg for S)
    d = direction.upper()
    if d == "N":
        return (bearing_deg <= 65.0) or (bearing_deg >= 285.0)
    if d == "S":
        return 105.0 <= bearing_deg <= 245.0
    if d == "E":
        return 25.0 <= bearing_deg <= 155.0
    if d == "W":
        return 205.0 <= bearing_deg <= 335.0
    return False


def _point_to_segment_dist_m(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def snap_pems_detectors_to_graph(
    fire_id: str,
    spec: dict[str, Any],
    graph_obj: dict[str, Any],
    pems_parsed: dict[str, Any],
    *,
    max_snap_m: float = 150.0,
) -> dict[str, Any]:
    """Snap every verified PeMS detector station to its exact directed OSM highway edge.

    Strictly rejects any station with missing coordinates, snap distance > 150 m,
    highway ref mismatch, or direction mismatch.
    """
    meta_path = RAW_EXP14 / "pems_meta" / "ca_meta.csv"
    ca_meta = {r["ID"]: r for r in csv.DictReader(meta_path.open(encoding="utf-8"))}
    to_utm = Transformer.from_crs(4326, int(spec["epsg"]), always_xy=True)

    node_xy = {nd["id"]: (float(nd["x"]), float(nd["y"])) for nd in graph_obj["nodes"]}
    target_ref = str(spec["highway_ref"])

    # Pre-filter candidate directed mainline highway edges matching route ref
    cand_edges: list[tuple[int, dict[str, Any], float, float, float, float, float]] = []
    for ei, ed in enumerate(graph_obj["edges"]):
        if ed.get("raw_highway") not in ("motorway", "trunk", "primary") and ed.get("highway") not in ("motorway", "trunk"):
            continue
        ref_str = str(ed.get("ref") or "")
        name_str = str(ed.get("name") or "")
        # Match route number (e.g. "US 101" / "101" or "I 5" / "5") avoiding spurious substrings like "1010" or "55"
        ref_tokens = re.findall(r"\d+", ref_str + " " + name_str)
        if target_ref not in ref_tokens:
            continue
        x1, y1 = node_xy[ed["u"]]
        x2, y2 = node_xy[ed["v"]]
        brg = _bearing_deg(x1, y1, x2, y2)
        cand_edges.append((ei, ed, x1, y1, x2, y2, brg))

    # Select station list & provenance tag per fire
    if fire_id == "glass_2020":
        station_specs = [(lbl, sid, d, None, "exact_pems_vds_id_ca_meta") for lbl, sid, d in GLASS_2020_PEMS_STATIONS]
    elif fire_id == "silverado_2020":
        station_specs = [(lbl, sid, d, pm, "exact_pems_vds_id_ca_meta") for lbl, sid, d, pm in SILVERADO_2020_PEMS_STATIONS]
    elif fire_id == "kincade_2019":
        station_specs = [(lbl, sid, d, None, "corridor_ordered_sonoma_us101_dual_loop") for lbl, sid, d in KINCADE_2019_CORRIDOR_ANCHORS]
    else:
        station_specs = []

    matched: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for lbl, sid, direction, pm, prov_tag in station_specs:
        pems_st = pems_parsed["stations"].get(lbl)
        pems_lanes = int(pems_st["pems_lanes"]) if pems_st else None
        meta = ca_meta.get(sid)
        if meta is None:
            rejected.append({
                "detector": lbl,
                "pems_vds_id": sid,
                "direction": direction,
                "reason": "vds_id_absent_in_ca_meta_csv",
            })
            continue
        lat, lon = float(meta["Lat"]), float(meta["Lng"])
        px, py = to_utm.transform(lon, lat)
        best = None
        for ei, ed, x1, y1, x2, y2, brg in cand_edges:
            if not _direction_matches_bearing(direction, brg):
                continue
            # Prefer mainline motorway over ramps
            is_ramp = str(ed.get("raw_highway", "")).endswith("_link")
            dist = _point_to_segment_dist_m(px, py, x1, y1, x2, y2)
            score = dist + (40.0 if is_ramp else 0.0)
            if best is None or score < best[0]:
                best = (score, dist, ei, ed, brg)

        if best is None or best[1] > max_snap_m:
            rejected.append({
                "detector": lbl,
                "pems_vds_id": sid,
                "direction": direction,
                "lat": lat,
                "lon": lon,
                "snap_distance_m": round(best[1], 2) if best else None,
                "reason": "snap_distance_gt_150m_or_no_matching_directed_edge",
            })
            continue

        _, dist_m, ei, ed, brg = best
        meta_lanes = int(meta["Lanes"]) if meta.get("Lanes") else None
        osm_lanes = ed.get("lanes")
        matched.append({
            "detector": lbl,
            "pems_vds_id": sid,
            "coordinate_provenance": prov_tag,
            "direction": direction,
            "milepost": pm,
            "lat": lat,
            "lon": lon,
            "x": round(px, 2),
            "y": round(py, 2),
            "edge_idx": int(ei),
            "edge_id": ed["id"],
            "osm_source_way": ed["source_way"],
            "osm_highway": ed.get("raw_highway"),
            "osm_ref": ed.get("ref"),
            "osm_name": ed.get("name"),
            "bearing_deg": round(brg, 1),
            "snap_distance_m": round(dist_m, 2),
            "pems_active_lanes": pems_lanes,
            "ca_meta_lanes": meta_lanes,
            "osm_lanes": osm_lanes,
            "pems_vs_meta_lane_match": (pems_lanes == meta_lanes) if (pems_lanes and meta_lanes) else None,
            "pems_vs_osm_lane_match": (pems_lanes == int(round(osm_lanes))) if (pems_lanes and osm_lanes) else None,
        })

    snap_dists = [m["snap_distance_m"] for m in matched]
    payload = {
        "fire_id": fire_id,
        "max_snap_tolerance_m": max_snap_m,
        "n_total_stations": len(station_specs),
        "n_matched": len(matched),
        "n_rejected": len(rejected),
        "median_snap_distance_m": round(float(np.median(snap_dists)), 2) if snap_dists else None,
        "max_snap_distance_m": round(float(np.max(snap_dists)), 2) if snap_dists else None,
        "pems_vs_meta_lane_exact_matches": sum(1 for m in matched if m["pems_vs_meta_lane_match"] is True),
        "pems_vs_osm_lane_exact_matches": sum(1 for m in matched if m["pems_vs_osm_lane_match"] is True),
        "matched": matched,
        "rejected": rejected,
    }
    out_p = DATA_EXP14 / fire_id / "detectors_snapped.json"
    save_json(out_p, payload)
    print(
        f"  [SNAP] {fire_id}: matched {len(matched)}/{len(station_specs)} (rejected={len(rejected)}) | "
        f"med={payload['median_snap_distance_m']} m, max={payload['max_snap_distance_m']} m | "
        f"meta_lane_match={payload['pems_vs_meta_lane_exact_matches']}/{len(matched)}",
        flush=True,
    )
    return payload


# ---------------------------------------------------------------------------
# 5. Read-Only Archive Inventory (Korea VDS, Lahaina, Carr) & Provenance Manifest
# ---------------------------------------------------------------------------

def inventory_readonly_archives() -> dict[str, Any]:
    out: dict[str, Any] = {}

    # Korea Uiseong-Andong & Yeongdeok 2025 VDS archive (read-only)
    vds_root = Path("/Users/jp/wildfireguardian-forecast/research/kcf-validate/out/vds")
    kec_root = Path("/Users/jp/wildfireguardian-forecast/research/kcf-validate/out")
    kr_files = {}
    for p in (
        vds_root / "vds2_summary.json",
        vds_root / "vds2_closure_runs.csv",
        vds_root / "vds2_vs_official_events.csv",
        vds_root / "vds2_vs_model_RD.csv",
        vds_root / "vds2_surge_weekday_check.csv",
        kec_root / "kec_official_closure_events.csv",
        kec_root / "kec_daily_sections.csv",
    ):
        if p.exists():
            kr_files[p.name] = {
                "path": str(p),
                "bytes": p.stat().st_size,
                "sha256": sha256_file(p),
            }
    out["uiseong_yeongdeok_2025_vds_readonly"] = {
        "available": len(kr_files) > 0,
        "n_files": len(kr_files),
        "files": kr_files,
    }

    # Lahaina 2023 read-only timeline anchor archive
    lah_files = {}
    for p in (
        ROOT / "data_cache/lahaina/lahaina_meta.json",
        ROOT / "data_cache/lahaina/lahaina_graph.json",
        ROOT / "data_cache/lahaina/lahaina_arrival.npz",
        ROOT / "data_exp13/lahaina_2023/lahaina_2023_demographics_mapped.json",
    ):
        if p.exists():
            lah_files[p.name] = {
                "path": str(p.relative_to(ROOT)),
                "bytes": p.stat().st_size,
                "sha256": sha256_file(p),
            }
    out["lahaina_2023_timeline_readonly"] = {
        "available": len(lah_files) > 0,
        "n_files": len(lah_files),
        "files": lah_files,
    }

    # Carr 2018 Survey (Zenodo 4408243)
    carr_csv = RAW_EXP14 / "carr_2018" / "Wong_Carr_Wildfire_Dataset.csv"
    carr_pdf = RAW_EXP14 / "carr_2018" / "Wong_Carr_Wildfire_Survey.pdf"
    out["carr_2018_survey"] = {
        "zenodo_record_id": 4408243,
        "doi": "10.5281/zenodo.4408243",
        "csv_available": carr_csv.exists(),
        "csv_bytes": carr_csv.stat().st_size if carr_csv.exists() else 0,
        "csv_sha256": sha256_file(carr_csv) if carr_csv.exists() else None,
        "pdf_sha256": sha256_file(carr_pdf) if carr_pdf.exists() else None,
    }

    # PeMS ca_meta.csv metadata
    ca_meta_p = RAW_EXP14 / "pems_meta" / "ca_meta.csv"
    out["pems_ca_meta"] = {
        "source": "LargeST NeurIPS 2023 (Kaggle liuxu77/largest/ca_meta.csv; Caltrans PeMS VDS metadata)",
        "available": ca_meta_p.exists(),
        "bytes": ca_meta_p.stat().st_size if ca_meta_p.exists() else 0,
        "sha256": sha256_file(ca_meta_p) if ca_meta_p.exists() else None,
    }
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Experiment 14 Phase A Empirical Data Fetcher")
    ap.add_argument("--fires", nargs="*", default=list(FIRE_SPECS.keys()))
    ap.add_argument("--force-osm", action="store_true")
    ap.add_argument("--parse-pems-only", action="store_true")
    ap.add_argument("--manifest-only", action="store_true")
    args = ap.parse_args()

    DATA_EXP14.mkdir(parents=True, exist_ok=True)
    if args.parse_pems_only:
        for fid in args.fires:
            parse_pems_excel(fid, FIRE_SPECS[fid])
        return
    if args.manifest_only:
        manifest_p = DATA_EXP14 / "exp14_data_manifest.json"
        m = json.loads(manifest_p.read_text(encoding="utf-8"))
        m["readonly_and_survey_archives"] = inventory_readonly_archives()
        m["generated_utc"] = utc_now_iso()
        save_json(manifest_p, m)
        print(f"[Exp 14] Updated local archive inventory in {manifest_p.relative_to(ROOT)}", flush=True)
        return
    manifest: dict[str, Any] = {
        "schema_version": "exp14.data_manifest.v1",
        "generated_utc": utc_now_iso(),
        "fires": {},
        "readonly_and_survey_archives": inventory_readonly_archives(),
    }

    for fid in args.fires:
        spec = FIRE_SPECS[fid]
        print(f"\n================ [Exp 14 Fetch: {fid}] ================", flush=True)
        # 1. Verify CAL FIRE perimeter exists
        perim_p = DATA_EXP14 / fid / "calfire_perimeter.geojson"
        if not perim_p.exists():
            raise FileNotFoundError(f"Missing CAL FIRE perimeter at {perim_p}")

        # 2. Fetch Overpass OSM road network & build directed graph
        ov_payload = fetch_overpass_road_elements(fid, spec, force=args.force_osm)
        graph_obj = build_directed_graph_from_overpass(fid, spec, ov_payload)

        # 3. Map US Census TIGERweb 2020 + ACS 5-yr tract demographics
        demo_obj = build_fire_demographics(fid, spec, graph_obj)

        # 4. Fetch causal ERA5 + MODIS NDII + Copernicus DEM 30 m + GOES-17 5-min FDCC
        sat_prov = fetch_sat_terrain_weather(fid, spec)

        # 5. Parse PeMS Excel 5-min dataset & snap detectors to directed OSM edges
        pems_obj = parse_pems_excel(fid, spec)
        snap_obj = snap_pems_detectors_to_graph(fid, spec, graph_obj, pems_obj, max_snap_m=150.0)

        manifest["fires"][fid] = {
            "display_name": spec["display_name"],
            "biome": spec["biome"],
            "epsg": spec["epsg"],
            "eval_date_local": spec["eval_date_local"],
            "sim_start_utc": spec["sim_start_utc"],
            "horizon_s": spec["horizon_s"],
            "calfire_perimeter_sha256": sha256_file(perim_p),
            "graph_stats": {
                "path": f"data_exp14/{fid}/graph.json",
                "n_nodes": graph_obj["n_nodes"],
                "n_edges": graph_obj["n_edges"],
                "sha256": sha256_file(DATA_EXP14 / fid / "graph.json"),
            },
            "demographics": {
                "path": f"data_exp14/{fid}/demographics_mapped.json",
                "acs_vintage": demo_obj["acs_vintage"],
                "n_origins": demo_obj["n_origins"],
                "conservation_rel_err": demo_obj["mapping_acs"]["totals"]["conservation_rel_err"],
                "totals": demo_obj["mapping_acs"]["totals"],
                "sha256": sha256_file(DATA_EXP14 / fid / "demographics_mapped.json"),
            },
            "pems_empirical": {
                "source_xlsx": spec["pems_xlsx"],
                "source_sha256": pems_obj["source_sha256"],
                "parsed_sha256": sha256_file(DATA_EXP14 / fid / "pems_parsed.json"),
                "n_stations_parsed": len(pems_obj["stations"]),
                "snapped_summary": {
                    "n_matched": snap_obj["n_matched"],
                    "n_rejected": snap_obj["n_rejected"],
                    "median_snap_distance_m": snap_obj["median_snap_distance_m"],
                    "max_snap_distance_m": snap_obj["max_snap_distance_m"],
                    "pems_vs_meta_lane_exact_matches": snap_obj["pems_vs_meta_lane_exact_matches"],
                },
            },
            "satellite_and_weather": sat_prov,
        }

    manifest_p = DATA_EXP14 / "exp14_data_manifest.json"
    save_json(manifest_p, manifest)
    print(f"\n[Exp 14 Phase A] Complete! Manifest saved to {manifest_p.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
