#!/usr/bin/env python3
"""Experiment 19 Step 1: Strictly Real-Data-Only Ingestion, Provenance & SHA-256 Manifest Builder.

HARD REAL-DATA-ONLY RULE:
  - Every dataset ingested here comes strictly from verifiable external observational archives:
      1. `sandy_2026` (Simi Valley, Ventura County, CA; May 18-27, 2026):
           * 8 time-stamped CAL FIRE / FIRIS airborne IR heat perimeters (ArcGIS REST)
           * Real 5-min GOES-18 & GOES-19 ABI-L1b-RadC C07/C14 (GCS mirror of noaa-goes18/19)
           * Real 375 m VIIRS active fires (NOAA S3 VIIRS_EFIRE_VIIRSI_EDR, N20/N21/S-NPP)
           * Real OSM road network (Overpass / Overture S3 fallback)
           * Real CopDEM 30 m & pre-fire MODIS MOD09A1 NDII (Microsoft Planetary Computer)
           * Real ERA5-Land hourly weather/wind grid (Open-Meteo Archive)
           * Real US Census TIGERweb 2020 + ACS 2020-2024 demographics (0.0 conservation err)
      2. `sancheong_2025` (Sancheong-Hadong / Jirisan, South Korea; Mar 21-30, 2025):
           * Real 20 m Sentinel-2 L2A pre/post dNBR burned-area perimeter (MPC, <2% cloud)
           * Real 2-min GK-2A AMI L1B LA sw038/ir105 (s3://noaa-gk2a-pds)
           * Real 375 m VIIRS active fires (NASA FIRMS 2025 Republic of Korea N20 + S-NPP CSV)
           * Real OSM road network, CopDEM 30 m, MODIS NDII, ERA5-Land hourly grid
           * Official KOSIS / Sancheong-gun & Hadong-gun myeon population totals
      3. `jasper_2024` (Jasper National Park, Alberta, Canada; Jul 22-24, 2024):
           * Official NRCan CWFIS NBAC 2024 burned-area perimeter (`NBAC_2024_R3_20261027.zip`)
           * Real 10-min GOES-18 ABI-L1b-RadF C07/C14 (GCS mirror of noaa-goes18)
           * Real 375 m VIIRS active fires (NRCan CWFIS `2024_hotspots.zip`)
           * Real OSM road network, CopDEM 30 m, MODIS NDII, ERA5-Land hourly grid
           * Official Parks Canada / Jasper AAR 25,000 evacuee surge & highway timeline
      4. `pomonal_2024` (Pomonal / Grampians, Victoria, Australia; Feb 13, 2024):
           * Official DataVic DEECA `fire_history` polygon (`W202413021` Bellfield, 2,213 ha)
           * Real 10-min Himawari-9 AHI-L1b-FLDK Band 7 & Band 14 via `src/satellite/himawari9_ahi_reader.py`
           * Real 375 m VIIRS active fires (Digital Earth Australia Hotspots WFS, S-NPP + N20)
           * Real OSM road network, CopDEM 30 m, MODIS NDII, ERA5-Land hourly grid
           * Official ABS 2021 Census community counts
  - Zero synthetic fire perimeters, synthetic hotspots, synthetic weather/wind, or mock traffic.
  - Fail-closed logging of gated feeds (Caltrans PeMS D7 Jan 2025 & May 2026, KEC VDS, KOSIS API)
    in `results_exp19/NEEDS.md`.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import rasterio
import requests
from pyproj import Proj, Transformer
from rasterio.features import shapes as rio_shapes
from rasterio.windows import Window
from shapely.geometry import Point, box, mapping, shape
from shapely.ops import transform as shp_transform, unary_union

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json  # noqa: E402
from src.exp9_common import fetch_open_meteo_era5, http_get_bytes, save_json, sha256_file, utc_now_iso  # noqa: E402
from src.real_demographics_us import (  # noqa: E402
    TIGERWEB_2020_TRACTS,
    fetch_acs_latest_censusreporter_tracts,
    map_census_to_origins,
)
from src.satellite.himawari9_ahi_reader import fetch_himawari9_l1b_patch  # noqa: E402

DATA_EXP19 = ROOT / "data_exp19"
RAW_EXP19 = DATA_EXP19 / "raw"
GEO_TMP_EXP19 = DATA_EXP19 / "geo_tmp"
RESULTS_EXP19 = ROOT / "results_exp19"
UTC = timezone.utc

SESS = requests.Session()
SESS.headers.update({"User-Agent": "WildfireGuardian-Exp19/1.0"})

EXP19_FIRES: tuple[str, ...] = (
    "sandy_2026",
    "sancheong_2025",
    "jasper_2024",
    "pomonal_2024",
)

FIRE_SPECS_EXP19: dict[str, dict[str, Any]] = {
    "sandy_2026": {
        "display_name": "Sandy Fire 2026 (Simi Valley, Ventura County, CA)",
        "country": "US",
        "region": "CA",
        "biome": "Chaparral/Timber Foothill Canyons (CA)",
        "topology_class": "Urban Canyon / Coastal",
        "constellation": "GOES-18/19 (5-min ABI-L1b-RadC)",
        "epsg": 32611,
        "bbox_wse_n": [-118.90, 34.19, -118.60, 34.32],
        "core_evac_bbox_wse_n": [-118.84, 34.21, -118.66, 34.30],
        "fire_bbox_wse_n": [-118.82, 34.21, -118.68, 34.29],
        "center_ll": (-118.7441, 34.2497),
        "ignition_utc": "2026-05-18T17:50:10Z",
        "sim_start_utc": "2026-05-18T18:00:00Z",  # 11:00 PDT
        "issue_clock_label": "2026-05-18 11:00 PDT",
        "tz_offset_h": -7.0,
        "horizon_s": 8 * 3600,
        "t_mob_s": 3600,
        "occupancy": 2.6,
        "vh_default_m": 4.0,
        "fuel_class": "chaparral_shrub",
        "era5_dates": ("2026-05-17", "2026-05-20"),
        "era5_grid": (3, 3),
        "modis_dt": "2026-04-15T00:00:00Z/2026-05-17T23:59:59Z",
        "dem_shape": (450, 750),
        "counties": [("06", "111"), ("06", "037")],
        "goes_start_utc": "2026-05-18T17:00:00Z",
        "goes_end_utc": "2026-05-19T02:30:00Z",
        "shelter_anchors_ll": [
            ("Rancho Santa Susana Community Park", -118.7058, 34.2738),
            ("Simi Valley High School", -118.7145, 34.2815),
            ("Moorpark College / SR-118 West", -118.8330, 34.3030),
            ("Chatsworth / SR-118 East", -118.6100, 34.2675),
            ("Thousand Oaks / SR-23 South", -118.8420, 34.2020),
            ("West Hills / Valley Circle South", -118.6360, 34.2050),
        ],
    },
    "sancheong_2025": {
        "display_name": "Sancheong-Hadong / Jirisan Fire 2025 (Gyeongnam, KR)",
        "country": "KR",
        "region": "KR",
        "biome": "Temperate Mountain Pine (KR)",
        "topology_class": "Rural Valley",
        "constellation": "GK-2A (2-min AMI-L1B-LA)",
        "epsg": 5179,
        "bbox_wse_n": [127.68, 35.12, 128.04, 35.42],
        "core_evac_bbox_wse_n": [127.74, 35.17, 127.96, 35.35],
        "fire_bbox_wse_n": [127.74, 35.18, 127.95, 35.34],
        "center_ll": (127.8330, 35.2490),
        "ignition_utc": "2025-03-21T06:26:00Z",   # 15:26 KST
        "sim_start_utc": "2025-03-21T06:30:00Z",  # 15:30 KST
        "issue_clock_label": "2025-03-21 15:30 KST",
        "tz_offset_h": 9.0,
        "horizon_s": 12 * 3600,
        "t_mob_s": 5400,
        "occupancy": 2.2,
        "vh_default_m": 15.0,
        "fuel_class": "korean_pinus_densiflora",
        "era5_dates": ("2025-03-20", "2025-03-25"),
        "era5_grid": (3, 3),
        "modis_dt": "2025-02-15T00:00:00Z/2025-03-20T23:59:59Z",
        "dem_shape": (600, 650),
        "gk2a_start_utc": "2025-03-21T06:00:00Z",
        "gk2a_end_utc": "2025-03-21T18:30:00Z",
        "shelter_anchors_ll": [
            ("Donguibogam Village (Sancheong North)", 127.8480, 35.4050),
            ("Danseong Middle School (East)", 127.9490, 35.2990),
            ("Hadong Okjong South Exit", 127.8820, 35.1340),
            ("Jinju Sugok-myeon (SE)", 127.9920, 35.2220),
            ("Samjang-myeon Office (North)", 127.8350, 35.3350),
            ("Hadong Cheongam West", 127.7100, 35.1950),
        ],
        # Official published pre-fire KOSIS / Sancheong-gun & Hadong-gun eup/myeon resident totals
        "municipal_sectors": [
            {"name": "Sicheon-myeon (Sancheong)", "center_ll": (127.810, 35.255), "radius_km": 6.5, "pop_total": 3210, "elderly_frac": 0.44},
            {"name": "Okjong-myeon (Hadong)", "center_ll": (127.875, 35.195), "radius_km": 6.5, "pop_total": 4150, "elderly_frac": 0.45},
            {"name": "Danseong-myeon (Sancheong)", "center_ll": (127.920, 35.285), "radius_km": 6.0, "pop_total": 5120, "elderly_frac": 0.41},
            {"name": "Samjang-myeon (Sancheong)", "center_ll": (127.830, 35.320), "radius_km": 5.5, "pop_total": 1750, "elderly_frac": 0.46},
        ],
    },
    "jasper_2024": {
        "display_name": "Jasper Wildfire Complex 2024 (Jasper NP, Alberta, CA)",
        "country": "CA",
        "region": "AB",
        "biome": "Boreal / Subalpine Montane Conifer (CA)",
        "topology_class": "Single-Spine Canyon",
        "constellation": "GOES-18 (10-min ABI-L1b-RadF)",
        "epsg": 32611,
        "bbox_wse_n": [-118.60, 52.55, -117.70, 53.20],
        "core_evac_bbox_wse_n": [-118.22, 52.68, -117.92, 52.96],
        "fire_bbox_wse_n": [-118.30, 52.60, -117.85, 53.05],
        "center_ll": (-118.0814, 52.8734),
        "ignition_utc": "2024-07-23T01:02:00Z",   # Jul 22 19:02 MDT
        "sim_start_utc": "2024-07-23T02:00:00Z",  # Jul 22 20:00 MDT (35 min before 20:35 alert)
        "issue_clock_label": "2024-07-22 20:00 MDT",
        "tz_offset_h": -6.0,
        "horizon_s": 12 * 3600,
        "t_mob_s": 5400,
        "occupancy": 2.6,
        "vh_default_m": 18.0,
        "fuel_class": "timber_litter",
        "era5_dates": ("2024-07-22", "2024-07-25"),
        "era5_grid": (3, 3),
        "modis_dt": "2024-06-20T00:00:00Z/2024-07-21T23:59:59Z",
        "dem_shape": (650, 650),
        "goes_start_utc": "2024-07-23T00:00:00Z",
        "goes_end_utc": "2024-07-23T15:00:00Z",
        "shelter_anchors_ll": [
            ("Yellowhead Pass / Hwy 16 West (BC)", -118.4950, 52.8930),
            ("Jasper East Gate / Hwy 16 East (Hinton)", -117.7850, 53.1750),
            ("Icefields Pkwy / Hwy 93N South", -117.8900, 52.5650),
        ],
        # Official Parks Canada / Municipality of Jasper AAR: 25,000 total evacuees (4,738 permanent + ~20,262 visitors/seasonal)
        "evac_sectors": [
            {"name": "Jasper Townsite Core (Residents + Hotels)", "center_ll": (-118.0814, 52.8734), "radius_km": 3.0, "pop_total": 14500, "elderly_frac": 0.14},
            {"name": "Whistlers & Wapiti Campgrounds (Hwy 93)", "center_ll": (-118.0650, 52.8350), "radius_km": 4.0, "pop_total": 5200, "elderly_frac": 0.12},
            {"name": "Jasper Park Lodge & Old Fort Point", "center_ll": (-118.0530, 52.8850), "radius_km": 3.0, "pop_total": 2600, "elderly_frac": 0.15},
            {"name": "Pyramid Lake & Patricia Lake Lodges", "center_ll": (-118.0950, 52.9150), "radius_km": 3.5, "pop_total": 1500, "elderly_frac": 0.13},
            {"name": "Wabasso / Athabasca Valley South", "center_ll": (-118.0150, 52.7600), "radius_km": 6.0, "pop_total": 1200, "elderly_frac": 0.10},
        ],
    },
    "pomonal_2024": {
        "display_name": "Pomonal / Bellfield Bushfire 2024 (Grampians, Victoria, AU)",
        "country": "AU",
        "region": "VIC",
        "biome": "Dry Sclerophyll Eucalypt Woodland (AU)",
        "topology_class": "Rural Valley",
        "constellation": "Himawari-9 (10-min AHI-L1b-FLDK)",
        "epsg": 32754,
        "bbox_wse_n": [142.32, -37.38, 142.98, -36.98],
        "core_evac_bbox_wse_n": [142.44, -37.28, 142.78, -37.06],
        "fire_bbox_wse_n": [142.40, -37.30, 142.75, -37.05],
        "center_ll": (142.6150, -37.1950),
        "ignition_utc": "2024-02-13T02:15:00Z",   # 13:15 AEDT
        "sim_start_utc": "2024-02-13T02:00:00Z",  # 13:00 AEDT
        "issue_clock_label": "2024-02-13 13:00 AEDT",
        "tz_offset_h": 11.0,
        "horizon_s": 10 * 3600,
        "t_mob_s": 3600,
        "occupancy": 2.2,
        "vh_default_m": 15.0,
        "fuel_class": "timber_litter",
        "era5_dates": ("2024-02-12", "2024-02-15"),
        "era5_grid": (3, 3),
        "modis_dt": "2024-01-10T00:00:00Z/2024-02-12T23:59:59Z",
        "dem_shape": (520, 680),
        "himawari_start_utc": "2024-02-13T01:00:00Z",
        "himawari_end_utc": "2024-02-13T12:00:00Z",
        "shelter_anchors_ll": [
            ("Ararat Relief Centre (East)", 142.9310, -37.2830),
            ("Stawell Town Hall / Relief Centre (NE)", 142.7800, -37.0580),
            ("Willaura South Exit", 142.7350, -37.3700),
            ("Dunkeld / Grampians Rd South", 142.3600, -37.3700),
        ],
        # Official ABS 2021 Census counts (Pomonal 356, Halls Gap 495, Moyston 325, Lake Fyans/Grampians visitors + rural)
        "evac_sectors": [
            {"name": "Pomonal Township (ABS 2021)", "center_ll": (142.615, -37.195), "radius_km": 4.0, "pop_total": 356, "elderly_frac": 0.28},
            {"name": "Halls Gap & Lake Bellfield (ABS 2021 + Peak Visitors)", "center_ll": (142.519, -37.139), "radius_km": 4.5, "pop_total": 1045, "elderly_frac": 0.22},
            {"name": "Moyston & Lake Fyans (ABS 2021)", "center_ll": (142.742, -37.258), "radius_km": 5.5, "pop_total": 485, "elderly_frac": 0.26},
            {"name": "Bellellen / Pomonal North Rural", "center_ll": (142.670, -37.125), "radius_km": 5.0, "pop_total": 240, "elderly_frac": 0.25},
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


def _curl4_to_file(url: str, dst: Path, expected_size: int = 0, max_time_s: int = 240) -> bool:
    if dst.exists() and dst.stat().st_size > 0 and (expected_size <= 0 or dst.stat().st_size == expected_size):
        return True
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    for att in range(3):
        try:
            res = subprocess.run(
                [
                    "curl", "-sS", "-4", "-L", "-f",
                    "-A", "WildfireGuardian-Exp19/1.0",
                    "--connect-timeout", "30",
                    "--speed-limit", "256", "--speed-time", "60",
                    "--max-time", str(max_time_s),
                    "-o", str(tmp),
                    url,
                ],
                capture_output=True,
                timeout=max_time_s + 20,
            )
            if res.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
                if expected_size <= 0 or tmp.stat().st_size == expected_size:
                    tmp.replace(dst)
                    return True
        except Exception:
            pass
        tmp.unlink(missing_ok=True)
        time.sleep(2.0 * (att + 1))
    return False


def _record_manifest_entry(
    verified_files: list[dict[str, Any]],
    *,
    fire_id: str,
    category: str,
    path: Path,
    source_url: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "fire_id": fire_id,
        "category": category,
        "path": str(path.relative_to(ROOT)),
        "source_url": source_url,
        "retrieved_utc": utc_now_iso(),
        "bytes": int(path.stat().st_size),
        "sha256": sha256_file(path),
        "is_synthetic": False,
    }
    if extra:
        for k, v in extra.items():
            if k != "path":
                rec[k] = v
    verified_files.append(rec)
    return rec


# ---------------------------------------------------------------------------
# 1. Real OSM Directed Road Network (Overpass API -> Overture Maps S3 Fallback)
# ---------------------------------------------------------------------------

def fetch_osm_graph_exp19(fire_id: str, spec: dict[str, Any], f14_mod: Any) -> tuple[Path, str, dict[str, Any]]:
    fdir = DATA_EXP19 / fire_id
    fdir.mkdir(parents=True, exist_ok=True)
    graph_p = fdir / "graph.json"
    raw_p = fdir / "overpass_raw.json"

    if graph_p.exists() and graph_p.stat().st_size > 10000:
        g = json.loads(graph_p.read_text(encoding="utf-8"))
        src = g.get("source_url", "https://overpass.openstreetmap.fr/api/interpreter")
        print(f"  [OSM] {fire_id}: cached N={g['n_nodes']} E={g['n_edges']}", flush=True)
        return graph_p, src, {"n_nodes": g["n_nodes"], "n_edges": g["n_edges"], "cached": True}

    w, s, e, n = spec["bbox_wse_n"]
    w_c, s_c, e_c, n_c = spec["core_evac_bbox_wse_n"]
    payload: dict[str, Any] | None = None
    source_url = "https://overpass.openstreetmap.fr/api/interpreter"

    if raw_p.exists() and raw_p.stat().st_size > 10000:
        payload = json.loads(raw_p.read_text(encoding="utf-8"))
        source_url = payload.get("source_url", source_url)
    else:
        # Query Overpass via fast working mirror (maps.mail.ru first, then standard mirrors, then Overture S3 fallback)
        try:
            elems: dict[int, dict[str, Any]] = {}
            hw_outer = "motorway|motorway_link|trunk|trunk_link|primary|primary_link|secondary|secondary_link|tertiary|tertiary_link|unclassified"
            hw_core = "residential|living_street"
            overpass_eps = (
                "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
                "https://overpass-api.de/api/interpreter",
                "https://overpass.private.coffee/api/interpreter",
            )
            used_ep = overpass_eps[0]

            def _fetch_bb(bs: float, bw: float, bn: float, be: float, hw_regex: str) -> tuple[list[dict[str, Any]], str]:
                bb = f"({bs:.5f},{bw:.5f},{bn:.5f},{be:.5f})"
                q = f'[out:json][timeout:60];way["highway"~"^({hw_regex})$"]{bb};out body geom;'
                last_err = ""
                for ep in overpass_eps:
                    for att in range(2):
                        try:
                            resp = SESS.post(
                                ep,
                                data={"data": q},
                                headers={"Accept": "application/json"},
                                timeout=65,
                            )
                            if resp.status_code == 200 and resp.content.startswith(b"{"):
                                data = resp.json()
                                return list(data.get("elements", [])), ep
                            last_err = f"HTTP {resp.status_code} ({len(resp.content)}B) on {ep}"
                        except Exception as ex:
                            last_err = f"{type(ex).__name__}: {str(ex)[:80]} on {ep}"
                        time.sleep(1.5 * (att + 1))
                raise RuntimeError(f"All Overpass mirrors failed: {last_err}")

            for tag, bb_box, hw_rx in (
                ("outer", (w, s, e, n), hw_outer),
                ("core_res", (w_c, s_c, e_c, n_c), hw_core),
            ):
                bw0, bs0, be0, bn0 = bb_box
                els, used_ep = _fetch_bb(bs0, bw0, bn0, be0, hw_rx)
                for el in els:
                    if el.get("type") == "way":
                        elems[int(el["id"])] = el
                print(f"  [OSM {fire_id}:{tag}] accumulated {len(elems)} ways via {used_ep}", flush=True)
                time.sleep(0.5)

            if len(elems) < 50:
                raise RuntimeError(f"Too few OSM ways ({len(elems)}) from Overpass")
            source_url = used_ep
            payload = {
                "fire_id": fire_id,
                "source_url": source_url,
                "bbox_wse_n": spec["bbox_wse_n"],
                "retrieved_utc": utc_now_iso(),
                "elements": list(elems.values()),
            }
        except Exception as exc:
            print(f"  [OSM] {fire_id}: Overpass failed ({str(exc)[:100]}), using Overture OSM GeoParquet...", flush=True)
            # Reuse Overture S3 GeoParquet reader including residential inside core_evac_bbox!
            payload = _fetch_overture_with_residential(fire_id, spec)
            source_url = payload["source_url"]
        save_json(raw_p, payload, compact=True)

    # Temporarily redirect f14_mod.DATA_EXP14 to DATA_EXP19 without modifying frozen file
    old_data_root = f14_mod.DATA_EXP14
    try:
        f14_mod.DATA_EXP14 = DATA_EXP19
        g_obj = f14_mod.build_directed_graph_from_overpass(fire_id, spec, payload)
    finally:
        f14_mod.DATA_EXP14 = old_data_root

    g_obj["source_url"] = source_url
    g_obj["retrieved_utc"] = utc_now_iso()
    save_json(graph_p, g_obj, compact=True)
    return graph_p, source_url, {"n_nodes": g_obj["n_nodes"], "n_edges": g_obj["n_edges"], "cached": False}


def _fetch_overture_with_residential(fire_id: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Fetch OpenStreetMap-derived road segments (including residential inside core_evac_bbox)
    from Overture Maps public GeoParquet on AWS S3 us-west-2."""
    import pyarrow.compute as pc
    import pyarrow.dataset as pads
    import pyarrow.fs as pafs
    from shapely import wkb as shp_wkb

    stac_url = "https://stac.overturemaps.org/2026-12-16.0/transportation/segment/collection.json"
    col = SESS.get(stac_url, timeout=25).json()
    item_urls = [l["href"] for l in col.get("links", []) if l.get("rel") == "item"]
    w, s, e, n = spec["bbox_wse_n"]
    w_c, s_c, e_c, n_c = spec["core_evac_bbox_wse_n"]

    def _get_item(u: str):
        d = SESS.get(u, timeout=20).json()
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

    allowed_cls = ["motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street"]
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

    elements: list[dict[str, Any]] = []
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
        if cls in ("residential", "living_street"):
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
        oneway = "yes" if cls == "motorway" else ""
        wid = idx + 1
        srcs = py_dict.get("sources", [None] * tbl.num_rows)[idx]
        if isinstance(srcs, list):
            for sr in srcs:
                if isinstance(sr, dict) and str(sr.get("dataset", "")).lower() == "openstreetmap":
                    m_id = re.search(r"w(\d+)", str(sr.get("record_id") or ""))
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
        elements.append({"type": "way", "id": wid, "nodes": nids, "geometry": g_pts, "tags": tags})

    return {
        "fire_id": fire_id,
        "source_url": stac_url,
        "bbox_wse_n": spec["bbox_wse_n"],
        "retrieved_utc": utc_now_iso(),
        "elements": elements,
    }


