"""Real-event data loaders for Uiseong-Andong (25 March 2025) and Camp Fire (Paradise, 8 Nov 2018).

Strictly READ-ONLY access to:
- /Users/jp/Desktop/wildfire/data/regions/uiseong_andong_2025/  (Choi 375 m arrival-time reconstruction)
- /Users/jp/wildfireguardian-forecast/                        (OSM/Overture road graph, places, MOIS demand,
                                                               fire_discs, kcf-abstain extreme-regime flags,
                                                               NIST TN 2135 Paradise progression records)
- data_cache/                                                 (rebuilt Paradise Overture graph & RBF field)
"""
from __future__ import annotations

import csv
import gzip
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from .model import DynamicGraph, RoundTripTask

ROOT = Path(__file__).resolve().parents[1]
WILDFIRE_DATA = Path("/Users/jp/Desktop/wildfire/data")
WFG_REPO = Path("/Users/jp/wildfireguardian-forecast")
CACHE = ROOT / "data_cache"

DWELL_SHELTER_S = 120  # WildfireGuardian standard shelter entry dwell (seconds)

# Frozen kcf-margin / measured_arms.py reach quantiles (R5_km, R8_km) at alpha=0.10
MEASURED_R_KM = {
    "all": (3.8, 5.0),
    "quiet": (2.6, 3.5),
    "slow": (5.0, 6.4),
    "running": (7.6, 10.0),
}


@dataclass
class VillageMeta:
    node: int
    place_id: str
    name: str
    area: str
    demand_residents: int       # Assisted-pickup resident demand (target for van trips)
    pop_total: float
    residents65: float
    vulnerable: bool
    lonlat: tuple[float, float]
    xy: tuple[float, float]
    fire_arrival_s: int | None  # Cell fire arrival at village node (seconds after issue, or None if > H)


@dataclass
class ShelterMeta:
    node: int
    shelter_id: str
    name: str
    capacity: int               # Constrained capacity (assisted-pickup residents)
    lonlat: tuple[float, float]
    xy: tuple[float, float]
    fire_arrival_s: int | None


@dataclass
class RealSnapshot:
    event: str
    snapshot_id: str
    issue_label: str
    data_source: str
    graph: DynamicGraph
    task: RoundTripTask
    staging_depots: list[int]
    staging_names: dict[int, str]
    village_meta: dict[int, VillageMeta]
    shelter_meta: dict[int, ShelterMeta]
    fire_head_xy: tuple[float, float] | None
    human_review_required: bool
    human_review_reason: str
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Cached Static Assets for Uiseong-Andong
# ---------------------------------------------------------------------------

_UISEONG_CACHE: dict = {}


