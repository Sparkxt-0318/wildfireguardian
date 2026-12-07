"""Allowlist-first reader for GOFER v0.2 GOFERC_fireProg (F-b, see PROTOCOL.md section 2).

The GOFER file holds 28 fires, 7 of which are sealed (H-test). This reader never decodes a sealed row:
1. It reads ONLY the `fname` field of each DBF record (fixed byte offsets) and keeps the record indices whose name is
   in ALLOWLIST.
2. For those indices only, it reads the `tUTC` field and the polygon geometry (via the SHX offset table).
No other field and no sealed record's time or geometry is ever read. Pure stdlib + numpy (pyshp install was blocked).

    python gofer_allowlist.py --gofer RUN/cache/F-b/gofer/GOFER --out RUN/work/F-b/gofer_arrival

Writes one <fire>.npz per allowlisted fire: A (int32 arrival hour index, NEVER if unburned), transform (EPSG:3310,
375 m), t0 (first perimeter time, UTC), hours (number of hourly perimeters), lonlat centroid of the final perimeter.
"""
import argparse
import json
import struct
from pathlib import Path

import numpy as np

H_DEV = ("Beckwourth Complex", "Bobcat", "CZU Lightning Complex", "Glass", "July Complex", "KNP Complex",
         "LNU Lightning Complex", "Slater and Devil", "Tamarack", "Zogg")
FIT_GOFER = ("Antelope", "August Complex", "Dixie", "McCash", "Monument", "North Complex", "Red Salmon Complex",
             "River Complex", "SQF Complex")          # Creek is a FIT fire but an F-b TEST fire: excluded
ALLOWLIST = frozenset(H_DEV + FIT_GOFER)
CELL_M = 375.0
NEVER = np.iinfo(np.int32).max


def dbf_layout(path):
    with open(path, "rb") as f:
        n, hl, rl = struct.unpack("<IHH", f.read(32)[4:12])
        fields, off = {}, 1  # byte 0 of each record is the deletion flag
        while True:
            d = f.read(32)
            if d[0] == 0x0D:
                break
            name = d[:11].split(b"\0")[0].decode()
            fields[name] = (off, d[16])
            off += d[16]
    return n, hl, rl, fields


def allowlisted_indices(dbf, allow=ALLOWLIST):
    """Step 1: read only the fname column. Returns {fire: [record indices]} for allowlisted fires, and the count of
    records not allowlisted (never decoded further)."""
    n, hl, rl, fields = dbf_layout(dbf)
    off, ln = fields["fname"]
    keep, skipped = {}, 0
    with open(dbf, "rb") as f:
        for i in range(n):
            f.seek(hl + i * rl + off)
            name = f.read(ln).decode("latin-1").strip()
            if name in allow:
                keep.setdefault(name, []).append(i)
            else:
                skipped += 1
    return keep, skipped


def read_field(dbf, idx, field):
    n, hl, rl, fields = dbf_layout(dbf)
    off, ln = fields[field]
    out = []
    with open(dbf, "rb") as f:
        for i in idx:
            f.seek(hl + i * rl + off)
            out.append(f.read(ln).decode("latin-1").strip())
    return out


def read_rings(shp, shx, i):
    """Polygon rings (list of (k,2) lon/lat arrays) of SHP record i, located via the SHX offset table."""
    with open(shx, "rb") as fx:
        fx.seek(100 + 8 * i)
        off_words, _ = struct.unpack(">ii", fx.read(8))
    with open(shp, "rb") as fs:
        fs.seek(off_words * 2 + 8)
        stype = struct.unpack("<i", fs.read(4))[0]
        if stype == 0:
            return []
        assert stype in (5, 15, 25), f"unexpected shape type {stype}"
        fs.read(32)
        nparts, npts = struct.unpack("<ii", fs.read(8))
        parts = list(struct.unpack(f"<{nparts}i", fs.read(4 * nparts))) + [npts]
        pts = np.frombuffer(fs.read(16 * npts), "<f8").reshape(npts, 2)
    return [pts[parts[k]:parts[k + 1]] for k in range(nparts)]


def rasterise_fire(ring_lists):
    """Even-odd rasterisation of each hourly perimeter on a 375 m EPSG:3310 grid -> arrival hour index."""
    from pyproj import Transformer
    from rasterio.features import rasterize
    from rasterio.transform import from_origin
    from shapely.geometry import Polygon
    tr = Transformer.from_crs(4326, 3310, always_xy=True)
    proj = [[np.column_stack(tr.transform(r[:, 0], r[:, 1])) for r in rings] for rings in ring_lists]
    allxy = np.concatenate([r for rings in proj for r in rings])
    minx, miny = allxy.min(0)
    maxx, maxy = allxy.max(0)
    pad = 40 * CELL_M  # 15 km pad so that bearings/distances near the edge stay on grid
    x0 = np.floor((minx - pad) / CELL_M) * CELL_M
    y1 = np.ceil((maxy + pad) / CELL_M) * CELL_M
    w = int(np.ceil((maxx + pad - x0) / CELL_M))
    h = int(np.ceil((y1 - (miny - pad)) / CELL_M))
    tf = from_origin(x0, y1, CELL_M, CELL_M)
    A = np.full((h, w), NEVER, np.int32)
    for k, rings in enumerate(proj):
        m = np.zeros((h, w), bool)
        for r in rings:
            if len(r) < 4:
                continue
            m ^= rasterize([(Polygon(r), 1)], out_shape=(h, w), transform=tf, fill=0, dtype="uint8").astype(bool)
        A[(A == NEVER) & m] = k
    return A, tf


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gofer", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    base = Path(a.gofer) / "GOFER_Combined"
    dbf, shp, shx = (base / f"GOFERC_fireProg.{e}" for e in ("dbf", "shp", "shx"))
    keep, skipped = allowlisted_indices(dbf)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    log = dict(allowlist=sorted(ALLOWLIST), found=sorted(keep), records_not_allowlisted_never_decoded=skipped)
    for fire, idx in sorted(keep.items()):
        t = np.array(read_field(dbf, idx, "tUTC"), dtype="datetime64[s]")
        o = np.argsort(t)
        idx, t = [idx[j] for j in o], t[o]
        hrs = (t - t[0]).astype(float) / 3600
        assert np.allclose(hrs, np.arange(len(t))), f"{fire}: non-hourly steps"
        rings = [read_rings(shp, shx, i) for i in idx]
        A, tf = rasterise_fire(rings)
        last = np.concatenate(rings[-1])
        cen = last.mean(0)
        np.savez_compressed(out / f"{fire.replace(' ', '_')}.npz", A=A, transform=np.array(tf)[:6],
                            t0=str(t[0]), hours=len(t), lonlat=cen)
        print(f"{fire:24s} records {len(idx):4d} grid {A.shape}", flush=True)
    (out / "allowlist_log.json").write_text(json.dumps(log, indent=1))


if __name__ == "__main__":
    main()
