#!/usr/bin/env python3
"""Experiment 9 — Stages 3b & 3c: Uljin-Samcheok 2022 & Gangneung 2023.

Standardized real-data traffic & multi-fire grounding pipeline for two additional
historical Korean wildfires:
  - Stage 3b: Uljin-Samcheok 2022 (2022-03-04, incl. Okgye-Donghae 2022-03-05
    Donghae Expressway Okgye IC - Donghae IC corridor)
  - Stage 3c: Gangneung 2023 (2023-04-11, Nangok-dong / Gyeongpo coastal run)

Real inputs:
  - OpenStreetMap road network fetched via Overpass (`maps.mail.ru` mirror,
    gzip-compressed tiled queries <= 25 s each) + local `uljin_2022/graph.json`
    & `places.geojson` for Uljin core
  - NASA FIRMS VIIRS 375 m annual archive CSVs (S-NPP + NOAA-20):
      2,048 detections (2022-03-04..06, Uljin-Samcheok/Okgye-Donghae)
      11 detections (2023-04-11 04:04 UTC, Gangneung)
    plus official KFS ignition records (`kfs_fire_status_history.csv`)
  - Open-Meteo ERA5 hourly 10 m wind speed, direction, and gusts (m/s)
    (reanalysis; KMA API Hub returned HTTP 401 without KMA_APIHUB_AUTH_KEY,
    logged in NEEDS.md)
  - Documented blockage timestamps (Hosan intersection Route 7, Donghae
    Expressway Okgye IC - Donghae IC, Gangneung Route 7 Jeumu-Gyeongpo)

Sub-municipal population (KOSIS/MOIS machine-readable CSV) is not keyed locally
(logged in NEEDS.md); published eup/myeon/dong summary totals are used for the
calibrated sweep and explicitly flagged `is_real_data=False` (with
`demographics.status="published_summary_pending_kosis_csv"`) alongside the flat
180-pop proxy baseline.

All outputs are model outputs on reconstructed timing in simulated scenarios.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer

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
    fetch_open_meteo_era5,
    http_get_bytes,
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
from src.pass4_v3 import PASS4V3Config, VehicleClass, propagate_fire_front_upstream  # noqa: E402

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
TO_5179 = Transformer.from_crs(4326, 5179, always_xy=True)
TO_LL5179 = Transformer.from_crs(5179, 4326, always_xy=True)
KOREA_ROOT = Path("/Users/jp/wildfireguardian-forecast")
OVERPASS_URL = "https://maps.mail.ru/osm/tools/overpass/api/interpreter"
KMA_PROBE_URL = "https://apihub.kma.go.kr/api/typ01/url/kma_sfctm2.php?tm=202203041200&stn=130&help=0"

SPEED_KMH: dict[str, float] = {
    "motorway": 100.0,
    "motorway_link": 50.0,
    "trunk": 80.0,
    "trunk_link": 45.0,
    "primary": 70.0,
    "primary_link": 40.0,
    "secondary": 60.0,
    "secondary_link": 35.0,
    "tertiary": 50.0,
    "tertiary_link": 30.0,
    "unclassified": 40.0,
    "residential": 30.0,
}

HW_CLASS_MAP: dict[str, str] = {
    "motorway": "motorway",
    "motorway_link": "trunk",
    "trunk": "trunk",
    "trunk_link": "primary",
    "primary": "primary",
    "primary_link": "secondary",
    "secondary": "secondary",
    "secondary_link": "tertiary",
    "tertiary": "tertiary",
    "tertiary_link": "unclassified",
    "unclassified": "unclassified",
    "residential": "residential",
}


def probe_kma_apihub() -> dict[str, Any]:
    try:
        code, body, _ = http_get_bytes(KMA_PROBE_URL, timeout_s=10.0)
        return {
            "url": KMA_PROBE_URL.split("?")[0],
            "http_status": code,
            "ok": code == 200 and b"401" not in body,
            "snippet": body[:160].decode("utf-8", errors="ignore").replace("\n", " ").strip(),
            "note": "Requires KMA_APIHUB_AUTH_KEY (logged in NEEDS.md); Open-Meteo ERA5 reanalysis used instead.",
        }
    except Exception as exc:
        return {"url": KMA_PROBE_URL.split("?")[0], "http_status": None, "ok": False, "error": str(exc)[:160]}


def fetch_overpass_tiled(
    bbox_swne: tuple[float, float, float, float],
    rows: int,
    cols: int,
    hw_regex: str,
    cache_path: Path,
) -> dict[str, Any]:
    """Fetch OSM ways with geometry in parallel tiles (each <= 25 s)."""
    if cache_path.exists() and cache_path.stat().st_size > 1000:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    s, w, n, e = bbox_swne
    dlat = (n - s) / rows
    dlon = (e - w) / cols
    tiles = []
    for r in range(rows):
        for c in range(cols):
            bs, bn = s + r * dlat, s + (r + 1) * dlat
            bw, be = w + c * dlon, w + (c + 1) * dlon
            q = f'[out:json][timeout:20];way["highway"~"{hw_regex}"]({bs:.4f},{bw:.4f},{bn:.4f},{be:.4f});out body geom;'
            tiles.append((f"t_{r}_{c}", q))

    def _get(nm: str, q: str):
        data = urllib.parse.urlencode({"data": q}).encode("utf-8")
        req = urllib.request.Request(
            OVERPASS_URL, data=data,
            headers={"User-Agent": "WildfireGuardian-Exp9/1.0", "Accept-Encoding": "gzip"},
        )
        try:
            with urllib.request.urlopen(req, timeout=25.0) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return nm, True, json.loads(raw.decode("utf-8")).get("elements", [])
        except Exception as exc:
            return nm, False, str(exc)[:140]

    elems: dict[int, dict[str, Any]] = {}
    ok = 0
    failed: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(_get, nm, q) for nm, q in tiles]
        for fut in as_completed(futs):
            nm, good, res = fut.result()
            if good:
                ok += 1
                for el in res:
                    elems[int(el["id"])] = el
            else:
                failed.append((nm, res))
    if failed:
        tmap = dict(tiles)
        for nm, _ in list(failed):
            _, good, res = _get(nm, tmap[nm])
            if good:
                ok += 1
                for el in res:
                    elems[int(el["id"])] = el
                failed = [x for x in failed if x[0] != nm]
    payload = {
        "source": OVERPASS_URL,
        "bbox_swne": list(bbox_swne),
        "tiles_ok": ok,
        "tiles_total": len(tiles),
        "tiles_failed": failed,
        "retrieved_utc": utc_now_iso(),
        "elements": list(elems.values()),
    }
    save_json(cache_path, payload, compact=True)
    return payload


def build_graph_from_overpass_elements(
    elements: list[dict[str, Any]],
    *,
    H: int,
    res_m: float = 375.0,
) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """Convert Overpass `out body geom` ways into standard EPSG:5179 graph.json dict."""
    ways = [el for el in elements if el.get("type") == "way" and el.get("geometry") and len(el["geometry"]) >= 2]
    # Count node occurrences to identify intersections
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

    # Keep intersection nodes, endpoints, and every ~350 m along long ways
    node_xy_map: dict[int, tuple[float, float]] = {}
    for nid, (lo, la) in node_ll.items():
        node_xy_map[nid] = TO_5179.transform(lo, la)

    xs = [xy[0] for xy in node_xy_map.values()]
    ys = [xy[1] for xy in node_xy_map.values()]
    if not xs:
        raise RuntimeError("No OSM geometry nodes found to build graph")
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
            nodes_out.append({"id": f"n{used_nodes[nid]}", "x": round(x, 2), "y": round(y, 2), "lon": round(lo, 6), "lat": round(la, 6)})
        return f"n{used_nodes[nid]}"

    edges_out: list[dict[str, Any]] = []
    way_meta: dict[int, dict[str, Any]] = {}
    eid_counter = 0

    for w in ways:
        wid = int(w["id"])
        tags = w.get("tags") or {}
        hw = str(tags.get("highway", "unclassified"))
        cls = HW_CLASS_MAP.get(hw, "unclassified")
        spd_mps = SPEED_KMH.get(hw, 40.0) / 3.6
        name = tags.get("name") or tags.get("name:ko") or tags.get("name:en")
        ref = tags.get("ref")
        oneway_tag = str(tags.get("oneway", "")).lower()
        is_oneway = oneway_tag in ("yes", "true", "1") or hw in ("motorway", "motorway_link")
        is_rev_only = oneway_tag == "-1"
        way_meta[wid] = {"name": name, "ref": ref, "highway": hw, "class": cls}

        nids = [int(x) for x in (w.get("_synth_nodes") or w["nodes"])]
        if is_rev_only:
            nids.reverse()
            is_oneway = True

        # Split at intersections (deg > 1) or accumulated length >= 400 m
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
                        "id": ef_id, "u": uid, "v": vid, "length_m": round(acc_len, 2),
                        "travel_ticks": ticks, "reverse_edge": er_id, "segments": segs_f,
                        "source_way": wid, "highway": cls, "name": label, "ref": ref,
                    })
                    if er_id is not None:
                        cells_r = list(reversed(cells_seen))
                        segs_r = [{"cell": c, "end": round((k + 1) / nc, 4)} for k, c in enumerate(cells_r)]
                        edges_out.append({
                            "id": er_id, "u": vid, "v": uid, "length_m": round(acc_len, 2),
                            "travel_ticks": ticks, "reverse_edge": ef_id, "segments": segs_r,
                            "source_way": wid, "highway": cls, "name": label, "ref": ref,
                        })
                seg_start = i
                acc_len = 0.0

    # Keep only largest weakly connected component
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
    return {
        "crs": "EPSG:5179",
        "grid": {"x0": x0, "y0": y0, "resolution": res_m, "width": gw, "height": gh},
        "nodes": nodes_f,
        "edges": edges_f,
    }, way_meta


def load_firms_viirs_csv(csv_path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (xy_5179, t_utc_epoch, rad_m) arrays from filtered NASA FIRMS VIIRS CSV."""
    pts, ts, rads = [], [], []
    with open(csv_path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            la, lo = float(r["latitude"]), float(r["longitude"])
            acqd = r["acq_date"].strip()
            acqt = r["acq_time"].strip().zfill(4)
            dt = datetime.strptime(f"{acqd} {acqt}", "%Y-%m-%d %H%M").replace(tzinfo=UTC)
            x, y = TO_5179.transform(lo, la)
            pts.append((x, y))
            ts.append(dt.timestamp())
            rads.append(187.5)
    return (
        np.asarray(pts, dtype=float) if pts else np.zeros((0, 2)),
        np.asarray(ts, dtype=float),
        np.asarray(rads, dtype=float),
    )


class ERA5WindKST:
    def __init__(self, era5_json: dict[str, Any]) -> None:
        h = era5_json["hourly"]
        self.times = np.array([
            datetime.fromisoformat(t).replace(tzinfo=UTC).timestamp() for t in h["time"]
        ], dtype=float)
        self.ws = np.array([float(x) if x is not None else 0.0 for x in h["wind_speed_10m"]], dtype=float)
        self.wg = np.array([float(x) if x is not None else 0.0 for x in h["wind_gusts_10m"]], dtype=float)
        self.wd = np.array([float(x) if x is not None else 250.0 for x in h["wind_direction_10m"]], dtype=float)

    def at(self, t_utc_s: float, use_gust: bool = True) -> tuple[float, float]:
        idx = int(np.searchsorted(self.times, t_utc_s, side="right")) - 1
        idx = max(0, min(len(self.times) - 1, idx))
        return max(0.0, float(self.wg[idx] if use_gust else self.ws[idx])), float(self.wd[idx] % 360.0)


SPECS: dict[str, dict[str, Any]] = {
    "uljin_samcheok_2022": {
        "display_name": "Uljin-Samcheok 2022 (incl. Okgye-Donghae Corridor, KR)",
        "event_date_local": "2022-03-04",
        "sim_start_kst": "2022-03-04 11:30",
        "horizon_s": 24 * 3600,  # 2022-03-04 11:30 KST -> 2022-03-05 11:30 KST (covers Hosan & Donghae Expwy!)
        "center_ll": (129.302, 37.043),
        "era5_dates": ("2022-03-04", "2022-03-06"),
        "osm_raw": "uj_osm_geom.json",
        "osm_bbox_swne": (36.93, 129.02, 37.64, 129.45),
        "osm_tiles": (5, 2),
        "osm_hw_regex": "^(motorway|motorway_link|trunk|trunk_link|primary|primary_link|secondary|secondary_link)$",
        "firms_csv": "data_exp9/uljin_samcheok_2022/firms_viirs_20220304_06.csv",
        "ignitions": [
            (129.302, 37.043, "2022-03-04 11:17", "Uljin Buk-myeon Ducheon-ri (KFS #108124, supp. 11:38 KST)"),
            (129.045, 37.600, "2022-03-05 01:08", "Gangneung Okgye-myeon (KFS #108684, supp. 01:33 KST)"),
        ],
        "published_summary_origins": [
            # (name, lon, lat, published_pop, source_note)
            ("Uljin-eup (울진읍)", 129.400, 36.993, 14051.0, "MOIS/2020-2022 published summary (~14,051)"),
            ("Buk-myeon (북면)", 129.355, 37.098, 7000.0, "MOIS 2022 published summary (~7,000)"),
            ("Jukbyeon-myeon (죽변면)", 129.418, 37.058, 6490.0, "MOIS/2020-2022 published summary (~6,490)"),
            ("Wondeok-eup / Hosan (원덕읍)", 129.339, 37.175, 4823.0, "MOIS 2022.12.31 summary (4,823)"),
            ("Geumgangsong-myeon (금강송면)", 129.210, 36.985, 1300.0, "Approx. rural summary"),
            ("Geundeok-myeon (근덕면)", 129.225, 37.365, 5000.0, "Approx. coastal summary"),
            ("Okgye-myeon (옥계면)", 129.051, 37.606, 3600.0, "Approx. summary"),
            ("Mangsang-dong (망상동)", 129.088, 37.585, 3200.0, "Approx. summary"),
        ],
        "shelter_anchors_ll": [
            ("Uljin South / Pyeonghae direction", 129.410, 36.940),
            ("Route 36 West / Bonghwa direction", 129.060, 36.955),
            ("Samcheok City Center", 129.165, 37.445),
            ("Donghae City Center South", 129.115, 37.485),
            ("Gangneung South / Jeongdongjin", 129.035, 37.630),
        ],
        "corridor_anchors_ll": [
            ("Route7_Uljin_to_Hosan_NB", (129.400, 36.993), (129.339, 37.175), ("7", "동해대로"), "National Route 7 from Uljin-eup north to Hosan intersection"),
            ("Route7_Hosan_to_Samcheok_NB", (129.339, 37.175), (129.190, 37.420), ("7", "동해대로"), "National Route 7 from Hosan north to Samcheok"),
            ("Route7_Hosan_to_Uljin_SB", (129.339, 37.175), (129.400, 36.993), ("7", "동해대로"), "National Route 7 from Hosan south to Uljin-eup"),
            ("Route36_Uljin_to_West", (129.400, 36.993), (129.080, 36.960), ("36", "불영계곡로"), "National Route 36 westbound from Uljin"),
            ("Donghae_Expwy_Okgye_to_Donghae_SB", (129.051, 37.606), (129.107, 37.493), ("65", "동해고속도로"), "Donghae Expressway Okgye IC to Donghae IC SB (~14.9 km)"),
            ("Donghae_Expwy_Donghae_to_Okgye_NB", (129.107, 37.493), (129.051, 37.606), ("65", "동해고속도로"), "Donghae Expressway Donghae IC to Okgye IC NB (~14.9 km)"),
        ],
        "documented_blocks": [
            {
                "id": "UJ_HOSAN_R7",
                "corridor": "Route7_Uljin_to_Hosan_NB",
                "name": "National Route 7 at Hosan intersection (호산교차로)",
                "lon": 129.339, "lat": 37.175,
                "observed_kst": "2022-03-04 18:00",
                "observed_onset_min_since_start": 390.0,  # 18:00 - 11:30 KST
                "source": "2022-03-04 afternoon (~18:00-19:00 KST) Route 7 Hosan intersection / Gopo Tunnel blocked (web summary; primary KEC/police log not locally cached).",
            },
            {
                "id": "DH_OKGYE_DONGHAE",
                "corridor": "Donghae_Expwy_Okgye_to_Donghae_SB",
                "name": "Donghae Expressway Okgye IC - Donghae IC (both directions, ~14.9 km)",
                "lon": 129.075, "lat": 37.560,
                "observed_kst": "2022-03-05 08:00",
                "observed_onset_min_since_start": 1230.0,  # 20.5 h after 2022-03-04 11:30 KST
                "source": "2022-03-05 08:00 KST Donghae Expressway Okgye IC - Donghae IC blocked both directions (reopened 2022-03-06 10:30 KST; web news reports).",
            },
        ],
    },
    "gangneung_2023": {
        "display_name": "Gangneung 2023 (Nangok-dong / Gyeongpo, KR)",
        "event_date_local": "2023-04-11",
        "sim_start_kst": "2023-04-11 08:30",
        "horizon_s": 8 * 3600,  # 08:30 -> 16:30 KST (covers full burn to 16:37 KST extinguishment)
        "center_ll": (128.880, 37.781),
        "era5_dates": ("2023-04-11", "2023-04-12"),
        "osm_raw": "gn_osm_geom.json",
        "osm_bbox_swne": (37.735, 128.83, 37.845, 128.94),
        "osm_tiles": (3, 3),
        "osm_hw_regex": "^(motorway|motorway_link|trunk|trunk_link|primary|primary_link|secondary|secondary_link|tertiary|tertiary_link|unclassified)$",
        "firms_csv": "data_exp9/gangneung_2023/firms_viirs_20230411_12.csv",
        "ignitions": [
            (128.880, 37.781, "2023-04-11 08:30", "Gangneung Nangok-dong 4 (KFS #194264, supp. 08:38 KST)"),
        ],
        "published_summary_origins": [
            # Gyeongpo-dong total May 2023 = 11,292 split across 8 neighborhood anchors + neighboring Chodang/Sacheon
            ("Nangok-dong (난곡동)", 128.880, 37.786, 1800.0, "Gyeongpo-dong sub-split (total 11,292, MOIS May 2023)"),
            ("Daejeon-dong / Science Park", 128.868, 37.798, 2200.0, "Gyeongpo-dong sub-split"),
            ("Unjeong-dong (운정동)", 128.892, 37.792, 1600.0, "Gyeongpo-dong sub-split"),
            ("Jukheon-dong (죽헌동)", 128.878, 37.779, 1400.0, "Gyeongpo-dong sub-split"),
            ("Anhyeon-dong / Gyeongpo Beach", 128.907, 37.806, 1800.0, "Gyeongpo-dong sub-split (incl. coastal resorts)"),
            ("Gangmun-dong (강문동)", 128.918, 37.796, 1292.0, "Gyeongpo-dong sub-split"),
            ("Jeo-dong (저동)", 128.901, 37.798, 1200.0, "Gyeongpo-dong sub-split"),
            ("Chodang-dong (초당동 fringe)", 128.914, 37.788, 2500.0, "Adjacent coastal neighborhood summary"),
            ("Sacheon-myeon South (사천진)", 128.882, 37.832, 1800.0, "Adjacent northern coastal summary"),
        ],
        "shelter_anchors_ll": [
            ("Gangneung Ice Arena (강릉 아이스아레나)", 128.898, 37.779),
            ("Gangneung City Center South", 128.876, 37.752),
            ("Songjeong / Anmok South Coast", 128.932, 37.770),
            ("Gangneung IC (강릉IC)", 128.867, 37.749),
            ("Bukgangneung / Sacheon North", 128.860, 37.838),
        ],
        "corridor_anchors_ll": [
            ("Route7_Gyeongpo_to_South", (128.888, 37.820), (128.885, 37.755), ("7", "동해대로"), "National Route 7 southbound past Gyeongpo / Jeumu overpass"),
            ("Route7_South_to_Gyeongpo", (128.885, 37.755), (128.888, 37.820), ("7", "동해대로"), "National Route 7 northbound toward Gyeongpo"),
            ("Gyeongpo_to_IceArena", (128.907, 37.806), (128.898, 37.779), ("경포로", "해안로", "난설헌로"), "Gyeongpo Beach / Gyeongpo-ro south to Gangneung Ice Arena"),
            ("Haean_ro_coastal_SB", (128.902, 37.812), (128.930, 37.772), ("해안로", "창해로"), "Coastal Haean-ro / Changhae-ro southbound"),
            ("Nangok_to_GangneungIC", (128.880, 37.786), (128.867, 37.749), ("율곡로", "7", "동해대로"), "Nangok-dong southwest to Gangneung IC"),
            ("Donghae_Expwy_BukGN_to_GN", (128.856, 37.813), (128.867, 37.749), ("65", "동해고속도로"), "Donghae Expressway Bukgangneung IC to Gangneung IC"),
        ],
        "documented_blocks": [
            {
                "id": "GN_R7_JEUMU",
                "corridor": "Route7_Gyeongpo_to_South",
                "name": "National Route 7 Jeumu overpass - Gyeongpo (~5 km, both directions)",
                "lon": 128.892, "lat": 37.793,
                "observed_kst": "2023-04-11 09:00",
                "observed_onset_min_since_start": 30.0,  # 09:00 - 08:30 KST
                "source": "2023-04-11 ~09:00 KST National Route 7 blocked both directions near Jeumu overpass - Gyeongpo (Kangwon Ilbo / news reports).",
            },
        ],
    },
}


def parse_kst(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=KST).astimezone(UTC)


def run_korea_fire(fire_id: str) -> None:
    t_start = time.perf_counter()
    spec = SPECS[fire_id]
    print(f"[Stage 3] Starting {fire_id}...")
    out_data = DATA_EXP9 / fire_id
    out_data.mkdir(parents=True, exist_ok=True)
    raw_dir = DATA_EXP9 / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    # 1. Load or fetch Overpass OSM geometry
    osm_cache = raw_dir / spec["osm_raw"]
    osm_payload = fetch_overpass_tiled(
        spec["osm_bbox_swne"], spec["osm_tiles"][0], spec["osm_tiles"][1],
        spec["osm_hw_regex"], osm_cache,
    )
    elems = osm_payload.get("elements", [])
    print(f"  OSM elements={len(elems)} (tiles_ok={osm_payload.get('tiles_ok')}/{osm_payload.get('tiles_total')})")
    if len(elems) < 50:
        raise RuntimeError(f"Too few OSM ways ({len(elems)}) for {fire_id}; check Overpass cache {osm_cache}")

    raw_g, way_meta = build_graph_from_overpass_elements(elems, H=spec["horizon_s"])
    # Save compact graph stats & provenance (don't commit multi-MB raw JSON)
    save_json(out_data / "osm_provenance.json", {
        "source": OVERPASS_URL,
        "bbox_swne": spec["osm_bbox_swne"],
        "tiles_ok": osm_payload.get("tiles_ok"),
        "tiles_total": osm_payload.get("tiles_total"),
        "n_ways_raw": len(elems),
        "n_nodes_lcc": len(raw_g["nodes"]),
        "n_edges_lcc": len(raw_g["edges"]),
        "raw_sha256": sha256_file(osm_cache),
        "retrieved_utc": utc_now_iso(),
    })

    # 2. Fetch ERA5 hourly wind + gusts (UTC) & probe KMA API Hub
    era5 = fetch_open_meteo_era5(
        lat=spec["center_ll"][1], lon=spec["center_ll"][0],
        start_date=spec["era5_dates"][0], end_date=spec["era5_dates"][1],
        cache_path=out_data / "era5_hourly.json", timezone_str="UTC",
    )
    wind = ERA5WindKST(era5["data"])
    kma_probe = probe_kma_apihub()
    print(f"  ERA5 max_gust={float(wind.wg.max()):.1f} m/s, max_ws={float(wind.ws.max()):.1f} m/s; KMA probe HTTP={kma_probe.get('http_status')}")

    # 3. Load NASA FIRMS VIIRS 375 m detections + official KFS ignition points
    firms_path = ROOT / spec["firms_csv"]
    f_xy, f_t, f_r = load_firms_viirs_csv(firms_path)
    n_viirs = len(f_t)
    ign_xy, ign_t, ign_r = [], [], []
    for lo, la, tkst, _ in spec["ignitions"]:
        x, y = TO_5179.transform(lo, la)
        ign_xy.append((x, y))
        ign_t.append(parse_kst(tkst).timestamp())
        ign_r.append(150.0)
    f_xy_all = np.vstack([f_xy, np.asarray(ign_xy, dtype=float)]) if n_viirs > 0 else np.asarray(ign_xy, dtype=float)
    f_t_all = np.concatenate([f_t, np.asarray(ign_t, dtype=float)]) if n_viirs > 0 else np.asarray(ign_t, dtype=float)
    f_r_all = np.concatenate([f_r, np.asarray(ign_r, dtype=float)]) if n_viirs > 0 else np.asarray(ign_r, dtype=float)
    print(f"  Fire obs: {n_viirs} VIIRS 375 m detections + {len(ign_t)} KFS ignition anchors")

    # 4. Build 375 m cell fire-arrival map from causal fire obs (relative to sim_start_kst)
    sim_dt = parse_kst(spec["sim_start_kst"])
    sim_epoch = sim_dt.timestamp()
    H = int(spec["horizon_s"])
    grid = raw_g["grid"]
    x0, y0, res, gw, gh = grid["x0"], grid["y0"], grid["resolution"], grid["width"], grid["height"]
    cell_close_s: dict[int, int] = {}
    for (fx, fy), ft in zip(f_xy_all, f_t_all):
        dt_s = math.ceil(float(ft) - sim_epoch)
        if dt_s > H:
            continue
        cc = int((fx - x0) // res)
        rr = int((fy - y0) // res)
        # Mark 3x3 cell neighborhood if inside radius (1 cell = 375 m)
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                nr, nc = rr + dr, cc + dc
                if 0 <= nr < gh and 0 <= nc < gw:
                    if dr != 0 or dc != 0:
                        # Only immediate 375 m cell plus adjacent within 375 m
                        if abs(dr) + abs(dc) > 1:
                            continue
                    cid = nr * gw + nc
                    val = max(0, dt_s)
                    if cid not in cell_close_s or val < cell_close_s[cid]:
                        cell_close_s[cid] = val

    # 5. Snap origins (from published eup/myeon/dong anchors, split onto 4 nearby residential/arterial nodes each) & shelters
    g_tmp, _, node_xy, node_cell = build_dynamic_graph_from_json(raw_g, H=H, cell_close_s=cell_close_s)
    xy_arr = np.asarray(node_xy, dtype=float)
    from scipy.spatial import cKDTree
    tree = cKDTree(xy_arr)

    origin_pops: dict[int, float] = defaultdict(float)
    origin_names: dict[int, str] = {}
    origin_areas: dict[int, str] = {}
    total_pub_pop = 0.0
    for oname, olo, ola, opop, _ in spec["published_summary_origins"]:
        ox, oy = TO_5179.transform(olo, ola)
        _, idxs = tree.query([ox, oy], k=min(8, len(node_xy)))
        chosen = [int(i) for i in (idxs if hasattr(idxs, "__iter__") else [idxs])][:8]
        # Prefer distinct nodes spaced across the neighborhood
        share = float(opop) / len(chosen)
        total_pub_pop += float(opop)
        for k_i, nid in enumerate(chosen):
            origin_pops[nid] += share
            origin_names.setdefault(nid, f"{oname} #{k_i+1}")
            origin_areas.setdefault(nid, oname)

    # Also snap uljin_2022 local OSM vulnerable/origin facilities if uljin_samcheok_2022 (for extra spatial resolution metadata)
    local_uljin_ref = None
    if fire_id == "uljin_samcheok_2022":
        upl = KOREA_ROOT / "planner/public/data/regions/uljin_2022/places.geojson"
        ug = KOREA_ROOT / "data/routing/graphs/uljin_2022/graph.json"
        ufp = KOREA_ROOT / "planner/public/data/regions/uljin_2022/footprints.geojson"
        if upl.exists() and ug.exists():
            pl_d = json.loads(upl.read_text(encoding="utf-8"))
            fp_d = json.loads(ufp.read_text(encoding="utf-8")) if ufp.exists() else {"features": []}
            local_uljin_ref = {
                "local_graph_path": str(ug),
                "n_places_origins": sum(1 for f in pl_d["features"] if f["properties"].get("role") == "origin"),
                "n_places_destinations": sum(1 for f in pl_d["features"] if f["properties"].get("role") == "destination"),
                "kfs02_footprints": [
                    {"time": f["properties"].get("input_time"), "area_km2": f["properties"].get("area_km2")}
                    for f in fp_d.get("features", [])
                ],
            }

    shelter_nodes: list[int] = []
    shelter_meta: dict[int, ShelterMeta] = {}
    for sname, slo, sla in spec["shelter_anchors_ll"]:
        sx, sy = TO_5179.transform(slo, sla)
        sn = nearest_node_xy(node_xy, (sx, sy))
        if sn in shelter_meta:
            continue
        bs = cell_close_s.get(node_cell[sn])
        shelter_nodes.append(sn)
        shelter_meta[sn] = ShelterMeta(
            node=sn, shelter_id=f"sh_{len(shelter_meta)}", name=sname, capacity=400,
            lonlat=TO_LL5179.transform(*node_xy[sn]), xy=node_xy[sn], fire_arrival_s=bs,
        )
    safe_shelters = [sn for sn in shelter_nodes if shelter_meta[sn].fire_arrival_s is None or shelter_meta[sn].fire_arrival_s > DWELL_SHELTER_S]
    if not safe_shelters:
        safe_shelters = list(shelter_nodes)

    origin_nodes = sorted(origin_pops.keys())
    g, _, node_xy, node_cell = build_dynamic_graph_from_json(
        raw_g, H=H, cell_close_s=cell_close_s, origin_nodes=origin_nodes, shelter_nodes=safe_shelters
    )

    vm_pub: dict[int, VillageMeta] = {}
    vm_proxy: dict[int, VillageMeta] = {}
    for nid in origin_nodes:
        xy = node_xy[nid]
        ll = TO_LL5179.transform(*xy)
        bv = cell_close_s.get(node_cell[nid])
        p = float(origin_pops[nid])
        r65_est = 0.25 * p  # clearly labeled proxy share (pending KOSIS)
        dem = max(2, min(40, int(round(0.10 * r65_est))))
        vm_pub[nid] = VillageMeta(
            node=nid, place_id=f"n_{nid}", name=origin_names[nid], area=origin_areas[nid],
            demand_residents=dem, pop_total=round(p, 4), residents65=round(r65_est, 2),
            vulnerable=False, lonlat=(float(ll[0]), float(ll[1])), xy=xy, fire_arrival_s=bv,
        )
        vm_proxy[nid] = VillageMeta(
            node=nid, place_id=f"n_{nid}", name=origin_names[nid], area=origin_areas[nid],
            demand_residents=8 + 4 * (nid % 3), pop_total=180.0, residents65=45.0,
            vulnerable=False, lonlat=(float(ll[0]), float(ll[1])), xy=xy, fire_arrival_s=bv,
        )

    staging = safe_shelters[:2] if len(safe_shelters) >= 2 else safe_shelters
    task = RoundTripTask(depot=staging[0], villages=origin_nodes, tau_load=600, depot_ready_t=0, shelters=safe_shelters)
    snap_pub = RealSnapshot(
        event=fire_id, snapshot_id=f"{fire_id}_t0", issue_label=f"{spec['sim_start_kst']} KST",
        data_source="osm_overpass_firms_viirs", graph=g, task=task,
        staging_depots=staging, staging_names={s: shelter_meta[s].name for s in staging},
        village_meta=vm_pub, shelter_meta=shelter_meta,
        fire_head_xy=TO_5179.transform(*spec["center_ll"]),
        human_review_required=True,
        human_review_reason="Wind-driven Korean east-coast wildfire; ERA5 reanalysis wind + published-summary pop.",
    )
    snap_proxy = RealSnapshot(
        event=fire_id, snapshot_id=f"{fire_id}_proxy", issue_label=f"{spec['sim_start_kst']} KST",
        data_source="osm_overpass_firms_viirs", graph=g, task=task,
        staging_depots=staging, staging_names={s: shelter_meta[s].name for s in staging},
        village_meta=vm_proxy, shelter_meta=shelter_meta,
        fire_head_xy=TO_5179.transform(*spec["center_ll"]),
        human_review_required=True,
        human_review_reason="Flat proxy baseline.",
    )

    # 6. Resolve corridors (try k nearest nodes at each end to respect dual-carriageway one-way links)
    corridor_paths: dict[str, list[int]] = {}
    corr_meta: dict[str, dict[str, Any]] = {}
    for cname, (lo1, la1), (lo2, la2), prefs, desc in spec["corridor_anchors_ll"]:
        s_xy = TO_5179.transform(lo1, la1)
        d_xy = TO_5179.transform(lo2, la2)
        _, s_cands = tree.query(s_xy, k=min(16, len(node_xy)))
        _, d_cands = tree.query(d_xy, k=min(16, len(node_xy)))
        s_list = [int(i) for i in (s_cands if hasattr(s_cands, "__iter__") else [s_cands])]
        d_list = [int(i) for i in (d_cands if hasattr(d_cands, "__iter__") else [d_cands])]
        best_edges: list[int] = []
        best_tf = 0
        best_lm = 0.0
        best_score = float("inf")
        for sn in s_list[:8]:
            for dn in d_list[:8]:
                if sn == dn:
                    continue
                ed, tf, lm = shortest_free_path(g, sn, dn, preferred_name_substrs=prefs, off_name_penalty=2.0)
                if not ed:
                    continue
                snap_pen = 0.2 * (math.hypot(node_xy[sn][0] - s_xy[0], node_xy[sn][1] - s_xy[1]) +
                                  math.hypot(node_xy[dn][0] - d_xy[0], node_xy[dn][1] - d_xy[1]))
                sc = float(lm) + snap_pen
                if sc < best_score:
                    best_score, best_edges, best_tf, best_lm = sc, ed, tf, lm
        corridor_paths[cname] = best_edges
        corr_meta[cname] = {
            "description": desc, "n_edges": len(best_edges),
            "length_km": round(best_lm / 1000.0, 3), "free_flow_min": round(best_tf / 60.0, 2),
        }
        print(f"    corridor {cname:34s}: len={best_lm/1000:.1f} km, ff={best_tf/60:.1f} min, edges={len(best_edges)}")

    # 7. CTM 12-point sweep (parallel) + proxy
    pub_vpop = {nid: float(origin_pops[nid]) for nid in origin_nodes}
    proxy_vpop = {nid: 180.0 for nid in origin_nodes}
    proxy_run = run_ctm_calibration_sweep(
        snap_proxy, proxy_vpop, corridor_paths, t_mob_grid=(3600,), occ_grid=(2.2,), max_workers=1
    )[0]
    proxy_run["onset_score"] = score_onset_benchmarks(proxy_run["corridors"], spec["documented_blocks"])

    sweep = run_ctm_calibration_sweep(
        snap_pub, pub_vpop, corridor_paths, t_mob_grid=T_MOB_GRID_S, occ_grid=OCCUPANCY_GRID
    )
    for r in sweep:
        r["onset_score"] = score_onset_benchmarks(r["corridors"], spec["documented_blocks"])

    best = min(
        sweep,
        key=lambda r: (
            -int(r["onset_score"]["n_matched"]),
            r["onset_score"]["rmse_min"] if r["onset_score"]["rmse_min"] is not None else 1e9,
            r["onset_score"]["mae_min"] if r["onset_score"]["mae_min"] is not None else 1e9,
            abs(r["t_mob_s"] - 3600) + 1000 * abs(r["occupancy"] - 2.2),
        ),
    )
    print(f"  Proxy: veh={proxy_run['total_demand_vehicles']:.0f}, peak_q={proxy_run['peak_network_queue_vehicles']:.0f}, "
          f"mass_err={proxy_run['max_mass_conservation_rel_err']:.2e}")
    print(f"  PubSummary best ({best['t_mob_s']},{best['occupancy']}): veh={best['total_demand_vehicles']:.0f}, "
          f"peak_q={best['peak_network_queue_vehicles']:.0f}, "
          f"onset={best['onset_score']['n_matched']}/{len(spec['documented_blocks'])} MAE={best['onset_score']['mae_min']}, "
          f"mass_err={best['max_mass_conservation_rel_err']:.2e}")

    # 8. Fleet comparison
    fcfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    _, fl_proxy = run_single_ctm_with_fleet(snap_proxy, proxy_vpop, t_mob_s=3600, occupancy=2.2, fleet_cfg=fcfg)
    _, fl_pub_cong = run_single_ctm_with_fleet(snap_proxy, pub_vpop, t_mob_s=best["t_mob_s"], occupancy=best["occupancy"], fleet_cfg=fcfg)
    _, fl_pub_joint = run_single_ctm_with_fleet(snap_pub, pub_vpop, t_mob_s=best["t_mob_s"], occupancy=best["occupancy"], fleet_cfg=fcfg)
    print(f"  Fleet proxy={fl_proxy['residents_transported']}/{fl_proxy['total_demand_residents']} | "
          f"pub_cong={fl_pub_cong['residents_transported']} | pub_joint={fl_pub_joint['residents_transported']}/{fl_pub_joint['total_demand_residents']}")

    # 9. PASS-4 v3 Legacy vs G4 along sampled corridor points + documented blockage locations
    sample_pts: list[tuple[str, float, float]] = []
    for cname, edges in corridor_paths.items():
        if not edges:
            continue
        idxs = sorted(set(int(round(i)) for i in np.linspace(0, len(edges) - 1, min(20, len(edges)))))
        for ei in idxs:
            e = edges[ei]
            u, v = g.tail[e], g.head[e]
            sample_pts.append((cname, 0.5 * (node_xy[u][0] + node_xy[v][0]), 0.5 * (node_xy[u][1] + node_xy[v][1])))

    def _eval_grid(vh_m: float) -> dict[str, Any]:
        cfg = PASS4V3Config(vh_default_m=vh_m, use_slope_wind=True)
        step = 1800
        recs: list[dict[str, Any]] = []
        for tick_s in range(0, H + 1, step):
            t_ev = sim_epoch + tick_s
            ws, wd = wind.at(t_ev, use_gust=True)
            mask = (f_t_all <= t_ev) & ((t_ev - f_t_all) <= cfg.flaming_residence_s + cfg.debris_clearance_s)
            if not np.any(mask):
                continue
            front = propagate_fire_front_upstream(
                f_xy_all[mask], f_t_all[mask], t_ev, mode="wind_ellipse",
                fire_radius_m=f_r_all[mask], fire_elev_m=None,
                wind_mps=ws, wind_from_deg=wd,
                flaming_residence_s=cfg.flaming_residence_s, use_burnout=cfg.use_burnout,
            )
            for cname, mx, my in sample_pts:
                for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG):
                    el_r = evaluate_pass4_v3_mode(
                        (mx, my), t_ev, front, mode="legacy",
                        wind_mps=ws, wind_from_deg=wd, vehicle_class=vc, base_cfg=cfg,
                    )
                    eg_r = evaluate_pass4_v3_mode(
                        (mx, my), t_ev, front, mode="g4",
                        wind_mps=ws, wind_from_deg=wd, vehicle_class=vc, base_cfg=cfg,
                    )
                    recs.append({
                        "vehicle_class": vc.name,
                        "legacy_blocked": el_r.blocked, "legacy_p_passable": el_r.p_passable,
                        "legacy_human_review": el_r.requires_human_review,
                        "g4_blocked": eg_r.blocked, "g4_p_passable": eg_r.p_passable,
                        "g4_human_review": eg_r.requires_human_review,
                    })
        return summarize_pass4_pair(recs)

    p4_vh15 = _eval_grid(15.0)
    p4_vh6 = _eval_grid(6.0)

    # Evaluate documented blockage points at their exact recorded timestamps
    blk_details = []
    cfg15 = PASS4V3Config(vh_default_m=15.0, use_slope_wind=True)
    for bm in spec["documented_blocks"]:
        t_ev = parse_kst(bm["observed_kst"]).timestamp()
        bx, by = TO_5179.transform(bm["lon"], bm["lat"])
        ws, wd = wind.at(t_ev, use_gust=True)
        mask = (f_t_all <= t_ev) & ((t_ev - f_t_all) <= cfg15.flaming_residence_s + cfg15.debris_clearance_s)
        front = propagate_fire_front_upstream(
            f_xy_all[mask] if np.any(mask) else np.zeros((0, 2)),
            f_t_all[mask] if np.any(mask) else np.zeros((0,)),
            t_ev, mode="wind_ellipse",
            fire_radius_m=f_r_all[mask] if np.any(mask) else np.zeros((0,)),
            wind_mps=ws, wind_from_deg=wd,
            flaming_residence_s=cfg15.flaming_residence_s, use_burnout=cfg15.use_burnout,
        )
        mask_all_prior = f_t_all <= t_ev
        latest_age_min = round(float(t_ev - np.max(f_t_all[mask_all_prior])) / 60.0, 1) if np.any(mask_all_prior) else None
        row = {"id": bm["id"], "name": bm["name"], "observed_kst": bm["observed_kst"],
               "wind_gust_ms": round(ws, 2), "n_causal_fire_obs": int(np.sum(mask)),
               "n_causal_fire_obs_all_prior": int(np.sum(mask_all_prior)),
               "latest_causal_fire_age_min": latest_age_min,
               "source": bm["source"]}
        for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG):
            el_r = evaluate_pass4_v3_mode((bx, by), t_ev, front, mode="legacy", wind_mps=ws, wind_from_deg=wd, vehicle_class=vc, base_cfg=cfg15)
            eg_r = evaluate_pass4_v3_mode((bx, by), t_ev, front, mode="g4", wind_mps=ws, wind_from_deg=wd, vehicle_class=vc, base_cfg=cfg15)
            row[f"{vc.name}_legacy_blocked"] = el_r.blocked
            row[f"{vc.name}_g4_blocked"] = eg_r.blocked
            row[f"{vc.name}_g4_p"] = round(eg_r.p_passable, 4)
            row[f"{vc.name}_telemetry_obs"] = eg_r.telemetry_observed
        blk_details.append(row)

    print(f"  PASS-4 CIV (vh=15m): leg={p4_vh15['legacy'].get('CIV',{}).get('blocked_count')}/{p4_vh15['legacy'].get('CIV',{}).get('n_eval')} | "
          f"g4={p4_vh15['g4_physical'].get('CIV',{}).get('blocked_count')}/{p4_vh15['g4_physical'].get('CIV',{}).get('n_eval')} "
          f"(O->B={p4_vh15['deltas'].get('CIV',{}).get('flips_open_to_blocked')}, avoid={p4_vh15['g4_physical'].get('CIV',{}).get('avoid_band_050_070_count')})")

    all_runs = [proxy_run] + sweep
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
        "region": "KR",
        "event_date_local": spec["event_date_local"],
        "local_tz": "Asia/Seoul (KST, UTC+9)",
        "generated_utc": utc_now_iso(),
        "wall_s": round(time.perf_counter() - t_start, 2),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "data_provenance": {
            "real_inputs": [
                f"OpenStreetMap road network fetched via Overpass ({OVERPASS_URL}, {len(raw_g['nodes'])} nodes, {len(raw_g['edges'])} edges)",
                f"NASA FIRMS VIIRS 375 m detections ({n_viirs} rows from S-NPP + NOAA-20 annual Republic of Korea CSVs)",
                f"Official KFS ignition record(s) (kfs_fire_status_history.csv, {len(ign_t)} anchor(s))",
                "Open-Meteo ERA5 hourly 10 m wind speed, direction, and gusts (m/s) [reanalysis, not ASOS station gauge]",
            ],
            "proxy_or_modeled_inputs": [
                "Published eup/myeon/dong population summaries split across 8 local OSM nodes each (pending machine-readable KOSIS/MOIS CSV; is_real_data=False)",
                "Assumed 25% age-65+ share and 10% assisted-pickup share (pending KOSIS CSV)",
                "Flat terrain (no DEM raster locally bundled for Uljin/Gangneung)",
                "Synthetic exterior shelter anchors & frozen src/ctm_traffic.py lane/capacity/7.5x crawl parameters",
                "Documented road-blockage timestamps sourced from web/news summaries (official police/KEC dispatch logs not locally cached)",
            ],
            "gated_or_missing_in_needs": [
                "KMA_APIHUB_AUTH_KEY for https://apihub.kma.go.kr/api/typ01/url/kma_sfctm2.php (HTTP 401; Uljin 130 / Donghae 106 / Gangneung 105 ASOS)",
                "KOSIS_API_KEY / DATA_GO_KR_KEY for machine-readable sub-municipal eup/myeon/dong population + 65+ CSV",
                "EX_API_KEY / ITS historical speed & volume archive (real-time only without batch download)",
            ],
            "probes": {"kma_apihub": kma_probe},
            "files": [
                spec["firms_csv"],
                f"data_exp9/{fire_id}/era5_hourly.json",
                f"data_exp9/{fire_id}/osm_provenance.json",
            ],
        },
        "network_stats": {
            "n_nodes": int(g.n_nodes),
            "n_edges": int(g.n_edges),
            "crs": "EPSG:5179",
            "n_origins": int(len(origin_nodes)),
            "n_shelters": int(len(safe_shelters)),
            "key_corridors_found": [k for k, v in corridor_paths.items() if v],
            "corridor_geometry": corr_meta,
            "local_uljin_2022_ref": local_uljin_ref,
        },
        "demographics": {
            "source": "Published MOIS eup/myeon/dong summary totals (pending machine-readable KOSIS/MOIS CSV; see NEEDS.md)",
            "is_real_data": False,
            "status": "published_summary_pending_kosis_csv",
            "proxy_total_pop": round(float(len(origin_nodes)) * 180.0, 2),
            "real_total_pop": round(float(total_pub_pop), 2),
            "elderly_65_plus": None,
            "disability_pop": None,
            "zero_vehicle_households": None,
            "occupied_households": None,
            "conservation_rel_err": round(abs(sum(origin_pops.values()) - total_pub_pop) / max(1.0, total_pub_pop), 18),
            "details": {
                "anchors": [
                    {"name": nm, "lon": lo, "lat": la, "pop_summary": pop, "note": note}
                    for nm, lo, la, pop, note in spec["published_summary_origins"]
                ],
                "note": "real_total_pop stores the published eup/myeon/dong summary total used for the CTM sweep; is_real_data is set to False until replaced by machine-readable KOSIS/MOIS CSV.",
            },
        },
        "ctm_calibration": {
            "snapshot_label": f"{spec['sim_start_kst']} KST (H = {H // 3600} h)",
            "horizon_s": H,
            "dt_s": CTM_DT_S,
            "knot_step_s": TD_KNOT_STEP_S,
            "max_mass_conservation_rel_err_all": float(max_mass_err),
            "all_strictly_fifo": bool(all_fifo),
            "era5_wind_summary": {
                "max_gust_ms": round(float(wind.wg.max()), 2),
                "max_sustained_ms": round(float(wind.ws.max()), 2),
            },
            "proxy_baseline": proxy_run,
            "sweep": _compact(sweep),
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
            "benchmark_metric_type": "documented_blockage_onset_only",
            "benchmarks": spec["documented_blocks"],
        },
        "fleet_comparison": {
            "executed": True,
            "config": {"F": 4, "C_van": 8, "tau_load": 600, "shelter_constrained": False, "K": 0},
            "proxy_ctm": fl_proxy,
            "real_calibrated_ctm_proxy_demand": fl_pub_cong,
            "real_calibrated_ctm": fl_pub_joint,
            "notes": "Compares flat 180-pop proxy vs. published-summary calibrated CTM.",
        },
        "pass4_v3_comparison": {
            "vh_default_m_primary": 15.0,
            "legacy": p4_vh15["legacy"],
            "g4_physical": p4_vh15["g4_physical"],
            "deltas": p4_vh15["deltas"],
            "sensitivity_vh6m": p4_vh6,
            "by_corridor_or_event": blk_details,
            "notes": (
                f"Evaluated {len(sample_pts)} sampled corridor segments across {H // 3600} h "
                f"(vh=15 m pine default + vh=6 m coastal sensitivity) using {n_viirs} VIIRS 375 m "
                "detections, official KFS ignition anchor(s), ERA5 gusts, and flat terrain (no DEM)."
            ),
        },
        "limitations": [
            "No machine-readable KOSIS/MOIS sub-municipal CSV or DEM raster locally bundled for this fire; published eup/myeon/dong summaries and flat terrain are used (logged in NEEDS.md).",
            "KMA ASOS station observations (HTTP 401 without KMA_APIHUB_AUTH_KEY) are substituted with Open-Meteo ERA5 ~25 km hourly reanalysis.",
            "Polar VIIRS passes have multi-hour gaps (notably Gangneung 2023-04-11: ignition 08:30 KST, first VIIRS pass 13:04 KST = 4.5 h gap; no Himawari AHI archive ingested here).",
            "No historical KEC/ITS VDS speed/volume dataset or GPS evacuation travel times exist locally for this event (logged in NEEDS.md); travel_time_mae_min=null.",
        ],
    }

    out_path = RESULTS_EXP9 / fire_id / "summary.json"
    save_json(out_path, summary)
    print(f"[Stage 3] Saved {out_path} in {summary['wall_s']} s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fire", required=True, choices=sorted(SPECS.keys()))
    args = ap.parse_args()
    run_korea_fire(args.fire)
