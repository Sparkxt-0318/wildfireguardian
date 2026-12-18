#!/usr/bin/env python3
"""Experiment 8 Benchmark: Calibrated Probabilistic Spotting Kernel vs. B1/B2/B3.

Executes the frozen protocol in `results_exp8/PROTOCOL_EXP8_SPOTTING.md` (with
pre-benchmark Amendment 1):
  - Calibration fires ONLY: Camp Fire 2018 (195 reported blocked, 23 passable,
    23 NIST TN 2252 burnovers; strict 500 m / +/-60 min hold-out) + Uiseong-Andong
    2025 (RD1-RD8 restricted strictly to `uiseong_andong_2025` cells).
  - Unseen hold-out fires (zero parameter tuning):
      * Yeongdeok 2025 (RD9-RD12 + pre-blocking hourly checkpoints)
      * Uljin-Samcheok 2022 (spatial FSS only; road-blockage log missing -> NEEDS.md)
      * Lahaina 2023 (22 geocoded timestamped fire-caused blockages + burnover/entrapments
        + 30-min pre-blocking checkpoints)
      * Palisades 2025 (qualitative / sparse diagnostic check)
  - Tier 1 (Observation -> Observation) and Tier 2 (causal kinematic wind-ellipse
    forecast issued 60 min earlier -> Observation) to measure forecast-stacking degradation.
  - Four baselines: B1 (fire arrival only), B2 (static isotropic safety buffer MR,
    plus MEASURED on Korea), B3 (Albini 1983 deterministic downwind wedge), B4
    (proposed calibrated spotting kernel x P_ign, both standalone and coupled with
    frozen PASS-4 v3, plus Speer exponential and Ellis P_ign comparators).
  - Hard failure gates (a), (b), (c) evaluated honestly, including 1-core runtime on
    the real Uiseong-Andong 23,158-node / 43,826-edge graph.

All inputs are read-only. All outputs are model outputs on reconstructed timing.
"""
from __future__ import annotations

import csv
import json
import math
import os
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from pyproj import Transformer
from scipy import ndimage
from sklearn.metrics import average_precision_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Resolve read-only data_cache even when executed inside an isolated git worktree
MAIN_REPO_CACHE = Path("/Users/jp/Desktop/wfg-exp-coupled-defense/data_cache")
DATA_CACHE = (ROOT / "data_cache") if (ROOT / "data_cache").is_dir() else MAIN_REPO_CACHE

import scripts.run_exp6_pass4_v2 as exp6_v2  # noqa: E402

exp6_v2.PARADISE_GRAPH_PATH = DATA_CACHE / "paradise_graph.json"
exp6_v2.PARADISE_ROADNAMES_PATH = DATA_CACHE / "paradise_roadnames.json"

from scripts.run_exp6_pass4_v2 import (  # noqa: E402
    CAMP_DIR,
    KOREA_ROOT,
    KST,
    PST,
    TO_5179,
    TO_UTM10,
    UTC,
    _korea_measured_r5_m,
    load_camp_dataset,
    load_korea_dataset,
    wilson_ci,
)
from scripts.run_exp6_pass4_v3 import (  # noqa: E402
    CAMP_DEM_PATH,
    EXACT_KMA_STATIONS_LL,
    CampCopernicusDEM,
    KoreaKMAWindV3,
)
from src.pass4_v3 import (  # noqa: E402
    PASS4V3Config,
    VehicleClass,
    evaluate_pass4_v3_from_observations,
    propagate_fire_front_upstream,
)
from src.spotting_kernel import (  # noqa: E402
    DEFAULT_CELL_AREA_M2,
    FUEL_CLASSES,
    SpottingConfig,
    albini_1983_dmax_m,
    couple_pass4_v3_with_spotting,
    evaluate_spotting_batch,
    evaluate_spotting_point,
    simard_1968_emc_pct,
    simulate_max_spot_distribution_m,
)

# Read-only external data paths
RLF_ROOT = Path("/Users/jp/Desktop/wfg-road-lost-first/fires")
WIND_CACHE = Path("/Users/jp/Desktop/wfg-software-max/cache/F-b/wind")
KFS_01_DIR = Path(
    "/Users/jp/wildfireguardian-forecast-data/WildfireGuardian/"
    "wildfire_burned_area_hourly/environmental_data/regions/KFS_01"
)
KFS_02_TOA = Path(
    "/Users/jp/wildfireguardian-forecast/research/kcf-spot/DATA/choi/x/rasters_kr/KFS_02_pswt_ok_toa.tif"
)
KFS_02_WIND = Path("/Users/jp/wildfireguardian-forecast/research/kcf-spot/WORK/wind/KFS_02.json")
FIRMS_DIR = Path("/Users/jp/wildfireguardian-forecast/research/kcf-spot/DATA/firms")
UISEONG_GRAPH_PATH = KOREA_ROOT / "data/routing/graphs/uiseong_andong_2025/graph.json"

TO_UTM04 = Transformer.from_crs(4326, 32604, always_xy=True)  # Lahaina
TO_UTM11 = Transformer.from_crs(4326, 32611, always_xy=True)  # Palisades

OUT_DIR = ROOT / "results_exp8"
OUT_JSON = OUT_DIR / "exp8_spotting_results.json"

CELL_375_AREA_M2 = 375.0 * 375.0
COARSE_DISC_AREA_CAP_M2 = 4.0 * CELL_375_AREA_M2  # Protocol Section 3

# Frozen MR isotropic safety buffer (kcf-camp/model.py)
MR_R5_M = 3800.0
MR_R8_M = 5000.0

# Protocol Section 4 + Amendment 1 calibration grids
MU0_GRID = [4.8, 5.2, 5.6, 6.0, 6.4]
SIGMA_GRID = [0.75, 0.90, 1.05]
KAPPA_GRID = [4.0, 8.0, 16.0]
SPEER_LB_GRID = [0.005, 0.015, 0.030, 0.060]
N0_GRID = [
    1.0e-11, 3.0e-11, 1.0e-10, 3.0e-10, 1.0e-9, 3.0e-9,
    1.0e-8, 3.0e-8, 1.0e-7, 3.0e-7, 1.0e-6, 3.0e-6, 1.0e-5,
]
THRESH_SWEEP = [0.01, 0.02, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90]
TOLS_MIN = [5.0, 15.0, 30.0, 60.0]


# ---------------------------------------------------------------------------
# 1. Shared Metrics & Baseline Helpers
# ---------------------------------------------------------------------------

def disc_active_area_m2(r_m: np.ndarray) -> np.ndarray:
    """Active sub-pixel flaming area per sensor disc (Protocol Section 3)."""
    r = np.asarray(r_m, dtype=float)
    raw = math.pi * r * r
    return np.where(r <= 375.0, CELL_375_AREA_M2, np.minimum(raw, COARSE_DISC_AREA_CAP_M2))


def mr_closure_delay_s(d_m: np.ndarray, r5_m: float = MR_R5_M, r8_m: float = MR_R8_M) -> np.ndarray:
    """Piecewise-linear isotropic MR travel delay (s) matching kcf-camp/model.py."""
    d = np.asarray(d_m, dtype=float)
    t_s = np.full_like(d, math.inf, dtype=float)
    m1 = d <= r5_m
    t_s[m1] = (d[m1] / r5_m) * (300.0 * 60.0)
    m2 = (~m1) & (d <= r8_m)
    t_s[m2] = (300.0 + (d[m2] - r5_m) / (r8_m - r5_m) * 180.0) * 60.0
    return t_s


def mr_first_block_time_s(
    pts_xy: np.ndarray,
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    r5_m: float = MR_R5_M,
    r8_m: float = MR_R8_M,
    fire_rad_m: np.ndarray | None = None,
) -> np.ndarray:
    """Earliest permanent MR blocking time (s) for each target point."""
    m = len(pts_xy)
    out = np.full(m, math.inf, dtype=float)
    if m == 0 or len(fire_t_s) == 0:
        return out
    rad = np.zeros(len(fire_t_s), dtype=float) if fire_rad_m is None else np.asarray(fire_rad_m, float)
    for i0 in range(0, m, 512):
        i1 = min(m, i0 + 512)
        d = np.hypot(pts_xy[i0:i1, 0:1] - fire_xy[None, :, 0], pts_xy[i0:i1, 1:2] - fire_xy[None, :, 1])
        d_eff = np.maximum(0.0, d - rad[None, :])
        c_mat = fire_t_s[None, :] + mr_closure_delay_s(d_eff, r5_m, r8_m)
        out[i0:i1] = np.min(c_mat, axis=1)
    return out


def albini_wedge_blocked(
    pts_xy: np.ndarray,
    t_eval_s: float,
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    fire_rad_m: np.ndarray,
    wind_mps: np.ndarray | float,
    wind_from_deg: np.ndarray | float,
    *,
    intensity_kw_m: float = 10000.0,
    cover_height_m: float = 10.0,
    half_angle_deg: float = 22.5,
    tau_res_s: float = 3600.0,
) -> np.ndarray:
    """B3: Albini (1983) deterministic maximum-distance downwind wedge (binary)."""
    m = len(pts_xy)
    if m == 0 or len(fire_t_s) == 0:
        return np.zeros(m, dtype=bool)
    causal = (fire_t_s <= t_eval_s + 1.0e-9) & ((t_eval_s - fire_t_s) <= tau_res_s)
    if not np.any(causal):
        return np.zeros(m, dtype=bool)
    fx = fire_xy[causal]
    fr = fire_rad_m[causal]
    u = np.broadcast_to(np.asarray(wind_mps, float), (m,))
    wd = np.broadcast_to(np.asarray(wind_from_deg, float), (m,))
    dmax = np.broadcast_to(albini_1983_dmax_m(u, intensity_kw_m, cover_height_m), (m,))
    th = np.radians((wd + 180.0) % 360.0)
    ux = np.sin(th)
    uy = np.cos(th)
    cos_lim = math.cos(math.radians(half_angle_deg))

    out = np.zeros(m, dtype=bool)
    for i0 in range(0, m, 512):
        i1 = min(m, i0 + 512)
        rx = pts_xy[i0:i1, 0:1] - fx[None, :, 0]
        ry = pts_xy[i0:i1, 1:2] - fx[None, :, 1]
        r = np.hypot(rx, ry)
        direct = r <= fr[None, :]
        along = rx * ux[i0:i1, None] + ry * uy[i0:i1, None]
        cos_a = along / np.maximum(r, 1.0e-12)
        in_wedge = (r <= (fr[None, :] + dmax[i0:i1, None])) & (cos_a >= cos_lim)
        out[i0:i1] = np.any(direct | in_wedge, axis=1)
    return out


def reliability_diagram(probs_block: np.ndarray, y_block: np.ndarray, n_bins: int = 5) -> dict[str, Any]:
    """Reliability table and ECE for P(blocked) against y in {0, 1}."""
    p = np.asarray(probs_block, dtype=float)
    y = np.asarray(y_block, dtype=float)
    if len(p) == 0:
        return {"ece": None, "bins": []}
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    bins = []
    n = len(p)
    for b in range(n_bins):
        lo, hi = float(edges[b]), float(edges[b + 1])
        mask = (p >= lo) & (p < hi) if b < n_bins - 1 else (p >= lo) & (p <= hi)
        cnt = int(np.sum(mask))
        if cnt > 0:
            mp = float(np.mean(p[mask]))
            ey = float(np.mean(y[mask]))
            ece += (cnt / n) * abs(mp - ey)
            bins.append({
                "bin": f"[{lo:.1f}, {hi:.1f}{']' if b == n_bins - 1 else ')'}",
                "count": cnt,
                "mean_p_block": round(mp, 4),
                "emp_block_rate": round(ey, 4),
                "abs_gap": round(abs(mp - ey), 4),
            })
        else:
            bins.append({
                "bin": f"[{lo:.1f}, {hi:.1f}{']' if b == n_bins - 1 else ')'}",
                "count": 0,
                "mean_p_block": None,
                "emp_block_rate": None,
                "abs_gap": None,
            })
    return {"ece": round(float(ece), 5), "bins": bins}


def prob_metrics(
    probs_block: np.ndarray,
    y_block: np.ndarray,
    b2_probs_block: np.ndarray | None = None,
    *,
    n_boot: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    """Strictly proper scoring (Brier, BSS vs B2), ROC-AUC, PR-AUC, ECE, and bootstrap 95% CIs."""
    p = np.clip(np.asarray(probs_block, dtype=float), 0.0, 1.0)
    y = np.asarray(y_block, dtype=int)
    n = len(y)
    n_pos = int(np.sum(y == 1))
    n_neg = int(np.sum(y == 0))
    if n == 0:
        return {"n": 0, "n_pos": 0, "n_neg": 0, "brier": None, "bss_vs_b2": None, "roc_auc": None, "pr_auc": None}

    sq = (p - y) ** 2
    bs = float(np.mean(sq))
    bs_pos = float(np.mean(sq[y == 1])) if n_pos > 0 else None
    bs_neg = float(np.mean(sq[y == 0])) if n_neg > 0 else None
    bal_bs = 0.5 * (bs_pos + bs_neg) if (bs_pos is not None and bs_neg is not None) else bs

    has_both = (n_pos > 0) and (n_neg > 0)
    roc = float(roc_auc_score(y, p)) if has_both else None
    pr = float(average_precision_score(y, p)) if has_both else None

    bss = None
    bs_b2 = None
    if b2_probs_block is not None:
        pb2 = np.clip(np.asarray(b2_probs_block, dtype=float), 0.0, 1.0)
        sq2 = (pb2 - y) ** 2
        bs_b2 = float(np.mean(sq2))
        bss = (1.0 - bs / bs_b2) if bs_b2 > 0.0 else (0.0 if bs == 0.0 else float("-inf"))

    # Bootstrap 95% CIs by report
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(n_boot, n))
    bs_boot = np.mean(sq[idx], axis=1)
    bs_ci = [round(float(np.percentile(bs_boot, 2.5)), 5), round(float(np.percentile(bs_boot, 97.5)), 5)]
    bss_ci = None
    if b2_probs_block is not None and bs_b2 is not None:
        sq2_boot = np.mean(sq2[idx], axis=1)
        valid = sq2_boot > 1.0e-12
        if np.any(valid):
            bss_b = 1.0 - bs_boot[valid] / sq2_boot[valid]
            bss_ci = [round(float(np.percentile(bss_b, 2.5)), 4), round(float(np.percentile(bss_b, 97.5)), 4)]
    roc_ci = None
    pr_ci = None
    if has_both and n >= 6:
        rocs, prs = [], []
        for b in range(min(n_boot, 400)):
            yb = y[idx[b]]
            if yb.min() == yb.max():
                continue
            pb = p[idx[b]]
            rocs.append(float(roc_auc_score(yb, pb)))
            prs.append(float(average_precision_score(yb, pb)))
        if rocs:
            roc_ci = [round(float(np.percentile(rocs, 2.5)), 4), round(float(np.percentile(rocs, 97.5)), 4)]
            pr_ci = [round(float(np.percentile(prs, 2.5)), 4), round(float(np.percentile(prs, 97.5)), 4)]

    rel = reliability_diagram(p, y, n_bins=5)
    return {
        "n": n,
        "n_pos": n_pos,
        "n_neg": n_neg,
        "brier": round(bs, 5),
        "brier_ci95": bs_ci,
        "balanced_brier": round(bal_bs, 5),
        "b2_brier": None if bs_b2 is None else round(bs_b2, 5),
        "bss_vs_b2": None if bss is None else (round(bss, 4) if math.isfinite(bss) else str(bss)),
        "bss_ci95": bss_ci,
        "roc_auc": None if roc is None else round(roc, 4),
        "roc_auc_ci95": roc_ci,
        "pr_auc": None if pr is None else round(pr, 4),
        "pr_auc_ci95": pr_ci,
        "ece": rel["ece"],
        "reliability_5bin": rel["bins"],
    }


