#!/usr/bin/env python3
"""Fetch and hash all real public and cached data inputs for the Prospective 2027 Suite.

Enforces Gate G0 (Real-Data-Only Mandate):
  - Open-Meteo ERA5 Historical Archive (2016-01-01 .. 2026-12-20, keyless, m/s units)
  - US Drought Monitor weekly county severity (2025-01-01 .. 2026-12-25, keyless)
  - CAL FIRE FRAP Historic Fire Perimeters & NIFC WFIGS / Operational Data Archives
    2018-2025 ArcGIS REST (50 km circle perimeter recurrence, US)
  - Real NASA FIRMS VIIRS SNPP + JPSS1 2019-2025 Republic of Korea CSVs (read-only cache)
  - AWS / MPC Copernicus DEM GLO-30 COG crops for basins + local verified DEMs
  - Real OpenStreetMap road networks & way names via `maps.mail.ru` Overpass API
  - Strictly NEVER opens or touches the sealed 2026 confirmatory evaluation archive
  - Every external HTTP call enforces timeout <= 30 s and records URL, UTC timestamp,
    byte size, `is_real_data`, and SHA-256 in `results_prospective_2027/data_manifest.json`.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json
from src.prospective_2027 import BASIN_SPECS, BasinSpec, sha256_file

DATA_DIR = ROOT / "data_prospective_2027"
RESULTS_DIR = ROOT / "results_prospective_2027"
UTC = timezone.utc

USER_AGENT = "WildfireGuardian-Prospective2027/1.0 (ISEF-EAEV-research)"

NIFC_REST_BASE = "https://services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services"
NIFC_WFIGS_URL = f"{NIFC_REST_BASE}/WFIGS_Interagency_Perimeters/FeatureServer/0"
CALFIRE_FRAP_URL = (
    "https://services1.arcgis.com/jUJYIo9tSA7EHvfZ/arcgis/rest/services/"
    "California_Historic_Fire_Perimeters/FeatureServer/0"
)
NIFC_SERVICES: dict[int, tuple[str, int]] = {
    2018: ("National_Incident_Feature_Service_2018", 2),
    2019: ("2019_NIFS_OpenData", 2),
    2022: ("Operational_Data_Archive_2022", 7),
    2023: ("Operational_Data_Archive_2023", 7),
    2024: ("Operational_Data_Archive_2024", 6),
    2025: ("Operational_Data_Archive_2025", 6),
}

NASA_FIRMS_COUNTRY_URL = "https://firms.modaps.eosdis.nasa.gov/country/download/"
OSM_MIRYANG_EXPORT_URL = "https://www.openstreetmap.org/export#map=13/35.5300/128.7500"

KR_VIIRS_DIR: Path | None = (
    Path(os.environ["WFG_KR_VIIRS_DIR"]) if os.environ.get("WFG_KR_VIIRS_DIR") else None
)
MIRYANG_GRAPH_SRC = Path(
    os.environ.get("WFG_MIRYANG_GRAPH", str(DATA_DIR / "osm" / "kr_gn_miryang_graph.json"))
)
MIRYANG_PLACES_SRC = Path(
    os.environ.get("WFG_MIRYANG_PLACES", str(DATA_DIR / "osm" / "kr_gn_miryang_places.geojson"))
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
    "residential": "residential",
    "unclassified": "unclassified",
    "living_street": "residential",
}

SPEED_KMH: dict[str, float] = {
    "motorway": 90.0,
    "motorway_link": 55.0,
    "trunk": 75.0,
    "trunk_link": 45.0,
    "primary": 60.0,
    "primary_link": 40.0,
    "secondary": 50.0,
    "secondary_link": 35.0,
    "tertiary": 45.0,
    "tertiary_link": 30.0,
    "residential": 30.0,
    "unclassified": 35.0,
    "living_street": 20.0,
}


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_get_json(url: str, *, timeout_s: float = 28.0, data: bytes | None = None) -> tuple[int, Any, bytes]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    }
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return int(resp.status), json.loads(raw.decode("utf-8")), raw


def fetch_era5_11yr_batch(specs: list[BasinSpec]) -> dict[str, dict[str, Any]]:
    """Fetch 2016-01-01 .. 2026-12-20 daily ERA5 archive cleanly using cached files + respectful single/small-batch Open-Meteo calls."""
    out_dir = DATA_DIR / "era5"
    out_dir.mkdir(parents=True, exist_ok=True)
    daily_vars = ",".join([
        "temperature_2m_max",
        "precipitation_sum",
        "wind_speed_10m_max",
        "wind_gusts_10m_max",
        "wind_direction_10m_dominant",
        "relative_humidity_2m_min",
        "vapour_pressure_deficit_max",
        "soil_moisture_0_to_7cm_mean",
        "soil_moisture_7_to_28cm_mean",
    ])
    results: dict[str, dict[str, Any]] = {}
    missing: list[BasinSpec] = []

    for spec in specs:
        out_p = out_dir / f"{spec.basin_id}_era5_2016_2026.json"
        single_url = (
            "https://archive-api.open-meteo.com/v1/archive?"
            + urllib.parse.urlencode({
                "latitude": f"{spec.centroid_lat:.4f}",
                "longitude": f"{spec.centroid_lon:.4f}",
                "start_date": "2016-01-01",
                "end_date": "2026-12-20",
                "daily": daily_vars,
                "wind_speed_unit": "ms",
                "timezone": "UTC",
            })
        )
        if out_p.exists() and out_p.stat().st_size > 10000:
            d = json.loads(out_p.read_text(encoding="utf-8"))
            results[spec.basin_id] = {
                "url": d.get("_source_url", single_url),
                "local_path": str(out_p.relative_to(ROOT)),
                "retrieved_utc": d.get("_retrieved_utc", utc_now_iso()),
                "bytes": int(out_p.stat().st_size),
                "sha256": sha256_file(out_p),
                "is_real_data": True,
                "n_days": len(d.get("daily", {}).get("time", [])),
                "cached": True,
            }
            print(f"  [ERA5] {spec.basin_id:24s} days={results[spec.basin_id]['n_days']} cached=True", flush=True)
        else:
            missing.append(spec)

    if not missing:
        return results

    # Fetch missing basins 1-by-1 in two fast half-ranges (2016-2021 + 2022-2026) so every HTTP call finishes well under 30 s
    half_ranges = [("2016-01-01", "2021-12-31"), ("2022-01-01", "2026-12-20")]
    for spec in missing:
        merged_daily: dict[str, list[Any]] = {}
        daily_units: dict[str, Any] = {}
        meta_base: dict[str, Any] = {}
        used_urls: list[str] = []
        for s_date, e_date in half_ranges:
            params = urllib.parse.urlencode({
                "latitude": f"{spec.centroid_lat:.4f}",
                "longitude": f"{spec.centroid_lon:.4f}",
                "start_date": s_date,
                "end_date": e_date,
                "daily": daily_vars,
                "wind_speed_unit": "ms",
                "timezone": "UTC",
            })
            url = f"https://archive-api.open-meteo.com/v1/archive?{params}"
            used_urls.append(url)
            part_obj: dict[str, Any] | None = None
            last_err = ""
            for attempt in range(5):
                try:
                    code, raw_obj, _ = http_get_json(url, timeout_s=28.0)
                    if code == 200 and isinstance(raw_obj, dict) and "daily" in raw_obj:
                        part_obj = raw_obj
                        break
                    last_err = f"HTTP {code} unexpected shape"
                except urllib.error.HTTPError as he:
                    last_err = f"HTTP {he.code}: {he.reason}"
                    if he.code == 429:
                        wait_s = 15.0 * (attempt + 1)
                        print(f"  [ERA5] Rate-limited (429) on {spec.basin_id}, sleeping {wait_s:.0f}s...", flush=True)
                        time.sleep(wait_s)
                        continue
                except Exception as exc:
                    last_err = str(exc)
                time.sleep(3.0 * (attempt + 1))
            if part_obj is None:
                raise RuntimeError(f"ERA5 half-range fetch failed for {spec.basin_id} ({s_date}..{e_date}): {last_err}")
            if not meta_base:
                meta_base = {k: v for k, v in part_obj.items() if k != "daily"}
                daily_units = dict(part_obj.get("daily_units", {}))
            for k, arr in part_obj["daily"].items():
                merged_daily.setdefault(k, []).extend(arr)
            time.sleep(1.5)

        now_iso = utc_now_iso()
        out_p = out_dir / f"{spec.basin_id}_era5_2016_2026.json"
        item = dict(meta_base)
        item["daily_units"] = daily_units
        item["daily"] = merged_daily
        item["_source_url"] = " ; ".join(used_urls)
        item["_retrieved_utc"] = now_iso
        atomic_write_json(out_p, item, indent=None)
        results[spec.basin_id] = {
            "url": item["_source_url"],
            "local_path": str(out_p.relative_to(ROOT)),
            "retrieved_utc": now_iso,
            "bytes": int(out_p.stat().st_size),
            "sha256": sha256_file(out_p),
            "is_real_data": True,
            "n_days": len(merged_daily.get("time", [])),
            "cached": False,
        }
        print(f"  [ERA5] {spec.basin_id:24s} days={results[spec.basin_id]['n_days']} cached=False", flush=True)
        time.sleep(2.0)
    return results


def fetch_usdm_county(fips: str) -> dict[str, Any]:
    """Fetch 2025-2026 weekly county drought severity from US Drought Monitor API."""
    out_p = DATA_DIR / "usdm" / f"usdm_county_{fips}_2025_2026.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    url = (
        "https://usdmdataservices.unl.edu/api/CountyStatistics/"
        f"GetDroughtSeverityStatisticsByAreaPercent?aoi={fips}&startdate=1/1/2025&enddate=12/25/2026&statisticsType=1"
    )
    if out_p.exists() and out_p.stat().st_size > 200:
        d = json.loads(out_p.read_text(encoding="utf-8"))
        return {
            "url": url,
            "local_path": str(out_p.relative_to(ROOT)),
            "retrieved_utc": d.get("_retrieved_utc", utc_now_iso()),
            "bytes": int(out_p.stat().st_size),
            "sha256": sha256_file(out_p),
            "is_real_data": True,
            "n_weeks": len(d.get("rows", [])),
            "cached": True,
        }
    try:
        code, rows, _ = http_get_json(url, timeout_s=20.0)
        if code == 200 and isinstance(rows, list):
            payload = {
                "fips": fips,
                "_source_url": url,
                "_retrieved_utc": utc_now_iso(),
                "rows": rows,
            }
            atomic_write_json(out_p, payload, indent=2)
            return {
                "url": url,
                "local_path": str(out_p.relative_to(ROOT)),
                "retrieved_utc": payload["_retrieved_utc"],
                "bytes": int(out_p.stat().st_size),
                "sha256": sha256_file(out_p),
                "is_real_data": True,
                "n_weeks": len(rows),
                "cached": False,
            }
        raise RuntimeError(f"HTTP {code}")
    except Exception as exc:
        return {"url": url, "error": str(exc)[:200], "is_real_data": False}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def _point_in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    """Ray-casting point-in-polygon check for an ArcGIS lon/lat ring."""
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = float(ring[i][0]), float(ring[i][1])
        xj, yj = float(ring[j][0]), float(ring[j][1])
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / ((yj - yi) + 1e-15) + xi):
            inside = not inside
        j = i
    return inside


def _feature_min_distance_km(lat: float, lon: float, geom: dict[str, Any] | None) -> float | None:
    """Compute exact minimum Haversine distance (km) from `(lat, lon)` to an ArcGIS polygon."""
    if not isinstance(geom, dict):
        return None
    rings = geom.get("rings")
    if not rings:
        return None
    best = float("inf")
    for ring in rings:
        if not ring:
            continue
        if _point_in_ring(lon, lat, ring):
            return 0.0
        for pt in ring:
            if len(pt) >= 2:
                d = _haversine_km(lat, lon, float(pt[1]), float(pt[0]))
                if d < best:
                    best = d
    return best if math.isfinite(best) else None


def _norm_irwin_id(raw: Any) -> str | None:
    if not raw:
        return None
    s = str(raw).strip().strip("{}").lower()
    if not s or s in ("none", "null", "00000000-0000-0000-0000-000000000000"):
        return None
    return s


def _norm_incident_name(raw: Any) -> str:
    s = str(raw or "").strip().upper()
    s = re.sub(r"[\u200e\u200f\u202a-\u202e]+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _is_gis_draft_incident(name: str) -> bool:
    """Reject 2018 NIFC GIS analyst draft uploads containing '@' timestamps."""
    return "@" in name


def _merge_dedup_incidents(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate fire perimeter records by BOTH IRWINID and `(year, normalized_name)`.

    Two records sharing EITHER a valid `irwin_id` OR `(year, norm_name)` represent the
    same incident and are merged, retaining the maximum `gis_acres`, minimum `distance_km`,
    and canonical display name (preferring the largest-acreage entry).
    """
    n = len(records)
    parent = list(range(n))

    def _find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def _union(i: int, j: int) -> None:
        ri, rj = _find(i), _find(j)
        if ri != rj:
            parent[rj] = ri

    by_irwin: dict[str, int] = {}
    by_yr_name: dict[tuple[int, str], int] = {}
    for idx, rec in enumerate(records):
        irw = rec.get("irwin_id")
        if irw:
            if irw in by_irwin:
                _union(idx, by_irwin[irw])
            else:
                by_irwin[irw] = idx
        yn_key = (int(rec["year"]), str(rec["name"]))
        if yn_key in by_yr_name:
            _union(idx, by_yr_name[yn_key])
        else:
            by_yr_name[yn_key] = idx

    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for idx, rec in enumerate(records):
        groups[_find(idx)].append(rec)

    merged: list[dict[str, Any]] = []
    for grp in groups.values():
        best = max(grp, key=lambda r: (float(r["gis_acres"]), -(r["distance_km"] if r["distance_km"] is not None else 999.0)))
        dists = [float(r["distance_km"]) for r in grp if r.get("distance_km") is not None]
        min_d = round(min(dists), 2) if dists else None
        irw = next((r["irwin_id"] for r in grp if r.get("irwin_id")), None)
        merged.append({
            "year": int(best["year"]),
            "name": str(best["name"]),
            "irwin_id": irw,
            "gis_acres": round(float(best["gis_acres"]), 1),
            "area_ha": round(float(best["gis_acres"]) * 0.404686, 1),
            "distance_km": min_d,
        })
    merged.sort(key=lambda r: (-r["gis_acres"], -r["year"], r["name"]))
    return merged


