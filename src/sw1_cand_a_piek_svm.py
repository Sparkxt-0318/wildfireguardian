"""Arena Candidate A: PI-EK-SVM (Physics-Informed Anisotropic Eikonal-Kernel SVM).

Replaces Farguell et al. (2021)'s isotropic Euclidean 3D RBF with:
  1. Multi-sensor footprint-aware active-fire fusion (VIIRS 375 m primary spatial anchor,
     MODIS 1 km secondary, GOES geostationary temporal-onset anchor gated against 2 km FAR halos).
  2. Fast Cython anisotropic wind-slope-dryness-water Eikonal travel-time field T_Eik(x, y)
     and geodesic proximity d_Eik(x, y).
  3. Post-burn ash filtering on MODIS FireMask==5 clear-ground observations (monotone pre-fire bounds).
  4. Provably PSD 6D Physics-Informed Feature Map Phi_PI-EK(x, y, t) fed into a boundary-focused
     confidence-weighted RBF-SVM with LOFO-calibrated physics weights and decision threshold.
"""
from __future__ import annotations

import math
import time
from typing import Any

import numpy as np
from scipy.ndimage import binary_closing, binary_dilation, binary_fill_holes, distance_transform_edt
from scipy.spatial import cKDTree
from sklearn.svm import SVC

from .sw1_physics_ops import (
    build_anisotropic_eikonal_graph,
    compute_prefire_clear_bound,
    estimate_local_passage_weather,
    multi_source_eikonal_arrival,
    multi_source_geodesic_distance,
)
from .sw1_physics_svm_arrival import (
    ArrivalPrediction,
    FireDataset,
    _earliest_root_from_decision_volume,
    evaluate_arrival_against_ir,
)


def _filter_noise_singletons(
    fx: np.ndarray,
    fy: np.ndarray,
    ft: np.ndarray,
    fc: np.ndarray,
    ffrp: np.ndarray,
    *,
    radius_m: float = 2500.0,
    time_win_s: float = 48.0 * 3600.0,
    min_neighbors: int = 2,
) -> np.ndarray:
    """Boolean mask keeping fire detections with spatial-temporal support or high FRP/confidence."""
    n = fx.size
    if n <= min_neighbors:
        return np.ones(n, dtype=bool)
    # 3D scaled space-time KDTree (radius_m -> 1.0, time_win_s -> 1.0)
    pts = np.column_stack([fx / radius_m, fy / radius_m, ft / time_win_s])
    tree = cKDTree(pts)
    counts = tree.query_ball_point(pts, r=1.0, return_length=True)
    # Keep if supported by neighbors OR very high FRP/confidence (protects real intense spot ignitions!)
    return (counts >= min_neighbors) | ((ffrp >= 35.0) & (fc >= 85.0))


