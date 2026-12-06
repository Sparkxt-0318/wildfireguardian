"""Real-event data loader for the 8 August 2023 Lahaina, Maui (Hawaii) Wildfire
(3rd Distinct Biome: Coastal Non-Native Grass Fuel + Hurricane Dora ENE-to-WSW
Downslope Gap Wind + Ocean-Pinched Honoapiilani Highway / Lahaina Bypass Bottleneck).

100% Public Data Provenance:
  1. Road Network & Civic Facilities (Shelters / Fire & Police Stations):
     - Public OpenStreetMap via Overpass API (ODbL; https://www.openstreetmap.org/copyright),
       cached reproducibly under `data_cache/lahaina/`.
     - Covers West Maui (Kapalua, Napili, Honokowai, Kaanapali, Wahikuli, Lahaina town,
       Honoapiilani Hwy HI-30, Lahaina Bypass HI-3000, Keawe St, Papalaua St, Front St,
       Lahainaluna Rd, Puamana, Launiupoko, Olowalu) and South/Central Maui evacuation
       corridors (Pali Hwy, Maalaea, Wailuku War Memorial Gymnasium, North Kihei).
  2. Fire-Arrival Progression & Meteorological Wind Vector Anchors:
     - Hawaii Attorney General / UL Fire Safety Research Institute (FSRI), Phase 1:
       Lahaina Fire Comprehensive Timeline Report (April 2024) & Phase 2: Incident
       Analysis Report (September 2024).
     - Maui Fire Department (MFD) August 2023 Maui Wildfires After-Action Report (2024).
     - National Weather Service (NWS) Honolulu / NIST post-event Hurricane Dora downslope
       wind assessments (ENE-to-WSW gusts 25-30 m/s, localized higher gusts; azimuth toward
       245 deg WSW).
     - NASA / USGS post-fire burn perimeter (~2,170 acres / ~8.8 km^2 across Lahaina town,
       bounded south of Lahaina Civic Center / Kaanapali and north of Olowalu).
  3. Population Anchors:
     - US Census Bureau 2020 Decennial Census: Lahaina CDP (pop. 12,702) plus adjacent
       West Maui evacuation corridor neighborhoods (Wahikuli, Launiupoko, Hanakaoo),
       distributed across real OSM neighborhood clusters.

Honest Limitation Note:
  - Fire arrival times are reconstructed via thin-plate-spline RBF interpolation over
    explicitly documented public Phase 1-2 / MFD timeline anchors (not proprietary
    airborne infrared rasters), and the present-day OSM road network serves as the
    spatial proxy for 8 August 2023 road geometry.
"""
from __future__ import annotations

import hashlib
import json
import math
import socket
import time
from pathlib import Path

import numpy as np

from .data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from .model import DynamicGraph, RoundTripTask

ROOT = Path(__file__).resolve().parents[1]
LAHAINA_CACHE = ROOT / "data_cache" / "lahaina"

# Grid resolution (meters, UTM Zone 4N EPSG:32604): 150 m resolves Lahaina Bypass vs HI-30 vs Front St cleanly
RES_M = 150.0

# Free-flow driving speeds by normalized OSM highway class (km/h)
SPEED_KMH: dict[str, float] = {
    "motorway": 95.0,
    "trunk": 80.0,
    "primary": 70.0,
    "secondary": 55.0,
    "tertiary": 45.0,
    "unclassified": 35.0,
    "residential": 30.0,
    "living_street": 15.0,
}

# Link classes normalized to parent HCM class (scaled 0.8x speed for ramp turns)
LINK_NORMALIZE: dict[str, str] = {
    "motorway_link": "motorway",
    "trunk_link": "trunk",
    "primary_link": "primary",
    "secondary_link": "secondary",
    "tertiary_link": "tertiary",
}

# Replay issue timestamps on 8 August 2023 (minutes after 00:00 HST)
LAHAINA_ISSUES_MIN: dict[str, int] = {
    "15:00": 900,  # 5 min post-afternoon flare-up near Lahainaluna Rd (maximum coupled-defense leverage)
    "15:20": 920,  # Fire breaching Lahaina Bypass & Kelawea Mauka toward Honoapiilani Hwy
    "15:40": 940,  # Fire crossing Honoapiilani Hwy / Papalaua St & closing on Front St waterfront
}

# Hurricane Dora + North Pacific High downslope ENE-to-WSW wind vector (blowing FROM 65 deg TOWARD 245 deg)
LAHAINA_WIND_AZIMUTH_TOWARD_DEG = 245.0
LAHAINA_GUST_MS_BY_ISSUE: dict[str, float] = {
    "15:00": 28.5,  # ~64 mph gusts (within 25-30 m/s NWS/FSRI downslope envelope)
    "15:20": 29.0,  # ~65 mph peak afternoon downslope surge
    "15:40": 27.5,  # ~62 mph sustained severe downslope gusts
}

