"""Fetch a Copernicus GLO-30 DEM window per fire (keyless, AWS open data) by HTTP range reads of the COG tiles.

Window = final-perimeter bounding box widened by BUF_DEG_LAT / BUF_DEG_LON; read at 90 m (decimated 3x from 30 m).
Writes <out>/<fire>_dem.npz (z, lon0, lat0, dlon, dlat) and <out>/dem_fetch.json (tiles, bytes, times).
    python3 dem_fetch.py <rlf_root> <out_dir>
"""
import json, math, sys, time
from pathlib import Path
import numpy as np
import rasterio
from rasterio.windows import from_bounds
from rasterio.enums import Resampling

BASE = "https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_{t}_DEM/Copernicus_DSM_COG_10_{t}_DEM.tif"
BUF_DEG_LAT = 0.10
FIRES = ["camp_2018", "creek_2020", "palisades_2025", "eaton_2025"]
STEP = 1.0 / 1200  # 3 arc-second (about 90 m)


def bounds(rlf, fire):
    import shapely.geometry as sg
    from shapely.ops import unary_union
    g = json.load(open(Path(rlf) / "fires" / fire / "inputs" / "final_perimeter.geojson"))
    geoms = [sg.shape(f["geometry"]) for f in g["features"]] if "features" in g else [sg.shape(g)]
    w, s, e, n = unary_union(geoms).bounds
    bl = BUF_DEG_LAT
    bo = bl / math.cos(math.radians(s))
    return w - bo, s - bl, e + bo, n + bl


def tile_name(la, lo):
    return "%s%02d_00_%s%03d_00" % ("N" if la >= 0 else "S", abs(la), "W" if lo < 0 else "E", abs(lo))


def main(rlf, out):
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    log = {"source": "Copernicus DEM GLO-30 on AWS open data (copernicus-dem-30m bucket), HTTP range reads",
           "fires": {}}
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif"):
        for fire in FIRES:
            w, s, e, n = bounds(rlf, fire)
            lon0 = math.floor(w / STEP) * STEP; lat1 = math.ceil(n / STEP) * STEP
            nx = int(math.ceil((e - lon0) / STEP)); ny = int(math.ceil((lat1 - s) / STEP))
            z = np.full((ny, nx), np.nan, dtype=np.float32)
            tiles = []
            for la in range(math.floor(s), math.floor(n) + 1):
                for lo in range(math.floor(w), math.floor(e) + 1):
                    t = tile_name(la, lo)
                    url = "/vsicurl/" + BASE.format(t=t)
                    tw, ts, te, tn = max(w, lo), max(s, la), min(e, lo + 1), min(n, la + 1)
                    for attempt in range(4):
                      try:
                        with rasterio.open(url) as src:
                            win = from_bounds(tw, ts, te, tn, src.transform)
                            ox = int(round((tw - lon0) / STEP)); oy = int(round((lat1 - tn) / STEP))
                            hx = int(round((te - tw) / STEP)); hy = int(round((tn - ts) / STEP))
                            hx = min(hx, nx - ox); hy = min(hy, ny - oy)
                            a = src.read(1, window=win, out_shape=(hy, hx), resampling=Resampling.average)
                            z[oy:oy + hy, ox:ox + hx] = a
                            tiles.append({"tile": t, "status": "read", "cells": [hy, hx], "attempt": attempt})
                        break
                      except Exception as ex:  # ocean tiles do not exist; leave NaN (treated as sea level 0)
                        if attempt == 3:
                            tiles.append({"tile": t, "status": "missing: %s" % type(ex).__name__})
                        time.sleep(5)
            np.savez_compressed(out / ("%s_dem.npz" % fire), z=z, lon0=lon0, lat1=lat1, step=STEP)
            log["fires"][fire] = {"bbox": [w, s, e, n], "shape": list(z.shape), "tiles": tiles,
                                  "nan_share": float(np.isnan(z).mean()), "file_bytes": (out / ("%s_dem.npz" % fire)).stat().st_size}
            print(fire, log["fires"][fire], flush=True)
    log["finished_unix"] = time.time()
    json.dump(log, open(out / "dem_fetch.json", "w"), indent=1)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