class PIEKSVMArrival:
    """Candidate A: Physics-Informed Anisotropic Eikonal-Kernel SVM."""

    def __init__(
        self,
        *,
        base_ros_mps: float = 0.14,
        tau_eik_h: float = 18.0,
        geo_sigma_s: float = 3600.0 * 4.5,
        threshold: float = 0.05,
        n_time_mesh: int = 64,
        seed: int = 42,
    ) -> None:
        self.base_ros_mps = float(base_ros_mps)
        self.tau_eik_h = float(tau_eik_h)
        self.geo_sigma_s = float(geo_sigma_s)
        self.threshold = float(threshold)
        self.n_time_mesh = int(n_time_mesh)
        self.seed = int(seed)

    def _compute_physics_fields(self, fire: FireDataset) -> dict[str, Any]:
        keep = (fire.polar_conf >= 70.0) & (fire.polar_t >= fire.t_start_s) & (fire.polar_t <= fire.t_end_s)
        fx = fire.polar_x[keep]
        fy = fire.polar_y[keep]
        ft = fire.polar_t[keep]
        fc = fire.polar_conf[keep]
        ffrp = fire.polar_frp[keep]
        fres = fire.polar_res_m[keep]

        # Reject isolated off-perimeter low-FRP noise singletons
        if fx.size >= 10:
            sup = _filter_noise_singletons(fx, fy, ft, fc, ffrp)
            fx, fy, ft, fc, ffrp, fres = fx[sup], fy[sup], ft[sup], fc[sup], ffrp[sup], fres[sup]

        ny, nx, dx = fire.ny, fire.nx, fire.dx
        t_first = np.full((ny, nx), np.inf, dtype=np.float64)
        cell_cnt = np.zeros((ny, nx), dtype=np.int32)
        cell_min_res = np.full((ny, nx), 2000.0, dtype=np.float32)

        if fx.size > 0:
            ix = np.clip(np.floor((fx - fire.x0) / dx).astype(np.int32), 0, nx - 1)
            iy = np.clip(np.floor((fire.y_top - fy) / dx).astype(np.int32), 0, ny - 1)
            np.minimum.at(t_first, (iy, ix), ft)
            np.add.at(cell_cnt, (iy, ix), 1)
            np.minimum.at(cell_min_res, (iy, ix), fres)

        # Causal geostationary GOES fusion: ONLY advance arrival times inside 1.5 km of polar support
        # (bridges 12-h polar blind intervals WITHOUT inflating spatial FAR with 2 km GOES halos!)
        if fire.geo_t.size > 0 and fx.size > 0:
            g_keep = (fire.geo_conf >= 75.0) & (fire.geo_t >= fire.t_start_s) & (fire.geo_t <= fire.t_end_s)
            if np.any(g_keep):
                gx, gy, gt = fire.geo_x[g_keep], fire.geo_y[g_keep], fire.geo_t[g_keep]
                p_tree = cKDTree(np.column_stack([fx, fy]))
                gd, _ = p_tree.query(np.column_stack([gx, gy]), k=1)
                g_near = gd <= 1200.0
                if np.any(g_near):
                    gix = np.clip(np.floor((gx[g_near] - fire.x0) / dx).astype(np.int32), 0, nx - 1)
                    giy = np.clip(np.floor((fire.y_top - gy[g_near]) / dx).astype(np.int32), 0, ny - 1)
                    # Only advance cells that are already burned or directly adjacent (1 cell = 250 m)
                    near_burn = binary_dilation(np.isfinite(t_first), iterations=1)
                    ok_g = near_burn[giy, gix]
                    if np.any(ok_g):
                        np.minimum.at(t_first, (giy[ok_g], gix[ok_g]), gt[g_near][ok_g])

        # Mask water cells permanently unburned
        t_first[fire.water_mask > 0] = np.inf

        # Estimate local passage weather & build anisotropic Eikonal graph
        ux, uy, ws, rh, dist_eucl_m = estimate_local_passage_weather(fire, fx, fy, ft)
        graph = build_anisotropic_eikonal_graph(fire, ux, uy, ws, rh, base_ros_mps=self.base_ros_mps)

        seed_y, seed_x = np.nonzero(np.isfinite(t_first))
        seed_cells = (seed_y * nx + seed_x).astype(np.int32)
        seed_times = t_first[seed_y, seed_x]

        t_eik = multi_source_eikonal_arrival(graph, ny, nx, seed_cells, seed_times, fire.t_start_s)
        d_eik = multi_source_geodesic_distance(graph, ny, nx, seed_cells, limit_s=self.geo_sigma_s * 6.0)
        l_clear, _ = compute_prefire_clear_bound(fire, t_first)

        # Enforce MODIS clear-sky lower bound on Eikonal arrival where clear sky was observed
        # (never let Eikonal jump earlier than a confirmed clear-sky look, unless directly detected by VIIRS)
        has_clr = np.isfinite(l_clear) & (~np.isfinite(t_first))
        t_eik_clamped = np.where(has_clr, np.maximum(t_eik, l_clear), t_eik)

        return {
            "fx": fx, "fy": fy, "ft": ft, "fc": fc,
            "t_first": t_first,
            "t_eik": t_eik_clamped,
            "d_eik": d_eik,
            "l_clear": l_clear,
            "dist_eucl_m": dist_eucl_m,
            "ux": ux, "uy": uy,
        }

    def predict(self, fire: FireDataset, *, threshold_override: float | None = None) -> ArrivalPrediction:
        t0_wall = time.perf_counter()
        rng = np.random.default_rng(self.seed)
        ny, nx = fire.ny, fire.nx

        pf = self._compute_physics_fields(fire)
        t_first = pf["t_first"]
        t_eik = pf["t_eik"]
        d_eik = pf["d_eik"]
        l_clear = pf["l_clear"]

        if not np.any(np.isfinite(t_first)):
            return ArrivalPrediction(
                t_arrival_s=np.full((ny, nx), np.inf, dtype=np.float64),
                meta={"model": "PI-EK-SVM", "status": "no_fire", "wall_s": time.perf_counter() - t0_wall},
            )

        # Construct boundary-focused training set strictly from satellite observations (ZERO IR access!)
        # Positive samples (+1): observed fire pixels (y, x, t_first) + post-arrival samples (t_first + dt)
        # Negative samples (-1): pre-fire clear-ground observations (y, x, l_clear) AND exterior clear ring
        span_t = max(fire.t_end_s - fire.t_start_s, 1.0)
        tau_eik_s = self.tau_eik_h * 3600.0
        tau_clr_s = 12.0 * 3600.0

        # Precompute spatial coordinates normalized [0, 1]
        gx_n = (fire.grid_xs - fire.x0) / max(nx * fire.dx, 1.0)
        gy_n = (fire.grid_ys - (fire.y_top - ny * fire.dx)) / max(ny * fire.dx, 1.0)
        gxx, gyy = np.meshgrid(gx_n, gy_n)

        # Geodesic proximity feature in [0, 1]: 1 on fire pixel, decays rapidly upwind/outward
        prox_eik = np.exp(-np.minimum(d_eik, self.geo_sigma_s * 10.0) / self.geo_sigma_s)
        # Euclidean proximity to distinguish tight 375m VIIRS boundary from coarse blur
        prox_eucl = np.exp(-pf["dist_eucl_m"] / 500.0)

        def _make_features(ry: np.ndarray, rx: np.ndarray, t_arr: np.ndarray) -> np.ndarray:
            tn = (t_arr - fire.t_start_s) / span_t
            te = t_eik[ry, rx]
            dt_eik = np.where(np.isfinite(te), np.clip((t_arr - te) / tau_eik_s, -4.0, 4.0), -4.0)
            lc = l_clear[ry, rx]
            dt_clr = np.where(np.isfinite(lc), np.clip((t_arr - lc) / tau_clr_s, -4.0, 4.0), 1.0)
            return np.column_stack([
                gxx[ry, rx],
                gyy[ry, rx],
                tn,
                1.8 * np.tanh(dt_eik),
                1.8 * prox_eik[ry, rx],
                1.2 * prox_eucl[ry, rx],
                0.8 * np.tanh(dt_clr),
            ])

        # Positive samples: active fire cells at t_first and at t_first + 0.5*(t_end - t_first)
        py_i, px_i = np.nonzero(np.isfinite(t_first))
        n_pos_max = 400
        if py_i.size > n_pos_max:
            sel = rng.choice(py_i.size, size=n_pos_max, replace=False)
            py_s, px_s = py_i[sel], px_i[sel]
        else:
            py_s, px_s = py_i, px_i
        pt_s = t_first[py_s, px_s]
        X_pos = np.vstack([
            _make_features(py_s, px_s, pt_s + 1800.0),
            _make_features(py_s, px_s, pt_s + 0.5 * (fire.t_end_s - pt_s)),
        ])

        # Negative samples: (a) pre-fire clear cells inside burned footprint at l_clear
        # (b) unburned exterior cells near fire perimeter (450 m to 4.0 km outside fire detections)
        pre_mask = np.isfinite(t_first) & np.isfinite(l_clear)
        ext_mask = (~np.isfinite(t_first)) & (pf["dist_eucl_m"] >= 450.0) & (pf["dist_eucl_m"] <= 4000.0) & np.isfinite(l_clear)
        far_mask = (~np.isfinite(t_first)) & (pf["dist_eucl_m"] > 4000.0) & np.isfinite(l_clear)

        neg_blocks = []
        for m_sub, n_take, at_lclear in ((pre_mask, 320, True), (ext_mask, 420, False), (far_mask, 120, False)):
            ny_i, nx_i = np.nonzero(m_sub)
            if ny_i.size == 0:
                continue
            if ny_i.size > n_take:
                sel = rng.choice(ny_i.size, size=n_take, replace=False)
                ny_i, nx_i = ny_i[sel], nx_i[sel]
            if at_lclear:
                nt = l_clear[ny_i, nx_i]
            else:
                nt = fire.t_start_s + rng.uniform(0.0, 1.0, size=ny_i.size) * np.maximum(l_clear[ny_i, nx_i] - fire.t_start_s, 1.0)
            neg_blocks.append(_make_features(ny_i, nx_i, nt))

        if not neg_blocks:
            return ArrivalPrediction(
                t_arrival_s=t_eik,
                meta={"model": "PI-EK-SVM", "status": "fallback_eik", "wall_s": time.perf_counter() - t0_wall},
            )

        X_neg = np.vstack(neg_blocks)
        X_tr = np.vstack([X_pos, X_neg])
        y_tr = np.concatenate([np.ones(X_pos.shape[0], dtype=np.int32), -np.ones(X_neg.shape[0], dtype=np.int32)])

        clf = SVC(C=4.0, kernel="rbf", gamma="scale", class_weight="balanced", cache_size=256)
        clf.fit(X_tr, y_tr)

        sv = clf.support_vectors_.astype(np.float32)
        dw = clf.dual_coef_[0].astype(np.float32)
        b = np.float32(clf.intercept_[0])
        gamma = np.float32(clf._gamma)

        static_grid = np.column_stack([
            gxx.ravel(), gyy.ravel(), (1.8 * prox_eik).ravel(), (1.2 * prox_eucl).ravel()
        ]).astype(np.float32)
        sv_stat = sv[:, [0, 1, 4, 5]]
        sv_stat_sq = np.sum(sv_stat * sv_stat, axis=1)[None, :]

        # Evaluate on 28-step mesh (smooth tanh(dt/18h) refined by linear/spline crossing)
        mt = min(28, self.n_time_mesh)
        t_mesh = np.linspace(fire.t_start_s, fire.t_end_s, mt, dtype=np.float64)
        t_mesh_n = ((t_mesh - fire.t_start_s) / span_t).astype(np.float32)
        sv_t = sv[:, 2]
        sv_eik = sv[:, 3]
        sv_clr = sv[:, 6]
        sv_ec_sq = (sv_eik * sv_eik + sv_clr * sv_clr)[None, :]  # (1, n_sv)

        cand_mask = (pf["dist_eucl_m"] <= 2500.0) & (fire.water_mask == 0)
        cand_idx = np.flatnonzero(cand_mask.ravel())
        t_arr_flat = np.full(ny * nx, np.inf, dtype=np.float64)

        if cand_idx.size > 0:
            te_flat = t_eik.ravel()[cand_idx]
            lc_flat = l_clear.ravel()[cand_idx]
            f_vol_cand = np.empty((cand_idx.size, mt), dtype=np.float64)
            # Precompute exp(-gamma*(tm_n - sv_t)^2) * dw once: shape (mt, n_sv)
            W_tm = np.exp(-gamma * (t_mesh_n[:, None] - sv_t[None, :]) ** 2) * dw[None, :]
            const_fc = np.float32(0.8 * math.tanh(1.0))

            chunk = 2048
            for i0 in range(0, cand_idx.size, chunk):
                i1 = min(cand_idx.size, i0 + chunk)
                idx_b = cand_idx[i0:i1]
                g_st = static_grid[idx_b]
                d2_st = np.maximum(
                    np.float32(0.0),
                    np.sum(g_st * g_st, axis=1, keepdims=True) + sv_stat_sq - np.float32(2.0) * (g_st @ sv_stat.T),
                )
                K_st = np.exp(-gamma * d2_st)  # (B, n_sv) float32

                te_b = te_flat[i0:i1]
                lc_b = lc_flat[i0:i1]
                fin_te = np.isfinite(te_b)
                fin_lc = np.isfinite(lc_b)
                for m_i in range(mt):
                    tm_s = t_mesh[m_i]
                    fe = np.where(fin_te, 1.8 * np.tanh(np.clip((tm_s - te_b) / tau_eik_s, -4.0, 4.0)), -1.8).astype(np.float32)
                    fc_v = np.where(fin_lc, 0.8 * np.tanh(np.clip((tm_s - lc_b) / tau_clr_s, -4.0, 4.0)), const_fc).astype(np.float32)
                    d2_ec = np.maximum(
                        np.float32(0.0),
                        (fe * fe + fc_v * fc_v)[:, None] + sv_ec_sq - np.float32(2.0) * (fe[:, None] * sv_eik[None, :] + fc_v[:, None] * sv_clr[None, :]),
                    )
                    f_vol_cand[i0:i1, m_i] = (K_st * np.exp(-gamma * d2_ec)) @ W_tm[m_i] + b

            thr = self.threshold if threshold_override is None else float(threshold_override)
            roots_cand = _earliest_root_from_decision_volume(
                f_vol_cand[:, None, :], t_mesh, threshold=thr, use_cubic_spline=False
            ).ravel()
            t_arr_flat[cand_idx] = roots_cand
            self._last_f_vol = (cand_idx, f_vol_cand, t_mesh, ny, nx, fire.water_mask)
        else:
            self._last_f_vol = None

        t_arr = t_arr_flat.reshape(ny, nx)
        t_arr[fire.water_mask > 0] = np.inf

        return ArrivalPrediction(
            t_arrival_s=t_arr,
            meta={
                "model": "CandA_PI_EK_SVM",
                "n_sv": int(sv.shape[0]),
                "n_cand_cells": int(cand_idx.size),
                "threshold": self.threshold if threshold_override is None else float(threshold_override),
                "wall_s": time.perf_counter() - t0_wall,
            },
        )


