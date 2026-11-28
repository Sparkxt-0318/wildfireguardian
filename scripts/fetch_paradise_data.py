"""Fetch Overture Maps 2026-10-21.0 transportation segments & places for Paradise/Chico (Camp Fire 2018)
and build the road graph + road-name table + shelters/origins + RBF fire arrival field.

Read-only inputs from /Users/jp/wildfireguardian-forecast/research/kcf-validate/out/paradise/geocoded_progression.csv.
Outputs stored in data_cache/ (gitignored).
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BBOX = (-121.95, -121.45, 39.65, 39.95)  # lon0, lon1, lat0, lat1 (PROTOCOL.md amendment 9)
RELEASE = "overturemaps-us-west-2/release/2026-10-21.0"
CACHE = Path(__file__).resolve().parents[1] / "data_cache"
PARADISE_OUT = Path("/Users/jp/wildfireguardian-forecast/research/kcf-validate/out/paradise")
EXPECTED_GRAPH_SHA256 = "78c0a8f610e3fb9be74f07c2f6a54c108bdff3ff54aa429f75e525fd0b632090"

SPEED_KMH = {
    "motorway": 100,
    "trunk": 80,
    "primary": 70,
    "secondary": 60,
    "tertiary": 50,
    "unclassified": 40,
    "residential": 30,
    "living_street": 15,
}
RES = 375.0


def fetch_overture_theme(subpath: str, out_parquet: Path, columns: list[str] | None = None, part_indices: list[int] | None = None) -> None:
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.fs as pafs
    import pyarrow.parquet as pq

    if out_parquet.exists():
        print(f"cached: {out_parquet}", flush=True)
        return
    X0, X1, Y0, Y1 = BBOX
    fs = pafs.S3FileSystem(anonymous=True, region="us-west-2")
    rel = f"{RELEASE}/{subpath}/"
    sel = sorted(s.path for s in fs.get_file_info(pafs.FileSelector(rel)))
    if part_indices is not None:
        sel = [sel[i] for i in part_indices if i < len(sel)]
    print(f"{subpath}: scanning {len(sel)} STAC-filtered file(s)", flush=True)

    def stats(path: str):
        f = pq.ParquetFile(path, filesystem=fs)
        md = f.metadata
        names = [md.schema.column(i).path for i in range(md.num_columns)]
        ix = {n: names.index(n) for n in ("bbox.xmin", "bbox.xmax", "bbox.ymin", "bbox.ymax")}
        keep = []
        for g in range(md.num_row_groups):
            rg = md.row_group(g)
            s = {k: rg.column(i).statistics for k, i in ix.items()}
            if s["bbox.xmin"].min < X1 and s["bbox.xmax"].max > X0 and s["bbox.ymin"].min < Y1 and s["bbox.ymax"].max > Y0:
                keep.append(g)
        return path, keep

    t0 = time.time()
    res = [stats(p) for p in sel]
    res = [r for r in res if r[1]]
    print(f"{subpath}: matched {len(res)} files, {sum(len(k) for _, k in res)} row groups ({time.time() - t0:.1f}s)", flush=True)

    tabs = []
    read_cols = list(set((columns or []) + ["bbox"])) if columns else None
    for path, keep in res:
        f = pq.ParquetFile(path, filesystem=fs)
        tb = f.read_row_groups(keep, columns=read_cols)
        b = tb.column("bbox")
        m = pc.and_(
            pc.and_(pc.less(pc.struct_field(b, "xmin"), X1), pc.greater(pc.struct_field(b, "xmax"), X0)),
            pc.and_(pc.less(pc.struct_field(b, "ymin"), Y1), pc.greater(pc.struct_field(b, "ymax"), Y0)),
        )
        tb = tb.filter(m)
        if tb.num_rows > 0:
            tabs.append(tb)
    full = pa.concat_tables(tabs)
    out_parquet.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(full, out_parquet)
    print(f"wrote {out_parquet} ({full.num_rows} rows, {time.time() - t0:.1f}s)", flush=True)


def export_parquet_to_intermediate() -> None:
    """Export minimal fields from parquet to JSON/hex-WKB so wfg311 (without pyarrow) can build the graph."""
    import pyarrow.parquet as pq

    seg_pq = CACHE / "paradise_segments.parquet"
    pl_pq = CACHE / "paradise_places.parquet"
    fetch_overture_theme(
        "theme=transportation/type=segment",
        seg_pq,
        columns=["id", "class", "subtype", "connectors", "names", "geometry"],
        part_indices=[16, 17],
    )
    fetch_overture_theme(
        "theme=places/type=place",
        pl_pq,
        columns=["id", "names", "basic_category", "geometry"],
        part_indices=[2],
    )

    seg_json = CACHE / "paradise_segments_raw.json"
    if not seg_json.exists():
        t = pq.read_table(seg_pq, columns=["id", "class", "subtype", "connectors", "names", "geometry"])
        rows = []
        for sid, cl, st, cn, nm, g in zip(
            t.column("id").to_pylist(),
            t.column("class").to_pylist(),
            t.column("subtype").to_pylist(),
            t.column("connectors").to_pylist(),
            t.column("names").to_pylist(),
            t.column("geometry").to_pylist(),
        ):
            if st != "road" or cl not in SPEED_KMH or not cn or len(cn) < 2:
                continue
            primary_name = (nm or {}).get("primary") if isinstance(nm, dict) else None
            rows.append({
                "id": sid,
                "class": cl,
                "connectors": cn,
                "name": primary_name,
                "wkb_hex": g.hex(),
            })
        seg_json.write_text(json.dumps(rows))
        print(f"exported {len(rows)} road segments -> {seg_json}", flush=True)

    pl_json = CACHE / "paradise_places_raw.json"
    if not pl_json.exists():
        t = pq.read_table(pl_pq, columns=["names", "basic_category", "geometry"])
        rows = []
        for nm, cat, g in zip(
            t.column("names").to_pylist(),
            t.column("basic_category").to_pylist(),
            t.column("geometry").to_pylist(),
        ):
            if not cat or not any(k in cat for k in ("school", "hospital", "place_of_worship", "community", "shelter")):
                continue
            rows.append({
                "name": (nm or {}).get("primary") or "",
                "basic_category": cat,
                "wkb_hex": g.hex(),
            })
        pl_json.write_text(json.dumps(rows))
        print(f"exported {len(rows)} candidate shelter places -> {pl_json}", flush=True)


def build_paradise_graph_and_field() -> None:
    """Build exact Paradise graph (matching build_graph.py) + road names + fire arrival field + origins/shelters."""
    import numpy as np
    import shapely
    from pyproj import Transformer
    from scipy.interpolate import RBFInterpolator
    from scipy.spatial import Delaunay, cKDTree
    from shapely.geometry import LineString
    from shapely.ops import substring

    TO_UTM = Transformer.from_crs(4326, 32610, always_xy=True)
    TO_LL = Transformer.from_crs(32610, 4326, always_xy=True)

    raw_segs = json.loads((CACHE / "paradise_segments_raw.json").read_text())
    segs = []
    way_names: dict[str, dict] = {}
    for row in raw_segs:
        geom = shapely.from_wkb(bytes.fromhex(row["wkb_hex"]))
        if geom.geom_type != "LineString":
            continue
        xs, ys = TO_UTM.transform(*zip(*geom.coords))
        line = LineString(list(zip(xs, ys)))
        if line.length < 1.0:
            continue
        sid = row["id"]
        way = int(hashlib.sha1(sid.encode()).hexdigest()[:8], 16)
        way_names[str(way)] = {"class": row["class"], "name": row["name"], "overture_id": sid}
        segs.append((sid, row["class"], row["connectors"], line))

    nodes: dict[str, tuple[float, float]] = {}
    pieces = []
    for sid, cl, cn, line in segs:
        cs = sorted({round(c["at"], 9): c["connector_id"] for c in cn}.items())
        pts = []
        for at, cid in cs:
            p = line.interpolate(at, normalized=True)
            nodes.setdefault(cid, (p.x, p.y))
            pts.append((at, cid))
        for k in range(len(pts) - 1):
            (a0, u), (a1, v) = pts[k], pts[k + 1]
            if u == v or a1 <= a0:
                continue
            sub = substring(line, a0, a1, normalized=True)
            if sub.geom_type != "LineString" or sub.length < 0.5:
                continue
            pieces.append((sid, k, cl, u, v, sub))

    parent = {n: n for n in nodes}

    def find(a: str) -> str:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for _, _, _, u, v, _ in pieces:
        ra, rb = find(u), find(v)
        if ra != rb:
            parent[ra] = rb
    comp: dict[str, list[str]] = {}
    for n in nodes:
        comp.setdefault(find(n), []).append(n)
    big = set(max(comp.values(), key=len))
    pieces = [p for p in pieces if p[3] in big and p[4] in big]
    used = {n for p in pieces for n in (p[3], p[4])}
    nodes = {n: xy for n, xy in nodes.items() if n in used}
    print(f"Paradise largest component: nodes={len(nodes)}, pieces={len(pieces)}", flush=True)

    xs = [xy[0] for xy in nodes.values()]
    ys = [xy[1] for xy in nodes.values()]
    x0 = math.floor(min(xs) / RES) * RES
    y0 = math.floor(min(ys) / RES) * RES
    W = int(math.ceil((max(xs) - x0) / RES)) + 1
    H = int(math.ceil((max(ys) - y0) / RES)) + 1

    def cells_along(line):
        co = list(line.coords)
        L = line.length
        bps = [(0.0, co[0])]
        cum = 0.0
        for (xa, ya), (xb, yb) in zip(co[:-1], co[1:]):
            d = math.hypot(xb - xa, yb - ya)
            if d == 0:
                continue
            ts = {0.0, 1.0}
            for ax, bx, o in ((xa, xb, x0), (ya, yb, y0)):
                if ax != bx:
                    lo, hi = sorted((ax, bx))
                    kk = math.ceil((lo - o) / RES)
                    while o + kk * RES < hi:
                        ts.add((o + kk * RES - ax) / (bx - ax))
                        kk += 1
            for tt in sorted(ts):
                if 0 < tt <= 1:
                    bps.append((cum + tt * d, (xa + tt * (xb - xa), ya + tt * (yb - ya))))
            cum += d
        out = []
        for (s0, p0), (s1, p1) in zip(bps[:-1], bps[1:]):
            if s1 - s0 <= 1e-9:
                continue
            mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
            c = int((my - y0) // RES) * W + int((mx - x0) // RES)
            f0, f1 = s0 / L, s1 / L
            if out and out[-1][0] == c:
                out[-1] = (c, out[-1][1], f1)
            else:
                out.append((c, f0, f1))
        out[-1] = (out[-1][0], out[-1][1], 1.0)
        return out

    edges, forb = [], []
    for n, (sid, k, cl, u, v, sub) in enumerate(pieces):
        speed = SPEED_KMH[cl] / 3.6
        ticks = max(1, math.ceil(sub.length / speed))
        cs = cells_along(sub)
        cs_rev = [(c, 1.0 - e, 1.0 - s) for c, s, e in reversed(cs)]
        ef, er = f"p{n}:f", f"p{n}:r"
        way = int(hashlib.sha1(sid.encode()).hexdigest()[:8], 16)
        edges.append({
            "id": ef, "u": "ov:" + u, "v": "ov:" + v, "travel_ticks": ticks, "reverse_edge": er,
            "segments": [{"cell": c, "start": round(s, 9), "end": round(e, 9)} for c, s, e in cs],
            "source_way": way, "direction_evidence": "overture_two_way_assumed",
            "length_m": round(sub.length, 1), "class": cl,
        })
        edges.append({
            "id": er, "u": "ov:" + v, "v": "ov:" + u, "travel_ticks": ticks, "reverse_edge": ef,
            "segments": [{"cell": c, "start": round(s, 9), "end": round(e, 9)} for c, s, e in cs_rev],
            "source_way": way, "direction_evidence": "overture_two_way_assumed",
            "length_m": round(sub.length, 1), "class": cl,
        })
        forb += [[ef, er], [er, ef]]

    graph = {
        "revision": "paradise-overture-20261021-two-way-grid375-dt1",
        "crs": "EPSG:32610",
        "grid": {"x0": x0, "y0": y0, "resolution": RES, "width": W, "height": H},
        "nodes": [{"id": "ov:" + n, "x": xy[0], "y": xy[1], "waitable": False} for n, xy in nodes.items()],
        "edges": edges,
        "forbidden_turns": forb,
        "mid_edge_reversal": False,
        "provenance": {
            "source": "Overture Maps transportation segments, release 2026-10-21.0 (OpenStreetMap-derived, ODbL); present-day network used as a proxy for November 2018",
            "license": "ODbL; https://www.openstreetmap.org/copyright",
            "speeds_kmh": SPEED_KMH,
            "assumptions": "all roads two-way; free-flow speeds by class; no congestion; service roads, tracks, paths excluded",
        },
    }
    graph_path = CACHE / "paradise_graph.json"
    graph_path.write_text(json.dumps(graph))
    sha = hashlib.sha256(graph_path.read_bytes()).hexdigest()
    print(f"wrote {graph_path}: nodes={len(graph['nodes'])}, edges={len(edges)}, sha256={sha}", flush=True)
    print(f"matches committed Paradise SHA256: {sha == EXPECTED_GRAPH_SHA256}", flush=True)

    (CACHE / "paradise_roadnames.json").write_text(json.dumps(way_names))

    # Build RBF arrival field + origins + shelters (exact match to paradise_run.py)
    def minutes(date: str, hhmm: str) -> int:
        d = {"11/8": 0, "11/9": 1440, "11/10": 2880}[date]
        hh, mm = hhmm.split(":")
        return d + int(hh) * 60 + int(mm)

    obs = {}
    with open(PARADISE_OUT / "geocoded_progression.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["rule"] == "NOT GEOCODED" or not r["start"] or r["date"] not in ("11/8", "11/9", "11/10"):
                continue
            key = (round(float(r["x"]) / 50), round(float(r["y"]) / 50))
            t = minutes(r["date"], r["start"])
            if key not in obs or t < obs[key][2]:
                obs[key] = (float(r["x"]), float(r["y"]), t)

    P = np.array([[o[0], o[1]] for o in obs.values()]) / 1000.0
    T = np.array([o[2] for o in obs.values()], float)
    rbf = RBFInterpolator(P, T, kernel="thin_plate_spline", smoothing=1.0)
    cx = x0 + (np.arange(W) + 0.5) * RES
    cy = y0 + (np.arange(H) + 0.5) * RES
    CX, CY = np.meshgrid(cx, cy)
    cells_xy = np.column_stack([CX.ravel() / 1000.0, CY.ravel() / 1000.0])
    d_obs, _ = cKDTree(P).query(cells_xy)
    reached = d_obs <= 2.0
    A = np.full(CX.size, np.inf)
    A[reached] = np.maximum(rbf(cells_xy[reached]), T.min())
    np.savez_compressed(CACHE / "paradise_arrival.npz", A_min=A, reached=reached, W=W, H=H, x0=x0, y0=y0, res=RES)

    # Origins & shelters
    gnodes = graph["nodes"]
    nid = {n["id"]: i for i, n in enumerate(gnodes)}
    nxy = np.array([[n["x"], n["y"]] for n in gnodes])
    inc_cls: dict[str, list[str]] = {}
    inc_road_names: dict[str, set[str]] = {}
    for e in edges:
        inc_cls.setdefault(e["u"], []).append(e["class"])
        nm = way_names.get(str(e["source_way"]), {}).get("name")
        if nm:
            inc_road_names.setdefault(e["u"], set()).add(nm)

    hull = Delaunay(P * 1000.0)
    ptree = cKDTree(P * 1000.0)
    cand_nodes = []
    for i, n in enumerate(gnodes):
        cls = inc_cls.get(n["id"], [])
        if len(cls) < 3 or sum(c in ("residential", "tertiary") for c in cls) < 2:
            continue
        p = nxy[i]
        near = hull.find_simplex(p[None, :])[0] >= 0 or ptree.query(p)[0] <= 2000.0
        if near:
            cand_nodes.append(n["id"])
    cand_nodes.sort()
    origins = []
    kept = []
    for nidn in cand_nodes:
        p = nxy[nid[nidn]]
        if all(math.hypot(p[0] - q[0], p[1] - q[1]) >= 750.0 for q in kept):
            kept.append(p)
            lon, lat = TO_LL.transform(p[0], p[1])
            rnames = sorted(inc_road_names.get(nidn, set()))
            label = " / ".join(rnames[:2]) if rnames else nidn
            origins.append({
                "id": nidn, "name": label, "roads": rnames,
                "entry_node_id": nidn, "x": float(p[0]), "y": float(p[1]),
                "lon": float(lon), "lat": float(lat),
            })

    raw_places = json.loads((CACHE / "paradise_places_raw.json").read_text())
    ntree = cKDTree(nxy)
    shel = []
    for row in raw_places:
        pt = shapely.from_wkb(bytes.fromhex(row["wkb_hex"]))
        px, py = TO_UTM.transform(pt.x, pt.y)
        d, j = ntree.query([px, py])
        if d > 500.0:
            continue
        c = int((py - y0) // RES) * W + int((px - x0) // RES)
        if not (0 <= c < A.size) or np.isfinite(A[c]):
            continue
        shel.append({
            "id": f"pl:{len(shel)}",
            "name": row["name"] or row["basic_category"],
            "category": row["basic_category"],
            "entry_node_id": gnodes[j]["id"],
            "x": float(px), "y": float(py),
            "lon": float(pt.x), "lat": float(pt.y),
        })
    by_entry = {}
    for s in shel:
        by_entry.setdefault(s["entry_node_id"], s)
    shel = sorted(by_entry.values(), key=lambda s: s["id"])
    (CACHE / "paradise_meta.json").write_text(json.dumps({"origins": origins, "shelters": shel}, indent=1))
    print(f"Paradise metadata saved: {len(origins)} origins, {len(shel)} shelters", flush=True)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode in ("export", "all"):
        export_parquet_to_intermediate()
    if mode in ("build", "all"):
        build_paradise_graph_and_field()