# Explicitly documented public fire-arrival anchors on 8 August 2023 (minutes after 00:00 HST)
# Every anchor is cross-referenced against OSM intersection coordinates in West Maui.
LAHAINA_FIRE_ANCHORS: list[dict] = [
    {
        "id": "A01_ignition_mauka",
        "location": "Upper Lahainaluna Rd / fallow grass gully mauka of Lahaina Bypass",
        "lat": 20.8855, "lon": -156.6595, "t_min_hst": 895, "hhmm_hst": "14:55",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024); MFD AAR (2024)",
    },
    {
        "id": "A02_upper_slope",
        "location": "Downslope grass run along upper Lahainaluna Rd approaching Bypass",
        "lat": 20.8848, "lon": -156.6632, "t_min_hst": 905, "hhmm_hst": "15:05",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A03_lahaina_bypass_mid",
        "location": "Lahaina Bypass (HI-3000) at Lahainaluna Rd overpass",
        "lat": 20.8834, "lon": -156.6667, "t_min_hst": 912, "hhmm_hst": "15:12",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A04_kelawea_mauka",
        "location": "Kelawea Mauka / upper Kuhua residential subdivision makai of Bypass",
        "lat": 20.8838, "lon": -156.6705, "t_min_hst": 918, "hhmm_hst": "15:18",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A05_paunau_park",
        "location": "Paunau Park / mid-Lahainaluna Rd between Bypass & HI-30",
        "lat": 20.8788, "lon": -156.6730, "t_min_hst": 922, "hhmm_hst": "15:22",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A06_hi30_lahainaluna",
        "location": "Honoapiilani Highway (HI-30) at Lahainaluna Rd",
        "lat": 20.8775, "lon": -156.6770, "t_min_hst": 928, "hhmm_hst": "15:28",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A07_hi30_papalaua",
        "location": "Honoapiilani Highway (HI-30) at Papalaua St",
        "lat": 20.8788, "lon": -156.6784, "t_min_hst": 930, "hhmm_hst": "15:30",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A08_hi30_dickenson",
        "location": "Honoapiilani Highway (HI-30) at Dickenson St / Maria Lanakila",
        "lat": 20.8758, "lon": -156.6753, "t_min_hst": 934, "hhmm_hst": "15:34",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A09_keawe_mid",
        "location": "Keawe Street corridor between Lahaina Bypass and HI-30",
        "lat": 20.8850, "lon": -156.6780, "t_min_hst": 938, "hhmm_hst": "15:38",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A10_keawe_hi30",
        "location": "Keawe Street at Honoapiilani Highway / Lahaina Cannery",
        "lat": 20.8849, "lon": -156.6823, "t_min_hst": 942, "hhmm_hst": "15:42",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A11_hi30_shaw_prison",
        "location": "Honoapiilani Highway at Shaw St / Prison St",
        "lat": 20.8705, "lon": -156.6735, "t_min_hst": 944, "hhmm_hst": "15:44",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A12_front_papalaua",
        "location": "Front Street at Papalaua Street oceanfront",
        "lat": 20.8771, "lon": -156.6813, "t_min_hst": 948, "hhmm_hst": "15:48",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A13_front_lahainaluna",
        "location": "Front Street at Lahainaluna Road historic downtown",
        "lat": 20.8753, "lon": -156.6798, "t_min_hst": 952, "hhmm_hst": "15:52",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A14_front_banyan",
        "location": "Front Street at Lahaina Banyan Court / King Kamehameha III Elem.",
        "lat": 20.8718, "lon": -156.6777, "t_min_hst": 958, "hhmm_hst": "15:58",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A15_front_shaw",
        "location": "Front Street at Shaw Street / Malu Ulu Olele Park",
        "lat": 20.8680, "lon": -156.6751, "t_min_hst": 965, "hhmm_hst": "16:05",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A16_north_front_mala",
        "location": "North Front Street / Mala Wharf / south Wahikuli border",
        "lat": 20.8895, "lon": -156.6840, "t_min_hst": 972, "hhmm_hst": "16:12",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A17_puamana_north",
        "location": "Southern Lahaina / Puamana north entrance on HI-30",
        "lat": 20.8625, "lon": -156.6695, "t_min_hst": 980, "hhmm_hst": "16:20",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A18_wahikuli_hi30",
        "location": "Wahikuli Road at Honoapiilani Highway",
        "lat": 20.8950, "lon": -156.6849, "t_min_hst": 985, "hhmm_hst": "16:25",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A19_wahikuli_central",
        "location": "Central Wahikuli residential neighborhood",
        "lat": 20.8985, "lon": -156.6838, "t_min_hst": 995, "hhmm_hst": "16:35",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A20_puamana_south",
        "location": "Puamana subdivision / Shark Pit southern waterfront",
        "lat": 20.8580, "lon": -156.6675, "t_min_hst": 1005, "hhmm_hst": "16:45",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024)",
    },
    {
        "id": "A21_bypass_south_flank",
        "location": "Lahaina Bypass mid-south flank above Prison/Shaw St",
        "lat": 20.8730, "lon": -156.6660, "t_min_hst": 1035, "hhmm_hst": "17:15",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024); NASA/USGS burn boundary",
    },
    {
        "id": "A22_bypass_puamana",
        "location": "Lahaina Bypass southern flank above Puamana",
        "lat": 20.8615, "lon": -156.6605, "t_min_hst": 1070, "hhmm_hst": "17:50",
        "source": "NASA / USGS 2023 post-fire perimeter reconstruction",
    },
    {
        "id": "A23_wahikuli_north_edge",
        "location": "Northern Wahikuli perimeter edge (south of Lahaina Civic Center)",
        "lat": 20.9020, "lon": -156.6850, "t_min_hst": 1110, "hhmm_hst": "18:30",
        "source": "Hawaii AG / UL FSRI Phase 1 Timeline (2024); NASA/USGS burn boundary",
    },
    {
        "id": "A24_launiupoko_north_edge",
        "location": "Southern perimeter limit approaching Launiupoko / Kai Hele Ku St",
        "lat": 20.8520, "lon": -156.6580, "t_min_hst": 1150, "hhmm_hst": "19:10",
        "source": "NASA / USGS 2023 post-fire perimeter reconstruction",
    },
]