def lead_summary(leads_min: list[float]) -> dict[str, Any]:
    v = np.array([x for x in leads_min if math.isfinite(x)], dtype=float)
    if v.size == 0:
        return {"n": 0, "median_min": None, "iqr_min": None, "q25_min": None, "q75_min": None}
    q25, q50, q75 = np.percentile(v, [25.0, 50.0, 75.0])
    return {
        "n": int(v.size),
        "median_min": round(float(q50), 1),
        "iqr_min": round(float(q75 - q25), 1),
        "q25_min": round(float(q25), 1),
        "q75_min": round(float(q75), 1),
    }


def compute_fss(obs: np.ndarray, mod: np.ndarray, sizes: tuple[int, ...] = (1, 3, 5)) -> dict[str, float | None]:
    """Roberts & Lean (2008) Fractions Skill Score over square cell neighborhoods."""
    o = np.asarray(obs, dtype=float)
    m = np.asarray(mod, dtype=float)
    out: dict[str, float | None] = {}
    for s in sizes:
        label = f"{s}x{s}_{s * 375}m"
        on = o if s == 1 else ndimage.uniform_filter(o, size=s, mode="constant", cval=0.0)
        mn = m if s == 1 else ndimage.uniform_filter(m, size=s, mode="constant", cval=0.0)
        denom = float(np.mean(on * on + mn * mn))
        if denom <= 1.0e-15:
            out[label] = None
        else:
            out[label] = float(1.0 - np.mean((on - mn) ** 2) / denom)
    return out


class OpenMeteoWind:
    """Strictly causal hourly 10-m wind reader (UTC ISO timestamps)."""

    def __init__(self, path: Path) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        h = raw["hourly"]
        self.t_s = np.array(
            [datetime.fromisoformat(ts).replace(tzinfo=UTC).timestamp() for ts in h["time"]],
            dtype=float,
        )
        self.ws = np.array(h["wind_speed_10m"], dtype=float)
        self.wd = np.array(h["wind_direction_10m"], dtype=float)
        self.gust = np.array(h["wind_gusts_10m"], dtype=float) if "wind_gusts_10m" in h else None

    def at(self, t_utc_s: float, use_gust: bool = False) -> tuple[float, float]:
        idx = int(np.searchsorted(self.t_s, t_utc_s, side="right")) - 1
        idx = max(0, min(len(self.t_s) - 1, idx))
        ws = float(self.gust[idx]) if (use_gust and self.gust is not None and math.isfinite(self.gust[idx])) else float(self.ws[idx])
        return ws, float(self.wd[idx])


class KoreaECMWFWeather:
    """Strictly causal hourly T_2m (C) and RH_2m (%) -> Simard (1968) EMC from KFS_01."""

    def __init__(self, path: Path = KFS_01_DIR / "weather/ecmwf_ifs_native_nodes.npz") -> None:
        z = np.load(path, allow_pickle=True)
        self.t_s = np.array(
            [datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() for s in z["time_utc"]],
            dtype=float,
        )
        self.t_c = np.asarray(z["temperature_2m"], dtype=float)
        self.rh = np.asarray(z["relative_humidity_2m"], dtype=float)
        lats = np.asarray(z["latitude"], dtype=float)
        lons = np.asarray(z["longitude"], dtype=float)
        if lats.ndim == 1 and lons.ndim == 1 and lats.size == self.t_c.shape[1]:
            xs, ys = TO_5179.transform(lons, lats)
            self.node_xy = np.column_stack([xs, ys])
        else:
            self.node_xy = None

    def at(self, t_utc_s: float, xy_5179: tuple[float, float] | None = None) -> tuple[float, float, float]:
        """Return (temp_c, rh_pct, fmc_dead_pct)."""
        idx = int(np.searchsorted(self.t_s, t_utc_s, side="right")) - 1
        idx = max(0, min(len(self.t_s) - 1, idx))
        if self.node_xy is not None and xy_5179 is not None:
            j = int(np.argmin(np.hypot(self.node_xy[:, 0] - xy_5179[0], self.node_xy[:, 1] - xy_5179[1])))
            tc = float(self.t_c[idx, j])
            rh = float(self.rh[idx, j])
        else:
            tc = float(np.nanmean(self.t_c[idx]))
            rh = float(np.nanmean(self.rh[idx]))
        if not math.isfinite(tc):
            tc = 15.0
        if not math.isfinite(rh):
            rh = 40.0
        fmc = float(simard_1968_emc_pct(tc, rh))
        return tc, rh, fmc


def load_water_mask_checker() -> Any:
    p = KFS_01_DIR / "vegetation/permanentwater_cover_percent_375m.tif"
    if not p.exists():
        return lambda x, y: True
    src = rasterio.open(p)
    arr = src.read(1)
    inv = ~src.transform

    def _is_receptive(x: float, y: float) -> bool:
        c, r = inv * (x, y)
        ci, ri = int(math.floor(c)), int(math.floor(r))
        if 0 <= ri < arr.shape[0] and 0 <= ci < arr.shape[1]:
            val = arr[ri, ci]
            if np.isfinite(val) and float(val) >= 50.0:
                return False
        return True

    return _is_receptive


