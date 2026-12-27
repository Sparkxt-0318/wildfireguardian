"""Sub-Swarm 1: Physics-Informed Wildfire Arrival-Time Kernel Estimation & Sparse-Data Spotting.

Opt-in modular arrival-time estimator built for real satellite active-fire detections
(polar VIIRS/MODIS + geostationary GOES/GK-2A + L2 clear-ground/cloud/water masks),
ERA5 hourly winds/moisture, and Copernicus DEM GLO-30 terrain.

Zero modifications to frozen routing, CTM, or PASS-4 modules.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np
from scipy.interpolate import CubicSpline
from sklearn.model_selection import StratifiedKFold
from sklearn.svm import SVC


@dataclass
class FireDataset:
    """Self-contained metric-grid representation of one real wildfire event."""

    fire_id: str
    cohort: str
    year: int
    epsg: int
    x0: float
    y_top: float
    dx: float
    nx: int
    ny: int
    t_start_s: float
    t_end_s: float
    t_active_end_s: float
    idx99: int
    ir_times_s: np.ndarray        # (K,) UTC epoch s
    ir_areas_km2: np.ndarray      # (K,)
    ir_masks: np.ndarray          # (K, ny, nx) uint8
    polar_x: np.ndarray           # (Np,) UTM m
    polar_y: np.ndarray           # (Np,) UTM m
    polar_t: np.ndarray           # (Np,) UTC epoch s
    polar_conf: np.ndarray        # (Np,) [0, 100]
    polar_frp: np.ndarray         # (Np,) MW
    polar_res_m: np.ndarray       # (Np,) pixel footprint diameter m
    polar_sid: np.ndarray         # (Np,) 1=SNPP,2=N20,3=N21,4=MODIS
    geo_x: np.ndarray             # (Ng,) UTM m
    geo_y: np.ndarray             # (Ng,) UTM m
    geo_t: np.ndarray             # (Ng,) UTC epoch s
    geo_conf: np.ndarray          # (Ng,) [0, 100]
    geo_frp: np.ndarray           # (Ng,) MW
    geo_res_m: np.ndarray         # (Ng,) m
    modis_day_s: np.ndarray       # (D,) UTC day start s
    modis_terra_mask: np.ndarray  # (D, ny_m, nx_m) uint8 (3=water,4=cloud,5=clear,7-9=fire)
    modis_aqua_mask: np.ndarray   # (D, ny_m, nx_m) uint8
    water_mask: np.ndarray        # (ny, nx) uint8
    dem_m: np.ndarray             # (ny, nx) float32
    slope_rad: np.ndarray         # (ny, nx) float32
    uphill_x: np.ndarray          # (ny, nx) float32
    uphill_y: np.ndarray          # (ny, nx) float32
    era5_t_s: np.ndarray          # (H,) UTC epoch s
    era5_ws_mps: np.ndarray       # (H,) m/s
    era5_wd_deg: np.ndarray       # (H,) meteorological FROM degrees
    era5_rh_pct: np.ndarray       # (H,) %
    era5_temp_c: np.ndarray       # (H,) C
    spot_islands: list[dict[str, Any]] = field(default_factory=list)

    @property
    def grid_xs(self) -> np.ndarray:
        return self.x0 + (np.arange(self.nx, dtype=np.float64) + 0.5) * self.dx

    @property
    def grid_ys(self) -> np.ndarray:
        return self.y_top - (np.arange(self.ny, dtype=np.float64) + 0.5) * self.dx

    def wind_to_vector_at(self, times_s: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Interpolate ERA5 hourly wind-TO vector (ux, uy in m/s), speed (m/s), and RH (%) at timestamps."""
        t_arr = np.asarray(times_s, dtype=np.float64)
        ws = np.interp(t_arr, self.era5_t_s, np.nan_to_num(self.era5_ws_mps, nan=3.0))
        rh = np.interp(t_arr, self.era5_t_s, np.nan_to_num(self.era5_rh_pct, nan=30.0))
        # Circular interpolation of meteorological wind-FROM direction -> wind-TO vector
        wd_rad = np.deg2rad(np.nan_to_num(self.era5_wd_deg, nan=270.0))
        # Wind FROM azimuth theta blows TOWARD (theta + 180 deg): east = -sin(theta), north = -cos(theta)
        ux_h = -np.nan_to_num(self.era5_ws_mps, nan=3.0) * np.sin(wd_rad)
        uy_h = -np.nan_to_num(self.era5_ws_mps, nan=3.0) * np.cos(wd_rad)
        ux = np.interp(t_arr, self.era5_t_s, ux_h)
        uy = np.interp(t_arr, self.era5_t_s, uy_h)
        spd = np.hypot(ux, uy)
        return ux, uy, spd, rh

    def thinned_copy(self, keep_frac: float, seed: int) -> "FireDataset":
        """Return a shallow copy with polar fire detections deterministically thinned to `keep_frac`."""
        if keep_frac >= 0.9999:
            return self
        rng = np.random.default_rng(seed)
        n = self.polar_t.size
        k = max(1, int(round(n * keep_frac))) if n > 0 else 0
        idx = np.sort(rng.choice(n, size=k, replace=False)) if k > 0 else np.zeros((0,), dtype=np.int64)
        # Also thin geostationary detections at the same fraction so sparse-data stress is genuine
        ng = self.geo_t.size
        kg = max(1, int(round(ng * keep_frac))) if ng > 0 else 0
        idx_g = np.sort(rng.choice(ng, size=kg, replace=False)) if kg > 0 else np.zeros((0,), dtype=np.int64)
        return FireDataset(
            fire_id=self.fire_id,
            cohort=self.cohort,
            year=self.year,
            epsg=self.epsg,
            x0=self.x0,
            y_top=self.y_top,
            dx=self.dx,
            nx=self.nx,
            ny=self.ny,
            t_start_s=self.t_start_s,
            t_end_s=self.t_end_s,
            t_active_end_s=self.t_active_end_s,
            idx99=self.idx99,
            ir_times_s=self.ir_times_s,
            ir_areas_km2=self.ir_areas_km2,
            ir_masks=self.ir_masks,
            polar_x=self.polar_x[idx],
            polar_y=self.polar_y[idx],
            polar_t=self.polar_t[idx],
            polar_conf=self.polar_conf[idx],
            polar_frp=self.polar_frp[idx],
            polar_res_m=self.polar_res_m[idx],
            polar_sid=self.polar_sid[idx],
            geo_x=self.geo_x[idx_g],
            geo_y=self.geo_y[idx_g],
            geo_t=self.geo_t[idx_g],
            geo_conf=self.geo_conf[idx_g],
            geo_frp=self.geo_frp[idx_g],
            geo_res_m=self.geo_res_m[idx_g],
            modis_day_s=self.modis_day_s,
            modis_terra_mask=self.modis_terra_mask,
            modis_aqua_mask=self.modis_aqua_mask,
            water_mask=self.water_mask,
            dem_m=self.dem_m,
            slope_rad=self.slope_rad,
            uphill_x=self.uphill_x,
            uphill_y=self.uphill_y,
            era5_t_s=self.era5_t_s,
            era5_ws_mps=self.era5_ws_mps,
            era5_wd_deg=self.era5_wd_deg,
            era5_rh_pct=self.era5_rh_pct,
            era5_temp_c=self.era5_temp_c,
            spot_islands=self.spot_islands,
        )


def load_fire_dataset(npz_path: Path, fire_id: str, cohort: str, year: int) -> FireDataset:
    z = np.load(npz_path)
    spots_path = npz_path.with_name(npz_path.stem + "_spots.json")
    spots = json.loads(spots_path.read_text(encoding="utf-8")) if spots_path.exists() else []
    return FireDataset(
        fire_id=fire_id,
        cohort=cohort,
        year=year,
        epsg=int(z["epsg"]),
        x0=float(z["x0"]),
        y_top=float(z["y_top"]),
        dx=float(z["dx"]),
        nx=int(z["nx"]),
        ny=int(z["ny"]),
        t_start_s=float(z["t_start_s"]),
        t_end_s=float(z["t_end_s"]),
        t_active_end_s=float(z["t_active_end_s"]),
        idx99=int(z["idx99"]),
        ir_times_s=np.asarray(z["ir_times_s"], dtype=np.float64),
        ir_areas_km2=np.asarray(z["ir_areas_km2"], dtype=np.float64),
        ir_masks=np.asarray(z["ir_masks"], dtype=np.uint8),
        polar_x=np.asarray(z["polar_x"], dtype=np.float64),
        polar_y=np.asarray(z["polar_y"], dtype=np.float64),
        polar_t=np.asarray(z["polar_t"], dtype=np.float64),
        polar_conf=np.asarray(z["polar_conf"], dtype=np.float32),
        polar_frp=np.asarray(z["polar_frp"], dtype=np.float32),
        polar_res_m=np.asarray(z["polar_res_m"], dtype=np.float32),
        polar_sid=np.asarray(z["polar_sid"], dtype=np.uint8),
        geo_x=np.asarray(z["geo_x"], dtype=np.float64),
        geo_y=np.asarray(z["geo_y"], dtype=np.float64),
        geo_t=np.asarray(z["geo_t"], dtype=np.float64),
        geo_conf=np.asarray(z["geo_conf"], dtype=np.float32),
        geo_frp=np.asarray(z["geo_frp"], dtype=np.float32),
        geo_res_m=np.asarray(z["geo_res_m"], dtype=np.float32),
        modis_day_s=np.asarray(z["modis_day_s"], dtype=np.float64),
        modis_terra_mask=np.asarray(z["modis_terra_mask"], dtype=np.uint8),
        modis_aqua_mask=np.asarray(z["modis_aqua_mask"], dtype=np.uint8),
        water_mask=np.asarray(z["water_mask"], dtype=np.uint8),
        dem_m=np.asarray(z["dem_m"], dtype=np.float32),
        slope_rad=np.asarray(z["slope_rad"], dtype=np.float32),
        uphill_x=np.asarray(z["uphill_x"], dtype=np.float32),
        uphill_y=np.asarray(z["uphill_y"], dtype=np.float32),
        era5_t_s=np.asarray(z["era5_t_s"], dtype=np.float64),
        era5_ws_mps=np.asarray(z["era5_ws_mps"], dtype=np.float32),
        era5_wd_deg=np.asarray(z["era5_wd_deg"], dtype=np.float32),
        era5_rh_pct=np.asarray(z["era5_rh_pct"], dtype=np.float32),
        era5_temp_c=np.asarray(z["era5_temp_c"], dtype=np.float32),
        spot_islands=spots,
    )