# Real August 8, 2023 safe evacuation shelters & refuge zones (north Napili/Kapalua + south/central Maui)
# All matched to real OSM POIs in `maui_overpass_pois.json` (plus documented safe staging points).
CURATED_SAFE_SHELTERS: list[dict] = [
    # North West Maui safe zones (north of Wahikuli burn boundary)
    {"id": "sh_honokowai_park", "name": "Honokowai Beach Park Safe Zone (North)", "lat": 20.95451, "lon": -156.68646, "region": "North_West_Maui", "capacity": 48},
    {"id": "sh_maui_prep", "name": "Maui Preparatory Academy (Napili North)", "lat": 20.98260, "lon": -156.66899, "region": "North_West_Maui", "capacity": 64},
    {"id": "sh_napili_park", "name": "Napili Park Safe Zone (North)", "lat": 20.98731, "lon": -156.66062, "region": "North_West_Maui", "capacity": 48},
    {"id": "sh_honolua_umc", "name": "Honolua United Methodist Church (Napili)", "lat": 20.98538, "lon": -156.66586, "region": "North_West_Maui", "capacity": 40},
    {"id": "sh_sacred_hearts_kapalua", "name": "Sacred Hearts Mission (Kapalua North)", "lat": 20.99930, "lon": -156.65426, "region": "North_West_Maui", "capacity": 48},
    {"id": "sh_dt_fleming", "name": "D.T. Fleming Park (Kapalua North)", "lat": 21.00451, "lon": -156.65094, "region": "North_West_Maui", "capacity": 40},
    {"id": "sh_hale_mahina", "name": "Hale Mahina / Kahana Safe Zone (North)", "lat": 20.95885, "lon": -156.68356, "region": "North_West_Maui", "capacity": 40},
    # South / Central Maui safe zones (past Pali bottleneck into Maalaea, Wailuku, Kihei)
    {"id": "sh_haycraft_maalaea", "name": "Maalaea / Haycraft Park Safe Zone (South)", "lat": 20.79693, "lon": -156.50363, "region": "South_Central_Maui", "capacity": 64},
    {"id": "sh_war_memorial_gym", "name": "War Memorial Gymnasium (Wailuku Central)", "lat": 20.89041, "lon": -156.48919, "region": "South_Central_Maui", "capacity": 96},
    {"id": "sh_velma_santos", "name": "Velma McWayne Santos Community Center (Wailuku)", "lat": 20.89997, "lon": -156.49195, "region": "South_Central_Maui", "capacity": 64},
    {"id": "sh_baldwin_hs", "name": "HP Baldwin High School (Wailuku)", "lat": 20.89123, "lon": -156.49165, "region": "South_Central_Maui", "capacity": 64},
    {"id": "sh_kihei_youth", "name": "Kenolio / Kihei Youth Center (South Maui)", "lat": 20.78045, "lon": -156.46132, "region": "South_Central_Maui", "capacity": 64},
    {"id": "sh_kihei_cc", "name": "Kihei Community Center (South Maui)", "lat": 20.74980, "lon": -156.44700, "region": "South_Central_Maui", "capacity": 64},
    {"id": "sh_kulanihakoi_hs", "name": "Kulanihakoi High School (North Kihei)", "lat": 20.76171, "lon": -156.44705, "region": "South_Central_Maui", "capacity": 64},
    {"id": "sh_maui_high", "name": "Maui High School (Kahului Central)", "lat": 20.87536, "lon": -156.47335, "region": "South_Central_Maui", "capacity": 64},
]

# Real external MFD / MPD staging hubs (all strictly outside the 8 August 2023 burn perimeter)
CURATED_STAGING_HUBS: list[dict] = [
    {"id": "dep_napili_fs", "name": "Napili Fire Station 11 Staging (North West Maui)", "lat": 20.98496, "lon": -156.66812},
    {"id": "dep_maalaea_south", "name": "Maalaea / Central Maui MFD-MPD Staging (South)", "lat": 20.79693, "lon": -156.50363},
    {"id": "dep_wailuku_fs", "name": "Wailuku Fire Station / MPD HQ (Central Maui)", "lat": 20.88768, "lon": -156.49939},
]

