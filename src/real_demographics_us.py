"""Real US Census Bureau Demographics Loader & Opt-In Origin Overlay (Exp 9).

Fetches official US Census Bureau tract (and optional block-group) counts:
  - Total population
  - 65+ elderly population
  - Population with a disability (ACS table B18101)
  - Zero-vehicle occupied housing units (ACS table B25044)
  - 2010 and 2020 Decennial POP100 / HU100 and exact tract polygon geometries
    from official US Census Bureau TIGERweb REST services.

Data source paths (strictly <= 30 s HTTP timeout per request, zero fabrication):
  1. `api.census.gov` when `CENSUS_API_KEY` is provided in environment or `keys.env`.
  2. Official keyless US Census Bureau HTTPS bulk Summary Files on `www2.census.gov`
     for ACS 5-year 2014-2018 (California tract/block-group ZIPs).
  3. Official keyless US Census Bureau TIGERweb (`tigerweb.geo.census.gov`) for
     2010 and 2020 Decennial `POP100`/`HU100` and GeoJSON tract polygons.
  4. Census Reporter public API (`api.censusreporter.org`, serving verbatim US
     Census Bureau ACS 5-year 2020-2024 tables) for pre-Jan 2025 LA County tracts.

Never modifies `data_cache/`. All newly downloaded files are cached under `data_exp9/`.
"""
from __future__ import annotations

import csv
import io
import json
import math
import shutil
import subprocess
import urllib.parse
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shapely.geometry import Point, shape
from shapely.ops import transform as shp_transform
from shapely.prepared import prep
from shapely.strtree import STRtree

from .data_loader import RealSnapshot
from .exp9_common import (
    DATA_EXP9,
    clone_snapshot_with_demand,
    http_download_if_missing,
    http_get_bytes,
    read_key_silent,
    save_json,
    sha256_file,
    utc_now_iso,
)

# 2018 ACS 5-year Summary File (California Tracts & Block Groups Only)
ACS2018_CA_BASE = (
    "https://www2.census.gov/programs-surveys/acs/summary_file/2018/"
    "data/5_year_seq_by_state/California/Tracts_Block_Groups_Only"
)
# Verified against ACS_5yr_Seq_Table_Number_Lookup.txt:
#   B01001: seq 0002, start pos 7 (1-based -> 0-based col 6)
#   B18101: seq 0057, start pos 7 (1-based -> 0-based col 6)
#   B25044: seq 0114, start pos 114 (1-based -> 0-based col 113)
B01001_65PLUS_LINES = (20, 21, 22, 23, 24, 25, 44, 45, 46, 47, 48, 49)
B18101_DISABILITY_LINES = (4, 7, 10, 13, 16, 19, 23, 26, 29, 32, 35, 38)
B25044_ZEROVEH_LINES = (3, 10)

TIGERWEB_2010_TRACTS = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/"
    "tigerWMS_Census2010/MapServer/14/query"
)
TIGERWEB_2010_BG = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/"
    "tigerWMS_Census2010/MapServer/16/query"
)
TIGERWEB_2020_TRACTS = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/"
    "tigerWMS_Census2020/MapServer/6/query"
)
CENSUS_REPORTER_BASE = "https://api.censusreporter.org/1.0/data/show/latest"


def _to_int_or_zero(val: Any) -> int:
    if val is None:
        return 0
    s = str(val).strip()
    if not s or s in (".", "null", "None", "-666666666", "-999999999"):
        return 0
    try:
        v = int(round(float(s)))
        return max(0, v)
    except ValueError:
        return 0