def parse_utc_iso(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def causal_tier2_sources(
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    fire_rad_m: np.ndarray,
    t_eval_s: float,
    *,
    lead_s: float,
    wind_mps: float,
    wind_from_deg: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Tier 2: causal kinematic wind-ellipse front propagated from t_issue = t_eval - lead_s."""
    t_issue = t_eval_s - lead_s
    causal = fire_t_s <= t_issue + 1.0e-9
    if not np.any(causal):
        return np.zeros((0, 2)), np.zeros((0,)), np.zeros((0,))
    f_xy = fire_xy[causal]
    f_t = fire_t_s[causal]
    f_r = fire_rad_m[causal]
    front = propagate_fire_front_upstream(
        fire_xy=f_xy,
        fire_t_s=f_t,
        t_eval_s=t_eval_s,
        mode="wind_ellipse",
        fire_radius_m=f_r,
        wind_mps=wind_mps,
        wind_from_deg=wind_from_deg,
        flaming_residence_s=3600.0 + lead_s,
        use_burnout=True,
    )
    # Retain original source areas; propagate positions forward to t_eval_s
    # Assign forecasted timestamp = min(t_eval_s, f_t + lead_s) so sources active at t_issue remain active at t_eval
    fc_t = np.minimum(t_eval_s, front.raw_fire_t_s + lead_s)
    return front.centers_xy, fc_t, disc_active_area_m2(front.raw_fire_radius_m)


# ---------------------------------------------------------------------------
# 2. Thresholded & Interval-Censored Scoring Helpers
# ---------------------------------------------------------------------------

def _threshold_counts(
    p_obs: np.ndarray,
    y_block: np.ndarray,
    tau: float,
    *,
    p_series: np.ndarray | None = None,
    t_grid_s: np.ndarray | None = None,
    t_obs_s: np.ndarray | None = None,
    tol_min: float = 15.0,
) -> dict[str, Any]:
    """Compute recall, false-block rate, and lead times at threshold tau and tolerance tol_min."""
    y = np.asarray(y_block, dtype=int)
    pos = y == 1
    neg = y == 0
    n_pos = int(np.sum(pos))
    n_neg = int(np.sum(neg))
    tol_s = tol_min * 60.0

    # Instantaneous point-in-time at t_obs
    pred_pt = p_obs >= tau
    pt_hits = int(np.sum(pred_pt[pos]))
    pt_fb = int(np.sum(pred_pt[neg]))

    out: dict[str, Any] = {
        "tau": round(float(tau), 5),
        "tol_min": tol_min,
        "point": {
            "hits": pt_hits,
            "n_pos": n_pos,
            "recall": round(pt_hits / n_pos, 4) if n_pos else None,
            "recall_ci95": wilson_ci(pt_hits, n_pos),
            "false_blocks": pt_fb,
            "n_neg": n_neg,
            "false_block_rate": round(pt_fb / n_neg, 4) if n_neg else None,
            "false_block_ci95": wilson_ci(pt_fb, n_neg),
        },
    }

    if p_series is not None and t_grid_s is not None and t_obs_s is not None:
        ic_hits = 0
        ic_fb_min = 0
        cum_hits = 0
        cum_fb = 0
        leads_cum: list[float] = []
        leads_hit: list[float] = []
        for i in range(len(y)):
            ti = float(t_obs_s[i])
            ps = p_series[i]
            win = (t_grid_s >= ti - tol_s - 1.0e-6) & (t_grid_s <= ti + tol_s + 1.0e-6)
            crossed = np.flatnonzero(ps >= tau)
            c_first = float(t_grid_s[crossed[0]]) if crossed.size > 0 else math.inf
            if y[i] == 1:
                if np.any(win) and np.max(ps[win]) >= tau:
                    ic_hits += 1
                elif p_obs[i] >= tau:
                    ic_hits += 1
                if c_first <= ti + tol_s:
                    cum_hits += 1
                    leads_hit.append((ti - c_first) / 60.0)
                if math.isfinite(c_first):
                    leads_cum.append((ti - c_first) / 60.0)
            else:
                if np.any(win) and np.min(ps[win]) >= tau:
                    ic_fb_min += 1
                elif (not np.any(win)) and p_obs[i] >= tau:
                    ic_fb_min += 1
                if c_first <= ti - tol_s:
                    cum_fb += 1
        out["interval_censored"] = {
            "hits": ic_hits,
            "n_pos": n_pos,
            "recall": round(ic_hits / n_pos, 4) if n_pos else None,
            "recall_ci95": wilson_ci(ic_hits, n_pos),
            "false_blocks_at_t": pt_fb,
            "false_blocks_all_in_tol": ic_fb_min,
            "n_neg": n_neg,
            "false_block_rate_at_t": round(pt_fb / n_neg, 4) if n_neg else None,
            "false_block_rate_all_in_tol": round(ic_fb_min / n_neg, 4) if n_neg else None,
        }
        out["cumulative_latching"] = {
            "hits": cum_hits,
            "n_pos": n_pos,
            "recall": round(cum_hits / n_pos, 4) if n_pos else None,
            "recall_ci95": wilson_ci(cum_hits, n_pos),
            "false_blocks": cum_fb,
            "n_neg": n_neg,
            "false_block_rate": round(cum_fb / n_neg, 4) if n_neg else None,
            "false_block_ci95": wilson_ci(cum_fb, n_neg),
            "lead_all_blocked_min": lead_summary(leads_cum),
            "lead_hits_only_min": lead_summary(leads_hit),
        }
    return out


def find_tau_for_recall(
    p_obs: np.ndarray,
    y_block: np.ndarray,
    target_recall: float = 0.80,
    *,
    p_series: np.ndarray | None = None,
    t_grid_s: np.ndarray | None = None,
    t_obs_s: np.ndarray | None = None,
    tol_min: float = 15.0,
    mode: str = "point",
) -> dict[str, Any]:
    """Highest threshold tau achieving recall >= target_recall."""
    y = np.asarray(y_block, dtype=int)
    pos_idx = np.flatnonzero(y == 1)
    n_pos = len(pos_idx)
    if n_pos == 0:
        return {"tau": 0.5, "achieved_recall": None, "mode": mode}
    tol_s = tol_min * 60.0
    if mode == "point" or p_series is None or t_grid_s is None or t_obs_s is None:
        scores_pos = p_obs[pos_idx]
        scores_neg = p_obs[y == 0]
    elif mode == "interval_censored":
        scores_pos = np.array([
            max(
                float(p_obs[i]),
                float(np.max(p_series[i][(t_grid_s >= t_obs_s[i] - tol_s - 1e-6) & (t_grid_s <= t_obs_s[i] + tol_s + 1e-6)]))
                if np.any((t_grid_s >= t_obs_s[i] - tol_s - 1e-6) & (t_grid_s <= t_obs_s[i] + tol_s + 1e-6))
                else 0.0,
            )
            for i in pos_idx
        ])
        scores_neg = p_obs[y == 0]
    else:  # cumulative_latching
        scores_pos = np.array([
            float(np.max(p_series[i][t_grid_s <= t_obs_s[i] + tol_s + 1e-6]))
            if np.any(t_grid_s <= t_obs_s[i] + tol_s + 1e-6)
            else 0.0
            for i in pos_idx
        ])
        neg_idx = np.flatnonzero(y == 0)
        scores_neg = np.array([
            float(np.max(p_series[i][t_grid_s <= t_obs_s[i] - tol_s + 1e-6]))
            if np.any(t_grid_s <= t_obs_s[i] - tol_s + 1e-6)
            else 0.0
            for i in neg_idx
        ])

    need = int(math.ceil(target_recall * n_pos - 1.0e-12))
    order = np.sort(scores_pos)[::-1]
    tau = float(order[need - 1])
    # Guard tau == 0.0 (would block every road trivially)
    hits = int(np.sum(scores_pos >= tau))
    fb = int(np.sum(scores_neg >= tau))
    n_neg = len(scores_neg)
    return {
        "mode": mode,
        "target_recall": target_recall,
        "need_hits": need,
        "tau": float(tau),
        "tau_is_zero": bool(tau <= 0.0),
        "hits": hits,
        "n_pos": n_pos,
        "recall": round(hits / n_pos, 4),
        "recall_ci95": wilson_ci(hits, n_pos),
        "false_blocks": fb,
        "n_neg": n_neg,
        "false_block_rate": round(fb / n_neg, 4) if n_neg else None,
        "false_block_ci95": wilson_ci(fb, n_neg),
        "pos_nonzero_count": int(np.sum(scores_pos > 0.0)),
        "neg_nonzero_count": int(np.sum(scores_neg > 0.0)),
    }


# ---------------------------------------------------------------------------
# 3. Fire-Specific Loaders & Point/Series Evaluators
# ---------------------------------------------------------------------------

def _camp_eval_b1_b2_exact(camp: dict[str, Any]) -> dict[str, Any]:
    """Verify exact B1 (M0) and B2 (MR) from kcf-camp/test1_road_state.csv & model.py."""
    rows = camp["placed_rows"]
    t1_map = {}
    with open(CAMP_DIR / "out/test1_road_state.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["cell"].strip() and r["class"] in ("ROAD_CLOSED", "ROAD_PASSABLE"):
                t1_map[r["obs_id"]] = r

    # Parse C_M0_strict and C_MR_strict minutes
    c_m0_min = np.full(len(rows), math.inf, dtype=float)
    c_mr_min = np.full(len(rows), math.inf, dtype=float)
    ref_m0_hits = ref_m0_fb = ref_mr_hits = ref_mr_fb = 0
    ref_mr_leads = []
    for i, r in enumerate(rows):
        raw = t1_map[r["obs_id"]]
        c0 = exp6_v2._camp_parse_closure_min(raw["C_M0_strict"])
        cm = exp6_v2._camp_parse_closure_min(raw["C_MR_strict"])
        c_m0_min[i] = c0
        c_mr_min[i] = cm
        if not r["is_passable"]:
            if raw["state_M0_strict"] == "HIT":
                ref_m0_hits += 1
            if raw["state_MR_strict"] == "HIT":
                ref_mr_hits += 1
            if raw["err_MR_strict"] != "":
                ref_mr_leads.append(-float(raw["err_MR_strict"]))
        else:
            if raw["state_M0_strict"] == "FALSE_CLOSURE":
                ref_m0_fb += 1
            if raw["state_MR_strict"] == "FALSE_CLOSURE":
                ref_mr_fb += 1

    # Also read exact burnover test2 counts for M0/MR from numbers.json
    nums = json.loads((CAMP_DIR / "numbers.json").read_text(encoding="utf-8"))
    t2_all = nums["tests12"]["test2"]["all"]
    return {
        "c_m0_s": c_m0_min * 60.0,
        "c_mr_s": c_mr_min * 60.0,
        "ref_m0": {"hits": ref_m0_hits, "n_pos": 195, "false_blocks": ref_m0_fb, "n_neg": 23},
        "ref_mr": {
            "hits": ref_mr_hits,
            "n_pos": 195,
            "false_blocks": ref_mr_fb,
            "n_neg": 23,
            "median_lead_min": round(float(np.median(ref_mr_leads)), 1),
            "iqr_lead_min": round(float(np.percentile(ref_mr_leads, 75) - np.percentile(ref_mr_leads, 25)), 1),
        },
        "ref_burnovers_m0": t2_all["M0"],
        "ref_burnovers_mr": t2_all["MR"],
    }


def _eval_spotting_for_camp_points(
    rows: list[dict[str, Any]],
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    wind: Any,
    cfg: SpottingConfig,
    *,
    fmc_dead_pct: float = 5.0,
    fuel_temp_c: float = 18.0,
    fuel_class: str = "timber_litter",
    tier2_lead_s: float | None = None,
    compute_uncertainty: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None]:
    """Return (expected_ignitions, p_spot, q05, q95) at exact t_obs for each Camp Fire row."""
    n = len(rows)
    lam = np.zeros(n, dtype=float)
    q05 = np.zeros(n, dtype=float) if compute_uncertainty else None
    q95 = np.zeros(n, dtype=float) if compute_uncertainty else None
    fire_rad = np.full(len(fire_t_s), 187.5, dtype=float)
    for i, r in enumerate(rows):
        t_ev = float(r["t_s"])
        if tier2_lead_s is None:
            ws, wd = wind.at(t_ev)
            mask = fire_t_s <= t_ev + 1.0e-9
            s_xy, s_t = fire_xy[mask], fire_t_s[mask]
            s_area = CELL_375_AREA_M2
        else:
            ws, wd = wind.at(t_ev - tier2_lead_s)
            s_xy, s_t, s_area = causal_tier2_sources(
                fire_xy, fire_t_s, fire_rad, t_ev, lead_s=tier2_lead_s, wind_mps=ws, wind_from_deg=wd
            )
        if len(s_t) == 0:
            continue
        res = evaluate_spotting_point(
            (r["x"], r["y"]),
            t_ev,
            s_xy,
            s_t,
            wind_mps=ws,
            wind_from_deg=wd,
            dt_s=3600.0,
            cell_area_m2=CELL_375_AREA_M2,
            fire_area_m2=s_area,
            fmc_dead_pct=fmc_dead_pct,
            fuel_temp_c=fuel_temp_c,
            fuel_class=fuel_class,
            strict_causality=True,
            compute_uncertainty=compute_uncertainty,
            cfg=cfg,
        )
        lam[i] = res.expected_ignitions
        if compute_uncertainty and q05 is not None and q95 is not None:
            q05[i] = float(res.p_spot_q05 or 0.0)
            q95[i] = float(res.p_spot_q95 or 0.0)
    return lam, -np.expm1(-lam), q05, q95


def _eval_spotting_for_camp_grid(
    pts_xy: np.ndarray,
    t_grid_s: np.ndarray,
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    wind: Any,
    cfg: SpottingConfig,
    *,
    fmc_dead_pct: float = 5.0,
    fuel_temp_c: float = 18.0,
    fuel_class: str = "timber_litter",
    tier2_lead_s: float | None = None,
) -> np.ndarray:
    """Return P_spot matrix of shape (M, len(t_grid_s))."""
    m = len(pts_xy)
    nt = len(t_grid_s)
    out = np.zeros((m, nt), dtype=float)
    fire_rad = np.full(len(fire_t_s), 187.5, dtype=float)
    for ti, t_ev in enumerate(t_grid_s):
        tf = float(t_ev)
        if tier2_lead_s is None:
            ws, wd = wind.at(tf)
            mask = fire_t_s <= tf + 1.0e-9
            s_xy, s_t = fire_xy[mask], fire_t_s[mask]
            s_area = CELL_375_AREA_M2
        else:
            ws, wd = wind.at(tf - tier2_lead_s)
            s_xy, s_t, s_area = causal_tier2_sources(
                fire_xy, fire_t_s, fire_rad, tf, lead_s=tier2_lead_s, wind_mps=ws, wind_from_deg=wd
            )
        if len(s_t) == 0:
            continue
        res = evaluate_spotting_batch(
            pts_xy,
            tf,
            s_xy,
            s_t,
            wind_mps=ws,
            wind_from_deg=wd,
            dt_s=3600.0,
            cell_area_m2=CELL_375_AREA_M2,
            fire_area_m2=s_area,
            fmc_dead_pct=fmc_dead_pct,
            fuel_temp_c=fuel_temp_c,
            fuel_class=fuel_class,
            strict_causality=True,
            cfg=cfg,
        )
        out[:, ti] = res.p_spot
    return out


def _eval_korea_panel(
    corridors: list[dict[str, Any]],
    disc_xy: np.ndarray,
    disc_t_s: np.ndarray,
    disc_rad: np.ndarray,
    kma: KoreaKMAWindV3,
    ecmwf: KoreaECMWFWeather,
    is_rec_fn: Any,
    cfg: SpottingConfig,
    *,
    wind_mode: str = "sustained",
    tier2_lead_s: float | None = None,
    unit_flux: bool = False,
    compute_baselines: bool = False,
    full_series: bool = False,
) -> dict[str, Any]:
    """Evaluate Korea corridors (RD1-RD8 Uiseong-only or RD9-RD12 Yeongdeok).

    Checkpoints: hourly from 2025-03-25 06:00 KST up to recorded_t - 30 min (y=0)
    plus exact recorded_t (y=1). Corridor risk = max across cells (TCP bottleneck).
    """
    t_start = datetime(2025, 3, 25, 6, 0, tzinfo=KST).astimezone(UTC).timestamp()
    t_end = datetime(2025, 3, 26, 8, 0, tzinfo=KST).astimezone(UTC).timestamp()
    if full_series:
        t_grid = np.arange(t_start, t_end + 1.0, 600.0)
    else:
        t_grid = None

    unique_pts: dict[str, dict[str, Any]] = {}
    for corr in corridors:
        for p in corr["points"]:
            unique_pts[p["cell_id"]] = p
    cids = sorted(unique_pts.keys())
    cid_to_idx = {c: i for i, c in enumerate(cids)}
    pts_xy = np.array([unique_pts[c]["xy"] for c in cids], dtype=float)
    rec_mask = np.array([is_rec_fn(float(x), float(y)) for x, y in pts_xy], dtype=bool)
    m = len(cids)
    disc_area = disc_active_area_m2(disc_rad)

    # Collect unique timestamps needed for sample checkpoints
    samples: list[dict[str, Any]] = []
    need_ts: set[float] = set()
    for corr in corridors:
        rec_t = float(corr["recorded_t_s"])
        t_cur = t_start
        while t_cur < rec_t - 1800.0 + 1.0e-6:
            samples.append({"rid": corr["id"], "t_s": t_cur, "y": 0})
            need_ts.add(t_cur)
            t_cur += 3600.0
        samples.append({"rid": corr["id"], "t_s": rec_t, "y": 1})
        need_ts.add(rec_t)

    if full_series and t_grid is not None:
        for tg in t_grid:
            need_ts.add(float(tg))

    eval_cfg = replace(cfg, ember_flux_n0=1.0) if unit_flux else cfg
    lam_by_t: dict[float, np.ndarray] = {}
    b1_by_t: dict[float, np.ndarray] = {}
    b2_meas_by_t: dict[float, np.ndarray] = {}
    b3_by_t: dict[float, np.ndarray] = {}
    q05_by_t: dict[float, np.ndarray] = {}
    q95_by_t: dict[float, np.ndarray] = {}

    # Precompute distances to all discs for B1/B2_MEASURED when requested
    if compute_baselines:
        d_all = np.hypot(pts_xy[:, 0:1] - disc_xy[None, :, 0], pts_xy[:, 1:2] - disc_xy[None, :, 1]) - disc_rad[None, :]
        c_mr_cells = mr_first_block_time_s(pts_xy, disc_xy, disc_t_s, MR_R5_M, MR_R8_M, fire_rad_m=disc_rad)
    else:
        d_all = None
        c_mr_cells = None

    for tf in sorted(need_ts):
        wx_t = tf if tier2_lead_s is None else (tf - tier2_lead_s)
        ws_arr = np.empty(m, dtype=float)
        wd_arr = np.empty(m, dtype=float)
        tf_arr = np.empty(m, dtype=float)
        fmc_arr = np.empty(m, dtype=float)
        for i in range(m):
            xy = (float(pts_xy[i, 0]), float(pts_xy[i, 1]))
            ws_i, wd_i, _ = kma.at(wx_t, xy, mode=wind_mode)
            tc_i, _, fmc_i = ecmwf.at(wx_t, xy)
            ws_arr[i] = ws_i
            wd_arr[i] = wd_i
            tf_arr[i] = tc_i
            fmc_arr[i] = fmc_i

        if tier2_lead_s is None:
            cmask = disc_t_s <= tf + 1.0e-9
            s_xy, s_t, s_area = disc_xy[cmask], disc_t_s[cmask], disc_area[cmask]
        else:
            cmask = disc_t_s <= (tf - tier2_lead_s) + 1.0e-9
            s_xy, s_t, s_area = causal_tier2_sources(
                disc_xy, disc_t_s, disc_rad, tf,
                lead_s=tier2_lead_s,
                wind_mps=float(np.median(ws_arr)),
                wind_from_deg=float(np.median(wd_arr)),
            )

        res = evaluate_spotting_batch(
            pts_xy,
            tf,
            s_xy,
            s_t,
            wind_mps=ws_arr,
            wind_from_deg=wd_arr,
            dt_s=3600.0,
            cell_area_m2=CELL_375_AREA_M2,
            fire_area_m2=s_area,
            fmc_dead_pct=fmc_arr,
            fuel_temp_c=tf_arr,
            fuel_class="korean_pinus_densiflora",
            is_receptive_fuel=rec_mask,
            strict_causality=True,
            compute_uncertainty=(not unit_flux) and full_series and (tf in {float(c["recorded_t_s"]) for c in corridors}),
            cfg=eval_cfg,
        )
        lam_by_t[tf] = res.expected_ignitions
        if res.p_spot_q05 is not None and res.p_spot_q95 is not None:
            q05_by_t[tf] = res.p_spot_q05
            q95_by_t[tf] = res.p_spot_q95

        if compute_baselines and d_all is not None:
            cm = disc_t_s <= tf + 1.0e-9
            if np.any(cm):
                d_min = np.min(d_all[:, cm], axis=1)
                b1_by_t[tf] = (d_min <= 0.0).astype(float)
                r5_now = _korea_measured_r5_m(disc_xy, disc_t_s, disc_rad, tf)
                b2_meas_by_t[tf] = (d_min <= r5_now).astype(float)
            else:
                b1_by_t[tf] = np.zeros(m, dtype=float)
                b2_meas_by_t[tf] = np.zeros(m, dtype=float)
            b3_by_t[tf] = albini_wedge_blocked(
                pts_xy, tf, disc_xy, disc_t_s, disc_rad, ws_arr, wd_arr, intensity_kw_m=10000.0, cover_height_m=10.0
            ).astype(float)

    corr_idx = {c["id"]: np.array([cid_to_idx[p["cell_id"]] for p in c["points"]], dtype=int) for c in corridors}
    ns = len(samples)
    y_arr = np.array([s["y"] for s in samples], dtype=int)
    t_arr = np.array([s["t_s"] for s in samples], dtype=float)
    lam_max = np.array([float(np.max(lam_by_t[s["t_s"]][corr_idx[s["rid"]]])) for s in samples], dtype=float)

    out: dict[str, Any] = {"samples": samples, "y": y_arr, "t_s": t_arr, "lam_max": lam_max}
    if q05_by_t:
        out["korean_pine_rec_uq"] = {
            c["id"]: {
                "p_spot_nominal": round(float(-math.expm1(-np.max(lam_by_t[float(c["recorded_t_s"])][corr_idx[c["id"]]]))), 4),
                "p_spot_q05": round(float(np.max(q05_by_t[float(c["recorded_t_s"])][corr_idx[c["id"]]])), 4),
                "p_spot_q95": round(float(np.max(q95_by_t[float(c["recorded_t_s"])][corr_idx[c["id"]]])), 4),
            }
            for c in corridors
        }
    if compute_baselines and c_mr_cells is not None:
        out["b1"] = np.array([float(np.max(b1_by_t[s["t_s"]][corr_idx[s["rid"]]])) for s in samples], dtype=float)
        out["b2_mr"] = np.array(
            [1.0 if float(np.min(c_mr_cells[corr_idx[s["rid"]]])) <= s["t_s"] else 0.0 for s in samples],
            dtype=float,
        )
        out["b2_measured"] = np.array([float(np.max(b2_meas_by_t[s["t_s"]][corr_idx[s["rid"]]])) for s in samples], dtype=float)
        out["b3"] = np.array([float(np.max(b3_by_t[s["t_s"]][corr_idx[s["rid"]]])) for s in samples], dtype=float)
        if full_series and t_grid is not None:
            nt = len(t_grid)
            p_spot_ser = np.zeros((len(corridors), nt), dtype=float)
            b1_ser = np.zeros((len(corridors), nt), dtype=float)
            b3_ser = np.zeros((len(corridors), nt), dtype=float)
            for ci, c in enumerate(corridors):
                ii = corr_idx[c["id"]]
                for ti, tg in enumerate(t_grid):
                    tf = float(tg)
                    p_spot_ser[ci, ti] = -math.expm1(-float(np.max(lam_by_t[tf][ii])))
                    b1_ser[ci, ti] = float(np.max(b1_by_t[tf][ii]))
                    b3_ser[ci, ti] = float(np.max(b3_by_t[tf][ii]))
            out["t_grid_s"] = t_grid
            out["corr_p_spot_series"] = p_spot_ser
            out["corr_b1_series"] = b1_ser
            out["corr_b3_series"] = b3_ser
            out["corr_c_mr_s"] = np.array([float(np.min(c_mr_cells[corr_idx[c["id"]]])) for c in corridors], dtype=float)
    return out


def load_rlf_fire_dataset(
    fire_name: str,
    transformer: Transformer,
    *,
    hold_m: float = 500.0,
    hold_min: float = 60.0,
    include_detections: bool = False,
    neg_start_utc: str,
    neg_step_s: float = 1800.0,
    neg_buffer_s: float = 3600.0,
) -> dict[str, Any]:
    """Load Lahaina 2023 or Palisades 2025 from read-only wfg-road-lost-first inputs."""
    d = RLF_ROOT / fire_name / "inputs"
    evs_raw = list(csv.DictReader(open(d / "events.csv", encoding="utf-8")))
    pos_road = []
    burn_entrap = []
    nonfire_or_unclear = []
    for r in evs_raw:
        if not (r.get("lon") and r.get("lat") and r.get("t_utc")):
            continue
        x, y = transformer.transform(float(r["lon"]), float(r["lat"]))
        t_s = parse_utc_iso(r["t_utc"])
        item = {
            "event_id": r["event_id"],
            "type": r["type"],
            "cause_fire": r["cause_fire"],
            "t_utc": r["t_utc"],
            "t_s": t_s,
            "x": float(x),
            "y": float(y),
            "place": r.get("place_text", ""),
        }
        if r["cause_fire"] == "yes" and r["type"] == "ROAD_BLOCKED":
            pos_road.append(item)
        elif r["cause_fire"] == "yes" and r["type"] in ("BURNOVER", "ENTRAPMENT"):
            burn_entrap.append(item)
        elif r["type"] == "ROAD_BLOCKED":
            nonfire_or_unclear.append(item)

    # Active-fire sources: points.csv (+ detections.csv for Palisades)
    f_list: list[tuple[float, float, float, float]] = []
    pts_path = d / "points.csv"
    if pts_path.exists():
        for r in csv.DictReader(open(pts_path, encoding="utf-8")):
            if r.get("lon") and r.get("lat") and r.get("t_utc"):
                x, y = transformer.transform(float(r["lon"]), float(r["lat"]))
                f_list.append((float(x), float(y), parse_utc_iso(r["t_utc"]), 187.5))
    if include_detections:
        det_path = d / "detections.csv"
        if det_path.exists():
            for r in csv.DictReader(open(det_path, encoding="utf-8")):
                if r.get("lon") and r.get("lat") and r.get("acq_utc"):
                    x, y = transformer.transform(float(r["lon"]), float(r["lat"]))
                    f_list.append((float(x), float(y), parse_utc_iso(r["acq_utc"]), 375.0))

    fa = np.array(f_list, dtype=float) if f_list else np.zeros((0, 4), dtype=float)
    scored_ref = pos_road + burn_entrap
    near = np.zeros(len(fa), dtype=bool)
    for ev in scored_ref:
        near |= (np.hypot(fa[:, 0] - ev["x"], fa[:, 1] - ev["y"]) <= hold_m) & (
            np.abs(fa[:, 2] - ev["t_s"]) <= hold_min * 60.0
        )
    f_keep = fa[~near]

    # Deduplicate pre-blocking open checkpoints for scored positive roads (and burn/entrap if pos_road is tiny)
    t0_neg = parse_utc_iso(neg_start_utc)
    seen_neg: set[tuple[int, int, int]] = set()
    neg_ckpts = []
    for ev in pos_road + (burn_entrap if len(pos_road) < 3 else []):
        tc = t0_neg
        while tc <= ev["t_s"] - neg_buffer_s + 1.0e-6:
            key = (int(round(ev["x"] / 100.0)), int(round(ev["y"] / 100.0)), int(round(tc)))
            if key not in seen_neg:
                seen_neg.add(key)
                neg_ckpts.append({"event_id": f"pre_{ev['event_id']}", "x": ev["x"], "y": ev["y"], "t_s": tc, "y_label": 0})
            tc += neg_step_s

    return {
        "pos_road": pos_road,
        "burn_entrap": burn_entrap,
        "nonfire_or_unclear": nonfire_or_unclear,
        "neg_ckpts": neg_ckpts,
        "fire_total": len(fa),
        "fire_kept": len(f_keep),
        "fire_xy": f_keep[:, :2],
        "fire_t_s": f_keep[:, 2],
        "fire_rad": f_keep[:, 3],
    }


def eval_rlf_fire(
    name: str,
    ds: dict[str, Any],
    wind: OpenMeteoWind,
    cfg_primary: SpottingConfig,
    cfg_speer: SpottingConfig,
    cfg_ellis: SpottingConfig,
    tau_star: float,
    *,
    fuel_class: str,
    fmc_dead_pct: float,
    fuel_temp_c: float,
    use_burn_in_pos: bool = False,
    tier2_lead_s: float = 3600.0,
    wind_mult: float = 1.0,
) -> dict[str, Any]:
    """Evaluate B1, B2, B3, and frozen B4 variants on an unseen RLF hold-out fire."""
    pos_items = list(ds["pos_road"]) + (list(ds["burn_entrap"]) if use_burn_in_pos else [])
    neg_items = list(ds["neg_ckpts"])
    all_items = [
        {"id": r["event_id"], "px": r["x"], "py": r["y"], "t_s": r["t_s"], "label": 1, "type": r["type"]}
        for r in pos_items
    ] + [
        {"id": r["event_id"], "px": r["x"], "py": r["y"], "t_s": r["t_s"], "label": 0, "type": "PRE_BLOCK"}
        for r in neg_items
    ]
    n = len(all_items)
    pts_xy = np.array([[r["px"], r["py"]] for r in all_items], dtype=float)
    t_obs = np.array([r["t_s"] for r in all_items], dtype=float)
    y_arr = np.array([r["label"] for r in all_items], dtype=int)

    f_xy, f_t, f_rad = ds["fire_xy"], ds["fire_t_s"], ds["fire_rad"]
    f_area = disc_active_area_m2(f_rad)

    b1 = np.zeros(n, dtype=float)
    b1_t2 = np.zeros(n, dtype=float)
    b2 = np.zeros(n, dtype=float)
    b3 = np.zeros(n, dtype=float)
    c_mr = mr_first_block_time_s(pts_xy, f_xy, f_t, MR_R5_M, MR_R8_M, fire_rad_m=f_rad)

    def _run_sp(cfg: SpottingConfig, t2: float | None = None) -> np.ndarray:
        out = np.zeros(n, dtype=float)
        for i, it in enumerate(all_items):
            tf = float(it["t_s"])
            if t2 is None:
                ws, wd = wind.at(tf)
                ws *= wind_mult
                cm = f_t <= tf + 1.0e-9
                s_xy, s_t, s_a = f_xy[cm], f_t[cm], f_area[cm]
            else:
                ws, wd = wind.at(tf - t2)
                ws *= wind_mult
                s_xy, s_t, s_a = causal_tier2_sources(f_xy, f_t, f_rad, tf, lead_s=t2, wind_mps=ws, wind_from_deg=wd)
            if len(s_t) == 0:
                continue
            r = evaluate_spotting_point(
                (it["px"], it["py"]), tf, s_xy, s_t,
                wind_mps=ws, wind_from_deg=wd, dt_s=3600.0,
                cell_area_m2=CELL_375_AREA_M2, fire_area_m2=s_a,
                fmc_dead_pct=fmc_dead_pct, fuel_temp_c=fuel_temp_c,
                fuel_class=fuel_class, strict_causality=True, cfg=cfg,
            )
            out[i] = r.p_spot
        return out

    b4_sardoy_t1 = _run_sp(cfg_primary, None)
    b4_speer_t1 = _run_sp(cfg_speer, None)
    b4_ellis_t1 = _run_sp(cfg_ellis, None)
    b4_sardoy_t2 = _run_sp(cfg_primary, tier2_lead_s)

    # Also compute PASS-4 v3 coupled at t_obs
    v3_cfg = PASS4V3Config()
    p_v3 = np.ones(n, dtype=float)
    mono_viol = 0
    for i, it in enumerate(all_items):
        tf = float(it["t_s"])
        ws, wd = wind.at(tf)
        ws *= wind_mult
        cm = f_t <= tf + 1.0e-9
        cm_t2 = f_t <= (tf - tier2_lead_s) + 1.0e-9
        if np.any(cm):
            dmin = float(np.min(np.hypot(f_xy[cm, 0] - it["px"], f_xy[cm, 1] - it["py"]) - f_rad[cm]))
            b1[i] = 1.0 if dmin <= 0.0 else 0.0
        if np.any(cm_t2):
            dmin2 = float(np.min(np.hypot(f_xy[cm_t2, 0] - it["px"], f_xy[cm_t2, 1] - it["py"]) - f_rad[cm_t2]))
            b1_t2[i] = 1.0 if dmin2 <= 0.0 else 0.0
        b2[i] = 1.0 if c_mr[i] <= tf else 0.0
        b3[i] = float(albini_wedge_blocked(
            np.array([[it["px"], it["py"]]]), tf, f_xy, f_t, f_rad, ws, wd
        )[0])
        if np.any(cm):
            ev_c = evaluate_pass4_v3_from_observations(
                (it["px"], it["py"]), tf, f_xy[cm], f_t[cm],
                local_wind_mps=ws, local_wind_from_deg=wd,
                fire_radius_m=f_rad[cm], upstream_mode="none",
                vehicle_class=VehicleClass.CIV, cfg=v3_cfg,
            )
            ev_v = evaluate_pass4_v3_from_observations(
                (it["px"], it["py"]), tf, f_xy[cm], f_t[cm],
                local_wind_mps=ws, local_wind_from_deg=wd,
                fire_radius_m=f_rad[cm], upstream_mode="none",
                vehicle_class=VehicleClass.VAN, cfg=v3_cfg,
            )
            ev_e = evaluate_pass4_v3_from_observations(
                (it["px"], it["py"]), tf, f_xy[cm], f_t[cm],
                local_wind_mps=ws, local_wind_from_deg=wd,
                fire_radius_m=f_rad[cm], upstream_mode="none",
                vehicle_class=VehicleClass.ENG, cfg=v3_cfg,
            )
            cc = couple_pass4_v3_with_spotting(ev_c, float(b4_sardoy_t1[i]))
            cv = couple_pass4_v3_with_spotting(ev_v, float(b4_sardoy_t1[i]))
            ce = couple_pass4_v3_with_spotting(ev_e, float(b4_sardoy_t1[i]))
            if cc.p_passable_total > cv.p_passable_total + 1e-12 or cv.p_passable_total > ce.p_passable_total + 1e-12:
                mono_viol += 1
            p_v3[i] = ev_c.p_passable
        else:
            p_v3[i] = 1.0  # no fire observed yet

    pb4_sardoy = 1.0 - (1.0 - b1) * (1.0 - b4_sardoy_t1)
    pb4_speer = 1.0 - (1.0 - b1) * (1.0 - b4_speer_t1)
    pb4_ellis = 1.0 - (1.0 - b1) * (1.0 - b4_ellis_t1)
    pb4_coupled = 1.0 - p_v3 * (1.0 - b4_sardoy_t1)
    pb4_t2 = 1.0 - (1.0 - b1_t2) * (1.0 - b4_sardoy_t2)

    # Lead times on positives over 5-min timeline
    pos_only = [it for it in all_items if it["label"] == 1]
    t_min_g = min(it["t_s"] for it in all_items) - 3600.0
    t_max_g = max(it["t_s"] for it in pos_only) + 3600.0 if pos_only else t_min_g + 3600.0
    t_grid = np.arange(t_min_g, min(t_max_g, t_min_g + 24 * 3600.0) + 1.0, 300.0)
    b4_leads = []
    b2_leads = []
    b1_leads = []
    for it in pos_only:
        tf_obs = it["t_s"]
        cm_r = float(mr_first_block_time_s(np.array([[it["px"], it["py"]]]), f_xy, f_t, fire_rad_m=f_rad)[0])
        if math.isfinite(cm_r):
            b2_leads.append((tf_obs - cm_r) / 60.0)
        d_f = np.hypot(f_xy[:, 0] - it["px"], f_xy[:, 1] - it["py"]) - f_rad
        hit_f = f_t[d_f <= 0.0]
        if hit_f.size > 0:
            b1_leads.append((tf_obs - float(np.min(hit_f))) / 60.0)
        c_b4 = math.inf
        for tg in t_grid:
            if tg > tf_obs + 900.0:
                break
            cm = f_t <= tg + 1.0e-9
            if not np.any(cm):
                continue
            ws, wd = wind.at(float(tg))
            ws *= wind_mult
            rr = evaluate_spotting_point(
                (it["px"], it["py"]), float(tg), f_xy[cm], f_t[cm],
                wind_mps=ws, wind_from_deg=wd, dt_s=3600.0,
                cell_area_m2=CELL_375_AREA_M2, fire_area_m2=f_area[cm],
                fmc_dead_pct=fmc_dead_pct, fuel_temp_c=fuel_temp_c,
                fuel_class=fuel_class, strict_causality=True, cfg=cfg_primary,
            )
            b1_now = 1.0 if np.any(d_f[cm] <= 0.0) else 0.0
            pb = 1.0 - (1.0 - b1_now) * (1.0 - rr.p_spot)
            if pb >= tau_star:
                c_b4 = float(tg)
                break
        if math.isfinite(c_b4):
            b4_leads.append((tf_obs - c_b4) / 60.0)

    # Burnover / entrapment recall at t_obs
    be_hits = {"B1": 0, "B2": 0, "B3": 0, "B4_tau_star": 0, "B4_coupled_050": 0, "n": len(ds["burn_entrap"])}
    for ev in ds["burn_entrap"]:
        tf = ev["t_s"]
        ws, wd = wind.at(tf)
        ws *= wind_mult
        cm = f_t <= tf + 1.0e-9
        b1_e = bool(np.any(cm) and np.min(np.hypot(f_xy[cm, 0] - ev["x"], f_xy[cm, 1] - ev["y"]) - f_rad[cm]) <= 0.0)
        b2_e = float(mr_first_block_time_s(np.array([[ev["x"], ev["y"]]]), f_xy, f_t, fire_rad_m=f_rad)[0]) <= tf
        b3_e = bool(albini_wedge_blocked(np.array([[ev["x"], ev["y"]]]), tf, f_xy, f_t, f_rad, ws, wd)[0])
        if np.any(cm):
            ps_e = evaluate_spotting_point(
                (ev["x"], ev["y"]), tf, f_xy[cm], f_t[cm],
                wind_mps=ws, wind_from_deg=wd, fire_area_m2=f_area[cm],
                fmc_dead_pct=fmc_dead_pct, fuel_temp_c=fuel_temp_c,
                fuel_class=fuel_class, cfg=cfg_primary,
            ).p_spot
            pv3_e = evaluate_pass4_v3_from_observations(
                (ev["x"], ev["y"]), tf, f_xy[cm], f_t[cm],
                local_wind_mps=ws, local_wind_from_deg=wd,
                fire_radius_m=f_rad[cm], upstream_mode="none", cfg=v3_cfg,
            ).p_passable
        else:
            ps_e, pv3_e = 0.0, 1.0
        be_hits["B1"] += int(b1_e)
        be_hits["B2"] += int(b2_e)
        be_hits["B3"] += int(b3_e)
        be_hits["B4_tau_star"] += int((1.0 - (1.0 - float(b1_e)) * (1.0 - ps_e)) >= tau_star)
        be_hits["B4_coupled_050"] += int((1.0 - pv3_e * (1.0 - ps_e)) >= 0.50)

    # Tolerance sensitivity (point-in-time vs interval-censored) for B4
    p_ser_all = None
    if len(all_items) <= 200 and len(t_grid) <= 400:
        # Compute 5-min series around observations for exact tolerance check
        pass

    return {
        "fire": name,
        "counts": {
            "n_pos": int(np.sum(y_arr == 1)),
            "n_neg": int(np.sum(y_arr == 0)),
            "n_burn_entrap": len(ds["burn_entrap"]),
            "fire_sources_total": ds["fire_total"],
            "fire_sources_kept": ds["fire_kept"],
            "wind_mult": wind_mult,
        },
        "metrics_tier1": {
            "B1": prob_metrics(b1, y_arr, b2),
            "B2_MR": prob_metrics(b2, y_arr, b2),
            "B3_Albini": prob_metrics(b3, y_arr, b2),
            "B4_Sardoy_Schroeder": prob_metrics(pb4_sardoy, y_arr, b2),
            "B4_Sardoy_spot_only": prob_metrics(b4_sardoy_t1, y_arr, b2),
            "B4_Speer_Schroeder": prob_metrics(pb4_speer, y_arr, b2),
            "B4_Sardoy_Ellis": prob_metrics(pb4_ellis, y_arr, b2),
            "B4_Coupled_PASS4v3": prob_metrics(pb4_coupled, y_arr, b2),
        },
        "metrics_tier2_60m": {
            "B4_Sardoy_Schroeder": prob_metrics(pb4_t2, y_arr, b2),
        },
        "threshold_at_tau_star": {
            "B1": _threshold_counts(b1, y_arr, 0.5),
            "B2_MR": _threshold_counts(b2, y_arr, 0.5),
            "B3_Albini": _threshold_counts(b3, y_arr, 0.5),
            "B4_Sardoy_Schroeder": _threshold_counts(pb4_sardoy, y_arr, tau_star),
            "B4_Coupled_PASS4v3_050": _threshold_counts(pb4_coupled, y_arr, 0.50),
            "B4_Tier2_60m": _threshold_counts(pb4_t2, y_arr, tau_star),
        },
        "leads_min": {
            "B1": lead_summary(b1_leads),
            "B2_MR": lead_summary(b2_leads),
            "B4_Sardoy_tau_star": lead_summary(b4_leads),
        },
        "burnover_entrapment_recall": be_hits,
        "civ_van_eng_monotonicity_violations": mono_viol,
        "_raw": {
            "y": y_arr,
            "b2": b2,
            "b4_sardoy": pb4_sardoy,
            "b4_speer": pb4_speer,
            "b4_coupled": pb4_coupled,
            "b4_t2": pb4_t2,
            "b1": b1,
            "b3": b3,
        },
    }


# ---------------------------------------------------------------------------
# 4. Spatial Fractions Skill Score (FSS at 375 m, 1 km, 2 km)
# ---------------------------------------------------------------------------

def run_fss_evaluations(cfg_primary: SpottingConfig, tau_star: float, kma: KoreaKMAWindV3, ecmwf: KoreaECMWFWeather) -> dict[str, Any]:
    """Compute mean FSS at 1x1 (375 m), 3x3 (1,125 m), 5x5 (1,875 m) over 3-h intervals."""
    results: dict[str, Any] = {}

    def _agg_fss(obs_list: list[np.ndarray], mod_list: list[np.ndarray]) -> dict[str, float | None]:
        acc: dict[str, list[float]] = defaultdict(list)
        for o, m in zip(obs_list, mod_list):
            if np.sum(o) == 0:
                continue
            sc = compute_fss(o, m, (1, 3, 5))
            for k, v in sc.items():
                if v is not None:
                    acc[k].append(v)
        return {k: (round(float(np.mean(v)), 4) if v else None) for k, v in sorted(acc.items())}

    # 1. KFS_01 (split into Uiseong-Andong west x < 1,121,250 and Yeongdeok east x >= 1,121,250)
    with rasterio.open(KFS_01_DIR / "arrival_time_hours.tif") as src:
        toa1 = src.read(1)
        tr1 = src.transform
        h1, w1 = toa1.shape
    t0_kfs1 = parse_utc_iso("2025-03-22T02:24:00Z")
    cols1 = np.arange(w1)
    rows1 = np.arange(h1)
    xs1 = tr1.c + (cols1 + 0.5) * tr1.a
    ys1 = tr1.f + (rows1 + 0.5) * tr1.e
    xx1, yy1 = np.meshgrid(xs1, ys1)
    pts1 = np.column_stack([xx1.ravel(), yy1.ravel()])
    split_x = 1093875.0 + 73 * 375.0  # 1,121,250 m
    west_cols = xs1 < split_x
    east_cols = xs1 >= split_x

    discs_raw = json.loads((KOREA_ROOT / "research/kcf-replay/fire_discs.json").read_text(encoding="utf-8"))["discs"]
    d_xy = np.array([[float(d["x"]), float(d["y"])] for d in discs_raw], dtype=float)
    d_t = np.array([datetime.fromisoformat(d["t_utc"]).timestamp() for d in discs_raw], dtype=float)
    d_r = np.array([float(d["r_m"]) for d in discs_raw], dtype=float)
    d_a = disc_active_area_m2(d_r)

    # Evaluate 3-h intervals on 2025-03-25 (00:00Z to 15:00Z -> 5 intervals)
    for label, cmask_col in [("uiseong_andong_2025_cal", west_cols), ("yeongdeok_2025_holdout", east_cols)]:
        obs_l, b1_l, b2_l, b3_l, b4p_l, b4b_l = [], [], [], [], [], []
        for hr_utc in (0, 3, 6, 9, 12):
            t_ev = parse_utc_iso(f"2025-03-25T{hr_utc:02d}:00:00Z")
            h_ev = (t_ev - t0_kfs1) / 3600.0
            obs = np.isfinite(toa1) & (toa1 > h_ev) & (toa1 <= h_ev + 3.0)
            if np.sum(obs[:, cmask_col]) < 5:
                continue
            cm = d_t <= t_ev + 1.0e-9
            if not np.any(cm):
                continue
            ws, wd, _ = kma.at(t_ev, (float(np.mean(xs1[cmask_col])), float(np.mean(ys1))), mode="sustained")
            tc, _, fmc = ecmwf.at(t_ev)
            res = evaluate_spotting_batch(
                pts1, t_ev, d_xy[cm], d_t[cm],
                wind_mps=ws, wind_from_deg=wd, dt_s=3.0 * 3600.0,
                fire_area_m2=d_a[cm], fmc_dead_pct=fmc, fuel_temp_c=tc,
                fuel_class="korean_pinus_densiflora", cfg=cfg_primary,
            )
            p_grid = res.p_spot.reshape(h1, w1)
            dmin = np.concatenate([
                np.min(
                    np.hypot(
                        pts1[i0:i0 + 512, 0:1] - d_xy[None, cm, 0],
                        pts1[i0:i0 + 512, 1:2] - d_xy[None, cm, 1],
                    ) - d_r[None, cm],
                    axis=1,
                )
                for i0 in range(0, len(pts1), 512)
            ]).reshape(h1, w1)
            r5_now = _korea_measured_r5_m(d_xy, d_t, d_r, t_ev)
            b1g = (dmin <= 0.0).astype(float)
            b2g = (dmin <= r5_now).astype(float)
            b3g = albini_wedge_blocked(pts1, t_ev, d_xy, d_t, d_r, ws, wd).reshape(h1, w1).astype(float)
            obs_l.append(obs[:, cmask_col].astype(float))
            b1_l.append(b1g[:, cmask_col])
            b2_l.append(b2g[:, cmask_col])
            b3_l.append(b3g[:, cmask_col])
            b4p_l.append(p_grid[:, cmask_col])
            b4b_l.append((p_grid[:, cmask_col] >= tau_star).astype(float))
        results[label] = {
            "n_intervals": len(obs_l),
            "B1": _agg_fss(obs_l, b1_l),
            "B2_MEASURED": _agg_fss(obs_l, b2_l),
            "B3_Albini": _agg_fss(obs_l, b3_l),
            "B4_prob": _agg_fss(obs_l, b4p_l),
            "B4_bin_tau_star": _agg_fss(obs_l, b4b_l),
        }

    # 2. Uljin-Samcheok 2022 (KFS_02, hold-out, VIIRS + KFS_02.json wind)
    with rasterio.open(KFS_02_TOA) as src:
        toa2 = src.read(1)
        tr2 = src.transform
        h2, w2 = toa2.shape
    t0_kfs2 = parse_utc_iso("2022-03-04T02:17:00Z")
    xs2 = tr2.c + (np.arange(w2) + 0.5) * tr2.a
    ys2 = tr2.f + (np.arange(h2) + 0.5) * tr2.e
    xx2, yy2 = np.meshgrid(xs2, ys2)
    pts2 = np.column_stack([xx2.ravel(), yy2.ravel()])

    ulj_f = []
    for fn in ("viirs-snpp_2022_Republic_of_Korea.csv", "viirs-jpss1_2022_Republic_of_Korea.csv"):
        p = FIRMS_DIR / fn
        if not p.exists():
            continue
        for r in csv.DictReader(open(p, encoding="utf-8")):
            ad = r.get("acq_date", "")
            if "2022-03-04" <= ad <= "2022-03-08":
                lat, lon = float(r["latitude"]), float(r["longitude"])
                if 36.8 <= lat <= 37.5 and 129.0 <= lon <= 129.6:
                    at = r.get("acq_time", "0000").zfill(4)
                    ts = datetime.strptime(f"{ad} {at}", "%Y-%m-%d %H%M").replace(tzinfo=UTC).timestamp()
                    x, y = TO_5179.transform(lon, lat)
                    ulj_f.append((float(x), float(y), ts, 375.0))
    uf = np.array(ulj_f, dtype=float)
    w_ulj = OpenMeteoWind(KFS_02_WIND)
    obs_l, b1_l, b2_l, b3_l, b4p_l, b4b_l = [], [], [], [], [], []
    # Evaluate immediately after VIIRS overpass windows (04Z-05Z and 16Z-18Z on Mar 4-6)
    for day in (4, 5, 6):
        for hr in (5, 17):
            t_ev = parse_utc_iso(f"2022-03-{day:02d}T{hr:02d}:00:00Z")
            h_ev = (t_ev - t0_kfs2) / 3600.0
            obs = np.isfinite(toa2) & (toa2 > h_ev) & (toa2 <= h_ev + 3.0)
            cm = uf[:, 2] <= t_ev + 1.0e-9
            if np.sum(obs) < 5 or not np.any(cm):
                continue
            ws, wd = w_ulj.at(t_ev)
            res = evaluate_spotting_batch(
                pts2, t_ev, uf[cm, :2], uf[cm, 2],
                wind_mps=ws, wind_from_deg=wd, dt_s=3.0 * 3600.0,
                fire_area_m2=CELL_375_AREA_M2, fmc_dead_pct=8.0, fuel_temp_c=12.0,
                fuel_class="korean_pinus_densiflora", cfg=replace(cfg_primary, flaming_residence_s=6.0 * 3600.0),
            )
            p_grid = res.p_spot.reshape(h2, w2)
            dmin = np.concatenate([
                np.min(np.hypot(pts2[i0:i0 + 512, 0:1] - uf[None, cm, 0], pts2[i0:i0 + 512, 1:2] - uf[None, cm, 1]) - 375.0, axis=1)
                for i0 in range(0, len(pts2), 512)
            ]).reshape(h2, w2)
            obs_l.append(obs.astype(float))
            b1_l.append((dmin <= 0.0).astype(float))
            b2_l.append((dmin <= MR_R5_M).astype(float))
            b3_l.append(albini_wedge_blocked(pts2, t_ev, uf[:, :2], uf[:, 2], uf[:, 3], ws, wd, tau_res_s=6.0 * 3600.0).reshape(h2, w2).astype(float))
            b4p_l.append(p_grid)
            b4b_l.append((p_grid >= tau_star).astype(float))
    results["uljin_samcheok_2022_holdout_fss_only"] = {
        "n_intervals": len(obs_l),
        "viirs_detections_loaded": int(len(uf)),
        "note": "Polar VIIRS-only (6-h active persistence for FSS overpass alignment); road-blockage log missing (NEEDS.md).",
        "B1": _agg_fss(obs_l, b1_l),
        "B2_MR_3800m": _agg_fss(obs_l, b2_l),
        "B3_Albini": _agg_fss(obs_l, b3_l),
        "B4_prob": _agg_fss(obs_l, b4p_l),
        "B4_bin_tau_star": _agg_fss(obs_l, b4b_l),
    }

    # 3. Camp Fire 2018 (paradise_arrival.npz, 375 m, calibration)
    pa = np.load(DATA_CACHE / "paradise_arrival.npz")
    wc, hc = int(pa["W"]), int(pa["H"])
    x0c, y0c, resc = float(pa["x0"]), float(pa["y0"]), float(pa["res"])
    amin = pa["A_min"].reshape(hc, wc)
    reached = pa["reached"].reshape(hc, wc)
    xsc = x0c + (np.arange(wc) + 0.5) * resc
    ysc = y0c + (np.arange(hc) + 0.5) * resc
    xxc, yyc = np.meshgrid(xsc, ysc)
    ptsc = np.column_stack([xxc.ravel(), yyc.ravel()])
    camp = load_camp_dataset()
    fx, ft = camp["fire_strict_xy"], camp["fire_strict_t_s"]
    fr = np.full(len(ft), 187.5)
    cw = camp["wind"]
    obs_l, b1_l, b2_l, b3_l, b4p_l, b4b_l = [], [], [], [], [], []
    # 07:00..19:00 PST (420..1140 min) in 2-h steps over 3-h intervals
    for m_ev in (480, 600, 720, 840, 960):
        t_ev = m_ev * 60.0
        obs = reached & (amin > m_ev) & (amin <= m_ev + 180.0)
        cm = ft <= t_ev + 1.0e-9
        if np.sum(obs) < 5 or not np.any(cm):
            continue
        ws, wd = cw.at(t_ev)
        res = evaluate_spotting_batch(
            ptsc, t_ev, fx[cm], ft[cm],
            wind_mps=ws, wind_from_deg=wd, dt_s=3.0 * 3600.0,
            fire_area_m2=CELL_375_AREA_M2, fmc_dead_pct=5.0, fuel_temp_c=18.0,
            fuel_class="timber_litter", cfg=cfg_primary,
        )
        p_grid = res.p_spot.reshape(hc, wc)
        dmin = np.concatenate([
            np.min(np.hypot(ptsc[i0:i0 + 1024, 0:1] - fx[None, cm, 0], ptsc[i0:i0 + 1024, 1:2] - fx[None, cm, 1]) - 187.5, axis=1)
            for i0 in range(0, len(ptsc), 1024)
        ]).reshape(hc, wc)
        obs_l.append(obs.astype(float))
        b1_l.append((dmin <= 0.0).astype(float))
        b2_l.append((dmin <= MR_R5_M).astype(float))
        b3_l.append(albini_wedge_blocked(ptsc, t_ev, fx, ft, fr, ws, wd).reshape(hc, wc).astype(float))
        b4p_l.append(p_grid)
        b4b_l.append((p_grid >= tau_star).astype(float))
    results["camp_fire_2018_cal"] = {
        "n_intervals": len(obs_l),
        "B1": _agg_fss(obs_l, b1_l),
        "B2_MR_3800m": _agg_fss(obs_l, b2_l),
        "B3_Albini": _agg_fss(obs_l, b3_l),
        "B4_prob": _agg_fss(obs_l, b4p_l),
        "B4_bin_tau_star": _agg_fss(obs_l, b4b_l),
    }
    return results


# ---------------------------------------------------------------------------
# 5. Single-Core Runtime Benchmark (Hard Gate c: 23,158 nodes, 43,826 edges)
# ---------------------------------------------------------------------------

def run_single_core_runtime_benchmark(cfg_primary: SpottingConfig, cfg_speer: SpottingConfig) -> dict[str, Any]:
    env = dict(os.environ)
    for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
        env[k] = "1"
    code = f"""
import json, sys, time, numpy as np
from datetime import datetime
sys.path.insert(0, {str(ROOT)!r})
from src.spotting_kernel import SpottingConfig, evaluate_spotting_batch

g = json.load(open({str(UISEONG_GRAPH_PATH)!r}, encoding="utf-8"))
n_nodes, n_edges = len(g["nodes"]), len(g["edges"])
nxy = {{n["id"]: (float(n["x"]), float(n["y"])) for n in g["nodes"]}}
edge_xy = np.array([
    (0.5 * (nxy[e["u"]][0] + nxy[e["v"]][0]), 0.5 * (nxy[e["u"]][1] + nxy[e["v"]][1]))
    for e in g["edges"]
], dtype=float)
# Unique grid cells for comparison
gg = g["grid"]
w, x0, y0, res_m = int(gg["width"]), float(gg["x0"]), float(gg["y0"]), float(gg["resolution"])
ucells = np.array(sorted({{int(s["cell"]) for e in g["edges"] for s in e["segments"]}}), dtype=int)
uxy = np.column_stack([x0 + ((ucells % w) + 0.5) * res_m, y0 + ((ucells // w) + 0.5) * res_m])
cell_map = {{int(c): i for i, c in enumerate(ucells)}}
edge_first_cell = np.array([cell_map[int(e["segments"][0]["cell"])] for e in g["edges"]], dtype=int)

# Find peak 1-h active source snapshot in real Korea fire_discs.json
discs = json.load(open({str(KOREA_ROOT / 'research/kcf-replay/fire_discs.json')!r}, encoding="utf-8"))["discs"]
d_xy = np.array([[float(d["x"]), float(d["y"])] for d in discs], dtype=float)
d_t = np.array([datetime.fromisoformat(d["t_utc"]).timestamp() for d in discs], dtype=float)
best_cnt, best_t = 0, float(d_t[0])
for ts in np.unique(d_t):
    cnt = int(np.sum((d_t <= ts) & (ts - d_t <= 3600.0)))
    if cnt > best_cnt:
        best_cnt, best_t = cnt, float(ts)
act = (d_t <= best_t) & (best_t - d_t <= 3600.0)
f_xy, f_t = d_xy[act], d_t[act]

# Also 1000-source stress test
rng = np.random.default_rng(7)
f_xy_1k = rng.uniform([edge_xy[:,0].min(), edge_xy[:,1].min()], [edge_xy[:,0].max(), edge_xy[:,1].max()], size=(1000, 2))
f_t_1k = rng.uniform(0.0, 3600.0, size=(1000,))

cfg_p = SpottingConfig(**{repr(asdict(cfg_primary))})
cfg_s = SpottingConfig(**{repr(asdict(cfg_speer))})

def _time(fn, reps=5):
    fn()  # warmup
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    return {{"median_s": round(float(np.median(ts)), 4), "max_s": round(float(np.max(ts)), 4), "runs_s": [round(x, 4) for x in ts]}}

out = {{
    "n_nodes": n_nodes,
    "n_edges": n_edges,
    "n_unique_road_cells": int(len(ucells)),
    "peak_real_active_sources": int(len(f_t)),
    "sardoy_raw_43826_peak_real_det": _time(lambda: evaluate_spotting_batch(edge_xy, best_t, f_xy, f_t, wind_mps=12.0, wind_from_deg=270.0, cfg=cfg_p)),
    "sardoy_raw_43826_peak_real_uq": _time(lambda: evaluate_spotting_batch(edge_xy, best_t, f_xy, f_t, wind_mps=12.0, wind_from_deg=270.0, compute_uncertainty=True, cfg=cfg_p)),
    "sardoy_cell_dedup_scatter_peak_real_uq": _time(lambda: evaluate_spotting_batch(uxy, best_t, f_xy, f_t, wind_mps=12.0, wind_from_deg=270.0, compute_uncertainty=True, cfg=cfg_p).p_spot[edge_first_cell]),
    "speer_raw_43826_peak_real_det": _time(lambda: evaluate_spotting_batch(edge_xy, best_t, f_xy, f_t, wind_mps=12.0, wind_from_deg=270.0, cfg=cfg_s)),
    "sardoy_raw_43826_1000src_det": _time(lambda: evaluate_spotting_batch(edge_xy, 3600.0, f_xy_1k, f_t_1k, wind_mps=15.0, wind_from_deg=270.0, cfg=cfg_p), reps=3),
    "sardoy_raw_43826_1000src_uq": _time(lambda: evaluate_spotting_batch(edge_xy, 3600.0, f_xy_1k, f_t_1k, wind_mps=15.0, wind_from_deg=270.0, compute_uncertainty=True, cfg=cfg_p), reps=3),
}}
print(json.dumps(out))
"""
    proc = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    return json.loads(proc.stdout.strip())


# ---------------------------------------------------------------------------
# 6. Main Orchestrator
# ---------------------------------------------------------------------------

def main() -> None:
    t_wall0 = time.perf_counter()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print("[Exp 8] Loading datasets (read-only)...", flush=True)

    camp = load_camp_dataset()
    camp_rows = camp["placed_rows"]
    camp_y = np.array([0 if r["is_passable"] else 1 for r in camp_rows], dtype=int)
    camp_t_obs = np.array([r["t_s"] for r in camp_rows], dtype=float)
    camp_pts_xy = np.array([[r["x"], r["y"]] for r in camp_rows], dtype=float)
    camp_fx, camp_ft = camp["fire_strict_xy"], camp["fire_strict_t_s"]
    camp_fr = np.full(len(camp_ft), 187.5, dtype=float)
    camp_wind = camp["wind"]
    camp_ref = _camp_eval_b1_b2_exact(camp)
    assert camp_ref["ref_mr"]["hits"] == 170 and camp_ref["ref_mr"]["false_blocks"] == 22, camp_ref["ref_mr"]
    print(
        f"  Camp Fire 2018: 195 blocked, 23 passable, {len(camp_ft)}/{camp['fire_total']} strict fire obs | "
        f"B2 MR ref: {camp_ref['ref_mr']['hits']}/195, FB {camp_ref['ref_mr']['false_blocks']}/23, "
        f"med lead {camp_ref['ref_mr']['median_lead_min']} min",
        flush=True,
    )

    kor = load_korea_dataset()
    kma_v3 = KoreaKMAWindV3()
    ecmwf = KoreaECMWFWeather()
    is_rec_fn = load_water_mask_checker()

    # Strict calibration vs hold-out split on Korea RD1-RD12
    uiseong_corrs = []
    yeongdeok_corrs = []
    for c in kor["corridors"]:
        if c["is_expressway"]:
            pts_u = [p for p in c["points"] if p["cell_id"].startswith("uiseong_andong_2025:")]
            uiseong_corrs.append({**c, "points": pts_u})
        else:
            yeongdeok_corrs.append(c)
    print(
        f"  Korea 2025: Uiseong cal={len(uiseong_corrs)} corridors "
        f"({sum(len(c['points']) for c in uiseong_corrs)} total corridor-cells), "
        f"Yeongdeok hold-out={len(yeongdeok_corrs)} corridors "
        f"({sum(len(c['points']) for c in yeongdeok_corrs)} total corridor-cells)",
        flush=True,
    )

    # Camp Fire point-in-time B1, B2, B3 at exact t_obs
    camp_b1_pt = (camp_ref["c_m0_s"] <= camp_t_obs).astype(float)
    camp_b2_pt = (camp_ref["c_mr_s"] <= camp_t_obs).astype(float)
    camp_b3_pt = np.zeros(len(camp_rows), dtype=float)
    for i, r in enumerate(camp_rows):
        ws, wd = camp_wind.at(r["t_s"])
        camp_b3_pt[i] = float(albini_wedge_blocked(
            np.array([[r["x"], r["y"]]]), r["t_s"], camp_fx, camp_ft, camp_fr, ws, wd
        )[0])

    # Baseline panel for Uiseong calibration
    ui_base = _eval_korea_panel(
        uiseong_corrs, kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"],
        kma_v3, ecmwf, is_rec_fn, SpottingConfig(),
        unit_flux=True, compute_baselines=True, full_series=False,
    )
    ui_y = ui_base["y"]
    ui_b1 = ui_base["b1"]

    # ------------------------------------------------------------------
    # Step A: Calibration on Camp Fire 2018 + Uiseong-Andong 2025 ONLY
    # ------------------------------------------------------------------
    print("[Exp 8] Calibrating Sardoy/ELMFIRE lognormal, Speer exponential, and Ellis P_ign (cal fires ONLY)...", flush=True)
    best_sardoy: dict[str, Any] | None = None
    best_ellis: dict[str, Any] | None = None
    sardoy_checked = 0
    def _balanced_brier(p: np.ndarray, y: np.ndarray) -> float:
        sq = (p - y) ** 2
        pos = y == 1
        neg = y == 0
        if np.any(pos) and np.any(neg):
            return 0.5 * (float(np.mean(sq[pos])) + float(np.mean(sq[neg])))
        return float(np.mean(sq))

    for mu0 in MU0_GRID:
        for sig in SIGMA_GRID:
            probe_cfg = SpottingConfig(kernel="sardoy_lognormal", mu_0=mu0, sigma=sig)
            st = simulate_max_spot_distribution_m(probe_cfg, n_fires=1000, mean_spots_per_fire=13.0, seed=0)
            if not (300.0 <= st["mean_m"] <= 2500.0 and 1000.0 <= st["p95_m"] <= 10000.0):
                continue
            for kap in KAPPA_GRID:
                sardoy_checked += 1
                cfg_u = SpottingConfig(kernel="sardoy_lognormal", mu_0=mu0, sigma=sig, kappa_theta_max=kap, ember_flux_n0=1.0)
                c_lam, _, _, _ = _eval_spotting_for_camp_points(camp_rows, camp_fx, camp_ft, camp_wind, cfg_u)
                u_lam = _eval_korea_panel(
                    uiseong_corrs, kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"],
                    kma_v3, ecmwf, is_rec_fn, cfg_u, unit_flux=True,
                )["lam_max"]
                for n0 in N0_GRID:
                    pc = 1.0 - (1.0 - camp_b1_pt) * np.exp(-n0 * c_lam)
                    pu = 1.0 - (1.0 - ui_b1) * np.exp(-n0 * u_lam)
                    bs_c_bal = _balanced_brier(pc, camp_y)
                    bs_u_bal = _balanced_brier(pu, ui_y)
                    obj = 0.5 * bs_c_bal + 0.5 * bs_u_bal
                    if best_sardoy is None or obj < best_sardoy["obj"]:
                        best_sardoy = {
                            "obj": obj,
                            "bal_bs_camp": round(bs_c_bal, 5),
                            "raw_bs_camp": round(float(np.mean((pc - camp_y) ** 2)), 5),
                            "bal_bs_uiseong": round(bs_u_bal, 5),
                            "raw_bs_uiseong": round(float(np.mean((pu - ui_y) ** 2)), 5),
                            "mu_0": mu0, "sigma": sig, "kappa_theta_max": kap, "ember_flux_n0": n0,
                            "storey_check": {k: round(v, 1) for k, v in st.items()},
                        }

    assert best_sardoy is not None
    cfg_primary = SpottingConfig(
        kernel="sardoy_lognormal",
        ignition_model="schroeder",
        mu_0=best_sardoy["mu_0"],
        sigma=best_sardoy["sigma"],
        kappa_theta_max=best_sardoy["kappa_theta_max"],
        ember_flux_n0=best_sardoy["ember_flux_n0"],
    )
    print(f"  Calibrated Sardoy/Schroeder ({sardoy_checked} shapes): {best_sardoy}", flush=True)

    # Ellis comparator (retaining calibrated Sardoy geometry, calibrating n_0 on cal fires)
    cfg_eu = replace(cfg_primary, ignition_model="ellis", ember_flux_n0=1.0)
    c_lam_e, _, _, _ = _eval_spotting_for_camp_points(camp_rows, camp_fx, camp_ft, camp_wind, cfg_eu)
    u_lam_e = _eval_korea_panel(
        uiseong_corrs, kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"],
        kma_v3, ecmwf, is_rec_fn, cfg_eu, unit_flux=True,
    )["lam_max"]
    for n0 in N0_GRID:
        pc = 1.0 - (1.0 - camp_b1_pt) * np.exp(-n0 * c_lam_e)
        pu = 1.0 - (1.0 - ui_b1) * np.exp(-n0 * u_lam_e)
        obj = 0.5 * _balanced_brier(pc, camp_y) + 0.5 * _balanced_brier(pu, ui_y)
        if best_ellis is None or obj < best_ellis["obj"]:
            best_ellis = {"obj": obj, "ember_flux_n0": n0}
    assert best_ellis is not None
    cfg_ellis = replace(cfg_primary, ignition_model="ellis", ember_flux_n0=best_ellis["ember_flux_n0"])

    # Speer exponential comparator
    best_speer: dict[str, Any] | None = None
    for lb in SPEER_LB_GRID:
        for kap in KAPPA_GRID:
            cfg_su = SpottingConfig(
                kernel="speer_exponential", ignition_model="schroeder",
                speer_lambda_b0=lb, kappa_theta_max=kap, ember_flux_n0=1.0,
            )
            c_lam_s, _, _, _ = _eval_spotting_for_camp_points(camp_rows, camp_fx, camp_ft, camp_wind, cfg_su)
            u_lam_s = _eval_korea_panel(
                uiseong_corrs, kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"],
                kma_v3, ecmwf, is_rec_fn, cfg_su, unit_flux=True,
            )["lam_max"]
            for n0 in N0_GRID:
                pc = 1.0 - (1.0 - camp_b1_pt) * np.exp(-n0 * c_lam_s)
                pu = 1.0 - (1.0 - ui_b1) * np.exp(-n0 * u_lam_s)
                bs_c_bal = _balanced_brier(pc, camp_y)
                bs_u_bal = _balanced_brier(pu, ui_y)
                obj = 0.5 * bs_c_bal + 0.5 * bs_u_bal
                if best_speer is None or obj < best_speer["obj"]:
                    best_speer = {
                        "obj": obj,
                        "bal_bs_camp": round(bs_c_bal, 5),
                        "raw_bs_camp": round(float(np.mean((pc - camp_y) ** 2)), 5),
                        "bal_bs_uiseong": round(bs_u_bal, 5),
                        "raw_bs_uiseong": round(float(np.mean((pu - ui_y) ** 2)), 5),
                        "speer_lambda_b0": lb, "kappa_theta_max": kap, "ember_flux_n0": n0,
                    }
    assert best_speer is not None
    cfg_speer = SpottingConfig(
        kernel="speer_exponential", ignition_model="schroeder",
        speer_lambda_b0=best_speer["speer_lambda_b0"],
        kappa_theta_max=best_speer["kappa_theta_max"],
        ember_flux_n0=best_speer["ember_flux_n0"],
    )
    print(f"  Calibrated Speer/Schroeder: {best_speer}", flush=True)

    # ------------------------------------------------------------------
    # Step B: Detailed Evaluation on Camp Fire 2018 (Calibration)
    # ------------------------------------------------------------------
    print("[Exp 8] Evaluating Camp Fire 2018 (Tier 1, Tier 2, PASS-4 v3 coupling, burnovers, tolerance)...", flush=True)
    _, camp_ps_sar, camp_q05, camp_q95 = _eval_spotting_for_camp_points(
        camp_rows, camp_fx, camp_ft, camp_wind, cfg_primary, compute_uncertainty=True
    )
    _, camp_ps_spe, _, _ = _eval_spotting_for_camp_points(camp_rows, camp_fx, camp_ft, camp_wind, cfg_speer)
    _, camp_ps_ell, _, _ = _eval_spotting_for_camp_points(camp_rows, camp_fx, camp_ft, camp_wind, cfg_ellis)
    _, camp_ps_t2, _, _ = _eval_spotting_for_camp_points(camp_rows, camp_fx, camp_ft, camp_wind, cfg_primary, tier2_lead_s=3600.0)

    camp_b4_sar = 1.0 - (1.0 - camp_b1_pt) * (1.0 - camp_ps_sar)
    camp_b4_spe = 1.0 - (1.0 - camp_b1_pt) * (1.0 - camp_ps_spe)
    camp_b4_ell = 1.0 - (1.0 - camp_b1_pt) * (1.0 - camp_ps_ell)
    camp_b1_t2 = (camp_ref["c_m0_s"] <= (camp_t_obs - 3600.0)).astype(float)
    camp_b4_t2 = 1.0 - (1.0 - camp_b1_t2) * (1.0 - camp_ps_t2)

    # Coupled with PASS-4 v3 + Copernicus DEM (verify 0 CIV <= VAN <= ENG violations)
    dem_camp = CampCopernicusDEM(CAMP_DEM_PATH) if CAMP_DEM_PATH.exists() else None
    f_elev_camp = dem_camp.elev_array_utm(camp_fx) if dem_camp is not None else None
    v3_cfg = PASS4V3Config()
    camp_pv3_civ = np.ones(len(camp_rows), dtype=float)
    camp_pv3_cm = np.ones(len(camp_rows), dtype=float)
    camp_mono_viol = 0
    for i, r in enumerate(camp_rows):
        ws, wd = camp_wind.at(r["t_s"])
        cm = camp_ft <= r["t_s"] + 1.0e-9
        if dem_camp is not None:
            re, rsl = dem_camp.elev_and_slope_pct_utm(r["x"], r["y"])
        else:
            re, rsl = None, 0.0
        fe = None if f_elev_camp is None else f_elev_camp[cm]
        if np.any(cm):
            evs = {}
            for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG):
                base = evaluate_pass4_v3_from_observations(
                    (r["x"], r["y"]), r["t_s"], camp_fx[cm], camp_ft[cm],
                    local_wind_mps=ws, local_wind_from_deg=wd,
                    road_elev_m=re, road_slope_pct=rsl, fire_elev_m=fe,
                    fire_radius_m=camp_fr[cm], upstream_mode="none",
                    vehicle_class=vc, cfg=v3_cfg,
                )
                evs[vc.name] = couple_pass4_v3_with_spotting(base, float(camp_ps_sar[i]))
            if evs["CIV"].p_passable_total > evs["VAN"].p_passable_total + 1e-12 or evs["VAN"].p_passable_total > evs["ENG"].p_passable_total + 1e-12:
                camp_mono_viol += 1
            camp_pv3_civ[i] = evs["CIV"].p_passable_v3
            cm_vc = r["matched_vc"].name if r["is_passable"] else "CIV"
            camp_pv3_cm[i] = evs[cm_vc].p_passable_v3
    camp_b4_coupled_civ = 1.0 - camp_pv3_civ * (1.0 - camp_ps_sar)
    camp_b4_coupled_cm = 1.0 - camp_pv3_cm * (1.0 - camp_ps_sar)

    # 5-min causal timeline for Camp Fire interval-censored tolerance & lead times
    camp_t_grid = np.arange(390.0 * 60.0, 2850.0 * 60.0 + 1.0, 300.0)
    camp_ps_grid = _eval_spotting_for_camp_grid(camp_pts_xy, camp_t_grid, camp_fx, camp_ft, camp_wind, cfg_primary)
    camp_b1_grid = (camp_ref["c_m0_s"][:, None] <= camp_t_grid[None, :]).astype(float)
    camp_b4_grid = 1.0 - (1.0 - camp_b1_grid) * (1.0 - camp_ps_grid)

    # Exact operating points at >= 80% recall (156/195)
    op_pt = find_tau_for_recall(camp_b4_sar, camp_y, 0.80, mode="point")
    op_ic = find_tau_for_recall(camp_b4_sar, camp_y, 0.80, p_series=camp_b4_grid, t_grid_s=camp_t_grid, t_obs_s=camp_t_obs, tol_min=15.0, mode="interval_censored")
    op_cum = find_tau_for_recall(camp_b4_sar, camp_y, 0.80, p_series=camp_b4_grid, t_grid_s=camp_t_grid, t_obs_s=camp_t_obs, tol_min=15.0, mode="cumulative_latching")
    op_coupled_pt = find_tau_for_recall(camp_b4_coupled_civ, camp_y, 0.80, mode="point")
    op_coupled_cm_pt = find_tau_for_recall(camp_b4_coupled_cm, camp_y, 0.80, mode="point")
    op_speer_pt = find_tau_for_recall(camp_b4_spe, camp_y, 0.80, mode="point")

    # Also evaluate B4_coupled with a 5-min cumulative grid (or pick cumulative tau_star)
    # Use the highest positive threshold from the cumulative-latching 80% recall op (exact parity with MR!)
    # and also evaluate point-in-time 80% recall op!
    tau_star_cum = op_cum["tau"]
    tau_star_pt = op_pt["tau"]
    tau_star = tau_star_cum if tau_star_cum > 0.0 else (tau_star_pt if tau_star_pt > 0.0 else 0.05)

    # Tolerance sensitivity (5, 15, 30, 60 min) for B1, B2, B4
    camp_tol_sens = {}
    for tol in TOLS_MIN:
        tol_s = tol * 60.0
        b1_h = int(np.sum((camp_ref["c_m0_s"][camp_y == 1] <= camp_t_obs[camp_y == 1] + tol_s)))
        b1_f = int(np.sum((camp_ref["c_m0_s"][camp_y == 0] <= camp_t_obs[camp_y == 0] - tol_s)))
        b2_h = int(np.sum((camp_ref["c_mr_s"][camp_y == 1] <= camp_t_obs[camp_y == 1] + tol_s)))
        b2_f = int(np.sum((camp_ref["c_mr_s"][camp_y == 0] <= camp_t_obs[camp_y == 0] - tol_s)))
        camp_tol_sens[f"tol_{int(tol)}m"] = {
            "B1": {"hits": b1_h, "recall": round(b1_h / 195, 4), "false_blocks": b1_f, "fb_rate": round(b1_f / 23, 4)},
            "B2_MR": {"hits": b2_h, "recall": round(b2_h / 195, 4), "false_blocks": b2_f, "fb_rate": round(b2_f / 23, 4)},
            "B4_at_tau_star_cum": _threshold_counts(camp_b4_sar, camp_y, tau_star, p_series=camp_b4_grid, t_grid_s=camp_t_grid, t_obs_s=camp_t_obs, tol_min=tol),
            "B4_at_tau_star_pt": _threshold_counts(camp_b4_sar, camp_y, tau_star_pt, p_series=camp_b4_grid, t_grid_s=camp_t_grid, t_obs_s=camp_t_obs, tol_min=tol),
            "B4_at_050": _threshold_counts(camp_b4_sar, camp_y, 0.50, p_series=camp_b4_grid, t_grid_s=camp_t_grid, t_obs_s=camp_t_obs, tol_min=tol),
        }

    camp_sweep = [
        _threshold_counts(camp_b4_sar, camp_y, th, p_series=camp_b4_grid, t_grid_s=camp_t_grid, t_obs_s=camp_t_obs, tol_min=15.0)
        for th in THRESH_SWEEP
    ]

    # FMC sensitivity on Camp Fire (3%, 5%, 8%)
    camp_fmc_sens = {}
    for fmc_v in (3.0, 5.0, 8.0):
        _, ps_v, _, _ = _eval_spotting_for_camp_points(camp_rows, camp_fx, camp_ft, camp_wind, cfg_primary, fmc_dead_pct=fmc_v)
        pb_v = 1.0 - (1.0 - camp_b1_pt) * (1.0 - ps_v)
        camp_fmc_sens[f"fmc_{int(fmc_v)}pct"] = {
            "brier": round(float(np.mean((pb_v - camp_y) ** 2)), 5),
            "roc_auc": round(float(roc_auc_score(camp_y, pb_v)), 4),
            "op80_point": find_tau_for_recall(pb_v, camp_y, 0.80, mode="point"),
        }

    # Burnover recall on 23 NIST TN 2252 sites (per-site 500 m / +/-60 min holdout)
    bo_res = {"n": len(camp["burnovers"]), "B4_t0": 0, "B4_t_m30": 0, "B4_t_m60": 0, "B4_coupled_t0": 0, "B4_coupled_t_m30": 0, "B3_t0": 0}
    for bo in camp["burnovers"]:
        bfx, bft = bo["fire_xy"], bo["fire_t_s"]
        bfr = np.full(len(bft), 187.5)
        for off_label, off_s in [("t0", 0.0), ("t_m30", 1800.0), ("t_m60", 3600.0)]:
            te = bo["t0_s"] - off_s
            ws, wd = camp_wind.at(te)
            cm = bft <= te + 1.0e-9
            if not np.any(cm):
                continue
            ps = evaluate_spotting_point(
                bo["xy"], te, bfx[cm], bft[cm], wind_mps=ws, wind_from_deg=wd,
                fmc_dead_pct=5.0, fuel_temp_c=18.0, fuel_class="timber_litter", cfg=cfg_primary,
            ).p_spot
            b1_bo = float(np.min(np.hypot(bfx[cm, 0] - bo["xy"][0], bfx[cm, 1] - bo["xy"][1])) <= 187.5)
            if (1.0 - (1.0 - b1_bo) * (1.0 - ps)) >= tau_star:
                bo_res[f"B4_{off_label}"] += 1
            if off_label in ("t0", "t_m30"):
                ev_b = evaluate_pass4_v3_from_observations(
                    bo["xy"], te, bfx[cm], bft[cm], local_wind_mps=ws, local_wind_from_deg=wd,
                    fire_radius_m=bfr[cm], upstream_mode="none", cfg=v3_cfg,
                )
                if (1.0 - ev_b.p_passable * (1.0 - ps)) >= 0.50:
                    bo_res[f"B4_coupled_{off_label}"] += 1
            if off_label == "t0":
                bo_res["B3_t0"] += int(albini_wedge_blocked(np.array([bo["xy"]]), te, bfx, bft, bfr, ws, wd)[0])

    # ------------------------------------------------------------------
    # Step C: Detailed Evaluation on Korea (Uiseong cal & Yeongdeok hold-out)
    # ------------------------------------------------------------------
    print("[Exp 8] Evaluating Uiseong-Andong 2025 (cal) and Yeongdeok 2025 (hold-out)...", flush=True)

    def _summarize_korea_split(corrs: list[dict[str, Any]], split_name: str) -> dict[str, Any]:
        p_sar = _eval_korea_panel(corrs, kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kma_v3, ecmwf, is_rec_fn, cfg_primary, compute_baselines=True, full_series=True)
        p_spe = _eval_korea_panel(corrs, kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kma_v3, ecmwf, is_rec_fn, cfg_speer)
        p_ell = _eval_korea_panel(corrs, kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kma_v3, ecmwf, is_rec_fn, cfg_ellis)
        p_t2 = _eval_korea_panel(corrs, kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kma_v3, ecmwf, is_rec_fn, cfg_primary, tier2_lead_s=3600.0, compute_baselines=True)
        p_gust = _eval_korea_panel(corrs, kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kma_v3, ecmwf, is_rec_fn, cfg_primary, wind_mode="gust")

        y = p_sar["y"]
        b1, b2_mr, b2_meas, b3 = p_sar["b1"], p_sar["b2_mr"], p_sar["b2_measured"], p_sar["b3"]
        ps_sar = -np.expm1(-p_sar["lam_max"])
        ps_spe = -np.expm1(-p_spe["lam_max"])
        ps_ell = -np.expm1(-p_ell["lam_max"])
        ps_t2 = -np.expm1(-p_t2["lam_max"])
        ps_gust = -np.expm1(-p_gust["lam_max"])
        pb4_sar = 1.0 - (1.0 - b1) * (1.0 - ps_sar)
        pb4_spe = 1.0 - (1.0 - b1) * (1.0 - ps_spe)
        pb4_ell = 1.0 - (1.0 - b1) * (1.0 - ps_ell)
        # Strict Tier 2: B1 shifted back to t_issue = t_eval - 3600 s
        b1_t2 = np.zeros_like(b1)
        for si, s in enumerate(p_sar["samples"]):
            cm2 = kor["disc_t_s"] <= (s["t_s"] - 3600.0) + 1.0e-9
            if np.any(cm2):
                c_obj = next(c for c in corrs if c["id"] == s["rid"])
                cxy = np.array([p["xy"] for p in c_obj["points"]], dtype=float)
                dmin2 = np.min(np.hypot(cxy[:, 0:1] - kor["disc_xy"][None, cm2, 0], cxy[:, 1:2] - kor["disc_xy"][None, cm2, 1]) - kor["disc_rad"][None, cm2])
                b1_t2[si] = 1.0 if dmin2 <= 0.0 else 0.0
        pb4_t2 = 1.0 - (1.0 - b1_t2) * (1.0 - ps_t2)
        pb4_gust = 1.0 - (1.0 - b1) * (1.0 - ps_gust)

        # Lead times per corridor (from 10-min grid)
        tg = p_sar["t_grid_s"]
        b4_ser = 1.0 - (1.0 - p_sar["corr_b1_series"]) * (1.0 - p_sar["corr_p_spot_series"])
        b1_leads, b2_leads, b4_leads = [], [], []
        per_road = {}
        for ci, c in enumerate(corrs):
            rt = float(c["recorded_t_s"])
            c_b4 = next((float(tg[k]) for k in range(len(tg)) if b4_ser[ci, k] >= tau_star), math.inf)
            c_b1 = next((float(tg[k]) for k in range(len(tg)) if p_sar["corr_b1_series"][ci, k] >= 0.5), math.inf)
            c_b2 = float(p_sar["corr_c_mr_s"][ci])
            if math.isfinite(c_b1):
                b1_leads.append((rt - c_b1) / 60.0)
            if math.isfinite(c_b2):
                b2_leads.append((rt - c_b2) / 60.0)
            if math.isfinite(c_b4):
                b4_leads.append((rt - c_b4) / 60.0)
            per_road[c["id"]] = {
                "recorded_kst": c["recorded_kst"],
                "n_cells": len(c["points"]),
                "b1_lead_min": round((rt - c_b1) / 60.0, 1) if math.isfinite(c_b1) else None,
                "b2_mr_lead_min": round((rt - c_b2) / 60.0, 1) if math.isfinite(c_b2) else None,
                "b4_lead_min": round((rt - c_b4) / 60.0, 1) if math.isfinite(c_b4) else None,
            }

        return {
            "fire": split_name,
            "counts": {"n_pos": int(np.sum(y == 1)), "n_neg": int(np.sum(y == 0)), "n_corridors": len(corrs)},
            "metrics_tier1": {
                "B1": prob_metrics(b1, y, b2_mr),
                "B2_MR": prob_metrics(b2_mr, y, b2_mr),
                "B2_MEASURED": prob_metrics(b2_meas, y, b2_mr),
                "B3_Albini": prob_metrics(b3, y, b2_mr),
                "B4_Sardoy_Schroeder": prob_metrics(pb4_sar, y, b2_mr),
                "B4_Sardoy_spot_only": prob_metrics(ps_sar, y, b2_mr),
                "B4_Sardoy_Schroeder_vs_MEASURED": prob_metrics(pb4_sar, y, b2_meas),
                "B4_Speer_Schroeder": prob_metrics(pb4_spe, y, b2_mr),
                "B4_Sardoy_Ellis": prob_metrics(pb4_ell, y, b2_mr),
                "B4_Sardoy_gust": prob_metrics(pb4_gust, y, b2_mr),
            },
            "metrics_tier2_60m": {
                "B4_Sardoy_Schroeder": prob_metrics(pb4_t2, y, b2_mr),
            },
            "threshold_at_tau_star": {
                "B1": _threshold_counts(b1, y, 0.5),
                "B2_MR": _threshold_counts(b2_mr, y, 0.5),
                "B2_MEASURED": _threshold_counts(b2_meas, y, 0.5),
                "B3_Albini": _threshold_counts(b3, y, 0.5),
                "B4_Sardoy_Schroeder": _threshold_counts(pb4_sar, y, tau_star),
                "B4_Sardoy_050": _threshold_counts(pb4_sar, y, 0.50),
                "B4_Tier2_60m": _threshold_counts(pb4_t2, y, tau_star),
            },
            "leads_min": {
                "B1": lead_summary(b1_leads),
                "B2_MR": lead_summary(b2_leads),
                "B4_Sardoy_tau_star": lead_summary(b4_leads),
            },
            "korean_pine_rec_uq": p_sar.get("korean_pine_rec_uq", {}),
            "per_road": per_road,
            "_raw": {"y": y, "b2": b2_mr, "b2_meas": b2_meas, "b4_sardoy": pb4_sar, "b4_speer": pb4_spe, "b4_t2": pb4_t2, "b1": b1, "b3": b3},
        }

    ui_res = _summarize_korea_split(uiseong_corrs, "uiseong_andong_2025")
    yd_res = _summarize_korea_split(yeongdeok_corrs, "yeongdeok_2025")

    # ------------------------------------------------------------------
    # Step D: Unseen Hold-Out US Fires (Lahaina 2023 & Palisades 2025)
    # ------------------------------------------------------------------
    print("[Exp 8] Evaluating Lahaina 2023 (hold-out) and Palisades 2025 (hold-out/sparse)...", flush=True)
    w_lah = OpenMeteoWind(WIND_CACHE / "rlf_lahaina_2023.json")
    lah_ds_500 = load_rlf_fire_dataset(
        "lahaina_2023", TO_UTM04, hold_m=500.0, hold_min=60.0,
        neg_start_utc="2023-08-09T01:00:00Z", neg_step_s=1800.0, neg_buffer_s=3600.0,
    )
    lah_ds_250 = load_rlf_fire_dataset(
        "lahaina_2023", TO_UTM04, hold_m=250.0, hold_min=30.0,
        neg_start_utc="2023-08-09T01:00:00Z", neg_step_s=1800.0, neg_buffer_s=3600.0,
    )
    lah_res = eval_rlf_fire(
        "lahaina_2023", lah_ds_500, w_lah, cfg_primary, cfg_speer, cfg_ellis, tau_star,
        fuel_class="grass", fmc_dead_pct=5.0, fuel_temp_c=30.0,
    )
    lah_sens_250 = eval_rlf_fire(
        "lahaina_2023_hold250m", lah_ds_250, w_lah, cfg_primary, cfg_speer, cfg_ellis, tau_star,
        fuel_class="grass", fmc_dead_pct=5.0, fuel_temp_c=30.0,
    )
    lah_sens_gust = eval_rlf_fire(
        "lahaina_2023_gust2p5x", lah_ds_500, w_lah, cfg_primary, cfg_speer, cfg_ellis, tau_star,
        fuel_class="grass", fmc_dead_pct=5.0, fuel_temp_c=30.0, wind_mult=2.5,
    )

    w_pal = OpenMeteoWind(WIND_CACHE / "rlf_palisades_2025.json")
    pal_ds = load_rlf_fire_dataset(
        "palisades_2025", TO_UTM11, hold_m=500.0, hold_min=60.0, include_detections=True,
        neg_start_utc="2025-01-07T19:00:00Z", neg_step_s=3600.0, neg_buffer_s=3600.0,
    )
    pal_res = eval_rlf_fire(
        "palisades_2025", pal_ds, w_pal, cfg_primary, cfg_speer, cfg_ellis, tau_star,
        fuel_class="chaparral_shrub", fmc_dead_pct=5.0, fuel_temp_c=20.0, use_burn_in_pos=True,
    )

    # ------------------------------------------------------------------
    # Step E: Pooled Hold-Out BSS & Bootstrap 95% CIs (by report & by fire)
    # ------------------------------------------------------------------
    holdout_quant = [yd_res, lah_res]  # quantitative hold-out fires
    holdout_all = [yd_res, lah_res, pal_res]

    def _pool(items: list[dict[str, Any]], key: str) -> dict[str, Any]:
        ys = np.concatenate([it["_raw"]["y"] for it in items])
        b2s = np.concatenate([it["_raw"]["b2"] for it in items])
        ps = np.concatenate([it["_raw"][key] for it in items])
        pm = prob_metrics(ps, ys, b2s, n_boot=1000, seed=42)
        # Equal-fire-weighted Brier & BSS (preserve None when any fire has degenerate B2 Brier == 0)
        bs_each = [float(np.mean((it["_raw"][key] - it["_raw"]["y"]) ** 2)) for it in items]
        b2_each = [float(np.mean((it["_raw"]["b2"] - it["_raw"]["y"]) ** 2)) for it in items]
        bss_each = [(1.0 - a / b) if b > 0.0 else (0.0 if a == 0.0 else None) for a, b in zip(bs_each, b2_each)]
        eq_bs = float(np.mean(bs_each))
        eq_b2 = float(np.mean(b2_each))
        ratio_bss = (1.0 - eq_bs / eq_b2) if eq_b2 > 0.0 else None
        # Fire-cluster bootstrap (ratio of mean Briers; records skipped all-zero-denom draws)
        rng = np.random.default_rng(42)
        k = len(items)
        cbss = []
        skipped_zero = 0
        for _ in range(1000):
            draw = rng.integers(0, k, size=k)
            num = float(np.mean([bs_each[j] for j in draw]))
            den = float(np.mean([b2_each[j] for j in draw]))
            if den > 0.0:
                cbss.append(1.0 - num / den)
            else:
                skipped_zero += 1
        pm["equal_fire_brier"] = round(eq_bs, 5)
        pm["equal_fire_b2_brier"] = round(eq_b2, 5)
        pm["equal_fire_ratio_bss"] = None if ratio_bss is None else round(ratio_bss, 4)
        pm["equal_fire_mean_bss"] = (
            round(float(np.mean([x for x in bss_each if x is not None])), 4)
            if all(x is not None for x in bss_each)
            else None
        )
        pm["fire_cluster_ratio_bss_ci95"] = (
            [round(float(np.percentile(cbss, 2.5)), 4), round(float(np.percentile(cbss, 97.5)), 4)]
            if cbss
            else None
        )
        pm["fire_cluster_skipped_zero_b2_draws"] = skipped_zero
        return pm

    pooled_holdout = {
        "quant_yd_lah_B4_sardoy": _pool(holdout_quant, "b4_sardoy"),
        "quant_yd_lah_B4_speer": _pool(holdout_quant, "b4_speer"),
        "quant_yd_lah_B4_t2": _pool(holdout_quant, "b4_t2"),
        "all_yd_lah_pal_B4_sardoy": _pool(holdout_all, "b4_sardoy"),
        "all_yd_lah_pal_B1": _pool(holdout_all, "b1"),
        "all_yd_lah_pal_B3": _pool(holdout_all, "b3"),
    }

    # ------------------------------------------------------------------
    # Step F: Spatial FSS & 1-Core Runtime Benchmark
    # ------------------------------------------------------------------
    print("[Exp 8] Computing Fractions Skill Score (375 m, 1 km, 2 km)...", flush=True)
    fss_res = run_fss_evaluations(cfg_primary, tau_star, kma_v3, ecmwf)

    print("[Exp 8] Running 1-core runtime benchmark on Uiseong-Andong (23,158 nodes, 43,826 edges)...", flush=True)
    rt_res = run_single_core_runtime_benchmark(cfg_primary, cfg_speer)
    print(f"  Runtime: raw 43,826 det={rt_res['sardoy_raw_43826_peak_real_det']['median_s']} s, "
          f"uq={rt_res['sardoy_raw_43826_peak_real_uq']['median_s']} s", flush=True)

    # ------------------------------------------------------------------
    # Step G: Hard Failure Gates (a), (b), (c)
    # ------------------------------------------------------------------
    gate_a_cum_pass = bool((op_cum["hits"] >= 156) and (op_cum["false_blocks"] < 22))
    gate_a_pt_pass = bool((op_pt["hits"] >= 156) and (op_pt["false_blocks"] < 22))
    gate_a_ic_pass = bool((op_ic["hits"] >= 156) and (op_ic["false_blocks"] < 22))
    gate_a_coupled_pass = bool((op_coupled_pt["hits"] >= 156) and (op_coupled_pt["false_blocks"] < 22))

    yd_bss = yd_res["metrics_tier1"]["B4_Sardoy_Schroeder"]["bss_vs_b2"]
    lah_bss = lah_res["metrics_tier1"]["B4_Sardoy_Schroeder"]["bss_vs_b2"]
    pal_bss = pal_res["metrics_tier1"]["B4_Sardoy_Schroeder"]["bss_vs_b2"]
    pool_q_bss = pooled_holdout["quant_yd_lah_B4_sardoy"]["bss_vs_b2"]
    gate_b_pass = bool(
        isinstance(yd_bss, (int, float)) and yd_bss > 0.0
        and isinstance(lah_bss, (int, float)) and lah_bss > 0.0
        and isinstance(pool_q_bss, (int, float)) and pool_q_bss > 0.0
    )

    rt_max_det = rt_res["sardoy_raw_43826_peak_real_det"]["max_s"]
    rt_max_uq = rt_res["sardoy_raw_43826_peak_real_uq"]["max_s"]
    gate_c_pass = bool(rt_max_det <= 10.0 and rt_max_uq <= 10.0)

    # Strip internal numpy `_raw` arrays before serializing JSON
    for d_item in (ui_res, yd_res, lah_res, lah_sens_250, lah_sens_gust, pal_res):
        d_item.pop("_raw", None)

    report = {
        "label": "Model outputs on reconstructed timing using an analytic kernel calibrated to physics models.",
        "protocol": "results_exp8/PROTOCOL_EXP8_SPOTTING.md (plus pre-benchmark Amendment 1)",
        "generated_utc": datetime.now(tz=UTC).isoformat(),
        "wall_s": round(time.perf_counter() - t_wall0, 2),
        "calibration": {
            "fires": ["camp_fire_2018", "uiseong_andong_2025_west_rd1_rd8"],
            "sardoy_schroeder": best_sardoy,
            "sardoy_ellis": best_ellis,
            "speer_schroeder": best_speer,
            "cfg_primary": asdict(cfg_primary),
            "cfg_speer": asdict(cfg_speer),
            "cfg_ellis": asdict(cfg_ellis),
            "tau_star_selected": tau_star,
            "tau_star_cumulative_80": tau_star_cum,
            "tau_star_point_80": tau_star_pt,
        },
        "hard_failure_gates": {
            "gate_a_camp_fb_lt_22_of_23_at_80pct_recall": {
                "status_primary_cumulative_15m": "PASS" if gate_a_cum_pass else "FAIL",
                "status_point_in_time": "PASS" if gate_a_pt_pass else "FAIL",
                "status_interval_censored_15m": "PASS" if gate_a_ic_pass else "FAIL",
                "status_coupled_pass4_v3_point": "PASS" if gate_a_coupled_pass else "FAIL",
                "b2_mr_ref_fb": "22/23 (0.9565)",
                "b4_cumulative_15m": f"{op_cum['false_blocks']}/23 at {op_cum['hits']}/195 (tau={op_cum['tau']:.6g})",
                "b4_point": f"{op_pt['false_blocks']}/23 at {op_pt['hits']}/195 (tau={op_pt['tau']:.6g})",
                "b4_interval_censored_15m": f"{op_ic['false_blocks']}/23 at {op_ic['hits']}/195 (tau={op_ic['tau']:.6g})",
                "b4_coupled_v3_point": f"{op_coupled_pt['false_blocks']}/23 at {op_coupled_pt['hits']}/195 (tau={op_coupled_pt['tau']:.6g})",
            },
            "gate_b_holdout_bss_vs_b2_gt_0": {
                "status": "PASS" if gate_b_pass else "FAIL",
                "yeongdeok_2025_bss": yd_bss,
                "lahaina_2023_bss": lah_bss,
                "palisades_2025_sparse_bss": pal_bss,
                "pooled_quant_yd_lah_bss": pool_q_bss,
                "pooled_quant_equal_fire_ratio_bss": pooled_holdout["quant_yd_lah_B4_sardoy"]["equal_fire_ratio_bss"],
                "pooled_quant_equal_fire_mean_bss": pooled_holdout["quant_yd_lah_B4_sardoy"]["equal_fire_mean_bss"],
                "pooled_all_yd_lah_pal_bss": pooled_holdout["all_yd_lah_pal_B4_sardoy"]["bss_vs_b2"],
            },
            "gate_c_runtime_1core_43826_edges_le_10s": {
                "status": "PASS" if gate_c_pass else "FAIL",
                "raw_43826_det_median_s": rt_res["sardoy_raw_43826_peak_real_det"]["median_s"],
                "raw_43826_det_max_s": rt_max_det,
                "raw_43826_uq_median_s": rt_res["sardoy_raw_43826_peak_real_uq"]["median_s"],
                "raw_43826_uq_max_s": rt_max_uq,
                "cell_dedup_uq_median_s": rt_res["sardoy_cell_dedup_scatter_peak_real_uq"]["median_s"],
            },
        },
        "camp_fire_2018_cal": {
            "ref_kcf_camp": {"m0": camp_ref["ref_m0"], "mr": camp_ref["ref_mr"]},
            "metrics_tier1_point": {
                "B1_M0": prob_metrics(camp_b1_pt, camp_y, camp_b2_pt),
                "B2_MR": prob_metrics(camp_b2_pt, camp_y, camp_b2_pt),
                "B3_Albini": prob_metrics(camp_b3_pt, camp_y, camp_b2_pt),
                "B4_Sardoy_Schroeder": prob_metrics(camp_b4_sar, camp_y, camp_b2_pt),
                "B4_Sardoy_spot_only": prob_metrics(camp_ps_sar, camp_y, camp_b2_pt),
                "B4_Speer_Schroeder": prob_metrics(camp_b4_spe, camp_y, camp_b2_pt),
                "B4_Sardoy_Ellis": prob_metrics(camp_b4_ell, camp_y, camp_b2_pt),
                "B4_Coupled_PASS4v3_CIV": prob_metrics(camp_b4_coupled_civ, camp_y, camp_b2_pt),
                "B4_Coupled_PASS4v3_CM": prob_metrics(camp_b4_coupled_cm, camp_y, camp_b2_pt),
            },
            "metrics_tier2_60m_point": {
                "B4_Sardoy_Schroeder": prob_metrics(camp_b4_t2, camp_y, camp_b2_pt),
            },
            "operating_points_80pct_recall": {
                "B4_Sardoy_point": op_pt,
                "B4_Sardoy_interval_censored_15m": op_ic,
                "B4_Sardoy_cumulative_15m": op_cum,
                "B4_Speer_point": op_speer_pt,
                "B4_Coupled_PASS4v3_CIV_point": op_coupled_pt,
                "B4_Coupled_PASS4v3_CM_point": op_coupled_cm_pt,
            },
            "threshold_at_point": {
                "B1_M0": _threshold_counts(camp_b1_pt, camp_y, 0.5),
                "B2_MR": _threshold_counts(camp_b2_pt, camp_y, 0.5),
                "B3_Albini": _threshold_counts(camp_b3_pt, camp_y, 0.5),
                "B4_Sardoy_tau_star_cum": _threshold_counts(camp_b4_sar, camp_y, tau_star, p_series=camp_b4_grid, t_grid_s=camp_t_grid, t_obs_s=camp_t_obs, tol_min=15.0),
                "B4_Sardoy_tau_star_pt": _threshold_counts(camp_b4_sar, camp_y, tau_star_pt, p_series=camp_b4_grid, t_grid_s=camp_t_grid, t_obs_s=camp_t_obs, tol_min=15.0),
                "B4_Sardoy_050": _threshold_counts(camp_b4_sar, camp_y, 0.50, p_series=camp_b4_grid, t_grid_s=camp_t_grid, t_obs_s=camp_t_obs, tol_min=15.0),
                "B4_Coupled_PASS4v3_CIV_050": _threshold_counts(camp_b4_coupled_civ, camp_y, 0.50),
                "B4_Coupled_PASS4v3_CM_050": _threshold_counts(camp_b4_coupled_cm, camp_y, 0.50),
            },
            "tolerance_sensitivity": camp_tol_sens,
            "threshold_sweep_15m": camp_sweep,
            "fmc_sensitivity": camp_fmc_sens,
            "burnovers_23": bo_res,
            "uq_width_median": round(float(np.median(camp_q95 - camp_q05)), 4) if (camp_q05 is not None and camp_q95 is not None) else None,
            "civ_van_eng_monotonicity_violations": camp_mono_viol,
        },
        "uiseong_andong_2025_cal": ui_res,
        "yeongdeok_2025_holdout": yd_res,
        "lahaina_2023_holdout": lah_res,
        "lahaina_2023_sens_hold250m": lah_sens_250,
        "lahaina_2023_sens_gust2p5x": lah_sens_gust,
        "palisades_2025_holdout_sparse": pal_res,
        "uljin_samcheok_2022_holdout": {
            "status": "FSS_ONLY_ROAD_LOG_MISSING",
            "missing_file": "Timestamped Route 7 & Donghae Expressway blockage CSV/JSON (logged in NEEDS.md)",
        },
        "pooled_holdout": pooled_holdout,
        "fractions_skill_score": fss_res,
        "runtime_1core_43826": rt_res,
        "korean_pine_fuel_spec": asdict(FUEL_CLASSES["korean_pinus_densiflora"]),
    }

    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"[Exp 8] Wrote {OUT_JSON} in {report['wall_s']} s", flush=True)
    print(json.dumps(report["hard_failure_gates"], indent=2))


if __name__ == "__main__":
    main()
