#!/usr/bin/env python3
"""Experiment 9 — Stage 2: California Fires (Palisades 2025 & Eaton 2025).

Standardized real-data traffic & multi-fire grounding pipeline:
  1. Real US Census Bureau 2020 Decennial + ACS 5-year 2020-2024 (strictly
     pre-Jan 2025 fire) tract demographics via `src/real_demographics_us.py`
     (total pop, 65+ elderly, disability B18101, zero-vehicle households B25044),
     plus cross-check against Census 2020 block-level `communities.csv` counts.
  2. Verified OpenStreetMap road graph (derived from Los Angeles County PBF via
     read-only `wfg-road-lost-first/scratch/<fire>/graph.json.gz`), with SHA-256
     provenance recorded under `data_exp9/<fire>/`.
  3. Real Open-Meteo ERA5 hourly wind + gusts (m/s) + real Copernicus DEM GLO-30
     (`~90 m`) + causal VIIRS detections & FIRIS/NIFC/FSRI `cell_bounds.csv`.
  4. Documented LAFD/LAPD AAR (Oct 2025), McChrystal LA County AAR, Citygate,
     FSRI Phase 1, and CA State Auditor Report 2025-114 (Dec 2026) road-blockage
     and gridlock milestones.
  5. 12-point parallel hydrodynamic CTM calibration sweep
     (`t_mob in {1800,2700,3600,5400} s` x `occ in {1.8,2.2,2.6}`) on real Census
     demand vs. uncalibrated flat proxy (`pop_total=180.0` per origin, 3600 s, 2.2),
     scoring gridlock-onset timing residuals (never fabricating target travel times).
  6. PASS-4 v3 Legacy vs. G4 physical radiant-heat comparison (`CIV`, `VAN`, `ENG`)
     on both documented placed `ROAD_BLOCKED` events and sampled corridor segments
     every 15 min across the active 12-h fire run (`vh=4.0 m` chaparral/WUI default
     + `vh=15.0 m` sensitivity).
  7. Fleet rescue comparison (`F=4`, `C_van=8`, `tau_load=600 s`).

All outputs are model outputs on reconstructed timing in simulated scenarios.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer
from scipy.spatial import cKDTree
from shapely.geometry import Point, shape
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ctm_traffic import CTM_DT_S, TD_KNOT_STEP_S  # noqa: E402
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta  # noqa: E402
from src.exp9_common import (  # noqa: E402
    DATA_EXP9,
    MODEL_OUTPUT_DISCLAIMER,
    OCCUPANCY_GRID,
    RESULTS_EXP9,
    T_MOB_GRID_S,
    build_dynamic_graph_from_json,
    clone_snapshot_with_demand,
    dem_elev_slope_ll,
    fetch_open_meteo_era5,
    http_get_bytes,
    load_dem_npz,
    load_graph_json_any,
    nearest_node_xy,
    run_ctm_calibration_sweep,
    run_single_ctm_with_fleet,
    save_json,
    score_onset_benchmarks,
    sha256_file,
    shortest_free_path,
    utc_now_iso,
)
from src.exp9_pass4_g4 import evaluate_pass4_v3_mode, summarize_pass4_pair  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.model import DynamicGraph, RoundTripTask  # noqa: E402
from src.pass4_v3 import PASS4V3Config, UpstreamFront, VehicleClass, propagate_fire_front_upstream  # noqa: E402
from src.real_demographics_us import load_or_build_la_fire_demographics  # noqa: E402

UTC = timezone.utc
PST = timezone(timedelta(hours=-8))
WFGRL_ROOT = Path("/Users/jp/Desktop/wfg-road-lost-first")
DEM_ROOT = Path("/Users/jp/Desktop/wfg-software-max/cache/F1-Da/dem")
PEMS_D7_URL = "https://pems.dot.ca.gov/feeds/D7/Data/5min/"

TO_UTM11 = Transformer.from_crs(4326, 32611, always_xy=True)
TO_LL11 = Transformer.from_crs(32611, 4326, always_xy=True)

FIRE_SPECS: dict[str, dict[str, Any]] = {
    "palisades_2025": {
        "display_name": "Palisades Fire 2025 (Pacific Palisades / Malibu / Santa Monica, CA)",
        "event_date_local": "2025-01-07",
        "t0_utc": "2025-01-07T18:23:00Z",  # LAPD AAR S04 p.10/48 earliest agency radio call 10:23 PST
        "sim_start_utc": "2025-01-07T18:30:00Z",  # 10:30 PST (LAFD 911/IRWIN)
        "horizon_s": 12 * 3600,
        "center_ll": (-118.545, 34.055),
        "era5_dates": ("2025-01-07", "2025-01-09"),
        "dem_file": "palisades_2025_dem.npz",
        "vh_default_m": 4.0,  # Coastal sage scrub / chaparral / WUI structure height
        "shelter_anchors_ll": [
            ("Santa Monica / I-10 East", -118.491, 34.015),
            ("Santa Monica North / Wilshire", -118.475, 34.035),
            ("Brentwood / Sunset East", -118.455, 34.070),
            ("Westwood / I-405", -118.445, 34.060),
            ("Malibu West / PCH", -118.705, 34.032),
            ("Woodland Hills / Topanga North", -118.605, 34.165),
            ("Encino / Ventura Blvd", -118.500, 34.160),
            ("Calabasas / Las Virgenes", -118.665, 34.145),
        ],
        "corridor_anchors_ll": [
            ("Palisades_Dr_to_Sunset", (-118.5625, 34.0765), (-118.5545, 34.0412), ("palisades drive",), "Palisades Highlands down Palisades Dr to Sunset Blvd"),
            ("Sunset_Blvd_Palisades_to_Chautauqua", (-118.5545, 34.0412), (-118.5190, 34.0370), ("sunset",), "Sunset Blvd from Palisades Dr east to Chautauqua Blvd"),
            ("Sunset_Blvd_full_east", (-118.5545, 34.0412), (-118.4650, 34.0620), ("sunset",), "Sunset Blvd from Palisades Dr east to Brentwood/I-405"),
            ("Bienveneda_to_Sunset", (-118.5405, 34.0620), (-118.5396, 34.0488), ("bienveneda",), "Bienveneda Ave south to Sunset Blvd"),
            ("PCH_Sunset_to_SantaMonica", (-118.5545, 34.0370), (-118.4980, 34.0130), ("pacific coast",), "Pacific Coast Highway from Sunset/Palisades east to Santa Monica"),
            ("PCH_Topanga_to_Malibu", (-118.5830, 34.0390), (-118.6900, 34.0350), ("pacific coast",), "Pacific Coast Highway from Topanga west to Malibu"),
            ("Topanga_Canyon_north", (-118.5830, 34.0390), (-118.6050, 34.1600), ("topanga",), "Topanga Canyon Blvd from PCH north to Woodland Hills"),
            ("Chautauqua_to_PCH", (-118.5190, 34.0370), (-118.5220, 34.0275), ("chautauqua",), "Chautauqua Blvd south to PCH"),
        ],
        "onset_benchmarks": [
            {
                "corridor": "Bienveneda_to_Sunset",
                "observed_utc": "2025-01-07T19:30:00Z",
                "observed_onset_min_since_start": 60.0,  # 11:30 PST - 10:30 PST
                "source": "LAPD AAR (Oct 2025, S04) pp. 13, 49 (event E01): evacuation traffic backed up ~1 mi on Bienveneda Ave north of Sunset at 11:30 PST.",
            },
            {
                "corridor": "Palisades_Dr_to_Sunset",
                "observed_utc": "2025-01-07T19:37:00Z",
                "observed_onset_min_since_start": 67.0,  # 11:37 PST
                "source": "LAFD AAR (Oct 8, 2025, S03) p. 29 (event E02): evacuating vehicles filled both lanes of Palisades Dr at 11:37 PST; abandoned vehicles blocked it at 13:06 PST (E10).",
            },
            {
                "corridor": "Sunset_Blvd_Palisades_to_Chautauqua",
                "observed_utc": "2025-01-07T20:52:00Z",
                "observed_onset_min_since_start": 142.0,  # 12:52 PST
                "source": "LAPD AAR (Oct 2025, S04) p. 50 (event E06): complete gridlock on Sunset Blvd at 12:52 PST; fire crossed Sunset/Palisades at 13:05 PST (E07).",
            },
            {
                "corridor": "PCH_Sunset_to_SantaMonica",
                "observed_utc": "2025-01-07T21:29:00Z",
                "observed_onset_min_since_start": 179.0,  # 13:29 PST
                "source": "LAPD AAR (Oct 2025, S04, event E12): one side of PCH unusable due to fire at 13:29 PST; Bluffside/PCH at 14:00 PST (E18).",
            },
        ],
        "auditor_note": (
            "CA State Auditor Report 2025-114 (Dec 1, 2026): 16 WEA evacuation alerts issued in Pacific Palisades; "
            "alerts never reached 3 zones and were delayed in 5 zones until fire was within 0.5 mi (web summary; "
            "primary report PDF URL not directly cached locally)."
        ),
    },
    "eaton_2025": {
        "display_name": "Eaton Fire 2025 (Altadena / Pasadena, CA)",
        "event_date_local": "2025-01-07",
        "t0_utc": "2025-01-08T02:11:00Z",  # LACoFD/CAL FIRE S02 p.4 18:11 PST
        "sim_start_utc": "2025-01-08T02:15:00Z",  # 18:15 PST (Citygate/first alert period)
        "horizon_s": 12 * 3600,
        "center_ll": (-118.120, 34.185),
        "era5_dates": ("2025-01-07", "2025-01-09"),
        "dem_file": "eaton_2025_dem.npz",
        "vh_default_m": 4.0,  # Foothill chaparral / WUI structure height
        "shelter_anchors_ll": [
            ("Pasadena Central / I-210", -118.145, 34.148),
            ("Pasadena East / I-210 & Sierra Madre", -118.080, 34.148),
            ("South Pasadena / Lake", -118.132, 34.120),
            ("Arcadia / Foothill East", -118.020, 34.145),
            ("Monrovia / I-210 East", -117.995, 34.135),
            ("La Canada Flintridge / I-210 West", -118.200, 34.205),
            ("Glendale / Verdugo", -118.220, 34.160),
            ("Rose Bowl / Brookside", -118.168, 34.161),
        ],
        "corridor_anchors_ll": [
            ("Lake_Ave_south", (-118.1315, 34.2020), (-118.1320, 34.1480), ("lake",), "North Lake Ave from Altadena south to I-210/Pasadena"),
            ("Fair_Oaks_south", (-118.1500, 34.1980), (-118.1500, 34.1480), ("fair oaks",), "North Fair Oaks Ave from Altadena south to Pasadena"),
            ("Lincoln_Ave_south", (-118.1615, 34.2020), (-118.1580, 34.1550), ("lincoln",), "Lincoln Ave from west Altadena south to I-210"),
            ("Allen_Ave_south", (-118.1110, 34.1960), (-118.1115, 34.1480), ("allen",), "Allen Ave from Altadena south to I-210/Pasadena"),
            ("Sierra_Madre_Villa_south", (-118.0805, 34.1780), (-118.0805, 34.1480), ("sierra madre villa",), "Sierra Madre Villa Ave south to I-210"),
            ("Altadena_Dr_east_west", (-118.0950, 34.1780), (-118.1600, 34.1970), ("altadena drive",), "Altadena Dr west from Eaton Canyon toward Lincoln Ave"),
            ("Loma_Alta_Dr", (-118.1130, 34.1950), (-118.1620, 34.2040), ("loma alta",), "Loma Alta Dr westbound across north Altadena"),
            ("Santa_Anita_Ave_south", (-118.0510, 34.1750), (-118.0510, 34.1400), ("santa anita",), "Santa Anita Ave south from Sierra Madre to Arcadia"),
        ],
        "onset_benchmarks": [
            {
                "corridor": "Sierra_Madre_Villa_south",
                "observed_utc": "2025-01-08T03:02:00Z",
                "observed_onset_min_since_start": 47.0,  # 19:02 PST - 18:15 PST
                "source": "FSRI Phase 1 / LASD Altadena L-TAC row 364 (S09, event EAT_E004): multiple 911 calls report evacuating vehicles stuck in heavy traffic at Sierra Madre Villa Ave & New York Dr at 19:02 PST.",
            },
            {
                "corridor": "Loma_Alta_Dr",
                "observed_utc": "2025-01-08T05:03:00Z",
                "observed_onset_min_since_start": 168.0,  # 21:03 PST
                "source": "FSRI Phase 1 / LASD Altadena L-TAC row 790 (S09, event EAT_E016): E Loma Alta Dr requested blocked at 21:03 PST due to fast fire spread and crowding.",
            },
            {
                "corridor": "Fair_Oaks_south",
                "observed_utc": "2025-01-08T14:14:00Z",
                "observed_onset_min_since_start": 719.0,  # 06:14 PST Jan 8
                "source": "FSRI Phase 1 (S09, event EAT_E049): fire activity blocked 30** block N Fair Oaks Ave at 06:14 PST Jan 8 (plus McChrystal AAR S05 late west-of-Lake alerts after 03:25 PST Jan 8).",
            },
        ],
        "auditor_note": (
            "CA State Auditor Report 2025-114 (Dec 1, 2026) & McChrystal AAR (S05): 1 evacuation zone never received a WEA "
            "evacuation order; 9 zone groups received WEAs only when fire was inside or within 0.5 mi; earliest DINS-validated "
            "structure fire west of Lake Ave at 00:55 PST Jan 8 (500 E Las Flores Dr, S05 p. 26)."
        ),
    },
}


def parse_utc(s: str) -> datetime:
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def probe_pems_d7() -> dict[str, Any]:
    try:
        code, body, final_url = http_get_bytes(PEMS_D7_URL, timeout_s=15.0)
        txt = body.decode("utf-8", errors="ignore")
        has_2025 = "20250107" in txt or "2025_01_07" in txt
        return {
            "url": PEMS_D7_URL,
            "final_url": final_url,
            "http_status": code,
            "historical_2025_01_07_available": has_2025,
            "note": "Transitional PeMS D7 public feed lists rolling current-day files only; historical 2025-01-07..08 archive logged in NEEDS.md."
            if not has_2025 else "Historical 2025-01-07 file detected.",
        }
    except Exception as exc:
        return {"url": PEMS_D7_URL, "http_status": None, "historical_2025_01_07_available": False, "error": str(exc)[:160]}


class ERA5WindLookup:
    def __init__(self, era5_json: dict[str, Any]) -> None:
        h = era5_json["hourly"]
        self.times = np.array([parse_utc(t).timestamp() for t in h["time"]], dtype=float)
        ws_unit = (era5_json.get("hourly_units") or {}).get("wind_speed_10m", "ms")
        scale = (1.0 / 3.6) if "km" in ws_unit.lower() else 1.0
        self.ws = np.array([float(x) * scale if x is not None else 0.0 for x in h["wind_speed_10m"]], dtype=float)
        wg_raw = h.get("wind_gusts_10m")
        if wg_raw is not None:
            self.wg = np.array([float(x) * scale if x is not None else 0.0 for x in wg_raw], dtype=float)
        else:
            self.wg = self.ws * 1.5
        self.wd = np.array([float(x) if x is not None else 45.0 for x in h["wind_direction_10m"]], dtype=float)

    def at(self, t_utc_s: float, *, use_gust: bool = True) -> tuple[float, float]:
        idx = int(np.searchsorted(self.times, t_utc_s, side="right")) - 1
        idx = max(0, min(len(self.times) - 1, idx))
        speed = float(self.wg[idx] if use_gust else self.ws[idx])
        return max(0.0, speed), float(self.wd[idx] % 360.0)


def run_fire(fire_id: str) -> None:
    t_start = time.perf_counter()
    spec = FIRE_SPECS[fire_id]
    print(f"[Stage 2] Starting {fire_id}...")
    fire_dir = WFGRL_ROOT / "fires" / fire_id
    graph_gz = WFGRL_ROOT / "scratch" / fire_id / "graph.json.gz"
    out_data_dir = DATA_EXP9 / fire_id
    out_data_dir.mkdir(parents=True, exist_ok=True)

    # 1. Load graph metadata & SHA-256 provenance (read-only)
    raw_g = load_graph_json_any(graph_gz)
    graph_gz_sha = sha256_file(graph_gz)
    roads_meta = json.loads((fire_dir / "roads.json").read_text(encoding="utf-8"))
    save_json(out_data_dir / "osm_graph_provenance.json", {
        "read_only_path": str(graph_gz),
        "graph_gz_sha256": graph_gz_sha,
        "roads_json": roads_meta,
    })

    # 2. Load communities (2020 Census blocks) & fetch real ACS 2020-2024 + 2020 Decennial tract counts
    comm_coords: dict[str, tuple[float, float, str]] = {}
    with open(fire_dir / "inputs/communities.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            comm_coords[r["comm_id"]] = (float(r["lon"]), float(r["lat"]), r.get("place", ""))

    # Load communities_entry.csv (status + entry graph node index)
    raw_entries: list[dict[str, Any]] = []
    with open(fire_dir / "out/communities_entry.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cid = r["comm_id"]
            if cid not in comm_coords:
                continue
            lon, lat, place = comm_coords[cid]
            node_idx = int(r["node"])
            if 0 <= node_idx < len(raw_g["nodes"]):
                raw_entries.append({
                    "id": cid,
                    "lon": lon,
                    "lat": lat,
                    "place": place,
                    "status": r["status"],
                    "block_pop_2020": float(r["pop"]),
                    "node_idx": node_idx,
                })

    print(f"  Loaded {len(raw_entries)} Census block entries (block 2020 pop={sum(e['block_pop_2020'] for e in raw_entries):.0f}); fetching LA County ACS + TIGER...")
    demo = load_or_build_la_fire_demographics(fire_id, raw_entries, cache_dir=out_data_dir)
    mapping = demo["mapping_acs"]
    totals = mapping["totals"]
    po = mapping["per_origin"]
    block_pop_total = sum(e["block_pop_2020"] for e in raw_entries)
    print(f"  ACS matched {mapping['n_origins_matched']}/{mapping['n_origins_input']} blocks across "
          f"{mapping['n_occupied_tracts']} tracts; ACS pop={totals['pop_total']:.0f}, "
          f"65+={totals['elderly_65_plus']:.0f}, disab={totals['disability_pop']:.0f}, "
          f"zv={totals['zero_vehicle_households']:.0f}/{totals['occupied_households']:.0f}, "
          f"cons_err={totals['conservation_rel_err']:.2e}")

    # 3. Fetch real Open-Meteo ERA5 wind + gusts (m/s) & probe PeMS D7
    era5_res = fetch_open_meteo_era5(
        lat=spec["center_ll"][1],
        lon=spec["center_ll"][0],
        start_date=spec["era5_dates"][0],
        end_date=spec["era5_dates"][1],
        cache_path=out_data_dir / "era5_hourly.json",
        timezone_str="UTC",
    )
    wind = ERA5WindLookup(era5_res["data"])
    pems_d7 = probe_pems_d7()
    dem = load_dem_npz(DEM_ROOT / spec["dem_file"])
    print(f"  ERA5 max gust={float(wind.wg.max()):.1f} m/s, max sustained={float(wind.ws.max()):.1f} m/s; "
          f"PeMS D7 hist_2025={pems_d7.get('historical_2025_01_07_available')}")

    # 4. Build fire arrival per 375 m cell relative to sim_start_utc
    t0_dt = parse_utc(spec["t0_utc"])
    sim_dt = parse_utc(spec["sim_start_utc"])
    offset_s = (sim_dt - t0_dt).total_seconds()
    H = int(spec["horizon_s"])
    cell_close_s: dict[int, int] = {}
    cb_rows: list[dict[str, Any]] = []
    with open(fire_dir / "out/cell_bounds.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            cb_rows.append(r)
            cid = int(r["cell"])
            if r["E_s"]:
                sec = math.ceil(float(r["E_s"]) - offset_s)
                if sec <= H:
                    cell_close_s[cid] = max(0, sec)

    # Deduplicate entries by graph node index (summing population so zero mass is lost!)
    node_acs_pop: dict[int, float] = defaultdict(float)
    node_acs_r65: dict[int, float] = defaultdict(float)
    node_acs_dis: dict[int, float] = defaultdict(float)
    node_acs_zv: dict[int, float] = defaultdict(float)
    node_acs_dem: dict[int, int] = defaultdict(int)
    node_blk_pop: dict[int, float] = defaultdict(float)
    node_block_count: dict[int, int] = defaultdict(int)
    node_rep: dict[int, dict[str, Any]] = {}
    for e in raw_entries:
        nid = e["node_idx"]
        row = po.get(e["id"])
        if row is not None:
            node_acs_pop[nid] += float(row["pop_total"])
            node_acs_r65[nid] += float(row["elderly_65_plus"])
            node_acs_dis[nid] += float(row["disability_pop"])
            node_acs_zv[nid] += float(row["zero_vehicle_households"])
            node_acs_dem[nid] += int(row["demand_residents"])
        node_blk_pop[nid] += float(e["block_pop_2020"])
        node_block_count[nid] += 1
        if nid not in node_rep:
            node_rep[nid] = e

    # Build base DynamicGraph first without shelters so we can snap shelter anchors
    origin_nodes = sorted(node_rep.keys())
    g_tmp, _, node_xy, node_cell = build_dynamic_graph_from_json(raw_g, H=H, cell_close_s=cell_close_s)
    shelter_nodes: list[int] = []
    shelter_meta: dict[int, ShelterMeta] = {}
    for sname, slon, slat in spec["shelter_anchors_ll"]:
        sx, sy = TO_UTM11.transform(slon, slat)
        sn = nearest_node_xy(node_xy, (sx, sy))
        if sn in shelter_meta:
            continue
        bs = cell_close_s.get(node_cell[sn])
        shelter_nodes.append(sn)
        shelter_meta[sn] = ShelterMeta(
            node=sn, shelter_id=f"sh_{len(shelter_meta)}", name=sname, capacity=500,
            lonlat=TO_LL11.transform(*node_xy[sn]), xy=node_xy[sn], fire_arrival_s=bs,
        )
    safe_shelters = [sn for sn in shelter_nodes if shelter_meta[sn].fire_arrival_s is None or shelter_meta[sn].fire_arrival_s > DWELL_SHELTER_S]

    g, _, node_xy, node_cell = build_dynamic_graph_from_json(
        raw_g, H=H, cell_close_s=cell_close_s, origin_nodes=origin_nodes, shelter_nodes=safe_shelters
    )

    village_meta_real: dict[int, VillageMeta] = {}
    village_meta_proxy: dict[int, VillageMeta] = {}
    for nid in origin_nodes:
        rep = node_rep[nid]
        bv = cell_close_s.get(node_cell[nid])
        xy = node_xy[nid]
        ll = TO_LL11.transform(*xy)
        r_pop = float(node_acs_pop[nid])
        r_r65 = float(node_acs_r65[nid])
        r_dem = max(2, min(60, int(node_acs_dem[nid]))) if r_pop > 0 else 0
        village_meta_real[nid] = VillageMeta(
            node=nid, place_id=f"n_{nid}", name=f"{rep['place']} [{nid}]", area=rep["place"],
            demand_residents=r_dem, pop_total=round(r_pop, 4), residents65=round(r_r65, 4),
            vulnerable=False, lonlat=(float(ll[0]), float(ll[1])), xy=xy, fire_arrival_s=bv,
        )
        p_dem = 8 + 4 * (nid % 3)
        village_meta_proxy[nid] = VillageMeta(
            node=nid, place_id=f"n_{nid}", name=f"{rep['place']} [{nid}]", area=rep["place"],
            demand_residents=p_dem, pop_total=180.0, residents65=45.0,
            vulnerable=False, lonlat=(float(ll[0]), float(ll[1])), xy=xy, fire_arrival_s=bv,
        )

    # Verify exact conservation after deduplicating blocks onto entry nodes
    dedup_pop = sum(node_acs_pop.values())
    cons_err = abs(dedup_pop - totals["tract_sum_pop_total"]) / max(1.0, totals["tract_sum_pop_total"])
    assert cons_err < 1e-12, f"Conservation error after node aggregation: {cons_err}"

    staging = safe_shelters[:2] if len(safe_shelters) >= 2 else safe_shelters
    task = RoundTripTask(
        depot=staging[0], villages=origin_nodes, tau_load=600, depot_ready_t=0, shelters=safe_shelters
    )
    snap_real = RealSnapshot(
        event=fire_id, snapshot_id=f"{fire_id}_t0", issue_label=spec["sim_start_utc"],
        data_source="osm_wfgrl_cell_bounds", graph=g, task=task,
        staging_depots=staging, staging_names={s: shelter_meta[s].name for s in staging},
        village_meta=village_meta_real, shelter_meta=shelter_meta,
        fire_head_xy=TO_UTM11.transform(*spec["center_ll"]),
        human_review_required=True,
        human_review_reason="Extreme Santa Ana wind-driven WUI run; reconstructed timing.",
    )
    snap_proxy = RealSnapshot(
        event=fire_id, snapshot_id=f"{fire_id}_proxy", issue_label=spec["sim_start_utc"],
        data_source="osm_wfgrl_cell_bounds", graph=g, task=task,
        staging_depots=staging, staging_names={s: shelter_meta[s].name for s in staging},
        village_meta=village_meta_proxy, shelter_meta=shelter_meta,
        fire_head_xy=TO_UTM11.transform(*spec["center_ll"]),
        human_review_required=True,
        human_review_reason="Flat proxy baseline.",
    )

    # 5. Resolve corridors
    corridor_paths: dict[str, list[int]] = {}
    corr_meta: dict[str, dict[str, Any]] = {}
    for cname, (lon1, lat1), (lon2, lat2), prefs, desc in spec["corridor_anchors_ll"]:
        s_n = nearest_node_xy(node_xy, TO_UTM11.transform(lon1, lat1))
        d_n = nearest_node_xy(node_xy, TO_UTM11.transform(lon2, lat2))
        edges, tf, lm = shortest_free_path(g, s_n, d_n, preferred_name_substrs=prefs, off_name_penalty=2.5)
        corridor_paths[cname] = edges
        corr_meta[cname] = {
            "description": desc, "src_node": s_n, "dst_node": d_n,
            "n_edges": len(edges), "length_km": round(lm / 1000.0, 3),
            "free_flow_min": round(tf / 60.0, 2),
        }

    # 6. CTM calibration sweep (parallel) + proxy baseline + block-2020 sensitivity
    proxy_vpop = {nid: 180.0 for nid in origin_nodes}
    real_vpop = {nid: float(node_acs_pop[nid]) for nid in origin_nodes}
    blk_vpop = {nid: float(node_blk_pop[nid]) for nid in origin_nodes if node_blk_pop[nid] > 0}

    print(f"  Running proxy baseline CTM ({len(origin_nodes)} unique origin nodes, {len(safe_shelters)} shelters)...")
    proxy_run = run_ctm_calibration_sweep(
        snap_proxy, proxy_vpop, corridor_paths, t_mob_grid=(3600,), occ_grid=(2.2,), max_workers=1
    )[0]
    proxy_run["onset_score"] = score_onset_benchmarks(proxy_run["corridors"], spec["onset_benchmarks"])

    print(f"  Running 12-point parallel CTM calibration sweep (real ACS 2020-2024 tract pop={dedup_pop:.0f})...")
    sweep_real = run_ctm_calibration_sweep(
        snap_real, real_vpop, corridor_paths, t_mob_grid=T_MOB_GRID_S, occ_grid=OCCUPANCY_GRID
    )
    for r in sweep_real:
        r["onset_score"] = score_onset_benchmarks(r["corridors"], spec["onset_benchmarks"])

    print(f"  Running Census 2020 block-level sensitivity (pop={block_pop_total:.0f}) at default (3600, 2.2)...")
    blk_run = run_ctm_calibration_sweep(
        snap_real, blk_vpop, corridor_paths, t_mob_grid=(3600,), occ_grid=(2.2,), max_workers=1
    )[0]
    blk_run["onset_score"] = score_onset_benchmarks(blk_run["corridors"], spec["onset_benchmarks"])

    def _pick_best(rows_sw: list[dict[str, Any]]) -> dict[str, Any]:
        return min(
            rows_sw,
            key=lambda r: (
                -int(r["onset_score"]["n_matched"]),
                r["onset_score"]["rmse_min"] if r["onset_score"]["rmse_min"] is not None else 1e9,
                r["onset_score"]["mae_min"] if r["onset_score"]["mae_min"] is not None else 1e9,
                abs(r["t_mob_s"] - 3600) + 1000 * abs(r["occupancy"] - 2.2),
            ),
        )

    best = _pick_best(sweep_real)
    print(f"  Proxy: veh={proxy_run['total_demand_vehicles']:.0f}, peak_q={proxy_run['peak_network_queue_vehicles']:.0f}, "
          f"onset matched={proxy_run['onset_score']['n_matched']}/{len(spec['onset_benchmarks'])} "
          f"RMSE={proxy_run['onset_score']['rmse_min']} MAE={proxy_run['onset_score']['mae_min']}")
    print(f"  Real ACS best (t_mob={best['t_mob_s']}, occ={best['occupancy']}): veh={best['total_demand_vehicles']:.0f}, "
          f"peak_q={best['peak_network_queue_vehicles']:.0f}, "
          f"onset matched={best['onset_score']['n_matched']}/{len(spec['onset_benchmarks'])} "
          f"RMSE={best['onset_score']['rmse_min']} MAE={best['onset_score']['mae_min']}")

    # 7. Fleet rescue comparison (F=4, C_van=8, tau_load=600) — restrict target_villages to threatened/reached subset <= 250 closest to fire if huge? No, solve_fleet_schedule_td handles ~400-800 nodes in ~2 s!
    print("  Running fleet rescue comparison (F=4, C_van=8, tau_load=600)...")
    fcfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    _, fl_proxy = run_single_ctm_with_fleet(snap_proxy, proxy_vpop, t_mob_s=3600, occupancy=2.2, fleet_cfg=fcfg)
    _, fl_real_cong = run_single_ctm_with_fleet(
        snap_proxy, real_vpop, t_mob_s=best["t_mob_s"], occupancy=best["occupancy"], fleet_cfg=fcfg
    )
    _, fl_real_joint = run_single_ctm_with_fleet(
        snap_real, real_vpop, t_mob_s=best["t_mob_s"], occupancy=best["occupancy"], fleet_cfg=fcfg
    )
    print(f"  Fleet proxy={fl_proxy['residents_transported']} ({fl_proxy['fleet_wall_s']}s) | "
          f"real_cong={fl_real_cong['residents_transported']} | "
          f"real_joint={fl_real_joint['residents_transported']}/{fl_real_joint['total_demand_residents']}")

    # 8. PASS-4 v3 Legacy vs. G4 comparison
    print("  Running PASS-4 v3 Legacy vs. G4 comparison...")
    fire_pts_xy: list[tuple[float, float]] = []
    fire_pts_t: list[float] = []
    fire_pts_r: list[float] = []
    fire_pts_e: list[float] = []
    t_sim_epoch = sim_dt.timestamp()
    t0_epoch = t0_dt.timestamp()

    # Load VIIRS detections within [t0 - 1h, t0 + 36h]
    with open(fire_dir / "inputs/detections.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            dt = parse_utc(r["acq_utc"]).timestamp()
            if t0_epoch - 3600 <= dt <= t0_epoch + 36 * 3600:
                lo, la = float(r["lon"]), float(r["lat"])
                x, y = TO_UTM11.transform(lo, la)
                el, _ = dem_elev_slope_ll(dem, lo, la)
                fire_pts_xy.append((x, y))
                fire_pts_t.append(dt)
                fire_pts_r.append(187.5)
                fire_pts_e.append(el if el is not None else float("nan"))

    # Add confirmed cell_bounds upper bounds U_s (375 m cells confirmed burned by U_s)
    for r in cb_rows:
        if r["U_s"]:
            us = float(r["U_s"])
            if 0 <= us <= 36 * 3600:
                cx, cy = float(r["cx"]), float(r["cy"])
                lo, la = TO_LL11.transform(cx, cy)
                el, _ = dem_elev_slope_ll(dem, lo, la)
                fire_pts_xy.append((cx, cy))
                fire_pts_t.append(t0_epoch + us)
                fire_pts_r.append(187.5)
                fire_pts_e.append(el if el is not None else float("nan"))

    # Also add confirmed agency report points if present (e.g. Eaton FSRI 633 points)
    pts_csv = fire_dir / "inputs/points.csv"
    if pts_csv.exists():
        with open(pts_csv, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                tcol = r.get("t_utc") or r.get("time_utc") or ""
                if tcol and r.get("lon") and r.get("lat"):
                    try:
                        dt = parse_utc(tcol).timestamp()
                    except Exception:
                        continue
                    if t0_epoch - 600 <= dt <= t0_epoch + 36 * 3600:
                        lo, la = float(r["lon"]), float(r["lat"])
                        x, y = TO_UTM11.transform(lo, la)
                        el, _ = dem_elev_slope_ll(dem, lo, la)
                        fire_pts_xy.append((x, y))
                        fire_pts_t.append(dt)
                        fire_pts_r.append(100.0)
                        fire_pts_e.append(el if el is not None else float("nan"))

    f_xy_all = np.asarray(fire_pts_xy, dtype=float) if fire_pts_xy else np.zeros((0, 2))
    f_t_all = np.asarray(fire_pts_t, dtype=float)
    f_r_all = np.asarray(fire_pts_r, dtype=float)
    f_e_all = np.asarray(fire_pts_e, dtype=float)
    print(f"  Fire observations loaded for PASS-4: {len(f_t_all)} points (VIIRS + cell_bounds U_s + report points)")

    # Sample up to 6 evenly spaced nodes per corridor across 15-min ticks over first 12 h
    sample_pts: list[tuple[str, float, float, float | None, float]] = []
    for cname, edges in corridor_paths.items():
        if not edges:
            continue
        idxs = sorted(set(int(round(i)) for i in np.linspace(0, len(edges) - 1, min(6, len(edges)))))
        for ei in idxs:
            e = edges[ei]
            u, v = g.tail[e], g.head[e]
            mx, my = 0.5 * (node_xy[u][0] + node_xy[v][0]), 0.5 * (node_xy[u][1] + node_xy[v][1])
            lo, la = TO_LL11.transform(mx, my)
            el, slp = dem_elev_slope_ll(dem, lo, la)
            sample_pts.append((cname, mx, my, el, slp))

    def _eval_grid(vh_m: float) -> dict[str, Any]:
        cfg = PASS4V3Config(vh_default_m=vh_m, use_slope_wind=True)
        recs: list[dict[str, Any]] = []
        # Every 30 min across 12 h = 24 ticks * ~48 points = ~1,152 segment-timestamps
        for tick_s in range(900, H + 1, 1800):
            t_ev = t_sim_epoch + tick_s
            mask = (f_t_all <= t_ev) & ((t_ev - f_t_all) <= cfg.flaming_residence_s + cfg.debris_clearance_s)
            ws, wd = wind.at(t_ev, use_gust=True)
            if not np.any(mask):
                continue
            front = propagate_fire_front_upstream(
                f_xy_all[mask], f_t_all[mask], t_ev, mode="wind_ellipse",
                fire_radius_m=f_r_all[mask], fire_elev_m=f_e_all[mask],
                wind_mps=ws, wind_from_deg=wd,
                flaming_residence_s=cfg.flaming_residence_s, use_burnout=cfg.use_burnout,
            )
            for cname, mx, my, el, slp in sample_pts:
                for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG):
                    el_res = evaluate_pass4_v3_mode(
                        (mx, my), t_ev, front, mode="legacy",
                        wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                        road_elev_m=el, road_slope_pct=slp, base_cfg=cfg,
                    )
                    eg_res = evaluate_pass4_v3_mode(
                        (mx, my), t_ev, front, mode="g4",
                        wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                        road_elev_m=el, road_slope_pct=slp, base_cfg=cfg,
                    )
                    recs.append({
                        "corridor": cname, "tick_min": tick_s // 60,
                        "vehicle_class": vc.name,
                        "legacy_blocked": el_res.blocked, "legacy_p_passable": el_res.p_passable,
                        "legacy_human_review": el_res.requires_human_review,
                        "g4_blocked": eg_res.blocked, "g4_p_passable": eg_res.p_passable,
                        "g4_human_review": eg_res.requires_human_review,
                    })
        return summarize_pass4_pair(recs)

    p4_vh4 = _eval_grid(spec["vh_default_m"])
    p4_vh15 = _eval_grid(15.0)

    # Also evaluate documented placed ROAD_BLOCKED events
    ev_recs: list[dict[str, Any]] = []
    ev_details: list[dict[str, Any]] = []
    cfg4 = PASS4V3Config(vh_default_m=spec["vh_default_m"], use_slope_wind=True)
    with open(fire_dir / "inputs/events.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["type"] != "ROAD_BLOCKED" or not (r.get("lon") and r.get("lat") and r.get("t_utc")):
                continue
            try:
                t_ev = parse_utc(r["t_utc"]).timestamp()
            except Exception:
                continue
            if t_ev > t0_epoch + 36 * 3600:
                continue
            lo, la = float(r["lon"]), float(r["lat"])
            x, y = TO_UTM11.transform(lo, la)
            el, slp = dem_elev_slope_ll(dem, lo, la)
            ws, wd = wind.at(t_ev, use_gust=True)
            mask = (f_t_all <= t_ev) & ((t_ev - f_t_all) <= cfg4.flaming_residence_s + cfg4.debris_clearance_s)
            if np.any(mask):
                front = propagate_fire_front_upstream(
                    f_xy_all[mask], f_t_all[mask], t_ev, mode="wind_ellipse",
                    fire_radius_m=f_r_all[mask], fire_elev_m=f_e_all[mask],
                    wind_mps=ws, wind_from_deg=wd,
                    flaming_residence_s=cfg4.flaming_residence_s, use_burnout=cfg4.use_burnout,
                )
            else:
                front = propagate_fire_front_upstream(
                    np.zeros((0, 2), dtype=float), np.zeros((0,), dtype=float), t_ev,
                    mode="wind_ellipse", fire_radius_m=np.zeros((0,), dtype=float),
                    wind_mps=ws, wind_from_deg=wd,
                    flaming_residence_s=cfg4.flaming_residence_s, use_burnout=cfg4.use_burnout,
                )
            ev_row = {
                "event_id": r["event_id"], "t_utc": r["t_utc"],
                "cause_fire": r["cause_fire"], "place_text": r["place_text"],
                "n_causal_fire_obs": int(np.sum(mask)),
            }
            for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG):
                el_res = evaluate_pass4_v3_mode(
                    (x, y), t_ev, front, mode="legacy", wind_mps=ws, wind_from_deg=wd,
                    vehicle_class=vc, road_elev_m=el, road_slope_pct=slp, base_cfg=cfg4,
                )
                eg_res = evaluate_pass4_v3_mode(
                    (x, y), t_ev, front, mode="g4", wind_mps=ws, wind_from_deg=wd,
                    vehicle_class=vc, road_elev_m=el, road_slope_pct=slp, base_cfg=cfg4,
                )
                ev_row[f"{vc.name}_legacy_blocked"] = el_res.blocked
                ev_row[f"{vc.name}_g4_blocked"] = eg_res.blocked
                ev_row[f"{vc.name}_g4_p"] = round(eg_res.p_passable, 4)
                ev_recs.append({
                    "event_id": r["event_id"], "vehicle_class": vc.name,
                    "label_blocked": (r["cause_fire"] == "yes"),
                    "legacy_blocked": el_res.blocked, "legacy_p_passable": el_res.p_passable,
                    "legacy_human_review": el_res.requires_human_review,
                    "g4_blocked": eg_res.blocked, "g4_p_passable": eg_res.p_passable,
                    "g4_human_review": eg_res.requires_human_review,
                })
            ev_details.append(ev_row)

    print(f"  PASS-4 corridor grid (vh={spec['vh_default_m']}m) CIV: "
          f"leg={p4_vh4['legacy'].get('CIV',{}).get('blocked_count')}/{p4_vh4['legacy'].get('CIV',{}).get('n_eval')} | "
          f"g4={p4_vh4['g4_physical'].get('CIV',{}).get('blocked_count')}/{p4_vh4['g4_physical'].get('CIV',{}).get('n_eval')} "
          f"(O->B={p4_vh4['deltas'].get('CIV',{}).get('flips_open_to_blocked')}, "
          f"avoid={p4_vh4['g4_physical'].get('CIV',{}).get('avoid_band_050_070_count')})")

    all_runs = [proxy_run, blk_run] + sweep_real
    max_mass_err = max(float(r["max_mass_conservation_rel_err"]) for r in all_runs)
    all_fifo = all(bool(r["strict_fifo_ok"]) for r in all_runs)

    def _compact(rows_sw: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for r in rows_sw:
            is_best = (r["t_mob_s"] == best["t_mob_s"] and r["occupancy"] == best["occupancy"])
            rc = {k: v for k, v in r.items() if k != "corridors"}
            rc["corridors"] = {
                cn: ({ck: cv for ck, cv in cv_d.items() if is_best or ck != "series_15m"})
                for cn, cv_d in r["corridors"].items()
            }
            out.append(rc)
        return out

    summary = {
        "schema_version": "exp9.v1",
        "fire_id": fire_id,
        "display_name": spec["display_name"],
        "region": "CA",
        "event_date_local": spec["event_date_local"],
        "local_tz": "America/Los_Angeles (PST, UTC-8)",
        "generated_utc": utc_now_iso(),
        "wall_s": round(time.perf_counter() - t_start, 2),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "data_provenance": {
            "real_inputs": [
                demo["acs_source"],
                "US Census Bureau 2020 Decennial POP100/HU100 (TIGERweb) + Cartographic Boundary tract polygons (cb_2020_06_tract_500k.zip)",
                "US Census 2020 block-level communities.csv counts (read-only wfg-road-lost-first)",
                f"OpenStreetMap LA County road graph ({len(raw_g['nodes'])} nodes, {len(raw_g['edges'])} edges; sha256={graph_gz_sha[:16]}...)",
                "Open-Meteo ERA5 hourly 10 m wind speed, direction, and gusts (m/s)",
                f"Copernicus DEM GLO-30 (~90 m, {spec['dem_file']}, read-only)",
                f"VIIRS S-NPP/NOAA-20 detections + FIRIS/NIFC/FSRI cell_bounds.csv ({len(f_t_all)} causal fire obs)",
                "Documented ROAD_BLOCKED events from LAFD/LAPD AAR (Oct 2025), McChrystal LA County AAR, Citygate, and FSRI Phase 1 (events.csv)",
                "CA State Auditor Report 2025-114 (Dec 1, 2026) evacuation alert timeline summary",
            ],
            "proxy_or_modeled_inputs": [
                "Equal within-tract split of ACS 2020-2024 tract counts across matched Census 2020 blocks (exact tract conservation); block-level 2020 POP100 also run as sensitivity",
                "Assisted-pickup resident demand parameterized from real zero-vehicle rate, 65+ count, and disability count",
                "Synthetic exterior safe-zone shelter anchors placed >= 5 km outside fire perimeter to direct outbound evacuation flow",
                "CTM lane counts, saturation flow, logistic S-curve departures, and 7.5x crawl-speed cap (frozen src/ctm_traffic.py)",
                "ERA5 ~25 km reanalysis gusts (smooth local Santa Ana terrain gusts; no RAWS gauge assimilation)",
            ],
            "gated_or_missing_in_needs": [
                "Caltrans PeMS District 7 historical 2025-01-07..08 5-min raw CSV (transitional public feed is rolling current-day only)",
                "CENSUS_API_KEY for direct api.census.gov JSON endpoint (fetched via official keyless Census Reporter / www2.census.gov)",
                "Quantitative origin-to-destination GPS evacuation travel times for Jan 7, 2025 (no public dataset; only gridlock-onset timestamps are scored)",
            ],
            "probes": {"caltrans_pems_d7": pems_d7},
            "files": [
                f"data_exp9/{fire_id}/{fire_id}_demographics_mapped.json",
                f"data_exp9/{fire_id}/{fire_id}_la_acs_tracts.json",
                f"data_exp9/{fire_id}/{fire_id}_la_tracts_2020_tigerweb.geojson",
                f"data_exp9/{fire_id}/era5_hourly.json",
                f"data_exp9/{fire_id}/osm_graph_provenance.json",
            ],
        },
        "network_stats": {
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "crs": "EPSG:32611",
            "n_origins": int(len(origin_nodes)),
            "n_blocks_input": int(len(raw_entries)),
            "n_shelters": int(len(safe_shelters)),
            "key_corridors_found": [k for k, v in corridor_paths.items() if v],
            "corridor_geometry": corr_meta,
        },
        "demographics": {
            "source": demo["acs_source"],
            "is_real_data": True,
            "proxy_total_pop": round(float(len(origin_nodes)) * 180.0, 2),
            "real_total_pop": round(float(dedup_pop), 2),
            "census_2020_block_pop_in_footprint": round(float(block_pop_total), 2),
            "elderly_65_plus": round(float(totals["elderly_65_plus"]), 2),
            "disability_pop": round(float(totals["disability_pop"]), 2),
            "zero_vehicle_households": round(float(totals["zero_vehicle_households"]), 2),
            "occupied_households": round(float(totals["occupied_households"]), 2),
            "decennial_2020_occupied_tracts_pop100": int(totals["decennial_pop100"]),
            "conservation_rel_err": float(cons_err),
            "details": {
                "n_blocks_matched": int(mapping["n_origins_matched"]),
                "n_blocks_unmatched": int(mapping["n_origins_unmatched"]),
                "n_nearest_fallbacks": int(len(mapping["nearest_fallbacks"])),
                "n_occupied_tracts": int(mapping["n_occupied_tracts"]),
                "n_unique_entry_nodes": int(len(origin_nodes)),
                "occupied_tracts": mapping["occupied_tracts"],
            },
        },
        "ctm_calibration": {
            "snapshot_label": f"{spec['sim_start_utc']} (H = 12 h)",
            "horizon_s": H,
            "dt_s": CTM_DT_S,
            "knot_step_s": TD_KNOT_STEP_S,
            "max_mass_conservation_rel_err_all": float(max_mass_err),
            "all_strictly_fifo": bool(all_fifo),
            "proxy_baseline": proxy_run,
            "block_2020_sensitivity_default": {
                "total_pop": round(block_pop_total, 2),
                "total_demand_vehicles": blk_run["total_demand_vehicles"],
                "peak_network_queue_vehicles": blk_run["peak_network_queue_vehicles"],
                "max_travel_time_multiplier": blk_run["max_travel_time_multiplier"],
                "max_mass_conservation_rel_err": blk_run["max_mass_conservation_rel_err"],
                "onset_score": blk_run["onset_score"],
            },
            "sweep": _compact(sweep_real),
            "best_config": {
                "t_mob_s": best["t_mob_s"],
                "occupancy": best["occupancy"],
                "total_demand_vehicles": best["total_demand_vehicles"],
                "peak_network_queue_vehicles": best["peak_network_queue_vehicles"],
                "fire_stranded_vehicles": best["fire_stranded_vehicles"],
                "max_travel_time_multiplier": best["max_travel_time_multiplier"],
                "max_mass_conservation_rel_err": best["max_mass_conservation_rel_err"],
                "onset_score": best["onset_score"],
                "travel_time_mae_min": None,
                "travel_time_rmse_min": None,
            },
            "benchmark_metric_type": "aar_gridlock_and_blockage_onset_only",
            "benchmarks": spec["onset_benchmarks"],
            "auditor_2025_114_note": spec["auditor_note"],
        },
        "fleet_comparison": {
            "executed": True,
            "config": {"F": 4, "C_van": 8, "tau_load": 600, "shelter_constrained": False, "K": 0},
            "proxy_ctm": fl_proxy,
            "real_calibrated_ctm_proxy_demand": fl_real_cong,
            "real_calibrated_ctm": fl_real_joint,
            "notes": "Compares uncalibrated proxy CTM against real-ACS calibrated CTM on matched proxy demand and real-ACS demand.",
        },
        "pass4_v3_comparison": {
            "vh_default_m_primary": spec["vh_default_m"],
            "legacy": p4_vh4["legacy"],
            "g4_physical": p4_vh4["g4_physical"],
            "deltas": p4_vh4["deltas"],
            "sensitivity_vh15m": p4_vh15,
            "documented_placed_events_summary": summarize_pass4_pair(ev_recs) if ev_recs else {},
            "by_corridor_or_event": ev_details,
            "notes": (
                f"Primary table evaluates {len(sample_pts)} sampled corridor segments every 30 min across 12 h "
                f"(vh={spec['vh_default_m']} m chaparral/WUI default; vh=15 m timber sensitivity also reported) "
                f"using real Copernicus DEM GLO-30, Open-Meteo ERA5 gusts, and {len(f_t_all)} causal fire observations. "
                "Placed ROAD_BLOCKED events from events.csv are reported separately (note many were traffic/abandoned-vehicle "
                "or downed-tree blocks with cause_fire='no')."
            ),
        },
        "limitations": [
            "No public origin-to-destination GPS evacuation travel-time dataset is available for Jan 7, 2025; only documented gridlock/blockage onset timestamps are scored (travel_time_mae_min=null).",
            "Occupied ACS 2020-2024 tract totals cover full intersecting tracts (some outer blocks sit outside the threatened footprint); exact Census 2020 block-level footprint totals are also run as a sensitivity.",
            "Abandoned-vehicle physical lane obstruction (e.g., Palisades Dr / Sunset Blvd requiring bulldozer clearance) and downed trees/power lines (Eaton) are outside pure hydrodynamic CTM traffic flow.",
            "ERA5 ~25 km wind gusts smooth local canyon/ridge Santa Ana gusts (which locally exceeded 35-40 m/s).",
            "Caltrans PeMS D7 historical 2025-01-07..08 5-min data is not exposed on the public transitional feed (logged in NEEDS.md).",
        ],
    }

    out_path = RESULTS_EXP9 / fire_id / "summary.json"
    save_json(out_path, summary)
    print(f"[Stage 2] Saved {out_path} in {summary['wall_s']} s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fire", required=True, choices=sorted(FIRE_SPECS.keys()))
    args = ap.parse_args()
    run_fire(args.fire)