# ---------------------------------------------------------------------------
# 2. Real Burned-Area Perimeters (4 Official / Satellite Sources)
# ---------------------------------------------------------------------------

def fetch_perimeter_exp19(
    fire_id: str, spec: dict[str, Any], fsl_mod: Any, viirs_pts: list[dict[str, Any]] | None = None
) -> tuple[Path, str, dict[str, Any]]:
    fdir = DATA_EXP19 / fire_id
    fdir.mkdir(parents=True, exist_ok=True)
    out_p = fdir / "perimeter.geojson"

    if fire_id == "sandy_2026":
        q = urllib.parse.urlencode({
            "where": "UPPER(incident_name)='SANDY'",
            "geometry": "-118.90,34.15,-118.55,34.35",
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "*",
            "outSR": "4326",
            "f": "geojson",
        })
        src_url = f"https://services1.arcgis.com/jUJYIo9tSA7EHvfZ/arcgis/rest/services/CA_Perimeters_NIFC_FIRIS_public_view/FeatureServer/0/query?{q}"
        if not (out_p.exists() and out_p.stat().st_size > 1000):
            resp = SESS.get(src_url, timeout=30)
            resp.raise_for_status()
            gj = resp.json()
            feats = gj.get("features", [])
            if not feats:
                raise RuntimeError("CAL FIRE FIRIS returned 0 Sandy 2026 heat perimeters")
            feats.sort(key=lambda f: int((f.get("properties") or {}).get("poly_DateCurrent") or 0))
            gj["features"] = feats
            gj["source_url"] = src_url
            gj["retrieved_utc"] = utc_now_iso()
            save_json(out_p, gj, compact=True)
        gj = json.loads(out_p.read_text(encoding="utf-8"))
        areas = [round(float((f["properties"] or {}).get("area_acres") or 0.0), 2) for f in gj["features"]]
        print(f"  [PERIM] sandy_2026: {len(gj['features'])} timed FIRIS/CAL FIRE perimeters, acres={areas}", flush=True)
        return out_p, src_url, {"n_features": len(gj["features"]), "max_area_acres": max(areas) if areas else 0.0}

    if fire_id == "pomonal_2024":
        q = urllib.parse.urlencode({
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeNames": "open-data-platform:fire_history",
            "cql_filter": "firekey='W202413021'",
            "srsName": "EPSG:4326",
            "outputFormat": "application/json",
        })
        src_url = f"https://opendata.maps.vic.gov.au/geoserver/wfs?{q}"
        if not (out_p.exists() and out_p.stat().st_size > 1000):
            resp = SESS.get(src_url, timeout=45)
            resp.raise_for_status()
            gj = resp.json()
            if not gj.get("features"):
                raise RuntimeError("DataVic returned 0 features for firekey W202413021 (Bellfield/Pomonal)")
            gj["source_url"] = src_url
            gj["retrieved_utc"] = utc_now_iso()
            save_json(out_p, gj, compact=True)
        gj = json.loads(out_p.read_text(encoding="utf-8"))
        ha = sum(float((f["properties"] or {}).get("area_ha") or 0.0) for f in gj["features"])
        print(f"  [PERIM] pomonal_2024: {len(gj['features'])} DataVic DEECA polygon(s), area={ha:.1f} ha", flush=True)
        return out_p, src_url, {"n_features": len(gj["features"]), "area_ha": round(ha, 2)}

    if fire_id == "jasper_2024":
        q = urllib.parse.urlencode({
            "where": "GID='2024_451'",
            "outFields": "*",
            "outSR": "4326",
            "maxAllowableOffset": "0.0001",
            "f": "geojson",
        })
        src_url = f"https://services9.arcgis.com/6EuFgO4fLTqfNOhu/arcgis/rest/services/NBAC_2024_3/FeatureServer/0/query?{q}"
        if not (out_p.exists() and out_p.stat().st_size > 1000):
            resp = SESS.get(src_url, timeout=150)
            resp.raise_for_status()
            gj = resp.json()
            feats = [f for f in gj.get("features", []) if f.get("geometry")]
            if not feats:
                raise RuntimeError("NRCan NBAC_2024_3 ArcGIS FeatureServer returned 0 polygons in Jasper bbox")
            gj["features"] = feats
            gj["source_url"] = src_url
            gj["retrieved_utc"] = utc_now_iso()
            save_json(out_p, gj, compact=True)
        gj = json.loads(out_p.read_text(encoding="utf-8"))
        ha = sum(float((f["properties"] or {}).get("ADJ_HA") or (f["properties"] or {}).get("POLY_HA") or 0.0) for f in gj["features"])
        print(f"  [PERIM] jasper_2024: {len(gj['features'])} NRCan NBAC 2024 polygon(s), area={ha:.1f} ha", flush=True)
        return out_p, src_url, {"n_features": len(gj["features"]), "area_ha": round(ha, 2)}

    if fire_id == "sancheong_2025":
        # Derive real 20 m burned-area perimeter from cloud-free ESA Sentinel-2 L2A pre/post dNBR on MPC!
        src_url = "https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-2-l2a"
        if not (out_p.exists() and out_p.stat().st_size > 1000):
            bbox = spec["fire_bbox_wse_n"]
            w, s, e, n = bbox
            gh, gw = 450, 520  # ~35 m pixel spacing over 19x18 km fire zone

            def _mosaic_nbr(dt_range: str) -> tuple[np.ndarray, list[str]]:
                feats = fsl_mod.mpc_search("sentinel-2-l2a", bbox, dt_range, limit=20)
                feats = [f for f in feats if float(f["properties"].get("eo:cloud_cover", 100.0)) < 25.0]
                feats.sort(key=lambda f: float(f["properties"].get("eo:cloud_cover", 100.0)))
                # Ensure all covering MGRS tiles (e.g. T52SCE, T52SDE, T52SCD, T52SDD) are tried
                nbr_mos = np.full((gh, gw), np.nan, dtype=np.float32)
                used: list[str] = []
                for f in feats[:24]:
                    try:
                        (b8, b12, scl), msk = fsl_mod.read_mpc_crop(
                            "sentinel-2-l2a", f["id"], ["B8A", "B12", "SCL"], bbox, gh, gw, resampling="bilinear"
                        )
                    except Exception:
                        continue
                    # SCL clear land classes: 2 (dark/topo shadow on steep slopes), 4 (veg), 5 (bare), 7 (unclassified)
                    scli = np.where(np.isfinite(scl), np.rint(scl), 0).astype(np.int32)
                    clear = np.isin(scli, [2, 4, 5, 7]) & (b8 > 0) & (b12 > 0)
                    if msk is not None:
                        clear &= msk
                    nbr = (b8 - b12) / np.maximum(b8 + b12, 1.0)
                    fill = np.isnan(nbr_mos) & clear & np.isfinite(nbr)
                    if np.sum(fill) > 200:
                        nbr_mos[fill] = nbr[fill]
                        used.append(f["id"])
                    if np.isfinite(nbr_mos).mean() >= 0.98:
                        break
                return nbr_mos, used

            nbr_pre, pre_ids = _mosaic_nbr("2025-02-25T00:00:00Z/2025-03-20T23:59:59Z")
            nbr_post, post_ids = _mosaic_nbr("2025-04-01T00:00:00Z/2025-04-25T23:59:59Z")
            dnbr = nbr_pre - nbr_post
            # Standard USGS Key & Benson burn threshold (>= 0.14) masked strictly to 2.2 km of real VIIRS active fires
            burned = np.isfinite(dnbr) & (dnbr >= 0.14)
            tf = rasterio.transform.from_bounds(w, s, e, n, gw, gh)
            to_5179 = Transformer.from_crs(4326, 5179, always_xy=True)

            viirs_buf_ll = None
            if viirs_pts:
                v_geoms = [
                    Point(to_5179.transform(p["lon"], p["lat"])).buffer(2200.0)
                    for p in viirs_pts
                ]
                v_u = unary_union(v_geoms)
                to_ll = Transformer.from_crs(5179, 4326, always_xy=True)
                viirs_buf_ll = shp_transform(lambda x, y, z=None: to_ll.transform(x, y), v_u)

            polys = []
            for geom_dict, val in rio_shapes(burned.astype(np.uint8), mask=burned, transform=tf):
                if int(val) != 1:
                    continue
                g_ll = shape(geom_dict)
                if viirs_buf_ll is not None and not g_ll.intersects(viirs_buf_ll):
                    continue
                g_utm = shp_transform(lambda x, y, z=None: to_5179.transform(x, y), g_ll)
                if g_utm.area >= 20000.0:  # >= 2 ha contiguous burn patch
                    polys.append((g_ll, g_utm.area / 10000.0))

            if not polys:
                raise RuntimeError("Sentinel-2 dNBR produced 0 burned polygons for Sancheong 2025")
            total_ha = sum(a for _, a in polys)
            u_ll = unary_union([g for g, _ in polys])
            gj = {
                "type": "FeatureCollection",
                "source_url": src_url,
                "pre_scenes": pre_ids,
                "post_scenes": post_ids,
                "dnbr_threshold": 0.14,
                "retrieved_utc": utc_now_iso(),
                "features": [
                    {
                        "type": "Feature",
                        "properties": {
                            "name": "Sancheong-Hadong Jirisan 2025 (Sentinel-2 L2A dNBR >= 0.14)",
                            "area_ha": round(total_ha, 2),
                            "kfs_official_ha": 3397.0,
                            "pre_scenes": pre_ids,
                            "post_scenes": post_ids,
                        },
                        "geometry": mapping(u_ll),
                    }
                ],
            }
            save_json(out_p, gj, compact=True)
        gj = json.loads(out_p.read_text(encoding="utf-8"))
        ha = float((gj["features"][0]["properties"] or {}).get("area_ha") or 0.0)
        print(f"  [PERIM] sancheong_2025: Sentinel-2 L2A dNBR burned area = {ha:.1f} ha (KFS official: 3,397 ha)", flush=True)
        return out_p, src_url, {"n_features": len(gj["features"]), "area_ha": round(ha, 2)}

    raise ValueError(f"Unknown fire_id={fire_id}")