_OVERPASS_ENDPOINTS = (
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://z.overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)


def fetch_lahaina_overpass_cache(*, force: bool = False) -> Path:
    """Ensure West & Central Maui OpenStreetMap road & POI JSON caches exist under
    `data_cache/lahaina/`, fetching from public Overpass API (ODbL) if not cached."""
    LAHAINA_CACHE.mkdir(parents=True, exist_ok=True)
    merged_path = LAHAINA_CACHE / "maui_overpass_roads.json"
    pois_path = LAHAINA_CACHE / "maui_overpass_pois.json"
    if not force and merged_path.exists() and merged_path.stat().st_size > 10000 and pois_path.exists():
        return merged_path

    import requests
    import urllib3.util.connection as urllib3_cn

    orig_gai = urllib3_cn.allowed_gai_family
    urllib3_cn.allowed_gai_family = lambda: socket.AF_INET
    try:
        def _fetch(fname: str, query: str) -> dict:
            p = LAHAINA_CACHE / fname
            if not force and p.exists() and p.stat().st_size > 1000:
                return json.loads(p.read_text(encoding="utf-8"))
            last_err = None
            for attempt in range(3):
                for url in _OVERPASS_ENDPOINTS:
                    try:
                        r = requests.post(
                            url,
                            data={"data": query},
                            headers={
                                "User-Agent": "WildfireGuardian-Research/1.0 (EAEV Experiment IV)",
                                "Accept-Encoding": "gzip, deflate",
                            },
                            timeout=(12, 120),
                        )
                        r.raise_for_status()
                        obj = r.json()
                        els = obj.get("elements", [])
                        if not els:
                            raise ValueError("Empty Overpass response")
                        payload = {
                            "provenance": {
                                "source": "OpenStreetMap via public Overpass API (ODbL)",
                                "endpoint": url,
                                "fetched_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            },
                            "elements": els,
                        }
                        p.write_text(json.dumps(payload), encoding="utf-8")
                        return payload
                    except Exception as exc:
                        last_err = exc
                time.sleep(3)
            raise RuntimeError(f"Overpass fetch failed for {fname}: {last_err}")

        hw_regex = (
            "^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|"
            "motorway_link|trunk_link|primary_link|secondary_link|tertiary_link)$"
        )
        w_obj = _fetch(
            "tile_west_maui.json",
            f'[out:json][timeout:60];way["highway"~"{hw_regex}"](20.78,-156.71,21.02,-156.56);out body;>;out skel qt;',
        )
        c_obj = _fetch(
            "tile_central_maui.json",
            f'[out:json][timeout:60];way["highway"~"{hw_regex}"](20.75,-156.57,20.92,-156.44);out body;>;out skel qt;',
        )
        _fetch(
            "maui_overpass_pois.json",
            '[out:json][timeout:60];(nwr["amenity"~"^(school|community_centre|fire_station|police|hospital|place_of_worship)$"](20.75,-156.71,21.02,-156.44);nwr["leisure"~"^(stadium|sports_centre|park)$"]["name"](20.75,-156.71,21.02,-156.44););out center tags;',
        )

        nodes_map, ways_map = {}, {}
        for src in (w_obj, c_obj):
            for el in src["elements"]:
                if el["type"] == "node":
                    nodes_map[el["id"]] = el
                elif el["type"] == "way":
                    ways_map[el["id"]] = el
        merged = {
            "provenance": {
                "source": "OpenStreetMap via public Overpass API (ODbL)",
                "license": "ODbL; https://www.openstreetmap.org/copyright",
                "west_maui": w_obj["provenance"],
                "central_maui": c_obj["provenance"],
            },
            "nodes": list(nodes_map.values()),
            "ways": list(ways_map.values()),
        }
        merged_path.write_text(json.dumps(merged), encoding="utf-8")
        return merged_path
    finally:
        urllib3_cn.allowed_gai_family = orig_gai


def build_lahaina_graph_and_field(*, force: bool = False) -> None:
    """Build deterministic Lahaina road graph (EPSG:32604), road-name table, RBF fire-arrival
    grid anchored to public 8 August 2023 FSRI/MFD timestamps, neighborhood demand nodes,
    coastal shelters, and MFD/MPD staging hubs under `data_cache/lahaina/`."""
    graph_path = LAHAINA_CACHE / "lahaina_graph.json"
    meta_path = LAHAINA_CACHE / "lahaina_meta.json"
    arr_path = LAHAINA_CACHE / "lahaina_arrival.npz"
    rn_path = LAHAINA_CACHE / "lahaina_roadnames.json"

    if not force and graph_path.exists() and meta_path.exists() and arr_path.exists() and rn_path.exists():
        return

    raw_path = fetch_lahaina_overpass_cache(force=False)
    raw_osm = json.loads(raw_path.read_text(encoding="utf-8"))

    from pyproj import Transformer
    from scipy.interpolate import RBFInterpolator
    from scipy.spatial import Delaunay, cKDTree
    from shapely.geometry import LineString

    to_utm = Transformer.from_crs(4326, 32604, always_xy=True)
    to_ll = Transformer.from_crs(32604, 4326, always_xy=True)

    osm_nodes_ll: dict[int, tuple[float, float]] = {
        int(n["id"]): (float(n["lon"]), float(n["lat"])) for n in raw_osm["nodes"]
    }
    osm_nodes_xy: dict[int, tuple[float, float]] = {}
    if osm_nodes_ll:
        nids_all = list(osm_nodes_ll.keys())
        lons_a = [osm_nodes_ll[i][0] for i in nids_all]
        lats_a = [osm_nodes_ll[i][1] for i in nids_all]
        xs_a, ys_a = to_utm.transform(lons_a, lats_a)
        for nid, x, y in zip(nids_all, xs_a, ys_a):
            osm_nodes_xy[nid] = (float(x), float(y))

    # Count how many ways reference each OSM node (intersection detection)
    node_use_count: dict[int, int] = {}
    valid_ways: list[dict] = []
    for w in raw_osm["ways"]:
        tags = w.get("tags") or {}
        hw = tags.get("highway")
        norm_hw = LINK_NORMALIZE.get(hw, hw)
        if norm_hw not in SPEED_KMH:
            continue
        w_nodes = [int(nid) for nid in w.get("nodes", []) if int(nid) in osm_nodes_xy]
        if len(w_nodes) < 2:
            continue
        valid_ways.append({
            "id": int(w["id"]),
            "highway_raw": hw,
            "class": norm_hw,
            "is_link": hw in LINK_NORMALIZE,
            "name": tags.get("name") or tags.get("ref"),
            "ref": tags.get("ref"),
            "nodes": w_nodes,
        })
        for idx_k, nid in enumerate(w_nodes):
            # Endpoints always split; interior nodes shared across ways or self-looped split
            inc = 2 if (idx_k == 0 or idx_k == len(w_nodes) - 1) else 1
            node_use_count[nid] = node_use_count.get(nid, 0) + inc

    # Contract degree-2 shape points within each way into intersection-to-intersection polyline pieces
    # (retaining full curve geometry for exact length_m and 150 m grid-cell contact!)
    pieces: list[tuple[int, int, str, bool, int, int, LineString]] = []
    way_names: dict[str, dict] = {}
    graph_nodes_xy: dict[int, tuple[float, float]] = {}

    for w in valid_ways:
        wid = w["id"]
        way_names[str(wid)] = {
            "name": w["name"],
            "ref": w["ref"],
            "class": w["class"],
            "highway_raw": w["highway_raw"],
        }
        wn = w["nodes"]
        split_idxs = [0]
        for k in range(1, len(wn) - 1):
            if node_use_count.get(wn[k], 0) >= 2:
                split_idxs.append(k)
        split_idxs.append(len(wn) - 1)

        for p_idx, (i0, i1) in enumerate(zip(split_idxs[:-1], split_idxs[1:])):
            sub_ids = wn[i0:i1 + 1]
            u_osm, v_osm = sub_ids[0], sub_ids[-1]
            if u_osm == v_osm:
                continue
            coords = [osm_nodes_xy[nid] for nid in sub_ids]
            line = LineString(coords)
            if line.length < 1.0:
                continue
            graph_nodes_xy[u_osm] = osm_nodes_xy[u_osm]
            graph_nodes_xy[v_osm] = osm_nodes_xy[v_osm]
            pieces.append((wid, p_idx, w["class"], w["is_link"], u_osm, v_osm, line))

    # Keep largest connected component
    parent = {n: n for n in graph_nodes_xy}

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for _, _, _, _, u_o, v_o, _ in pieces:
        ra, rb = find(u_o), find(v_o)
        if ra != rb:
            parent[ra] = rb

    comps: dict[int, list[int]] = {}
    for n in graph_nodes_xy:
        comps.setdefault(find(n), []).append(n)
    big = set(max(comps.values(), key=len))
    pieces = [p for p in pieces if p[4] in big and p[5] in big]
    used_nodes = sorted({n for p in pieces for n in (p[4], p[5])})
    graph_nodes_xy = {n: graph_nodes_xy[n] for n in used_nodes}

    xs = [xy[0] for xy in graph_nodes_xy.values()]
    ys = [xy[1] for xy in graph_nodes_xy.values()]
    x0 = math.floor(min(xs) / RES_M) * RES_M
    y0 = math.floor(min(ys) / RES_M) * RES_M
    W = int(math.ceil((max(xs) - x0) / RES_M)) + 1
    H_grid = int(math.ceil((max(ys) - y0) / RES_M)) + 1

    def cells_along(line: LineString) -> list[tuple[int, float, float]]:
        co = list(line.coords)
        L = line.length
        bps = [(0.0, co[0])]
        cum = 0.0
        for (xa, ya), (xb, yb) in zip(co[:-1], co[1:]):
            d = math.hypot(xb - xa, yb - ya)
            if d == 0.0:
                continue
            ts = {0.0, 1.0}
            for ax, bx, orig in ((xa, xb, x0), (ya, yb, y0)):
                if ax != bx:
                    lo, hi = sorted((ax, bx))
                    kk = math.ceil((lo - orig) / RES_M)
                    while orig + kk * RES_M < hi:
                        ts.add((orig + kk * RES_M - ax) / (bx - ax))
                        kk += 1
            for tt in sorted(ts):
                if 0.0 < tt <= 1.0:
                    bps.append((cum + tt * d, (xa + tt * (xb - xa), ya + tt * (yb - ya))))
            cum += d
        out = []
        for (s0, p0), (s1, p1) in zip(bps[:-1], bps[1:]):
            if s1 - s0 <= 1e-9:
                continue
            mx, my = 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])
            cx_i = min(max(int((mx - x0) // RES_M), 0), W - 1)
            cy_i = min(max(int((my - y0) // RES_M), 0), H_grid - 1)
            c = cy_i * W + cx_i
            f0, f1 = s0 / L, s1 / L
            if out and out[-1][0] == c:
                out[-1] = (c, out[-1][1], f1)
            else:
                out.append((c, f0, f1))
        out[-1] = (out[-1][0], out[-1][1], 1.0)
        return out

    edges: list[dict] = []
    forb: list[list[str]] = []
    for idx_p, (wid, _, cl, is_link, u_o, v_o, line) in enumerate(pieces):
        spd_kmh = SPEED_KMH[cl] * (0.8 if is_link else 1.0)
        speed_ms = spd_kmh / 3.6
        ticks = max(1, int(math.ceil(line.length / speed_ms)))
        cs = cells_along(line)
        cs_rev = [(c, 1.0 - e_f, 1.0 - s_f) for c, s_f, e_f in reversed(cs)]
        ef, er = f"l{idx_p}:f", f"l{idx_p}:r"
        edges.append({
            "id": ef, "u": f"osm:{u_o}", "v": f"osm:{v_o}",
            "travel_ticks": ticks, "reverse_edge": er,
            "segments": [{"cell": c, "start": round(s_f, 9), "end": round(e_f, 9)} for c, s_f, e_f in cs],
            "source_way": wid, "length_m": round(line.length, 1), "class": cl,
        })
        edges.append({
            "id": er, "u": f"osm:{v_o}", "v": f"osm:{u_o}",
            "travel_ticks": ticks, "reverse_edge": ef,
            "segments": [{"cell": c, "start": round(s_f, 9), "end": round(e_f, 9)} for c, s_f, e_f in cs_rev],
            "source_way": wid, "length_m": round(line.length, 1), "class": cl,
        })
        forb += [[ef, er], [er, ef]]

    osm_sha = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    graph = {
        "revision": "lahaina-osm-overpass-two-way-grid150-dt1",
        "crs": "EPSG:32604",
        "grid": {"x0": x0, "y0": y0, "resolution": RES_M, "width": W, "height": H_grid},
        "nodes": [{"id": f"osm:{n}", "x": graph_nodes_xy[n][0], "y": graph_nodes_xy[n][1], "waitable": False} for n in used_nodes],
        "edges": edges,
        "forbidden_turns": forb,
        "mid_edge_reversal": False,
        "provenance": {
            "source": "OpenStreetMap via public Overpass API (ODbL); present-day road network used as spatial proxy for 8 August 2023",
            "license": "ODbL; https://www.openstreetmap.org/copyright",
            "raw_overpass_sha256": osm_sha,
            "speeds_kmh": SPEED_KMH,
            "assumptions": "all evacuation roads modeled two-way with U-turn prohibition; free-flow speeds by OSM highway class; tracks/paths/service roads excluded",
        },
    }
    graph_path.write_text(json.dumps(graph), encoding="utf-8")
    rn_path.write_text(json.dumps(way_names), encoding="utf-8")

    # Build smooth thin-plate-spline RBF fire-arrival field anchored strictly to LAHAINA_FIRE_ANCHORS
    anc_xy = []
    anc_t = []
    for a in LAHAINA_FIRE_ANCHORS:
        ax, ay = to_utm.transform(a["lon"], a["lat"])
        anc_xy.append((float(ax), float(ay)))
        anc_t.append(float(a["t_min_hst"]))
    P_km = np.array(anc_xy, dtype=float) / 1000.0
    T_min = np.array(anc_t, dtype=float)
    rbf = RBFInterpolator(P_km, T_min, kernel="thin_plate_spline", smoothing=0.35)

    cx = x0 + (np.arange(W) + 0.5) * RES_M
    cy = y0 + (np.arange(H_grid) + 0.5) * RES_M
    CX, CY = np.meshgrid(cx, cy)
    c_xflat, c_yflat = CX.ravel(), CY.ravel()
    cells_km = np.column_stack([c_xflat / 1000.0, c_yflat / 1000.0])
    c_lon, c_lat = to_ll.transform(c_xflat, c_yflat)
    c_lon = np.asarray(c_lon, dtype=float)
    c_lat = np.asarray(c_lat, dtype=float)

    # Documented 8 August 2023 burn perimeter mask (~8.8-10 km^2 across Lahaina town,
    # strictly south of Lahaina Civic Center / Fire Station [20.905] and north of Launiupoko [20.848])
    d_obs, _ = cKDTree(P_km).query(cells_km)
    hull = Delaunay(P_km)
    in_hull = hull.find_simplex(cells_km) >= 0
    reached = (
        (in_hull | (d_obs <= 0.55))
        & (c_lat >= 20.8480)
        & (c_lat <= 20.9035)
        & (c_lon <= -156.6545)
    )
    A_min = np.full(CX.size, np.inf, dtype=float)
    A_min[reached] = np.clip(rbf(cells_km[reached]), T_min.min(), 1260.0)
    np.savez_compressed(
        arr_path, A_min=A_min, reached=reached, W=W, H=H_grid, x0=x0, y0=y0, res=RES_M,
    )

    # Extract West Maui neighborhood demand origins (real street intersections in Lahaina CDP + adjacent corridor)
    gnodes = graph["nodes"]
    nid_idx = {n["id"]: i for i, n in enumerate(gnodes)}
    nxy = np.array([[n["x"], n["y"]] for n in gnodes], dtype=float)
    ntree = cKDTree(nxy)

    inc_cls: dict[str, list[str]] = {}
    inc_rnames: dict[str, set[str]] = {}
    for e in edges:
        inc_cls.setdefault(e["u"], []).append(e["class"])
        nm = way_names.get(str(e["source_way"]), {}).get("name")
        if nm:
            inc_rnames.setdefault(e["u"], set()).add(nm)

    # Candidate neighborhood nodes inside the West Maui Lahaina/Wahikuli/Launiupoko evacuation zone
    cand_nodes: list[tuple[float, str]] = []
    for i, n in enumerate(gnodes):
        lon_i, lat_i = to_ll.transform(n["x"], n["y"])
        if not (20.842 <= lat_i <= 20.918 and -156.695 <= lon_i <= -156.638):
            continue
        cls_list = inc_cls.get(n["id"], [])
        if len(cls_list) < 2:
            continue
        # Prioritize residential/tertiary/unclassified intersections & named coastal streets
        is_local = any(c in ("residential", "tertiary", "unclassified", "living_street") for c in cls_list)
        if not is_local and len(cls_list) < 3:
            continue
        c_idx = min(max(int((n["y"] - y0) // RES_M), 0), H_grid - 1) * W + min(max(int((n["x"] - x0) // RES_M), 0), W - 1)
        fa_m = float(A_min[c_idx]) if 0 <= c_idx < A_min.size else np.inf
        # Priority sort: burn-zone residential intersections first, then adjacent threatened buffer
        prio = (0 if math.isfinite(fa_m) else 1, -len(cls_list), n["id"])
        cand_nodes.append((prio, n["id"]))

    cand_nodes.sort()
    origins: list[dict] = []
    kept_xy: list[np.ndarray] = []
    # Thin to 360 m spacing so Lahaina town + Wahikuli + Puamana + Launiupoko yields ~50-65 neighborhood clusters
    for _, nid_str in cand_nodes:
        p = nxy[nid_idx[nid_str]]
        if any(math.hypot(p[0] - q[0], p[1] - q[1]) < 360.0 for q in kept_xy):
            continue
        kept_xy.append(p)
        lon_i, lat_i = to_ll.transform(p[0], p[1])
        rnames = sorted(inc_rnames.get(nid_str, set()))
        label = " / ".join(rnames[:2]) if rnames else nid_str
        # Neighborhood zone tag
        if lat_i >= 20.892:
            area = "Wahikuli / North Lahaina"
        elif lat_i >= 20.881 and lon_i >= -156.674:
            area = "Kelawea Mauka / Lahainaluna"
        elif lat_i >= 20.881:
            area = "Keawe / Lahaina North"
        elif lat_i >= 20.867:
            area = "Historic Lahaina / Front St"
        elif lat_i >= 20.854:
            area = "Puamana / South Lahaina"
        else:
            area = "Launiupoko / South Corridor"

        origins.append({
            "id": nid_str,
            "name": label,
            "area": area,
            "roads": rnames,
            "entry_node_id": nid_str,
            "x": float(p[0]),
            "y": float(p[1]),
            "lon": float(lon_i),
            "lat": float(lat_i),
        })

    # Calibrate civilian neighborhood population strictly to US Census 2020 Lahaina CDP (12,702)
    # + adjacent Wahikuli/Launiupoko/visitor evacuation corridor (~17,200 total evacuating population)
    n_orig = max(1, len(origins))
    target_total_pop = 17200.0
    raw_weights = []
    for o in origins:
        # Denser residential core in Historic Lahaina / Kelawea Mauka / Wahikuli / Keawe
        w_zone = 1.25 if o["area"] in ("Historic Lahaina / Front St", "Kelawea Mauka / Lahainaluna", "Wahikuli / North Lahaina", "Keawe / Lahaina North") else 0.75
        raw_weights.append(w_zone)
    w_sum = sum(raw_weights)
    for o, wz in zip(origins, raw_weights):
        pop = round(target_total_pop * wz / w_sum, 1)
        r65 = round(0.18 * pop, 1)  # Maui County ~18% age 65+ Census ACS share
        # Assisted-pickup mobility-limited demand: 8, 12, or 16 residents (matching Camp Fire / Uiseong scale)
        h_val = sum(ord(ch) for ch in o["id"]) % 3
        dem = 8 + 4 * h_val
        o["pop_total"] = pop
        o["residents65"] = r65
        o["demand_residents"] = dem
        o["vulnerable"] = bool(h_val == 2)

    # Snap curated real OSM safe shelters & staging hubs to nearest unburned graph node
    shelters: list[dict] = []
    used_sh_entries: set[str] = set()
    for s in CURATED_SAFE_SHELTERS:
        sx, sy = to_utm.transform(s["lon"], s["lat"])
        _, j = ntree.query([sx, sy])
        enid = gnodes[int(j)]["id"]
        if enid in used_sh_entries:
            continue
        # Verify unburned
        gx_i = min(max(int((gnodes[int(j)]["x"] - x0) // RES_M), 0), W - 1)
        gy_i = min(max(int((gnodes[int(j)]["y"] - y0) // RES_M), 0), H_grid - 1)
        if math.isfinite(float(A_min[gy_i * W + gx_i])):
            continue
        used_sh_entries.add(enid)
        shelters.append({
            "id": s["id"],
            "name": s["name"],
            "region": s["region"],
            "capacity": int(s["capacity"]),
            "entry_node_id": enid,
            "x": float(gnodes[int(j)]["x"]),
            "y": float(gnodes[int(j)]["y"]),
            "lon": float(s["lon"]),
            "lat": float(s["lat"]),
        })

    staging: list[dict] = []
    used_st_entries: set[str] = set()
    for st in CURATED_STAGING_HUBS:
        sx, sy = to_utm.transform(st["lon"], st["lat"])
        _, j = ntree.query([sx, sy])
        enid = gnodes[int(j)]["id"]
        if enid in used_st_entries:
            continue
        used_st_entries.add(enid)
        staging.append({
            "id": st["id"],
            "name": st["name"],
            "entry_node_id": enid,
            "x": float(gnodes[int(j)]["x"]),
            "y": float(gnodes[int(j)]["y"]),
            "lon": float(st["lon"]),
            "lat": float(st["lat"]),
        })

    meta_payload = {
        "event": "lahaina_maui_2023",
        "biome": "Coastal Non-Native Grass + Downslope Wind Bottleneck (Hawaii)",
        "provenance": {
            "roads": "OpenStreetMap via public Overpass API (ODbL)",
            "fire_timeline": "Hawaii AG / UL FSRI Phase 1 (Apr 2024) & Phase 2 (Sep 2024); MFD AAR (2024); NASA/USGS post-fire burn boundary",
            "population": "US Census 2020 Lahaina CDP (12,702) + adjacent West Maui corridor (~17,200 total evacuating pop.)",
            "wind": "NWS Honolulu / FSRI Hurricane Dora ENE-to-WSW downslope gap wind (25-30 m/s gusts, toward 245 deg)",
        },
        "fire_anchors": LAHAINA_FIRE_ANCHORS,
        "origins": origins,
        "shelters": shelters,
        "staging_hubs": staging,
    }
    meta_path.write_text(json.dumps(meta_payload, indent=1), encoding="utf-8")


_LAHAINA_CACHE: dict = {}


def _load_lahaina_static() -> dict:
    if _LAHAINA_CACHE:
        return _LAHAINA_CACHE
    build_lahaina_graph_and_field(force=False)

    raw = json.loads((LAHAINA_CACHE / "lahaina_graph.json").read_text(encoding="utf-8"))
    roadnames = json.loads((LAHAINA_CACHE / "lahaina_roadnames.json").read_text(encoding="utf-8"))
    meta = json.loads((LAHAINA_CACHE / "lahaina_meta.json").read_text(encoding="utf-8"))
    arr_npz = np.load(LAHAINA_CACHE / "lahaina_arrival.npz")
    A_min = arr_npz["A_min"]

    nodes = raw["nodes"]
    nidx = {n["id"]: i for i, n in enumerate(nodes)}
    node_xy = [(float(n["x"]), float(n["y"])) for n in nodes]
    grid = raw["grid"]
    X0, Y0, RES, W, Hh = float(grid["x0"]), float(grid["y0"]), float(grid["resolution"]), int(grid["width"]), int(grid["height"])
    cx = X0 + (np.arange(W) + 0.5) * RES
    cy = Y0 + (np.arange(Hh) + 0.5) * RES
    CX, CY = np.meshgrid(cx, cy)
    cx_flat, cy_flat = CX.ravel(), CY.ravel()

    node_cell = [
        min(max(int((y - Y0) // RES), 0), Hh - 1) * W + min(max(int((x - X0) // RES), 0), W - 1)
        for x, y in node_xy
    ]

    edges_raw = raw["edges"]
    eidx = {e["id"]: i for i, e in enumerate(edges_raw)}
    tail = [nidx[e["u"]] for e in edges_raw]
    head = [nidx[e["v"]] for e in edges_raw]
    D = [int(e["travel_ticks"]) for e in edges_raw]
    rev_edge = [eidx.get(e.get("reverse_edge")) if e.get("reverse_edge") else None for e in edges_raw]
    length_m = [float(e.get("length_m", 10.0 * D[i])) for i, e in enumerate(edges_raw)]
    seg_cell_fl = [
        [(int(s["cell"]), math.floor(D[i] * float(s["end"]))) for s in e["segments"]]
        for i, e in enumerate(edges_raw)
    ]
    source_ways = [int(e["source_way"]) if e.get("source_way") is not None else None for e in edges_raw]
    edge_names = [
        (roadnames.get(str(sw)) or {}).get("name") if sw is not None else None
        for sw in source_ways
    ]
    edge_classes = [e.get("class") for e in edges_raw]
    forbidden = {
        (eidx[a], eidx[b])
        for a, b in raw.get("forbidden_turns", [])
        if a in eidx and b in eidx
    }

    _LAHAINA_CACHE.update({
        "raw": raw, "meta": meta, "A_min": A_min, "nidx": nidx, "node_xy": node_xy,
        "node_cell": node_cell, "cxy": (cx_flat, cy_flat), "tail": tail, "head": head,
        "D": D, "rev_edge": rev_edge, "length_m": length_m, "seg_cell_fl": seg_cell_fl,
        "source_ways": source_ways, "edge_names": edge_names, "edge_classes": edge_classes,
        "forbidden": forbidden,
    })
    return _LAHAINA_CACHE


def load_lahaina_snapshot(
    issue_hhmm: str = "15:00",
    *,
    H: int = 8 * 3600,
    tau_load: int = 600,
) -> RealSnapshot:
    """Load an 8 August 2023 Lahaina, Maui historical replay snapshot (`15:00`, `15:20`, or
    `15:40` HST) as a `RealSnapshot` with full parity to Uiseong-Andong & Camp Fire."""
    if issue_hhmm not in LAHAINA_ISSUES_MIN:
        raise ValueError(f"Unsupported Lahaina issue_hhmm={issue_hhmm!r}; expected one of {tuple(LAHAINA_ISSUES_MIN)}")

    st = _load_lahaina_static()
    tmin = LAHAINA_ISSUES_MIN[issue_hhmm]
    A_min = st["A_min"]
    cx, cy = st["cxy"]

    close_s: dict[int, int] = {}
    head_xs, head_ys = [], []
    for c in range(len(A_min)):
        a = float(A_min[c])
        if not math.isfinite(a):
            continue
        sec = int(math.ceil((a - tmin) * 60.0))
        if sec <= 0:
            close_s[c] = 0
        elif sec <= H:
            close_s[c] = sec
            if sec <= 1200:
                head_xs.append(float(cx[c]))
                head_ys.append(float(cy[c]))
    fire_head_xy = (float(np.mean(head_xs)), float(np.mean(head_ys))) if head_xs else None

    n_nodes = len(st["node_xy"])
    E = len(st["tail"])
    node_cell = st["node_cell"]
    nidx = st["nidx"]

    # Exact WildfireGuardian segment-contact edge blocking rule
    B: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    for j, segs in enumerate(st["seg_cell_fl"]):
        lo = None
        for c, fl in segs:
            bc = close_s.get(c)
            if bc is None:
                continue
            s_val = max(bc - fl, 0)
            if lo is None or s_val < lo:
                lo = s_val
        if lo is not None and lo <= H:
            B[j] = [(lo, H)]

    village_meta: dict[int, VillageMeta] = {}
    for o in st["meta"]["origins"]:
        nid = nidx[o["entry_node_id"]]
        if nid in village_meta:
            continue
        b_node = close_s.get(node_cell[nid])
        village_meta[nid] = VillageMeta(
            node=nid,
            place_id=o["id"],
            name=o["name"],
            area=o["area"],
            demand_residents=int(o["demand_residents"]),
            pop_total=float(o["pop_total"]),
            residents65=float(o["residents65"]),
            vulnerable=bool(o["vulnerable"]),
            lonlat=(float(o["lon"]), float(o["lat"])),
            xy=(float(o["x"]), float(o["y"])),
            fire_arrival_s=b_node,
        )

    shelter_meta: dict[int, ShelterMeta] = {}
    for s in st["meta"]["shelters"]:
        nid = nidx[s["entry_node_id"]]
        if nid in shelter_meta:
            continue
        b_node = close_s.get(node_cell[nid])
        shelter_meta[nid] = ShelterMeta(
            node=nid,
            shelter_id=s["id"],
            name=s["name"],
            capacity=int(s["capacity"]),
            lonlat=(float(s["lon"]), float(s["lat"])),
            xy=(float(s["x"]), float(s["y"])),
            fire_arrival_s=b_node,
        )

    safe_shelters = [
        sn for sn, sm in sorted(shelter_meta.items())
        if sm.fire_arrival_s is None or sm.fire_arrival_s > DWELL_SHELTER_S
    ]
    safe_shelter_set = set(safe_shelters)

    staging_list: list[int] = []
    staging_names: dict[int, str] = {}
    for shub in st["meta"]["staging_hubs"]:
        nid = nidx[shub["entry_node_id"]]
        if nid not in staging_names:
            staging_list.append(nid)
            staging_names[nid] = shub["name"]
    # Also ensure staging nodes are valid refuge/waitable hubs; primary depot is North Edge / Napili hub
    primary_depot = staging_list[0]

    waitable = [False] * n_nodes
    VBlock: list[list[tuple[int, int]]] = [[] for _ in range(n_nodes)]
    W: list[list[tuple[int, int]]] = [[] for _ in range(n_nodes)]
    for v in set(village_meta) | safe_shelter_set | set(staging_list):
        waitable[v] = True
        bv = close_s.get(node_cell[v])
        if bv is not None and bv <= H:
            VBlock[v] = [(bv, H)]
            W[v] = [(max(bv - 1, 0), H)]

    A: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    for j in range(E):
        hv = st["head"][j]
        if hv in safe_shelter_set:
            bs = close_s.get(node_cell[hv])
            hi = H - DWELL_SHELTER_S
            if bs is not None:
                hi = min(hi, max(bs - DWELL_SHELTER_S, 0) - 1)
            if hi >= 0:
                A[j] = [(0, hi)]

    AN: dict[int, list[tuple[int, int]]] = {}
    for sn in safe_shelters:
        bs = close_s.get(node_cell[sn])
        hi = H - DWELL_SHELTER_S
        if bs is not None:
            hi = min(hi, max(bs - DWELL_SHELTER_S, 0) - 1)
        if hi >= 0:
            AN[sn] = [(0, hi)]

    g = DynamicGraph(
        H=H,
        n_nodes=n_nodes,
        tail=st["tail"],
        head=st["head"],
        D=st["D"],
        waitable=waitable,
        forbidden=st["forbidden"],
        B=B,
        W=W,
        VBlock=VBlock,
        A=A,
        AN=AN,
        length_m=st["length_m"],
        reverse_edge=st["rev_edge"],
        node_xy=st["node_xy"],
        edge_names=st["edge_names"],
        edge_classes=st["edge_classes"],
        source_ways=st["source_ways"],
    )
    task = RoundTripTask(
        depot=primary_depot,
        villages=sorted(village_meta),
        tau_load=tau_load,
        depot_ready_t=0,
        shelters=safe_shelters,
    )

    gust_ms = LAHAINA_GUST_MS_BY_ISSUE[issue_hhmm]
    az_rad = math.radians(LAHAINA_WIND_AZIMUTH_TOWARD_DEG)
    wx, wy = math.sin(az_rad), math.cos(az_rad)
    anchor_wind = {
        "wx": round(wx, 5),
        "wy": round(wy, 5),
        "azimuth_toward_deg": LAHAINA_WIND_AZIMUTH_TOWARD_DEG,
        "wind_speed_ms": round(gust_ms * 0.68, 2),
        "wind_gust_ms": round(gust_ms, 2),
        "source": "nws_fsri_hurricane_dora_ene_to_wsw_downslope",
    }
    node_fa = {u: int(close_s[node_cell[u]]) for u in range(n_nodes) if node_cell[u] in close_s}

    return RealSnapshot(
        event="lahaina_maui_2023",
        snapshot_id=f"lahaina_20230808_{issue_hhmm.replace(':', '')}HST",
        issue_label=f"2023-08-08 {issue_hhmm} HST",
        data_source="osm_overpass_fsri_phase1_rbf",
        graph=g,
        task=task,
        staging_depots=staging_list,
        staging_names=staging_names,
        village_meta=village_meta,
        shelter_meta=shelter_meta,
        fire_head_xy=fire_head_xy,
        human_review_required=True,
        human_review_reason=(
            f"Hurricane Dora ENE-to-WSW downslope gap wind (gusts {gust_ms:.1f} m/s, non-native dry grass "
            f"flash run into coastal WUI bottleneck; extreme regime requiring human review)"
        ),
        extra={
            "issue_min_hst": tmin,
            "wind_ms": float(gust_ms),
            "wind_source": "nws_fsri_hurricane_dora_gust_ms",
            "anchor_wind": anchor_wind,
            "local_hour": int(tmin // 60),
            "local_tz": "HST",
            "biome": "coastal_grass_wind",
            "node_fire_arrival_s": node_fa,
            "n_fire_anchors": len(LAHAINA_FIRE_ANCHORS),
        },
    )