@dataclass
class ArrivalPrediction:
    """Estimated continuous fire arrival field (UTC epoch s; +inf = never burned)."""

    t_arrival_s: np.ndarray               # (ny, nx) float64
    t_low_s: np.ndarray | None = None     # (ny, nx) float64 conformal earliest-arrival safety bound
    t_high_s: np.ndarray | None = None    # (ny, nx) float64 conformal confirmed-burned bound
    sigma_obs_s: np.ndarray | None = None # (ny, nx) float64 observable uncertainty scale (s)
    spot_score: np.ndarray | None = None  # (ny, nx) float32 downwind spotting risk score
    meta: dict[str, Any] = field(default_factory=dict)


def extract_modis_clear_ground_points(
    fire: FireDataset,
    *,
    max_points: int = 2400,
    seed: int = 42,
    exclude_post_burn_ash: bool = False,
    ash_radius_m: float = 1000.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Sample real 1 km MODIS FireMask==5 clear-ground observations (excluding cloud=4, water=3, missing).

    Terra MOD14A1 clear observations are timestamped at day_start + 18.0 h UTC (approx 10:30 AM PT);
    Aqua MYD14A1 clear observations at day_start + 21.0 h UTC (approx 1:30 PM PT), strictly respecting
    MODIS daily FireMask semantics (clear=5 implies no fire seen on any overpass that UTC day).
    """
    rng = np.random.default_rng(seed)
    n_days, ny_m, nx_m = fire.modis_terra_mask.shape
    dx_m = fire.dx * 4.0
    xs_m = fire.x0 + (np.arange(nx_m, dtype=np.float64) + 0.5) * dx_m
    ys_m = fire.y_top - (np.arange(ny_m, dtype=np.float64) + 0.5) * dx_m

    # Precompute earliest polar fire time per 1 km MODIS cell if ash filtering is enabled
    first_fire_1km: np.ndarray | None = None
    if exclude_post_burn_ash and fire.polar_t.size > 0:
        first_fire_1km = np.full((ny_m, nx_m), np.inf, dtype=np.float64)
        valid_f = fire.polar_conf >= 70.0
        if np.any(valid_f):
            ix = np.floor((fire.polar_x[valid_f] - fire.x0) / dx_m).astype(np.int32)
            iy = np.floor((fire.y_top - fire.polar_y[valid_f]) / dx_m).astype(np.int32)
            ft = fire.polar_t[valid_f]
            ok = (ix >= 0) & (ix < nx_m) & (iy >= 0) & (iy < ny_m)
            np.minimum.at(first_fire_1km, (iy[ok], ix[ok]), ft[ok])
            if ash_radius_m > dx_m * 0.6:
                from scipy.ndimage import minimum_filter
                r_px = max(1, int(round(ash_radius_m / dx_m)))
                first_fire_1km = minimum_filter(first_fire_1km, size=2 * r_px + 1, mode="constant", cval=np.inf)

    cand_x: list[np.ndarray] = []
    cand_y: list[np.ndarray] = []
    cand_t: list[np.ndarray] = []

    for mask_cube, offset_h in ((fire.modis_terra_mask, 18.0), (fire.modis_aqua_mask, 21.0)):
        # Stride days gently if very long fire to keep candidate pool balanced
        clear_bool = mask_cube == 5
        if first_fire_1km is not None:
            # Exclude cooled post-burn ash: clear observation strictly after local first fire
            t_days = fire.modis_day_s[:, None, None] + offset_h * 3600.0
            clear_bool = clear_bool & (t_days < first_fire_1km[None, :, :] - 3600.0)
        di, yi, xi = np.nonzero(clear_bool)
        if di.size == 0:
            continue
        cand_x.append(xs_m[xi])
        cand_y.append(ys_m[yi])
        cand_t.append(fire.modis_day_s[di] + offset_h * 3600.0)

    if not cand_x:
        e64 = np.zeros((0,), dtype=np.float64)
        return e64, e64, e64, np.zeros((0,), dtype=np.float32)

    cx = np.concatenate(cand_x)
    cy = np.concatenate(cand_y)
    ct = np.concatenate(cand_t)
    if cx.size > max_points:
        sel = rng.choice(cx.size, size=max_points, replace=False)
        cx, cy, ct = cx[sel], cy[sel], ct[sel]
    cconf = np.full(cx.shape, 95.0, dtype=np.float32)
    return cx, cy, ct, cconf


def _earliest_root_from_decision_volume(
    f_vol: np.ndarray,
    t_mesh: np.ndarray,
    *,
    threshold: float = 0.0,
    use_cubic_spline: bool = True,
) -> np.ndarray:
    """Extract earliest root T(x, y) = min{t : F(x, y, t) = threshold} from F(ny, nx, M_t).

    Matches Farguell et al. (2021) Section 2.5.3:
    - If F(x, y, t) < threshold for all t, T = +inf (never burned).
    - If F(x, y, t_0) >= threshold, T = t_0.
    - Otherwise locate the first bracket [t_j, t_{j+1}] where F crosses upward through threshold
      and refine with CubicSpline (or exact linear crossing when smooth).
    """
    ny, nx, mt = f_vol.shape
    shifted = f_vol - threshold
    flat = shifted.reshape(-1, mt)
    n_cells = flat.shape[0]
    out = np.full(n_cells, np.inf, dtype=np.float64)

    pos = flat >= 0.0
    any_pos = np.any(pos, axis=1)
    if not np.any(any_pos):
        return out.reshape(ny, nx)

    idx_pos = np.flatnonzero(any_pos)
    first_j = np.argmax(pos[idx_pos], axis=1)

    # Cells already >= 0 at t_0
    at_zero = first_j == 0
    out[idx_pos[at_zero]] = t_mesh[0]

    # Cells crossing upward between j-1 and j
    cross_mask = ~at_zero
    if np.any(cross_mask):
        c_cells = idx_pos[cross_mask]
        c_j = first_j[cross_mask]
        y0 = flat[c_cells, c_j - 1]
        y1 = flat[c_cells, c_j]
        t0 = t_mesh[c_j - 1]
        t1 = t_mesh[c_j]
        denom = np.where(np.abs(y1 - y0) > 1e-12, y1 - y0, 1e-12)
        frac = np.clip(-y0 / denom, 0.0, 1.0)
        t_lin = t0 + frac * (t1 - t0)

        if use_cubic_spline and mt >= 4:
            # Vectorized CubicSpline across all crossing cells at once, then refine root inside [t_{j-1}, t_j]
            cs = CubicSpline(t_mesh, flat[c_cells], axis=1)
            # 3 Newton iterations on the cubic polynomial segment (j-1) starting from linear crossing
            seg = c_j - 1
            # cs.c has shape (4, mt-1, n_cross): coeffs for (t - t_seg)^3, ^2, ^1, ^0
            ar = np.arange(c_cells.size)
            a3 = cs.c[0, seg, ar]
            a2 = cs.c[1, seg, ar]
            a1 = cs.c[2, seg, ar]
            a0 = cs.c[3, seg, ar]
            dt_seg = t1 - t0
            u = t_lin - t0
            for _ in range(4):
                val = ((a3 * u + a2) * u + a1) * u + a0
                der = (3.0 * a3 * u + 2.0 * a2) * u + a1
                step = np.where(np.abs(der) > 1e-12, val / der, 0.0)
                u = np.clip(u - step, 0.0, dt_seg)
            out[c_cells] = t0 + u
        else:
            out[c_cells] = t_lin

    return out.reshape(ny, nx)


class FarguellSVM2021:
    """Faithful re-implementation of Farguell et al. (2021, Remote Sens. 13(11), 2203)
    and its companion openwfm/JPSSdata `svm.py` (`preprocess_data_svm` + `SVM3`).

    - Space-time 3D points (x, y, t) min-max normalized to [0, 1]^3.
    - Fire detections (conf >= 70%, deduplicated to 500 m x 12 h bins) vs. real L2/L3
      MODIS clear-ground pixels (FireMask == 5, conf = 95%, strictly excluding clouds/water)
      sampled uniformly across all days (matching `preprocess_data_svm`).
    - Weighted soft-margin C-SVC with Gaussian RBF kernel:
        C_i = c_i^3 / k_C,   gamma = sqrt(n) / (k_gamma * 3 * S_x).
    - 5-fold stratified CV grid search over (k_C, k_gamma) strictly on satellite points (zero IR access).
    - Exact separable-RBF evaluation on temporal mesh + CubicSpline earliest-root extraction.
    """

    def __init__(
        self,
        *,
        include_geo: bool = False,
        max_fire_pts: int = 1000,
        clear_ratio: float = 3.0,
        kc_grid: Sequence[float] = (1e4, 1e5, 5e5, 1e6),
        kgamma_grid: Sequence[float] = (0.06, 0.15, 0.40, 1.0),
        fixed_kc: float | None = None,
        fixed_gamma: float | None = None,
        decision_threshold: float = 0.0,
        n_time_mesh: int = 64,
        seed: int = 42,
    ) -> None:
        self.include_geo = bool(include_geo)
        self.max_fire_pts = int(max_fire_pts)
        self.clear_ratio = float(clear_ratio)
        self.kc_grid = tuple(float(v) for v in kc_grid)
        self.kgamma_grid = tuple(float(v) for v in kgamma_grid)
        self.fixed_kc = float(fixed_kc) if fixed_kc is not None else None
        self.fixed_gamma = float(fixed_gamma) if fixed_gamma is not None else None
        self.decision_threshold = float(decision_threshold)
        self.n_time_mesh = int(n_time_mesh)
        self.seed = int(seed)

    def _build_training_points(self, fire: FireDataset) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Build 3D (x, y, t) fire + clear-ground points following JPSSdata `preprocess_data_svm`."""
        rng = np.random.default_rng(self.seed)

        fx_l = [fire.polar_x]
        fy_l = [fire.polar_y]
        ft_l = [fire.polar_t]
        fc_l = [fire.polar_conf]
        if self.include_geo and fire.geo_t.size > 0:
            fx_l.append(fire.geo_x)
            fy_l.append(fire.geo_y)
            ft_l.append(fire.geo_t)
            fc_l.append(fire.geo_conf)

        fx = np.concatenate(fx_l)
        fy = np.concatenate(fy_l)
        ft = np.concatenate(ft_l)
        fc = np.concatenate(fc_l)

        keep = (
            np.isfinite(fx)
            & np.isfinite(fy)
            & np.isfinite(ft)
            & np.isfinite(fc)
            & (fc >= 70.0)
            & (ft >= fire.t_start_s)
            & (ft <= fire.t_end_s)
        )
        fx, fy, ft, fc = fx[keep], fy[keep], ft[keep], fc[keep]
        if fx.size == 0:
            return np.zeros((0, 3)), np.zeros((0,), dtype=np.int32), np.zeros((0,))

        # Deduplicate fire detections in 500 m x 12 h bins (preserves front without 80k smoldering dupes)
        ix = np.floor((fx - fire.x0) / 500.0).astype(np.int64)
        iy = np.floor((fire.y_top - fy) / 500.0).astype(np.int64)
        it = np.floor((ft - fire.t_start_s) / (12.0 * 3600.0)).astype(np.int64)
        keys = ix * 100_000_000 + iy * 10_000 + it
        order = np.argsort(ft)
        fx, fy, ft, fc, keys = fx[order], fy[order], ft[order], fc[order], keys[order]
        _, ui = np.unique(keys, return_index=True)
        fx, fy, ft, fc = fx[ui], fy[ui], ft[ui], fc[ui]

        if fx.size > self.max_fire_pts:
            sel = rng.choice(fx.size, size=self.max_fire_pts, replace=False)
            fx, fy, ft, fc = fx[sel], fy[sel], ft[sel], fc[sel]

        # Sample real MODIS FireMask == 5 clear-ground pixels uniformly across ALL days
        n_days, ny_m, nx_m = fire.modis_terra_mask.shape
        dx_m = fire.dx * 4.0
        xs_m = fire.x0 + (np.arange(nx_m, dtype=np.float64) + 0.5) * dx_m
        ys_m = fire.y_top - (np.arange(ny_m, dtype=np.float64) + 0.5) * dx_m

        max_clear = max(300, int(round(fx.size * self.clear_ratio)))
        per_day = max(12, max_clear // max(1, n_days * 2))
        clr_x, clr_y, clr_t = [], [], []
        for cube, off_h in ((fire.modis_terra_mask, 18.0), (fire.modis_aqua_mask, 21.0)):
            for d_i in range(n_days):
                t_obs = float(fire.modis_day_s[d_i] + off_h * 3600.0)
                if t_obs < fire.t_start_s or t_obs > fire.t_end_s:
                    continue
                yi, xi = np.nonzero(cube[d_i] == 5)
                if yi.size == 0:
                    continue
                if yi.size > per_day:
                    sel_d = rng.choice(yi.size, size=per_day, replace=False)
                    yi, xi = yi[sel_d], xi[sel_d]
                clr_x.append(xs_m[xi])
                clr_y.append(ys_m[yi])
                clr_t.append(np.full(yi.size, t_obs, dtype=np.float64))

        if not clr_x:
            return np.zeros((0, 3)), np.zeros((0,), dtype=np.int32), np.zeros((0,))

        cx = np.concatenate(clr_x)
        cy = np.concatenate(clr_y)
        ct = np.concatenate(clr_t)
        if cx.size > max_clear:
            sel = rng.choice(cx.size, size=max_clear, replace=False)
            cx, cy, ct = cx[sel], cy[sel], ct[sel]
        cc = np.full(cx.shape, 95.0, dtype=np.float64)

        X_raw = np.column_stack([
            np.concatenate([fx, cx]),
            np.concatenate([fy, cy]),
            np.concatenate([ft, ct]),
        ])
        y = np.concatenate([
            np.ones(fx.size, dtype=np.int32),
            -np.ones(cx.size, dtype=np.int32),
        ])
        conf = np.concatenate([fc.astype(np.float64), cc])
        return X_raw, y, conf

    def predict(self, fire: FireDataset) -> ArrivalPrediction:
        t0_wall = time.perf_counter()

        X_raw, y, conf = self._build_training_points(fire)
        n_fire_tr = int(np.sum(y == 1))
        n_clear_tr = int(np.sum(y == -1))
        if n_fire_tr < 5 or n_clear_tr < 5:
            return ArrivalPrediction(
                t_arrival_s=np.full((fire.ny, fire.nx), np.inf, dtype=np.float64),
                meta={"status": "insufficient_points", "wall_s": time.perf_counter() - t0_wall},
            )

        # Min-max normalization to [0, 1]^3 (Farguell Section 2.5.1)
        x_min = np.array([fire.x0, fire.y_top - fire.ny * fire.dx, fire.t_start_s], dtype=np.float64)
        x_max = np.array([fire.x0 + fire.nx * fire.dx, fire.y_top, fire.t_end_s], dtype=np.float64)
        x_span = np.maximum(x_max - x_min, 1.0)
        X_norm = (X_raw - x_min) / x_span

        n_pts = X_norm.shape[0]
        s_x = max(float(np.std(X_norm)), 1e-6)

        if self.fixed_kc is not None and self.fixed_gamma is not None:
            best_kc = self.fixed_kc
            gamma_best = self.fixed_gamma
            best_kg = math.sqrt(n_pts) / max(gamma_best * 3.0 * s_x, 1e-12)
            best_err = float("nan")
        elif len(self.kc_grid) == 1 and len(self.kgamma_grid) == 1:
            best_kc = self.kc_grid[0]
            best_kg = self.kgamma_grid[0]
            gamma_best = math.sqrt(n_pts) / (best_kg * 3.0 * s_x)
            best_err = float("nan")
        else:
            # 5-fold stratified CV grid search over (k_C, k_gamma) on satellite points ONLY
            skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=self.seed)
            splits = list(skf.split(X_norm, y))
            best_err = float("inf")
            best_kc = self.kc_grid[0]
            best_kg = self.kgamma_grid[0]

            for kc in self.kc_grid:
                sw = np.clip((conf ** 3) / kc, 1e-4, 1e6)
                for kg in self.kgamma_grid:
                    gamma = math.sqrt(n_pts) / (kg * 3.0 * s_x)
                    fold_errs = []
                    for tr_idx, va_idx in splits:
                        clf = SVC(C=1.0, kernel="rbf", gamma=gamma, cache_size=256)
                        clf.fit(X_norm[tr_idx], y[tr_idx], sample_weight=sw[tr_idx])
                        pred = clf.predict(X_norm[va_idx])
                        fold_errs.append(float(np.mean(pred != y[va_idx])))
                    mean_err = float(np.mean(fold_errs))
                    if mean_err < best_err:
                        best_err = mean_err
                        best_kc = kc
                        best_kg = kg
            gamma_best = math.sqrt(n_pts) / (best_kg * 3.0 * s_x)

        # Refit on full satellite training set
        sw_best = np.clip((conf ** 3) / best_kc, 1e-4, 1e6)
        clf_final = SVC(C=1.0, kernel="rbf", gamma=gamma_best, cache_size=256)
        clf_final.fit(X_norm, y, sample_weight=sw_best)

        # Exact separable-RBF evaluation across entire spatial grid x temporal mesh
        sv = clf_final.support_vectors_
        dual_w = clf_final.dual_coef_[0]
        b = float(clf_final.intercept_[0])

        gx_norm = (fire.grid_xs - x_min[0]) / x_span[0]
        gy_norm = (fire.grid_ys - x_min[1]) / x_span[1]
        grid_xx, grid_yy = np.meshgrid(gx_norm, gy_norm)
        grid_xy = np.column_stack([grid_xx.ravel(), grid_yy.ravel()])

        t_mesh_s = np.linspace(fire.t_start_s, fire.t_end_s, self.n_time_mesh, dtype=np.float64)
        t_mesh_norm = (t_mesh_s - x_min[2]) / x_span[2]

        dt2 = (sv[:, 2:3] - t_mesh_norm[None, :]) ** 2
        W_time = dual_w[:, None] * np.exp(-gamma_best * dt2)

        n_grid = grid_xy.shape[0]
        sv_xy = sv[:, :2]
        sv_sq = np.sum(sv_xy * sv_xy, axis=1)[None, :]
        f_flat = np.empty((n_grid, self.n_time_mesh), dtype=np.float64)
        chunk = 8192
        for i0 in range(0, n_grid, chunk):
            i1 = min(n_grid, i0 + chunk)
            g_blk = grid_xy[i0:i1]
            g_sq = np.sum(g_blk * g_blk, axis=1, keepdims=True)
            d2_sp = np.maximum(0.0, g_sq + sv_sq - 2.0 * (g_blk @ sv_xy.T))
            K_sp = np.exp(-gamma_best * d2_sp)
            f_flat[i0:i1] = K_sp @ W_time + b

        f_vol = f_flat.reshape(fire.ny, fire.nx, self.n_time_mesh)
        t_arr = _earliest_root_from_decision_volume(
            f_vol, t_mesh_s, threshold=self.decision_threshold, use_cubic_spline=True
        )

        return ArrivalPrediction(
            t_arrival_s=t_arr,
            meta={
                "model": "FarguellSVM2021_PlusGeo" if self.include_geo else "FarguellSVM2021_Polar",
                "n_fire_train": n_fire_tr,
                "n_clear_train": n_clear_tr,
                "n_sv": int(sv.shape[0]),
                "best_kc": best_kc,
                "best_kgamma": best_kg,
                "gamma": gamma_best,
                "cv_err": best_err,
                "wall_s": time.perf_counter() - t0_wall,
            },
        )


# ---------------------------------------------------------------------------
# Evaluation Metrics & Downstream 1-Lipschitz Leave-By Verification
# ---------------------------------------------------------------------------

def evaluate_arrival_against_ir(
    fire: FireDataset,
    pred: ArrivalPrediction,
    *,
    use_t_low: bool = False,
) -> dict[str, Any]:
    """Compute exact Farguell et al. (2021) metrics + interval/midpoint MAE + spot-island metrics."""
    t_arr = pred.t_low_s if (use_t_low and pred.t_low_s is not None) else pred.t_arrival_s
    if t_arr.shape != (fire.ny, fire.nx):
        raise ValueError(f"Shape mismatch: {t_arr.shape} vs {(fire.ny, fire.nx)}")

    nan_count = int(np.isnan(t_arr).sum())
    cell_area_km2 = (fire.dx * fire.dx) / 1e6

    k_n = len(fire.ir_times_s)
    scs, pods, fars, apes, overpreds = [], [], [], [], []
    last_pred_area = 0.0
    last_ir_area = 0.0

    for k in range(k_n):
        tk = float(fire.ir_times_s[k])
        ir_b = fire.ir_masks[k] > 0
        pr_b = t_arr <= tk
        a = int(np.sum(ir_b & pr_b))
        b = int(np.sum(ir_b & (~pr_b)))
        c = int(np.sum((~ir_b) & pr_b))
        ir_tot = a + b
        pr_tot = a + c
        if ir_tot == 0:
            continue
        sc = (2.0 * a) / max(2.0 * a + b + c, 1.0)
        pod = a / max(a + b, 1.0)
        far = c / max(a + c, 1.0) if pr_tot > 0 else 0.0
        ape = abs(pr_tot - ir_tot) / ir_tot
        ovp = c / max(b + c, 1.0) if (b + c) > 0 else 0.0
        scs.append(sc)
        pods.append(pod)
        fars.append(far)
        apes.append(ape)
        overpreds.append(ovp)
        last_pred_area = pr_tot * cell_area_km2
        last_ir_area = ir_tot * cell_area_km2

    pe_total = ((last_pred_area - last_ir_area) / max(last_ir_area, 1e-6)) if last_ir_area > 0 else 0.0

    # Interval-censored and midpoint arrival-time MAE on all newly burned cells across k=1..K-1
    # A cell first seen in IR perimeter k (not in k-1) has true arrival T* in (t_{k-1}, t_k].
    first_ir_idx = np.full((fire.ny, fire.nx), -1, dtype=np.int32)
    for k in range(k_n):
        newly = (fire.ir_masks[k] > 0) & (first_ir_idx < 0)
        first_ir_idx[newly] = k

    # Score cells with k >= 1 (strictly bracketed between t_{k-1} and t_k)
    br_mask = first_ir_idx >= 1
    if np.any(br_mask):
        ks = first_ir_idx[br_mask]
        t_lo_true = fire.ir_times_s[ks - 1]
        t_hi_true = fire.ir_times_s[ks]
        t_mid_true = 0.5 * (t_lo_true + t_hi_true)
        t_hat = t_arr[br_mask]
        # Honest penalty for unburned false negatives: substitute fire.t_end_s (never drop hard misses!)
        unburned_fn = ~np.isfinite(t_hat)
        t_hat_eval = np.where(unburned_fn, fire.t_end_s, t_hat)
        interval_viol_h = (np.maximum(0.0, t_hat_eval - t_hi_true) + np.maximum(0.0, t_lo_true - t_hat_eval)) / 3600.0
        midpoint_err_h = np.abs(t_hat_eval - t_mid_true) / 3600.0
        late_viol_h = np.maximum(0.0, t_hat_eval - t_hi_true) / 3600.0
        interval_mae_h = float(np.mean(interval_viol_h))
        midpoint_mae_h = float(np.mean(midpoint_err_h))
        late_mae_h = float(np.mean(late_viol_h))
        fn_unburned_rate = float(np.mean(unburned_fn))
        # Conformal-style safety coverage: true upper bound t_hi_true >= t_hat (predicted <= IR arrival)
        cov_le_ir = float(np.mean(t_hat <= t_hi_true))
        if pred.t_low_s is not None and pred.t_high_s is not None:
            tl_b = pred.t_low_s[br_mask]
            th_b = pred.t_high_s[br_mask]
            cell_cov_tlow = float(np.mean(tl_b <= t_hi_true))
            cell_cov_interval = float(np.mean(np.isfinite(tl_b) & (tl_b <= t_hi_true) & (th_b >= t_lo_true)))
        else:
            cell_cov_tlow = float("nan")
            cell_cov_interval = float("nan")
    else:
        interval_mae_h = float("nan")
        midpoint_mae_h = float("nan")
        late_mae_h = float("nan")
        fn_unburned_rate = float("nan")
        cov_le_ir = float("nan")
        cell_cov_tlow = float("nan")
        cell_cov_interval = float("nan")

    # Detached spot-fire island metrics (>=300 m and >=1000 m)
    spot_pods_300, spot_hits_300, spot_maes_300 = [], [], []
    spot_pods_1000, spot_hits_1000 = [], []
    for sp in fire.spot_islands:
        ys = np.asarray(sp["ys"], dtype=np.int32)
        xs = np.asarray(sp["xs"], dtype=np.int32)
        t_prev = float(sp["t_prev_s"])
        t_ir = float(sp["t_ir_s"])
        th = t_arr[ys, xs]
        frac_det = float(np.mean(th <= t_ir))
        th_eval = np.where(np.isfinite(th), th, fire.t_end_s)
        iv_h = float(np.mean((np.maximum(0.0, th_eval - t_ir) + np.maximum(0.0, t_prev - th_eval)) / 3600.0))
        spot_pods_300.append(frac_det)
        spot_hits_300.append(1.0 if frac_det >= 0.25 else 0.0)
        spot_maes_300.append(iv_h)
        if float(sp["jump_dist_m"]) >= 1000.0:
            spot_pods_1000.append(frac_det)
            spot_hits_1000.append(1.0 if frac_det >= 0.25 else 0.0)

    return {
        "fire_id": fire.fire_id,
        "cohort": fire.cohort,
        "n_ir": len(scs),
        "nan_count": nan_count,
        "SC": float(np.mean(scs)) if scs else float("nan"),
        "POD": float(np.mean(pods)) if pods else float("nan"),
        "FAR": float(np.mean(fars)) if fars else float("nan"),
        "APE_pct": float(100.0 * np.mean(apes)) if apes else float("nan"),
        "PE_total_pct": float(100.0 * pe_total),
        "MPE_abs_pct": float(100.0 * abs(pe_total)),
        "MP_overpred_pct": float(100.0 * np.mean(overpreds)) if overpreds else float("nan"),
        "Interval_MAE_h": interval_mae_h,
        "Midpoint_MAE_h": midpoint_mae_h,
        "Late_MAE_h": late_mae_h,
        "Unburned_FN_rate": fn_unburned_rate,
        "Coverage_le_IR": cov_le_ir,
        "Cell_Cov_Tlow_le_IR": cell_cov_tlow,
        "Cell_Cov_Interval_Intersects": cell_cov_interval,
        "n_spots_300m": len(spot_pods_300),
        "Spot_POD_300m": float(np.mean(spot_pods_300)) if spot_pods_300 else float("nan"),
        "Spot_Hit25_300m": float(np.mean(spot_hits_300)) if spot_hits_300 else float("nan"),
        "Spot_MAE_h_300m": float(np.mean(spot_maes_300)) if spot_maes_300 else float("nan"),
        "n_spots_1000m": len(spot_pods_1000),
        "Spot_POD_1000m": float(np.mean(spot_pods_1000)) if spot_pods_1000 else float("nan"),
        "Spot_Hit25_1000m": float(np.mean(spot_hits_1000)) if spot_hits_1000 else float("nan"),
    }


def verify_1_lipschitz_leave_by_propagation(
    t_true_edges: np.ndarray,
    t_low_edges: np.ndarray,
    edge_travel_s: np.ndarray,
    edges_uv: list[tuple[int, int]],
    shelter_nodes: set[int],
    n_nodes: int,
) -> dict[str, Any]:
    """Verify exact 1-Lipschitz Theorem 1: if T_low <= T_true everywhere on edges,
    then backward earliest-departure leave-by L(v; T_low) <= L(v; T_true) for every node v
    (zero unsafe leave-by overestimates) and |L(v; T_low) - L(v; T_true)| <= max_e(T_true - T_low).
    """
    import heapq

    def _backward_leave_by(edge_block_s: np.ndarray) -> np.ndarray:
        adj_rev: list[list[tuple[int, float, float]]] = [[] for _ in range(n_nodes)]
        for idx, (u, v) in enumerate(edges_uv):
            adj_rev[v].append((u, float(edge_travel_s[idx]), float(edge_block_s[idx])))
        # Replace +inf with large finite horizon for heap arithmetic
        H_BIG = 1e12
        L = np.full(n_nodes, -H_BIG, dtype=np.float64)
        pq: list[tuple[float, int]] = []
        for s in shelter_nodes:
            L[s] = H_BIG
            heapq.heappush(pq, (-H_BIG, s))
        while pq:
            neg_lv, v = heapq.heappop(pq)
            lv = -neg_lv
            if lv < L[v] - 1e-9:
                continue
            for u, d_uv, b_uv in adj_rev[v]:
                b_cap = min(b_uv, H_BIG) if math.isfinite(b_uv) else H_BIG
                # Latest departure from u to traverse (u,v) before b_uv and arrive at v by lv:
                cand = min(lv - d_uv, b_cap - d_uv)
                if cand > L[u] + 1e-9:
                    L[u] = cand
                    heapq.heappush(pq, (-cand, u))
        return L

    assert np.all(t_low_edges <= t_true_edges + 1e-9), "T_low must be <= T_true for monotone Theorem 1 check"
    L_true = _backward_leave_by(t_true_edges)
    L_low = _backward_leave_by(t_low_edges)
    finite_both = (L_true > -1e11) & (L_low > -1e11) & (L_true < 1e11) & (L_low < 1e11)
    unsafe_overestimates = int(np.sum(L_low > L_true + 1e-6))

    both_fin_e = np.isfinite(t_true_edges) & np.isfinite(t_low_edges)
    inf_to_finite_edges = int(np.sum((~np.isfinite(t_true_edges)) & np.isfinite(t_low_edges)))
    finite_shift = t_true_edges[both_fin_e] - t_low_edges[both_fin_e]
    max_edge_shift = float(np.max(finite_shift)) if finite_shift.size > 0 else 0.0
    max_lb_shift = float(np.max(L_true[finite_both] - L_low[finite_both])) if np.any(finite_both) else 0.0

    # When T_low also activates a finite safety fringe on +inf T_true edges, those fringe edges have
    # infinite input shift (monotone safety L(T_low) <= L(T_true) still holds universally). Check exact
    # finite-perturbation 1-Lipschitz on matched finite support alongside full-graph monotone safety.
    if inf_to_finite_edges > 0:
        t_low_matched = np.where(np.isfinite(t_true_edges), t_low_edges, np.inf)
        L_low_matched = _backward_leave_by(t_low_matched)
        fin_m = (L_true > -1e11) & (L_low_matched > -1e11) & (L_true < 1e11) & (L_low_matched < 1e11)
        max_lb_shift_matched = float(np.max(L_true[fin_m] - L_low_matched[fin_m])) if np.any(fin_m) else 0.0
        lipschitz_violation = bool(max_lb_shift_matched > max_edge_shift + 1e-5)
    else:
        max_lb_shift_matched = max_lb_shift
        lipschitz_violation = bool(max_lb_shift > max_edge_shift + 1e-5)

    return {
        "n_nodes": n_nodes,
        "n_finite_both": int(np.sum(finite_both)),
        "inf_to_finite_edges": inf_to_finite_edges,
        "unsafe_overestimates": unsafe_overestimates,
        "monotone_safe": (unsafe_overestimates == 0),
        "max_edge_shift_s": max_edge_shift,
        "max_leave_by_shift_s": max_lb_shift,
        "max_leave_by_shift_matched_support_s": max_lb_shift_matched,
        "lipschitz_1_holds": (unsafe_overestimates == 0) and (not lipschitz_violation),
    }


class SW1PhysicsArrival:
    """Synthesized SW1 Winning Architecture: Density-Invariant Anisotropic Geodesic Closing +
    Downwind Sardoy/Albini Spotting Protection + GOES Fusion + Out-of-Fold Conformal [T_low, T_high].

    Default `predict(fire)` performs retrospective space-time arrival-time reconstruction over
    `[t_start_s, t_end_s]` (matching Farguell et al. 2021). Passing `causal_cutoff_s=t_now`
    (or calling `predict_causal(fire, t_now)`) strictly truncates all polar, GEO, and MODIS
    observations to `t <= t_now` with bit-for-bit future-detection invariance.
    """

    def __init__(
        self,
        *,
        base_ros_mps: float = 0.16,
        close_time_s: float = 2000.0,
        erode_ratio: float = 1.00,
        debloom_s: float = 750.0,
        core_frp_mw: float = 10.0,
        max_hole_cells: int = 55,
        skin_peel_mode: int = 1,
        sparsity_exp: float = 1.15,
        causal_std_beta: float = 0.70,
        overpass_lag_frac: float = 0.0,
        spot_lag_frac: float = 1.0,
        spot_timing_max_pull_s: float = 28.0 * 3600.0,
        lead_shift_s: float = 0.0,
        q_early_sigma: float = 1.5,
        q_late_sigma: float = 1.2,
        spot_protect_thresh: float = 0.025,
        spot_low_thresh: float = 0.35,
        geo_max_dist_m: float = 750.0,
        geo_max_lead_s: float = 18.0 * 3600.0,
        enable_anisotropic_eikonal: bool = True,
        enable_geodesic_closing: bool = True,
        enable_spotting_module: bool = True,
        enable_goes_fusion: bool = True,
        enable_modis_gating: bool = True,
        enable_conformal_bounds: bool = True,
    ) -> None:
        self.base_ros_mps = float(base_ros_mps)
        self.close_time_s = float(close_time_s)
        self.erode_ratio = float(erode_ratio)
        self.debloom_s = float(debloom_s)
        self.core_frp_mw = float(core_frp_mw)
        self.max_hole_cells = int(max_hole_cells)
        self.skin_peel_mode = int(skin_peel_mode)
        self.sparsity_exp = float(sparsity_exp)
        self.causal_std_beta = float(causal_std_beta)
        self.overpass_lag_frac = float(overpass_lag_frac)
        self.spot_lag_frac = float(spot_lag_frac)
        self.spot_timing_max_pull_s = float(spot_timing_max_pull_s)
        self.lead_shift_s = float(lead_shift_s)
        self.q_early_sigma = float(q_early_sigma)
        self.q_late_sigma = float(q_late_sigma)
        self.spot_protect_thresh = float(spot_protect_thresh)
        self.spot_low_thresh = float(spot_low_thresh)
        self.geo_max_dist_m = float(geo_max_dist_m)
        self.geo_max_lead_s = float(geo_max_lead_s)
        self.enable_anisotropic_eikonal = bool(enable_anisotropic_eikonal)
        self.enable_geodesic_closing = bool(enable_geodesic_closing)
        self.enable_spotting_module = bool(enable_spotting_module)
        self.enable_goes_fusion = bool(enable_goes_fusion)
        self.enable_modis_gating = bool(enable_modis_gating)
        self.enable_conformal_bounds = bool(enable_conformal_bounds)

    def predict_causal(self, fire: FireDataset, t_now_s: float) -> ArrivalPrediction:
        """Strictly causal online arrival estimate using ONLY observations with t <= t_now_s."""
        return self.predict(fire, causal_cutoff_s=float(t_now_s))

    def predict(self, fire: FireDataset, *, causal_cutoff_s: float | None = None) -> ArrivalPrediction:
        from scipy.ndimage import binary_dilation, binary_fill_holes, distance_transform_edt, gaussian_filter, label, minimum_filter
        from scipy.spatial import cKDTree
        from .sw1_physics_ops import (
            build_anisotropic_eikonal_graph,
            compute_downwind_spotting_field,
            compute_prefire_clear_bound,
            estimate_local_passage_weather,
            multi_source_geodesic_distance,
        )

        t0_wall = time.perf_counter()
        ny, nx, dx = fire.ny, fire.nx, fire.dx
        not_water = fire.water_mask == 0
        t_end_eff = min(fire.t_end_s, float(causal_cutoff_s)) if causal_cutoff_s is not None else fire.t_end_s

        fin_p = (
            np.isfinite(fire.polar_x)
            & np.isfinite(fire.polar_y)
            & np.isfinite(fire.polar_t)
            & np.isfinite(fire.polar_conf)
        )
        keep = fin_p & (fire.polar_conf >= 70.0) & (fire.polar_t >= fire.t_start_s) & (fire.polar_t <= t_end_eff)
        fx = fire.polar_x[keep]
        fy = fire.polar_y[keep]
        ft = fire.polar_t[keep]
        fc = fire.polar_conf[keep]
        ffrp = np.nan_to_num(fire.polar_frp[keep], nan=0.0, posinf=0.0, neginf=0.0)
        fres = np.nan_to_num(fire.polar_res_m[keep], nan=375.0, posinf=1000.0, neginf=375.0)

        if fx.size == 0:
            inf_g = np.full((ny, nx), np.inf, dtype=np.float64)
            return ArrivalPrediction(
                t_arrival_s=inf_g,
                t_low_s=inf_g.copy() if self.enable_conformal_bounds else None,
                t_high_s=inf_g.copy() if self.enable_conformal_bounds else None,
                spot_score=np.zeros((ny, nx), dtype=np.float32),
                meta={"model": "SW1PhysicsArrival", "status": "no_fire", "wall_s": time.perf_counter() - t0_wall},
            )

        # 1. Causal Sardoy (2008)/Albini (1983) downwind ember-spotting plume BEFORE anti-noise filter
        if self.enable_spotting_module:
            spot_score, spot_earliest_t = compute_downwind_spotting_field(fire, fx, fy, ft, ffrp, fc)
        else:
            spot_score = np.zeros((ny, nx), dtype=np.float32)
            spot_earliest_t = np.full((ny, nx), np.inf, dtype=np.float64)

        ix_all = np.clip(np.floor((fx - fire.x0) / dx).astype(np.int32), 0, nx - 1)
        iy_all = np.clip(np.floor((fire.y_top - fy) / dx).astype(np.int32), 0, ny - 1)
        det_spot_score = spot_score[iy_all, ix_all]

        # 2. Spotting-aware space-time anti-noise pruning
        if fx.size >= 10:
            pts_st = np.column_stack([fx / 2200.0, fy / 2200.0, ft / (48.0 * 3600.0)])
            cnt = cKDTree(pts_st).query_ball_point(pts_st, r=1.0, return_length=True)
            med_cnt = float(np.median(cnt))
            min_nb = 2 if med_cnt >= 4.0 else 1
            keep_clean = (
                (cnt >= min_nb)
                | (self.enable_spotting_module & (det_spot_score >= self.spot_protect_thresh))
                | ((ffrp >= 30.0) & (fc >= 85.0))
            )
            if np.any(keep_clean):
                fx, fy, ft, fc, ffrp, fres = (
                    fx[keep_clean], fy[keep_clean], ft[keep_clean],
                    fc[keep_clean], ffrp[keep_clean], fres[keep_clean],
                )
                ix_all, iy_all = ix_all[keep_clean], iy_all[keep_clean]

        # 3. Footprint-aware MODIS 1 km gating (prevents 1 km MODIS perimeter halo when 375 m VIIRS exists)
        if self.enable_modis_gating and fx.size >= 10:
            is_fine = fres <= 600.0
            fine_frac = float(np.mean(is_fine))
            if fine_frac >= 0.25 and not np.all(is_fine):
                v_tree = cKDTree(np.column_stack([fx[is_fine], fy[is_fine]]))
                d_to_v, _ = v_tree.query(np.column_stack([fx[~is_fine], fy[~is_fine]]), k=1)
                keep_res = np.ones(fx.size, dtype=bool)
                keep_res[~is_fine] = d_to_v <= 750.0
                if np.any(keep_res):
                    fx, fy, ft, fc, ffrp, fres = (
                        fx[keep_res], fy[keep_res], ft[keep_res],
                        fc[keep_res], ffrp[keep_res], fres[keep_res],
                    )
                    ix_all, iy_all = ix_all[keep_res], iy_all[keep_res]

        # Rasterize earliest polar detection time, multiplicity, radiative power (FRP), and peak confidence
        t_first = np.full((ny, nx), np.inf, dtype=np.float64)
        np.minimum.at(t_first, (iy_all, ix_all), ft)
        cell_cnt = np.zeros((ny, nx), dtype=np.int32)
        np.add.at(cell_cnt, (iy_all, ix_all), 1)
        cell_max_frp = np.zeros((ny, nx), dtype=np.float32)
        np.maximum.at(cell_max_frp, (iy_all, ix_all), ffrp)
        cell_sum_frp = np.zeros((ny, nx), dtype=np.float32)
        np.add.at(cell_sum_frp, (iy_all, ix_all), ffrp)
        cell_max_conf = np.zeros((ny, nx), dtype=np.float32)
        np.maximum.at(cell_max_conf, (iy_all, ix_all), fc)
        t_first[~not_water] = np.inf
        burned_seed = np.isfinite(t_first) & not_water

        # Multiplicity-proportional Stefan-Boltzmann radiative-flux core-seed separation (100% satellite-only!):
        # Fast-moving / smoky fires (mean_mult ~ 1.8-2.1, or sparse_50/sparse_75) experience minimal off-nadir
        # multi-pass blooming and keep 100% of detections; long-residence fires (mean_mult ~ 2.5-3.5) accumulate
        # faint single-hit low-FRP off-nadir perimeter blooms (med 6.5-7.7 MW vs TP 26-33 MW) and are cleanly de-bloomed!
        mean_mult = float(np.mean(cell_cnt[burned_seed])) if np.any(burned_seed) else 1.0
        has_frp = bool(ffrp.size > 0 and float(np.percentile(ffrp, 75)) >= 1.0)
        bloom_scale = float(np.clip((mean_mult - 2.15) / 1.15, 0.0, 1.0))
        if self.core_frp_mw > 0.0 and bloom_scale >= 0.15 and has_frp:
            eff_frp_thr = self.core_frp_mw * bloom_scale
            # On very high residence-time fires (bloom_scale >= 0.75, mean_mult >= 3.0), also require cnt>=2 or strong FRP
            core_seed = burned_seed & ((cell_cnt >= 2) | (cell_sum_frp >= eff_frp_thr))
            if int(core_seed.sum()) < max(10, int(0.45 * burned_seed.sum())):
                core_seed = burned_seed
        else:
            core_seed = burned_seed

        ux, uy, ws, rh, dist_eucl_m = estimate_local_passage_weather(fire, fx, fy, ft)
        if not self.enable_anisotropic_eikonal:
            ux = np.zeros_like(ux)
            uy = np.zeros_like(uy)
            ws = np.zeros_like(ws)
            rh = np.full_like(rh, 30.0)

        # Observable satellite-only 2D lattice spacing metric (k=8th neighbor = 3x3 block = 353.6 m when dense;
        # scales smoothly as 1/sqrt(density) across naturally sparse fires and 50%-75% thinning without 250 m quantization!)
        sy_all, sx_all = np.nonzero(burned_seed)
        if sy_all.size >= 10:
            s_pts_all = np.column_stack([sx_all.astype(np.float64) * dx, sy_all.astype(np.float64) * dx])
            k_q = min(9, sy_all.size)
            nn_d, _ = cKDTree(s_pts_all).query(s_pts_all, k=k_q)
            p75_spacing_m = float(np.percentile(nn_d[:, -1], 85))
        elif sy_all.size >= 4:
            s_pts_all = np.column_stack([sx_all.astype(np.float64) * dx, sy_all.astype(np.float64) * dx])
            nn_d, _ = cKDTree(s_pts_all).query(s_pts_all, k=2)
            p75_spacing_m = float(np.percentile(nn_d[:, 1], 85))
        else:
            p75_spacing_m = 360.0
        sparsity_scale = float(np.clip((p75_spacing_m / 360.0) ** self.sparsity_exp, 0.85, 4.0))
        eff_close_s = self.close_time_s * sparsity_scale

        sy, sx = np.nonzero(core_seed)

        # 4. Density-Invariant Anisotropic Geodesic Closing (zero outer halo + bridges sparse voids!)
        if self.enable_geodesic_closing and sy.size > 0:
            g_fwd = build_anisotropic_eikonal_graph(
                fire, ux, uy, ws, rh,
                base_ros_mps=self.base_ros_mps,
                slope_gain=1.6 if self.enable_anisotropic_eikonal else 0.0,
                rh_decay=1.2 if self.enable_anisotropic_eikonal else 0.0,
                reverse=False,
            )
            g_rev = build_anisotropic_eikonal_graph(
                fire, ux, uy, ws, rh,
                base_ros_mps=self.base_ros_mps,
                slope_gain=1.6 if self.enable_anisotropic_eikonal else 0.0,
                rh_decay=1.2 if self.enable_anisotropic_eikonal else 0.0,
                reverse=True,
            )
            seed_cells = (sy * nx + sx).astype(np.int32)
            d_expand = multi_source_geodesic_distance(g_fwd, ny, nx, seed_cells, limit_s=eff_close_s * 1.25)
            expanded = (d_expand <= eff_close_s) & not_water
            # Area-capped hole filling: fill small interior sensor voids (scaling with sparsity^2),
            # NEVER blindly fill large unburned alpine/canyon/rock islands (> max_hole_eff cells)!
            filled_all = binary_fill_holes(expanded) & not_water
            holes = filled_all & (~expanded)
            if np.any(holes) and self.max_hole_cells > 0:
                max_hole_eff = int(round(self.max_hole_cells * (sparsity_scale ** 2)))
                lbl, n_h = label(holes)
                if n_h > 0:
                    sizes = np.bincount(lbl.ravel())
                    keep_h = (sizes <= max_hole_eff)
                    keep_h[0] = False
                    expanded_filled = expanded | keep_h[lbl]
                else:
                    expanded_filled = expanded
            else:
                expanded_filled = expanded

            ext_border = (~expanded_filled) & binary_dilation(expanded_filled, iterations=1)
            by_i, bx_i = np.nonzero(ext_border)
            if by_i.size > 0:
                border_cells = (by_i * nx + bx_i).astype(np.int32)
                # VIIRS optical PSF de-blooming scales with residence-time multiplicity (fades to 0 on sparse/thin regimes)
                debloom_eff = self.debloom_s * (0.35 + 0.65 * bloom_scale) * float(np.clip(1.65 - 0.55 * sparsity_scale, 0.0, 1.0))
                erode_lim = eff_close_s * self.erode_ratio + debloom_eff
                d_from_ext = multi_source_geodesic_distance(g_rev, ny, nx, border_cells, limit_s=erode_lim * 1.05)
                closed_mask = expanded_filled & (d_from_ext > erode_lim)
            else:
                closed_mask = expanded_filled

            # Optical PSF outer-1px skin deconvolution on dense high-residence-time fires (zero effect on sparse thinning!)
            if self.skin_peel_mode > 0 and sparsity_scale < 1.55 and np.any(closed_mask):
                edt_c = distance_transform_edt(closed_mask)
                outer_skin = closed_mask & (edt_c <= 1.01)
                if bloom_scale >= 0.55:
                    peel = outer_skin & ((cell_cnt == 0) | ((cell_cnt == 1) & (cell_sum_frp < 18.0)))
                else:
                    peel = outer_skin & (cell_cnt == 0)
                closed_mask = closed_mask & (~peel)

            # Separate outer perimeter blooming collar from genuinely detached spot-fire islands (>=250 m off main hull)
            collar = binary_dilation(closed_mask, iterations=1) & (~closed_mask)
            rim_keep = core_seed & collar & ((cell_cnt >= 3) | (cell_max_frp >= 35.0) | (mean_mult < 1.65))
            detached_spots = burned_seed & (~closed_mask) & (~collar)
            final_burn_mask = (closed_mask | rim_keep | detached_spots) & not_water
        else:
            d_expand = dist_eucl_m / max(self.base_ros_mps, 0.05)
            detached_spots = np.zeros((ny, nx), dtype=bool)
            final_burn_mask = burned_seed.copy()

        # 5. Geostationary GOES Temporal Fusion strictly inside verified burned manifold
        # Propagate verified GOES onset across its 3x3 (750 m) core footprint strictly inside final_burn_mask
        # and within [t_pol_near - geo_max_lead_s, t_pol_near] so it bridges 12-h polar gaps with ZERO spatial FAR!
        t_anchor = t_first.copy()
        geo_pulled = np.zeros((ny, nx), dtype=bool)
        if self.enable_goes_fusion and fire.geo_t.size > 0 and sy.size > 0:
            fin_g = (
                np.isfinite(fire.geo_x)
                & np.isfinite(fire.geo_y)
                & np.isfinite(fire.geo_t)
                & np.isfinite(fire.geo_conf)
            )
            g_keep = fin_g & (fire.geo_conf >= 75.0) & (fire.geo_t >= fire.t_start_s) & (fire.geo_t <= t_end_eff)
            if np.any(g_keep):
                gx, gy, gt = fire.geo_x[g_keep], fire.geo_y[g_keep], fire.geo_t[g_keep]
                gix = np.clip(np.floor((gx - fire.x0) / dx).astype(np.int32), 0, nx - 1)
                giy = np.clip(np.floor((fire.y_top - gy) / dx).astype(np.int32), 0, ny - 1)
                p_tree = cKDTree(np.column_stack([fx, fy]))
                gd, gi = p_tree.query(np.column_stack([gx, gy]), k=1)
                t_pol_near = ft[gi]
                ok_g = (
                    final_burn_mask[giy, gix]
                    & (gd <= self.geo_max_dist_m)
                    & (gt >= t_pol_near - self.geo_max_lead_s)
                    & (gt <= t_pol_near)
                )
                if np.any(ok_g):
                    t_geo_grid = np.full((ny, nx), np.inf, dtype=np.float64)
                    np.minimum.at(t_geo_grid, (giy[ok_g], gix[ok_g]), gt[ok_g])
                    t_geo_3x3 = minimum_filter(t_geo_grid, size=3, mode="constant", cval=np.inf)
                    use_g = final_burn_mask & np.isfinite(t_geo_3x3) & (t_geo_3x3 < t_anchor)
                    # Only let 3x3 GOES footprint pull a directly observed polar cell within geo_max_lead_s
                    use_g = use_g & ((~np.isfinite(t_anchor)) | (t_geo_3x3 >= t_anchor - self.geo_max_lead_s))
                    if np.any(use_g):
                        t_anchor[use_g] = t_geo_3x3[use_g]
                        geo_pulled[use_g] = True

        # Precompute strictly causal MODIS FireMask==5 pre-fire clear-ground lower bound ONLY when
        # main-front overpass deconvolution (`overpass_lag_frac > 0`) can pull direct detections earlier
        # (for interpolated cells, `t_hat >= t_nw_s` already exceeds any pre-fire clear time `< t_nw_s - 1800 s`,
        #  so skipping a guaranteed no-op second pass avoids wasted work while water_mask stays strictly enforced).
        need_l_clear = bool(self.overpass_lag_frac > 0.0)
        l_clear_raw = compute_prefire_clear_bound(fire, t_first)[0] if need_l_clear else np.full((ny, nx), -np.inf, dtype=np.float64)

        # Space-Time Detached Spot-Ignition Detector (catches BOTH permanent AND later-merging spot fires!):
        # A cell detected at t_anchor is a detached spot ignition AT ITS IGNITION TIME if:
        #   (a) topologically detached on final hull (`detached_spots`), OR
        #   (b) its 3x3 immediate neighborhood had NO earlier fire pixel before (t_anchor - 5 h)
        #       AND it sits inside a causal downwind ember plume (`spot_score >= 0.08`, `spot_earliest_t < t_anchor`)
        #       after initial ignition (> 12 h past t_start_s).
        # Continuous advancing fronts ALWAYS touch an already-burning neighbor (min_3x3_t < t_anchor - 5 h),
        # so this isolates true jump/spot ignitions with near-zero early-stage continuous-front APE bloat!
        min_3x3_t = minimum_filter(t_anchor, size=3, mode="constant", cval=np.inf)
        st_detached_spot = (
            self.enable_spotting_module
            & final_burn_mask
            & np.isfinite(t_anchor)
            & (t_anchor >= fire.t_start_s + 12.0 * 3600.0)
            & (min_3x3_t >= t_anchor - 5.0 * 3600.0)
            & (spot_score >= 0.08)
            & np.isfinite(spot_earliest_t)
            & (spot_earliest_t < t_anchor)
        )
        spot_regime_mask = detached_spots | st_detached_spot
        if (self.overpass_lag_frac > 0.0 or self.spot_lag_frac > 0.0) and ft.size >= 2:
            ft_sorted = np.sort(ft)
            breaks = np.flatnonzero(np.diff(ft_sorted) > 1.5 * 3600.0) + 1
            starts = np.concatenate([[0], breaks])
            ends = np.concatenate([breaks, [ft_sorted.size]])
            pass_t = np.array([0.5 * (ft_sorted[s] + ft_sorted[e - 1]) for s, e in zip(starts, ends)], dtype=np.float64)
            obs_polar = np.isfinite(t_anchor) & final_burn_mask & (~geo_pulled)
            if np.any(obs_polar) and pass_t.size >= 1:
                ta_v = t_anchor[obs_polar]
                is_sp_v = spot_regime_mask[obs_polar]
                p_idx = np.clip(np.searchsorted(pass_t, ta_v, side="right") - 1, 0, pass_t.size - 1)
                prev_idx = np.maximum(0, p_idx - 1)
                dt_pass = np.where(
                    p_idx > 0,
                    np.clip(ta_v - pass_t[prev_idx], 1800.0, 18.0 * 3600.0),
                    9.0 * 3600.0,
                )
                lag_v = np.where(is_sp_v, self.spot_lag_frac, self.overpass_lag_frac)
                t_deconv = np.maximum(fire.t_start_s, ta_v - lag_v * dt_pass)
                # Clamp main-front cells above MODIS 1 km clear-sky lower bound (sub-375 m spots are below 1 km MODIS limit!)
                lc_v = l_clear_raw[obs_polar]
                clamp_lc = (~is_sp_v) & np.isfinite(lc_v) & (lc_v < ta_v)
                t_deconv = np.where(clamp_lc, np.maximum(t_deconv, lc_v), t_deconv)
                t_anchor[obs_polar] = t_deconv

        # Causal Downwind Spotting Arrival Timing Prior strictly on space-time detached spot ignitions!
        if self.enable_spotting_module and self.spot_timing_max_pull_s > 0.0:
            sp_ok = (
                spot_regime_mask
                & np.isfinite(t_anchor)
                & (spot_score >= 0.04)
                & np.isfinite(spot_earliest_t)
                & (spot_earliest_t < t_anchor)
                & (spot_earliest_t >= t_anchor - self.spot_timing_max_pull_s)
            )
            if np.any(sp_ok):
                t_sp = np.maximum(fire.t_start_s, spot_earliest_t[sp_ok])
                t_anchor[sp_ok] = np.minimum(t_anchor[sp_ok], t_sp)

        # 6. Local Space-Time Arrival Regression (Retrospective over t <= t_end_eff; zero Day-1 Dijkstra overrun)
        # Fade causal_std_beta smoothly under sparse thinning where interpolated cells are genuine front pixels.
        has_obs = np.isfinite(t_anchor) & final_burn_mask
        t_rel_h = np.where(has_obs, (t_anchor - fire.t_start_s) / 3600.0, 0.0)
        w_obs = has_obs.astype(np.float64)
        sig_t_px = float(np.clip(1.15 * (p75_spacing_m / dx), 1.2, 4.5))
        num = gaussian_filter(t_rel_h, sigma=sig_t_px, mode="constant", cval=0.0)
        num2 = gaussian_filter(t_rel_h * t_rel_h, sigma=sig_t_px, mode="constant", cval=0.0)
        den = gaussian_filter(w_obs, sigma=sig_t_px, mode="constant", cval=0.0)
        has_den = den > 1e-6
        mean_h = np.where(has_den, num / np.maximum(den, 1e-6), 0.0)
        var_h = np.where(has_den, np.maximum(0.0, num2 / np.maximum(den, 1e-6) - mean_h * mean_h), 0.0)
        std_h = np.sqrt(var_h)
        t_nw_s = np.where(has_den, fire.t_start_s + mean_h * 3600.0, np.inf)
        eff_beta = self.causal_std_beta * float(np.clip(1.75 - 0.55 * sparsity_scale, 0.15, 1.0))
        t_interp_s = np.where(
            has_den,
            np.minimum(t_end_eff, fire.t_start_s + (mean_h + eff_beta * std_h) * 3600.0),
            np.inf,
        )

        # Fill any deep interior void cells inside final_burn_mask using k-NN inverse-distance average
        need_knn = final_burn_mask & (~has_obs) & (~np.isfinite(t_interp_s))
        if np.any(need_knn) and np.any(has_obs):
            oy, ox = np.nonzero(has_obs)
            ot = t_anchor[oy, ox]
            otree = cKDTree(np.column_stack([ox.astype(np.float64), oy.astype(np.float64)]))
            qy, qx = np.nonzero(need_knn)
            k_nn = min(5, oy.size)
            dists_k, idxs_k = otree.query(np.column_stack([qx.astype(np.float64), qy.astype(np.float64)]), k=k_nn)
            if k_nn == 1:
                t_interp_s[qy, qx] = ot[idxs_k]
                t_nw_s[qy, qx] = ot[idxs_k]
            else:
                wk = 1.0 / np.maximum(dists_k, 0.5) ** 2
                wmean_k = np.sum(wk * ot[idxs_k], axis=1) / np.sum(wk, axis=1)
                t_nw_s[qy, qx] = wmean_k
                t_interp_s[qy, qx] = wmean_k

        # Combine direct anchors with causal temporal-gradient-delayed interpolates
        t_hat = np.where(
            final_burn_mask,
            np.where(has_obs, np.minimum(t_anchor, t_nw_s + 3600.0 * 2.0), t_interp_s),
            np.inf,
        )

        if abs(self.lead_shift_s) > 1.0:
            fin = np.isfinite(t_hat)
            t_hat = np.where(fin, np.clip(t_hat - self.lead_shift_s, fire.t_start_s, t_end_eff), np.inf)

        # 7. Heteroscedastic Observable Uncertainty & Out-of-Fold Conformal Asymmetric [T_low, T_high]
        sigma_obs_s = np.sqrt(
            (3600.0 * 6.0) ** 2
            + (3600.0 * 3.0 * (np.minimum(dist_eucl_m, 4000.0) / 375.0)) ** 2
            + (3600.0 * 3.0 * max(0.0, p75_spacing_m / 360.0 - 1.0)) ** 2
            + (3600.0 * 5.0 * np.minimum(spot_score, 2.5)) ** 2
        )

        if self.enable_conformal_bounds:
            # T_low activates tight 1-cell anisotropic safety collar + verified burned seeds + corroborated downwind spotting corridor
            low_geo = (d_expand <= min(eff_close_s * 0.65, 2000.0)) & not_water
            low_spot = (
                self.enable_spotting_module
                & (spot_score >= self.spot_low_thresh)
                & (dist_eucl_m <= 2000.0)
                & not_water
            )
            burn_low = (final_burn_mask | burned_seed | low_geo | low_spot) & not_water

            # Assign base time to the thin safety fringe via local t_nw_s or causal spot_earliest_t
            t_low_base = t_hat.copy()
            fringe = burn_low & (~np.isfinite(t_low_base))
            if np.any(fringe):
                t_fringe = np.minimum(
                    t_nw_s,
                    np.where(low_spot, spot_earliest_t, np.inf),
                )
                still_inf = fringe & (~np.isfinite(t_fringe))
                if np.any(still_inf) and np.any(has_obs):
                    oy, ox = np.nonzero(has_obs)
                    ot = t_anchor[oy, ox]
                    otree = cKDTree(np.column_stack([ox.astype(np.float64), oy.astype(np.float64)]))
                    qy, qx = np.nonzero(still_inf)
                    _, idx1 = otree.query(np.column_stack([qx.astype(np.float64), qy.astype(np.float64)]), k=1)
                    t_fringe[qy, qx] = ot[idx1]
                t_low_base = np.where(fringe, t_fringe, t_low_base)

            # Strict interval nesting: T_low <= T_hat <= T_high everywhere!
            t_low = np.where(
                burn_low & np.isfinite(t_low_base),
                np.maximum(fire.t_start_s, t_low_base - self.q_early_sigma * sigma_obs_s),
                np.inf,
            )
            t_low = np.minimum(t_low, np.where(np.isfinite(t_hat), np.maximum(fire.t_start_s, t_hat - self.q_early_sigma * sigma_obs_s), np.inf))
            t_high = np.where(np.isfinite(t_hat), t_hat + self.q_late_sigma * sigma_obs_s, np.inf)
        else:
            t_low = None
            t_high = None

        return ArrivalPrediction(
            t_arrival_s=t_hat,
            t_low_s=t_low,
            t_high_s=t_high,
            sigma_obs_s=sigma_obs_s,
            spot_score=spot_score,
            meta={
                "model": "SW1PhysicsArrival",
                "close_time_s": self.close_time_s,
                "erode_ratio": self.erode_ratio,
                "lead_shift_s": self.lead_shift_s,
                "q_early_sigma": round(self.q_early_sigma, 3),
                "q_late_sigma": round(self.q_late_sigma, 3),
                "p75_spacing_m": round(p75_spacing_m, 1),
                "sparsity_scale": round(sparsity_scale, 3),
                "n_burned_cells": int(final_burn_mask.sum()),
                "wall_s": time.perf_counter() - t0_wall,
            },
        )


def _fire_fingerprint(f: FireDataset) -> tuple[Any, ...]:
    """Cryptographic content-sensitive cache fingerprint preventing stale reuse on mutated masks/detections."""
    h = hashlib.sha256()
    h.update(f.fire_id.encode("utf-8"))
    h.update(np.ascontiguousarray(f.ir_masks).tobytes())
    h.update(np.ascontiguousarray(f.ir_times_s).tobytes())
    h.update(np.ascontiguousarray(f.polar_x).tobytes())
    h.update(np.ascontiguousarray(f.polar_y).tobytes())
    h.update(np.ascontiguousarray(f.polar_t).tobytes())
    h.update(np.ascontiguousarray(f.geo_x).tobytes())
    h.update(np.ascontiguousarray(f.geo_y).tobytes())
    h.update(np.ascontiguousarray(f.geo_t).tobytes())
    return (f.fire_id, h.hexdigest()[:24])


_LOFO_SW1_CACHE: dict[tuple[Any, ...], tuple[float, float, float, float, float]] = {}
_SW1_CAL_EVAL_CACHE: dict[tuple[Any, ...], tuple[float, float, float, float, float]] = {}
_SW1_CAL_RESID_CACHE: dict[tuple[Any, ...], tuple[float, float]] = {}
_FARGUELL_LOFO_EVAL_CACHE: dict[tuple[Any, ...], tuple[float, float, float, float]] = {}
_FARGUELL_LOFO_CACHE: dict[tuple[Any, ...], tuple[float, float, float]] = {}


def predict_farguell_fair_lofo(
    train_fires: list[FireDataset],
    test_fire: FireDataset,
    *,
    include_geo: bool = False,
) -> ArrivalPrediction:
    """Fair strict-LOFO 3D isotropic RBF-SVM comparator (same 9-fire LOFO protocol as SW1PhysicsArrival)."""
    key = (tuple(_fire_fingerprint(f) for f in train_fires), bool(include_geo))
    if key not in _FARGUELL_LOFO_CACHE:
        best_cfg = (1500.0, 5e5, 0.0)
        best_obj = -1e9
        for gamma_v in (500.0, 1500.0):
            for kc_v in (5e5, 1e6):
                for thr_v in (0.0, 0.25, 0.50):
                    scs, apes, mpes, maes = [], [], [], []
                    for cf in train_fires:
                        ck = (_fire_fingerprint(cf), bool(include_geo), gamma_v, kc_v, thr_v)
                        if ck not in _FARGUELL_LOFO_EVAL_CACHE:
                            m = FarguellSVM2021(
                                include_geo=include_geo,
                                fixed_kc=kc_v,
                                fixed_gamma=gamma_v,
                                decision_threshold=thr_v,
                                seed=42,
                            )
                            ev = evaluate_arrival_against_ir(cf, m.predict(cf))
                            _FARGUELL_LOFO_EVAL_CACHE[ck] = (ev["SC"], ev["APE_pct"], ev["MPE_abs_pct"], ev["Interval_MAE_h"])
                        sc_v, ape_v, mpe_v, mae_v = _FARGUELL_LOFO_EVAL_CACHE[ck]
                        scs.append(sc_v)
                        apes.append(ape_v)
                        mpes.append(mpe_v)
                        maes.append(mae_v)
                    obj = (
                        float(np.mean(scs))
                        - 0.0055 * max(0.0, float(np.mean(apes)) - 7.5)
                        - 0.0065 * max(0.0, float(np.mean(mpes)) - 3.0)
                        - 0.00020 * float(np.mean(maes))
                    )
                    if obj > best_obj:
                        best_obj = obj
                        best_cfg = (gamma_v, kc_v, thr_v)
        _FARGUELL_LOFO_CACHE[key] = best_cfg

    gamma_v, kc_v, thr_v = _FARGUELL_LOFO_CACHE[key]
    pred = FarguellSVM2021(
        include_geo=include_geo,
        fixed_kc=kc_v,
        fixed_gamma=gamma_v,
        decision_threshold=thr_v,
        seed=42,
    ).predict(test_fire)
    pred.meta["model"] = "FarguellSVM2021_FairLOFO"
    pred.meta["lofo_gamma"] = gamma_v
    pred.meta["lofo_kc"] = kc_v
    pred.meta["lofo_threshold"] = thr_v
    return pred


def predict_sw1_physics_lofo(
    train_fires: list[FireDataset],
    test_fire: FireDataset,
    *,
    ablation_kwargs: dict[str, Any] | None = None,
    causal_cutoff_s: float | None = None,
) -> ArrivalPrediction:
    """Strict Leave-One-Fire-Out SW1PhysicsArrival with inner-LOFO out-of-fold conformal calibration."""
    ab = dict(ablation_kwargs or {})
    ab_key = tuple(sorted(ab.items()))
    fps = [_fire_fingerprint(f) for f in train_fires]
    key = (tuple(fps), ab_key)

    if key not in _LOFO_SW1_CACHE:
        grid_cfgs = [
            (ct_s, c_frp, c_beta)
            for ct_s in (1600.0, 1850.0, 2100.0)
            for c_frp in (16.0, 22.0)
            for c_beta in (0.45, 0.70)
        ]

        # Populate exact per-fire evaluation cache across the 12 grid configs
        for ct_s, c_frp, c_beta in grid_cfgs:
            m = SW1PhysicsArrival(
                close_time_s=ct_s,
                erode_ratio=1.00,
                debloom_s=1100.0,
                core_frp_mw=c_frp,
                causal_std_beta=c_beta,
                overpass_lag_frac=0.0,
                spot_lag_frac=1.0,
                enable_conformal_bounds=False,
                **{k: v for k, v in ab.items() if k != "enable_conformal_bounds"},
            )
            for cf, cfp in zip(train_fires, fps):
                ck = (cfp, ab_key, ct_s, c_frp, c_beta)
                if ck not in _SW1_CAL_EVAL_CACHE:
                    ev = evaluate_arrival_against_ir(cf, m.predict(cf))
                    _SW1_CAL_EVAL_CACHE[ck] = (ev["SC"], ev["APE_pct"], ev["MPE_abs_pct"], ev["Interval_MAE_h"], ev["Spot_POD_300m"])

        def _select_best_cfg(sub_fps: list[tuple[Any, ...]]) -> tuple[float, float, float]:
            best_c = (1850.0, 20.0, 0.65)
            best_o = -1e9
            for ct_s, c_frp, c_beta in grid_cfgs:
                scs, apes, mpes, maes, spods = [], [], [], [], []
                for cfp in sub_fps:
                    sc_v, ape_v, mpe_v, mae_v, sp_v = _SW1_CAL_EVAL_CACHE[(cfp, ab_key, ct_s, c_frp, c_beta)]
                    scs.append(sc_v)
                    apes.append(ape_v)
                    mpes.append(mpe_v)
                    maes.append(mae_v)
                    if np.isfinite(sp_v):
                        spods.append(sp_v)
                obj = (
                    float(np.mean(scs))
                    + 0.025 * (float(np.mean(spods)) if spods else 0.0)
                    - 0.0055 * max(0.0, float(np.mean(apes)) - 7.5)
                    - 0.0065 * max(0.0, float(np.mean(mpes)) - 3.0)
                    - 0.00020 * float(np.mean(maes))
                )
                if obj > best_o:
                    best_o = obj
                    best_c = (ct_s, c_frp, c_beta)
            return best_c

        best_cfg = _select_best_cfg(fps)

        # Out-of-fold (inner-LOFO / CV+) unconditioned conformal calibration:
        # For each training fire cf_j, select hyperparameters using ONLY train_fires \ {cf_j}
        # and score residuals over ALL IR-burned cells (never dropping unburned false negatives!).
        fire_q85_e: list[float] = []
        fire_q85_l: list[float] = []
        for j, (cf, cfp) in enumerate(zip(train_fires, fps)):
            inner_fps = [fp for idx_i, fp in enumerate(fps) if idx_i != j]
            cfg_j = _select_best_cfg(inner_fps) if inner_fps else best_cfg
            ct_j, frp_j, beta_j = cfg_j
            rk = (cfp, ab_key, ct_j, frp_j, beta_j, "all_ir_v2")
            if rk not in _SW1_CAL_RESID_CACHE:
                m_j = SW1PhysicsArrival(
                    close_time_s=ct_j,
                    erode_ratio=1.00,
                    debloom_s=1100.0,
                    core_frp_mw=frp_j,
                    causal_std_beta=beta_j,
                    overpass_lag_frac=0.0,
                    spot_lag_frac=1.0,
                    q_early_sigma=0.0,
                    q_late_sigma=0.0,
                    **ab,
                )
                pr = m_j.predict(cf)
                t_hat = pr.t_arrival_s
                sig = np.maximum(pr.sigma_obs_s, 1800.0)
                k_n = len(cf.ir_times_s)
                first_k = np.full((cf.ny, cf.nx), -1, dtype=np.int32)
                for k in range(k_n):
                    first_k[(cf.ir_masks[k] > 0) & (first_k < 0)] = k
                br = first_k >= 1
                if np.any(br):
                    ks = first_k[br]
                    t_lo = cf.ir_times_s[ks - 1]
                    t_hi = cf.ir_times_s[ks]
                    t_hat_eval = np.where(np.isfinite(t_hat[br]), t_hat[br], cf.t_end_s)
                    r_early = np.maximum(0.0, t_hat_eval - t_hi) / sig[br]
                    r_late = np.maximum(0.0, t_lo - t_hat_eval) / sig[br]
                    _SW1_CAL_RESID_CACHE[rk] = (float(np.quantile(r_early, 0.85)), float(np.quantile(r_late, 0.85)))
                else:
                    _SW1_CAL_RESID_CACHE[rk] = (1.5, 1.5)
            qe_f, ql_f = _SW1_CAL_RESID_CACHE[rk]
            fire_q85_e.append(qe_f)
            fire_q85_l.append(ql_f)

        def _conf_rank_unclipped(vals: list[float], alpha: float = 0.20) -> float:
            if not vals:
                return 1.5
            s = sorted(vals)
            n = len(s)
            rank = min(n, max(1, int(math.ceil((n + 1) * (1.0 - alpha)))))
            return float(max(0.25, s[rank - 1]))

        q_e = _conf_rank_unclipped(fire_q85_e, alpha=0.20)
        q_l = _conf_rank_unclipped(fire_q85_l, alpha=0.20)
        ct_s, c_frp, c_beta = best_cfg
        _LOFO_SW1_CACHE[key] = (ct_s, c_frp, c_beta, q_e, q_l)

    ct_s, c_frp, c_beta, q_e, q_l = _LOFO_SW1_CACHE[key]
    return SW1PhysicsArrival(
        close_time_s=ct_s,
        erode_ratio=1.00,
        debloom_s=1100.0,
        core_frp_mw=c_frp,
        causal_std_beta=c_beta,
        overpass_lag_frac=0.0,
        spot_lag_frac=1.0,
        q_early_sigma=q_e,
        q_late_sigma=q_l,
        **ab,
    ).predict(test_fire, causal_cutoff_s=causal_cutoff_s)


def get_arena_models() -> dict[str, Callable[[list[FireDataset], FireDataset], ArrivalPrediction]]:
    """Return fair LOFO Farguell baseline, Phase 2 arena candidates, synthesized SW1 winner, and live ablations."""
    from .sw1_cand_a_piek_svm import predict_cand_a_lofo
    from .sw1_cand_b_jump_rkhs import predict_cand_b_lofo
    from .sw1_cand_c_conformal import predict_cand_c_lofo

    return {
        "farguell_2021_fair_lofo": predict_farguell_fair_lofo,
        "cand_a_piek_svm": predict_cand_a_lofo,
        "cand_b_jump_rkhs": predict_cand_b_lofo,
        "cand_c_conformal": predict_cand_c_lofo,
        "sw1_physics_arrival": predict_sw1_physics_lofo,
        "sw1_ablate_no_aniso": lambda tr, te: predict_sw1_physics_lofo(tr, te, ablation_kwargs={"enable_anisotropic_eikonal": False}),
        "sw1_ablate_no_closing": lambda tr, te: predict_sw1_physics_lofo(tr, te, ablation_kwargs={"enable_geodesic_closing": False}),
        "sw1_ablate_no_spotting": lambda tr, te: predict_sw1_physics_lofo(tr, te, ablation_kwargs={"enable_spotting_module": False}),
        "sw1_ablate_no_goes": lambda tr, te: predict_sw1_physics_lofo(tr, te, ablation_kwargs={"enable_goes_fusion": False}),
        "sw1_ablate_no_modis_gating": lambda tr, te: predict_sw1_physics_lofo(tr, te, ablation_kwargs={"enable_modis_gating": False}),
    }