def fetch_nifc_us_history(
    spec: BasinSpec,
    radius_km: float = 50.0,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Query real 2018-2025 wildfire perimeters strictly within a 50 km circle of a US basin.

    Uses CAL FIRE FRAP `California_Historic_Fire_Perimeters` (complete 2018-2025) for
    California basins and NIFC Operational Data Archives (2018-2019, 2022-2025) merged
    with NIFC `WFIGS_Interagency_Perimeters` (2020-2025, `WF` wildfires) for Hawaii.
    Applies exact 50 km geodesic circle intersection (`esriGeometryPoint` + distance),
    verifies polygon minimum distance <= `radius_km`, rejects GIS analyst `@` drafts,
    and deduplicates strictly by IRWINID and `(year, incident_name)`.
    """
    out_p = DATA_DIR / "history" / f"{spec.basin_id}_nifc_history.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    is_ca = spec.basin_id.startswith("us_ca_")
    primary_url = CALFIRE_FRAP_URL if is_ca else NIFC_WFIGS_URL

    if not force_refresh and out_p.exists() and out_p.stat().st_size > 200:
        d = json.loads(out_p.read_text(encoding="utf-8"))
        if d.get("schema_version") == 2:
            return {
                "url": str(d.get("primary_url", primary_url)),
                "local_path": str(out_p.relative_to(ROOT)),
                "retrieved_utc": d.get("_retrieved_utc", utc_now_iso()),
                "bytes": int(out_p.stat().st_size),
                "sha256": sha256_file(out_p),
                "is_real_data": True,
                "n_incidents": d.get("n_unique_incidents", 0),
                "years_covered": d.get("years_covered", "2018-2025"),
                "cached": True,
            }

    pt_geom = json.dumps({
        "x": float(spec.centroid_lon),
        "y": float(spec.centroid_lat),
        "spatialReference": {"wkid": 4326},
    })
    dist_m = int(round(radius_km * 1000.0))

    raw_records: list[dict[str, Any]] = []
    queried_urls: list[str] = []
    errors: list[str] = []

    if is_ca:
        queried_urls.append(CALFIRE_FRAP_URL)
        params = urllib.parse.urlencode({
            "where": "YEAR_ >= 2018 AND YEAR_ <= 2025 AND GIS_ACRES >= 10",
            "geometry": pt_geom,
            "geometryType": "esriGeometryPoint",
            "inSR": "4326",
            "distance": str(dist_m),
            "units": "esriSRUnit_Meter",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "YEAR_,FIRE_NAME,GIS_ACRES,IRWINID,INC_NUM",
            "returnGeometry": "true",
            "outSR": "4326",
            "maxAllowableOffset": "0.005",
            "resultRecordCount": "2000",
            "f": "json",
        })
        code, d, _ = http_get_json(f"{CALFIRE_FRAP_URL}/query?{params}", timeout_s=28.0)
        if code != 200 or "error" in d:
            raise RuntimeError(f"CAL FIRE FRAP query failed for {spec.basin_id}: {d.get('error', code)}")
        for ft in d.get("features", []):
            att = ft.get("attributes") or {}
            yr_raw = att.get("YEAR_")
            if yr_raw is None:
                continue
            yr = int(yr_raw)
            if not (2018 <= yr <= 2025):
                continue
            nm = _norm_incident_name(att.get("FIRE_NAME"))
            if not nm or nm == "UNKNOWN" or _is_gis_draft_incident(nm):
                continue
            acres = float(att.get("GIS_ACRES") or 0.0)
            if not math.isfinite(acres) or acres < 10.0:
                continue
            dkm = _feature_min_distance_km(spec.centroid_lat, spec.centroid_lon, ft.get("geometry"))
            if dkm is not None and dkm > radius_km + 0.75:
                continue
            raw_records.append({
                "year": yr,
                "name": nm,
                "irwin_id": _norm_irwin_id(att.get("IRWINID")),
                "gis_acres": acres,
                "distance_km": dkm,
            })
        source_label = "CAL FIRE FRAP California_Historic_Fire_Perimeters (2018-2025) ArcGIS REST"
        years_covered = "2018-2025 (CAL FIRE FRAP)"
    else:
        # Hawaii / non-CA US basins: merge NIFC Operational Archives (2018-2019, 2022-2025) + WFIGS (2020-2025)
        for yr, (svc, layer) in sorted(NIFC_SERVICES.items()):
            svc_url = f"{NIFC_REST_BASE}/{svc}/FeatureServer/{layer}"
            queried_urls.append(svc_url)
            params = urllib.parse.urlencode({
                "where": "FeatureCategory='Wildfire Daily Fire Perimeter'",
                "geometry": pt_geom,
                "geometryType": "esriGeometryPoint",
                "inSR": "4326",
                "distance": str(dist_m),
                "units": "esriSRUnit_Meter",
                "spatialRel": "esriSpatialRelIntersects",
                "outFields": "IncidentName,GISAcres,IRWINID",
                "returnGeometry": "true",
                "outSR": "4326",
                "maxAllowableOffset": "0.005",
                "resultRecordCount": "1000",
                "f": "json",
            })
            try:
                code, d, _ = http_get_json(f"{svc_url}/query?{params}", timeout_s=24.0)
                if code != 200 or "error" in d:
                    errors.append(f"NIFC {yr}: {d.get('error', code)}")
                    continue
                for ft in d.get("features", []):
                    att = ft.get("attributes") or {}
                    nm = _norm_incident_name(att.get("IncidentName") or att.get("INCIDENT") or att.get("FIRE_NAME"))
                    if not nm or nm == "UNKNOWN" or _is_gis_draft_incident(nm):
                        continue
                    acres = float(att.get("GISAcres") or att.get("ACRES") or 0.0)
                    if not math.isfinite(acres) or acres < 10.0:
                        continue
                    dkm = _feature_min_distance_km(spec.centroid_lat, spec.centroid_lon, ft.get("geometry"))
                    if dkm is not None and dkm > radius_km + 0.75:
                        continue
                    raw_records.append({
                        "year": yr,
                        "name": nm,
                        "irwin_id": _norm_irwin_id(att.get("IRWINID")),
                        "gis_acres": acres,
                        "distance_km": dkm,
                    })
            except Exception as exc:
                errors.append(f"NIFC {yr}: {str(exc)[:120]}")

        queried_urls.append(NIFC_WFIGS_URL)
        params_w = urllib.parse.urlencode({
            "where": "attr_IncidentTypeCategory='WF'",
            "geometry": pt_geom,
            "geometryType": "esriGeometryPoint",
            "inSR": "4326",
            "distance": str(dist_m),
            "units": "esriSRUnit_Meter",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "poly_IncidentName,poly_GISAcres,poly_IRWINID,attr_FireDiscoveryDateTime",
            "returnGeometry": "true",
            "outSR": "4326",
            "maxAllowableOffset": "0.005",
            "resultRecordCount": "1000",
            "f": "json",
        })
        try:
            code, dw, _ = http_get_json(f"{NIFC_WFIGS_URL}/query?{params_w}", timeout_s=24.0)
            if code == 200 and "error" not in dw:
                for ft in dw.get("features", []):
                    att = ft.get("attributes") or {}
                    dt_ms = att.get("attr_FireDiscoveryDateTime")
                    if dt_ms is None:
                        continue
                    yr = datetime.fromtimestamp(float(dt_ms) / 1000.0, tz=UTC).year
                    if not (2018 <= yr <= 2025):
                        continue
                    nm = _norm_incident_name(att.get("poly_IncidentName"))
                    if not nm or nm == "UNKNOWN" or _is_gis_draft_incident(nm):
                        continue
                    acres = float(att.get("poly_GISAcres") or 0.0)
                    if not math.isfinite(acres) or acres < 10.0:
                        continue
                    dkm = _feature_min_distance_km(spec.centroid_lat, spec.centroid_lon, ft.get("geometry"))
                    if dkm is not None and dkm > radius_km + 0.75:
                        continue
                    raw_records.append({
                        "year": yr,
                        "name": nm,
                        "irwin_id": _norm_irwin_id(att.get("poly_IRWINID")),
                        "gis_acres": acres,
                        "distance_km": dkm,
                    })
        except Exception as exc:
            errors.append(f"WFIGS: {str(exc)[:120]}")

        source_label = "NIFC Operational Data Archives & WFIGS Interagency Perimeters (2018-2025) ArcGIS REST"
        years_covered = "2018-2025 (NIFC Operational Archive + WFIGS)"

    sorted_inc = _merge_dedup_incidents(raw_records)
    total_ha = round(sum(r["area_ha"] for r in sorted_inc), 1)
    dists_valid = [float(r["distance_km"]) for r in sorted_inc if r.get("distance_km") is not None]
    nearest_km = round(min(dists_valid), 2) if dists_valid else 50.0
    years_present = sorted({int(r["year"]) for r in sorted_inc})

    payload = {
        "schema_version": 2,
        "basin_id": spec.basin_id,
        "source": source_label,
        "primary_url": primary_url,
        "years_covered": years_covered,
        "years_with_incidents": years_present,
        "queried_services": queried_urls,
        "radius_km": radius_km,
        "n_unique_incidents": len(sorted_inc),
        "cumulative_burned_area_ha": total_ha,
        "nearest_event_km": nearest_km,
        "top_incidents": sorted_inc[:15],
        "query_errors": errors,
        "_retrieved_utc": utc_now_iso(),
    }
    atomic_write_json(out_p, payload, indent=2)
    return {
        "url": primary_url,
        "local_path": str(out_p.relative_to(ROOT)),
        "retrieved_utc": payload["_retrieved_utc"],
        "bytes": int(out_p.stat().st_size),
        "sha256": sha256_file(out_p),
        "is_real_data": True,
        "n_incidents": len(sorted_inc),
        "years_covered": years_covered,
        "cached": False,
    }


def build_korea_viirs_history(kr_specs: list[BasinSpec], radius_km: float = 50.0) -> dict[str, dict[str, Any]]:
    """Aggregate real 2019-2025 Republic of Korea NASA FIRMS VIIRS SNPP + JPSS1 detections."""
    out_p = DATA_DIR / "history" / "kr_viirs_2019_2025_basin_summary.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    csv_files = sorted(KR_VIIRS_DIR.glob("viirs-*_20*_Republic_of_Korea.csv")) if (KR_VIIRS_DIR and KR_VIIRS_DIR.exists()) else []
    if not csv_files:
        if out_p.exists() and out_p.stat().st_size > 200:
            cached_doc = json.loads(out_p.read_text(encoding="utf-8"))
            if "source_dir" in cached_doc:
                cached_doc.pop("source_dir", None)
                cached_doc["source_archive_url"] = NASA_FIRMS_COUNTRY_URL
                atomic_write_json(out_p, cached_doc, indent=2)
            return {
                "kr_viirs_2019_2025": {
                    "url": NASA_FIRMS_COUNTRY_URL,
                    "local_path": str(out_p.relative_to(ROOT)),
                    "retrieved_utc": cached_doc.get("_retrieved_utc", utc_now_iso()),
                    "bytes": int(out_p.stat().st_size),
                    "sha256": sha256_file(out_p),
                    "is_real_data": True,
                    "n_csv_files": int(cached_doc.get("n_csv_files", 0)),
                }
            }
        raise FileNotFoundError(
            "Missing cached kr_viirs_2019_2025_basin_summary.json and WFG_KR_VIIRS_DIR not set"
        )

    per_basin_days: dict[str, dict[str, dict[str, Any]]] = {s.basin_id: {} for s in kr_specs}
    per_basin_nearest: dict[str, float] = {s.basin_id: 999.0 for s in kr_specs}
    per_basin_det_count: dict[str, int] = {s.basin_id: 0 for s in kr_specs}
    per_basin_frp: dict[str, float] = {s.basin_id: 0.0 for s in kr_specs}
    file_hashes: dict[str, str] = {}

    for cf in csv_files:
        file_hashes[cf.name] = sha256_file(cf)
        with cf.open(encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                # Filter strictly to vegetation / wildfire detections (type == '0' when present)
                t_val = str(row.get("type", "0")).strip()
                if t_val not in ("0", ""):
                    continue
                conf = str(row.get("confidence", "n")).strip().lower()
                if conf == "l":
                    continue
                try:
                    lat = float(row["latitude"])
                    lon = float(row["longitude"])
                    frp = float(row.get("frp") or 0.0)
                except (KeyError, ValueError):
                    continue
                acq_date = str(row.get("acq_date", "")).strip()
                for s in kr_specs:
                    if abs(lat - s.centroid_lat) > 0.55 or abs(lon - s.centroid_lon) > 0.65:
                        continue
                    dkm = _haversine_km(lat, lon, s.centroid_lat, s.centroid_lon)
                    if dkm <= radius_km:
                        per_basin_det_count[s.basin_id] += 1
                        per_basin_frp[s.basin_id] += max(0.0, frp)
                        if dkm < per_basin_nearest[s.basin_id]:
                            per_basin_nearest[s.basin_id] = dkm
                        # Group into distinct fire-episode date clusters (same YYYY-MM within 3-day bin)
                        if len(acq_date) == 10:
                            day_bin = f"{acq_date[:7]}-b{int(acq_date[8:10]) // 4}"
                            rec = per_basin_days[s.basin_id].get(day_bin)
                            if rec is None:
                                per_basin_days[s.basin_id][day_bin] = {
                                    "date_start": acq_date,
                                    "detections": 1,
                                    "sum_frp_mw": frp,
                                    "min_km": dkm,
                                }
                            else:
                                rec["detections"] += 1
                                rec["sum_frp_mw"] += frp
                                rec["min_km"] = min(rec["min_km"], dkm)

    summary_out: dict[str, Any] = {
        "source": "NASA FIRMS VIIRS S-NPP & NOAA-20 (JPSS1) 2019-2025 Republic of Korea (type=0, nominal/high conf)",
        "source_archive_url": NASA_FIRMS_COUNTRY_URL,
        "n_csv_files": len(csv_files),
        "csv_sha256": file_hashes,
        "radius_km": radius_km,
        "_retrieved_utc": utc_now_iso(),
        "basins": {},
    }
    for s in kr_specs:
        # Distinct fire clusters = episodes with >= 5 nominal/high VIIRS detections within 50 km
        clusters = [v for v in per_basin_days[s.basin_id].values() if v["detections"] >= 5]
        clusters.sort(key=lambda r: -r["sum_frp_mw"])
        nearest = round(per_basin_nearest[s.basin_id], 2) if per_basin_nearest[s.basin_id] < 900.0 else None
        summary_out["basins"][s.basin_id] = {
            "n_fire_clusters": len(clusters),
            "n_viirs_detections": per_basin_det_count[s.basin_id],
            "cumulative_frp_mw": round(per_basin_frp[s.basin_id], 1),
            "nearest_event_km": nearest,
            "top_episodes": [
                {
                    "date": c["date_start"],
                    "detections": c["detections"],
                    "sum_frp_mw": round(c["sum_frp_mw"], 1),
                    "min_km": round(c["min_km"], 2),
                }
                for c in clusters[:10]
            ],
        }

    atomic_write_json(out_p, summary_out, indent=2)
    return {
        "kr_viirs_2019_2025": {
            "url": NASA_FIRMS_COUNTRY_URL,
            "local_path": str(out_p.relative_to(ROOT)),
            "retrieved_utc": summary_out["_retrieved_utc"],
            "bytes": int(out_p.stat().st_size),
            "sha256": sha256_file(out_p),
            "is_real_data": True,
            "n_csv_files": len(csv_files),
        }
    }


def fetch_copdem30_aws_crop(spec: BasinSpec) -> dict[str, Any]:
    """Fetch a real 30 m Copernicus DEM GLO-30 crop via Microsoft Planetary Computer TiTiler."""
    import importlib.util

    out_p = DATA_DIR / "dem" / f"{spec.basin_id}_copdem30.npz"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    url = "https://planetarycomputer.microsoft.com/api/stac/v1/collections/cop-dem-glo-30"

    if out_p.exists() and out_p.stat().st_size > 2000:
        with np.load(out_p) as d:
            shp = list(d["z"].shape)
        return {
            "url": url,
            "local_path": str(out_p.relative_to(ROOT)),
            "retrieved_utc": utc_now_iso(),
            "bytes": int(out_p.stat().st_size),
            "sha256": sha256_file(out_p),
            "is_real_data": True,
            "shape": shp,
            "cached": True,
        }

    fsl_path = ROOT / "results_sat_ablation" / "scripts" / "fetch_sat_layers.py"
    sp_mod = importlib.util.spec_from_file_location("p27_fsl", fsl_path)
    assert sp_mod is not None and sp_mod.loader is not None
    fsl = importlib.util.module_from_spec(sp_mod)
    sp_mod.loader.exec_module(fsl)

    w, s, e, n = spec.bbox_wsen
    bbox = [float(w), float(s), float(e), float(n)]
    # Compute ~30 m native pixel grid dimensions (capped at 512x512 for crisp speed & accuracy)
    mid_lat = 0.5 * (s + n)
    gw = int(np.clip(round((e - w) * 111320.0 * math.cos(math.radians(mid_lat)) / 30.0), 120, 512))
    gh = int(np.clip(round((n - s) * 111320.0 / 30.0), 120, 512))

    feats = fsl.mpc_search("cop-dem-glo-30", bbox, None, limit=6)
    if not feats:
        raise RuntimeError(f"MPC cop-dem-glo-30 returned 0 items for {spec.basin_id}")
    dem_mos = np.full((gh, gw), np.nan, dtype=np.float32)
    item_ids: list[str] = []
    for f in feats:
        item_ids.append(str(f["id"]))
        (arr,), _ = fsl.read_mpc_crop(
            "cop-dem-glo-30", f["id"], ["data"], bbox, gh, gw, resampling="bilinear", return_mask=False
        )
        dem_mos = np.where(np.isfinite(dem_mos), dem_mos, arr)
    if not np.any(np.isfinite(dem_mos)):
        raise RuntimeError(f"MPC cop-dem-glo-30 returned all-NaN raster for {spec.basin_id}")

    np.savez_compressed(
        out_p,
        z=dem_mos,
        bounds=np.asarray(bbox, dtype=np.float64),
        source_url=np.asarray([url]),
        item_ids=np.asarray(item_ids),
    )
    return {
        "url": f"{url} (items: {','.join(item_ids)})",
        "local_path": str(out_p.relative_to(ROOT)),
        "retrieved_utc": utc_now_iso(),
        "bytes": int(out_p.stat().st_size),
        "sha256": sha256_file(out_p),
        "is_real_data": True,
        "shape": [gh, gw],
        "elev_min_m": round(float(np.nanmin(dem_mos)), 1),
        "elev_max_m": round(float(np.nanmax(dem_mos)), 1),
        "cached": False,
    }


def _overpass_query(ql: str, timeout_s: float = 28.0) -> tuple[str, dict[str, Any]]:
    endpoints = [
        "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
    ]
    data = urllib.parse.urlencode({"data": ql}).encode("utf-8")
    last_err = ""
    for ep in endpoints:
        try:
            code, payload, _ = http_get_json(ep, timeout_s=timeout_s, data=data)
            if code == 200 and isinstance(payload, dict) and "elements" in payload:
                return ep, payload
        except Exception as exc:
            last_err = f"{ep}: {exc}"
        time.sleep(1.5)
    raise RuntimeError(f"Overpass query failed on all mirrors: {last_err}")


def fetch_miryang_way_names(spec: BasinSpec) -> dict[str, Any]:
    """Fetch real OSM road names/refs/highway classes for Miryang cached graph source_ways."""
    out_p = DATA_DIR / "osm" / "kr_gn_miryang_way_tags.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    if out_p.exists() and out_p.stat().st_size > 500:
        d = json.loads(out_p.read_text(encoding="utf-8"))
        return {
            "url": d.get("endpoint", "https://maps.mail.ru/osm/tools/overpass/api/interpreter"),
            "local_path": str(out_p.relative_to(ROOT)),
            "retrieved_utc": d.get("_retrieved_utc", utc_now_iso()),
            "bytes": int(out_p.stat().st_size),
            "sha256": sha256_file(out_p),
            "is_real_data": True,
            "n_ways": len(d.get("ways", {})),
            "cached": True,
        }
    w, s, e, n = spec.bbox_wsen
    ql = (
        f"[out:json][timeout:25];"
        f'way["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|motorway_link|trunk_link|primary_link|secondary_link|tertiary_link)$"]'
        f"({s:.4f},{w:.4f},{n:.4f},{e:.4f});"
        f"out tags;"
    )
    ep, payload = _overpass_query(ql, timeout_s=28.0)
    ways_map: dict[str, dict[str, Any]] = {}
    for el in payload.get("elements", []):
        if el.get("type") == "way":
            tags = el.get("tags") or {}
            ways_map[str(el["id"])] = {
                "name": tags.get("name") or tags.get("name:ko") or tags.get("name:en"),
                "ref": tags.get("ref"),
                "highway": tags.get("highway"),
                "lanes": tags.get("lanes"),
            }
    doc = {
        "basin_id": spec.basin_id,
        "endpoint": ep,
        "bbox_wsen": list(spec.bbox_wsen),
        "_retrieved_utc": utc_now_iso(),
        "ways": ways_map,
    }
    atomic_write_json(out_p, doc, indent=None)
    return {
        "url": ep,
        "local_path": str(out_p.relative_to(ROOT)),
        "retrieved_utc": doc["_retrieved_utc"],
        "bytes": int(out_p.stat().st_size),
        "sha256": sha256_file(out_p),
        "is_real_data": True,
        "n_ways": len(ways_map),
        "cached": False,
    }


def fetch_overpass_kr_basin_graph(spec: BasinSpec) -> dict[str, Any]:
    """Fetch real OSM drivable road network and village/hamlet POIs for a new Korea basin."""
    out_g = DATA_DIR / "osm" / f"{spec.basin_id}_graph.json"
    out_g.parent.mkdir(parents=True, exist_ok=True)
    if out_g.exists() and out_g.stat().st_size > 10000:
        d = json.loads(out_g.read_text(encoding="utf-8"))
        return {
            "url": d.get("endpoint", "https://maps.mail.ru/osm/tools/overpass/api/interpreter"),
            "local_path": str(out_g.relative_to(ROOT)),
            "retrieved_utc": d.get("_retrieved_utc", utc_now_iso()),
            "bytes": int(out_g.stat().st_size),
            "sha256": sha256_file(out_g),
            "is_real_data": True,
            "n_nodes": d.get("n_nodes", 0),
            "n_edges": d.get("n_edges", 0),
            "n_places": len(d.get("places", [])),
            "cached": True,
        }

    w, s, e, n = spec.bbox_wsen
    ql = (
        f"[out:json][timeout:25];("
        f'way["highway"~"^(motorway|motorway_link|trunk|trunk_link|primary|primary_link|secondary|secondary_link|tertiary|tertiary_link|unclassified|residential)$"]'
        f"({s:.4f},{w:.4f},{n:.4f},{e:.4f});"
        f'node["place"~"^(town|village|hamlet|suburb|neighbourhood)$"]'
        f"({s:.4f},{w:.4f},{n:.4f},{e:.4f});"
        f");out body geom;"
    )
    ep, payload = _overpass_query(ql, timeout_s=28.0)

    to_utm = Transformer.from_crs(4326, spec.epsg, always_xy=True)
    ways = [
        el for el in payload.get("elements", [])
        if el.get("type") == "way" and el.get("geometry") and len(el["geometry"]) >= 2
    ]
    places = []
    for el in payload.get("elements", []):
        if el.get("type") == "node" and (el.get("tags") or {}).get("place"):
            tags = el["tags"]
            nm = tags.get("name") or tags.get("name:ko") or tags.get("name:en")
            if nm and el.get("lon") is not None and el.get("lat") is not None:
                px, py = to_utm.transform(float(el["lon"]), float(el["lat"]))
                places.append({
                    "osm_id": int(el["id"]),
                    "name": nm,
                    "place": tags.get("place"),
                    "lon": round(float(el["lon"]), 6),
                    "lat": round(float(el["lat"]), 6),
                    "x": round(float(px), 2),
                    "y": round(float(py), 2),
                })

    if len(ways) < 50:
        raise RuntimeError(f"Too few OSM ways ({len(ways)}) returned for {spec.basin_id}")

    node_deg: Counter[int] = Counter()
    node_ll: dict[int, tuple[float, float]] = {}
    for w_el in ways:
        nids = w_el.get("nodes") or []
        geom = w_el["geometry"]
        if len(nids) != len(geom):
            nids = [abs(hash((round(pt["lon"], 6), round(pt["lat"], 6)))) % (10 ** 12) for pt in geom]
            w_el["_nids"] = nids
        for nid, pt in zip(nids, geom):
            node_ll[int(nid)] = (float(pt["lon"]), float(pt["lat"]))
            node_deg[int(nid)] += 1

    node_xy_map = {nid: to_utm.transform(lo, la) for nid, (lo, la) in node_ll.items()}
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
    eid = 0
    for w_el in ways:
        wid = int(w_el["id"])
        tags = w_el.get("tags") or {}
        hw = str(tags.get("highway", "unclassified"))
        cls = HW_CLASS_MAP.get(hw, "unclassified")
        spd_mps = SPEED_KMH.get(hw, 35.0) / 3.6
        name = tags.get("name") or tags.get("name:ko") or tags.get("name:en")
        ref = tags.get("ref")
        label = f"{name or ''}{f' ({ref})' if ref else ''}".strip() or None
        ow = str(tags.get("oneway", "")).lower()
        is_oneway = ow in ("yes", "true", "1") or hw in ("motorway", "motorway_link")
        nids = [int(x) for x in (w_el.get("_nids") or w_el["nodes"])]
        if ow == "-1":
            nids.reverse()
            is_oneway = True

        seg_start = 0
        acc = 0.0
        for i in range(1, len(nids)):
            x1, y1 = node_xy_map[nids[i - 1]]
            x2, y2 = node_xy_map[nids[i]]
            acc += math.hypot(x2 - x1, y2 - y1)
            if i == len(nids) - 1 or node_deg[nids[i]] > 1 or acc >= 400.0:
                u_n, v_n = nids[seg_start], nids[i]
                if u_n != v_n and acc >= 1.0:
                    uid, vid = _reg(u_n), _reg(v_n)
                    ticks = max(1, int(round(acc / spd_mps)))
                    ef = f"e{eid}"
                    eid += 1
                    er = None
                    if not is_oneway:
                        er = f"e{eid}"
                        eid += 1
                    edges_out.append({
                        "id": ef,
                        "u": uid,
                        "v": vid,
                        "length_m": round(acc, 2),
                        "travel_ticks": ticks,
                        "reverse_edge": er,
                        "source_way": wid,
                        "highway": cls,
                        "name": label,
                        "ref": ref,
                    })
                    if er is not None:
                        edges_out.append({
                            "id": er,
                            "u": vid,
                            "v": uid,
                            "length_m": round(acc, 2),
                            "travel_ticks": ticks,
                            "reverse_edge": ef,
                            "source_way": wid,
                            "highway": cls,
                            "name": label,
                            "ref": ref,
                        })
                seg_start = i
                acc = 0.0

    # Keep largest weakly connected component
    adj: dict[str, list[str]] = defaultdict(list)
    for ed in edges_out:
        adj[ed["u"]].append(ed["v"])
        adj[ed["v"]].append(ed["u"])
    seen: set[str] = set()
    best_comp: set[str] = set()
    for nd in nodes_out:
        nid = nd["id"]
        if nid in seen:
            continue
        comp: set[str] = set()
        stk = [nid]
        while stk:
            cur = stk.pop()
            if cur in comp:
                continue
            comp.add(cur)
            for nb in adj[cur]:
                if nb not in comp:
                    stk.append(nb)
        seen |= comp
        if len(comp) > len(best_comp):
            best_comp = comp

    nodes_f = [nd for nd in nodes_out if nd["id"] in best_comp]
    edges_f = [ed for ed in edges_out if ed["u"] in best_comp and ed["v"] in best_comp]
    doc = {
        "basin_id": spec.basin_id,
        "endpoint": ep,
        "crs": f"EPSG:{spec.epsg}",
        "bbox_wsen": list(spec.bbox_wsen),
        "_retrieved_utc": utc_now_iso(),
        "n_nodes": len(nodes_f),
        "n_edges": len(edges_f),
        "nodes": nodes_f,
        "edges": edges_f,
        "places": places,
    }
    atomic_write_json(out_g, doc, indent=None)
    return {
        "url": ep,
        "local_path": str(out_g.relative_to(ROOT)),
        "retrieved_utc": doc["_retrieved_utc"],
        "bytes": int(out_g.stat().st_size),
        "sha256": sha256_file(out_g),
        "is_real_data": True,
        "n_nodes": len(nodes_f),
        "n_edges": len(edges_f),
        "n_places": len(places),
        "cached": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch real public & cached inputs for Prospective 2027 Suite.")
    parser.add_argument(
        "--refresh-us-history",
        action="store_true",
        help="Re-query CAL FIRE FRAP + NIFC WFIGS/Archive 2018-2025 perimeters for all US basins.",
    )
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    sources: dict[str, Any] = {}
    fetch_notes: list[str] = []

    print("=== Fetching Real Public & Cached Data for Prospective 2027 Suite ===", flush=True)

    # 1. Open-Meteo ERA5 2016-2026 daily archive for all basins (respectful 2-location batches)
    era5_map = fetch_era5_11yr_batch(list(BASIN_SPECS))
    for bid, info in era5_map.items():
        sources[f"era5_{bid}"] = info

    # 2. US Drought Monitor county statistics (2025-2026) for unique US county FIPS
    unique_fips = sorted({s.us_county_fips for s in BASIN_SPECS if s.us_county_fips})
    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = {ex.submit(fetch_usdm_county, fips): fips for fips in unique_fips}
        for fut in as_completed(futs):
            fips = futs[fut]
            info = fut.result()
            sources[f"usdm_fips_{fips}"] = info
            print(f"  [USDM] FIPS {fips}: weeks={info.get('n_weeks', 0)} err={info.get('error')}", flush=True)

    # 3. Real 2018-2025 historical perimeter climatology for US basins (CAL FIRE FRAP + NIFC WFIGS/Archive)
    us_specs = [s for s in BASIN_SPECS if s.country == "US"]
    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = {
            ex.submit(fetch_nifc_us_history, spec, 50.0, force_refresh=bool(args.refresh_us_history)): spec
            for spec in us_specs
        }
        for fut in as_completed(futs):
            spec = futs[fut]
            info = fut.result()
            sources[f"nifc_history_{spec.basin_id}"] = info
            print(
                f"  [US-HIST] {spec.basin_id:24s} incidents={info['n_incidents']} years={info.get('years_covered')} cached={info['cached']}",
                flush=True,
            )

    # 4. Real 2019-2025 Republic of Korea NASA FIRMS VIIRS SNPP+JPSS1 climatology
    kr_specs = [s for s in BASIN_SPECS if s.country == "KR"]
    kr_hist_src = build_korea_viirs_history(kr_specs, radius_km=50.0)
    sources.update(kr_hist_src)
    print(f"  [KR-VIIRS] aggregated {kr_hist_src['kr_viirs_2019_2025']['n_csv_files']} real FIRMS CSVs", flush=True)

    # 5. Real Copernicus DEM GLO-30 crops via MPC TiTiler for all basins without Exp 13/14 sat_cache NPZs
    mpc_dem_basins = {
        "us_ca_butte_paradise",
        "us_ca_la_palisades",
        "us_ca_la_eaton",
        "us_hi_maui_lahaina",
        "kr_gb_uiseong_andong",
        "kr_gn_miryang",
        "kr_gw_goseong_sokcho",
        "kr_gn_sancheong_hadong",
    }
    for spec in BASIN_SPECS:
        if spec.basin_id in mpc_dem_basins:
            try:
                info = fetch_copdem30_aws_crop(spec)
                sources[f"copdem30_{spec.basin_id}"] = info
                print(f"  [DEM30] {spec.basin_id:24s} cached={info['cached']} bytes={info['bytes']} shape={info.get('shape')}", flush=True)
            except Exception as exc:
                fetch_notes.append(f"COPDEM30 failed for {spec.basin_id}: {exc}")
                print(f"  [DEM30] {spec.basin_id:24s} ERR: {exc}", flush=True)

    # 6. Miryang cached graph hash + OSM road-name enrichment, plus Overpass real road graphs for new KR basins
    if MIRYANG_GRAPH_SRC.exists():
        mg_rel = (
            str(MIRYANG_GRAPH_SRC.relative_to(ROOT))
            if MIRYANG_GRAPH_SRC.is_relative_to(ROOT)
            else str(MIRYANG_GRAPH_SRC)
        )
        sources["osm_graph_kr_gn_miryang"] = {
            "url": OSM_MIRYANG_EXPORT_URL,
            "local_path": mg_rel,
            "retrieved_utc": utc_now_iso(),
            "bytes": int(MIRYANG_GRAPH_SRC.stat().st_size),
            "sha256": sha256_file(MIRYANG_GRAPH_SRC),
            "is_real_data": True,
        }
    if MIRYANG_PLACES_SRC.exists():
        mp_rel = (
            str(MIRYANG_PLACES_SRC.relative_to(ROOT))
            if MIRYANG_PLACES_SRC.is_relative_to(ROOT)
            else str(MIRYANG_PLACES_SRC)
        )
        sources["osm_places_kr_gn_miryang"] = {
            "url": OSM_MIRYANG_EXPORT_URL,
            "local_path": mp_rel,
            "retrieved_utc": utc_now_iso(),
            "bytes": int(MIRYANG_PLACES_SRC.stat().st_size),
            "sha256": sha256_file(MIRYANG_PLACES_SRC),
            "is_real_data": True,
        }
    for spec in kr_specs:
        if spec.data_loader_kind == "miryang_cached":
            try:
                info = fetch_miryang_way_names(spec)
                sources["osm_way_tags_kr_gn_miryang"] = info
                print(f"  [OSM-TAGS] {spec.basin_id:24s} ways={info['n_ways']} cached={info['cached']}", flush=True)
            except Exception as exc:
                fetch_notes.append(f"OSM way tags failed for {spec.basin_id}: {exc}")
                print(f"  [OSM-TAGS] {spec.basin_id:24s} ERR: {exc}", flush=True)
        elif spec.data_loader_kind == "overpass_kr":
            try:
                info = fetch_overpass_kr_basin_graph(spec)
                sources[f"osm_graph_{spec.basin_id}"] = info
                print(
                    f"  [OSM-KR] {spec.basin_id:24s} N={info['n_nodes']} E={info['n_edges']} places={info['n_places']}",
                    flush=True,
                )
            except Exception as exc:
                fetch_notes.append(f"Overpass graph failed for {spec.basin_id}: {exc}")
                print(f"  [OSM-KR] {spec.basin_id:24s} ERR: {exc}", flush=True)
            time.sleep(1.5)

    # 7. Record SHA-256 of existing read-only cached manifests & datasets referenced by Exp 13/14 loaders
    cached_refs = {
        "exp13_step0_manifest": ROOT / "data_exp13" / "step0_manifest.json",
        "exp14_data_manifest": ROOT / "data_exp14" / "exp14_data_manifest.json",
        "camp_graph": ROOT / "data_cache" / "paradise_graph.json",
        "camp_acs_demo": ROOT / "data_exp9" / "camp_fire_2018" / "butte_camp_demographics_mapped.json",
        "palisades_acs_demo": ROOT / "data_exp9" / "palisades_2025" / "palisades_2025_demographics_mapped.json",
        "eaton_acs_demo": ROOT / "data_exp9" / "eaton_2025" / "eaton_2025_demographics_mapped.json",
        "lahaina_acs_demo": ROOT / "data_exp13" / "lahaina_2023" / "lahaina_2023_demographics_mapped.json",
        "kincade_graph": ROOT / "data_exp14" / "kincade_2019" / "graph.json",
        "glass_graph": ROOT / "data_exp14" / "glass_2020" / "graph.json",
        "silverado_graph": ROOT / "data_exp14" / "silverado_2020" / "graph.json",
        "kincade_copdem30": ROOT / "data_exp14" / "sat_cache" / "kincade_2019" / "base_copdem30.npz",
        "glass_copdem30": ROOT / "data_exp14" / "sat_cache" / "glass_2020" / "base_copdem30.npz",
        "silverado_copdem30": ROOT / "data_exp14" / "sat_cache" / "silverado_2020" / "base_copdem30.npz",
        "uljin_copdem30": ROOT / "data_exp13" / "sat_cache" / "uljin_samcheok_2022" / "base_copdem30.npz",
        "gangneung_copdem30": ROOT / "data_exp13" / "sat_cache" / "gangneung_2023" / "base_copdem30.npz",
    }
    for key, p in cached_refs.items():
        if p.exists():
            sources[f"cached_{key}"] = {
                "url": f"repo://{p.relative_to(ROOT)}",
                "local_path": str(p.relative_to(ROOT)),
                "retrieved_utc": utc_now_iso(),
                "bytes": int(p.stat().st_size),
                "sha256": sha256_file(p),
                "is_real_data": True,
            }

    manifest = {
        "suite": "prospective_2027_us_kr",
        "gate_g0_real_data_only": True,
        "locked_2026_aircraft_zip_untouched": True,
        "created_utc": utc_now_iso(),
        "n_sources": len(sources),
        "gated_or_missing_keys_logged_in_NEEDS_md": [
            "KOSIS_API_KEY / DATA_GO_KR_KEY (South Korea sub-municipal eup/myeon/dong demographics for Uljin, Gangneung, Miryang, Goseong-Sokcho, Sancheong-Hadong)",
            "KMA_APIHUB_AUTH_KEY (South Korea KMA ASOS station observations; keyless ERA5 2016-2026 used instead)",
            "CENSUS_API_KEY (keyless Census Reporter / bulk ACS 5-year used instead)",
            "NIFoS operational spread-prediction sample file (forecast-agnostic ERA5 directional wind-rose physical spread used instead)",
        ],
        "fetch_notes": fetch_notes,
        "sources": sources,
    }
    atomic_write_json(RESULTS_DIR / "data_manifest.json", manifest, indent=2)
    print(f"=== Saved {RESULTS_DIR / 'data_manifest.json'} ({len(sources)} real sources, {len(fetch_notes)} notes) ===", flush=True)


if __name__ == "__main__":
    main()