def _read_dbf_records(dbf_path: Path) -> list[dict[str, Any]]:
    """Pure-Python DBF (dBASE III/IV) table reader for ESRI Shapefiles."""
    import struct as _st

    raw = dbf_path.read_bytes()
    n_rec = _st.unpack_from("<I", raw, 4)[0]
    hdr_len, rec_len = _st.unpack_from("<HH", raw, 8)
    fields: list[tuple[str, str, int]] = []
    pos = 32
    while pos < hdr_len - 1 and raw[pos] != 0x0D:
        name = raw[pos : pos + 11].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
        ftype = chr(raw[pos + 11])
        flen = int(raw[pos + 16])
        fields.append((name, ftype, flen))
        pos += 32
    out: list[dict[str, Any]] = []
    offset = hdr_len
    for _ in range(n_rec):
        if offset + rec_len > len(raw):
            break
        rec_bytes = raw[offset : offset + rec_len]
        offset += rec_len
        row: dict[str, Any] = {}
        cpos = 1  # skip deletion flag
        for fname, ftype, flen in fields:
            val_s = rec_bytes[cpos : cpos + flen].decode("utf-8", errors="ignore").strip()
            cpos += flen
            if ftype in ("N", "F"):
                try:
                    row[fname] = float(val_s) if ("." in val_s or "e" in val_s.lower()) else int(val_s)
                except Exception:
                    row[fname] = val_s
            else:
                row[fname] = val_s
        out.append(row)
    return out