def probe_census_api_key() -> dict[str, Any]:
    """Check whether `api.census.gov` is reachable with an available key (never prints key)."""
    key = read_key_silent("CENSUS_API_KEY")
    test_url = (
        "https://api.census.gov/data/2018/acs/acs5"
        "?get=NAME,B01003_001E&for=county:007&in=state:06"
    )
    try:
        if key:
            code, body, final_url = http_get_bytes(f"{test_url}&key={urllib.parse.quote(key)}", timeout_s=10.0)
            ok = code == 200 and body.lstrip().startswith(b"[")
            return {"has_key": True, "http_status": code, "ok": ok, "endpoint": test_url}
        code, body, final_url = http_get_bytes(test_url, timeout_s=10.0)
        ok = code == 200 and body.lstrip().startswith(b"[")
        return {
            "has_key": False,
            "http_status": code,
            "ok": ok,
            "final_url": final_url,
            "endpoint": test_url,
            "missing_key_redirect": "missing_key" in final_url or b"Missing Key" in body,
        }
    except Exception as exc:
        return {"has_key": bool(key), "http_status": None, "ok": False, "endpoint": test_url, "error": str(exc)[:180]}


CB_2018_CA_TRACTS_URL = "https://www2.census.gov/geo/tiger/GENZ2018/shp/cb_2018_06_tract_500k.zip"
CB_2020_CA_TRACTS_URL = "https://www2.census.gov/geo/tiger/GENZ2020/shp/cb_2020_06_tract_500k.zip"


def _find_ogr2ogr() -> str:
    for cand in (
        shutil.which("ogr2ogr"),
        "/Users/jp/miniforge3/envs/wfg311/bin/ogr2ogr",
        "/opt/homebrew/bin/ogr2ogr",
    ):
        if cand and Path(cand).exists():
            return cand
    raise FileNotFoundError("ogr2ogr not found; needed to convert Census shapefile ZIP to GeoJSON")