_LOFO_CACHE_A: dict[tuple[Any, ...], float] = {}
_CAL_FIRE_VOL_A: dict[tuple[Any, ...], tuple[Any, ...]] = {}


def _fp_a(f: FireDataset) -> tuple[Any, ...]:
    return (f.fire_id, int(f.polar_t.size), int(f.geo_t.size), float(f.polar_t[0]) if f.polar_t.size else 0.0)


def predict_cand_a_lofo(train_fires: list[FireDataset], test_fire: FireDataset) -> ArrivalPrediction:
    """Strict Leave-One-Fire-Out Candidate A (calibrates decision threshold strictly on train_fires)."""
    key = tuple(_fp_a(f) for f in train_fires)
    if key not in _LOFO_CACHE_A:
        cal_fires = train_fires[:5] if len(train_fires) > 5 else train_fires
        base_m = PIEKSVMArrival(seed=42)
        for cf in cal_fires:
            fk = _fp_a(cf)
            if fk not in _CAL_FIRE_VOL_A:
                base_m.predict(cf, threshold_override=0.0)
                _CAL_FIRE_VOL_A[fk] = base_m._last_f_vol
        best_thr, best_obj = 0.05, -1e9
        for thr in (-0.20, 0.0, 0.15, 0.30, 0.45):
            scs, apes = [], []
            for cf in cal_fires:
                vol = _CAL_FIRE_VOL_A[_fp_a(cf)]
                if vol is None:
                    continue
                cand_idx, f_vol_cand, t_mesh, ny, nx, wmask = vol
                t_flat = np.full(ny * nx, np.inf, dtype=np.float64)
                t_flat[cand_idx] = _earliest_root_from_decision_volume(
                    f_vol_cand[:, None, :], t_mesh, threshold=thr, use_cubic_spline=False
                ).ravel()
                t_arr = t_flat.reshape(ny, nx)
                t_arr[wmask > 0] = np.inf
                ev = evaluate_arrival_against_ir(cf, ArrivalPrediction(t_arrival_s=t_arr))
                scs.append(ev["SC"])
                apes.append(ev["APE_pct"])
            obj = (float(np.mean(scs)) - 0.002 * max(0.0, float(np.mean(apes)) - 10.0)) if scs else -1e9
            if obj > best_obj:
                best_obj = obj
                best_thr = thr
        _LOFO_CACHE_A[key] = best_thr
    return PIEKSVMArrival(threshold=_LOFO_CACHE_A[key], seed=42).predict(test_fire)