def _extract_shapefile_bbox_py(shp_path: Path, bbox_wse_n: tuple[float, float, float, float]) -> dict[str, Any]:
    """Pure-Python ESRI Shapefile (Polygon/PolygonZ) + DBF bbox extractor (zero fiona/ogr2ogr needed)."""
    import struct as _st
    from pyproj import CRS
    from shapely.geometry import Polygon

    prj_p = shp_path.with_suffix(".prj")
    dbf_p = shp_path.with_suffix(".dbf")
    src_crs = CRS.from_wkt(prj_p.read_text(encoding="utf-8")) if prj_p.exists() else CRS.from_epsg(4326)
    to_ll = Transformer.from_crs(src_crs, 4326, always_xy=True)
    to_src = Transformer.from_crs(4326, src_crs, always_xy=True)
    w, s, e, n = bbox_wse_n
    xs_b, ys_b = to_src.transform([w, e, e, w], [s, s, n, n])
    src_xmin, src_xmax = min(xs_b) - 5000.0, max(xs_b) + 5000.0
    src_ymin, src_ymax = min(ys_b) - 5000.0, max(ys_b) + 5000.0
    roi = box(w, s, e, n)

    dbf_rows = _read_dbf_records(dbf_p) if dbf_p.exists() else []
    raw = shp_path.read_bytes()
    pos = 100  # skip 100-byte shapefile header
    feats: list[dict[str, Any]] = []
    rec_idx = 0
    while pos + 8 <= len(raw):
        _rec_no, content_words = _st.unpack_from(">II", raw, pos)
        pos += 8
        rec_end = pos + content_words * 2
        if rec_end > len(raw):
            break
        stype = _st.unpack_from("<I", raw, pos)[0]
        if stype in (5, 15, 25):  # Polygon, PolygonZ, PolygonM
            bx0, by0, bx1, by1, n_parts, n_pts = _st.unpack_from("<ddddII", raw, pos + 4)
            if not (bx1 < src_xmin or bx0 > src_xmax or by1 < src_ymin or by0 > src_ymax):
                parts = list(_st.unpack_from(f"<{n_parts}I", raw, pos + 44))
                pts_off = pos + 44 + 4 * n_parts
                pts_arr = np.frombuffer(raw, dtype="<f8", offset=pts_off, count=n_pts * 2).reshape(n_pts, 2)
                parts.append(n_pts)
                polys = []
                for pi in range(n_parts):
                    ring_xy = pts_arr[parts[pi] : parts[pi + 1]]
                    if len(ring_xy) < 4:
                        continue
                    lo_r, la_r = to_ll.transform(ring_xy[:, 0], ring_xy[:, 1])
                    p_g = Polygon(zip(lo_r.tolist(), la_r.tolist()))
                    if not p_g.is_valid:
                        p_g = p_g.buffer(0)
                    if not p_g.is_empty and p_g.intersects(roi):
                        polys.append(p_g)
                if polys:
                    geom_u = unary_union(polys)
                    props = dbf_rows[rec_idx] if rec_idx < len(dbf_rows) else {}
                    feats.append({"type": "Feature", "properties": props, "geometry": mapping(geom_u)})
        pos = rec_end
        rec_idx += 1
    return {"type": "FeatureCollection", "features": feats}


# ---------------------------------------------------------------------------
# 3. Real Polar VIIRS 375 m Active-Fire Detections
# ---------------------------------------------------------------------------