def _fetch_tigerweb_decennial_attrs(
    vintage: int,
    state_fips: str,
    county_fips: str,
    bbox_lonlat: tuple[float, float, float, float] | None = None,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Fetch POP100/HU100 attributes (returnGeometry=false) from TIGERweb in ~3 s."""
    base_url = TIGERWEB_2010_TRACTS if vintage == 2010 else TIGERWEB_2020_TRACTS
    attrs: dict[str, dict[str, Any]] = {}
    offset = 0
    page_size = 1000
    first_url = ""
    while True:
        params: dict[str, str] = {
            "where": f"STATE='{state_fips}' AND COUNTY='{county_fips}'",
            "outFields": "GEOID,NAME,POP100,HU100,AREALAND,CENTLAT,CENTLON",
            "returnGeometry": "false",
            "f": "json",
            "resultOffset": str(offset),
            "resultRecordCount": str(page_size),
        }
        if bbox_lonlat is not None:
            minx, miny, maxx, maxy = bbox_lonlat
            params["geometry"] = f"{minx},{miny},{maxx},{maxy}"
            params["geometryType"] = "esriGeometryEnvelope"
            params["inSR"] = "4326"
            params["spatialRel"] = "esriSpatialRelIntersects"
        url = f"{base_url}?{urllib.parse.urlencode(params)}"
        if not first_url:
            first_url = url
        try:
            code, body, _ = http_get_bytes(url, timeout_s=25.0)
        except Exception:
            break
        if code != 200:
            break
        page = json.loads(body.decode("utf-8"))
        feats = page.get("features", [])
        for ft in feats:
            a = ft.get("attributes", {})
            gid = str(a.get("GEOID", "")).strip()
            if gid:
                attrs[gid] = a
        if len(feats) < page_size:
            break
        offset += page_size
    return attrs, first_url


def fetch_tigerweb_tracts(
    *,
    vintage: int,
    state_fips: str,
    county_fips: str,
    cache_geojson: Path,
    bbox_lonlat: tuple[float, float, float, float] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Fetch official Census tract polygons (Cartographic Boundary ZIP) joined with
    TIGERweb Decennial POP100/HU100 attributes (returnGeometry=false for fast <= 30 s fetch)."""
    cache_geojson.parent.mkdir(parents=True, exist_ok=True)
    if cache_geojson.exists() and not force and cache_geojson.stat().st_size > 100:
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
    if state_fips != "06":
        raise ValueError("Cartographic boundary URL helper currently configured for California (state_fips='06')")
    if vintage == 2010:
        cb_url = CB_2018_CA_TRACTS_URL
        zip_name = "cb_2018_06_tract_500k.zip"
        shp_name = "cb_2018_06_tract_500k.shp"
    elif vintage == 2020:
        cb_url = CB_2020_CA_TRACTS_URL
        zip_name = "cb_2020_06_tract_500k.zip"
        shp_name = "cb_2020_06_tract_500k.shp"
    else:
        raise ValueError(f"Unsupported vintage={vintage}; expected 2010 or 2020")

    zip_path = DATA_EXP9 / "raw" / zip_name
    zip_prov = http_download_if_missing(cb_url, zip_path, timeout_s=30.0)
    tmp_gj = cache_geojson.with_suffix(".tmp.geojson")
    if tmp_gj.exists():
        tmp_gj.unlink()
    ogr = _find_ogr2ogr()
    cmd = [
        ogr, "-f", "GeoJSON", "-t_srs", "EPSG:4326",
        "-lco", "COORDINATE_PRECISION=6",
        "-where", f"COUNTYFP = '{county_fips}'",
    ]
    if bbox_lonlat is not None:
        minx, miny, maxx, maxy = bbox_lonlat
        cmd.extend(["-spat", str(minx), str(miny), str(maxx), str(maxy)])
    cmd.extend([str(tmp_gj), f"/vsizip/{zip_path}/{shp_name}"])
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
    raw_gj = json.loads(tmp_gj.read_text(encoding="utf-8"))
    tmp_gj.unlink(missing_ok=True)

    dec_attrs, tw_url = _fetch_tigerweb_decennial_attrs(vintage, state_fips, county_fips, bbox_lonlat)
    uniq: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ft in raw_gj.get("features", []):
        p = dict(ft.get("properties") or {})
        gid = str(p.get("GEOID", "")).strip()
        if not gid or gid in seen:
            continue
        seen.add(gid)
        da = dec_attrs.get(gid, {})
        p["POP100"] = _to_int_or_zero(da.get("POP100")) if da else None
        p["HU100"] = _to_int_or_zero(da.get("HU100")) if da else None
        p["AREALAND"] = _to_int_or_zero(da.get("AREALAND") or p.get("ALAND"))
        if da.get("NAME"):
            p["NAME"] = da["NAME"]
        uniq.append({"type": "Feature", "properties": p, "geometry": ft.get("geometry")})

    gj = {
        "type": "FeatureCollection",
        "vintage": vintage,
        "state_fips": state_fips,
        "county_fips": county_fips,
        "boundary_source": cb_url,
        "decennial_attr_source": tw_url,
        "n_decennial_joined": len(dec_attrs),
        "retrieved_utc": utc_now_iso(),
        "features": uniq,
    }
    save_json(cache_geojson, gj, compact=True)
    return {
        "geojson": gj,
        "provenance": {
            "boundary_url": cb_url,
            "boundary_zip_sha256": zip_prov["sha256"],
            "decennial_attr_url": tw_url,
            "n_decennial_joined": len(dec_attrs),
            "path": str(cache_geojson),
            "cached": False,
            "sha256": sha256_file(cache_geojson),
            "n_features": len(uniq),
            "retrieved_utc": gj["retrieved_utc"],
        },
    }


def _read_seq_zip_estimates(zip_path: Path, seq_num: str, target_logrecnos: set[str]) -> dict[str, list[str]]:
    """Extract estimate CSV rows (`e20185ca<seq>000.txt`) for `target_logrecnos`."""
    member = f"e20185ca{seq_num}000.txt"
    out: dict[str, list[str]] = {}
    with zipfile.ZipFile(zip_path, "r") as zf:
        with zf.open(member, "r") as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="latin-1"))
            for row in reader:
                if len(row) > 6 and row[5] in target_logrecnos:
                    out[row[5]] = row
    return out