def _load_uiseong_static() -> dict:
    if _UISEONG_CACHE:
        return _UISEONG_CACHE

    raw = json.loads((WFG_REPO / "data/routing/graphs/uiseong_andong_2025/graph.json").read_text(encoding="utf-8"))
    places = json.loads(
        (WFG_REPO / "planner/public/data/regions/uiseong_andong_2025/places.geojson").read_text(encoding="utf-8")
    )["features"]
    roadnames = json.loads((WFG_REPO / "research/kcf-defend/roadnames.json").read_text(encoding="utf-8"))

    hrsl: dict[str, float] = {}
    with open(WFG_REPO / "research/kcf-defend/population.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["region"] == "uiseong_andong_2025":
                hrsl[r["place_id"]] = float(r["pop_hrsl_voronoi_2km"])

    mois: dict[str, dict] = {}
    with open(WFG_REPO / "research/kcf-buildings/per_place_real.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["region"] == "uiseong_andong_2025":
                mois[r["place_id"]] = r

    discs_raw = json.loads((WFG_REPO / "research/kcf-replay/fire_discs.json").read_text(encoding="utf-8"))["discs"]
    discs = [dict(x, t=datetime.fromisoformat(x["t_utc"])) for x in discs_raw]

    abstain_map: dict[tuple[str, str], dict] = {}
    with gzip.open(WFG_REPO / "research/kcf-abstain/derived/hours.csv.gz", "rt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["fire"] == "KFS_01":
                abstain_map[(r["product"], r["t_utc"][:19])] = {
                    "abstain": r["abstain"] == "True",
                    "score": float(r["score"]) if r["score"] else None,
                    "min_predictor": r["min_predictor"],
                    "w850_ms": float(r["w850_ms"]) if r["w850_ms"] else None,
                    "prior3_km": float(r["prior3_km"]) if r["prior3_km"] else None,
                }

    # Precompute node/edge arrays & grid coordinates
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
    length_m = [
        round(math.hypot(node_xy[head[i]][0] - node_xy[tail[i]][0], node_xy[head[i]][1] - node_xy[tail[i]][1]), 1)
        for i in range(len(edges_raw))
    ]
    seg_cell_fl = [
        [(int(s["cell"]), math.floor(D[i] * float(s["end"]))) for s in e["segments"]]
        for i, e in enumerate(edges_raw)
    ]
    source_ways = [int(e["source_way"]) if e.get("source_way") is not None else None for e in edges_raw]
    edge_names: list[str | None] = []
    edge_classes: list[str | None] = []
    for sw in source_ways:
        info = roadnames.get(str(sw)) if sw is not None else None
        if info:
            nm = info.get("name")
            if not nm and info.get("refs"):
                nm = f"Route {info['refs'][0]}"
            edge_names.append(nm)
            edge_classes.append(info.get("class"))
        else:
            edge_names.append(None)
            edge_classes.append(None)

    forbidden = {
        (eidx[a], eidx[b])
        for a, b in raw.get("forbidden_turns", [])
        if a in eidx and b in eidx
    }

    # Load Choi arrival_time_hours.tif from /Users/jp/Desktop/wildfire/data (READ ONLY),
    # with read-only fallback to WFG_REPO Choi KFS_01 375m raster clipped to [128.55, 128.85] lon.
    import rasterio
    choi_path = WILDFIRE_DATA / "regions/uiseong_andong_2025/arrival_time_hours.tif"
    use_fallback_clip = False
    if not choi_path.exists():
        alt_choi = WFG_REPO / "research/harness-2026-11/data-fetch/small/choi2026_kfs01/KFS_01_pswt_ok_toa.tif"
        if alt_choi.exists():
            choi_path = alt_choi
            use_fallback_clip = True
    with rasterio.open(choi_path) as src:
        arr = src.read(1)
        tf = src.transform
    r_idx = np.floor((tf.f - cy_flat) / (-tf.e)).astype(int)
    c_idx = np.floor((cx_flat - tf.c) / tf.a).astype(int)
    valid = (r_idx >= 0) & (r_idx < arr.shape[0]) & (c_idx >= 0) & (c_idx < arr.shape[1])
    if use_fallback_clip:
        from rasterio.warp import transform as _rio_transform
        lons_c, _ = _rio_transform("EPSG:5179", "EPSG:4326", cx_flat.tolist(), cy_flat.tolist())
        lons_arr = np.asarray(lons_c, dtype=float)
        valid = valid & (lons_arr >= 128.55) & (lons_arr <= 128.85)
    choi_arr_hours = np.full(cx_flat.shape, np.inf)
    choi_arr_hours[valid] = np.where(np.isfinite(arr[r_idx[valid], c_idx[valid]]), arr[r_idx[valid], c_idx[valid]], np.inf)

    _UISEONG_CACHE.update({
        "raw": raw, "places": places, "hrsl": hrsl, "mois": mois, "discs": discs,
        "abstain_map": abstain_map, "nidx": nidx, "node_xy": node_xy, "node_cell": node_cell,
        "grid": (X0, Y0, RES, W, Hh), "cxy": (cx_flat, cy_flat),
        "tail": tail, "head": head, "D": D, "rev_edge": rev_edge, "length_m": length_m,
        "seg_cell_fl": seg_cell_fl, "source_ways": source_ways, "edge_names": edge_names,
        "edge_classes": edge_classes, "forbidden": forbidden, "choi_arr_hours": choi_arr_hours,
    })
    return _UISEONG_CACHE


def _measured_spread_class(discs: list[dict], T: datetime) -> tuple[str, float | None]:
    cut = T - timedelta(hours=3)
    prior = [d for d in discs if d["t"] < cut]
    new = [d for d in discs if cut <= d["t"] < T]
    if not prior:
        return "all", None
    PX = np.array([d["x"] for d in prior])
    PY = np.array([d["y"] for d in prior])
    PR = np.array([d["r_m"] for d in prior])
    spread = 0.0
    for d in new:
        dd = max(0.0, float((np.hypot(PX - d["x"], PY - d["y"]) - PR).min()))
        if dd <= 5000.0:
            spread = max(spread, dd)
    km = spread / 1000.0
    cls = "quiet" if km < 1.0 else ("slow" if km < 3.0 else "running")
    return cls, km


def _cell_block_from_discs(cxy: tuple[np.ndarray, np.ndarray], discs: list[dict], T: datetime, H: int, arm: str) -> tuple[dict[int, int], tuple[float, float] | None, dict]:
    cx, cy = cxy
    sel = [x for x in discs if x["t"] < T]
    if not sel:
        return {}, None, {"arm": arm}
    d = np.full(cx.shape, np.inf)
    X = np.array([x["x"] for x in sel])
    Y = np.array([x["y"] for x in sel])
    Rr = np.array([x["r_m"] for x in sel])
    for i in range(0, len(sel), 2000):
        dd = np.sqrt((cx[:, None] - X[None, i:i + 2000]) ** 2 + (cy[:, None] - Y[None, i:i + 2000]) ** 2) - Rr[None, i:i + 2000]
        d = np.minimum(d, np.maximum(dd, 0.0).min(1))

    # Fire head: centroid of newest 3-hour detections (or all detections if none new)
    recent = [x for x in sel if x["t"] >= T - timedelta(hours=3)] or sel
    head_xy = (float(np.mean([x["x"] for x in recent])), float(np.mean([x["y"] for x in recent])))

    if arm == "MEASURED":
        cls, km = _measured_spread_class(discs, T)
        r5, r8 = MEASURED_R_KM[cls]
        r5_m, r8_m = r5 * 1000.0, r8 * 1000.0
        meta = {"arm": "MEASURED", "spread_class": cls, "prior3_km": km, "r5_km": r5, "r8_km": r8}
        close_s: dict[int, int] = {}
        for c in range(len(d)):
            dm = float(d[c])
            if not math.isfinite(dm) or dm > r8_m:
                continue
            if dm <= r5_m:
                sec = dm / r5_m * 5.0 * 3600.0
            else:
                sec = (5.0 + (dm - r5_m) / (r8_m - r5_m) * 3.0) * 3600.0
            if sec <= H:
                close_s[c] = int(math.ceil(sec))
        return close_s, head_xy, meta
    elif arm == "RUNNING":
        # Frozen HOTSPOT_RULE.md: 8.2 km/h linear
        v_ms = 8200.0 / 3600.0
        meta = {"arm": "RUNNING", "speed_kmh": 8.2}
        close_s = {}
        for c in range(len(d)):
            dm = float(d[c])
            if math.isfinite(dm):
                sec = dm / v_ms
                if sec <= H:
                    close_s[c] = int(math.ceil(sec))
        return close_s, head_xy, meta
    else:
        raise ValueError(f"Unsupported arm: {arm}")


def load_uiseong_andong_snapshot(
    issue_utc: str,
    *,
    source: str = "fire_discs",
    arm: str = "MEASURED",
    H: int = 8 * 3600,
    tau_load: int = 600,
) -> RealSnapshot:
    """Load an Uiseong-Andong (2025-03-25) snapshot as a DynamicGraph + RoundTripTask + metadata."""
    st = _load_uiseong_static()
    T = datetime.fromisoformat(issue_utc)
    if T.tzinfo is None:
        T = T.replace(tzinfo=timezone.utc)
    kst = T + timedelta(hours=9)
    kst_label = kst.strftime("%Y-%m-%d %H:%M KST")

    if source == "fire_discs":
        close_s, fire_head_xy, fire_meta = _cell_block_from_discs(st["cxy"], st["discs"], T, H, arm)
        ab_key = ("DET", T.strftime("%Y-%m-%d %H:%M:%S"))
        data_src = f"fire_discs_{arm}"
    elif source == "choi_raster":
        t0_choi = datetime(2025, 3, 22, 2, 24, tzinfo=timezone.utc)
        h_since = (T - t0_choi).total_seconds() / 3600.0
        arr_h = st["choi_arr_hours"]
        dt_s = (arr_h - h_since) * 3600.0
        close_s = {}
        cx, cy = st["cxy"]
        active_xs, active_ys = [], []
        for c in range(len(dt_s)):
            v = float(dt_s[c])
            if math.isfinite(v):
                if v <= 0:
                    close_s[c] = 0
                elif v <= H:
                    close_s[c] = int(math.ceil(v))
                    if v <= 3600.0:
                        active_xs.append(float(cx[c]))
                        active_ys.append(float(cy[c]))
        fire_head_xy = (float(np.mean(active_xs)), float(np.mean(active_ys))) if active_xs else None
        fire_meta = {"source": "wildfire/data/regions/uiseong_andong_2025/arrival_time_hours.tif"}
        ab_key = ("CHOI", T.strftime("%Y-%m-%d %H:%M:%S"))
        data_src = "choi_arrival_raster"
    else:
        raise ValueError(f"Unknown source: {source}")

    # Extreme-regime / human-review flag from kcf-abstain
    ab_info = st["abstain_map"].get(ab_key) or st["abstain_map"].get(("CHOI", T.strftime("%Y-%m-%d %H:%M:%S")))
    if ab_info is not None:
        hr_req = bool(ab_info["abstain"])
        if hr_req:
            hr_reason = (
                f"kcf-abstain score={ab_info['score']:.5f} <= 0.0107 "
                f"(trigger={ab_info['min_predictor']}, w850={ab_info['w850_ms']:.1f} m/s, prior3={ab_info['prior3_km']:.1f} km)"
            )
        else:
            hr_reason = (
                f"routine regime (kcf-abstain score={ab_info['score']:.5f} > 0.0107, "
                f"w850={ab_info['w850_ms']:.1f} m/s)"
            )
    else:
        hr_req = True
        hr_reason = "not scored in kcf-abstain; default human review"

    n_nodes = len(st["node_xy"])
    E = len(st["tail"])
    node_cell = st["node_cell"]

    # Build edge blocking B[e] using exact WildfireGuardian segment contact rule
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

    # Build villages and shelters
    nidx = st["nidx"]
    village_meta: dict[int, VillageMeta] = {}
    shelter_meta: dict[int, ShelterMeta] = {}
    for feat in st["places"]:
        p = feat["properties"]
        if not p.get("checkable"):
            continue
        role = p.get("role")
        enode_str = p["entry"]["node"]
        if enode_str not in nidx:
            continue
        nid = nidx[enode_str]
        lon, lat = float(p["entry"]["lon"]), float(p["entry"]["lat"])
        xy = st["node_xy"][nid]
        b_node = close_s.get(node_cell[nid])

        if role == "origin":
            if nid in village_meta:
                continue
            pid = p["id"]
            pop = float(st["hrsl"].get(pid, 100.0))
            m_row = st["mois"].get(pid)
            r65 = float(m_row["residents65"]) if (m_row and m_row.get("residents65")) else round(0.35 * min(pop, 400.0), 1)
            vuln = bool(p.get("vulnerable", False))
            # Realistic assisted-pickup demand (12% of 65+ elderly residents, or 20% capped at 24 for care facilities)
            if vuln:
                demand = max(12, min(24, int(round(0.20 * min(pop, 150.0)))))
            else:
                demand = max(4, min(28, int(round(0.12 * r65))))
            name = p.get("name") or f"{p.get('category', 'facility')} [{pid}]"
            sig = (p.get("sigungu") or {}).get("ko") or ""
            village_meta[nid] = VillageMeta(
                node=nid, place_id=pid, name=name, area=sig,
                demand_residents=demand, pop_total=round(pop, 1), residents65=round(r65, 1),
                vulnerable=vuln, lonlat=(lon, lat), xy=xy, fire_arrival_s=b_node,
            )
        elif role == "destination":
            if nid in shelter_meta:
                continue
            name = p.get("name") or p["id"]
            # Default constrained shelter capacity: 24 assisted-pickup residents (~3 full 8-seat vanloads)
            shelter_meta[nid] = ShelterMeta(
                node=nid, shelter_id=p["id"], name=name, capacity=24,
                lonlat=(lon, lat), xy=xy, fire_arrival_s=b_node,
            )

    # Filter to shelters that remain open past shelter dwell at t=0
    safe_shelters = [
        sn for sn, sm in sorted(shelter_meta.items())
        if sm.fire_arrival_s is None or sm.fire_arrival_s > DWELL_SHELTER_S
    ]
    safe_shelter_set = set(safe_shelters)

    # Choose staging depots: safe northern Andong hub + southern Uiseong hub (never burned within H)
    # Primary staging depot: safest school hub in Andong city (north) or Uiseong (south) with fire_arrival_s is None
    unburned_shelters = [sm for sm in shelter_meta.values() if sm.fire_arrival_s is None]
    if not unburned_shelters:
        unburned_shelters = [shelter_meta[sn] for sn in safe_shelters]
    # Pick north hub (highest y, e.g. Andong) and south/east hub (lowest y or highest x)
    north_hub = max(unburned_shelters, key=lambda s: (s.xy[1], -abs(s.xy[0] - 1110000.0)))
    south_hub = min(unburned_shelters, key=lambda s: (s.xy[1], abs(s.xy[0] - 1108000.0)))
    east_hub = max(unburned_shelters, key=lambda s: (s.xy[0], s.xy[1]))
    staging_list = []
    staging_names: dict[int, str] = {}
    for hub in (north_hub, south_hub, east_hub):
        if hub.node not in staging_names:
            staging_list.append(hub.node)
            staging_names[hub.node] = hub.name
    primary_depot = staging_list[0]

    # Waitability, VBlock, W, and shelter acceptance A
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
        length_m=st["length_m"],
        reverse_edge=st["rev_edge"],
        node_xy=st["node_xy"],
        edge_names=st["edge_names"],
        edge_classes=st["edge_classes"],
        source_ways=st["source_ways"],
    )

    # Only include villages not already burning at t=0 (and keep full list in meta)
    villages_sorted = sorted(village_meta)
    task = RoundTripTask(
        depot=primary_depot,
        villages=villages_sorted,
        tau_load=tau_load,
        depot_ready_t=0,
        shelters=safe_shelters,
    )

    snap_id = f"uiseong_{source}_{T.strftime('%Y%m%dT%H%MZ')}_{kst.strftime('%H%MKST')}"
    node_fa = {u: int(close_s[node_cell[u]]) for u in range(n_nodes) if node_cell[u] in close_s}
    fire_meta = dict(fire_meta)
    fire_meta.update({
        "wind_ms": float(ab_info["w850_ms"]) if (ab_info is not None and ab_info.get("w850_ms") is not None) else None,
        "wind_source": "kcf_abstain_w850_ms",
        "local_hour": int(kst.hour),
        "local_tz": "KST",
        "node_fire_arrival_s": node_fa,
    })
    return RealSnapshot(
        event="uiseong_andong_2025",
        snapshot_id=snap_id,
        issue_label=f"{kst_label} ({source})",
        data_source=data_src,
        graph=g,
        task=task,
        staging_depots=staging_list,
        staging_names=staging_names,
        village_meta=village_meta,
        shelter_meta=shelter_meta,
        fire_head_xy=fire_head_xy,
        human_review_required=hr_req,
        human_review_reason=hr_reason,
        extra=fire_meta,
    )


# ---------------------------------------------------------------------------
# Camp Fire (Paradise, 8 Nov 2018) Loader
# ---------------------------------------------------------------------------

_CAMP_CACHE: dict = {}

CAMP_ISSUES_MIN = {
    "07:30": 450,
    "08:00": 480,
    "08:30": 510,
    "09:00": 540,
    "11:00": 660,
}


def _load_camp_static() -> dict:
    if _CAMP_CACHE:
        return _CAMP_CACHE

    graph_path = CACHE / "paradise_graph.json"
    if not graph_path.exists():
        raise FileNotFoundError(
            f"Paradise graph not cached at {graph_path}; run scripts/fetch_paradise_data.py first."
        )
    raw = json.loads(graph_path.read_text(encoding="utf-8"))
    roadnames = json.loads((CACHE / "paradise_roadnames.json").read_text(encoding="utf-8"))
    meta = json.loads((CACHE / "paradise_meta.json").read_text(encoding="utf-8"))
    arr_npz = np.load(CACHE / "paradise_arrival.npz")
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

    _CAMP_CACHE.update({
        "raw": raw, "meta": meta, "A_min": A_min, "nidx": nidx, "node_xy": node_xy,
        "node_cell": node_cell, "cxy": (cx_flat, cy_flat), "tail": tail, "head": head,
        "D": D, "rev_edge": rev_edge, "length_m": length_m, "seg_cell_fl": seg_cell_fl,
        "source_ways": source_ways, "edge_names": edge_names, "edge_classes": edge_classes,
        "forbidden": forbidden,
    })
    return _CAMP_CACHE


def load_camp_fire_snapshot(
    issue_hhmm: str = "08:00",
    *,
    H: int = 8 * 3600,
    tau_load: int = 600,
) -> RealSnapshot:
    """Load a Camp Fire (Paradise, 8 Nov 2018) snapshot matching kcf-validate/paradise."""
    st = _load_camp_static()
    tmin = CAMP_ISSUES_MIN[issue_hhmm]
    A_min = st["A_min"]
    cx, cy = st["cxy"]

    close_s: dict[int, int] = {}
    head_xs, head_ys = [], []
    for c in range(len(A_min)):
        a = float(A_min[c])
        if not math.isfinite(a):
            continue
        sec = math.ceil((a - tmin) * 60.0)
        if sec <= 0:
            close_s[c] = 0
        elif sec <= H:
            close_s[c] = sec
            if sec <= 1800:
                head_xs.append(float(cx[c]))
                head_ys.append(float(cy[c]))
    fire_head_xy = (float(np.mean(head_xs)), float(np.mean(head_ys))) if head_xs else None

    n_nodes = len(st["node_xy"])
    E = len(st["tail"])
    node_cell = st["node_cell"]
    nidx = st["nidx"]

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
        # Deterministic neighborhood assisted-pickup demand (ASSUMED: 8-16 mobility-limited residents per 750 m cluster)
        h_val = sum(ord(ch) for ch in o["id"]) % 3
        demand = 8 + 4 * h_val  # 8, 12, or 16 assisted-pickup residents
        village_meta[nid] = VillageMeta(
            node=nid, place_id=o["id"], name=o["name"], area="Paradise/Butte",
            demand_residents=demand, pop_total=180.0, residents65=45.0,
            vulnerable=False, lonlat=(float(o["lon"]), float(o["lat"])),
            xy=(float(o["x"]), float(o["y"])), fire_arrival_s=b_node,
        )

    shelter_meta: dict[int, ShelterMeta] = {}
    for s in st["meta"]["shelters"]:
        nid = nidx[s["entry_node_id"]]
        if nid in shelter_meta:
            continue
        b_node = close_s.get(node_cell[nid])
        shelter_meta[nid] = ShelterMeta(
            node=nid, shelter_id=s["id"], name=s["name"], capacity=24,
            lonlat=(float(s["lon"]), float(s["lat"])), xy=(float(s["x"]), float(s["y"])),
            fire_arrival_s=b_node,
        )

    safe_shelters = [
        sn for sn, sm in sorted(shelter_meta.items())
        if sm.fire_arrival_s is None or sm.fire_arrival_s > DWELL_SHELTER_S
    ]
    safe_shelter_set = set(safe_shelters)

    # Staging depots in Chico (west along Skyway/Neal Rd) and Oroville/south (along Pentz Rd/SR-70)
    # Paradise centroid approx (617000, 4401000) in EPSG:32610; Chico is west (~598000, 4399000)
    paradise_xy = (617500.0, 4401500.0)
    unburned = [sm for sm in shelter_meta.values() if sm.fire_arrival_s is None]
    # Closest safe staging shelter on Chico/west side (x < 610000) & closest on south side (y < 4395000)
    west_cands = [s for s in unburned if s.xy[0] < 610000.0] or unburned
    south_cands = [s for s in unburned if s.xy[1] < 4395000.0] or unburned
    chico_hub = min(west_cands, key=lambda s: math.hypot(s.xy[0] - paradise_xy[0], s.xy[1] - paradise_xy[1]))
    south_hub = min(south_cands, key=lambda s: math.hypot(s.xy[0] - paradise_xy[0], s.xy[1] - paradise_xy[1]))
    staging_list = [chico_hub.node]
    staging_names = {chico_hub.node: f"Chico Staging ({chico_hub.name})"}
    if south_hub.node != chico_hub.node:
        staging_list.append(south_hub.node)
        staging_names[south_hub.node] = f"South Staging ({south_hub.name})"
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

    g = DynamicGraph(
        H=H, n_nodes=n_nodes, tail=st["tail"], head=st["head"], D=st["D"],
        waitable=waitable, forbidden=st["forbidden"], B=B, W=W, VBlock=VBlock, A=A,
        length_m=st["length_m"], reverse_edge=st["rev_edge"], node_xy=st["node_xy"],
        edge_names=st["edge_names"], edge_classes=st["edge_classes"], source_ways=st["source_ways"],
    )
    task = RoundTripTask(
        depot=primary_depot,
        villages=sorted(village_meta),
        tau_load=tau_load,
        depot_ready_t=0,
        shelters=safe_shelters,
    )

    # Extreme-regime gate: Camp Fire morning 07:30-09:00 PST Jarbo Gap NE wind-driven run (>22 m/s gusts, >11 km/90 min)
    is_extreme = tmin <= 540
    hr_reason = (
        "Jarbo Gap NE wind-driven run (gusts >22 m/s, >11 km in 90 min; exceeds kcf-abstain calibration range)"
        if is_extreme
        else "post-initial-run late morning transition (lower spread rate; still reconstructed field)"
    )
    # NIST TN 2135 Jarbo Gap RAWS gust estimates (50-52 mph = 22.4-23.2 m/s during 07:30-09:00 PST morning run)
    camp_gust_ms = {
        "07:30": 23.2,
        "08:00": 23.2,
        "08:30": 22.8,
        "09:00": 22.4,
        "11:00": 16.0,
    }.get(issue_hhmm, 22.5)
    node_fa = {u: int(close_s[node_cell[u]]) for u in range(n_nodes) if node_cell[u] in close_s}

    return RealSnapshot(
        event="camp_fire_2018",
        snapshot_id=f"camp_20181108_{issue_hhmm.replace(':', '')}PST",
        issue_label=f"2018-11-08 {issue_hhmm} PST",
        data_source="nist_tn2135_rbf",
        graph=g,
        task=task,
        staging_depots=staging_list,
        staging_names=staging_names,
        village_meta=village_meta,
        shelter_meta=shelter_meta,
        fire_head_xy=fire_head_xy,
        human_review_required=is_extreme,
        human_review_reason=hr_reason,
        extra={
            "issue_min_pst": tmin,
            "wind_ms": float(camp_gust_ms),
            "wind_source": "nist_tn2135_jarbo_gap_gust_ms",
            "local_hour": int(tmin // 60),
            "local_tz": "PST",
            "node_fire_arrival_s": node_fa,
        },
    )
