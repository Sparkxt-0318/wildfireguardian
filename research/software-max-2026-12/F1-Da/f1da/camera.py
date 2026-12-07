"""Camera tower network with line of sight from a DEM (Copernicus GLO-30, read at about 90 m).

Hypothetical network (no real tower list is on disk): the DEM window is cut into squares of side S km; one tower per
square at its highest DEM point, eye MAST_M above ground. A burned cell is visible from a tower when its distance is at
most RANGE_KM and the straight line from the tower eye to a smoke point SMOKE_M above the cell's ground clears the
terrain (sampled every STEP_M, earth curvature with refraction factor K_EFF). The network sees the fire at the first
time any visible cell is burned (bound E or U), plus the camera delay D_cam. Night, haze, cloud and smoke drift are
not modelled.
"""
from __future__ import annotations

import math

import numpy as np

MAST_M = 10.0
SMOKE_M = 100.0
STEP_M = 90.0
K_EFF = 4.0 / 3.0
R_EARTH = 6371000.0


class Dem:
    def __init__(self, z, lon0, lat1, step):
        self.z = np.nan_to_num(np.asarray(z, dtype=float), nan=0.0)  # missing tiles = sea: 0 m
        self.lon0, self.lat1, self.step = float(lon0), float(lat1), float(step)
        self.ny, self.nx = self.z.shape
        self.lat_mid = self.lat1 - self.ny * self.step / 2
        self.mx = 111320.0 * math.cos(math.radians(self.lat_mid))  # metres per degree lon
        self.my = 110540.0

    @classmethod
    def load(cls, path):
        d = np.load(path)
        return cls(d["z"], float(d["lon0"]), float(d["lat1"]), float(d["step"]))

    def xy_of(self, lon, lat):
        """Local metric coords (m) from the window's NW corner (x east, y south)."""
        return (np.asarray(lon) - self.lon0) * self.mx, (self.lat1 - np.asarray(lat)) * self.my

    def height_xy(self, x, y):
        c = np.clip((np.asarray(x) / self.mx / self.step).astype(int), 0, self.nx - 1)
        r = np.clip((np.asarray(y) / self.my / self.step).astype(int), 0, self.ny - 1)
        return self.z[r, c]


def place_towers(dem: Dem, spacing_km: float):
    """One tower per spacing_km square at the highest DEM point. Returns arrays x, y (m), z_eye (m)."""
    sx = max(1, int(round(spacing_km * 1000 / (dem.step * dem.mx))))
    sy = max(1, int(round(spacing_km * 1000 / (dem.step * dem.my))))
    xs, ys, zs = [], [], []
    for r0 in range(0, dem.ny, sy):
        for c0 in range(0, dem.nx, sx):
            blk = dem.z[r0:r0 + sy, c0:c0 + sx]
            if blk.size == 0 or float(blk.max()) <= 0.0:
                continue  # sea
            i = int(np.argmax(blk))
            r, c = r0 + i // blk.shape[1], c0 + i % blk.shape[1]
            xs.append((c + 0.5) * dem.step * dem.mx)
            ys.append((r + 0.5) * dem.step * dem.my)
            zs.append(float(dem.z[r, c]) + MAST_M)
    return np.array(xs), np.array(ys), np.array(zs)


def visible_cells(dem: Dem, towers, cx, cy, range_km: float, smoke_m: float = SMOKE_M):
    """Boolean array: cell (local metric cx, cy) visible from at least one tower."""
    tx, ty, tz = towers
    zc = dem.height_xy(cx, cy) + smoke_m
    vis = np.zeros(len(cx), dtype=bool)
    rng = range_km * 1000.0
    for x0, y0, z0 in zip(tx, ty, tz):
        d = np.hypot(cx - x0, cy - y0)
        k = np.nonzero((d <= rng) & ~vis)[0]
        if len(k) == 0:
            continue
        m = max(2, int(math.ceil(rng / STEP_M)))
        f = np.linspace(0.0, 1.0, m + 1)[1:-1]                     # interior samples
        px = x0 + np.outer(cx[k] - x0, f)
        py = y0 + np.outer(cy[k] - y0, f)
        dk = d[k][:, None]
        d1 = dk * f
        bulge = d1 * (dk - d1) / (2.0 * K_EFF * R_EARTH)
        terrain = dem.height_xy(px, py) + bulge
        line = z0 + np.outer(zc[k] - z0, f)
        ok = np.all(terrain <= line, axis=1)
        vis[k[ok]] = True
    return vis


def detect_camera(bound_s, vis, D_cam: float) -> float:
    """First time any visible cell is burned, plus the camera delay (inf if no cell is visible)."""
    if not vis.any():
        return float("inf")
    return float(np.min(bound_s[vis])) + D_cam