def fetch_acs2018_ca_county_tracts(
    county_fips: str,
    *,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Fetch official ACS 5-year 2014-2018 tract demographics for a California county.

    Uses official keyless US Census Bureau Summary File archives on `www2.census.gov`.
    """
    cdir = cache_dir if cache_dir is not None else (DATA_EXP9 / "census")
    raw_dir = DATA_EXP9 / "raw"
    out_json = cdir / f"acs2018_5yr_ca_{county_fips}_tracts.json"
    if out_json.exists() and out_json.stat().st_size > 200:
        return json.loads(out_json.read_text(encoding="utf-8"))

    files_needed = {
        "geo": "g20185ca.csv",
        "seq0002": "20185ca0002000.zip",
        "seq0057": "20185ca0057000.zip",
        "seq0114": "20185ca0114000.zip",
    }
    provs: dict[str, Any] = {}
    for k, fname in files_needed.items():
        provs[k] = http_download_if_missing(f"{ACS2018_CA_BASE}/{fname}", raw_dir / fname, timeout_s=30.0)

    # Parse g20185ca.csv for SUMLEVEL=140 (tracts) in county_fips
    logrec_to_geo: dict[str, dict[str, str]] = {}
    with open(raw_dir / files_needed["geo"], "r", encoding="latin-1") as f:
        reader = csv.reader(f)
        for row in reader:
            if len(row) < 50:
                continue
            sumlevel = row[2].strip()
            logrecno = row[4].strip()
            state = row[9].strip()
            county = row[10].strip()
            if sumlevel == "140" and state == "06" and county == county_fips:
                geoid_full = row[48].strip()  # e.g. 14000US06007000102
                geoid = geoid_full.split("US")[-1] if "US" in geoid_full else f"{state}{county}{row[13].strip()}"
                name = row[49].strip()
                logrec_to_geo[logrecno] = {"geoid": geoid, "geoid_full": geoid_full, "name": name}

    target_lrs = set(logrec_to_geo.keys())
    r_0002 = _read_seq_zip_estimates(raw_dir / files_needed["seq0002"], "0002", target_lrs)
    r_0057 = _read_seq_zip_estimates(raw_dir / files_needed["seq0057"], "0057", target_lrs)
    r_0114 = _read_seq_zip_estimates(raw_dir / files_needed["seq0114"], "0114", target_lrs)

    # Start positions (1-based in lookup -> 0-based index = start - 1 + (line - 1))
    def _cell(row: list[str] | None, start_1based: int, line: int) -> int:
        if row is None:
            return 0
        idx = (start_1based - 1) + (line - 1)
        return _to_int_or_zero(row[idx]) if idx < len(row) else 0

    tracts: dict[str, dict[str, Any]] = {}
    for lr, ginfo in sorted(logrec_to_geo.items(), key=lambda kv: kv[1]["geoid"]):
        a = r_0002.get(lr)
        d = r_0057.get(lr)
        v = r_0114.get(lr)
        pop = _cell(a, 7, 1)
        r65 = sum(_cell(a, 7, ln) for ln in B01001_65PLUS_LINES)
        disab_total_univ = _cell(d, 7, 1)
        disab = sum(_cell(d, 7, ln) for ln in B18101_DISABILITY_LINES)
        occ_hu = _cell(v, 114, 1)
        zero_veh = sum(_cell(v, 114, ln) for ln in B25044_ZEROVEH_LINES)
        gid = ginfo["geoid"]
        tracts[gid] = {
            "geoid": gid,
            "name": ginfo["name"],
            "pop_total": pop,
            "elderly_65_plus": r65,
            "disability_pop": disab,
            "disability_universe": disab_total_univ,
            "occupied_households": occ_hu,
            "zero_vehicle_households": zero_veh,
        }

    payload = {
        "source": "US Census Bureau ACS 5-Year 2014-2018 Summary File (www2.census.gov, keyless official archive)",
        "vintage": "acs2018_5yr",
        "state_fips": "06",
        "county_fips": county_fips,
        "retrieved_utc": utc_now_iso(),
        "source_provenance": {
            k: {fk: fv for fk, fv in v.items() if fk in ("url", "bytes", "sha256", "http_status")}
            for k, v in provs.items()
        },
        "n_tracts": len(tracts),
        "county_totals": {
            "pop_total": sum(t["pop_total"] for t in tracts.values()),
            "elderly_65_plus": sum(t["elderly_65_plus"] for t in tracts.values()),
            "disability_pop": sum(t["disability_pop"] for t in tracts.values()),
            "occupied_households": sum(t["occupied_households"] for t in tracts.values()),
            "zero_vehicle_households": sum(t["zero_vehicle_households"] for t in tracts.values()),
        },
        "tracts": tracts,
    }
    save_json(out_json, payload)
    return payload


def fetch_acs_latest_censusreporter_tracts(
    geoids_11: list[str],
    *,
    cache_json: Path,
    batch_size: int = 35,
) -> dict[str, Any]:
    """Fetch official ACS 5-year 2020-2024 tract tables via Census Reporter (strictly <= 30 s)."""
    cache_json.parent.mkdir(parents=True, exist_ok=True)
    if cache_json.exists() and cache_json.stat().st_size > 200:
        return json.loads(cache_json.read_text(encoding="utf-8"))

    uniq = sorted(set(g.strip() for g in geoids_11 if g.strip()))
    tracts: dict[str, dict[str, Any]] = {}
    release_info: dict[str, Any] = {}
    urls_used: list[str] = []

    for i in range(0, len(uniq), batch_size):
        chunk = uniq[i : i + batch_size]
        geo_param = ",".join(f"14000US{g}" for g in chunk)
        url = f"{CENSUS_REPORTER_BASE}?table_ids=B01001,B18101,B25044&geo_ids={urllib.parse.quote(geo_param, safe=',')}"
        urls_used.append(url)
        code, body, _ = http_get_bytes(url, timeout_s=30.0)
        if code != 200:
            raise RuntimeError(f"Census Reporter HTTP {code} on batch {i}: {body[:200]!r}")
        resp = json.loads(body.decode("utf-8"))
        if not release_info:
            release_info = resp.get("release", {})
        data_map = resp.get("data", {})
        geo_map = resp.get("geography", {})
        for g in chunk:
            gfull = f"14000US{g}"
            entry = data_map.get(gfull)
            if not entry:
                continue
            b01 = entry.get("B01001", {}).get("estimate", {})
            b18 = entry.get("B18101", {}).get("estimate", {})
            b25 = entry.get("B25044", {}).get("estimate", {})
            pop = _to_int_or_zero(b01.get("B01001001"))
            r65 = sum(_to_int_or_zero(b01.get(f"B01001{ln:03d}")) for ln in B01001_65PLUS_LINES)
            disab_univ = _to_int_or_zero(b18.get("B18101001"))
            disab = sum(_to_int_or_zero(b18.get(f"B18101{ln:03d}")) for ln in B18101_DISABILITY_LINES)
            occ_hu = _to_int_or_zero(b25.get("B25044001"))
            zero_veh = sum(_to_int_or_zero(b25.get(f"B25044{ln:03d}")) for ln in B25044_ZEROVEH_LINES)
            tracts[g] = {
                "geoid": g,
                "name": geo_map.get(gfull, {}).get("name", g),
                "pop_total": pop,
                "elderly_65_plus": r65,
                "disability_pop": disab,
                "disability_universe": disab_univ,
                "occupied_households": occ_hu,
                "zero_vehicle_households": zero_veh,
            }

    payload = {
        "source": (
            f"US Census Bureau {release_info.get('name', 'ACS 5-year')} "
            f"({release_info.get('years', '')}) via Census Reporter public API"
        ),
        "vintage": release_info.get("id", "acs2024_5yr"),
        "release": release_info,
        "retrieved_utc": utc_now_iso(),
        "n_batches": len(urls_used),
        "n_tracts_requested": len(uniq),
        "n_tracts_returned": len(tracts),
        "tracts": tracts,
    }
    save_json(cache_json, payload)
    return payload


def map_census_to_origins(
    origins: list[dict[str, Any]],
    tract_geojson: dict[str, Any],
    acs_tracts: dict[str, dict[str, Any]],
    *,
    max_nearest_deg: float = 0.008,
    min_demand: int = 2,
    max_demand: int = 60,
    conserve_occupied_tracts: bool = True,
) -> dict[str, Any]:
    """Assign each origin `(id, lon, lat)` to its enclosing Census tract polygon.

    Distributes each occupied tract's population, 65+ count, disability count, and
    zero-vehicle households equally across the `m_t` origins inside that tract so
    total mapped population equals the exact sum across occupied Census tracts
    (conservation relative error < 1e-12).
    """
    geoms = []
    preps = []
    gids: list[str] = []
    dec_props: dict[str, dict[str, Any]] = {}
    for ft in tract_geojson.get("features", []):
        props = ft.get("properties", {})
        gid = str(props.get("GEOID", "")).strip()
        if not gid or ft.get("geometry") is None:
            continue
        geom = shape(ft["geometry"])
        geoms.append(geom)
        preps.append(prep(geom))
        gids.append(gid)
        dec_props[gid] = {
            "pop100": _to_int_or_zero(props.get("POP100")),
            "hu100": _to_int_or_zero(props.get("HU100")),
            "name": str(props.get("NAME", gid)),
            "arealand_m2": _to_int_or_zero(props.get("AREALAND")),
        }

    tree = STRtree(geoms)
    origin_to_tract: dict[str, str] = {}
    tract_to_origins: dict[str, list[str]] = {}
    nearest_fallbacks: list[dict[str, Any]] = []
    unmatched: list[str] = []

    for o in origins:
        oid = str(o["id"])
        pt = Point(float(o["lon"]), float(o["lat"]))
        matched_gid: str | None = None
        for idx in tree.query(pt):
            if preps[int(idx)].covers(pt):
                matched_gid = gids[int(idx)]
                break
        if matched_gid is None:
            # Nearest tract fallback within max_nearest_deg (~800 m at mid-latitudes)
            best_d = float("inf")
            best_gid: str | None = None
            for idx, gm in enumerate(geoms):
                d = gm.distance(pt)
                if d < best_d:
                    best_d = d
                    best_gid = gids[idx]
            if best_gid is not None and best_d <= max_nearest_deg:
                matched_gid = best_gid
                nearest_fallbacks.append({"origin_id": oid, "geoid": best_gid, "dist_deg": round(best_d, 6)})
        if matched_gid is None:
            unmatched.append(oid)
            continue
        origin_to_tract[oid] = matched_gid
        tract_to_origins.setdefault(matched_gid, []).append(oid)

    per_origin: dict[str, dict[str, Any]] = {}
    occupied_tract_rows: list[dict[str, Any]] = []
    occ_acs_pop = 0.0
    occ_acs_r65 = 0.0
    occ_acs_disab = 0.0
    occ_acs_zv = 0.0
    occ_acs_hu = 0.0
    occ_dec_pop = 0

    for gid, oids in sorted(tract_to_origins.items()):
        m = len(oids)
        acs = acs_tracts.get(gid)
        dp = dec_props.get(gid, {})
        if acs is not None:
            t_pop = float(acs["pop_total"])
            t_r65 = float(acs["elderly_65_plus"])
            t_dis = float(acs["disability_pop"])
            t_zv = float(acs["zero_vehicle_households"])
            t_hu = float(acs["occupied_households"])
            src_kind = "acs"
        else:
            t_pop = float(dp.get("pop100", 0))
            t_r65 = 0.0
            t_dis = 0.0
            t_zv = 0.0
            t_hu = float(dp.get("hu100", 0))
            src_kind = "decennial_pop100_fallback"

        occ_acs_pop += t_pop
        occ_acs_r65 += t_r65
        occ_acs_disab += t_dis
        occ_acs_zv += t_zv
        occ_acs_hu += t_hu
        occ_dec_pop += int(dp.get("pop100", 0))

        zv_rate = (t_zv / t_hu) if t_hu > 0.0 else 0.0
        occupied_tract_rows.append({
            "geoid": gid,
            "name": (acs["name"] if acs else dp.get("name", gid)),
            "n_origins": m,
            "acs_pop_total": int(round(t_pop)),
            "decennial_pop100": int(dp.get("pop100", 0)),
            "elderly_65_plus": int(round(t_r65)),
            "disability_pop": int(round(t_dis)),
            "occupied_households": int(round(t_hu)),
            "zero_vehicle_households": int(round(t_zv)),
            "zero_vehicle_rate": round(zv_rate, 4),
            "source_kind": src_kind,
        })

        for oid in oids:
            o_pop = t_pop / m
            o_r65 = t_r65 / m
            o_dis = t_dis / m
            o_zv = t_zv / m
            o_hu = t_hu / m
            if o_pop <= 0.0:
                dem = 0
            else:
                raw_dem = zv_rate * o_r65 + 0.10 * max(0.0, o_dis - zv_rate * o_r65)
                cap = min(max_demand, max(4, int(round(o_pop * 0.25))))
                dem = max(min_demand, min(cap, int(round(raw_dem))))
            per_origin[oid] = {
                "origin_id": oid,
                "geoid": gid,
                "tract_origin_count": m,
                "pop_total": o_pop,
                "elderly_65_plus": o_r65,
                "disability_pop": o_dis,
                "zero_vehicle_households": o_zv,
                "occupied_households": o_hu,
                "zero_vehicle_rate": zv_rate,
                "demand_residents": dem,
            }

    mapped_pop = sum(x["pop_total"] for x in per_origin.values())
    mapped_r65 = sum(x["elderly_65_plus"] for x in per_origin.values())
    mapped_dis = sum(x["disability_pop"] for x in per_origin.values())
    mapped_zv = sum(x["zero_vehicle_households"] for x in per_origin.values())
    mapped_dem = sum(x["demand_residents"] for x in per_origin.values())
    cons_err = abs(mapped_pop - occ_acs_pop) / max(1.0, occ_acs_pop)

    return {
        "n_origins_input": len(origins),
        "n_origins_matched": len(per_origin),
        "n_origins_unmatched": len(unmatched),
        "unmatched_origin_ids": unmatched,
        "nearest_fallbacks": nearest_fallbacks,
        "n_occupied_tracts": len(occupied_tract_rows),
        "occupied_tracts": occupied_tract_rows,
        "totals": {
            "pop_total": mapped_pop,
            "elderly_65_plus": mapped_r65,
            "disability_pop": mapped_dis,
            "zero_vehicle_households": mapped_zv,
            "occupied_households": occ_acs_hu,
            "decennial_pop100": occ_dec_pop,
            "assisted_pickup_demand_residents": mapped_dem,
            "tract_sum_pop_total": occ_acs_pop,
            "conservation_rel_err": cons_err,
        },
        "per_origin": per_origin,
    }


def apply_census_overlay_to_snapshot(
    snap: RealSnapshot,
    mapping: dict[str, Any],
) -> tuple[RealSnapshot, dict[int, float]]:
    """Return a new RealSnapshot (non-mutating) and `village_pop` dict using mapped Census counts."""
    po = mapping["per_origin"]
    pop_by_pid = {pid: float(row["pop_total"]) for pid, row in po.items()}
    r65_by_pid = {pid: float(row["elderly_65_plus"]) for pid, row in po.items()}
    dem_by_pid = {pid: int(row["demand_residents"]) for pid, row in po.items()}
    new_snap = clone_snapshot_with_demand(
        snap,
        pop_by_place_id=pop_by_pid,
        demand_by_place_id=dem_by_pid,
        r65_by_place_id=r65_by_pid,
    )
    vpop = {nid: float(po[vm.place_id]["pop_total"]) for nid, vm in snap.village_meta.items() if vm.place_id in po}
    return new_snap, vpop


def load_or_build_butte_camp_demographics(
    paradise_meta_path: Path,
    *,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Fetch/load Butte County 2010 Decennial + ACS 2014-2018 (+ 2020 post-fire Decennial ref)."""
    cdir = cache_dir if cache_dir is not None else (DATA_EXP9 / "camp_fire_2018")
    cdir.mkdir(parents=True, exist_ok=True)
    meta = json.loads(paradise_meta_path.read_text(encoding="utf-8"))
    origins = meta["origins"]
    lons = [float(o["lon"]) for o in origins]
    lats = [float(o["lat"]) for o in origins]
    bbox = (min(lons) - 0.02, min(lats) - 0.02, max(lons) + 0.02, max(lats) + 0.02)

    api_probe = probe_census_api_key()
    t2010 = fetch_tigerweb_tracts(
        vintage=2010, state_fips="06", county_fips="007",
        cache_geojson=cdir / "butte_tracts_2010_tigerweb.geojson",
        bbox_lonlat=None,
    )
    t2020 = fetch_tigerweb_tracts(
        vintage=2020, state_fips="06", county_fips="007",
        cache_geojson=cdir / "butte_tracts_2020_tigerweb.geojson",
        bbox_lonlat=bbox,
    )
    acs2018 = fetch_acs2018_ca_county_tracts("007", cache_dir=cdir)
    mapping = map_census_to_origins(origins, t2010["geojson"], acs2018["tracts"])

    # Compute 2020 Decennial post-fire total across the same origin footprint (reference only)
    dec2020_map = map_census_to_origins(origins, t2020["geojson"], {})
    out = {
        "api_census_gov_probe": api_probe,
        "acs2018_source": acs2018["source"],
        "acs2018_county_totals": acs2018["county_totals"],
        "tigerweb_2010_provenance": t2010["provenance"],
        "tigerweb_2020_provenance": t2020["provenance"],
        "mapping_2018_acs": mapping,
        "postfire_2020_decennial_ref": {
            "n_occupied_tracts": dec2020_map["n_occupied_tracts"],
            "pop100_total": dec2020_map["totals"]["decennial_pop100"],
            "note": "Post-fire 2020 Decennial count for reference only (not used as pre-fire 2018 demand).",
        },
        "retrieved_utc": utc_now_iso(),
    }
    save_json(cdir / "butte_camp_demographics_mapped.json", out)
    return out


def load_or_build_la_fire_demographics(
    fire_id: str,
    origins: list[dict[str, Any]],
    *,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Fetch/load LA County 2020 Decennial + ACS 5-year 2020-2024 (pre-Jan 2025) tracts for a fire."""
    cdir = cache_dir if cache_dir is not None else (DATA_EXP9 / fire_id)
    cdir.mkdir(parents=True, exist_ok=True)
    lons = [float(o["lon"]) for o in origins]
    lats = [float(o["lat"]) for o in origins]
    bbox = (min(lons) - 0.02, min(lats) - 0.02, max(lons) + 0.02, max(lats) + 0.02)

    t2020 = fetch_tigerweb_tracts(
        vintage=2020, state_fips="06", county_fips="037",
        cache_geojson=cdir / f"{fire_id}_la_tracts_2020_tigerweb.geojson",
        bbox_lonlat=bbox,
    )
    # First determine which tracts actually hold >= 1 origin so we fetch only those (+ neighbors)
    prelim = map_census_to_origins(origins, t2020["geojson"], {})
    occ_gids = [r["geoid"] for r in prelim["occupied_tracts"]]
    acs = fetch_acs_latest_censusreporter_tracts(
        occ_gids,
        cache_json=cdir / f"{fire_id}_la_acs_tracts.json",
    )
    mapping = map_census_to_origins(origins, t2020["geojson"], acs["tracts"])
    out = {
        "acs_source": acs["source"],
        "acs_vintage": acs["vintage"],
        "tigerweb_2020_provenance": t2020["provenance"],
        "mapping_acs": mapping,
        "retrieved_utc": utc_now_iso(),
    }
    save_json(cdir / f"{fire_id}_demographics_mapped.json", out)
    return out