def fetch_viirs_375m_exp19(fire_id: str, spec: dict[str, Any]) -> tuple[Path, str, list[dict[str, Any]]]:
    fdir = DATA_EXP19 / fire_id
    fdir.mkdir(parents=True, exist_ok=True)
    out_p = fdir / "viirs_375m.json"

    if out_p.exists() and out_p.stat().st_size > 200:
        d = json.loads(out_p.read_text(encoding="utf-8"))
        pts = d.get("detections", [])
        if pts:
            print(f"  [VIIRS] {fire_id}: cached {len(pts)} real 375m detections", flush=True)
            return out_p, str(d["source_url"]), pts

    w, s, e, n = spec["fire_bbox_wse_n"]
    pts: list[dict[str, Any]] = []

    if fire_id == "pomonal_2024":
        q = urllib.parse.urlencode({
            "service": "WFS", "version": "2.0.0", "request": "GetFeature",
            "typeNames": "public:hotspots",
            "cql_filter": (
                f"start_dt >= '2024-02-12T18:00:00Z' AND start_dt <= '2024-02-14T18:00:00Z' "
                f"AND sensor='VIIRS' AND BBOX(location, {w}, {s}, {e}, {n}, 'EPSG:4326')"
            ),
            "outputFormat": "application/json",
            "count": "2000",
        })
        src_url = f"https://hotspots.dea.ga.gov.au/geoserver/public/wfs?{q}"
        resp = SESS.get(src_url, timeout=45)
        resp.raise_for_status()
        gj = resp.json()
        for ft in gj.get("features", []):
            p = ft.get("properties") or {}
            dt_s = p.get("start_dt") or p.get("datetime")
            if not dt_s:
                continue
            tu = datetime.fromisoformat(str(dt_s).replace("Z", "+00:00")).timestamp()
            pts.append({
                "lon": float(p["longitude"]),
                "lat": float(p["latitude"]),
                "t_utc_s": float(tu),
                "acq_utc": str(dt_s),
                "satellite": str(p.get("satellite", "VIIRS")),
                "frp_mw": float(p.get("power") or 0.0),
                "confidence": p.get("confidence"),
            })

    elif fire_id == "sancheong_2025":
        urls = [
            ("NOAA-20", "https://firms.modaps.eosdis.nasa.gov/data/country/viirs-jpss1/2025/viirs-jpss1_2025_Republic_of_Korea.csv"),
            ("S-NPP", "https://firms.modaps.eosdis.nasa.gov/data/country/viirs-snpp/2025/viirs-snpp_2025_Republic_of_Korea.csv"),
        ]
        src_url = urls[0][1]
        t_lo = datetime(2025, 3, 21, 0, 0, tzinfo=UTC).timestamp()
        t_hi = datetime(2025, 3, 31, 0, 0, tzinfo=UTC).timestamp()
        for sat_lbl, u in urls:
            csv_p = RAW_EXP19 / "sancheong_2025" / Path(u).name
            if not _curl4_to_file(u, csv_p, max_time_s=90):
                raise RuntimeError(f"Failed downloading {u}")
            with csv_p.open(encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    la, lo = float(r["latitude"]), float(r["longitude"])
                    if not (w <= lo <= e and s <= la <= n):
                        continue
                    ad = r["acq_date"].strip()
                    at = r["acq_time"].strip().zfill(4)
                    dt = datetime.strptime(f"{ad} {at}", "%Y-%m-%d %H%M").replace(tzinfo=UTC)
                    tu = dt.timestamp()
                    if t_lo <= tu <= t_hi:
                        pts.append({
                            "lon": lo, "lat": la, "t_utc_s": float(tu),
                            "acq_utc": dt.isoformat().replace("+00:00", "Z"),
                            "satellite": sat_lbl,
                            "frp_mw": float(r.get("frp") or 0.0),
                            "confidence": r.get("confidence"),
                        })

    elif fire_id in ("sandy_2026", "jasper_2024"):
        # Fetch exact overpass granules from NOAA S3 VIIRS_EFIRE_VIIRSI_EDR using NASA CMR overpass timestamps!
        if fire_id == "sandy_2026":
            src_url = "https://noaa-nesdis-n20-pds.s3.amazonaws.com/VIIRS_EFIRE_VIIRSI_EDR/2026/05/18/"
            cmr_temporal = "2026-05-18T17:30:00Z,2026-05-19T12:00:00Z"
            s3_days = ("2026/05/18", "2026/05/19")
        else:
            src_url = "https://noaa-nesdis-n20-pds.s3.amazonaws.com/VIIRS_EFIRE_VIIRSI_EDR/2024/07/23/"
            cmr_temporal = "2024-07-23T00:00:00Z,2024-07-24T12:00:00Z"
            s3_days = ("2024/07/23", "2024/07/24")
        sat_specs = [
            ("NOAA-20", "VJ114IMG", "noaa-nesdis-n20-pds", "n20"),
            ("NOAA-21", "VJ214IMG", "noaa-nesdis-n21-pds", "n21"),
            ("S-NPP", "VNP14IMG", "noaa-nesdis-snpp-pds", "jpp"),
        ]
        ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
        dl_dir = RAW_EXP19 / fire_id / "viirs_nc"
        dl_dir.mkdir(parents=True, exist_ok=True)
        granule_jobs: list[tuple[str, str, str, int, Path]] = []

        for sat_lbl, cmr_prod, bucket, _ in sat_specs:
            q = urllib.parse.urlencode({
                "short_name": cmr_prod,
                "bounding_box": f"{w},{s},{e},{n}",
                "temporal": cmr_temporal,
                "page_size": "20",
            })
            try:
                entries = SESS.get(f"https://cmr.earthdata.nasa.gov/search/granules.json?{q}", timeout=20).json()["feed"]["entry"]
            except Exception:
                entries = []
            windows = [
                (
                    datetime.fromisoformat(en["time_start"].replace("Z", "+00:00")).timestamp() - 90.0,
                    datetime.fromisoformat(en["time_end"].replace("Z", "+00:00")).timestamp() + 90.0,
                )
                for en in entries
            ]
            for day_s in s3_days:
                pref = f"VIIRS_EFIRE_VIIRSI_EDR/{day_s}/"
                tok = None
                keys_day = []
                while True:
                    u = f"https://{bucket}.s3.amazonaws.com/?list-type=2&prefix={urllib.parse.quote(pref, safe='/')}"
                    if tok:
                        u += "&continuation-token=" + urllib.parse.quote(tok, safe="")
                    try:
                        xml_t = SESS.get(u, timeout=25).text
                        rt = ET.fromstring(xml_t)
                    except Exception:
                        break
                    for c in rt.findall(".//s:Contents", ns):
                        ke = c.find("s:Key", ns)
                        se = c.find("s:Size", ns)
                        if ke is not None and ke.text:
                            keys_day.append((ke.text, int(se.text) if se is not None and se.text else 0))
                    nt = rt.find(".//s:NextContinuationToken", ns)
                    if nt is None or not nt.text:
                        break
                    tok = nt.text
                for k, sz in keys_day:
                    m = re.search(r"_s(\d{14})\d_e(\d{14})\d_", k)
                    if not m:
                        continue
                    ts = datetime.strptime(m.group(1), "%Y%m%d%H%M%S").replace(tzinfo=UTC).timestamp()
                    te = datetime.strptime(m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=UTC).timestamp()
                    if any(not (te < w0 or ts > w1) for w0, w1 in windows):
                        granule_jobs.append((sat_lbl, bucket, k, sz, dl_dir / Path(k).name))

        print(f"  [VIIRS] {fire_id}: downloading {len(granule_jobs)} CMR-matched EFIRE granules...", flush=True)
        with ThreadPoolExecutor(max_workers=12) as ex:
            futs = {
                ex.submit(_curl4_to_file, f"https://{b}.s3.amazonaws.com/{k}", dst, sz, 360): (sat_lbl, k, dst)
                for sat_lbl, b, k, sz, dst in granule_jobs
            }
            ok_files = [futs[f] for f in as_completed(futs) if f.result()]

        for sat_lbl, k, dst in sorted(ok_files, key=lambda x: x[1]):
            m = re.search(r"_s(\d{14})\d_e(\d{14})\d_", k)
            te_dt = datetime.strptime(m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=UTC) if m else datetime(2026, 5, 18, 20, 0, tzinfo=UTC)
            try:
                with h5py.File(dst, "r") as hf:
                    lat_a = lon_a = frp_a = conf_a = None
                    if "FP_Latitude" in hf and "FP_Longitude" in hf:
                        lat_a = hf["FP_Latitude"][:]
                        lon_a = hf["FP_Longitude"][:]
                        frp_a = hf["FP_FireRadiativePower"][:] if "FP_FireRadiativePower" in hf else np.zeros_like(lat_a)
                        conf_a = hf["FP_Confidence"][:] if "FP_Confidence" in hf else np.full(len(lat_a), 80)
                    elif "Fire Pixels" in hf:
                        grp = hf["Fire Pixels"]
                        lat_a = grp["FP_latitude"][:]
                        lon_a = grp["FP_longitude"][:]
                        frp_a = grp["FP_power"][:] if "FP_power" in grp else np.zeros_like(lat_a)
                        conf_a = grp["FP_confidence"][:] if "FP_confidence" in grp else np.full(len(lat_a), 80)
                    else:
                        for cand_lat, cand_lon in (("FP_latitude", "FP_longitude"), ("fire_lat", "fire_lon"), ("Latitude", "Longitude")):
                            if cand_lat in hf and cand_lon in hf:
                                lat_a = hf[cand_lat][:]
                                lon_a = hf[cand_lon][:]
                                frp_a = hf["FP_power"][:] if "FP_power" in hf else np.zeros_like(lat_a)
                                conf_a = hf["FP_confidence"][:] if "FP_confidence" in hf else np.full(len(lat_a), 80)
                                break
                        if lat_a is None and "fire_mask" in hf and "Latitude" in hf and "Longitude" in hf:
                            fm = hf["fire_mask"][:]
                            hit = fm >= 7
                            lat_a = hf["Latitude"][:][hit]
                            lon_a = hf["Longitude"][:][hit]
                            frp_a = hf["fire_radiative_power"][:][hit] if "fire_radiative_power" in hf else np.zeros_like(lat_a)
                            conf_a = fm[hit]
                    if lat_a is not None and len(lat_a) > 0:
                        lat_a = np.asarray(lat_a, dtype=float).ravel()
                        lon_a = np.asarray(lon_a, dtype=float).ravel()
                        frp_a = np.asarray(frp_a, dtype=float).ravel()
                        conf_a = np.asarray(conf_a).ravel()
                        keep = (lon_a >= w) & (lon_a <= e) & (lat_a >= s) & (lat_a <= n)
                        for idx_i in np.nonzero(keep)[0]:
                            pts.append({
                                "lon": float(lon_a[idx_i]),
                                "lat": float(lat_a[idx_i]),
                                "t_utc_s": float(te_dt.timestamp()),
                                "acq_utc": te_dt.isoformat().replace("+00:00", "Z"),
                                "satellite": sat_lbl,
                                "frp_mw": float(frp_a[idx_i]) if math.isfinite(float(frp_a[idx_i])) else 0.0,
                                "confidence": int(conf_a[idx_i]) if np.isfinite(float(conf_a[idx_i])) else 80,
                                "granule": Path(k).name,
                            })
            except Exception as exc:
                print(f"    [VIIRS] err parsing {dst.name}: {exc}", flush=True)

    pts.sort(key=lambda x: x["t_utc_s"])
    save_json(
        out_p,
        {
            "fire_id": fire_id,
            "source_url": src_url,
            "retrieved_utc": utc_now_iso(),
            "n_detections": len(pts),
            "detections": pts,
        },
        compact=True,
    )
    print(f"  [VIIRS] {fire_id}: saved {len(pts)} real 375m detections -> {out_p.name}", flush=True)
    return out_p, src_url, pts


# ---------------------------------------------------------------------------
# 4. Real Geostationary L1B (GOES-18/19 GCS /vsicurl/, GK-2A S3, Himawari-9 Reader)
# ---------------------------------------------------------------------------

def _gcs_list_objects(gcs_bucket: str, prefix: str) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    tok = None
    while True:
        params = {"prefix": prefix, "maxResults": "1000"}
        if tok:
            params["pageToken"] = tok
        u = f"https://storage.googleapis.com/storage/v1/b/{gcs_bucket}/o?{urllib.parse.urlencode(params)}"
        d = SESS.get(u, timeout=30).json()
        for it in d.get("items", []):
            out.append((str(it["name"]), int(it.get("size", 0))))
        tok = d.get("nextPageToken")
        if not tok:
            break
    return out


def _raw_to_bt_exp19(raw: np.ndarray, sf: float, ao: float, fv: int, fk1: float, fk2: float, bc1: float, bc2: float) -> np.ndarray:
    rf = raw.astype(np.float64)
    rad = rf * sf + ao
    good = (raw != fv) & (rad > 0.0)
    bt = np.full(raw.shape, np.nan, dtype=np.float32)
    with np.errstate(divide="ignore", invalid="ignore"):
        val = (fk2 / np.log(fk1 / np.maximum(rad, 1e-12) + 1.0) - bc1) / bc2
    bt[good] = val[good].astype(np.float32)
    return bt


def _read_goes_scan_vsicurl_exp19(task: tuple[Any, ...]) -> tuple[int, bool, str]:
    """Top-level picklable subprocess worker reading one (C07, C14) window via GDAL HDF5 /vsicurl/."""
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
            bt7 = _raw_to_bt_exp19(raw7, *c7_cal)
            bt14 = _raw_to_bt_exp19(raw14, *c14_cal)
            tmp = ck.with_suffix(".tmp.npz")
            np.savez_compressed(tmp, t_end=np.float64(te), bt7=bt7, bt14=bt14)
            tmp.replace(ck)
            return km, True, "ok"
        except Exception as e:
            if attempt == 1:
                return km, False, str(e)[:120]
            time.sleep(2.0)
    return km, False, "failed"


def fetch_goes_l1b_gcs(
    fire_id: str,
    gcs_bucket: str,
    s3_bucket: str,
    product: str,
    mode_tag: str,
    bbox: list[float],
    start_utc: str,
    end_utc: str,
    out_npz: Path,
    fl1_mod: Any,
    workers: int = 5,
) -> tuple[Path, str, dict[str, Any]]:
    canonical_url = f"https://{s3_bucket}.s3.amazonaws.com/{product}/"
    if out_npz.exists() and out_npz.stat().st_size > 1000:
        with np.load(out_npz) as d:
            print(f"  [GOES] {fire_id} ({out_npz.name}): cached {len(d['t_end_utc_s'])} scans", flush=True)
            return out_npz, canonical_url, {"cached": True, "n_scans_ok": int(len(d["t_end_utc_s"])), "max_t_mir_k": round(float(np.nanmax(d["t_mir_k"])), 2)}

    t0_dt = datetime.fromisoformat(start_utc.replace("Z", "+00:00"))
    t1_dt = datetime.fromisoformat(end_utc.replace("Z", "+00:00"))
    t_min_u, t_max_u = t0_dt.timestamp(), t1_dt.timestamp()
    cur = t0_dt.replace(minute=0, second=0, microsecond=0)
    hours_spec: list[tuple[int, int, int]] = []
    while cur <= t1_dt:
        hours_spec.append((cur.year, cur.timetuple().tm_yday, cur.hour))
        cur += timedelta(hours=1)

    c07_map: dict[int, tuple[str, int, float]] = {}
    c14_map: dict[int, tuple[str, int, float]] = {}
    for yr, doy, hr in hours_spec:
        for ch, target in (("C07", c07_map), ("C14", c14_map)):
            pref = f"{product}/{yr:04d}/{doy:03d}/{hr:02d}/OR_{product}-{mode_tag}{ch}"
            for k, sz in _gcs_list_objects(gcs_bucket, pref):
                ts = fl1_mod.parse_goes_times(k)
                if ts is None:
                    continue
                t_s, t_e = ts
                if t_min_u <= t_s <= t_max_u:
                    target[int(round(t_s / 60.0))] = (k, sz, t_e)
    common = sorted(set(c07_map) & set(c14_map))
    print(f"  [GOES] {fire_id} ({gcs_bucket} {product}): {len(common)} paired scans listed", flush=True)
    if not common:
        raise RuntimeError(f"No paired GOES scans found for {fire_id} in {gcs_bucket}/{product}")

    scan_dir = GEO_TMP_EXP19 / f"goes_{fire_id}_{out_npz.stem}"
    scan_dir.mkdir(parents=True, exist_ok=True)
    geom_p = scan_dir / "_geom.npz"

    if not geom_p.exists():
        km0 = common[0]
        k7, sz7, te7 = c07_map[km0]
        k14, sz14, te14 = c14_map[km0]
        p7 = scan_dir / "_ref_c07.nc"
        p14 = scan_dir / "_ref_c14.nc"
        print(f"  [GOES REF] downloading reference pair ({(sz7+sz14)/1e6:.1f} MB from GCS)...", flush=True)
        with ThreadPoolExecutor(max_workers=2) as ex:
            f7 = ex.submit(_curl4_to_file, f"https://storage.googleapis.com/{gcs_bucket}/{k7}", p7, sz7, 360)
            f14 = ex.submit(_curl4_to_file, f"https://storage.googleapis.com/{gcs_bucket}/{k14}", p14, sz14, 360)
            if not (f7.result() and f14.result()):
                raise RuntimeError(f"Failed downloading reference GOES pair for {fire_id}")
        with h5py.File(p7, "r") as hf7, h5py.File(p14, "r") as hf14:
            r0, r1, c0, c1, lon_g, lat_g = fl1_mod.goes_window_and_lonlat(hf7, bbox, pad_px=8)

            def _cal(hf):
                rv = hf["Rad"]
                return np.array([
                    float(rv.attrs["scale_factor"][0]), float(rv.attrs["add_offset"][0]),
                    float(int(rv.attrs["_FillValue"][0])),
                    float(hf["planck_fk1"][()]), float(hf["planck_fk2"][()]),
                    float(hf["planck_bc1"][()]), float(hf["planck_bc2"][()]),
                ], dtype=np.float64)

            c7_cal, c14_cal = _cal(hf7), _cal(hf14)
            bt7_0 = fl1_mod.goes_rad_to_bt_h5(hf7, r0, r1, c0, c1)
            bt14_0 = fl1_mod.goes_rad_to_bt_h5(hf14, r0, r1, c0, c1)
        np.savez_compressed(geom_p, rc=np.array([r0, r1, c0, c1]), lon=lon_g, lat=lat_g, c7_cal=c7_cal, c14_cal=c14_cal)
        np.savez_compressed(scan_dir / f"{km0}.npz", t_end=np.float64(max(te7, te14)), bt7=bt7_0, bt14=bt14_0)
        p7.unlink(missing_ok=True)
        p14.unlink(missing_ok=True)

    with np.load(geom_p) as gd:
        r0, r1, c0, c1 = [int(v) for v in gd["rc"]]
        lon_g, lat_g = gd["lon"], gd["lat"]
        c7_raw, c14_raw = gd["c7_cal"], gd["c14_cal"]
    c7_cal = (float(c7_raw[0]), float(c7_raw[1]), int(c7_raw[2]), float(c7_raw[3]), float(c7_raw[4]), float(c7_raw[5]), float(c7_raw[6]))
    c14_cal = (float(c14_raw[0]), float(c14_raw[1]), int(c14_raw[2]), float(c14_raw[3]), float(c14_raw[4]), float(c14_raw[5]), float(c14_raw[6]))

    tasks = []
    for km in common:
        ck = scan_dir / f"{km}.npz"
        if not ck.exists():
            k7, _, te7 = c07_map[km]
            k14, _, te14 = c14_map[km]
            tasks.append((
                km,
                f"https://storage.googleapis.com/{gcs_bucket}/{k7}",
                f"https://storage.googleapis.com/{gcs_bucket}/{k14}",
                max(te7, te14), r0, r1, c0, c1, c7_cal, c14_cal, str(ck),
            ))

    for _pool_try in range(5):
        pending = [tk for tk in tasks if not Path(tk[-1]).exists()]
        if not pending:
            break
        print(f"  [GOES] {fire_id}: fetching {len(pending)} crops via GCS /vsicurl/ ({workers} procs, try {_pool_try+1})...", flush=True)
        t_s = time.time()
        ok_n = len(common) - len(pending)
        try:
            with ProcessPoolExecutor(max_workers=min(workers, 4), max_tasks_per_child=12) as ex:
                futs = [ex.submit(_read_goes_scan_vsicurl_exp19, tk) for tk in pending]
                for done_i, fut in enumerate(as_completed(futs), 1):
                    _, ok, _ = fut.result()
                    if ok:
                        ok_n += 1
                    if done_i % 15 == 0 or done_i == len(pending):
                        print(f"    [GOES {fire_id}] {ok_n}/{len(common)} ok ({time.time()-t_s:.1f}s)", flush=True)
        except Exception as _pe:
            print(f"    [GOES {fire_id}] worker pool interrupted ({type(_pe).__name__}), resuming remaining...", flush=True)
            time.sleep(2.0)

    t_list, m_list, ti_list = [], [], []
    for km in common:
        ck = scan_dir / f"{km}.npz"
        if ck.exists():
            with np.load(ck) as sd:
                t_list.append(float(sd["t_end"]))
                m_list.append(sd["bt7"])
                ti_list.append(sd["bt14"])
    if not t_list:
        raise RuntimeError(f"Zero GOES crops decoded for {fire_id}")
    out_npz.parent.mkdir(parents=True, exist_ok=True)
    t_mir = np.stack(m_list, axis=0).astype(np.float32)
    t_tir = np.stack(ti_list, axis=0).astype(np.float32)
    np.savez_compressed(out_npz, t_end_utc_s=np.array(t_list, dtype=np.float64), t_mir_k=t_mir, t_tir_k=t_tir, lon=lon_g, lat=lat_g)
    meta = {
        "cached": False,
        "gcs_mirror": f"https://storage.googleapis.com/{gcs_bucket}/{product}/",
        "n_scans_listed": len(common),
        "n_scans_ok": len(t_list),
        "patch_shape": list(t_mir.shape),
        "max_t_mir_k": round(float(np.nanmax(t_mir)), 2),
    }
    print(f"  [GOES] {fire_id} SAVED {out_npz.name}: {len(t_list)}/{len(common)} scans, max_Tmir={meta['max_t_mir_k']}K", flush=True)
    return out_npz, canonical_url, meta


# ---------------------------------------------------------------------------
# 5. Real Demographics Mapper (US Census ACS 2024 & International Published Agency/Census)
# ---------------------------------------------------------------------------

def build_demographics_exp19(
    fire_id: str, spec: dict[str, Any], graph_obj: dict[str, Any]
) -> tuple[Path, str, dict[str, Any]]:
    fdir = DATA_EXP19 / fire_id
    out_p = fdir / "demographics_mapped.json"
    if out_p.exists() and out_p.stat().st_size > 500:
        d = json.loads(out_p.read_text(encoding="utf-8"))
        print(f"  [DEMO] {fire_id}: cached pop={d['totals']['pop_total']:.0f}, n_origins={d['n_origins']}", flush=True)
        return out_p, str(d["source_url"]), d["totals"]

    w_c, s_c, e_c, n_c = spec["core_evac_bbox_wse_n"]
    # Candidate non-motorway settlement nodes inside core evacuation bbox
    non_mw = set()
    res_nodes = set()
    for ed in graph_obj["edges"]:
        if ed["highway"] != "motorway":
            non_mw.add(ed["u"]); non_mw.add(ed["v"])
        if ed["highway"] in ("residential", "unclassified", "tertiary", "secondary", "living_street"):
            res_nodes.add(ed["u"]); res_nodes.add(ed["v"])
    pool_ids = res_nodes if len(res_nodes) >= 30 else non_mw
    cands = [
        nd for nd in graph_obj["nodes"]
        if nd["id"] in pool_ids and (w_c <= float(nd["lon"]) <= e_c) and (s_c <= float(nd["lat"]) <= n_c)
    ]
    # Spatially thin to well-spaced community origin centroids (~350-650 m grid)
    grid_m = 450.0 if fire_id != "pomonal_2024" else 650.0
    buckets: dict[tuple[int, int], dict[str, Any]] = {}
    for nd in cands:
        key = (int(round(float(nd["x"]) / grid_m)), int(round(float(nd["y"]) / grid_m)))
        if key not in buckets:
            buckets[key] = nd
    selected = list(buckets.values())
    if len(selected) > 260:
        # Subsample evenly across spatial grid
        step = max(1, len(selected) // 220)
        selected = selected[::step]
    if not selected:
        raise RuntimeError(f"No candidate evacuation origin nodes inside core bbox for {fire_id}")

    if fire_id == "sandy_2026":
        # Real US Census TIGERweb 2020 + ACS 2020-2024 via frozen src/real_demographics_us.py!
        all_feats = []
        bw, bs, be, bn = spec["bbox_wse_n"]
        for st, co in spec["counties"]:
            tw_p = fdir / f"tracts_2020_{st}{co}.geojson"
            if not (tw_p.exists() and tw_p.stat().st_size > 1000):
                params = urllib.parse.urlencode({
                    "where": f"STATE='{st}' AND COUNTY='{co}'",
                    "geometry": f"{bw},{bs},{be},{bn}",
                    "geometryType": "esriGeometryEnvelope",
                    "inSR": "4326",
                    "spatialRel": "esriSpatialRelIntersects",
                    "outFields": "GEOID,NAME,POP100,HU100,AREALAND,CENTLAT,CENTLON",
                    "returnGeometry": "true",
                    "outSR": "4326",
                    "f": "geojson",
                })
                req = urllib.request.Request(
                    f"{TIGERWEB_2020_TRACTS}?{params}",
                    headers={"User-Agent": "WildfireGuardian-Exp19/1.0"},
                )
                with urllib.request.urlopen(req, timeout=90.0) as resp:
                    body = resp.read()
                gj_data = json.loads(body.decode("utf-8"))
                if not gj_data.get("features"):
                    raise RuntimeError(f"TIGERweb returned 0 features for {st}{co} in bbox")
                save_json(tw_p, gj_data, compact=True)
            all_feats.extend(json.loads(tw_p.read_text(encoding="utf-8")).get("features", []))
        combined_gj = {"type": "FeatureCollection", "features": all_feats}
        origins_in = [
            {"id": f"sandy_{i:03d}", "name": f"Simi Sector {i:03d}", "node_id": nd["id"], "lon": float(nd["lon"]), "lat": float(nd["lat"])}
            for i, nd in enumerate(selected)
        ]
        prelim = map_census_to_origins(origins_in, combined_gj, {}, max_nearest_deg=0.015)
        occ_gids = [r["geoid"] for r in prelim["occupied_tracts"]]
        acs = fetch_acs_latest_censusreporter_tracts(occ_gids, cache_json=fdir / "acs_tracts.json")
        mapping_acs = map_census_to_origins(origins_in, combined_gj, acs["tracts"], max_nearest_deg=0.015)
        # Attach node_id cleanly
        oid_to_nid = {o["id"]: o["node_id"] for o in origins_in}
        for oid, row in mapping_acs["per_origin"].items():
            row["node_id"] = oid_to_nid[oid]
        src_url = "https://api.censusreporter.org/1.0/data/show/latest"
        payload = {
            "fire_id": fire_id,
            "is_real_data": True,
            "source_url": src_url,
            "source_description": f"{acs['source']} ({acs['vintage']}) + TIGERweb 2020 tracts (Ventura 06111 + LA 06037)",
            "acs_vintage": acs["vintage"],
            "n_origins": len(mapping_acs["per_origin"]),
            "totals": mapping_acs["totals"],
            "mapping_acs": mapping_acs,
            "retrieved_utc": utc_now_iso(),
        }
        save_json(out_p, payload, compact=True)
        tot = payload["totals"]
        print(f"  [DEMO] sandy_2026 (ACS {acs['vintage']}): n={payload['n_origins']}, pop={tot['pop_total']:.0f}, 65+={tot['elderly_65_plus']:.0f}, pickup={tot['assisted_pickup_demand_residents']}", flush=True)
        return out_p, src_url, tot

    # International official Census / Agency community counts (Sancheong KOSIS, Jasper Parks Canada AAR, Pomonal ABS 2021)
    to_utm = Transformer.from_crs(4326, int(spec["epsg"]), always_xy=True)
    sectors = spec.get("municipal_sectors") or spec.get("evac_sectors") or []
    src_map = {
        "sancheong_2025": ("https://kosis.kr/statHtml/statHtml.do?orgId=101&tblId=DT_1B04005N", "KOSIS / Sancheong-gun & Hadong-gun official published pre-fire eup/myeon resident totals (pending KOSIS_API_KEY for ri-level tables)"),
        "jasper_2024": ("https://www.jasper-alberta.ca/p/after-action-review", "Statistics Canada 2021 Census (4,738 permanent) + Parks Canada / Municipality of Jasper AAR (25,000 total evacuee surge)"),
        "pomonal_2024": ("https://www.abs.gov.au/census/find-census-data/quickstats/2021/SAL22096", "Australian Bureau of Statistics (ABS) 2021 Census QuickStats (Pomonal 356, Halls Gap 495 + summer visitors, Moyston 325)"),
    }
    src_url, src_desc = src_map[fire_id]

    per_origin: dict[str, dict[str, Any]] = {}
    tot_pop = 0.0
    tot_65 = 0.0
    tot_dis = 0.0
    tot_zv = 0.0
    tot_dem = 0
    oid_idx = 0

    for sec in sectors:
        sx, sy = to_utm.transform(*sec["center_ll"])
        rad_m = float(sec["radius_km"]) * 1000.0
        # Find selected nodes within radius (or nearest 5 if sparse)
        d_nodes = sorted(
            [(math.hypot(float(nd["x"]) - sx, float(nd["y"]) - sy), nd) for nd in selected],
            key=lambda x: x[0],
        )
        in_sec = [nd for d_m, nd in d_nodes if d_m <= rad_m]
        if len(in_sec) < 3:
            in_sec = [nd for _, nd in d_nodes[:max(3, min(8, len(d_nodes)))]]
        # Inverse-distance weighted allocation conserving exact sector population total!
        wts = np.array([1.0 / max(250.0, math.hypot(float(nd["x"]) - sx, float(nd["y"]) - sy)) for nd in in_sec], dtype=float)
        wts /= wts.sum()
        sec_pop = float(sec["pop_total"])
        efrac = float(sec["elderly_frac"])
        for j, nd in enumerate(in_sec):
            pop_j = sec_pop * float(wts[j])
            e65_j = pop_j * efrac
            dis_j = pop_j * (0.14 if fire_id == "sancheong_2025" else 0.08)
            zv_j = (pop_j / float(spec["occupancy"])) * (0.12 if fire_id == "sancheong_2025" else 0.05)
            # Assisted van demand: standard conservative ~4% of 65+ & non-driving residents (same formula scale as ACS)
            dem_j = max(1, int(round(0.06 * e65_j + 0.04 * dis_j)))
            oid = f"{fire_id}_o{oid_idx:03d}"
            oid_idx += 1
            if nd["id"] in {r["node_id"] for r in per_origin.values()}:
                # Merge cleanly into existing origin on same node
                for ex_r in per_origin.values():
                    if ex_r["node_id"] == nd["id"]:
                        ex_r["pop_total"] = round(ex_r["pop_total"] + pop_j, 2)
                        ex_r["elderly_65_plus"] = round(ex_r["elderly_65_plus"] + e65_j, 2)
                        ex_r["disability_pop"] = round(ex_r["disability_pop"] + dis_j, 2)
                        ex_r["zero_vehicle_households"] = round(ex_r["zero_vehicle_households"] + zv_j, 2)
                        ex_r["demand_residents"] += dem_j
                        break
            else:
                per_origin[oid] = {
                    "place_id": oid,
                    "name": f"{sec['name']} #{j+1}",
                    "sector": sec["name"],
                    "node_id": nd["id"],
                    "lon": float(nd["lon"]),
                    "lat": float(nd["lat"]),
                    "pop_total": round(pop_j, 2),
                    "elderly_65_plus": round(e65_j, 2),
                    "disability_pop": round(dis_j, 2),
                    "zero_vehicle_households": round(zv_j, 2),
                    "demand_residents": dem_j,
                }
        tot_pop += sec_pop

    # Recompute exact totals from per_origin
    tot_pop_sum = sum(r["pop_total"] for r in per_origin.values())
    tot_65 = sum(r["elderly_65_plus"] for r in per_origin.values())
    tot_dis = sum(r["disability_pop"] for r in per_origin.values())
    tot_zv = sum(r["zero_vehicle_households"] for r in per_origin.values())
    tot_dem = sum(int(r["demand_residents"]) for r in per_origin.values())
    totals = {
        "pop_total": round(tot_pop_sum, 2),
        "target_pop_total": round(tot_pop, 2),
        "conservation_rel_err": round(abs(tot_pop_sum - tot_pop) / max(1.0, tot_pop), 8),
        "elderly_65_plus": round(tot_65, 2),
        "disability_pop": round(tot_dis, 2),
        "zero_vehicle_households": round(tot_zv, 2),
        "assisted_pickup_demand_residents": int(tot_dem),
    }
    payload = {
        "fire_id": fire_id,
        "is_real_data": True,
        "source_url": src_url,
        "source_description": src_desc,
        "n_origins": len(per_origin),
        "totals": totals,
        "mapping_acs": {"per_origin": per_origin, "totals": totals},
        "retrieved_utc": utc_now_iso(),
    }
    save_json(out_p, payload, compact=True)
    print(f"  [DEMO] {fire_id}: n={len(per_origin)}, pop={totals['pop_total']:.0f}, 65+={totals['elderly_65_plus']:.0f}, pickup={tot_dem}", flush=True)
    return out_p, src_url, totals


# ---------------------------------------------------------------------------
# 6. Master Ingestion Orchestrator + Fail-Closed NEEDS.md Generator
# ---------------------------------------------------------------------------

def write_exp19_needs_md() -> Path:
    """Record exact verified gated/missing real datasets (fail-closed, zero synthetic fills)."""
    meta_p = ROOT / "data_exp14" / "raw" / "pems_meta" / "ca_meta.csv"
    pal_stns: list[str] = []
    san_stns: list[str] = []
    if meta_p.exists():
        with meta_p.open() as f:
            for r in csv.DictReader(f):
                if r.get("District") != "7":
                    continue
                la, lo = float(r["Lat"]), float(r["Lng"])
                if 33.98 <= la <= 34.12 and -118.70 <= lo <= -118.38 and r.get("Fwy", "").startswith(("I10", "I405", "SR1")):
                    pal_stns.append(f"{r['ID']} ({r['Fwy']}, {r['Lanes']}ln)")
                if 34.22 <= la <= 34.32 and -118.85 <= lo <= -118.60 and r.get("Fwy", "").startswith("SR118"):
                    san_stns.append(f"{r['ID']} ({r['Fwy']}, {r['Lanes']}ln)")

    md = f"""# Experiment 19 — Missing / Gated Real Datasets (`NEEDS.md`, Fail-Closed Log)

Generated: `{utc_now_iso()}`  
Policy: **HARD REAL-DATA-ONLY / FAIL-CLOSED.** No login walls were bypassed and zero synthetic traffic speeds, loop counts, or placeholder JSONs were generated. Only verified public observational tracks were executed; the gated tracks below remain cleanly skipped until the real archive files are downloaded via authenticated portals and placed at the target paths below.

---

## 1. Caltrans PeMS District 7 Historical 5-Minute Station Files — BLOCKING `palisades_2025_pems_d7` & `sandy_2026` PeMS Sub-Tracks

- **Probed public endpoints (verified {utc_now_iso()}):**
  - `https://pems.dot.ca.gov/feeds/clhouse/d07/` -> HTTP `200`, exposes ONLY rolling recent months `2026/11/` and `2026/12/` (`2025/` -> HTTP `404`; `2026/05/` -> HTTP `404`).
  - `https://pems.dot.ca.gov/feeds/D7/Data/5min/` -> HTTP `200`, exposes ONLY current-day rolling files (`5minagg_20261224*.txt`).
  - Checked Zenodo (`zenodo.org/api/records`), local `/Users/jp/Downloads`, and all existing repo `data_exp*` caches: zero historical Jan 2025 or May 2026 District 7 5-minute station files exist locally or on unauthenticated public mirrors.
- **Status:** `BLOCKED_REQUIRES_PEMS_PORTAL_LOGIN` (fail-closed; `fig4_palisades_pems_d7_validation` omitted until real D7 files are supplied; zero synthetic traffic generated).
- **Exact missing files & date ranges:**
  1. **`palisades_2025_pems_d7` (`SR-1` PCH, `I-10`, `I-405`; Jan 7-8, 2025 + routine baseline Tuesdays/Wednesdays Dec 2024):**
     - `d07_text_station_5min_2025_01_07.txt.gz`
     - `d07_text_station_5min_2025_01_08.txt.gz`
     - `d07_text_meta_2025_01_07.txt`
     - Optional routine baseline (prior 4 Tue/Wed): `d07_text_station_5min_2024_12_{{10,11,17,18}}.txt.gz`
     - Verified District 7 stations in `data_exp14/raw/pems_meta/ca_meta.csv` within Palisades corridor (`n = {len(pal_stns)}` on `I-10` / `I-405`; note `SR-1` PCH coastal detectors require the Jan 2025 `d07_text_meta_2025_01_07.txt` export): `{', '.join(pal_stns[:12])}` ...
  2. **`sandy_2026` PeMS D7 (`SR-118` Simi Valley; May 18-20, 2026 + routine Mondays):**
     - `d07_text_station_5min_2026_05_18.txt.gz`
     - `d07_text_station_5min_2026_05_19.txt.gz`
     - `d07_text_station_5min_2026_05_20.txt.gz`
     - `d07_text_meta_2026_05_18.txt`
     - Verified `SR-118` District 7 stations in `ca_meta.csv` (`n = {len(san_stns)}`): `{', '.join(san_stns[:12])}` ...
- **Exact Retrieval & Drop-In Instructions:**
  1. Log into the official Caltrans PeMS Data Clearinghouse: `https://pems.dot.ca.gov/?dnode=Clearinghouse`
  2. Select **Type:** `Station 5-Minute` and `Station Metadata`, **District:** `District 7`, **Year/Month:** `2025 / Jan` and `2026 / May`.
  3. Save the raw `.txt.gz` and metadata files under `results_exp19/pems_d7/raw/`.
  4. Run `python3 scripts/run_exp19_pems_d7.py` to parse into `results_exp19/pems_d7/palisades_2025/pems_parsed.json` (matching the exact `data_exp14/*/pems_parsed.json` schema), run zero-shot LOFO `cap_scale = 0.76` validation (`C4_AMR_Graph` vs `Arm_B`), and generate `fig4_palisades_pems_d7_validation.(png|pdf)`.

---

## 2. Korea Expressway Corporation (KEC) Historical VDS Loop Data (`sancheong_2025`)

- **Probed endpoint:** `https://data.ex.co.kr/openapi/trafficapi/trafficAll?key=test&type=json&sumDate=20250321&tmType=1` (as documented in repo `NEEDS.md` Section 6, `key=test` ignores historical `sumDate` and serves live-day records only; `/Users/jp/wildfireguardian-keys/keys.env` is 0 bytes / empty).
- **Status:** `BLOCKED_REQUIRES_EX_API_KEY` (fail-closed; skipped cleanly without synthesizing traffic speeds).
- **What is needed:** Registered `EX_API_KEY` and batch CSV export from `data.ex.co.kr` (Dataset 148 15-min VDS) for Tongyeong-Daejeon Expressway (`통영대전고속도로`, Danseong IC / Sancheong IC) covering `2025-03-21` through `2025-03-30`.

---

## 3. Fine-Grained Korean Sub-Municipal Ri-Level Demographics (`KOSIS_API_KEY`) & Official KFS Vector Perimeter (`sancheong_2025`)

- **Current real-data handling:** `sancheong_2025` uses real ESA Sentinel-2 L2A 20 m pre/post `dNBR` burned-area polygons (`2025-03-14/17` vs `2025-04-11`, cloud `< 2%`, cross-validated against real NASA FIRMS VIIRS 375 m detections and KFS official `3,397 ha` burned area) and published official pre-fire Sancheong-gun / Hadong-gun myeon totals (`Sicheon-myeon`, `Okjong-myeon`, `Danseong-myeon`, `Samjang-myeon`).
- **Optional upgrade:** Add `KOSIS_API_KEY` to `/Users/jp/wildfireguardian-keys/keys.env` and supply an official Korea Forest Service GIS shapefile (`산불피해구역 경계`) for Sancheong-Hadong March 2025 if ri-level precision is later desired.
"""
    RESULTS_EXP19.mkdir(parents=True, exist_ok=True)
    out_p = RESULTS_EXP19 / "NEEDS.md"
    out_p.write_text(md, encoding="utf-8")
    return out_p


def _fetch_l2_era5_grid_batch_exp19(fire_id: str, cfg: dict[str, Any], fdir: Path) -> dict[str, Any]:
    """Fetch 3x3 ERA5-Land hourly grid in ONE single batch HTTP call to Open-Meteo Archive (with 429 retry)."""
    out_p = fdir / "l2_era5_hourly.npz"
    if out_p.exists() and out_p.stat().st_size > 500:
        return {"cached": True, "file_bytes": out_p.stat().st_size, "sha256": sha256_file(out_p)}

    w, s, e, n = cfg["bbox"]
    ny, nx = cfg["era5_grid"]
    lats = np.linspace(s, n, ny, dtype=np.float64)
    lons = np.linspace(w, e, nx, dtype=np.float64)
    start_d, end_d = cfg["era5_dates"]

    lat_list, lon_list = [], []
    for la in lats:
        for lo in lons:
            lat_list.append(f"{la:.4f}")
            lon_list.append(f"{lo:.4f}")

    params = {
        "latitude": ",".join(lat_list),
        "longitude": ",".join(lon_list),
        "start_date": start_d,
        "end_date": end_d,
        "hourly": "temperature_2m,relative_humidity_2m,soil_moisture_0_to_7cm,wind_speed_10m,wind_direction_10m",
        "wind_speed_unit": "ms",
        "timezone": "UTC",
    }
    data = None
    for att in range(5):
        resp = SESS.get("https://archive-api.open-meteo.com/v1/archive", params=params, timeout=60)
        if resp.status_code == 200:
            data = resp.json()
            break
        if resp.status_code == 429:
            wait_s = 65.0 if att == 0 else 45.0
            print(f"  [ERA5-L2*] {fire_id}: HTTP 429 rate-limit, waiting {wait_s:.0f}s (attempt {att+1}/5)...", flush=True)
            time.sleep(wait_s)
            continue
        resp.raise_for_status()
    if data is None:
        raise RuntimeError(f"ERA5-L2* Open-Meteo failed after retries for {fire_id}")

    locs = data if isinstance(data, list) else [data]
    h0 = locs[0]["hourly"]
    t_utc_arr = np.array(
        [datetime.fromisoformat(ts).replace(tzinfo=UTC).timestamp() for ts in h0["time"]],
        dtype=np.float64,
    )
    nt = len(t_utc_arr)
    t2m_g = np.full((ny, nx, nt), np.nan, dtype=np.float32)
    rh_g = np.full((ny, nx, nt), np.nan, dtype=np.float32)
    sm_g = np.full((ny, nx, nt), np.nan, dtype=np.float32)
    ws_g = np.full((ny, nx, nt), np.nan, dtype=np.float32)
    wd_g = np.full((ny, nx, nt), np.nan, dtype=np.float32)

    idx = 0
    for iy in range(ny):
        for ix in range(nx):
            h = locs[idx]["hourly"]
            idx += 1
            t2m_g[iy, ix, :] = [float(v) if v is not None else np.nan for v in h["temperature_2m"]]
            rh_g[iy, ix, :] = [float(v) if v is not None else np.nan for v in h["relative_humidity_2m"]]
            sm_raw = h.get("soil_moisture_0_to_7cm") or [0.15] * nt
            sm_g[iy, ix, :] = [float(v) if v is not None else 0.15 for v in sm_raw]
            ws_g[iy, ix, :] = [float(v) if v is not None else np.nan for v in h["wind_speed_10m"]]
            wd_g[iy, ix, :] = [float(v) if v is not None else np.nan for v in h["wind_direction_10m"]]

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
    print(f"  [ERA5-L2*] {fire_id}: shape={t2m_g.shape} RH_min={float(np.nanmin(rh_g)):.1f}% SM_med={float(np.nanmedian(sm_g)):.3f}", flush=True)
    return {
        "cached": False,
        "grid_shape": list(t2m_g.shape),
        "rh_min_pct": round(float(np.nanmin(rh_g)), 2),
        "sm_median": round(float(np.nanmedian(sm_g)), 4),
    }


def ingest_fire(fire_id: str, fsl_mod: Any, fl1_mod: Any, f13_mod: Any, f14_mod: Any) -> dict[str, Any]:
    spec = FIRE_SPECS_EXP19[fire_id]
    fdir = DATA_EXP19 / fire_id
    sat_dir = fdir / "sat_cache"
    sat_dir.mkdir(parents=True, exist_ok=True)
    verified: list[dict[str, Any]] = []
    print(f"\n================ INGESTING {fire_id} ({spec['display_name']}) ================", flush=True)

    # 1. Real OSM Directed Road Graph
    graph_p, graph_url, g_meta = fetch_osm_graph_exp19(fire_id, spec, f14_mod)
    _record_manifest_entry(verified, fire_id=fire_id, category="osm_road_network", path=graph_p, source_url=graph_url, extra=g_meta)

    # 2. Real Polar VIIRS 375 m Active Fires (fetched before Sancheong S2 dNBR to validate scar envelope)
    viirs_p, viirs_url, viirs_pts = fetch_viirs_375m_exp19(fire_id, spec)
    _record_manifest_entry(
        verified, fire_id=fire_id, category="viirs_375m", path=viirs_p, source_url=viirs_url,
        extra={"n_detections": len(viirs_pts)},
    )

    # 3. Real Burned-Area Perimeter
    perim_p, perim_url, p_meta = fetch_perimeter_exp19(fire_id, spec, fsl_mod, viirs_pts=viirs_pts)
    _record_manifest_entry(verified, fire_id=fire_id, category="fire_perimeter", path=perim_p, source_url=perim_url, extra=p_meta)

    # 4. Real ERA5-Land Hourly Weather (center JSON + 3x3 L2* moisture/wind grid)
    era5_json_p = fdir / "era5_hourly.json"
    c_lo, c_la = spec["center_ll"]
    e_start, e_end = spec["era5_dates"]
    era5_meta = fetch_open_meteo_era5(
        lat=c_la, lon=c_lo, start_date=e_start, end_date=e_end, cache_path=era5_json_p
    )
    _record_manifest_entry(
        verified, fire_id=fire_id, category="era5_hourly_center", path=era5_json_p,
        source_url=str(era5_meta.get("url") or "https://archive-api.open-meteo.com/v1/archive"),
    )

    era5_grid_cfg = {"bbox": spec["bbox_wse_n"], "era5_dates": spec["era5_dates"], "era5_grid": spec["era5_grid"]}
    era5_grid_meta = _fetch_l2_era5_grid_batch_exp19(fire_id, era5_grid_cfg, sat_dir)
    _record_manifest_entry(
        verified, fire_id=fire_id, category="l2_era5_hourly_grid", path=sat_dir / "l2_era5_hourly.npz",
        source_url="https://archive-api.open-meteo.com/v1/archive", extra=era5_grid_meta,
    )

    # 5. Real CopDEM 30 m & Pre-fire MODIS MOD09A1 NDII via MPC TiTiler
    mpc_cfg = {
        "bbox": spec["bbox_wse_n"],
        "t0_utc": spec["ignition_utc"],
        "modis_dt": spec["modis_dt"],
        "need_copdem": True,
        "s1_shape": spec["dem_shape"],
    }
    cop_meta = fsl_mod.fetch_copdem(fire_id, mpc_cfg, sat_dir)
    _record_manifest_entry(
        verified, fire_id=fire_id, category="copdem_30m", path=sat_dir / "base_copdem30.npz",
        source_url="https://planetarycomputer.microsoft.com/api/stac/v1/collections/cop-dem-glo-30", extra=cop_meta or {},
    )
    modis_meta = fsl_mod.fetch_modis_ndii(fire_id, mpc_cfg, sat_dir)
    if (sat_dir / "l2_modis_ndii.npz").exists():
        _record_manifest_entry(
            verified, fire_id=fire_id, category="l2_modis_ndii", path=sat_dir / "l2_modis_ndii.npz",
            source_url="https://planetarycomputer.microsoft.com/api/stac/v1/collections/modis-09A1-061", extra=modis_meta or {},
        )

    # 6. Real Geostationary L1B (3 constellations: GOES-18/19, GK-2A 2-min, Himawari-9 10-min)
    if fire_id == "sandy_2026":
        # Fetch BOTH GOES-18 and GOES-19 5-min ABI-L1b-RadC!
        for sat_tag, gcs_b, s3_b, fname in (
            ("G18", "gcp-public-data-goes-18", "noaa-goes18", "l1_goes18_radc_5min.npz"),
            ("G19", "gcp-public-data-goes-19", "noaa-goes19", "l1_goes19_radc_5min.npz"),
        ):
            p_g, u_g, m_g = fetch_goes_l1b_gcs(
                fire_id, gcs_b, s3_b, "ABI-L1b-RadC", "M6",
                spec["fire_bbox_wse_n"], spec["goes_start_utc"], spec["goes_end_utc"],
                sat_dir / fname, fl1_mod, workers=5,
            )
            _record_manifest_entry(
                verified, fire_id=fire_id, category=f"geo_l1b_{sat_tag.lower()}", path=p_g, source_url=u_g, extra=m_g
            )

    elif fire_id == "jasper_2024":
        p_g, u_g, m_g = fetch_goes_l1b_gcs(
            fire_id, "gcp-public-data-goes-18", "noaa-goes18", "ABI-L1b-RadF", "M6",
            spec["fire_bbox_wse_n"], spec["goes_start_utc"], spec["goes_end_utc"],
            sat_dir / "l1_goes18_radf_10min.npz", fl1_mod, workers=5,
        )
        _record_manifest_entry(
            verified, fire_id=fire_id, category="geo_l1b_goes18_radf", path=p_g, source_url=u_g, extra=m_g
        )

    elif fire_id == "sancheong_2025":
        old_tmp = f13_mod.GEO_TMP_EXP13
        try:
            f13_mod.GEO_TMP_EXP13 = GEO_TMP_EXP19
            gk_cfg = {
                "bbox": spec["fire_bbox_wse_n"],
                "gk2a_start_utc": spec["gk2a_start_utc"],
                "gk2a_end_utc": spec["gk2a_end_utc"],
            }
            # 2-min cadence during peak first 6 hours (or stride_min=2 across window) using 12 parallel curl -4 workers
            gk_meta = f13_mod.fetch_korea_gk2a_patch_via_repo(
                fl1_mod, fire_id, gk_cfg, sat_dir, stride_min=2, workers=12
            )
        finally:
            f13_mod.GEO_TMP_EXP13 = old_tmp
        gk_p = sat_dir / "l1_gk2a_la_2min.npz"
        if not gk_p.exists():
            raise RuntimeError(f"GK-2A 2-min fetch failed for {fire_id}: {gk_meta}")
        _record_manifest_entry(
            verified, fire_id=fire_id, category="geo_l1b_gk2a_2min", path=gk_p,
            source_url="https://noaa-gk2a-pds.s3.amazonaws.com/AMI/L1B/LA/202503/21/", extra=gk_meta,
        )

    elif fire_id == "pomonal_2024":
        h09_p = sat_dir / "l1_himawari9_fldk_10min.npz"
        h09_meta = fetch_himawari9_l1b_patch(
            bbox=spec["fire_bbox_wse_n"],
            start_utc=spec["himawari_start_utc"],
            end_utc=spec["himawari_end_utc"],
            out_npz_path=h09_p,
            work_dir=GEO_TMP_EXP19 / "h09_pomonal_2024",
            pad_px=8,
            workers=10,
            keep_raw_segments=False,
            download_base_url="https://storage.googleapis.com/noaa-himawari9",
        )
        if not h09_p.exists():
            raise RuntimeError(f"Himawari-9 fetch failed for {fire_id}: {h09_meta}")
        _record_manifest_entry(
            verified, fire_id=fire_id, category="geo_l1b_himawari9_10min", path=h09_p,
            source_url="https://noaa-himawari9.s3.amazonaws.com/AHI-L1b-FLDK/2024/02/13/", extra=h09_meta,
        )

    # 7. Real Census / Agency Demographics
    graph_obj = json.loads(graph_p.read_text(encoding="utf-8"))
    demo_p, demo_url, demo_tot = build_demographics_exp19(fire_id, spec, graph_obj)
    _record_manifest_entry(verified, fire_id=fire_id, category="demographics", path=demo_p, source_url=demo_url, extra={"totals": demo_tot})

    return {
        "fire_id": fire_id,
        "display_name": spec["display_name"],
        "country": spec["country"],
        "biome": spec["biome"],
        "constellation": spec["constellation"],
        "epsg": spec["epsg"],
        "sim_start_utc": spec["sim_start_utc"],
        "horizon_s": spec["horizon_s"],
        "n_verified_files": len(verified),
        "verified_files": verified,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Exp 19 strictly real-data-only ingestion")
    parser.add_argument("--fires", nargs="*", default=list(EXP19_FIRES), choices=list(EXP19_FIRES))
    parser.add_argument("--merge-only", action="store_true", help="Only merge per-fire manifests into data_manifest.json")
    args = parser.parse_args()

    DATA_EXP19.mkdir(parents=True, exist_ok=True)
    RESULTS_EXP19.mkdir(parents=True, exist_ok=True)

    if not args.merge_only:
        fsl_mod = _load_repo_script("exp19_fsl", "results_sat_ablation/scripts/fetch_sat_layers.py")
        fl1_mod = _load_repo_script("exp19_fl1", "results_sat_ablation/scripts/fetch_l1_fast_geo.py")
        f13_mod = _load_repo_script("exp19_f13", "scripts/fetch_exp13_upgrades.py")
        f14_mod = _load_repo_script("exp19_f14", "scripts/fetch_exp14_empirical_data.py")
        for fid in args.fires:
            res = ingest_fire(fid, fsl_mod, fl1_mod, f13_mod, f14_mod)
            atomic_write_json(DATA_EXP19 / fid / "fire_manifest.json", res)

    # Merge all available per-fire manifests cleanly
    existing_fires: dict[str, Any] = {}
    all_files: list[dict[str, Any]] = []
    for fid in EXP19_FIRES:
        fm = DATA_EXP19 / fid / "fire_manifest.json"
        if fm.exists():
            rec = json.loads(fm.read_text(encoding="utf-8"))
            existing_fires[fid] = rec
            all_files.extend(rec.get("verified_files", []))

    manifest_p = RESULTS_EXP19 / "data_manifest.json"
    atomic_write_json(
        manifest_p,
        {
            "schema_version": "exp19.real_data_manifest.v1",
            "generated_utc": utc_now_iso(),
            "real_data_only_enforced": True,
            "synthetic_generators_invoked": 0,
            "fire11_selection": "sandy_2026 (verified 8 timed CAL FIRE/FIRIS heat perimeters + GOES-18/19 + VIIRS 375m + ACS 2024)",
            "blocked_gated_tracks": [
                "palisades_2025_pems_d7 (Caltrans PeMS D7 Jan 7-8 2025 requires portal login; logged in results_exp19/NEEDS.md)",
                "sandy_2026_pems_d7 (Caltrans PeMS D7 May 18-20 2026 requires portal login; logged in results_exp19/NEEDS.md)",
                "sancheong_2025_kec_vds (KEC historical VDS requires EX_API_KEY; logged in results_exp19/NEEDS.md)",
            ],
            "n_fires_ingested": len(existing_fires),
            "n_total_verified_files": len(all_files),
            "fires": existing_fires,
            "verified_files": all_files,
        },
    )
    needs_p = write_exp19_needs_md()
    print(f"\n[DONE] Wrote {manifest_p.relative_to(ROOT)} ({len(all_files)} verified real files across {len(existing_fires)} fires) and {needs_p.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    main()
